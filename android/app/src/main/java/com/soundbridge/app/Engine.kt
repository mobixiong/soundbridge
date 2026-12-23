package com.soundbridge.app

import android.content.Context
import android.media.AudioAttributes
import android.media.AudioFocusRequest
import android.media.AudioManager
import android.net.wifi.WifiManager
import android.os.Build
import android.os.Process
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import org.json.JSONArray
import org.json.JSONObject
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetAddress
import java.net.InetSocketAddress
import java.util.UUID
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.atomic.AtomicLong
import kotlin.concurrent.thread
import kotlin.math.abs

data class PcDevice(
    val id: String,
    val name: String,
    val address: InetAddress,
    val lastSeen: Long,
    val trusted: Boolean = false
) {
    val online: Boolean get() = System.currentTimeMillis() - lastSeen < 4000
}

data class PairOffer(
    val pcId: String,
    val pcName: String,
    val address: InetAddress,
    val role: String,
    val code: String,
    val newToken: String = "",
    val targetDepth: Int = 4,
    val receivedAt: Long = System.currentTimeMillis()
)

data class UiState(
    val pcs: List<PcDevice> = emptyList(),
    val connectedPc: PcDevice? = null,
    val role: String = "",
    val pendingOffer: PairOffer? = null,
    val bluetooth: Boolean = false,
    val outputRoute: String = "手机扬声器",
    val speakerMuted: Boolean = false,
    val micMuted: Boolean = false,
    val focusPaused: Boolean = false,
    val micMode: String = "raw",
    val audioFocusEnabled: Boolean = true,
    val targetDepth: Int = 4,
    val manualPcIp: String = "",
    val rttMs: Double = 0.0,
    val bufferMs: Double = 0.0,
    val underruns: Int = 0,
    val latePackets: Int = 0,
    val receivedFrames: Long = 0,
    val sentFrames: Long = 0,
    val levelIn: Float = 0f,
    val levelOut: Float = 0f,
    val micGranted: Boolean = false,
    val updateOffer: UpdateOffer? = null
)

/**
 * 进程级单实例持有者：防止点击通知栏重建 Activity、横竖屏切换或切后台时
 * 产生双 Engine 抢占 UDP 47120 或意外切断音频链路。
 */
object EngineHolder {
    @Volatile private var instance: Engine? = null

    fun get(context: Context): Engine {
        return instance ?: synchronized(this) {
            instance ?: Engine(context.applicationContext).also { instance = it }
        }
    }

    fun stopAll() {
        synchronized(this) {
            instance?.stop()
        }
    }
}

class Engine(private val context: Context) {

    private val prefs = context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
    private val _state = MutableStateFlow(UiState())
    val state: StateFlow<UiState> = _state.asStateFlow()

    private val phoneId: String = loadOrCreatePhoneId(prefs)
    private val phoneName: String = "${Build.MANUFACTURER} ${Build.MODEL}"
    private val model: String = Build.MODEL

    @Volatile private var socket: DatagramSocket? = null
    @Volatile private var running = false
    private var multicastLock: WifiManager.MulticastLock? = null

    private val player = AudioPlayer()
    private val recorder = AudioRecorder()
    private val audioLock = Any()
    private val silenceMicFrame = ByteArray(Protocol.SAMPLES_PER_PACKET * 2)

    // 持久化配置与信任列表
    private val trustedPcs = ConcurrentHashMap<String, String>() // pcId -> token
    private val manualPcHosts = CopyOnWriteArrayList<String>()
    @Volatile private var micMode: String = prefs.getString(KEY_MIC_MODE, MIC_MODE_RAW) ?: MIC_MODE_RAW
    @Volatile private var audioFocusEnabled: Boolean = prefs.getBoolean(KEY_AUDIO_FOCUS, true)
    @Volatile private var micMuted: Boolean = false
    @Volatile private var speakerMuted: Boolean = false

    private val pcs = ConcurrentHashMap<String, PcDevice>()
    @Volatile private var connected: PcDevice? = null
    @Volatile private var role: String = ""
    @Volatile private var lastRejectedKey: String = ""
    @Volatile private var lastRejectedAt: Long = 0L

    private val sendSeq = AtomicInteger(0)
    private val audioSendSeq = AtomicInteger(0)
    private val receivedFrames = AtomicLong(0)
    private val sentFrames = AtomicLong(0)
    @Volatile private var levelIn: Float = 0f
    @Volatile private var levelOut: Float = 0f
    @Volatile private var lastAudioInAt: Long = 0L
    @Volatile private var lastAudioOutAt: Long = 0L

    private var playThread: Thread? = null
    private var recordThread: Thread? = null

    private val ctrlExecutor: ExecutorService = Executors.newSingleThreadExecutor { r ->
        Thread(r, "sb-ctrl").apply { isDaemon = true }
    }

    private val audioManager =
        context.getSystemService(Context.AUDIO_SERVICE) as AudioManager
    private var focusRequest: AudioFocusRequest? = null

    private val focusListener = AudioManager.OnAudioFocusChangeListener { change ->
        when (change) {
            AudioManager.AUDIOFOCUS_LOSS,
            AudioManager.AUDIOFOCUS_LOSS_TRANSIENT -> {
                player.focusPaused = true
                player.volumeScale = 1.0f
                publish()
            }
            AudioManager.AUDIOFOCUS_LOSS_TRANSIENT_CAN_DUCK -> {
                player.focusPaused = false
                player.volumeScale = 0.25f
                publish()
            }
            AudioManager.AUDIOFOCUS_GAIN -> {
                player.focusPaused = false
                player.volumeScale = 1.0f
                publish()
            }
        }
    }

    init {
        loadTrustedPcs()
        loadManualHosts()
        if (micMode != MIC_MODE_RAW && micMode != MIC_MODE_VOICE) {
            micMode = MIC_MODE_RAW
        }
        publish()
    }

    // ------------------------------------------------------------ 持久化

    private fun loadTrustedPcs() {
        try {
            val raw = prefs.getString(KEY_TRUSTED_PCS, null) ?: return
            val obj = JSONObject(raw)
            val keys = obj.keys()
            while (keys.hasNext()) {
                val pcId = keys.next()
                val token = obj.optString(pcId, "")
                if (token.isNotEmpty()) {
                    trustedPcs[pcId] = token
                }
            }
        } catch (_: Exception) {}
    }

    private fun saveTrustedPcs() {
        try {
            val obj = JSONObject()
            for ((pcId, token) in trustedPcs) {
                obj.put(pcId, token)
            }
            prefs.edit().putString(KEY_TRUSTED_PCS, obj.toString()).apply()
        } catch (_: Exception) {}
    }

    private fun loadManualHosts() {
        try {
            val raw = prefs.getString(KEY_MANUAL_HOSTS, null) ?: return
            val arr = JSONArray(raw)
            for (i in 0 until arr.length()) {
                val ip = arr.optString(i, "").trim()
                if (ip.isNotEmpty() && !manualPcHosts.contains(ip)) {
                    manualPcHosts.add(ip)
                }
            }
        } catch (_: Exception) {}
    }

    private fun saveManualHosts() {
        try {
            val arr = JSONArray()
            for (ip in manualPcHosts.take(6)) {
                arr.put(ip)
            }
            prefs.edit().putString(KEY_MANUAL_HOSTS, arr.toString()).apply()
        } catch (_: Exception) {}
    }

    // ------------------------------------------------------------ 生命周期

    fun isActive(): Boolean = connected != null || _state.value.pendingOffer != null

    fun start() {
        synchronized(audioLock) {
            if (running) return
            running = true
            try {
                val s = DatagramSocket(null)
                s.reuseAddress = true
                s.broadcast = true
                s.receiveBufferSize = 1 shl 20
                s.sendBufferSize = 1 shl 20
                s.bind(InetSocketAddress(Protocol.PORT))
                s.soTimeout = 250
                socket = s
            } catch (_: Exception) {
                running = false
                return
            }
            acquireMulticastLock()
            thread(name = "sb-hello", isDaemon = true) { helloLoop() }
            thread(name = "sb-recv", isDaemon = true) { recvLoop() }
            thread(name = "sb-stats", isDaemon = true) { statsLoop() }
            thread(name = "sb-ui", isDaemon = true) { uiLoop() }
        }
        publish()
        syncNotification()
    }

    fun stop() {
        val pcToNotify = connected
        val pendingToReject = _state.value.pendingOffer
        val sock = socket
        running = false
        socket = null
        connected = null
        role = ""
        resetMeters()
        _state.update { it.copy(pendingOffer = null) }
        if (sock != null && (pcToNotify != null || pendingToReject != null)) {
            val future = ctrlExecutor.submit {
                try {
                    pendingToReject?.let {
                        sendRaw(sock, it.address, Protocol.T_PAIR_REJECT, ByteArray(0))
                    }
                    pcToNotify?.let {
                        sendRaw(sock, it.address, Protocol.T_BYE, ByteArray(0))
                        sendRaw(sock, it.address, Protocol.T_BYE, ByteArray(0))
                    }
                } catch (_: Exception) {}
                try { sock.close() } catch (_: Exception) {}
            }
            try {
                future.get(300, TimeUnit.MILLISECONDS)
            } catch (_: Exception) {
                try { sock.close() } catch (_: Exception) {}
            }
        } else {
            try { sock?.close() } catch (_: Exception) {}
        }
        teardownAudio()
        releaseMulticastLock()
        publish()
    }

    fun syncNotification() {
        val pc = connected
        val r = role
        if (pc == null) {
            BridgeService.update(context, "等待电脑连接", microphone = false)
        } else {
            val hasMic = r == Protocol.ROLE_MIC || r == Protocol.ROLE_BOTH
            val label = when (r) {
                Protocol.ROLE_SPEAKER -> "仅音响"
                Protocol.ROLE_MIC -> "仅麦克风"
                Protocol.ROLE_BOTH -> "麦克风 + 音响"
                else -> "已连接"
            }
            BridgeService.update(context, "已连接 ${pc.name}（$label）", microphone = hasMic)
        }
    }

    private fun acquireMulticastLock() {
        try {
            val wm = context.applicationContext
                .getSystemService(Context.WIFI_SERVICE) as WifiManager
            multicastLock = wm.createMulticastLock("soundbridge").apply {
                setReferenceCounted(false)
                acquire()
            }
        } catch (_: Exception) {}
    }

    private fun releaseMulticastLock() {
        try { multicastLock?.release() } catch (_: Exception) {}
        multicastLock = null
    }

    private fun requestAudioFocusLocked() {
        if (!audioFocusEnabled) return
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            if (focusRequest == null) {
                val attrs = AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_MEDIA)
                    .setContentType(AudioAttributes.CONTENT_TYPE_MOVIE)
                    .build()
                focusRequest = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN)
                    .setAudioAttributes(attrs)
                    .setOnAudioFocusChangeListener(focusListener)
                    .setAcceptsDelayedFocusGain(true)
                    .build()
            }
            try {
                val res = audioManager.requestAudioFocus(focusRequest!!)
                player.focusPaused = (res != AudioManager.AUDIOFOCUS_REQUEST_GRANTED)
                player.volumeScale = 1.0f
            } catch (_: Exception) {}
        }
    }

    private fun abandonAudioFocusLocked() {
        player.focusPaused = false
        player.volumeScale = 1.0f
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            focusRequest?.let { req ->
                try {
                    audioManager.abandonAudioFocusRequest(req)
                } catch (_: Exception) {}
            }
        }
    }

    private fun resetMeters() {
        receivedFrames.set(0)
        sentFrames.set(0)
        levelIn = 0f
        levelOut = 0f
        lastAudioInAt = 0L
        lastAudioOutAt = 0L
    }

    // ------------------------------------------------------------ 发现

    private fun helloPayload(): ByteArray {
        return JSONObject().apply {
            put("id", phoneId)
            put("name", phoneName)
            put("model", model)
            put("bluetooth", AudioPlayer.hasBluetoothOutput(audioManager))
            put("output_route", AudioPlayer.outputRouteName(audioManager))
            put("app_version", BuildConfig.VERSION_NAME)
            put("app_version_code", BuildConfig.VERSION_CODE)
        }.toString().toByteArray(Charsets.UTF_8)
    }

    private fun helloLoop() {
        while (running) {
            val json = helloPayload()
            broadcast(Protocol.T_HELLO_PHONE, json)
            val targets = LinkedHashSet<InetAddress>()
            connected?.let { targets.add(it.address) }
            pcs.values.filter { it.online }.forEach { targets.add(it.address) }
            for (host in manualPcHosts) {
                try {
                    targets.add(InetAddress.getByName(host))
                } catch (_: Exception) {}
            }
            for (addr in targets) {
                sendTo(addr, Protocol.T_HELLO_PHONE, json)
            }
            pruneOffline()
            publish()
            try { Thread.sleep(1000) } catch (_: InterruptedException) {}
        }
    }

    private fun pruneOffline() {
        val now = System.currentTimeMillis()
        val dead = pcs.values.filter { now - it.lastSeen > 6000 }.map { it.id }
        dead.forEach { pcs.remove(it) }

        var disconnectedNow = false
        connected?.let { c ->
            if (now - c.lastSeen > 5000) {
                connected = null
                role = ""
                resetMeters()
                teardownAudio()
                disconnectedNow = true
            }
        }
        val pending = _state.value.pendingOffer
        if (pending != null) {
            val pcSeen = pcs[pending.pcId]?.lastSeen ?: pending.receivedAt
            if (now - pending.receivedAt > 30_000 || now - pcSeen > 6000) {
                _state.update { cur ->
                    if (cur.pendingOffer?.code == pending.code) cur.copy(pendingOffer = null) else cur
                }
            }
        }
        if (disconnectedNow) {
            syncNotification()
        }
    }

    // ------------------------------------------------------------ 收包

    private fun recvLoop() {
        val buf = ByteArray(2048)
        while (running) {
            val s = socket ?: break
            val packet = DatagramPacket(buf, buf.size)
            try {
                s.receive(packet)
            } catch (_: java.net.SocketTimeoutException) {
                continue
            } catch (_: Exception) {
                if (running) continue else break
            }
            val frame = Protocol.unpack(packet.data, packet.length) ?: continue
            when (frame.type) {
                Protocol.T_HELLO_PC -> onHelloPc(frame.payload, packet.address)
                Protocol.T_PAIR_OFFER -> onPairOffer(frame.payload, packet.address)
                Protocol.T_PAIR_ACCEPT -> onPairResult(true, packet.address)
                Protocol.T_PAIR_REJECT -> onPairResult(false, packet.address)
                Protocol.T_AUDIO -> onAudio(packet.address, frame.seq, frame.payload)
                Protocol.T_PING -> {
                    touchConnected(packet.address)
                    sendTo(packet.address, Protocol.T_PONG, ByteArray(0), frame.tsMs)
                }
                Protocol.T_CONTROL -> onControl(packet.address, frame.payload)
                Protocol.T_BYE -> onBye(packet.address)
            }
        }
    }

    private fun touchConnected(addr: InetAddress) {
        val c = connected ?: return
        if (c.address == addr) {
            val now = System.currentTimeMillis()
            connected = c.copy(lastSeen = now)
            pcs[c.id]?.let { pcs[c.id] = it.copy(lastSeen = now) }
        }
    }

    private fun onHelloPc(payload: ByteArray, addr: InetAddress) {
        val obj = runCatching { JSONObject(String(payload, Charsets.UTF_8)) }.getOrNull() ?: return
        val id = obj.optString("id", addr.hostAddress ?: return)
        val now = System.currentTimeMillis()
        val isTrusted = trustedPcs.containsKey(id)
        val dev = PcDevice(id, obj.optString("name", "电脑"), addr, now, trusted = isTrusted)
        pcs[id] = dev
        connected?.let {
            if (it.id == id || it.address == addr) {
                connected = it.copy(name = dev.name, address = addr, lastSeen = now, trusted = isTrusted)
            }
        }
        publish()
    }

    private fun onPairOffer(payload: ByteArray, addr: InetAddress) {
        val obj = runCatching { JSONObject(String(payload, Charsets.UTF_8)) }.getOrNull() ?: return
        val roleValue = obj.optString("role", Protocol.ROLE_SPEAKER)
        if (roleValue !in VALID_ROLES) {
            sendPairReject(addr)
            return
        }
        val pcId = obj.optString("pc_id", "")
        val code = obj.optString("code", "")
        val key = "$pcId:$code"

        if (key == lastRejectedKey && System.currentTimeMillis() - lastRejectedAt < 15_000) {
            sendPairReject(addr)
            return
        }
        if (connected != null) {
            sendPairReject(addr)
            return
        }

        val depth = obj.optInt("target_depth", player.targetDepth)
        val trustToken = obj.optString("trust_token", "")
        val newToken = obj.optString("new_token", "")
        val offer = PairOffer(
            pcId = pcId,
            pcName = obj.optString("pc_name", "电脑"),
            address = addr,
            role = roleValue,
            code = code,
            newToken = newToken,
            targetDepth = depth,
            receivedAt = System.currentTimeMillis()
        )

        // 若该电脑在已信任列表中且令牌匹配，免弹窗直接连接。
        val savedToken = trustedPcs[pcId]
        if (savedToken != null && trustToken.isNotEmpty() && savedToken == trustToken) {
            if (obj.has("mic_muted")) micMuted = obj.optBoolean("mic_muted", false)
            if (obj.has("speaker_muted")) {
                speakerMuted = obj.optBoolean("speaker_muted", false)
                player.muted = speakerMuted
            }
            _state.update { it.copy(pendingOffer = null) }
            ctrlExecutor.execute {
                acceptOfferLocked(offer, remember = true, tokenToReturn = savedToken)
            }
            return
        }

        val existing = _state.value.pendingOffer
        if (existing != null && existing.pcId == pcId && existing.code == code) {
            _state.update { cur ->
                val po = cur.pendingOffer
                if (po != null && po.code == code) {
                    cur.copy(pendingOffer = po.copy(receivedAt = System.currentTimeMillis()))
                } else cur
            }
            return
        }
        _state.update { it.copy(pendingOffer = offer) }
    }

    private fun onPairResult(accepted: Boolean, addr: InetAddress) {
        if (!accepted) {
            _state.update { cur ->
                val pending = cur.pendingOffer
                if (pending == null || pending.address == addr) {
                    cur.copy(pendingOffer = null)
                } else cur
            }
            if (connected?.address == addr) {
                connected = null
                role = ""
                resetMeters()
                teardownAudio()
                syncNotification()
            }
            publish()
        }
    }

    private fun onAudio(addr: InetAddress, seq: Int, payload: ByteArray) {
        val c = connected ?: return
        if (c.address != addr) return
        touchConnected(addr)
        if (role != Protocol.ROLE_SPEAKER && role != Protocol.ROLE_BOTH) return
        if (player.push(seq, payload)) {
            receivedFrames.incrementAndGet()
            levelIn = if (player.muted || player.focusPaused) 0f else (levelIn * 0.6f + levelOf(payload) * 0.4f)
            lastAudioInAt = System.currentTimeMillis()
        }
    }

    private fun onControl(addr: InetAddress, payload: ByteArray) {
        val obj = runCatching { JSONObject(String(payload, Charsets.UTF_8)) }.getOrNull() ?: return
        val cmd = obj.optString("cmd")
        if (cmd == "update_available") {
            val ver = obj.optString("version", "")
            val code = obj.optInt("version_code", 0)
            val port = obj.optInt("port", 0)
            val host = addr.hostAddress ?: return
            if (ver.isNotEmpty() && port in 1..65535 && Updater.isNewer(ver, code)) {
                val lanOffer = UpdateOffer(
                    version = ver,
                    versionCode = code,
                    url = "http://$host:$port/apk",
                    fallbackUrl = _state.value.updateOffer?.url?.takeIf { it.startsWith("https://") } ?: "",
                    sha256 = obj.optString("sha256", "").lowercase(),
                    size = obj.optLong("size", 0L),
                    notes = obj.optString("notes", ""),
                    fromLan = true
                )
                setUpdateOffer(lanOffer)
            }
            return
        }
        if (cmd == "revoke_trust") {
            val targetPc = pcs.values.firstOrNull { it.address == addr } ?: connected?.takeIf { it.address == addr }
            if (targetPc != null) {
                trustedPcs.remove(targetPc.id)
                saveTrustedPcs()
                pcs[targetPc.id] = targetPc.copy(trusted = false)
                if (connected?.id == targetPc.id) {
                    connected = connected?.copy(trusted = false)
                }
                publish()
            }
            return
        }
        val c = connected ?: return
        if (c.address != addr) return
        touchConnected(addr)
        when (cmd) {
            "role" -> {
                val newRole = obj.optString("role", "")
                if (newRole in VALID_ROLES && newRole != role) {
                    role = newRole
                    if (newRole == Protocol.ROLE_SPEAKER) levelOut = 0f
                    if (newRole == Protocol.ROLE_MIC) levelIn = 0f
                    ctrlExecutor.execute {
                        applyRole()
                        syncNotification()
                        publish()
                    }
                }
            }
            "config" -> {
                val depth = obj.optInt("target_depth", -1)
                if (depth in 1..24) {
                    player.setTargetDepth(depth)
                    publish()
                }
            }
            "mute" -> {
                if (obj.has("speaker_muted")) {
                    speakerMuted = obj.optBoolean("speaker_muted", false)
                    player.muted = speakerMuted
                }
                if (obj.has("mic_muted")) {
                    micMuted = obj.optBoolean("mic_muted", false)
                }
                publish()
            }
            "bye" -> onBye(addr)
        }
    }

    private fun onBye(addr: InetAddress) {
        val c = connected
        if (c != null && c.address != addr) return
        connected = null
        role = ""
        resetMeters()
        _state.update { cur ->
            val clearPending = cur.pendingOffer?.address == addr
            if (clearPending) cur.copy(pendingOffer = null) else cur
        }
        teardownAudio()
        syncNotification()
        publish()
    }

    // ------------------------------------------------------------ 用户操作（UI 调用）

    fun accept(remember: Boolean = true) {
        val offer = _state.value.pendingOffer ?: return
        _state.update { it.copy(pendingOffer = null) }
        ctrlExecutor.execute {
            acceptOfferLocked(offer, remember = remember, tokenToReturn = offer.newToken)
        }
    }

    private fun acceptOfferLocked(offer: PairOffer, remember: Boolean, tokenToReturn: String) {
        if (!running || connected != null) return
        val now = System.currentTimeMillis()
        var isTrusted = trustedPcs.containsKey(offer.pcId)
        if (remember && tokenToReturn.isNotEmpty()) {
            trustedPcs[offer.pcId] = tokenToReturn
            saveTrustedPcs()
            isTrusted = true
        }
        val pc = pcs[offer.pcId]?.copy(address = offer.address, lastSeen = now, trusted = isTrusted)
            ?: PcDevice(offer.pcId, offer.pcName, offer.address, now, trusted = isTrusted)
        pcs[pc.id] = pc
        connected = pc
        role = offer.role
        player.setTargetDepth(offer.targetDepth)
        resetMeters()

        val json = JSONObject().apply {
            put("id", phoneId)
            put("name", phoneName)
            put("role", role)
            put("pc_id", offer.pcId)
            put("code", offer.code)
            put("trusted", remember && tokenToReturn.isNotEmpty())
            if (remember && tokenToReturn.isNotEmpty()) {
                put("token", tokenToReturn)
            }
        }.toString().toByteArray(Charsets.UTF_8)
        sendTo(offer.address, Protocol.T_PAIR_ACCEPT, json)
        try { Thread.sleep(40) } catch (_: InterruptedException) {}
        sendTo(offer.address, Protocol.T_PAIR_ACCEPT, json)
        applyRole()
        syncNotification()
        publish()
    }

    fun reject() {
        val offer = _state.value.pendingOffer ?: return
        lastRejectedKey = "${offer.pcId}:${offer.code}"
        lastRejectedAt = System.currentTimeMillis()
        _state.update { it.copy(pendingOffer = null) }
        ctrlExecutor.execute {
            sendPairReject(offer.address)
            try { Thread.sleep(30) } catch (_: InterruptedException) {}
            sendPairReject(offer.address)
            publish()
        }
    }

    fun disconnect() {
        val pending = _state.value.pendingOffer
        if (pending != null && connected == null) {
            lastRejectedKey = "${pending.pcId}:${pending.code}"
            lastRejectedAt = System.currentTimeMillis()
        }
        _state.update { it.copy(pendingOffer = null) }
        ctrlExecutor.execute {
            if (pending != null && connected == null) {
                sendPairReject(pending.address)
            }
            val c = connected
            connected = null
            role = ""
            resetMeters()
            if (c != null) {
                sendTo(c.address, Protocol.T_BYE, ByteArray(0))
                try { Thread.sleep(30) } catch (_: InterruptedException) {}
                sendTo(c.address, Protocol.T_BYE, ByteArray(0))
            }
            teardownAudio()
            syncNotification()
            publish()
        }
    }

    /** 手机端主动点击电脑发起连接请求。 */
    fun requestConnect(pc: PcDevice, preferredRole: String = Protocol.ROLE_SPEAKER) {
        if (connected != null) return
        ctrlExecutor.execute {
            val json = JSONObject().apply {
                put("cmd", "connect_req")
                put("id", phoneId)
                put("name", phoneName)
                put("model", model)
                put("bluetooth", AudioPlayer.hasBluetoothOutput(audioManager))
                put("role", preferredRole)
            }.toString().toByteArray(Charsets.UTF_8)
            sendTo(pc.address, Protocol.T_CONTROL, json)
        }
    }

    /** 手机端反向切换角色（音响 / 麦克风 / 双向）。 */
    fun setRoleFromPhone(newRole: String) {
        if (newRole !in VALID_ROLES) return
        val pc = connected ?: return
        if (role == newRole) return
        role = newRole
        if (newRole == Protocol.ROLE_SPEAKER) levelOut = 0f
        if (newRole == Protocol.ROLE_MIC) levelIn = 0f
        ctrlExecutor.execute {
            val json = JSONObject().apply {
                put("cmd", "role")
                put("role", newRole)
            }.toString().toByteArray(Charsets.UTF_8)
            sendTo(pc.address, Protocol.T_CONTROL, json)
            applyRole()
            syncNotification()
            publish()
        }
    }

    fun toggleSpeakerMute() {
        speakerMuted = !speakerMuted
        player.muted = speakerMuted
        publish()
        val pc = connected ?: return
        ctrlExecutor.execute {
            val json = JSONObject().apply {
                put("cmd", "mute")
                put("speaker_muted", speakerMuted)
                put("mic_muted", micMuted)
            }.toString().toByteArray(Charsets.UTF_8)
            sendTo(pc.address, Protocol.T_CONTROL, json)
        }
    }

    fun toggleMicMute() {
        micMuted = !micMuted
        if (micMuted) levelOut = 0f
        publish()
        val pc = connected ?: return
        ctrlExecutor.execute {
            val json = JSONObject().apply {
                put("cmd", "mute")
                put("speaker_muted", speakerMuted)
                put("mic_muted", micMuted)
            }.toString().toByteArray(Charsets.UTF_8)
            sendTo(pc.address, Protocol.T_CONTROL, json)
        }
    }

    fun setMicMode(mode: String) {
        if (mode != MIC_MODE_RAW && mode != MIC_MODE_VOICE) return
        if (micMode == mode) return
        micMode = mode
        prefs.edit().putString(KEY_MIC_MODE, mode).apply()
        publish()
        if (connected != null && (role == Protocol.ROLE_MIC || role == Protocol.ROLE_BOTH)) {
            ctrlExecutor.execute {
                applyRole()
                publish()
            }
        }
    }

    fun setAudioFocusEnabled(enabled: Boolean) {
        audioFocusEnabled = enabled
        prefs.edit().putBoolean(KEY_AUDIO_FOCUS, enabled).apply()
        ctrlExecutor.execute {
            synchronized(audioLock) {
                if (enabled && connected != null && (role == Protocol.ROLE_SPEAKER || role == Protocol.ROLE_BOTH)) {
                    requestAudioFocusLocked()
                } else {
                    abandonAudioFocusLocked()
                }
            }
            publish()
        }
    }

    fun revokeTrust(pcId: String) {
        trustedPcs.remove(pcId)
        saveTrustedPcs()
        pcs[pcId]?.let { pcs[pcId] = it.copy(trusted = false) }
        if (connected?.id == pcId) {
            connected = connected?.copy(trusted = false)
        }
        val targetAddr = pcs[pcId]?.address ?: connected?.takeIf { it.id == pcId }?.address
        publish()
        if (targetAddr != null) {
            ctrlExecutor.execute {
                val json = JSONObject().apply {
                    put("cmd", "revoke_trust")
                    put("id", phoneId)
                }.toString().toByteArray(Charsets.UTF_8)
                sendTo(targetAddr, Protocol.T_CONTROL, json)
            }
        }
    }

    /** 手动探测电脑 IP，绕过局域网 UDP 广播限制。 */
    fun probePcHost(rawHost: String) {
        val host = rawHost.trim()
        if (host.isEmpty()) return
        ctrlExecutor.execute {
            val addr = try {
                InetAddress.getByName(host)
            } catch (_: Exception) {
                return@execute
            }
            val resolved = addr.hostAddress ?: host
            manualPcHosts.remove(resolved)
            manualPcHosts.add(0, resolved)
            saveManualHosts()
            sendTo(addr, Protocol.T_HELLO_PHONE, helloPayload())
            publish()
        }
    }

    private fun sendPairReject(addr: InetAddress) {
        val json = JSONObject().apply { put("id", phoneId) }.toString().toByteArray(Charsets.UTF_8)
        sendTo(addr, Protocol.T_PAIR_REJECT, json)
    }

    // ------------------------------------------------------------ 音频

    private fun applyRole() {
        synchronized(audioLock) {
            teardownAudioLocked()
            if (!running || connected == null) return
            val r = role
            if (r == Protocol.ROLE_SPEAKER || r == Protocol.ROLE_BOTH) startPlayLocked()
            if (r == Protocol.ROLE_MIC || r == Protocol.ROLE_BOTH) startRecordLocked()
        }
    }

    private fun startPlayLocked() {
        player.muted = speakerMuted
        if (!player.start()) return
        requestAudioFocusLocked()
        playThread = thread(name = "sb-play", isDaemon = true) {
            try {
                Process.setThreadPriority(Process.THREAD_PRIORITY_URGENT_AUDIO)
            } catch (_: Exception) {}
            while (running && player.isRunning()) {
                try {
                    player.pump()
                } catch (_: Exception) {
                    break
                }
            }
        }
    }

    private fun startRecordLocked() {
        syncNotification()
        if (!recorder.start(useVoiceComm = micMode == MIC_MODE_VOICE)) return
        recordThread = thread(name = "sb-rec", isDaemon = true) {
            try {
                Process.setThreadPriority(Process.THREAD_PRIORITY_URGENT_AUDIO)
            } catch (_: Exception) {}
            while (running && recorder.isRunning()) {
                val pcm = recorder.read() ?: continue
                val pc = connected ?: break
                val frame = if (micMuted) silenceMicFrame else pcm
                sendAudio(pc.address, frame)
                sentFrames.incrementAndGet()
                levelOut = if (micMuted) 0f else (levelOut * 0.6f + levelOf(pcm) * 0.4f)
                lastAudioOutAt = System.currentTimeMillis()
            }
        }
    }

    private fun teardownAudio() {
        synchronized(audioLock) {
            teardownAudioLocked()
        }
    }

    private fun teardownAudioLocked() {
        player.requestStop()
        recorder.requestStop()
        val cur = Thread.currentThread()
        playThread?.let { t ->
            if (t !== cur && t.isAlive) {
                try { t.join(1000) } catch (_: InterruptedException) {}
            }
        }
        recordThread?.let { t ->
            if (t !== cur && t.isAlive) {
                try { t.join(1000) } catch (_: InterruptedException) {}
            }
        }
        player.release()
        recorder.release()
        abandonAudioFocusLocked()
        audioSendSeq.set(0)
        playThread = null
        recordThread = null
    }

    // ------------------------------------------------------------ 统计与 UI 刷新

    private fun statsLoop() {
        while (running) {
            val pc = connected
            if (pc != null) {
                val json = JSONObject().apply {
                    put("id", phoneId)
                    put("connected_pc", pc.id)
                    put("role", role)
                    put("buffer_ms", player.bufferMs)
                    put("underruns", player.underruns.get())
                    put("late", player.latePackets.get())
                    put("target_depth", player.targetDepth)
                    put("mic_muted", micMuted)
                    put("speaker_muted", speakerMuted)
                    put("output_route", AudioPlayer.outputRouteName(audioManager))
                    put("focus_paused", player.focusPaused)
                    put("mic_mode", micMode)
                    put("app_version", BuildConfig.VERSION_NAME)
                    put("app_version_code", BuildConfig.VERSION_CODE)
                }.toString().toByteArray(Charsets.UTF_8)
                sendTo(pc.address, Protocol.T_STATS, json)
            }
            publish()
            try { Thread.sleep(1000) } catch (_: InterruptedException) {}
        }
    }

    private fun uiLoop() {
        while (running) {
            if (connected != null) {
                val now = System.currentTimeMillis()
                if (now - lastAudioInAt > 180) {
                    levelIn *= 0.5f
                    if (levelIn < 0.005f) levelIn = 0f
                }
                if (now - lastAudioOutAt > 180) {
                    levelOut *= 0.5f
                    if (levelOut < 0.005f) levelOut = 0f
                }
                publish()
                try { Thread.sleep(66) } catch (_: InterruptedException) {}
            } else {
                try { Thread.sleep(300) } catch (_: InterruptedException) {}
            }
        }
    }

    private fun levelOf(pcm: ByteArray): Float {
        var peak = 0
        var i = 0
        while (i + 1 < pcm.size) {
            val v = ((pcm[i + 1].toInt() shl 8) or (pcm[i].toInt() and 0xFF)).toShort().toInt()
            val a = abs(v)
            if (a > peak) peak = a
            i += 2
        }
        return (peak / 32768f).coerceIn(0f, 1f)
    }

    // ------------------------------------------------------------ 发送

    private fun sendRaw(s: DatagramSocket, addr: InetAddress, type: Byte, payload: ByteArray, ts: Long = Protocol.nowMs()) {
        val data = try {
            Protocol.pack(type, sendSeq.incrementAndGet(), ts, payload)
        } catch (_: IllegalArgumentException) {
            return
        }
        try {
            s.send(DatagramPacket(data, data.size, addr, Protocol.PORT))
        } catch (_: Exception) {}
    }

    private fun sendTo(addr: InetAddress, type: Byte, payload: ByteArray, ts: Long = Protocol.nowMs()) {
        val s = socket ?: return
        sendRaw(s, addr, type, payload, ts)
    }

    private fun sendAudio(addr: InetAddress, payload: ByteArray, ts: Long = Protocol.nowMs()) {
        val s = socket ?: return
        val data = try {
            Protocol.pack(Protocol.T_AUDIO, audioSendSeq.incrementAndGet(), ts, payload)
        } catch (_: IllegalArgumentException) {
            return
        }
        try {
            s.send(DatagramPacket(data, data.size, addr, Protocol.PORT))
        } catch (_: Exception) {}
    }

    private fun broadcast(type: Byte, payload: ByteArray) {
        val s = socket ?: return
        val data = try {
            Protocol.pack(type, sendSeq.incrementAndGet(), Protocol.nowMs(), payload)
        } catch (_: IllegalArgumentException) {
            return
        }
        val targets = LinkedHashSet<String>()
        targets.add("255.255.255.255")
        targets.addAll(localBroadcasts())
        for (t in targets) {
            try {
                s.send(DatagramPacket(data, data.size, InetAddress.getByName(t), Protocol.PORT))
            } catch (_: Exception) {}
        }
    }

    private fun localBroadcasts(): List<String> {
        val out = mutableListOf<String>()
        try {
            val interfaces = java.net.NetworkInterface.getNetworkInterfaces()
            for (nif in interfaces) {
                if (!nif.isUp || nif.isLoopback) continue
                for (ia in nif.interfaceAddresses) {
                    val b = ia.broadcast ?: continue
                    out.add(b.hostAddress ?: continue)
                }
            }
        } catch (_: Exception) {}
        return out
    }

    // ------------------------------------------------------------ 状态

    private fun publish() {
        val pcList = pcs.values.toList()
        val conn = connected
        val curRole = role
        val bt = AudioPlayer.hasBluetoothOutput(audioManager)
        val route = AudioPlayer.outputRouteName(audioManager)
        val bufMs = player.bufferMs
        val und = player.underruns.get()
        val late = player.latePackets.get()
        val rx = receivedFrames.get()
        val tx = sentFrames.get()
        val lIn = levelIn
        val lOut = levelOut
        val spkM = speakerMuted
        val mM = micMuted
        val fp = player.focusPaused
        val mode = micMode
        val focusEn = audioFocusEnabled
        val depth = player.targetDepth
        val lastManual = manualPcHosts.firstOrNull() ?: ""
        _state.update { cur ->
            cur.copy(
                pcs = pcList,
                connectedPc = conn,
                role = curRole,
                bluetooth = bt,
                outputRoute = route,
                speakerMuted = spkM,
                micMuted = mM,
                focusPaused = fp,
                micMode = mode,
                audioFocusEnabled = focusEn,
                targetDepth = depth,
                manualPcIp = lastManual,
                bufferMs = bufMs,
                underruns = und,
                latePackets = late,
                receivedFrames = rx,
                sentFrames = tx,
                levelIn = lIn,
                levelOut = lOut
            )
        }
    }

    fun setUpdateOffer(offer: UpdateOffer?) {
        _state.update { cur ->
            val existing = cur.updateOffer
            if (offer == null) {
                cur.copy(updateOffer = null)
            } else if (existing != null && existing.fromLan && !offer.fromLan &&
                existing.versionCode >= offer.versionCode
            ) {
                // 已有同版本或更新的局域网高速通道时保留局域网主地址，仅补全 HTTPS 备用地址与说明。
                cur.copy(
                    updateOffer = existing.copy(
                        fallbackUrl = offer.url,
                        notes = existing.notes.ifBlank { offer.notes }
                    )
                )
            } else {
                cur.copy(updateOffer = offer)
            }
        }
    }

    fun setMicGranted(granted: Boolean) {
        val prev = _state.value.micGranted
        _state.update { it.copy(micGranted = granted) }
        if (granted && !prev && connected != null && (role == Protocol.ROLE_MIC || role == Protocol.ROLE_BOTH)) {
            ctrlExecutor.execute {
                applyRole()
                syncNotification()
                publish()
            }
        }
    }

    companion object {
        const val MIC_MODE_RAW = "raw"
        const val MIC_MODE_VOICE = "voice"

        private val VALID_ROLES = setOf(Protocol.ROLE_MIC, Protocol.ROLE_SPEAKER, Protocol.ROLE_BOTH)
        private const val PREFS_NAME = "soundbridge_prefs"
        private const val KEY_PHONE_ID = "phone_id"
        private const val KEY_TRUSTED_PCS = "trusted_pcs"
        private const val KEY_MANUAL_HOSTS = "manual_hosts"
        private const val KEY_MIC_MODE = "mic_mode"
        private const val KEY_AUDIO_FOCUS = "audio_focus"

        private fun loadOrCreatePhoneId(sp: android.content.SharedPreferences): String {
            return try {
                val existing = sp.getString(KEY_PHONE_ID, null)
                if (!existing.isNullOrBlank()) {
                    existing
                } else {
                    UUID.randomUUID().toString().substring(0, 8).also {
                        sp.edit().putString(KEY_PHONE_ID, it).apply()
                    }
                }
            } catch (_: Exception) {
                UUID.randomUUID().toString().substring(0, 8)
            }
        }
    }
}
