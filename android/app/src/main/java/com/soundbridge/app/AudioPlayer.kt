package com.soundbridge.app

import android.media.AudioAttributes
import android.media.AudioDeviceInfo
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioTrack
import android.os.Build
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.atomic.AtomicLong
import kotlin.math.roundToInt

/**
 * 手机当音响：把收到的 PCM 按序号重排后写入 AudioTrack。
 *
 * 用 USAGE_MEDIA + CONTENT_TYPE_MOVIE，音频会跟随系统当前输出设备，
 * 因此连着蓝牙耳机时自动走蓝牙，不需要额外指定设备。
 *
 * 注意：不要用 USAGE_VOICE_COMMUNICATION，否则会被当成通话音频，
 * 触发蓝牙切到 HFP，音质掉到 8/16 kHz 单声道。
 */
class AudioPlayer {
    @Volatile private var track: AudioTrack? = null
    @Volatile private var active = false
    @Volatile var muted = false
    @Volatile var focusPaused = false
    @Volatile var volumeScale = 1.0f

    private val buffer = HashMap<Int, ByteArray>()
    private var nextSeq: Int? = null
    private var primed = false
    private val lock = Any()
    private val silenceFrame = ByteArray(Protocol.SAMPLES_PER_PACKET * 4)

    val underruns = AtomicInteger(0)
    val latePackets = AtomicInteger(0)
    val playedFrames = AtomicLong(0)
    @Volatile var bufferMs: Double = 0.0
        private set

    @Volatile var targetDepth = 4
        private set
    private val maxDepth = 24
    private val resyncGap = 500

    fun setTargetDepth(depth: Int) {
        val clamped = depth.coerceIn(1, maxDepth)
        synchronized(lock) {
            targetDepth = clamped
            if (buffer.size > maxDepth) {
                while (buffer.size > targetDepth) {
                    val oldest = oldestKey()
                    buffer.remove(oldest)
                    nextSeq = oldest + 1
                }
                updateBufferMs()
            }
        }
    }

    fun start(): Boolean {
        synchronized(lock) {
            if (active && track != null) return true
            buffer.clear()
            nextSeq = null
            primed = false
            bufferMs = 0.0
            underruns.set(0)
            latePackets.set(0)
            playedFrames.set(0)

            val created = createTrack() ?: return false
            track = created
            active = true
            return true
        }
    }

    private fun createTrack(): AudioTrack? {
        val rawMin = AudioTrack.getMinBufferSize(
            Protocol.SAMPLE_RATE,
            AudioFormat.CHANNEL_OUT_STEREO,
            AudioFormat.ENCODING_PCM_16BIT
        )
        val minBuf = if (rawMin > 0) {
            rawMin.coerceAtLeast(Protocol.SAMPLES_PER_PACKET * 2 * 2 * 4)
        } else {
            Protocol.SAMPLES_PER_PACKET * 2 * 2 * 6
        }

        val attrs = AudioAttributes.Builder()
            .setUsage(AudioAttributes.USAGE_MEDIA)
            .setContentType(AudioAttributes.CONTENT_TYPE_MOVIE)
            .build()
        val fmt = AudioFormat.Builder()
            .setSampleRate(Protocol.SAMPLE_RATE)
            .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
            .setChannelMask(AudioFormat.CHANNEL_OUT_STEREO)
            .build()

        // 优先低延迟模式；部分机型/ROM 在低延迟模式下初始化失败，回退普通模式。
        val modes = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            intArrayOf(AudioTrack.PERFORMANCE_MODE_LOW_LATENCY, AudioTrack.PERFORMANCE_MODE_NONE)
        } else {
            intArrayOf(-1)
        }
        for (mode in modes) {
            try {
                val builder = AudioTrack.Builder()
                    .setAudioAttributes(attrs)
                    .setAudioFormat(fmt)
                    .setBufferSizeInBytes(minBuf)
                    .setTransferMode(AudioTrack.MODE_STREAM)
                if (mode >= 0 && Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                    builder.setPerformanceMode(mode)
                }
                val candidate = builder.build()
                if (candidate.state == AudioTrack.STATE_INITIALIZED) {
                    candidate.play()
                    return candidate
                }
                candidate.release()
            } catch (_: Exception) {
            }
        }
        return null
    }

    /** 只接受完整的 16-bit 立体声 PCM 帧，返回是否成功入队。 */
    fun push(seq: Int, pcm: ByteArray): Boolean {
        if (pcm.isEmpty() || pcm.size % 4 != 0) return false
        synchronized(lock) {
            if (!active) return false
            val expect = nextSeq
            if (expect == null) {
                nextSeq = seq
            } else if (seqBefore(seq, expect)) {
                if ((expect - seq) > resyncGap) {
                    buffer.clear()
                    nextSeq = seq
                    primed = false
                } else {
                    latePackets.incrementAndGet()
                    return false
                }
            } else if ((seq - expect) > resyncGap) {
                buffer.clear()
                nextSeq = seq
                primed = false
            }
            if (buffer.containsKey(seq)) return false
            buffer[seq] = pcm
            if (buffer.size > maxDepth) {
                while (buffer.size > targetDepth) {
                    val oldest = oldestKey()
                    buffer.remove(oldest)
                    nextSeq = oldest + 1
                }
            }
            updateBufferMs()
            return true
        }
    }

    /** 播放线程调用：写入一帧。静音/暂停/欠载时仍保持消费节奏并写静音，取消静音零延迟恢复。 */
    fun pump() {
        val t = track ?: return
        if (!active) return
        var frame: ByteArray? = null
        synchronized(lock) {
            if (!active) return
            val expect = nextSeq
            if (expect == null) {
                // 首包到达前按实时节拍写静音
            } else if (!primed) {
                if (buffer.size >= targetDepth) {
                    primed = true
                    val startSeq = if (buffer.containsKey(expect)) expect else oldestKey()
                    frame = buffer.remove(startSeq)
                    nextSeq = startSeq + 1
                    updateBufferMs()
                }
            } else {
                val exact = buffer.remove(expect)
                if (exact != null) {
                    frame = exact
                    nextSeq = expect + 1
                    updateBufferMs()
                } else if (buffer.size >= targetDepth) {
                    underruns.incrementAndGet()
                    val oldest = oldestKey()
                    frame = buffer.remove(oldest)
                    nextSeq = oldest + 1
                    updateBufferMs()
                } else if (buffer.isEmpty()) {
                    underruns.incrementAndGet()
                    primed = false
                    updateBufferMs()
                }
            }
        }
        val payload = when {
            frame == null || muted || focusPaused -> silenceFrame
            volumeScale < 0.99f -> scalePcm(frame!!, volumeScale)
            else -> frame!!
        }
        val written = try {
            t.write(payload, 0, payload.size, AudioTrack.WRITE_BLOCKING)
        } catch (_: Exception) {
            AudioTrack.ERROR_INVALID_OPERATION
        }
        if (written < 0) {
            if (!active) return
            if (!recreateTrack()) {
                try { Thread.sleep(50) } catch (_: InterruptedException) {}
            }
            return
        }
        if (frame != null) {
            playedFrames.incrementAndGet()
        }
    }

    private fun scalePcm(src: ByteArray, gain: Float): ByteArray {
        val out = ByteArray(src.size)
        var i = 0
        while (i + 1 < src.size) {
            val sample = ((src[i + 1].toInt() shl 8) or (src[i].toInt() and 0xFF)).toShort().toInt()
            val scaled = (sample * gain).roundToInt().coerceIn(-32768, 32767)
            out[i] = (scaled and 0xFF).toByte()
            out[i + 1] = ((scaled shr 8) and 0xFF).toByte()
            i += 2
        }
        return out
    }

    private fun recreateTrack(): Boolean {
        synchronized(lock) {
            if (!active) return false
            val old = track
            track = null
            try {
                old?.pause()
                old?.flush()
                old?.release()
            } catch (_: Exception) {
            }
            val fresh = createTrack() ?: return false
            track = fresh
            primed = false
            return true
        }
    }

    /** 第一阶段停止：解除 writeBlocking 阻塞，但先不 release，等待播放线程退出。 */
    fun requestStop() {
        active = false
        synchronized(lock) {
            try {
                track?.pause()
                track?.flush()
            } catch (_: Exception) {
            }
            buffer.clear()
            nextSeq = null
            primed = false
            bufferMs = 0.0
        }
    }

    /** 第二阶段释放：在播放线程 join 之后调用，避免并发 release 触发原生崩溃。 */
    fun release() {
        active = false
        synchronized(lock) {
            try {
                track?.pause()
                track?.flush()
                track?.release()
            } catch (_: Exception) {
            }
            track = null
            buffer.clear()
            nextSeq = null
            primed = false
            bufferMs = 0.0
        }
    }

    fun isRunning(): Boolean = active && track != null

    private fun updateBufferMs() {
        bufferMs = buffer.size * 1000.0 * Protocol.SAMPLES_PER_PACKET / Protocol.SAMPLE_RATE
    }

    private fun oldestKey(): Int {
        val base = nextSeq ?: return buffer.keys.first()
        return buffer.keys.minBy { it - base }
    }

    private fun seqBefore(a: Int, b: Int): Boolean {
        return b - a > 0
    }

    companion object {
        /** 当前是否有蓝牙音频输出设备。 */
        fun hasBluetoothOutput(am: AudioManager): Boolean {
            return try {
                val devices = am.getDevices(AudioManager.GET_DEVICES_OUTPUTS)
                devices.any { dev ->
                    dev.type == AudioDeviceInfo.TYPE_BLUETOOTH_A2DP ||
                        dev.type == AudioDeviceInfo.TYPE_BLUETOOTH_SCO ||
                        (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S &&
                            (dev.type == AudioDeviceInfo.TYPE_BLE_HEADSET ||
                                dev.type == AudioDeviceInfo.TYPE_BLE_SPEAKER))
                }
            } catch (_: SecurityException) {
                false
            }
        }

        /** 当前优先输出路由的人类可读名称。 */
        fun outputRouteName(am: AudioManager): String {
            return try {
                val devices = am.getDevices(AudioManager.GET_DEVICES_OUTPUTS)
                when {
                    devices.any { dev ->
                        dev.type == AudioDeviceInfo.TYPE_BLUETOOTH_A2DP ||
                            dev.type == AudioDeviceInfo.TYPE_BLUETOOTH_SCO ||
                            (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S &&
                                (dev.type == AudioDeviceInfo.TYPE_BLE_HEADSET ||
                                    dev.type == AudioDeviceInfo.TYPE_BLE_SPEAKER))
                    } -> "蓝牙耳机"
                    devices.any {
                        it.type == AudioDeviceInfo.TYPE_USB_HEADSET ||
                            it.type == AudioDeviceInfo.TYPE_USB_DEVICE
                    } -> "USB 音频"
                    devices.any {
                        it.type == AudioDeviceInfo.TYPE_WIRED_HEADSET ||
                            it.type == AudioDeviceInfo.TYPE_WIRED_HEADPHONES
                    } -> "有线耳机"
                    else -> "手机扬声器"
                }
            } catch (_: Exception) {
                "手机扬声器"
            }
        }
    }
}
