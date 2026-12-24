"""核心引擎：设备发现、信任免确认配对、自动重连、双向控制、音频 DSP 与收发线程。"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from pathlib import Path
import json
import random
import secrets
import socket
import threading
import time
from typing import Callable, Deque, Dict, List, Optional

import numpy as np

from . import audio as A
from . import config as C
from . import protocol as P
from . import sys_audio as SA
from . import updater as U
from .network import (
    AddressEntry,
    JitterBuffer,
    Transport,
    local_address_entries,
    local_addresses,
    pcm_from_payload,
)

ST_PENDING = "pending"
ST_CONNECTED = "connected"
ST_DISCONNECTED = "disconnected"

_PAIR_TIMEOUT_SEC = 30.0
_PRUNE_OFFLINE_SEC = 15.0


@dataclass
class PhoneDevice:
    id: str
    name: str
    addr: tuple
    model: str = ""
    bluetooth: bool = False
    trusted: bool = False
    output_route: str = ""
    focus_paused: bool = False
    mic_mode: str = "raw"
    app_version: str = ""
    app_version_code: int = 0
    last_seen: float = 0.0
    role: str = P.ROLE_SPEAKER
    state: str = ST_DISCONNECTED
    pair_code: str = ""
    pending_token: str = ""
    pair_started_at: float = 0.0
    role_updated_at: float = 0.0
    # 链路统计
    rtt_ms: float = 0.0
    packets_sent: int = 0
    packets_recv: int = 0
    bytes_sent: int = 0
    bytes_recv: int = 0
    bitrate_kbps: float = 0.0
    underruns: int = 0
    late: int = 0
    buffer_depth: int = 0
    phone_buffer_ms: float = 0.0
    phone_underruns: int = 0
    phone_late: int = 0
    level_out: float = 0.0
    level_in: float = 0.0

    @property
    def ip(self) -> str:
        return self.addr[0]

    @property
    def online(self) -> bool:
        return (time.time() - self.last_seen) < 4.0

    @property
    def mic_active(self) -> bool:
        return self.state == ST_CONNECTED and self.role in (P.ROLE_MIC, P.ROLE_BOTH)

    @property
    def speaker_active(self) -> bool:
        return self.state == ST_CONNECTED and self.role in (P.ROLE_SPEAKER, P.ROLE_BOTH)

    def reset_stats(self) -> None:
        self.rtt_ms = 0.0
        self.packets_sent = 0
        self.packets_recv = 0
        self.bytes_sent = 0
        self.bytes_recv = 0
        self.bitrate_kbps = 0.0
        self.underruns = 0
        self.late = 0
        self.buffer_depth = 0
        self.phone_buffer_ms = 0.0
        self.phone_underruns = 0
        self.phone_late = 0
        self.focus_paused = False
        self.level_out = 0.0
        self.level_in = 0.0


class Engine:
    """PC 端主引擎。GUI 通过回调与轮询获取状态。"""

    def __init__(self, port: int = P.PORT, config_file: Optional[Path] = None):
        self.port = port
        self._config_file = config_file
        self.cfg = C.load_config(config_file)
        self.pc_id: str = self.cfg["pc_id"]
        self.pc_name = self._hostname()
        self.transport = Transport(port)
        self.transport.on_packet = self._on_packet

        self.phones: Dict[str, PhoneDevice] = {}
        self._lock = threading.RLock()
        self._audio_lock = threading.Lock()
        self.last_pair_error: str = ""

        self.capture_device: Optional[A.DeviceInfo] = None
        self.mic_output_device: Optional[A.DeviceInfo] = None
        self.capture_stream_info: str = ""
        self.output_stream_info: str = ""

        # 持久化音控与网络选项
        self.speaker_volume: float = float(self.cfg["speaker_volume"])
        self.speaker_muted: bool = bool(self.cfg["speaker_muted"])
        self.mic_gain: float = float(self.cfg["mic_gain"])
        self.mic_muted: bool = bool(self.cfg["mic_muted"])
        self.noise_gate_threshold: float = float(self.cfg["noise_gate"])
        self.buffer_preset: str = str(self.cfg["buffer_preset"])
        self.auto_reconnect: bool = bool(self.cfg["auto_reconnect"])
        self.minimize_to_tray: bool = bool(self.cfg["minimize_to_tray"])
        self.auto_start: bool = bool(self.cfg["auto_start"])
        self.auto_switch_default_mic: bool = bool(self.cfg["auto_switch_default_mic"])
        self._saved_default_capture_ids: Dict[str, str] = dict(self.cfg["saved_default_capture_ids"])
        self._sys_mic_lock = threading.Lock()
        self._sys_mic_active_id: str = ""
        self._suppress_auto_reconnect: bool = False
        self._manual_hosts: List[str] = list(self.cfg["manual_hosts"])
        self._trusted_phones: Dict[str, Dict[str, str]] = dict(self.cfg["trusted_phones"])

        self._running = False
        self._threads: List[threading.Thread] = []

        # 音频线程控制
        self._send_stop = threading.Event()
        self._play_stop = threading.Event()
        self._send_thread: Optional[threading.Thread] = None
        self._play_thread: Optional[threading.Thread] = None
        self._jitter = JitterBuffer(target_depth=C.preset_depth(self.buffer_preset))
        self._noise_gate = A.NoiseGate(self.noise_gate_threshold)
        self._test_tone_send: Deque[np.ndarray] = deque()
        self._test_tone_lock = threading.Lock()
        self._lan_apk_server = U.LanApkServer()

        # 速率统计快照
        self._last_rate_ts = time.monotonic()
        self._last_rate_bytes: Dict[str, int] = {}

        # 回调
        self.on_event: Optional[Callable[[str, dict], None]] = None

    # ------------------------------------------------------------------ 配置

    def _save_cfg(self) -> None:
        self.cfg["pc_id"] = self.pc_id
        self.cfg["speaker_volume"] = round(self.speaker_volume, 3)
        self.cfg["speaker_muted"] = self.speaker_muted
        self.cfg["mic_gain"] = round(self.mic_gain, 3)
        self.cfg["mic_muted"] = self.mic_muted
        self.cfg["noise_gate"] = round(self.noise_gate_threshold, 4)
        self.cfg["buffer_preset"] = self.buffer_preset
        self.cfg["auto_reconnect"] = self.auto_reconnect
        self.cfg["minimize_to_tray"] = self.minimize_to_tray
        self.cfg["auto_start"] = self.auto_start
        self.cfg["auto_switch_default_mic"] = self.auto_switch_default_mic
        self.cfg["saved_default_capture_ids"] = dict(self._saved_default_capture_ids)
        self.cfg["manual_hosts"] = list(self._manual_hosts[:10])
        self.cfg["trusted_phones"] = dict(self._trusted_phones)
        if self.capture_device is not None:
            self.cfg["capture_device_name"] = self.capture_device.name
        if self.mic_output_device is not None:
            self.cfg["mic_output_device_name"] = self.mic_output_device.name
        C.save_config(self.cfg, self._config_file)

    def save_device_prefs(self) -> None:
        self._save_cfg()

    def set_speaker_volume(self, volume: float) -> None:
        self.speaker_volume = max(0.0, min(1.5, float(volume)))
        self._save_cfg()

    def set_speaker_muted(self, muted: bool, sync: bool = True) -> None:
        self.speaker_muted = bool(muted)
        self._save_cfg()
        if sync:
            dev = self._active_device()
            if dev is not None:
                self.transport.send_json(dev.addr, P.T_CONTROL, {
                    "cmd": "mute",
                    "speaker_muted": self.speaker_muted,
                    "mic_muted": self.mic_muted,
                })
        self._emit("mute_changed", {
            "speaker_muted": self.speaker_muted,
            "mic_muted": self.mic_muted,
        })

    def set_mic_gain(self, gain: float) -> None:
        self.mic_gain = max(0.0, min(2.0, float(gain)))
        self._save_cfg()

    def set_mic_muted(self, muted: bool, sync: bool = True) -> None:
        self.mic_muted = bool(muted)
        self._save_cfg()
        if sync:
            dev = self._active_device()
            if dev is not None:
                self.transport.send_json(dev.addr, P.T_CONTROL, {
                    "cmd": "mute",
                    "speaker_muted": self.speaker_muted,
                    "mic_muted": self.mic_muted,
                })
        self._emit("mute_changed", {
            "speaker_muted": self.speaker_muted,
            "mic_muted": self.mic_muted,
        })

    def set_noise_gate(self, threshold: float) -> None:
        self.noise_gate_threshold = max(0.0, min(0.2, float(threshold)))
        self._noise_gate.set_threshold(self.noise_gate_threshold)
        self._save_cfg()

    def set_buffer_preset(self, preset: str) -> None:
        if preset not in C.BUFFER_PRESETS:
            return
        self.buffer_preset = preset
        depth = C.preset_depth(preset)
        self._jitter.set_target(depth)
        self._save_cfg()
        dev = self._active_device()
        if dev is not None:
            self.transport.send_json(dev.addr, P.T_CONTROL, {
                "cmd": "config",
                "target_depth": depth,
            })

    def set_auto_reconnect(self, enabled: bool) -> None:
        self.auto_reconnect = bool(enabled)
        if enabled:
            self._suppress_auto_reconnect = False
        self._save_cfg()

    def set_minimize_to_tray(self, enabled: bool) -> None:
        self.minimize_to_tray = bool(enabled)
        self._save_cfg()

    def set_auto_start(self, enabled: bool) -> None:
        self.auto_start = bool(enabled)
        self._save_cfg()

    def set_auto_switch_default_mic(self, enabled: bool) -> None:
        self.auto_switch_default_mic = bool(enabled)
        self._save_cfg()
        self._sync_system_default_mic()

    def _activate_system_default_mic(self) -> None:
        if not self.auto_switch_default_mic or self.mic_output_device is None:
            self._restore_system_default_mic()
            return
        with self._sys_mic_lock:
            endpoints = SA.list_capture_endpoints()
            target = SA.match_virtual_capture_endpoint(self.mic_output_device.name, endpoints)
            if target is None:
                # 切到了非虚拟输出设备，若此前接管过则恢复原默认麦
                need_restore = bool(self._saved_default_capture_ids)
            else:
                need_restore = False
                if not self._saved_default_capture_ids:
                    defaults = SA.get_default_capture_endpoints()
                    if not defaults:
                        return
                    if all(dev_id == target.id for dev_id in defaults.values()):
                        # 用户自己已将系统默认输入设为目标虚拟麦，不抢占、断开也不覆盖。
                        self._sys_mic_active_id = target.id
                        return
                    self._saved_default_capture_ids = {str(k): v for k, v in defaults.items()}
                    self._save_cfg()
                elif self._sys_mic_active_id == target.id:
                    return
                if SA.set_default_capture_endpoint(target.id):
                    self._sys_mic_active_id = target.id
                    self._emit("sys_mic_changed", {"mode": "switched", "name": target.name})
                return
        if need_restore:
            self._restore_system_default_mic()

    def _restore_system_default_mic(self) -> None:
        with self._sys_mic_lock:
            saved = dict(self._saved_default_capture_ids)
            self._sys_mic_active_id = ""
            if not saved:
                return
            self._saved_default_capture_ids.clear()
            self._save_cfg()
            endpoints = SA.list_capture_endpoints()
            available_ids = {ep.id for ep in endpoints}
            ep_names = {ep.id: ep.name for ep in endpoints}
            restored_name = ""
            for role_str, dev_id in saved.items():
                if dev_id in available_ids:
                    try:
                        role_int = int(role_str)
                    except ValueError:
                        continue
                    if SA.set_default_capture_endpoint(dev_id, role_int) and not restored_name:
                        restored_name = ep_names.get(dev_id, "")
            if restored_name:
                self._emit("sys_mic_changed", {"mode": "restored", "name": restored_name})

    def _sync_system_default_mic(self) -> None:
        dev = self._active_device()
        want_virtual = (
            self._running
            and self.auto_switch_default_mic
            and dev is not None
            and dev.mic_active
        )
        if want_virtual:
            self._activate_system_default_mic()
        else:
            self._restore_system_default_mic()

    def is_trusted(self, phone_id: str) -> bool:
        return phone_id in self._trusted_phones

    def revoke_trust(self, phone_id: str) -> None:
        addr = None
        with self._lock:
            self._trusted_phones.pop(phone_id, None)
            dev = self.phones.get(phone_id)
            if dev is not None:
                dev.trusted = False
                addr = dev.addr
        self._save_cfg()
        if addr is not None:
            self.transport.send_json(addr, P.T_CONTROL, {"cmd": "revoke_trust"})

    def manual_hosts(self) -> List[str]:
        with self._lock:
            return list(self._manual_hosts)

    def probe_host(self, host: str) -> Optional[str]:
        """手动探测指定 IP/主机上的手机端，绕过局域网广播隔离。"""
        text = host.strip()
        if not text:
            return None
        try:
            ip = socket.gethostbyname(text)
        except OSError:
            return None
        with self._lock:
            if ip in self._manual_hosts:
                self._manual_hosts.remove(ip)
            self._manual_hosts.insert(0, ip)
            self._manual_hosts = self._manual_hosts[:10]
        self._save_cfg()
        self.transport.send_json((ip, self.port), P.T_HELLO_PC, self._hello_payload())
        return ip

    def remove_manual_host(self, host: str) -> None:
        with self._lock:
            if host in self._manual_hosts:
                self._manual_hosts.remove(host)
        self._save_cfg()

    def play_test_tone(self) -> str:
        """发送或播放一段柔和测试音，用于验证音频链路。"""
        dev = self._active_device()
        if dev is not None and dev.speaker_active:
            tone = A.generate_test_tone(0.45, P.SAMPLE_RATE, 2)
            chunks = [
                tone[i:i + P.SAMPLES_PER_PACKET]
                for i in range(0, tone.shape[0], P.SAMPLES_PER_PACKET)
            ]
            with self._test_tone_lock:
                self._test_tone_send.clear()
                self._test_tone_send.extend(chunks)
            return "已向手机发送测试提示音"

        out_dev = self.mic_output_device
        if out_dev is None:
            return "请先连接手机（开启音响）或选择一个输出设备"

        def _play_local():
            try:
                stream, rate, ch = self._open_stream(out_dev, capture=False)
            except Exception as exc:
                self._emit("error", {"msg": f"无法打开测试输出设备：{exc}"})
                return
            try:
                tone = A.generate_test_tone(0.45, rate, ch)
                stream.write(tone)
            except Exception:
                pass
            finally:
                stream.close()

        threading.Thread(target=_play_local, daemon=True, name="sb-test-tone").start()
        return f"已在 {out_dev.name} 播放测试提示音"

    # ------------------------------------------------------------------ 基础

    @staticmethod
    def _hostname() -> str:
        try:
            return socket.gethostname()
        except Exception:
            return "PC"

    def _emit(self, kind: str, data: dict) -> None:
        if self.on_event:
            try:
                self.on_event(kind, data)
            except Exception:
                pass

    def _hello_payload(self) -> dict:
        return {
            "id": self.pc_id,
            "name": self.pc_name,
            "port": self.port,
            "rate": P.SAMPLE_RATE,
        }

    def _pair_offer_payload(self, role: str, code: str, trust_token: str,
                            new_token: str) -> dict:
        return {
            "pc_id": self.pc_id,
            "pc_name": self.pc_name,
            "role": role,
            "code": code,
            "trust_token": trust_token,
            "new_token": new_token,
            "target_depth": C.preset_depth(self.buffer_preset),
            "mic_muted": self.mic_muted,
            "speaker_muted": self.speaker_muted,
            "rate": P.SAMPLE_RATE,
            "samples_per_packet": P.SAMPLES_PER_PACKET,
            "speaker_channels": 2,
            "mic_channels": 1,
        }

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        # 若上次异常退出残留了接管记录，启动时自动恢复原系统默认麦克风。
        if self._saved_default_capture_ids:
            self._restore_system_default_mic()
        self.transport.start()
        t = threading.Thread(target=self._discovery_loop, daemon=True, name="sb-disc")
        t.start()
        self._threads.append(t)
        t2 = threading.Thread(target=self._ping_loop, daemon=True, name="sb-ping")
        t2.start()
        self._threads.append(t2)

    def stop(self) -> None:
        self._running = False
        with self._lock:
            active_ids = [
                pid for pid, dev in self.phones.items()
                if dev.state != ST_DISCONNECTED
            ]
        for pid in active_ids:
            self.disconnect(pid, notify=True, manual=False)
        self._stop_audio_threads()
        self._restore_system_default_mic()
        self._lan_apk_server.stop()
        self.transport.stop()
        self._save_cfg()

    def notify_phone_update(self, phone_id: str, apk_info: U.LocalApkInfo) -> bool:
        """启动局域网 APK 分发服务并通知指定手机下载更新。"""
        with self._lock:
            dev = self.phones.get(phone_id)
            if dev is None or not dev.online:
                return False
            addr = dev.addr
        port = self._lan_apk_server.set_apk(apk_info)
        if not port:
            return False
        self.transport.send_json(addr, P.T_CONTROL, {
            "cmd": "update_available",
            "version": apk_info.version,
            "version_code": apk_info.version_code,
            "port": port,
            "sha256": apk_info.sha256,
            "size": apk_info.size,
            "notes": apk_info.notes,
        })
        return True

    def addresses(self) -> List[str]:
        return local_addresses()

    def address_entries(self) -> List[AddressEntry]:
        return local_address_entries()

    # ------------------------------------------------------------------ 发现

    def _discovery_loop(self) -> None:
        while self._running:
            hello = self._hello_payload()
            self.transport.broadcast_json(P.T_HELLO_PC, hello)
            # 对已知手机与手动添加的 IP 也单播 HELLO_PC，规避路由器丢弃广播包；
            # 对待确认手机定期重发 PAIR_OFFER，防首个 UDP 包丢失。
            with self._lock:
                known_addrs = {
                    d.addr for d in self.phones.values()
                    if d.online or d.state != ST_DISCONNECTED
                }
                for host in self._manual_hosts:
                    known_addrs.add((host, self.port))
                pending_offers = [
                    (d.addr, d.role, d.pair_code,
                     self._trusted_phones.get(d.id, {}).get("token", ""),
                     d.pending_token)
                    for d in self.phones.values()
                    if d.state == ST_PENDING and d.pair_code
                ]
            for addr in known_addrs:
                self.transport.send_json(addr, P.T_HELLO_PC, hello)
            for addr, role, code, trust_token, new_token in pending_offers:
                self.transport.send_json(
                    addr, P.T_PAIR_OFFER,
                    self._pair_offer_payload(role, code, trust_token, new_token),
                )
            self._prune_offline()
            self._maybe_auto_reconnect()
            time.sleep(1.0)

    def _maybe_auto_reconnect(self) -> None:
        if not self.auto_reconnect or self._suppress_auto_reconnect:
            return
        target_id: Optional[str] = None
        default_role = self.cfg.get("default_role", P.ROLE_SPEAKER)
        last_id = self.cfg.get("last_phone_id", "")
        with self._lock:
            if any(d.state in (ST_CONNECTED, ST_PENDING) for d in self.phones.values()):
                return
            candidates = [
                d for d in self.phones.values()
                if d.online and d.id in self._trusted_phones
            ]
            if not candidates:
                return
            # 优先重连上次连接的信任设备
            chosen = next((d for d in candidates if d.id == last_id), candidates[0])
            target_id = chosen.id
        if target_id:
            self.request_pair(target_id, default_role)

    def _prune_offline(self) -> None:
        now = time.time()
        timed_out = []
        expired_pending = []
        with self._lock:
            for dev in list(self.phones.values()):
                if dev.state == ST_PENDING and dev.pair_started_at and (
                    now - dev.pair_started_at > _PAIR_TIMEOUT_SEC
                ):
                    addr = dev.addr
                    dev.state = ST_DISCONNECTED
                    dev.pair_code = ""
                    dev.pending_token = ""
                    dev.pair_started_at = 0.0
                    dev.reset_stats()
                    expired_pending.append((dev.id, addr))
                elif dev.state != ST_DISCONNECTED and not dev.online:
                    was_connected = dev.state == ST_CONNECTED
                    dev.state = ST_DISCONNECTED
                    dev.pair_code = ""
                    dev.pending_token = ""
                    dev.pair_started_at = 0.0
                    dev.reset_stats()
                    timed_out.append((dev.id, was_connected))
            stale_ids = [
                pid for pid, dev in self.phones.items()
                if dev.state == ST_DISCONNECTED and (now - dev.last_seen) > _PRUNE_OFFLINE_SEC
            ]
            for pid in stale_ids:
                del self.phones[pid]
            has_connected = any(d.state == ST_CONNECTED for d in self.phones.values())
        for pid, addr in expired_pending:
            self.transport.send(addr, P.T_PAIR_REJECT, b"")
            self._emit("disconnected", {"id": pid, "reason": "pair_timeout"})
        for pid, _was_connected in timed_out:
            self._emit("disconnected", {"id": pid, "reason": "timeout"})
        if (timed_out or expired_pending) and not has_connected:
            self._stop_audio_threads()

    def _ping_loop(self) -> None:
        while self._running:
            now = time.monotonic()
            dt = max(0.2, now - self._last_rate_ts)
            self._last_rate_ts = now
            with self._lock:
                targets = []
                for dev in self.phones.values():
                    if dev.state == ST_CONNECTED:
                        targets.append(dev.addr)
                        total_bytes = dev.bytes_sent + dev.bytes_recv
                        prev = self._last_rate_bytes.get(dev.id, total_bytes)
                        delta = max(0, total_bytes - prev)
                        self._last_rate_bytes[dev.id] = total_bytes
                        kbps = (delta * 8.0) / (dt * 1000.0)
                        dev.bitrate_kbps = (
                            dev.bitrate_kbps * 0.5 + kbps * 0.5 if dev.bitrate_kbps else kbps
                        )
                    else:
                        self._last_rate_bytes.pop(dev.id, None)
            for addr in targets:
                self.transport.send(addr, P.T_PING, b"")
            time.sleep(1.0)

    # ------------------------------------------------------------------ 收包

    def _on_packet(self, addr, mtype, seq, ts, payload) -> None:
        if mtype == P.T_HELLO_PHONE:
            self._on_hello_phone(addr, payload)
        elif mtype == P.T_PAIR_ACCEPT:
            self._on_pair_accept(addr, payload)
        elif mtype == P.T_PAIR_REJECT:
            self._on_pair_reject(addr, payload)
        elif mtype == P.T_AUDIO:
            self._on_audio(addr, seq, payload)
        elif mtype == P.T_PONG:
            self._on_pong(addr, payload, ts)
        elif mtype == P.T_STATS:
            self._on_stats(addr, payload)
        elif mtype == P.T_CONTROL:
            self._on_control(addr, payload)
        elif mtype == P.T_BYE:
            self._on_bye(addr)

    def _on_hello_phone(self, addr, payload: bytes) -> None:
        try:
            info = json.loads(payload.decode("utf-8"))
        except Exception:
            return
        pid = str(info.get("id") or addr[0])
        with self._lock:
            for old_id, old_dev in list(self.phones.items()):
                if old_id != pid and old_dev.addr[0] == addr[0] and old_dev.state == ST_DISCONNECTED:
                    del self.phones[old_id]
            dev = self.phones.get(pid)
            is_new = dev is None
            if dev is None:
                dev = PhoneDevice(
                    id=pid,
                    name=info.get("name", "手机"),
                    addr=addr,
                    role=self.cfg.get("default_role", P.ROLE_SPEAKER),
                )
                self.phones[pid] = dev
            dev.addr = addr
            dev.name = info.get("name", dev.name)
            dev.model = info.get("model", dev.model)
            dev.bluetooth = bool(info.get("bluetooth", False))
            dev.trusted = pid in self._trusted_phones
            if info.get("output_route"):
                dev.output_route = str(info.get("output_route"))
            if info.get("app_version"):
                dev.app_version = str(info.get("app_version"))
            if info.get("app_version_code") is not None:
                try:
                    dev.app_version_code = int(info.get("app_version_code"))
                except (ValueError, TypeError):
                    pass
            dev.last_seen = time.time()
        if is_new:
            self.transport.send_json(addr, P.T_HELLO_PC, self._hello_payload())
            self._emit("phone_found", {"id": pid})

    def _on_pair_accept(self, addr, payload: bytes) -> None:
        try:
            info = json.loads(payload.decode("utf-8"))
        except Exception:
            info = {}
        pid_hint = str(info.get("id") or "")
        save_needed = False
        with self._lock:
            dev = self._find_phone(addr, pid_hint)
            if dev is None or dev.state != ST_PENDING:
                return
            if any(d.state == ST_CONNECTED and d.id != dev.id for d in self.phones.values()):
                return
            returned_code = str(info.get("code") or "")
            if returned_code and returned_code != dev.pair_code:
                return
            # 若手机端确认信任且 token 匹配，则持久化为已信任设备。
            returned_token = str(info.get("token") or "")
            existing_token = self._trusted_phones.get(dev.id, {}).get("token", "")
            if info.get("trusted") and returned_token and (
                returned_token == dev.pending_token or returned_token == existing_token
            ):
                self._trusted_phones[dev.id] = {
                    "token": returned_token,
                    "name": dev.name,
                }
                dev.trusted = True
                save_needed = True

            dev.addr = addr
            dev.state = ST_CONNECTED
            dev.last_seen = time.time()
            dev.pair_code = ""
            dev.pending_token = ""
            dev.pair_started_at = 0.0
            dev.role_updated_at = time.time()
            dev.reset_stats()
            self._suppress_auto_reconnect = False
            self.cfg["last_phone_id"] = dev.id
            self.cfg["default_role"] = dev.role
            save_needed = True
            role = dev.role
            dev_id = dev.id
            dev_addr = dev.addr
        if save_needed:
            self._save_cfg()
        # 连接建立后立刻下发当前缓冲档位与静音状态
        self.transport.send_json(dev_addr, P.T_CONTROL, {
            "cmd": "config",
            "target_depth": C.preset_depth(self.buffer_preset),
        })
        self.transport.send_json(dev_addr, P.T_CONTROL, {
            "cmd": "mute",
            "speaker_muted": self.speaker_muted,
            "mic_muted": self.mic_muted,
        })
        self._apply_role(role)
        self._emit("connected", {"id": dev_id, "role": role})

    def _on_pair_reject(self, addr, payload: bytes) -> None:
        try:
            info = json.loads(payload.decode("utf-8")) if payload else {}
        except Exception:
            info = {}
        pid_hint = str(info.get("id") or "")
        with self._lock:
            dev = self._find_phone(addr, pid_hint)
            if dev is None or dev.state != ST_PENDING:
                return
            dev.state = ST_DISCONNECTED
            dev.pair_code = ""
            dev.pending_token = ""
            dev.pair_started_at = 0.0
            dev.reset_stats()
            pid = dev.id
        self._emit("pair_rejected", {"id": pid})

    def _on_audio(self, addr, seq: int, payload: bytes) -> None:
        with self._lock:
            dev = self._find_phone(addr)
            if dev is None or not dev.mic_active:
                return
            dev.packets_recv += 1
            dev.bytes_recv += len(payload) + P.HEADER_SIZE
            dev.last_seen = time.time()
        pcm = pcm_from_payload(payload, 1)
        if pcm is None:
            return
        self._jitter.push(seq, pcm)

    def _on_pong(self, addr, payload: bytes, sent_ts: int) -> None:
        now = Transport.now_ms()
        rtt = (now - sent_ts) & 0xFFFFFFFFFFFFFFFF
        if rtt > 10000:
            return
        with self._lock:
            dev = self._find_phone(addr)
            if dev is None:
                return
            dev.rtt_ms = dev.rtt_ms * 0.7 + rtt * 0.3 if dev.rtt_ms else float(rtt)
            dev.last_seen = time.time()

    def _on_stats(self, addr, payload: bytes) -> None:
        try:
            info = json.loads(payload.decode("utf-8"))
        except Exception:
            return
        pid_hint = str(info.get("id") or "")
        resend_role = None
        resend_depth = None
        send_bye = False
        now = time.time()
        with self._lock:
            dev = self._find_phone(addr, pid_hint)
            if dev is None:
                return
            dev.last_seen = now
            phone_pc = str(info.get("connected_pc") or "")
            phone_role = str(info.get("role") or "")
            if dev.state == ST_CONNECTED:
                dev.phone_buffer_ms = float(info.get("buffer_ms", 0.0))
                dev.phone_underruns = int(info.get("underruns", 0))
                dev.phone_late = int(info.get("late", 0))
                if "output_route" in info:
                    dev.output_route = str(info.get("output_route") or "")
                if "focus_paused" in info:
                    dev.focus_paused = bool(info.get("focus_paused"))
                if "mic_mode" in info:
                    dev.mic_mode = str(info.get("mic_mode") or "raw")
                if info.get("app_version"):
                    dev.app_version = str(info.get("app_version"))
                if info.get("app_version_code") is not None:
                    try:
                        dev.app_version_code = int(info.get("app_version_code"))
                    except (ValueError, TypeError):
                        pass
                if phone_role and phone_role != dev.role and (now - dev.role_updated_at) > 2.0:
                    resend_role = (dev.addr, dev.role)
                want_depth = C.preset_depth(self.buffer_preset)
                if "target_depth" in info and int(info.get("target_depth", want_depth)) != want_depth:
                    resend_depth = (dev.addr, want_depth)
            elif dev.state == ST_DISCONNECTED and phone_pc == self.pc_id:
                send_bye = True
        if resend_role is not None:
            self.transport.send_json(resend_role[0], P.T_CONTROL,
                                     {"cmd": "role", "role": resend_role[1]})
        if resend_depth is not None:
            self.transport.send_json(resend_depth[0], P.T_CONTROL,
                                     {"cmd": "config", "target_depth": resend_depth[1]})
        elif send_bye:
            self.transport.send(addr, P.T_BYE, b"")

    def _on_control(self, addr, payload: bytes) -> None:
        try:
            info = json.loads(payload.decode("utf-8"))
        except Exception:
            return
        cmd = info.get("cmd")
        if cmd == "bye":
            self._on_bye(addr)
        elif cmd == "role":
            new_role = str(info.get("role") or "")
            if new_role not in (P.ROLE_MIC, P.ROLE_SPEAKER, P.ROLE_BOTH):
                return
            with self._lock:
                dev = self._find_phone(addr)
                if dev is None or dev.state != ST_CONNECTED:
                    return
                if dev.role == new_role:
                    return
                dev.role = new_role
                dev.role_updated_at = time.time()
                if new_role == P.ROLE_SPEAKER:
                    dev.level_in = 0.0
                elif new_role == P.ROLE_MIC:
                    dev.level_out = 0.0
                self.cfg["default_role"] = new_role
                pid = dev.id
            self._save_cfg()
            self._apply_role(new_role)
            self._emit("role_changed", {"id": pid, "role": new_role})
        elif cmd == "mute":
            changed = False
            with self._lock:
                dev = self._find_phone(addr)
                if dev is None or dev.state != ST_CONNECTED:
                    return
            if "mic_muted" in info:
                val = bool(info["mic_muted"])
                if val != self.mic_muted:
                    self.mic_muted = val
                    changed = True
            if "speaker_muted" in info:
                val = bool(info["speaker_muted"])
                if val != self.speaker_muted:
                    self.speaker_muted = val
                    changed = True
            if changed:
                self._save_cfg()
                self._emit("mute_changed", {
                    "speaker_muted": self.speaker_muted,
                    "mic_muted": self.mic_muted,
                })
        elif cmd == "revoke_trust":
            with self._lock:
                dev = self._find_phone(addr, str(info.get("id") or ""))
                if dev is not None:
                    self._trusted_phones.pop(dev.id, None)
                    dev.trusted = False
            self._save_cfg()
        elif cmd == "connect_req":
            # 手机端点击“连接电脑”主动发起连接
            pid = str(info.get("id") or addr[0])
            req_role = str(info.get("role") or "")
            if req_role not in (P.ROLE_MIC, P.ROLE_SPEAKER, P.ROLE_BOTH):
                req_role = self.cfg.get("default_role", P.ROLE_SPEAKER)
            with self._lock:
                dev = self.phones.get(pid)
                if dev is None:
                    dev = PhoneDevice(
                        id=pid,
                        name=str(info.get("name") or "手机"),
                        addr=addr,
                        model=str(info.get("model") or ""),
                        bluetooth=bool(info.get("bluetooth", False)),
                        trusted=pid in self._trusted_phones,
                    )
                    self.phones[pid] = dev
                dev.addr = addr
                dev.last_seen = time.time()
                if dev.state != ST_DISCONNECTED:
                    return
                if any(d.state in (ST_CONNECTED, ST_PENDING) for d in self.phones.values()):
                    return
            self._suppress_auto_reconnect = False
            self.request_pair(pid, req_role)

    def _on_bye(self, addr) -> None:
        with self._lock:
            dev = self._find_phone(addr)
            if dev is None or dev.state == ST_DISCONNECTED:
                return
            dev.state = ST_DISCONNECTED
            dev.pair_code = ""
            dev.pending_token = ""
            dev.pair_started_at = 0.0
            dev.reset_stats()
            pid = dev.id
            others = any(d.state == ST_CONNECTED for d in self.phones.values())
        # 手机主动断开后，本次会话暂停自动重连，避免立刻又连回去。
        self._suppress_auto_reconnect = True
        if not others:
            self._stop_audio_threads()
        self._emit("disconnected", {"id": pid, "reason": "bye"})

    def _find_phone(self, addr, phone_id: Optional[str] = None) -> Optional[PhoneDevice]:
        if phone_id and phone_id in self.phones:
            return self.phones[phone_id]
        candidates = [dev for dev in self.phones.values() if dev.addr[0] == addr[0]]
        if not candidates:
            return None
        state_rank = {ST_CONNECTED: 3, ST_PENDING: 2, ST_DISCONNECTED: 1}
        return max(
            candidates,
            key=lambda d: (state_rank.get(d.state, 0), 1 if d.online else 0, d.last_seen),
        )

    def _find_by_addr(self, addr) -> Optional[PhoneDevice]:
        return self._find_phone(addr)

    # ------------------------------------------------------------------ 配对

    def request_pair(self, phone_id: str, role: str) -> Optional[str]:
        """向手机发起配对，返回配对码。已信任设备会在手机端自动免确认通过。"""
        self.last_pair_error = ""
        if role not in (P.ROLE_MIC, P.ROLE_SPEAKER, P.ROLE_BOTH):
            self.last_pair_error = "请至少打开一个功能开关（音响或麦克风）。"
            return None
        with self._lock:
            dev = self.phones.get(phone_id)
            if dev is None or not dev.online:
                self.last_pair_error = "该手机当前离线，请确认手机端 App 正在运行。"
                return None
            if dev.state in (ST_PENDING, ST_CONNECTED):
                self.last_pair_error = "该手机已在配对或连接中。"
                return None
            if any(
                d.state in (ST_CONNECTED, ST_PENDING)
                for d in self.phones.values()
                if d.id != phone_id
            ):
                self.last_pair_error = "已有另一台手机处于连接或配对中。请先断开或取消，再连接这台。"
                return None
            dev.role = role
            dev.state = ST_PENDING
            dev.pair_code = f"{random.randint(0, 999999):06d}"
            trust_token = self._trusted_phones.get(phone_id, {}).get("token", "")
            dev.pending_token = trust_token or secrets.token_hex(16)
            dev.pair_started_at = time.time()
            code = dev.pair_code
            new_token = dev.pending_token
            addr = dev.addr
            self.cfg["default_role"] = role
        self._suppress_auto_reconnect = False
        self.transport.send_json(
            addr, P.T_PAIR_OFFER,
            self._pair_offer_payload(role, code, trust_token, new_token),
        )
        self._emit("pair_offer", {"id": phone_id, "code": code})
        return code

    def set_role(self, phone_id: str, role: str) -> bool:
        if role not in (P.ROLE_MIC, P.ROLE_SPEAKER, P.ROLE_BOTH):
            return False
        with self._lock:
            dev = self.phones.get(phone_id)
            if dev is None or dev.state != ST_CONNECTED:
                return False
            dev.role = role
            dev.role_updated_at = time.time()
            if role == P.ROLE_SPEAKER:
                dev.level_in = 0.0
            elif role == P.ROLE_MIC:
                dev.level_out = 0.0
            self.cfg["default_role"] = role
            addr = dev.addr
        self._save_cfg()
        self.transport.send_json(addr, P.T_CONTROL, {"cmd": "role", "role": role})
        self._apply_role(role)
        self._emit("role_changed", {"id": phone_id, "role": role})
        return True

    def disconnect(self, phone_id: str, notify: bool = True, manual: bool = True) -> None:
        with self._lock:
            dev = self.phones.get(phone_id)
            if dev is None:
                return
            was_pending = dev.state == ST_PENDING
            was_active = dev.state != ST_DISCONNECTED
            dev.state = ST_DISCONNECTED
            dev.pair_code = ""
            dev.pending_token = ""
            dev.pair_started_at = 0.0
            dev.reset_stats()
            addr = dev.addr
        if manual:
            # 用户手动断开后不再自动重连，直到下次主动点击连接。
            self._suppress_auto_reconnect = True
        if notify and was_active:
            mtype = P.T_PAIR_REJECT if was_pending else P.T_BYE
            self.transport.send(addr, mtype, b"")
            self.transport.send(addr, mtype, b"")
        self._stop_audio_threads()
        if was_active:
            self._emit("disconnected", {"id": phone_id, "reason": "local"})

    # ------------------------------------------------------------------ 音频

    def _active_device(self) -> Optional[PhoneDevice]:
        with self._lock:
            for dev in self.phones.values():
                if dev.state == ST_CONNECTED:
                    return dev
        return None

    def _apply_role(self, role: str) -> None:
        with self._audio_lock:
            self._stop_audio_threads_locked()
            if role in (P.ROLE_SPEAKER, P.ROLE_BOTH):
                self._start_send_thread_locked()
            if role in (P.ROLE_MIC, P.ROLE_BOTH):
                self._start_play_thread_locked()
        self._sync_system_default_mic()

    def restart_audio(self) -> None:
        """设备下拉框变化后重新打开当前连接的音频流。"""
        with self._lock:
            dev = self._active_device()
            role = dev.role if dev is not None else ""
        if dev is not None and role:
            self._apply_role(role)

    def _stop_audio_threads(self) -> None:
        with self._audio_lock:
            self._stop_audio_threads_locked()
        self._sync_system_default_mic()

    def _stop_audio_threads_locked(self) -> None:
        self._send_stop.set()
        self._play_stop.set()
        for t in (self._send_thread, self._play_thread):
            if t and t.is_alive() and t is not threading.current_thread():
                t.join(timeout=1.5)
        self._send_thread = None
        self._play_thread = None
        self.capture_stream_info = ""
        self.output_stream_info = ""
        self._jitter.reset()
        self._noise_gate.reset()
        with self._test_tone_lock:
            self._test_tone_send.clear()

    def _start_send_thread_locked(self) -> None:
        if self.capture_device is None:
            self._emit("error", {"msg": "未选择采集设备，无法发送电脑声音。"})
            return
        self._send_stop = threading.Event()
        self._send_thread = threading.Thread(
            target=self._send_loop, args=(self._send_stop,),
            daemon=True, name="sb-send")
        self._send_thread.start()

    def _start_play_thread_locked(self) -> None:
        if self.mic_output_device is None:
            self._emit("error", {"msg": "未选择虚拟声卡，手机麦克风无处注入。"})
            return
        self._play_stop = threading.Event()
        self._jitter.reset()
        self._noise_gate.reset()
        self._play_thread = threading.Thread(
            target=self._play_loop, args=(self._play_stop,),
            daemon=True, name="sb-play")
        self._play_thread.start()

    @staticmethod
    def _stream_params(sample_rate: int) -> tuple[int, int]:
        rate = max(1, int(sample_rate or P.SAMPLE_RATE))
        frames = max(1, int(round(P.SAMPLES_PER_PACKET * rate / P.SAMPLE_RATE)))
        return rate, frames

    @staticmethod
    def _open_stream(device: A.DeviceInfo, capture: bool) -> tuple[A.AudioStream, int, int]:
        """以设备原生声道与采样率打开流，必要时逐级回退到 48 kHz / 2 声道。"""
        rate, frames = Engine._stream_params(device.sample_rate)
        candidates = [(device.channels, rate, frames)]
        if rate != P.SAMPLE_RATE:
            candidates.append((device.channels, P.SAMPLE_RATE, P.SAMPLES_PER_PACKET))
        if capture and device.channels > 2:
            candidates.append((2, rate, frames))
            if rate != P.SAMPLE_RATE:
                candidates.append((2, P.SAMPLE_RATE, P.SAMPLES_PER_PACKET))

        last_exc: Optional[Exception] = None
        for ch, r, f in candidates:
            try:
                stream = A.AudioStream(
                    device.index, ch, capture, frames_per_buffer=f, rate=r
                )
                return stream, r, ch
            except Exception as exc:
                last_exc = exc
        assert last_exc is not None
        raise last_exc

    @staticmethod
    def _format_rate(rate: int) -> str:
        if rate % 1000 == 0:
            return f"{rate // 1000} kHz"
        return f"{rate / 1000:.1f} kHz"

    def _send_loop(self, stop: threading.Event) -> None:
        """采集系统输出并发送给手机。"""
        dev = self.capture_device
        if dev is None:
            return
        try:
            stream, source_rate, actual_channels = self._open_stream(dev, capture=True)
        except Exception as exc:
            self._emit("error", {"msg": f"无法打开采集设备：{exc}"})
            return
        rate_tag = (
            self._format_rate(source_rate)
            if source_rate == P.SAMPLE_RATE
            else f"{self._format_rate(source_rate)}→48 kHz"
        )
        ch_tag = f"{actual_channels}ch" if actual_channels == 2 else f"{actual_channels}→2ch"
        self.capture_stream_info = f"{rate_tag} · {ch_tag}"

        resampler = A.StreamingResampler(source_rate, P.SAMPLE_RATE, actual_channels)
        chunker = A.FrameChunker(P.SAMPLES_PER_PACKET, actual_channels)
        idle_ticks = 0
        try:
            while not stop.is_set():
                dev_now = self._active_device()
                if dev_now is None or not dev_now.speaker_active:
                    time.sleep(0.05)
                    continue

                # 若用户触发了“测试发声”，按实时帧间隔优先发完测试音。
                tone_frame = None
                with self._test_tone_lock:
                    if self._test_tone_send:
                        tone_frame = self._test_tone_send.popleft()
                if tone_frame is not None:
                    frame_2ch = A.fit_frames(A.to_stereo(tone_frame), P.SAMPLES_PER_PACKET)
                    self.transport.send_audio(dev_now.addr, frame_2ch, 2)
                    dev_now.packets_sent += 1
                    dev_now.bytes_sent += frame_2ch.nbytes + P.HEADER_SIZE
                    dev_now.level_out = dev_now.level_out * 0.6 + A.peak_level(frame_2ch) * 0.4
                    time.sleep(P.SAMPLES_PER_PACKET / P.SAMPLE_RATE)
                    continue

                pcm = stream.read(timeout=0.05)
                if pcm is None or pcm.shape[0] == 0:
                    idle_ticks += 1
                    dev_now.level_out *= 0.5
                    if dev_now.level_out < 0.005:
                        dev_now.level_out = 0.0
                    if idle_ticks == 4:
                        resampler.reset()
                        chunker.reset()
                    continue
                idle_ticks = 0
                if source_rate != P.SAMPLE_RATE:
                    pcm = resampler.process(pcm)
                for frame in chunker.push(pcm):
                    stereo = A.to_stereo(frame)
                    if self.speaker_muted:
                        out_pcm = np.zeros_like(stereo)
                    else:
                        out_pcm = A.apply_gain(stereo, self.speaker_volume)
                    self.transport.send_audio(dev_now.addr, out_pcm, 2)
                    dev_now.packets_sent += 1
                    dev_now.bytes_sent += out_pcm.nbytes + P.HEADER_SIZE
                    dev_now.level_out = dev_now.level_out * 0.6 + A.peak_level(out_pcm) * 0.4
        except Exception as exc:
            if not stop.is_set():
                self._emit("error", {"msg": f"采集线程异常：{exc}"})
        finally:
            self.capture_stream_info = ""
            stream.close()

    def _play_loop(self, stop: threading.Event) -> None:
        """把手机麦克风音频写入虚拟声卡。"""
        dev = self.mic_output_device
        if dev is None:
            return
        try:
            stream, output_rate, actual_channels = self._open_stream(dev, capture=False)
        except Exception as exc:
            self._emit("error", {"msg": f"无法打开虚拟声卡：{exc}"})
            return
        rate_tag = (
            self._format_rate(output_rate)
            if output_rate == P.SAMPLE_RATE
            else f"48 kHz→{self._format_rate(output_rate)}"
        )
        self.output_stream_info = f"{rate_tag} · {actual_channels}ch"

        output_frames = max(1, int(round(P.SAMPLES_PER_PACKET * output_rate / P.SAMPLE_RATE)))
        silent = np.zeros((output_frames, actual_channels), dtype=np.int16)
        resampler = A.StreamingResampler(P.SAMPLE_RATE, output_rate, actual_channels)
        chunker = A.FrameChunker(output_frames, actual_channels)
        try:
            while not stop.is_set():
                pcm = self._jitter.pop()
                dev_now = self._active_device()
                if pcm is None or self.mic_muted:
                    stream.write(silent)
                    if dev_now:
                        dev_now.level_in *= 0.5
                        if dev_now.level_in < 0.005:
                            dev_now.level_in = 0.0
                        dev_now.buffer_depth = self._jitter.depth()
                        dev_now.underruns = self._jitter.underruns
                        dev_now.late = self._jitter.late
                    continue

                # 噪声门与增益在单声道原样上做，计算最轻且无左右声道门限差异。
                pcm = self._noise_gate.process(pcm)
                pcm = A.apply_gain(pcm, self.mic_gain)

                if actual_channels == 2:
                    pcm = A.to_stereo(pcm)
                else:
                    pcm = A.to_mono(pcm)
                if output_rate != P.SAMPLE_RATE:
                    pcm = resampler.process(pcm)
                    frames_out = chunker.push(pcm)
                    if not frames_out:
                        continue
                    for block in frames_out:
                        stream.write(block)
                        if dev_now:
                            dev_now.level_in = dev_now.level_in * 0.6 + A.peak_level(block) * 0.4
                else:
                    pcm = A.fit_frames(pcm, output_frames)
                    stream.write(pcm)
                    if dev_now:
                        dev_now.level_in = dev_now.level_in * 0.6 + A.peak_level(pcm) * 0.4
                if dev_now:
                    dev_now.buffer_depth = self._jitter.depth()
                    dev_now.underruns = self._jitter.underruns
                    dev_now.late = self._jitter.late
        except Exception as exc:
            if not stop.is_set():
                self._emit("error", {"msg": f"播放线程异常：{exc}"})
        finally:
            self.output_stream_info = ""
            stream.close()

    # ------------------------------------------------------------------ 查询

    def snapshot(self) -> List[PhoneDevice]:
        with self._lock:
            return list(self.phones.values())

    def connected_device(self) -> Optional[PhoneDevice]:
        with self._lock:
            return self._active_device()
