package com.soundbridge.app

import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import java.util.concurrent.atomic.AtomicInteger

/**
 * 手机当麦克风：AudioRecord 采 48 kHz 单声道 PCM。
 *
 * 支持两种模式：
 * - raw (VOICE_RECOGNITION)：原始裸音，尽量少做系统加工，适合录音/唱歌
 * - voice (VOICE_COMMUNICATION)：启用系统级回声消除与环境降噪，适合开会/语音连麦
 */
class AudioRecorder {
    @Volatile private var record: AudioRecord? = null
    @Volatile private var active = false
    @Volatile private var voiceCommMode = false
    private val lock = Any()
    val overruns = AtomicInteger(0)

    fun start(useVoiceComm: Boolean = false): Boolean {
        synchronized(lock) {
            if (active && record != null && voiceCommMode == useVoiceComm) return true
            voiceCommMode = useVoiceComm
            overruns.set(0)
            val created = createRecord(useVoiceComm) ?: return false
            record = created
            active = true
            return true
        }
    }

    private fun createRecord(useVoiceComm: Boolean): AudioRecord? {
        val rawMin = AudioRecord.getMinBufferSize(
            Protocol.SAMPLE_RATE,
            AudioFormat.CHANNEL_IN_MONO,
            AudioFormat.ENCODING_PCM_16BIT
        )
        if (rawMin <= 0) return null
        val minBuf = rawMin.coerceAtLeast(Protocol.SAMPLES_PER_PACKET * 2 * 4)
        val source = if (useVoiceComm) {
            MediaRecorder.AudioSource.VOICE_COMMUNICATION
        } else {
            MediaRecorder.AudioSource.VOICE_RECOGNITION
        }

        return try {
            val r = AudioRecord(
                source,
                Protocol.SAMPLE_RATE,
                AudioFormat.CHANNEL_IN_MONO,
                AudioFormat.ENCODING_PCM_16BIT,
                minBuf
            )
            if (r.state != AudioRecord.STATE_INITIALIZED) {
                r.release()
                return null
            }
            r.startRecording()
            r
        } catch (_: SecurityException) {
            null
        } catch (_: Exception) {
            null
        }
    }

    /** 读取一帧（320 采样单声道 = 640 字节）。停止或出错时返回 null。 */
    fun read(): ByteArray? {
        val r = record ?: return null
        if (!active) return null
        val buf = ByteArray(Protocol.SAMPLES_PER_PACKET * 2)
        var off = 0
        while (off < buf.size && active) {
            val n = try {
                r.read(buf, off, buf.size - off)
            } catch (_: Exception) {
                AudioRecord.ERROR_INVALID_OPERATION
            }
            if (n <= 0) {
                overruns.incrementAndGet()
                if (!active) return null
                if (n == AudioRecord.ERROR_DEAD_OBJECT || n == AudioRecord.ERROR_INVALID_OPERATION) {
                    if (!recreateRecord()) {
                        try { Thread.sleep(50) } catch (_: InterruptedException) {}
                    }
                } else {
                    try { Thread.sleep(10) } catch (_: InterruptedException) {}
                }
                return null
            }
            off += n
        }
        return if (off == buf.size) buf else null
    }

    private fun recreateRecord(): Boolean {
        synchronized(lock) {
            if (!active) return false
            val old = record
            record = null
            try {
                old?.stop()
                old?.release()
            } catch (_: Exception) {
            }
            val fresh = createRecord(voiceCommMode) ?: return false
            record = fresh
            return true
        }
    }

    /** 第一阶段停止：解除 read() 阻塞，等待录音线程退出后再 release()。 */
    fun requestStop() {
        active = false
        synchronized(lock) {
            try {
                record?.stop()
            } catch (_: Exception) {
            }
        }
    }

    /** 第二阶段释放：在录音线程 join 之后调用。 */
    fun release() {
        active = false
        synchronized(lock) {
            try {
                record?.stop()
                record?.release()
            } catch (_: Exception) {
            }
            record = null
        }
    }

    fun isRunning(): Boolean = active && record != null
}
