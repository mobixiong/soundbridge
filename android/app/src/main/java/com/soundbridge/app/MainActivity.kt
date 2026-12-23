package com.soundbridge.app

import android.Manifest
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.VolumeOff
import androidx.compose.material.icons.automirrored.filled.VolumeUp
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Computer
import androidx.compose.material.icons.filled.Headphones
import androidx.compose.material.icons.filled.Mic
import androidx.compose.material.icons.filled.MicOff
import androidx.compose.material.icons.filled.Speaker
import androidx.compose.material.icons.filled.SystemUpdate
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.Checkbox
import androidx.compose.material3.Icon
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import java.io.File
import kotlin.concurrent.thread
import com.soundbridge.app.ui.Accent
import com.soundbridge.app.ui.AccentSoft
import com.soundbridge.app.ui.Bad
import com.soundbridge.app.ui.BadSoft
import com.soundbridge.app.ui.Border
import com.soundbridge.app.ui.CardBg
import com.soundbridge.app.ui.Faint
import com.soundbridge.app.ui.Muted
import com.soundbridge.app.ui.Ok
import com.soundbridge.app.ui.OkSoft
import com.soundbridge.app.ui.PageBg
import com.soundbridge.app.ui.SoundBridgeTheme
import com.soundbridge.app.ui.Track
import com.soundbridge.app.ui.Warn
import com.soundbridge.app.ui.WarnSoft

class MainActivity : ComponentActivity() {

    private lateinit var engine: Engine
    private var micGranted by mutableStateOf(false)
    private var checkingUpdate by mutableStateOf(false)
    private var downloadProgress by mutableStateOf<Int?>(null)
    private var pendingInstallApk: File? = null

    private val micLauncher = registerForActivityResult(
        ActivityResultContracts.RequestPermission()
    ) { granted ->
        micGranted = granted
        engine.setMicGranted(granted)
    }

    private val notifLauncher = registerForActivityResult(
        ActivityResultContracts.RequestPermission()
    ) { }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        engine = EngineHolder.get(applicationContext)
        refreshMicPermission()

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            if (ContextCompat.checkSelfPermission(
                    this, Manifest.permission.POST_NOTIFICATIONS
                ) != PackageManager.PERMISSION_GRANTED
            ) {
                notifLauncher.launch(Manifest.permission.POST_NOTIFICATIONS)
            }
        }

        // 启动后静默检查韩国服务器最新静态清单
        checkUpdates(manual = false)

        setContent {
            SoundBridgeTheme {
                val state by engine.state.collectAsState()
                MainScreen(
                    state = state,
                    micGranted = micGranted,
                    checkingUpdate = checkingUpdate,
                    downloadProgress = downloadProgress,
                    onRequestMic = { micLauncher.launch(Manifest.permission.RECORD_AUDIO) },
                    onAccept = { rememberPc -> engine.accept(rememberPc) },
                    onReject = { engine.reject() },
                    onDisconnect = { engine.disconnect() },
                    onConnectPc = { pc -> engine.requestConnect(pc) },
                    onRevokeTrust = { pcId -> engine.revokeTrust(pcId) },
                    onChangeRole = { newRole -> engine.setRoleFromPhone(newRole) },
                    onToggleSpkMute = { engine.toggleSpeakerMute() },
                    onToggleMicMute = { engine.toggleMicMute() },
                    onSetMicMode = { mode -> engine.setMicMode(mode) },
                    onSetAudioFocus = { enabled -> engine.setAudioFocusEnabled(enabled) },
                    onManualIp = { ip -> engine.probePcHost(ip) },
                    onCheckUpdate = { checkUpdates(manual = true) },
                    onStartUpdate = { offer -> startDownloadAndInstall(offer) },
                    onDismissUpdate = { engine.setUpdateOffer(null) }
                )
            }
        }
    }

    private fun checkUpdates(manual: Boolean) {
        if (Updater.MANIFEST_URL.isBlank()) {
            if (manual) {
                Toast.makeText(
                    this,
                    "当前版本未配置在线更新源；连接电脑后可使用局域网推包更新",
                    Toast.LENGTH_LONG
                ).show()
            }
            return
        }
        if (checkingUpdate) return
        checkingUpdate = true
        thread(name = "sb-upd-check", isDaemon = true) {
            try {
                val offer = Updater.checkRemote()
                runOnUiThread {
                    checkingUpdate = false
                    if (offer != null) {
                        engine.setUpdateOffer(offer)
                    } else if (manual) {
                        Toast.makeText(
                            this,
                            "当前 v${BuildConfig.VERSION_NAME} 已是最新版本",
                            Toast.LENGTH_SHORT
                        ).show()
                    }
                }
            } catch (e: Exception) {
                runOnUiThread {
                    checkingUpdate = false
                    if (manual) {
                        Toast.makeText(
                            this,
                            "在线检查失败（若已连电脑可在电脑端局域网推包）：${e.message ?: "网络异常"}",
                            Toast.LENGTH_LONG
                        ).show()
                    }
                }
            }
        }
    }

    private fun startDownloadAndInstall(offer: UpdateOffer) {
        if (downloadProgress != null) return
        downloadProgress = 0
        thread(name = "sb-upd-dl", isDaemon = true) {
            try {
                val apkFile = Updater.downloadApk(applicationContext, offer) { pct ->
                    runOnUiThread { downloadProgress = pct }
                }
                runOnUiThread {
                    downloadProgress = null
                    val launched = Updater.installApk(this, apkFile)
                    if (!launched) {
                        pendingInstallApk = apkFile
                        Toast.makeText(
                            this,
                            "请允许“安装未知应用”，返回后将自动继续安装",
                            Toast.LENGTH_LONG
                        ).show()
                    }
                }
            } catch (e: Exception) {
                runOnUiThread {
                    downloadProgress = null
                    Toast.makeText(
                        this,
                        "下载更新失败：${e.message ?: "请稍后重试"}",
                        Toast.LENGTH_LONG
                    ).show()
                }
            }
        }
    }

    private fun refreshMicPermission() {
        val granted = ContextCompat.checkSelfPermission(
            this, Manifest.permission.RECORD_AUDIO
        ) == PackageManager.PERMISSION_GRANTED
        micGranted = granted
        engine.setMicGranted(granted)
    }

    override fun onStart() {
        super.onStart()
        engine.start()
        engine.syncNotification()
    }

    override fun onResume() {
        super.onResume()
        refreshMicPermission()
        val pending = pendingInstallApk
        if (pending != null && pending.isFile &&
            (Build.VERSION.SDK_INT < Build.VERSION_CODES.O || packageManager.canRequestPackageInstalls())
        ) {
            pendingInstallApk = null
            Updater.installApk(this, pending)
        }
    }

    override fun onStop() {
        super.onStop()
        // 音频链路由前台服务维持，这里不停止引擎
    }

    override fun onDestroy() {
        if (isFinishing && !engine.isActive()) {
            engine.stop()
            BridgeService.stop(this)
        }
        super.onDestroy()
    }
}

@Composable
private fun MainScreen(
    state: UiState,
    micGranted: Boolean,
    checkingUpdate: Boolean,
    downloadProgress: Int?,
    onRequestMic: () -> Unit,
    onAccept: (Boolean) -> Unit,
    onReject: () -> Unit,
    onDisconnect: () -> Unit,
    onConnectPc: (PcDevice) -> Unit,
    onRevokeTrust: (String) -> Unit,
    onChangeRole: (String) -> Unit,
    onToggleSpkMute: () -> Unit,
    onToggleMicMute: () -> Unit,
    onSetMicMode: (String) -> Unit,
    onSetAudioFocus: (Boolean) -> Unit,
    onManualIp: (String) -> Unit,
    onCheckUpdate: () -> Unit,
    onStartUpdate: (UpdateOffer) -> Unit,
    onDismissUpdate: () -> Unit
) {
    var showManualDialog by remember { mutableStateOf(false) }

    Scaffold(containerColor = PageBg) { inner ->
        LazyColumn(
            modifier = Modifier
                .fillMaxSize()
                .padding(inner),
            contentPadding = PaddingValues(18.dp),
            verticalArrangement = Arrangement.spacedBy(14.dp)
        ) {
            item { BrandBar(state.outputRoute, checkingUpdate, onCheckUpdate) }
            state.updateOffer?.let { offer ->
                item {
                    UpdateCard(
                        offer = offer,
                        downloadProgress = downloadProgress,
                        onUpdate = { onStartUpdate(offer) },
                        onDismiss = onDismissUpdate
                    )
                }
            }
            item {
                StatusCard(
                    state = state,
                    micGranted = micGranted,
                    onRequestMic = onRequestMic,
                    onDisconnect = onDisconnect,
                    onChangeRole = onChangeRole,
                    onToggleSpkMute = onToggleSpkMute,
                    onToggleMicMute = onToggleMicMute
                )
            }
            if (state.bluetooth && roleHasMic(state.role)) {
                item { BluetoothWarning() }
            }
            item {
                AudioOptionsCard(
                    micMode = state.micMode,
                    audioFocusEnabled = state.audioFocusEnabled,
                    onSetMicMode = onSetMicMode,
                    onSetAudioFocus = onSetAudioFocus
                )
            }
            item {
                SectionTitle(
                    title = "发现的电脑",
                    count = state.pcs.count { it.online },
                    onManualClick = { showManualDialog = true }
                )
            }
            if (state.pcs.none { it.online }) {
                item { EmptyPcs(onManualClick = { showManualDialog = true }) }
            } else {
                items(state.pcs.filter { it.online }, key = { it.id }) { pc ->
                    PcRow(
                        pc = pc,
                        connected = state.connectedPc?.id == pc.id,
                        busy = state.connectedPc != null,
                        onConnect = { onConnectPc(pc) },
                        onRevokeTrust = { onRevokeTrust(pc.id) }
                    )
                }
            }
            item { TipsCard() }
        }
    }

    state.pendingOffer?.let { offer ->
        PairDialog(offer, onAccept, onReject)
    }

    if (showManualDialog) {
        ManualIpDialog(
            initialIp = state.manualPcIp.ifEmpty { "192.168." },
            onConfirm = { ip ->
                showManualDialog = false
                onManualIp(ip)
            },
            onDismiss = { showManualDialog = false }
        )
    }
}

@Composable
private fun BrandBar(
    outputRoute: String,
    checkingUpdate: Boolean,
    onCheckUpdate: () -> Unit
) {
    Row(
        verticalAlignment = Alignment.CenterVertically,
        modifier = Modifier.fillMaxWidth()
    ) {
        Box(
            modifier = Modifier
                .size(40.dp)
                .clip(RoundedCornerShape(11.dp))
                .background(
                    Brush.linearGradient(
                        colors = listOf(Color(0xFF3B82F6), Color(0xFF1D4ED8))
                    )
                ),
            contentAlignment = Alignment.Center
        ) {
            Row(
                horizontalArrangement = Arrangement.spacedBy(2.5.dp),
                verticalAlignment = Alignment.CenterVertically
            ) {
                val bars = listOf(
                    8.dp to Color(0xEBCFE2FF),
                    15.dp to Color.White,
                    22.dp to Color.White,
                    15.dp to Color.White,
                    8.dp to Color(0xEBCFE2FF)
                )
                bars.forEach { (h, c) ->
                    Box(
                        Modifier
                            .width(3.dp)
                            .height(h)
                            .clip(CircleShape)
                            .background(c)
                    )
                }
            }
        }
        Spacer(Modifier.width(12.dp))
        Column(Modifier.weight(1f)) {
            Text("SoundBridge", style = MaterialTheme.typography.titleLarge)
            Text("v${BuildConfig.VERSION_NAME} · 手机当麦克风 / 音响", style = MaterialTheme.typography.bodySmall)
        }
        Column(horizontalAlignment = Alignment.End) {
            if (outputRoute.isNotEmpty()) {
                Pill(outputRoute, Accent to AccentSoft)
            }
            TextButton(
                onClick = onCheckUpdate,
                enabled = !checkingUpdate,
                contentPadding = PaddingValues(horizontal = 4.dp, vertical = 0.dp),
                modifier = Modifier.height(26.dp)
            ) {
                Text(
                    if (checkingUpdate) "检查中..." else "检查更新",
                    color = Muted,
                    style = MaterialTheme.typography.bodySmall
                )
            }
        }
    }
}

@Composable
private fun UpdateCard(
    offer: UpdateOffer,
    downloadProgress: Int?,
    onUpdate: () -> Unit,
    onDismiss: () -> Unit
) {
    Surface(
        color = AccentSoft,
        shape = RoundedCornerShape(14.dp),
        modifier = Modifier
            .fillMaxWidth()
            .border(1.dp, Color(0xFFC5D7FF), RoundedCornerShape(14.dp))
    ) {
        Column(Modifier.padding(14.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(Icons.Default.SystemUpdate, null, tint = Accent, modifier = Modifier.size(20.dp))
                Spacer(Modifier.width(8.dp))
                Text(
                    "发现新版本 v${offer.version}",
                    style = MaterialTheme.typography.titleSmall,
                    color = Accent
                )
                Spacer(Modifier.width(8.dp))
                Pill(
                    if (offer.fromLan) "局域网极速" else "在线更新",
                    if (offer.fromLan) Ok to OkSoft else Accent to CardBg
                )
            }
            if (offer.notes.isNotBlank()) {
                Spacer(Modifier.height(6.dp))
                Text(offer.notes, style = MaterialTheme.typography.bodySmall)
            }
            if (downloadProgress != null) {
                Spacer(Modifier.height(10.dp))
                LinearProgressIndicator(
                    progress = { (downloadProgress / 100f).coerceIn(0f, 1f) },
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(6.dp)
                        .clip(CircleShape),
                    color = Accent,
                    trackColor = CardBg,
                    drawStopIndicator = {}
                )
                Spacer(Modifier.height(4.dp))
                Text("正在下载并校验安装包... $downloadProgress%", style = MaterialTheme.typography.bodySmall)
            } else {
                Spacer(Modifier.height(10.dp))
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Button(
                        onClick = onUpdate,
                        shape = RoundedCornerShape(9.dp),
                        colors = ButtonDefaults.buttonColors(containerColor = Accent),
                        contentPadding = PaddingValues(horizontal = 16.dp, vertical = 6.dp)
                    ) { Text("立即下载安装") }
                    TextButton(onClick = onDismiss) {
                        Text("稍后", color = Muted)
                    }
                }
            }
        }
    }
}

@Composable
private fun StatusCard(
    state: UiState,
    micGranted: Boolean,
    onRequestMic: () -> Unit,
    onDisconnect: () -> Unit,
    onChangeRole: (String) -> Unit,
    onToggleSpkMute: () -> Unit,
    onToggleMicMute: () -> Unit
) {
    val pc = state.connectedPc
    Card(
        shape = RoundedCornerShape(16.dp),
        colors = CardDefaults.cardColors(containerColor = CardBg),
        elevation = CardDefaults.cardElevation(defaultElevation = 0.dp),
        modifier = Modifier
            .fillMaxWidth()
            .border(1.dp, Border, RoundedCornerShape(16.dp))
    ) {
        Column(Modifier.padding(18.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                PulseDot(if (pc != null) Ok else Faint, pc != null)
                Spacer(Modifier.width(10.dp))
                Text(
                    pc?.name ?: "尚未连接",
                    style = MaterialTheme.typography.titleMedium
                )
                Spacer(Modifier.weight(1f))
                Pill(
                    when {
                        pc != null -> "已连接"
                        state.pendingOffer != null -> "配对中"
                        else -> "空闲"
                    },
                    when {
                        pc != null -> Ok to OkSoft
                        state.pendingOffer != null -> Warn to WarnSoft
                        else -> Muted to Track
                    }
                )
            }
            Spacer(Modifier.height(6.dp))
            Text(
                if (pc != null) {
                    val depthMs = (state.targetDepth * 1000.0 * Protocol.SAMPLES_PER_PACKET / Protocol.SAMPLE_RATE).toInt()
                    "${roleText(state.role)} · ${pc.address.hostAddress} · 目标缓冲 ${depthMs}ms"
                } else {
                    "点下方电脑即可发起连接，或在电脑上选择这台手机"
                },
                style = MaterialTheme.typography.bodySmall
            )

            if (pc != null && state.focusPaused) {
                Spacer(Modifier.height(10.dp))
                Surface(
                    color = WarnSoft,
                    shape = RoundedCornerShape(8.dp),
                    modifier = Modifier.fillMaxWidth()
                ) {
                    Text(
                        "来电或其他媒体正在使用音频，电脑声音已自动暂停。",
                        style = MaterialTheme.typography.bodySmall,
                        color = Color(0xFF8A5206),
                        modifier = Modifier.padding(horizontal = 10.dp, vertical = 8.dp)
                    )
                }
            }

            Spacer(Modifier.height(14.dp))

            Row(horizontalArrangement = Arrangement.spacedBy(22.dp)) {
                Stat("缓冲", if (pc != null) "${state.bufferMs.toInt()}" else "—", "ms")
                Stat("欠载/迟到", if (pc != null) "${state.underruns}/${state.latePackets}" else "—", "")
                if (pc != null && state.role == Protocol.ROLE_MIC) {
                    Stat("已发帧", "${state.sentFrames}", "")
                } else {
                    Stat("已收帧", if (pc != null) "${state.receivedFrames}" else "—", "")
                }
            }

            Spacer(Modifier.height(14.dp))

            MeterRow("电脑 → 手机", if (pc != null && roleHasSpeaker(state.role)) state.levelIn else 0f)
            Spacer(Modifier.height(8.dp))
            MeterRow("手机 → 电脑", if (pc != null && roleHasMic(state.role)) state.levelOut else 0f)

            if (pc != null) {
                Spacer(Modifier.height(14.dp))
                // 快捷角色切换
                Row(
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    modifier = Modifier.fillMaxWidth()
                ) {
                    val spkOn = roleHasSpeaker(state.role)
                    val micOn = roleHasMic(state.role)
                    ToggleChip(
                        label = "音响",
                        icon = Icons.Default.Speaker,
                        checked = spkOn,
                        modifier = Modifier.weight(1f),
                        onClick = {
                            val nextSpk = !spkOn
                            if (nextSpk || micOn) {
                                onChangeRole(roleFromFlags(nextSpk, micOn))
                            }
                        }
                    )
                    ToggleChip(
                        label = "麦克风",
                        icon = Icons.Default.Mic,
                        checked = micOn,
                        modifier = Modifier.weight(1f),
                        onClick = {
                            val nextMic = !micOn
                            if (spkOn || nextMic) {
                                onChangeRole(roleFromFlags(spkOn, nextMic))
                            }
                        }
                    )
                }
                Spacer(Modifier.height(8.dp))
                // 双向同步静音/闭麦
                Row(
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    modifier = Modifier.fillMaxWidth()
                ) {
                    MuteChip(
                        label = if (state.speakerMuted) "已静音" else "静音播放",
                        icon = if (state.speakerMuted) Icons.AutoMirrored.Filled.VolumeOff else Icons.AutoMirrored.Filled.VolumeUp,
                        muted = state.speakerMuted,
                        modifier = Modifier.weight(1f),
                        onClick = onToggleSpkMute
                    )
                    MuteChip(
                        label = if (state.micMuted) "已闭麦" else "闭麦",
                        icon = if (state.micMuted) Icons.Default.MicOff else Icons.Default.Mic,
                        muted = state.micMuted,
                        modifier = Modifier.weight(1f),
                        onClick = onToggleMicMute
                    )
                }

                Spacer(Modifier.height(12.dp))
                OutlinedButton(
                    onClick = onDisconnect,
                    modifier = Modifier.fillMaxWidth(),
                    shape = RoundedCornerShape(10.dp),
                    colors = ButtonDefaults.outlinedButtonColors(contentColor = Bad)
                ) {
                    Icon(Icons.Default.Close, null, Modifier.size(18.dp))
                    Spacer(Modifier.width(6.dp))
                    Text("断开连接")
                }
            }

            if (!micGranted) {
                Spacer(Modifier.height(12.dp))
                Surface(
                    color = WarnSoft,
                    shape = RoundedCornerShape(10.dp),
                    modifier = Modifier.fillMaxWidth()
                ) {
                    Column(Modifier.padding(12.dp)) {
                        Text(
                            "需要麦克风权限才能当麦克风用",
                            style = MaterialTheme.typography.bodyMedium,
                            color = Color(0xFF8A5206)
                        )
                        Spacer(Modifier.height(8.dp))
                        Button(
                            onClick = onRequestMic,
                            shape = RoundedCornerShape(8.dp),
                            colors = ButtonDefaults.buttonColors(containerColor = Accent)
                        ) { Text("授予权限") }
                    }
                }
            }
        }
    }
}

@Composable
private fun ToggleChip(
    label: String,
    icon: ImageVector,
    checked: Boolean,
    modifier: Modifier = Modifier,
    onClick: () -> Unit
) {
    Surface(
        color = if (checked) AccentSoft else Track,
        shape = RoundedCornerShape(10.dp),
        modifier = modifier
            .border(
                if (checked) 1.5.dp else 1.dp,
                if (checked) Accent else Border,
                RoundedCornerShape(10.dp)
            )
            .clip(RoundedCornerShape(10.dp))
            .clickable(onClick = onClick)
    ) {
        Row(
            modifier = Modifier.padding(vertical = 9.dp, horizontal = 10.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.Center
        ) {
            Icon(
                icon, null,
                tint = if (checked) Accent else Muted,
                modifier = Modifier.size(16.dp)
            )
            Spacer(Modifier.width(6.dp))
            Text(
                label,
                style = MaterialTheme.typography.labelMedium,
                color = if (checked) Accent else Muted
            )
        }
    }
}

@Composable
private fun MuteChip(
    label: String,
    icon: ImageVector,
    muted: Boolean,
    modifier: Modifier = Modifier,
    onClick: () -> Unit
) {
    Surface(
        color = if (muted) BadSoft else PageBg,
        shape = RoundedCornerShape(10.dp),
        modifier = modifier
            .border(
                1.dp,
                if (muted) Color(0xFFF0B9B9) else Border,
                RoundedCornerShape(10.dp)
            )
            .clip(RoundedCornerShape(10.dp))
            .clickable(onClick = onClick)
    ) {
        Row(
            modifier = Modifier.padding(vertical = 9.dp, horizontal = 10.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.Center
        ) {
            Icon(
                icon, null,
                tint = if (muted) Bad else Muted,
                modifier = Modifier.size(16.dp)
            )
            Spacer(Modifier.width(6.dp))
            Text(
                label,
                style = MaterialTheme.typography.labelMedium,
                color = if (muted) Bad else Muted
            )
        }
    }
}

@Composable
private fun AudioOptionsCard(
    micMode: String,
    audioFocusEnabled: Boolean,
    onSetMicMode: (String) -> Unit,
    onSetAudioFocus: (Boolean) -> Unit
) {
    Card(
        shape = RoundedCornerShape(14.dp),
        colors = CardDefaults.cardColors(containerColor = CardBg),
        elevation = CardDefaults.cardElevation(defaultElevation = 0.dp),
        modifier = Modifier
            .fillMaxWidth()
            .border(1.dp, Border, RoundedCornerShape(14.dp))
    ) {
        Column(Modifier.padding(16.dp)) {
            Text("音频选项", style = MaterialTheme.typography.titleSmall)
            Spacer(Modifier.height(10.dp))
            Text("麦克风采音模式", style = MaterialTheme.typography.bodySmall)
            Spacer(Modifier.height(6.dp))
            Row(
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                modifier = Modifier.fillMaxWidth()
            ) {
                ToggleChip(
                    label = "原始裸音",
                    icon = Icons.Default.Mic,
                    checked = micMode == Engine.MIC_MODE_RAW,
                    modifier = Modifier.weight(1f),
                    onClick = { onSetMicMode(Engine.MIC_MODE_RAW) }
                )
                ToggleChip(
                    label = "语音降噪（开会）",
                    icon = Icons.Default.Headphones,
                    checked = micMode == Engine.MIC_MODE_VOICE,
                    modifier = Modifier.weight(1f),
                    onClick = { onSetMicMode(Engine.MIC_MODE_VOICE) }
                )
            }
            Spacer(Modifier.height(10.dp))
            Row(
                verticalAlignment = Alignment.CenterVertically,
                modifier = Modifier.fillMaxWidth()
            ) {
                Column(Modifier.weight(1f)) {
                    Text("来电/其他媒体自动静音", style = MaterialTheme.typography.bodyMedium)
                    Text("接电话或刷短视频时自动暂停电脑声音", style = MaterialTheme.typography.bodySmall)
                }
                Switch(
                    checked = audioFocusEnabled,
                    onCheckedChange = onSetAudioFocus
                )
            }
        }
    }
}

private fun roleText(role: String): String = when (role) {
    Protocol.ROLE_SPEAKER -> "仅音响"
    Protocol.ROLE_MIC -> "仅麦克风"
    Protocol.ROLE_BOTH -> "麦克风 + 音响"
    else -> "—"
}

private fun roleFromFlags(speaker: Boolean, mic: Boolean): String = when {
    speaker && mic -> Protocol.ROLE_BOTH
    mic -> Protocol.ROLE_MIC
    else -> Protocol.ROLE_SPEAKER
}

private fun roleHasMic(role: String): Boolean =
    role == Protocol.ROLE_MIC || role == Protocol.ROLE_BOTH

private fun roleHasSpeaker(role: String): Boolean =
    role == Protocol.ROLE_SPEAKER || role == Protocol.ROLE_BOTH

@Composable
private fun PulseDot(color: Color, pulse: Boolean) {
    val transition = rememberInfiniteTransition(label = "dot")
    val alpha by transition.animateFloat(
        initialValue = 1f,
        targetValue = if (pulse) 0.35f else 1f,
        animationSpec = infiniteRepeatable(tween(1200), RepeatMode.Reverse),
        label = "alpha"
    )
    Box(
        Modifier
            .size(10.dp)
            .clip(CircleShape)
            .background(color)
            .alpha(alpha)
    )
}

@Composable
private fun Pill(text: String, colors: Pair<Color, Color>) {
    Box(
        Modifier
            .clip(RoundedCornerShape(10.dp))
            .background(colors.second)
            .padding(horizontal = 9.dp, vertical = 3.dp)
    ) {
        Text(text, style = MaterialTheme.typography.labelMedium, color = colors.first)
    }
}

@Composable
private fun Stat(key: String, value: String, unit: String) {
    Column {
        Text(key, style = MaterialTheme.typography.bodySmall)
        Spacer(Modifier.height(2.dp))
        Row(verticalAlignment = Alignment.Bottom) {
            Text(value, style = MaterialTheme.typography.titleMedium)
            if (unit.isNotEmpty()) {
                Spacer(Modifier.width(3.dp))
                Text(unit, style = MaterialTheme.typography.bodySmall)
            }
        }
    }
}

@Composable
private fun MeterRow(label: String, level: Float) {
    Column {
        Text(label, style = MaterialTheme.typography.bodySmall)
        Spacer(Modifier.height(5.dp))
        LinearProgressIndicator(
            progress = { level.coerceIn(0f, 1f) },
            modifier = Modifier
                .fillMaxWidth()
                .height(6.dp)
                .clip(CircleShape),
            color = if (level > 0.92f) Warn else Ok,
            trackColor = Track,
            drawStopIndicator = {}
        )
    }
}

@Composable
private fun BluetoothWarning() {
    Surface(
        color = WarnSoft,
        shape = RoundedCornerShape(12.dp),
        modifier = Modifier
            .fillMaxWidth()
            .border(1.dp, Color(0xFFF3D9A8), RoundedCornerShape(12.dp))
    ) {
        Row(Modifier.padding(14.dp), verticalAlignment = Alignment.Top) {
            Icon(Icons.Default.Headphones, null, tint = Color(0xFF8A5206))
            Spacer(Modifier.width(10.dp))
            Text(
                "手机连着蓝牙耳机。开启麦克风会让蓝牙从 A2DP 切到 HFP，" +
                    "音响方向的音质会掉到 8/16 kHz 单声道。",
                style = MaterialTheme.typography.bodyMedium,
                color = Color(0xFF8A5206)
            )
        }
    }
}

@Composable
private fun SectionTitle(title: String, count: Int, onManualClick: () -> Unit) {
    Row(
        verticalAlignment = Alignment.CenterVertically,
        modifier = Modifier.fillMaxWidth()
    ) {
        Text(title, style = MaterialTheme.typography.titleSmall)
        Spacer(Modifier.width(8.dp))
        if (count > 0) {
            Text("$count 台在线", style = MaterialTheme.typography.bodySmall)
        }
        Spacer(Modifier.weight(1f))
        TextButton(
            onClick = onManualClick,
            contentPadding = PaddingValues(horizontal = 8.dp, vertical = 2.dp)
        ) {
            Icon(Icons.Default.Add, null, tint = Accent, modifier = Modifier.size(16.dp))
            Spacer(Modifier.width(3.dp))
            Text("手动连接 IP", color = Accent, style = MaterialTheme.typography.labelMedium)
        }
    }
}

@Composable
private fun PcRow(
    pc: PcDevice,
    connected: Boolean,
    busy: Boolean,
    onConnect: () -> Unit,
    onRevokeTrust: () -> Unit
) {
    Card(
        shape = RoundedCornerShape(14.dp),
        colors = CardDefaults.cardColors(containerColor = CardBg),
        elevation = CardDefaults.cardElevation(defaultElevation = 0.dp),
        modifier = Modifier
            .fillMaxWidth()
            .border(
                if (connected) 1.5.dp else 1.dp,
                if (connected) Accent else Border,
                RoundedCornerShape(14.dp)
            )
    ) {
        Column(Modifier.padding(14.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Box(
                    Modifier
                        .size(36.dp)
                        .clip(RoundedCornerShape(10.dp))
                        .background(if (connected) AccentSoft else Track),
                    contentAlignment = Alignment.Center
                ) {
                    Icon(
                        Icons.Default.Computer, null,
                        tint = if (connected) Accent else Muted,
                        modifier = Modifier.size(20.dp)
                    )
                }
                Spacer(Modifier.width(12.dp))
                Column(Modifier.weight(1f)) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(pc.name, style = MaterialTheme.typography.titleSmall)
                        if (pc.trusted) {
                            Spacer(Modifier.width(6.dp))
                            Pill("已信任", Ok to OkSoft)
                        }
                    }
                    Text(pc.address.hostAddress ?: "", style = MaterialTheme.typography.bodySmall)
                }
                if (connected) {
                    Pill("已连接", Ok to OkSoft)
                } else {
                    Button(
                        onClick = onConnect,
                        enabled = !busy,
                        shape = RoundedCornerShape(8.dp),
                        contentPadding = PaddingValues(horizontal = 14.dp, vertical = 6.dp),
                        colors = ButtonDefaults.buttonColors(containerColor = Accent)
                    ) {
                        Text("连接")
                    }
                }
            }
            if (pc.trusted && !connected) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.End
                ) {
                    TextButton(
                        onClick = onRevokeTrust,
                        contentPadding = PaddingValues(horizontal = 6.dp, vertical = 0.dp)
                    ) {
                        Text("取消信任", color = Muted, style = MaterialTheme.typography.bodySmall)
                    }
                }
            }
        }
    }
}

@Composable
private fun EmptyPcs(onManualClick: () -> Unit) {
    Column(
        Modifier
            .fillMaxWidth()
            .padding(vertical = 22.dp),
        horizontalAlignment = Alignment.CenterHorizontally
    ) {
        Icon(Icons.Default.Computer, null, tint = Faint, modifier = Modifier.size(38.dp))
        Spacer(Modifier.height(8.dp))
        Text("还没有发现电脑", style = MaterialTheme.typography.titleSmall)
        Spacer(Modifier.height(4.dp))
        Text(
            "确保电脑已运行 SoundBridge 且在同一局域网；\n若路由器禁用广播，可手动输入电脑 IP 连接。",
            style = MaterialTheme.typography.bodySmall,
            textAlign = TextAlign.Center
        )
        Spacer(Modifier.height(10.dp))
        OutlinedButton(
            onClick = onManualClick,
            shape = RoundedCornerShape(9.dp)
        ) {
            Text("手动输入电脑 IP", color = Accent)
        }
    }
}

@Composable
private fun TipsCard() {
    Surface(
        color = CardBg,
        shape = RoundedCornerShape(12.dp),
        modifier = Modifier
            .fillMaxWidth()
            .border(1.dp, Border, RoundedCornerShape(12.dp))
    ) {
        Column(Modifier.padding(14.dp)) {
            Text("提示", style = MaterialTheme.typography.labelMedium)
            Spacer(Modifier.height(6.dp))
            Text(
                "· 已信任的电脑再次连接免弹窗，也可随时取消信任\n" +
                    "· 插着 USB 时可开「USB 共享网络」并切到极速档，延迟最低\n" +
                    "· 息屏不会断流，可在通知栏一键断开退出",
                style = MaterialTheme.typography.bodySmall
            )
        }
    }
}

@Composable
private fun ManualIpDialog(
    initialIp: String,
    onConfirm: (String) -> Unit,
    onDismiss: () -> Unit
) {
    var ip by remember { mutableStateOf(initialIp) }
    AlertDialog(
        onDismissRequest = onDismiss,
        shape = RoundedCornerShape(18.dp),
        containerColor = CardBg,
        title = { Text("手动连接电脑", style = MaterialTheme.typography.titleMedium) },
        text = {
            Column {
                Text(
                    "输入电脑端侧栏显示的局域网 IP 地址（端口固定 UDP 47120）：",
                    style = MaterialTheme.typography.bodySmall
                )
                Spacer(Modifier.height(10.dp))
                OutlinedTextField(
                    value = ip,
                    onValueChange = { ip = it },
                    singleLine = true,
                    placeholder = { Text("例如 192.168.1.100") },
                    modifier = Modifier.fillMaxWidth()
                )
            }
        },
        confirmButton = {
            Button(
                onClick = { onConfirm(ip.trim()) },
                enabled = ip.trim().isNotEmpty(),
                shape = RoundedCornerShape(10.dp),
                colors = ButtonDefaults.buttonColors(containerColor = Accent)
            ) { Text("探测连接") }
        },
        dismissButton = {
            TextButton(onClick = onDismiss) { Text("取消", color = Muted) }
        }
    )
}

@Composable
private fun PairDialog(offer: PairOffer, onAccept: (Boolean) -> Unit, onReject: () -> Unit) {
    var rememberPc by remember { mutableStateOf(true) }
    AlertDialog(
        onDismissRequest = onReject,
        shape = RoundedCornerShape(18.dp),
        containerColor = CardBg,
        title = { Text("电脑请求连接", style = MaterialTheme.typography.titleMedium) },
        text = {
            Column {
                Text(offer.pcName, style = MaterialTheme.typography.bodyLarge)
                Spacer(Modifier.height(10.dp))
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Icon(
                        when (offer.role) {
                            Protocol.ROLE_MIC -> Icons.Default.Mic
                            Protocol.ROLE_BOTH -> Icons.Default.Headphones
                            else -> Icons.Default.Speaker
                        },
                        null, tint = Accent, modifier = Modifier.size(20.dp)
                    )
                    Spacer(Modifier.width(8.dp))
                    Text("角色：${roleText(offer.role)}")
                }
                Spacer(Modifier.height(12.dp))
                Surface(
                    color = PageBg,
                    shape = RoundedCornerShape(10.dp),
                    modifier = Modifier.fillMaxWidth()
                ) {
                    Column(
                        Modifier.padding(12.dp),
                        horizontalAlignment = Alignment.CenterHorizontally
                    ) {
                        Text("配对码", style = MaterialTheme.typography.bodySmall)
                        Text(
                            offer.code,
                            style = MaterialTheme.typography.titleLarge,
                            color = Accent
                        )
                    }
                }
                Spacer(Modifier.height(8.dp))
                Text(
                    "和电脑屏幕上显示的配对码一致再接受。",
                    style = MaterialTheme.typography.bodySmall
                )
                Spacer(Modifier.height(6.dp))
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    modifier = Modifier
                        .fillMaxWidth()
                        .clip(RoundedCornerShape(8.dp))
                        .clickable { rememberPc = !rememberPc }
                ) {
                    Checkbox(checked = rememberPc, onCheckedChange = { rememberPc = it })
                    Text("记住这台电脑（下次免确认）", style = MaterialTheme.typography.bodyMedium)
                }
            }
        },
        confirmButton = {
            Button(
                onClick = { onAccept(rememberPc) },
                shape = RoundedCornerShape(10.dp),
                colors = ButtonDefaults.buttonColors(containerColor = Accent)
            ) { Text("接受") }
        },
        dismissButton = {
            TextButton(onClick = onReject) { Text("拒绝", color = Muted) }
        }
    )
}
