package com.soundbridge.app

import java.nio.ByteBuffer
import java.nio.ByteOrder

/**
 * 与 PC 端 soundbridge/protocol.py 完全一致的线路协议。
 *
 * 单 UDP 端口同时承载发现、配对、控制、音频。
 * 头部 20 字节，小端序：
 *   magic(2) version(1) type(1) seq(4) tsMs(8) flags(1) reserved(1) len(2)
 */
object Protocol {
    const val PORT = 47120
    const val VERSION: Byte = 1
    const val HEADER_SIZE = 20
    const val MAX_PAYLOAD = 1400

    const val T_HELLO_PC: Byte = 0x01
    const val T_HELLO_PHONE: Byte = 0x02
    const val T_PAIR_OFFER: Byte = 0x03
    const val T_PAIR_ACCEPT: Byte = 0x04
    const val T_PAIR_REJECT: Byte = 0x05
    const val T_CONTROL: Byte = 0x06
    const val T_AUDIO: Byte = 0x07
    const val T_PING: Byte = 0x08
    const val T_PONG: Byte = 0x09
    const val T_STATS: Byte = 0x0A
    const val T_BYE: Byte = 0x0B

    const val ROLE_MIC = "mic"
    const val ROLE_SPEAKER = "speaker"
    const val ROLE_BOTH = "both"

    const val SAMPLE_RATE = 48000
    const val SAMPLES_PER_PACKET = 320

    private val MAGIC = byteArrayOf(0x53, 0x42) // "SB"

    fun pack(type: Byte, seq: Int, tsMs: Long, payload: ByteArray = ByteArray(0), flags: Int = 0): ByteArray {
        require(payload.size <= MAX_PAYLOAD) { "payload too large: ${payload.size}" }
        val buf = ByteBuffer.allocate(HEADER_SIZE + payload.size).order(ByteOrder.LITTLE_ENDIAN)
        buf.put(MAGIC)
        buf.put(VERSION)
        buf.put(type)
        buf.putInt(seq)
        buf.putLong(tsMs)
        buf.put(flags.toByte())
        buf.put(0)
        buf.putShort(payload.size.toShort())
        buf.put(payload)
        return buf.array()
    }

    class Frame(val type: Byte, val seq: Int, val tsMs: Long, val flags: Int, val payload: ByteArray)

    fun unpack(data: ByteArray, len: Int): Frame? {
        if (len < HEADER_SIZE) return null
        val buf = ByteBuffer.wrap(data, 0, len).order(ByteOrder.LITTLE_ENDIAN)
        if (buf.get() != MAGIC[0] || buf.get() != MAGIC[1]) return null
        if (buf.get() != VERSION) return null
        val type = buf.get()
        val seq = buf.int
        val ts = buf.long
        val flags = buf.get().toInt() and 0xFF
        buf.get() // reserved
        val plen = buf.short.toInt() and 0xFFFF
        if (plen < 0 || HEADER_SIZE + plen > len) return null
        val payload = ByteArray(plen)
        buf.get(payload)
        return Frame(type, seq, ts, flags, payload)
    }

    fun nowMs(): Long = System.nanoTime() / 1_000_000L
}
