import java.util.Properties

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
}

// 优先从私有目录或本地 signing.properties 加载固定发布签名与可选更新源，
// 源码仓库本身不包含任何私密签名或个人服务器地址。
val signingProps = Properties()
val signingFile = listOf(
    rootProject.file("../../private/soundbridge/signing.properties"),
    rootProject.file("signing.properties")
).firstOrNull { it.isFile }
if (signingFile != null) {
    signingFile.inputStream().use { signingProps.load(it) }
}

fun resolveUpdateManifestUrl(): String {
    System.getenv("SOUNDBRIDGE_UPDATE_URL")?.trim()?.takeIf { it.isNotEmpty() }?.let { return it }
    signingProps.getProperty("updateManifestUrl")?.trim()?.takeIf { it.isNotEmpty() }?.let { return it }
    val localReleaseFiles = listOf(
        rootProject.file("../release.local.json"),
        rootProject.file("../../private/soundbridge/release.local.json")
    )
    for (f in localReleaseFiles) {
        if (f.isFile) {
            val txt = f.readText(Charsets.UTF_8)
            val m = Regex(""""base_url"\s*:\s*"([^"]+)"""").find(txt)
            val base = m?.groupValues?.getOrNull(1)?.trim()?.trimEnd('/')
            if (!base.isNullOrEmpty()) {
                return "$base/latest.json"
            }
        }
    }
    return ""
}

val updateManifestUrl = resolveUpdateManifestUrl()

android {
    namespace = "com.soundbridge.app"
    compileSdk = 35

    defaultConfig {
        applicationId = "com.soundbridge.app"
        minSdk = 26
        targetSdk = 35
        versionCode = 3
        versionName = "0.3.0"
        buildConfigField(
            "String",
            "UPDATE_MANIFEST_URL",
            "\"${updateManifestUrl.replace("\\", "\\\\").replace("\"", "\\\"")}\""
        )
    }

    signingConfigs {
        val ksPath = System.getenv("SOUNDBRIDGE_KEYSTORE_PATH")
            ?: signingProps.getProperty("storeFile")
        val ksPass = System.getenv("SOUNDBRIDGE_KEYSTORE_PASS")
            ?: signingProps.getProperty("storePassword")
        val kAlias = System.getenv("SOUNDBRIDGE_KEY_ALIAS")
            ?: signingProps.getProperty("keyAlias")
            ?: "soundbridge"
        val kPass = System.getenv("SOUNDBRIDGE_KEY_PASS")
            ?: signingProps.getProperty("keyPassword")
            ?: ksPass
        if (!ksPath.isNullOrBlank() && !ksPass.isNullOrBlank() && file(ksPath).isFile) {
            create("release") {
                storeFile = file(ksPath)
                storePassword = ksPass
                keyAlias = kAlias
                keyPassword = kPass
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            signingConfig = signingConfigs.findByName("release")
                ?: signingConfigs.getByName("debug")
        }
    }

    buildFeatures {
        compose = true
        buildConfig = true
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions {
        jvmTarget = "17"
    }
    packaging {
        resources.excludes += "/META-INF/{AL2.0,LGPL2.1}"
    }
}

dependencies {
    val composeBom = platform("androidx.compose:compose-bom:2024.10.01")
    implementation(composeBom)
    implementation("androidx.core:core-ktx:1.13.1")
    implementation("androidx.lifecycle:lifecycle-runtime-ktx:2.8.7")
    implementation("androidx.lifecycle:lifecycle-runtime-compose:2.8.7")
    implementation("androidx.activity:activity-compose:1.9.3")
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.ui:ui-graphics")
    implementation("androidx.compose.ui:ui-tooling-preview")
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.material:material-icons-extended")
    debugImplementation("androidx.compose.ui:ui-tooling")
}
