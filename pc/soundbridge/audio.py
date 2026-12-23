"""音频设备枚举与读写。

PC 端使用 PyAudioWPatch（PortAudio 的 WASAPI loopback 补丁）：
- 采集：WASAPI loopback，抓取某个输出设备正在播放的声音
- 播放：写入一个输出设备（麦克风角色时写虚拟声卡，它对系统表现为录音设备）

不做任何编解码，直接传 PCM。局域网带宽足够（立体声 48k/16bit 约 1.5 Mbps），
换来零编解码延迟和零编解码 CPU 占用。
"""

from collections import deque
from dataclasses import dataclass
import math
import threading
from typing import Deque, List, Optional

import numpy as np
import pyaudiowpatch as pyaudio

from . import protocol as P

_pa: Optional[pyaudio.PyAudio] = None
_pa_lock = threading.Lock()
_active_streams = 0


def pa() -> pyaudio.PyAudio:
    global _pa
    with _pa_lock:
        if _pa is None:
            _pa = pyaudio.PyAudio()
        return _pa


def refresh_pa() -> bool:
    """无活动音频流时重建 PyAudio 实例，让新插拔的耳机/虚拟声卡立即出现。"""
    global _pa
    with _pa_lock:
        if _active_streams > 0:
            return False
        if _pa is not None:
            try:
                _pa.terminate()
            except Exception:
                pass
            _pa = None
        _pa = pyaudio.PyAudio()
        return True


def _stream_acquired() -> None:
    global _active_streams
    with _pa_lock:
        _active_streams += 1


def _stream_released() -> None:
    global _active_streams
    with _pa_lock:
        _active_streams = max(0, _active_streams - 1)


@dataclass
class DeviceInfo:
    index: int
    name: str
    channels: int
    sample_rate: int
    loopback: bool

    @property
    def label(self) -> str:
        tag = " [环回]" if self.loopback else ""
        return f"{self.name}{tag}"


def list_capture_devices() -> List[DeviceInfo]:
    """可采集的系统输出设备（WASAPI loopback）。

    保留设备原生声道数（含 5.1/7.1 环绕声耳机），避免 WASAPI 环回以 2 声道打开失败；
    采集后再下混为立体声发送。
    """
    out: List[DeviceInfo] = []
    api = pa()
    for dev in api.get_loopback_device_info_generator():
        channels = int(dev["maxInputChannels"])
        if channels <= 0:
            continue
        out.append(DeviceInfo(
            index=dev["index"],
            name=dev["name"].replace(" [Loopback]", "").strip(),
            channels=channels,
            sample_rate=max(1, int(round(dev["defaultSampleRate"]))),
            loopback=True,
        ))
    return out


def list_output_devices() -> List[DeviceInfo]:
    """可写入的输出设备（用于把手机麦克风注入到虚拟声卡）。

    优先只列 WASAPI 设备：避免 MME/DirectSound/WDM-KS 重复列出同一设备、
    MME 31 字符截断、以及 WDM-KS 独占打开失败。
    """
    api = pa()
    wasapi_index: Optional[int] = None
    try:
        wasapi_index = int(api.get_host_api_info_by_type(pyaudio.paWASAPI)["index"])
    except Exception:
        wasapi_index = None

    wasapi_out: List[DeviceInfo] = []
    fallback_out: List[DeviceInfo] = []
    for i in range(api.get_device_count()):
        try:
            d = api.get_device_info_by_index(i)
        except Exception:
            continue
        if d["maxOutputChannels"] <= 0:
            continue
        info = DeviceInfo(
            index=i,
            name=d["name"].strip(),
            channels=min(2, int(d["maxOutputChannels"])),
            sample_rate=max(1, int(round(d["defaultSampleRate"]))),
            loopback=False,
        )
        if wasapi_index is not None and int(d.get("hostApi", -1)) == wasapi_index:
            wasapi_out.append(info)
        else:
            fallback_out.append(info)
    return wasapi_out if wasapi_out else fallback_out


def default_capture_device() -> Optional[DeviceInfo]:
    """优先匹配系统默认 WASAPI 输出设备对应的 loopback。"""
    devices = list_capture_devices()
    if not devices:
        return None
    try:
        default_lb = pa().get_default_wasapi_loopback()
        if default_lb is not None:
            idx = int(default_lb["index"])
            for d in devices:
                if d.index == idx:
                    return d
    except Exception:
        pass
    try:
        default_name = pa().get_default_output_device_info()["name"].strip()
    except Exception:
        return devices[0]
    for d in devices:
        if default_name.startswith(d.name) or d.name.startswith(default_name[:24]):
            return d
    return devices[0]


def guess_virtual_cable() -> Optional[DeviceInfo]:
    """猜测一个适合注入麦克风的虚拟声卡输入端。

    命名习惯：写 "CABLE Input" 这一端，系统里就出现 "CABLE Output" 录音设备。
    """
    devices = list_output_devices()
    keywords = ("CABLE Input", "CABLE In", "Virtual Audio", "Virtual Mic")
    for kw in keywords:
        for d in devices:
            if kw.lower() in d.name.lower():
                return d
    return None


class AudioStream:
    """一个已打开的音频流（采集或播放）。

    采集流使用回调模式 + 有界队列，避免 Windows WASAPI 环回在电脑静音时
    于阻塞 read() 中永久卡死，从而让断开、切换设备和退出都能立即响应。
    """

    def __init__(self, device_index: int, channels: int, capture: bool,
                 frames_per_buffer: int = P.SAMPLES_PER_PACKET,
                 rate: int = P.SAMPLE_RATE):
        if channels < 1:
            raise ValueError("channels must be positive")
        if frames_per_buffer < 1:
            raise ValueError("frames_per_buffer must be positive")
        if rate < 1:
            raise ValueError("rate must be positive")
        self.channels = channels
        self.capture = capture
        self.rate = int(rate)
        self._frames = int(frames_per_buffer)
        self._closed = False
        self._queue: Deque[bytes] = deque(maxlen=32)
        self._cond = threading.Condition()

        callback = self._on_capture if capture else None
        self._stream = pa().open(
            format=pyaudio.paInt16,
            channels=channels,
            rate=self.rate,
            input=capture,
            output=not capture,
            input_device_index=device_index if capture else None,
            output_device_index=None if capture else device_index,
            frames_per_buffer=self._frames,
            stream_callback=callback,
        )
        _stream_acquired()

    def _on_capture(self, in_data, _frame_count, _time_info, _status):
        if in_data:
            with self._cond:
                self._queue.append(in_data)
                self._cond.notify()
        return (None, pyaudio.paContinue)

    def read(self, timeout: float = 0.05) -> Optional[np.ndarray]:
        """读取一块采集数据，返回 int16 数组 (frames, channels)，静音超时返回 None。"""
        if not self.capture:
            raise RuntimeError("read() called on output stream")
        with self._cond:
            if not self._queue and not self._closed:
                self._cond.wait(timeout=timeout)
            if self._closed:
                return None
            if not self._queue:
                if not self._stream.is_active():
                    raise IOError("音频采集流已停止")
                return None
            raw = self._queue.popleft()
        samples = len(raw) // 2
        usable = samples - (samples % self.channels)
        if usable <= 0:
            return None
        return np.frombuffer(raw[:usable * 2], dtype=np.int16).reshape(-1, self.channels)

    def write(self, pcm: np.ndarray) -> None:
        """写入一帧，pcm 形状 (frames, channels)。"""
        arr = np.asarray(pcm, dtype=np.int16)
        if arr.ndim != 2 or arr.shape[1] != self.channels:
            raise ValueError(f"expected (*, {self.channels}) PCM, got {arr.shape}")
        if arr.size:
            self._stream.write(np.ascontiguousarray(arr, dtype=np.int16).tobytes())

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        with self._cond:
            self._queue.clear()
            self._cond.notify_all()
        try:
            self._stream.stop_stream()
        except Exception:
            pass
        try:
            self._stream.close()
        except Exception:
            pass
        _stream_released()


class StreamingResampler:
    """保持跨包相位连续的流式线性重采样器。

    相比逐包独立 np.linspace(0, n-1, m)，本实现保存上一块的末尾采样与小数相位，
    消除 44.1 kHz / 96 kHz 设备每 6.67 ms 一次的边界相位跳变（150 Hz 嗡嗡声/咔嗒声）。
    """

    def __init__(self, in_rate: int, out_rate: int, channels: int):
        if in_rate < 1 or out_rate < 1 or channels < 1:
            raise ValueError("rates and channels must be positive")
        self.in_rate = int(in_rate)
        self.out_rate = int(out_rate)
        self.channels = int(channels)
        self._step = self.in_rate / self.out_rate
        self._prev: Optional[np.ndarray] = None
        self._pos = 0.0

    def reset(self) -> None:
        self._prev = None
        self._pos = 0.0

    def process(self, pcm: np.ndarray) -> np.ndarray:
        arr = np.asarray(pcm, dtype=np.int16)
        if arr.ndim != 2 or arr.shape[1] != self.channels:
            raise ValueError(f"expected (*, {self.channels}) PCM, got {arr.shape}")
        if arr.shape[0] == 0 or self.in_rate == self.out_rate:
            return arr

        cur = arr.astype(np.float32)
        if self._prev is not None:
            buf = np.vstack((self._prev, cur))
        else:
            buf = cur

        limit = float(buf.shape[0] - 1)
        if limit <= 0.0:
            self._prev = buf[-1:].copy()
            return np.empty((0, self.channels), dtype=np.int16)

        if self._pos < limit:
            count = int(math.ceil((limit - self._pos) / self._step))
            while count > 0 and self._pos + (count - 1) * self._step >= limit:
                count -= 1
        else:
            count = 0

        if count > 0:
            t = self._pos + np.arange(count, dtype=np.float64) * self._step
            lo = np.floor(t).astype(np.int64)
            hi = np.minimum(lo + 1, buf.shape[0] - 1)
            frac = (t - lo).astype(np.float32)[:, None]
            out_f = buf[lo] * (1.0 - frac) + buf[hi] * frac
            out = np.clip(np.rint(out_f), -32768, 32767).astype(np.int16)
            self._pos = (self._pos + count * self._step) - limit
        else:
            out = np.empty((0, self.channels), dtype=np.int16)
            self._pos = self._pos - limit

        if self._pos < 0.0:
            self._pos = 0.0
        self._prev = buf[-1:].copy()
        return out


class FrameChunker:
    """将任意长度的采集/重采样块无损切分为固定帧数的包。"""

    def __init__(self, frame_size: int, channels: int):
        if frame_size < 1 or channels < 1:
            raise ValueError("frame_size and channels must be positive")
        self.frame_size = int(frame_size)
        self.channels = int(channels)
        self._buf = np.empty((0, self.channels), dtype=np.int16)

    def reset(self) -> None:
        self._buf = np.empty((0, self.channels), dtype=np.int16)

    def push(self, pcm: np.ndarray) -> List[np.ndarray]:
        arr = np.asarray(pcm, dtype=np.int16)
        if arr.ndim != 2 or arr.shape[1] != self.channels:
            raise ValueError(f"expected (*, {self.channels}) PCM, got {arr.shape}")
        if arr.shape[0] == 0:
            return []
        if self._buf.shape[0] == 0:
            combined = arr
        else:
            combined = np.vstack((self._buf, arr))
        n_full = combined.shape[0] // self.frame_size
        chunks = [
            combined[i * self.frame_size:(i + 1) * self.frame_size]
            for i in range(n_full)
        ]
        rem = combined.shape[0] - n_full * self.frame_size
        if rem > 0:
            self._buf = combined[-rem:].copy()
        else:
            self._buf = np.empty((0, self.channels), dtype=np.int16)
        return chunks


def resample_linear(pcm: np.ndarray, ratio: float) -> np.ndarray:
    """单块线性重采样辅助函数（兼容旧调用）。"""
    arr = np.asarray(pcm, dtype=np.int16)
    if arr.ndim != 2:
        raise ValueError("PCM must have shape (frames, channels)")
    if arr.shape[0] == 0 or abs(ratio - 1.0) < 1e-6:
        return arr
    n_in = arr.shape[0]
    n_out = max(1, int(round(n_in * ratio)))
    if n_in == 1:
        return np.repeat(arr, n_out, axis=0)
    src = np.linspace(0, n_in - 1, n_out)
    lo = np.floor(src).astype(np.int64)
    hi = np.minimum(lo + 1, n_in - 1)
    frac = (src - lo)[:, None]
    out = arr[lo].astype(np.float32) * (1 - frac) + arr[hi].astype(np.float32) * frac
    return np.clip(out, -32768, 32767).astype(np.int16)


def fit_frames(pcm: np.ndarray, frames: int) -> np.ndarray:
    """裁剪或补零到指定帧数，保证每个 UDP/设备块尺寸稳定。"""
    if frames < 1:
        raise ValueError("frames must be positive")
    arr = np.asarray(pcm, dtype=np.int16)
    if arr.ndim != 2:
        raise ValueError("PCM must have shape (frames, channels)")
    if arr.shape[0] == frames:
        return arr
    if arr.shape[0] > frames:
        return arr[:frames]
    out = np.zeros((frames, arr.shape[1]), dtype=np.int16)
    if arr.shape[0]:
        out[:arr.shape[0]] = arr
    return out


def to_stereo(pcm: np.ndarray) -> np.ndarray:
    """任意声道数 -> 立体声（1 声道复制；>2 声道按 5.1/7.1 标准下混）。"""
    ch = pcm.shape[1]
    if ch == 2:
        return pcm
    if ch == 1:
        return np.repeat(pcm, 2, axis=1)
    f = pcm.astype(np.float32)
    if ch >= 6:
        # Windows WAVEFORMATEXTENSIBLE 顺序：FL, FR, FC, LFE, BL/SL, BR/SR, (SL, SR)
        left = f[:, 0] + 0.7071 * f[:, 2] + 0.7071 * f[:, 4]
        right = f[:, 1] + 0.7071 * f[:, 2] + 0.7071 * f[:, 5]
        if ch >= 8:
            left = left + 0.7071 * f[:, 6]
            right = right + 0.7071 * f[:, 7]
        scale = 1.0 / (1.0 + 0.7071 * (3 if ch >= 8 else 2))
        out = np.stack((left * scale, right * scale), axis=1)
        return np.clip(np.rint(out), -32768, 32767).astype(np.int16)
    return pcm[:, :2]


def to_mono(pcm: np.ndarray) -> np.ndarray:
    """多声道 -> 单声道（取平均）。"""
    if pcm.shape[1] == 1:
        return pcm
    return np.clip(np.rint(pcm.mean(axis=1, keepdims=True)), -32768, 32767).astype(np.int16)


def peak_level(pcm: np.ndarray) -> float:
    """归一化峰值 0.0~1.0，用于电平显示。"""
    if pcm.size == 0:
        return 0.0
    return float(np.abs(pcm.astype(np.int32)).max()) / 32768.0


def apply_gain(pcm: np.ndarray, gain: float) -> np.ndarray:
    """按线性增益缩放 16-bit PCM，带饱和限幅避免整数溢出爆音。"""
    if pcm.size == 0 or abs(gain - 1.0) < 1e-4:
        return pcm
    if gain <= 1e-4:
        return np.zeros_like(pcm)
    scaled = pcm.astype(np.float32) * float(gain)
    return np.clip(np.rint(scaled), -32768, 32767).astype(np.int16)


class NoiseGate:
    """带平滑起音/保持/释放包络的简易噪声门，用于抑制麦克风底噪。"""

    def __init__(self, threshold: float = 0.0, hold_frames: int = 18):
        self.threshold = max(0.0, float(threshold))
        self.hold_frames = max(1, int(hold_frames))
        self._gain = 1.0
        self._hold_left = 0

    def set_threshold(self, threshold: float) -> None:
        self.threshold = max(0.0, float(threshold))
        if self.threshold <= 0.0:
            self._gain = 1.0
            self._hold_left = 0

    def reset(self) -> None:
        self._gain = 1.0
        self._hold_left = 0

    def process(self, pcm: np.ndarray) -> np.ndarray:
        if pcm.size == 0 or self.threshold <= 1e-5:
            return pcm
        rms = float(np.sqrt(np.mean(pcm.astype(np.float32) ** 2))) / 32768.0
        if rms >= self.threshold:
            self._hold_left = self.hold_frames
            target = 1.0
        elif self._hold_left > 0:
            self._hold_left -= 1
            target = 1.0
        else:
            # 轻度衰减至 0.02 而非骤降为 0，听感更自然无开关咔嗒声
            target = 0.02
        alpha = 0.65 if target > self._gain else 0.18
        prev = self._gain
        self._gain = prev + (target - prev) * alpha
        if abs(self._gain - 1.0) < 1e-3 and abs(prev - 1.0) < 1e-3:
            return pcm
        n = pcm.shape[0]
        env = np.linspace(prev, self._gain, n, dtype=np.float32)[:, None]
        out = pcm.astype(np.float32) * env
        return np.clip(np.rint(out), -32768, 32767).astype(np.int16)


def generate_test_tone(duration_sec: float = 0.45,
                       rate: int = P.SAMPLE_RATE,
                       channels: int = 2) -> np.ndarray:
    """生成一段柔和的双音提示音，用于验证音频链路或虚拟声卡。"""
    n = max(1, int(round(duration_sec * rate)))
    t = np.arange(n, dtype=np.float64) / rate
    half = n // 2
    freq = np.where(np.arange(n) < half, 587.33, 880.0)  # D5 -> A5
    phase = np.cumsum(2.0 * math.pi * freq / rate)
    wave = np.sin(phase)
    # 淡入淡出避免爆音
    fade = min(int(0.02 * rate), n // 4)
    env = np.ones(n, dtype=np.float64)
    if fade > 0:
        env[:fade] = np.linspace(0.0, 1.0, fade)
        env[-fade:] = np.linspace(1.0, 0.0, fade)
    mono = np.clip(np.rint(wave * env * 9000.0), -32768, 32767).astype(np.int16)
    return np.repeat(mono[:, None], channels, axis=1)
