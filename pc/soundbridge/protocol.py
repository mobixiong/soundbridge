"""SoundBridge 线路协议定义（PC 与 Android 共用同一套格式）。

单 UDP 端口同时承载发现、配对、控制、音频，避免多端口防火墙问题。
所有多字节整数为小端序。
"""

import struct

MAGIC = b"SB"
VERSION = 1
PORT = 47120

# ---- 消息类型 ----
T_HELLO_PC = 0x01      # PC 广播自身信息
T_HELLO_PHONE = 0x02   # 手机广播自身信息
T_PAIR_OFFER = 0x03    # PC -> 手机：请求配对（含角色与配对码）
T_PAIR_ACCEPT = 0x04   # 手机 -> PC：接受配对
T_PAIR_REJECT = 0x05   # 手机 -> PC：拒绝
T_CONTROL = 0x06       # JSON 控制（角色变更、停止等）
T_AUDIO = 0x07         # PCM 音频帧
T_PING = 0x08
T_PONG = 0x09
T_STATS = 0x0A         # 手机 -> PC：链路统计
T_BYE = 0x0B

TYPE_NAMES = {
    T_HELLO_PC: "HELLO_PC",
    T_HELLO_PHONE: "HELLO_PHONE",
    T_PAIR_OFFER: "PAIR_OFFER",
    T_PAIR_ACCEPT: "PAIR_ACCEPT",
    T_PAIR_REJECT: "PAIR_REJECT",
    T_CONTROL: "CONTROL",
    T_AUDIO: "AUDIO",
    T_PING: "PING",
    T_PONG: "PONG",
    T_STATS: "STATS",
    T_BYE: "BYE",
}

# ---- 角色 ----
ROLE_MIC = "mic"          # 仅麦克风：手机录音 -> PC
ROLE_SPEAKER = "speaker"  # 仅音响：PC -> 手机播放
ROLE_BOTH = "both"        # 双向

ROLE_LABELS = {
    ROLE_MIC: "仅麦克风",
    ROLE_SPEAKER: "仅音响",
    ROLE_BOTH: "麦克风 + 音响",
}

# ---- 音频参数 ----
# 采样率固定 48000，与 Windows 默认输出、WASAPI loopback、蓝牙 A2DP 一致，
# 避免服务端重采样带来的额外延迟。
SAMPLE_RATE = 48000

# 每包采样数（每声道）。320 采样 = 6.667 ms，150 包/秒。
# 立体声 16bit 时 payload = 1280 字节，加上 20 字节头共 1300 字节，
# 低于 1472 的 UDP 安全载荷上限，不触发 IP 分片。
SAMPLES_PER_PACKET = 320

HEADER_FMT = "<2sBBIQBBH"
HEADER_SIZE = struct.calcsize(HEADER_FMT)  # 20
MAX_PAYLOAD = 1400

# flags 位
FLAG_RETRANSMIT = 0x01

# 链路方向（用于音频包区分）
DIR_PC_TO_PHONE = 0
DIR_PHONE_TO_PC = 1


def pack(msg_type: int, seq: int, ts_ms: int, payload: bytes = b"",
         flags: int = 0) -> bytes:
    """打包一个协议帧。"""
    if len(payload) > MAX_PAYLOAD:
        raise ValueError(f"payload too large: {len(payload)} > {MAX_PAYLOAD}")
    head = struct.pack(HEADER_FMT, MAGIC, VERSION, msg_type, seq & 0xFFFFFFFF,
                       ts_ms & 0xFFFFFFFFFFFFFFFF, flags, 0, len(payload))
    return head + payload


def unpack(data: bytes):
    """解包。返回 (msg_type, seq, ts_ms, flags, payload) 或 None。"""
    if len(data) < HEADER_SIZE:
        return None
    magic, ver, mtype, seq, ts, flags, _rsv, plen = struct.unpack(
        HEADER_FMT, data[:HEADER_SIZE])
    if magic != MAGIC or ver != VERSION:
        return None
    body = data[HEADER_SIZE:HEADER_SIZE + plen]
    if len(body) != plen:
        return None
    return mtype, seq, ts, flags, body
