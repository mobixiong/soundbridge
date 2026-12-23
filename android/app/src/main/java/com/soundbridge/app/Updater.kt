package com.soundbridge.app

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.provider.Settings
import androidx.core.content.FileProvider
import org.json.JSONObject
import java.io.File
import java.io.FileOutputStream
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest

data class UpdateOffer(
    val version: String,
    val versionCode: Int,
    val url: String,
    val fallbackUrl: String = "",
    val sha256: String = "",
    val size: Long = 0L,
    val notes: String = "",
    val fromLan: Boolean = false
)

/**
 * 双通道自动更新：
 * - 在线更新源：通过 BuildConfig.UPDATE_MANIFEST_URL 配置，同时兼容静态 latest.json 与 GitHub Releases API
 * - 局域网直推：来自已连接电脑的 http://<pc_ip>:<port>/apk（1 秒高速下载，无视外网波动）
 */
object Updater {
    val MANIFEST_URL: String get() = BuildConfig.UPDATE_MANIFEST_URL
    private val APK_NAME_RE = Regex("""SoundBridge-(\d+\.\d+\.\d+)\.apk$""", RegexOption.IGNORE_CASE)

    fun isNewer(remoteVersion: String, remoteCode: Int): Boolean {
        if (remoteCode > BuildConfig.VERSION_CODE) return true
        return compareSemver(remoteVersion, BuildConfig.VERSION_NAME) > 0
    }

    private fun compareSemver(a: String, b: String): Int {
        val pa = Regex("\\d+").findAll(a).map { it.value.toIntOrNull() ?: 0 }.toList()
        val pb = Regex("\\d+").findAll(b).map { it.value.toIntOrNull() ?: 0 }.toList()
        for (i in 0 until 3) {
            val va = pa.getOrElse(i) { 0 }
            val vb = pb.getOrElse(i) { 0 }
            if (va != vb) return va.compareTo(vb)
        }
        return 0
    }

    /** 检查在线更新清单（支持静态 latest.json 与 GitHub Releases API），无新版返回 null。 */
    fun checkRemote(manifestUrl: String = MANIFEST_URL): UpdateOffer? {
        if (manifestUrl.isBlank()) return null
        val conn = (URL(manifestUrl).openConnection() as HttpURLConnection).apply {
            connectTimeout = 7000
            readTimeout = 7000
            requestMethod = "GET"
            setRequestProperty("User-Agent", "SoundBridge-Android/${BuildConfig.VERSION_NAME}")
            setRequestProperty("Accept", "application/vnd.github+json, application/json")
            setRequestProperty("Cache-Control", "no-cache")
        }
        try {
            if (conn.responseCode != HttpURLConnection.HTTP_OK) {
                throw IllegalStateException("HTTP ${conn.responseCode}")
            }
            val text = conn.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText() }
            val root = JSONObject(text)

            // 兼容 GitHub Releases API (/repos/{owner}/{repo}/releases/latest)
            if (root.has("tag_name") && root.has("assets")) {
                val tagVer = root.optString("tag_name", "").trimStart('v', 'V')
                val assets = root.optJSONArray("assets") ?: return null
                for (i in 0 until assets.length()) {
                    val item = assets.optJSONObject(i) ?: continue
                    val name = item.optString("name", "")
                    val m = APK_NAME_RE.find(name) ?: continue
                    val ver = m.groupValues[1].ifEmpty { tagVer }
                    val url = item.optString("browser_download_url", "")
                    if (ver.isEmpty() || url.isEmpty() || !isNewer(ver, 0)) return null
                    val digest = item.optString("digest", "")
                    val sha = if (digest.startsWith("sha256:", ignoreCase = true)) {
                        digest.substringAfter(":").lowercase()
                    } else ""
                    return UpdateOffer(
                        version = ver,
                        versionCode = 0,
                        url = url,
                        sha256 = sha,
                        size = item.optLong("size", 0L),
                        notes = root.optString("body", ""),
                        fromLan = false
                    )
                }
                return null
            }

            // 静态 latest.json 格式
            val androidObj = root.optJSONObject("android") ?: return null
            val ver = androidObj.optString("version", root.optString("version", ""))
            val code = androidObj.optInt("version_code", root.optInt("version_code", 0))
            val url = androidObj.optString("url", "")
            if (ver.isEmpty() || url.isEmpty() || !isNewer(ver, code)) return null
            return UpdateOffer(
                version = ver,
                versionCode = code,
                url = url,
                sha256 = androidObj.optString("sha256", "").lowercase(),
                size = androidObj.optLong("size", 0L),
                notes = root.optString("notes", ""),
                fromLan = false
            )
        } finally {
            conn.disconnect()
        }
    }

    /** 下载 APK 到缓存目录并校验 SHA-256；若主通道失败自动尝试备用通道。 */
    fun downloadApk(
        context: Context,
        offer: UpdateOffer,
        onProgress: (Int) -> Unit
    ): File {
        val dir = File(context.cacheDir, "updates").apply { mkdirs() }
        // 清理过往旧 APK 缓存
        dir.listFiles()?.forEach { old ->
            if (old.name.endsWith(".apk") || old.name.endsWith(".part")) {
                runCatching { old.delete() }
            }
        }
        val dest = File(dir, "SoundBridge-${offer.version}.apk")
        val urls = listOfNotNull(
            offer.url.takeIf { it.isNotBlank() },
            offer.fallbackUrl.takeIf { it.isNotBlank() && it != offer.url }
        )
        var lastError: Exception? = null
        for (targetUrl in urls) {
            try {
                return downloadSingle(targetUrl, dest, offer.sha256, offer.size, onProgress)
            } catch (e: Exception) {
                lastError = e
            }
        }
        throw lastError ?: IllegalStateException("下载地址为空")
    }

    private fun downloadSingle(
        urlStr: String,
        dest: File,
        expectedSha256: String,
        expectedSize: Long,
        onProgress: (Int) -> Unit
    ): File {
        val tmp = File(dest.parentFile, "${dest.name}.part")
        val conn = (URL(urlStr).openConnection() as HttpURLConnection).apply {
            connectTimeout = 10_000
            readTimeout = 30_000
            instanceFollowRedirects = true
            setRequestProperty("User-Agent", "SoundBridge-Android/${BuildConfig.VERSION_NAME}")
        }
        try {
            if (conn.responseCode != HttpURLConnection.HTTP_OK) {
                throw IllegalStateException("下载失败（HTTP ${conn.responseCode}）")
            }
            val total = conn.contentLengthLong.takeIf { it > 0 } ?: expectedSize
            val digest = MessageDigest.getInstance("SHA-256")
            var downloaded = 0L
            var lastPct = -1
            conn.inputStream.use { input ->
                FileOutputStream(tmp).use { out ->
                    val buf = ByteArray(32 * 1024)
                    while (true) {
                        val n = input.read(buf)
                        if (n <= 0) break
                        out.write(buf, 0, n)
                        digest.update(buf, 0, n)
                        downloaded += n
                        if (total > 0) {
                            val pct = ((downloaded * 100L) / total).toInt().coerceIn(0, 100)
                            if (pct != lastPct) {
                                lastPct = pct
                                onProgress(pct)
                            }
                        }
                    }
                }
            }
            if (expectedSha256.isNotBlank()) {
                val actual = digest.digest().joinToString("") { "%02x".format(it) }
                if (!actual.equals(expectedSha256, ignoreCase = true)) {
                    tmp.delete()
                    throw IllegalStateException("安装包完整性校验失败")
                }
            }
            if (dest.exists()) dest.delete()
            if (!tmp.renameTo(dest)) {
                tmp.copyTo(dest, overwrite = true)
                tmp.delete()
            }
            onProgress(100)
            return dest
        } catch (e: Exception) {
            runCatching { tmp.delete() }
            throw e
        } finally {
            conn.disconnect()
        }
    }

    /** 拉起 Android 系统安装器；Android 8+ 缺少安装未知应用权限时跳转设置页。 */
    fun installApk(context: Context, apkFile: File): Boolean {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O &&
            !context.packageManager.canRequestPackageInstalls()
        ) {
            val intent = Intent(
                Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                Uri.parse("package:${context.packageName}")
            ).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            context.startActivity(intent)
            return false
        }
        val uri = FileProvider.getUriForFile(
            context,
            "${context.packageName}.fileprovider",
            apkFile
        )
        val intent = Intent(Intent.ACTION_VIEW).apply {
            setDataAndType(uri, "application/vnd.android.package-archive")
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        }
        context.startActivity(intent)
        return true
    }
}
