"""UDP 传输层与抖动缓冲。

单 socket 承载全部流量：
- PC 每秒广播 HELLO_PC，手机据此发现电脑
- 手机每秒广播 HELLO_PHONE，PC 据此列出可选手机
- 配对后音频包与控制包走同一端口
"""

import ctypes
from dataclasses import dataclass
import json
import socket
import struct
import subprocess
import sys
import threading
import time
from typing import Callable, Dict, List, Optional, Tuple

import numpy as np

from . import protocol as P

_FIREWALL_RULE_IN = "SoundBridge UDP 47120 In"
_FIREWALL_RULE_OUT = "SoundBridge UDP 47120 Out"


_SEQ_MASK = 0xFFFFFFFF
_SEQ_HALF = 0x80000000
_RESYNC_GAP = 500


def _seq_before(a: int, b: int) -> bool:
    """Return whether unsigned 32-bit sequence *a* is before *b*.

    Audio sessions are long-lived enough that a simple ``a < b`` eventually
    breaks at the 32-bit wrap point.  The half-range comparison keeps the
    jitter buffer correct as long as a packet is never more than 2^31 packets
    ahead of the play cursor (which is a safe assumption for this protocol).
    """
    return 0 < ((b - a) & _SEQ_MASK) < _SEQ_HALF


def _distance(base: int, seq: int) -> int:
    """Unsigned forward distance from ``base`` to ``seq``."""
    return (seq - base) & _SEQ_MASK


@dataclass(frozen=True)
class AddressEntry:
    ip: str
    mask: str = ""
    name: str = ""
    description: str = ""
    is_default: bool = False
    is_virtual: bool = False


_VIRTUAL_KEYWORDS = (
    "wireguard", "wintun", "vpn", "tap-", "tap ", "tun", "virtual", "vmware",
    "virtualbox", "hyper-v", "vethernet", "docker", "wsl", "clash", "mihomo",
    "meta", "sangfor", "atrust", "oray", "zerotier", "tailscale", "radmin",
    "hamachi", "loopback", "bluetooth", "蓝牙", "tunnel", "teredo", "isatap",
)


def _is_private_ipv4(ip: str) -> bool:
    if ip.startswith("192.168.") or ip.startswith("10."):
        return True
    if ip.startswith("172."):
        parts = ip.split(".")
        if len(parts) == 4 and parts[1].isdigit():
            second = int(parts[1])
            return 16 <= second <= 31
    return False


def _is_virtual_adapter(name: str, description: str, ip: str) -> bool:
    if ip.startswith("198.18.") or ip.startswith("198.19."):
        return True
    blob = f"{name} {description}".lower()
    if "remote ndis" in blob:
        # Android USB 共享网络，属于物理直连网卡。
        return False
    return any(kw in blob for kw in _VIRTUAL_KEYWORDS)


def _prefix_to_mask(prefix_len: int) -> str:
    prefix = max(0, min(32, int(prefix_len)))
    if prefix == 0:
        return "0.0.0.0"
    mask_int = (0xFFFFFFFF << (32 - prefix)) & 0xFFFFFFFF
    return socket.inet_ntoa(struct.pack("!I", mask_int))


def sort_address_entries(entries: List[AddressEntry]) -> List[AddressEntry]:
    """优先展示物理 WLAN / 以太网 / USB 共享网卡，VPN 与虚拟网卡排在后面。"""
    def _rank(e: AddressEntry) -> Tuple[int, int, int, int, str, str]:
        blob = f"{e.name} {e.description}".lower()
        is_lan_phys = (
            not e.is_virtual
            and any(k in blob for k in ("wlan", "wi-fi", "wifi", "wireless", "以太网", "ethernet", "remote ndis", "ndis"))
        )
        return (
            0 if not e.is_virtual else 1,
            0 if e.is_default else 1,
            0 if is_lan_phys else 1,
            0 if _is_private_ipv4(e.ip) else 1,
            e.name.lower(),
            e.ip,
        )

    return sorted(entries, key=_rank)


def _windows_adapter_entries() -> List[AddressEntry]:
    """通过 Windows iphlpapi.GetAdaptersAddresses 获取活动 IPv4 网卡详情。"""
    if sys.platform != "win32":
        return []
    try:
        import ctypes.wintypes as wt

        class _SOCKADDR(ctypes.Structure):
            _fields_ = [("sa_family", ctypes.c_ushort), ("sa_data", ctypes.c_ubyte * 14)]

        class _SOCKET_ADDRESS(ctypes.Structure):
            _fields_ = [("lpSockaddr", ctypes.POINTER(_SOCKADDR)), ("iSockaddrLength", ctypes.c_int)]

        class _IP_ADAPTER_UNICAST_ADDRESS(ctypes.Structure):
            pass

        _IP_ADAPTER_UNICAST_ADDRESS._fields_ = [
            ("Length", wt.ULONG),
            ("Flags", wt.DWORD),
            ("Next", ctypes.POINTER(_IP_ADAPTER_UNICAST_ADDRESS)),
            ("Address", _SOCKET_ADDRESS),
            ("PrefixOrigin", ctypes.c_int),
            ("SuffixOrigin", ctypes.c_int),
            ("DadState", ctypes.c_int),
            ("ValidLifetime", wt.ULONG),
            ("PreferredLifetime", wt.ULONG),
            ("LeaseLifetime", wt.ULONG),
            ("OnLinkPrefixLength", ctypes.c_ubyte),
        ]

        class _IP_ADAPTER_ANYCAST_OR_MULTICAST(ctypes.Structure):
            pass

        _IP_ADAPTER_ANYCAST_OR_MULTICAST._fields_ = [
            ("Length", wt.ULONG),
            ("Flags", wt.DWORD),
            ("Next", ctypes.POINTER(_IP_ADAPTER_ANYCAST_OR_MULTICAST)),
            ("Address", _SOCKET_ADDRESS),
        ]

        class _IP_ADAPTER_DNS_SERVER(ctypes.Structure):
            pass

        _IP_ADAPTER_DNS_SERVER._fields_ = [
            ("Length", wt.ULONG),
            ("Reserved", wt.DWORD),
            ("Next", ctypes.POINTER(_IP_ADAPTER_DNS_SERVER)),
            ("Address", _SOCKET_ADDRESS),
        ]

        class _IP_ADAPTER_PREFIX(ctypes.Structure):
            pass

        _IP_ADAPTER_PREFIX._fields_ = [
            ("Length", wt.ULONG),
            ("Flags", wt.DWORD),
            ("Next", ctypes.POINTER(_IP_ADAPTER_PREFIX)),
            ("Address", _SOCKET_ADDRESS),
            ("PrefixLength", wt.ULONG),
        ]

        class _IP_ADAPTER_GATEWAY(ctypes.Structure):
            pass

        _IP_ADAPTER_GATEWAY._fields_ = [
            ("Length", wt.ULONG),
            ("Reserved", wt.DWORD),
            ("Next", ctypes.POINTER(_IP_ADAPTER_GATEWAY)),
            ("Address", _SOCKET_ADDRESS),
        ]

        class _IP_ADAPTER_ADDRESSES(ctypes.Structure):
            pass

        _IP_ADAPTER_ADDRESSES._fields_ = [
            ("Length", wt.ULONG),
            ("IfIndex", wt.DWORD),
            ("Next", ctypes.POINTER(_IP_ADAPTER_ADDRESSES)),
            ("AdapterName", ctypes.c_char_p),
            ("FirstUnicastAddress", ctypes.POINTER(_IP_ADAPTER_UNICAST_ADDRESS)),
            ("FirstAnycastAddress", ctypes.POINTER(_IP_ADAPTER_ANYCAST_OR_MULTICAST)),
            ("FirstMulticastAddress", ctypes.POINTER(_IP_ADAPTER_ANYCAST_OR_MULTICAST)),
            ("FirstDnsServerAddress", ctypes.POINTER(_IP_ADAPTER_DNS_SERVER)),
            ("DnsSuffix", wt.LPWSTR),
            ("Description", wt.LPWSTR),
            ("FriendlyName", wt.LPWSTR),
            ("PhysicalAddress", ctypes.c_ubyte * 8),
            ("PhysicalAddressLength", wt.DWORD),
            ("Flags", wt.DWORD),
            ("Mtu", wt.DWORD),
            ("IfType", wt.DWORD),
            ("OperStatus", ctypes.c_int),
            ("Ipv6IfIndex", wt.DWORD),
            ("ZoneIndices", wt.DWORD * 16),
            ("FirstPrefix", ctypes.POINTER(_IP_ADAPTER_PREFIX)),
            ("TransmitLinkSpeed", ctypes.c_uint64),
            ("ReceiveLinkSpeed", ctypes.c_uint64),
            ("FirstWinsServerAddress", ctypes.c_void_p),
            ("FirstGatewayAddress", ctypes.POINTER(_IP_ADAPTER_GATEWAY)),
        ]

        AF_INET = 2
        GAA_FLAG_INCLUDE_GATEWAYS = 0x0080
        IfOperStatusUp = 1
        ERROR_BUFFER_OVERFLOW = 111

        iphlpapi = ctypes.windll.iphlpapi
        size = wt.ULONG(15000)
        buf = ctypes.create_string_buffer(size.value)
        ret = iphlpapi.GetAdaptersAddresses(AF_INET, GAA_FLAG_INCLUDE_GATEWAYS, None, buf, ctypes.byref(size))
        if ret == ERROR_BUFFER_OVERFLOW:
            buf = ctypes.create_string_buffer(size.value)
            ret = iphlpapi.GetAdaptersAddresses(AF_INET, GAA_FLAG_INCLUDE_GATEWAYS, None, buf, ctypes.byref(size))
        if ret != 0:
            return []

        entries: List[AddressEntry] = []
        seen: set[str] = set()
        ptr = ctypes.cast(buf, ctypes.POINTER(_IP_ADAPTER_ADDRESSES))
        while ptr:
            ad = ptr.contents
            # 仅采集 Up 状态且非回环网卡（IfType 24 = loopback）
            if ad.OperStatus == IfOperStatusUp and ad.IfType != 24:
                name = ad.FriendlyName or ""
                desc = ad.Description or ""
                has_gw = bool(ad.FirstGatewayAddress)
                gw_ptr = ad.FirstGatewayAddress
                has_v4_gw = False
                while gw_ptr:
                    sa = gw_ptr.contents.Address.lpSockaddr
                    if sa and sa.contents.sa_family == AF_INET:
                        gw_ip = socket.inet_ntoa(bytes(sa.contents.sa_data[2:6]))
                        if gw_ip != "0.0.0.0":
                            has_v4_gw = True
                            break
                    gw_ptr = gw_ptr.contents.Next
                is_def = has_gw and has_v4_gw

                u_ptr = ad.FirstUnicastAddress
                while u_ptr:
                    u = u_ptr.contents
                    sa = u.Address.lpSockaddr
                    if sa and sa.contents.sa_family == AF_INET:
                        ip_str = socket.inet_ntoa(bytes(sa.contents.sa_data[2:6]))
                        if (
                            ip_str != "0.0.0.0"
                            and not ip_str.startswith("127.")
                            and not ip_str.startswith("169.254.")
                            and ip_str not in seen
                        ):
                            seen.add(ip_str)
                            mask_str = _prefix_to_mask(u.OnLinkPrefixLength)
                            entries.append(
                                AddressEntry(
                                    ip=ip_str,
                                    mask=mask_str,
                                    name=name,
                                    description=desc,
                                    is_default=is_def,
                                    is_virtual=_is_virtual_adapter(name, desc, ip_str),
                                )
                            )
                    u_ptr = u.Next
            ptr = ad.Next
        return sort_address_entries(entries)
    except Exception:
        return []


def _windows_ipv4_entries() -> List[Tuple[str, str]]:
    """通过 Windows iphlpapi.GetIpAddrTable 获取所有活动 IPv4 接口的 (ip, mask)。"""
    if sys.platform != "win32":
        return []
    try:
        iphlpapi = ctypes.windll.iphlpapi
        size = ctypes.c_ulong(0)
        # ERROR_INSUFFICIENT_BUFFER = 122
        ret = iphlpapi.GetIpAddrTable(None, ctypes.byref(size), False)
        if ret != 122 or size.value < 4:
            return []
        buf = ctypes.create_string_buffer(size.value)
        ret = iphlpapi.GetIpAddrTable(buf, ctypes.byref(size), False)
        if ret != 0:
            return []
        raw = buf.raw
        num = struct.unpack_from("<I", raw, 0)[0]
        entries: List[Tuple[str, str]] = []
        offset = 4
        # MIB_IPADDRROW: dwAddr(4), dwIndex(4), dwMask(4), dwBCastAddr(4),
        #                dwReasmSize(4), unused1(2), wType(2) => 24 bytes
        for _ in range(num):
            if offset + 24 > len(raw):
                break
            addr_u32, _idx, mask_u32 = struct.unpack_from("<III", raw, offset)
            offset += 24
            ip_str = socket.inet_ntoa(struct.pack("<I", addr_u32))
            mask_str = socket.inet_ntoa(struct.pack("<I", mask_u32))
            if ip_str == "0.0.0.0" or ip_str.startswith("127.") or ip_str.startswith("169.254."):
                continue
            entries.append((ip_str, mask_str))
        return entries
    except Exception:
        return []


def local_address_entries() -> List[AddressEntry]:
    """返回排序后的本机活动 IPv4 网卡列表（物理/局域网优先，VPN/虚拟在后）。"""
    entries = _windows_adapter_entries()
    if entries:
        return entries

    fallback: Dict[str, AddressEntry] = {}
    for ip, mask in _windows_ipv4_entries():
        fallback[ip] = AddressEntry(ip=ip, mask=mask, is_virtual=_is_virtual_adapter("", "", ip))
    try:
        host = socket.gethostname()
        for info in socket.getaddrinfo(host, None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127.") and not ip.startswith("169.254.") and ip not in fallback:
                fallback[ip] = AddressEntry(ip=ip, is_virtual=_is_virtual_adapter("", "", ip))
    except Exception:
        pass
    # 兜底：用 UDP connect 探测默认出口地址
    for probe in ("8.8.8.8", "192.168.1.1", "10.0.0.1"):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.connect((probe, 80))
                ip = sock.getsockname()[0]
                if not ip.startswith("127.") and not ip.startswith("169.254."):
                    existing = fallback.get(ip)
                    if existing is None:
                        fallback[ip] = AddressEntry(
                            ip=ip, is_default=True, is_virtual=_is_virtual_adapter("", "", ip)
                        )
                    elif not existing.is_default:
                        fallback[ip] = AddressEntry(
                            ip=existing.ip,
                            mask=existing.mask,
                            name=existing.name,
                            description=existing.description,
                            is_default=True,
                            is_virtual=existing.is_virtual,
                        )
        except Exception:
            pass
    fallback.pop("0.0.0.0", None)
    return sort_address_entries(list(fallback.values()))


def local_addresses() -> list:
    """列出本机所有活动 IPv4 地址（按推荐优先级排序）。"""
    return [e.ip for e in local_address_entries()]


def broadcast_addresses() -> list:
    """每个网卡的精确子网定向广播地址 + 全局广播。"""
    targets = {"255.255.255.255"}
    entries = [(e.ip, e.mask) for e in _windows_adapter_entries() if e.mask]
    if not entries:
        entries = _windows_ipv4_entries()
    for ip_str, mask_str in entries:
        try:
            ip_int = struct.unpack("!I", socket.inet_aton(ip_str))[0]
            mask_int = struct.unpack("!I", socket.inet_aton(mask_str))[0]
            if mask_int == 0 or mask_int == 0xFFFFFFFF:
                continue
            bcast_int = (ip_int | (~mask_int & 0xFFFFFFFF)) & 0xFFFFFFFF
            targets.add(socket.inet_ntoa(struct.pack("!I", bcast_int)))
        except Exception:
            pass
    if not entries:
        for addr in local_addresses():
            parts = addr.split(".")
            if len(parts) == 4:
                targets.add(".".join(parts[:3] + ["255"]))
    return sorted(targets)


class JitterBuffer:
    """按序号重排的抖动缓冲（带初始/欠载预缓冲与延迟回拉）。

    目标深度以包数计（每包 6.67 ms，默认 4 包 ≈ 26.7 ms）。
    """

    def __init__(self, target_depth: int = 4, max_depth: int = 24):
        if target_depth < 1:
            raise ValueError("target_depth must be positive")
        if max_depth < target_depth:
            raise ValueError("max_depth must be >= target_depth")
        self.target = target_depth
        self.max_depth = max_depth
        # OrderedDict 的插入顺序不是序列顺序；UDP 乱序时会错误地丢包。
        self._buf: Dict[int, np.ndarray] = {}
        self._next_seq: Optional[int] = None
        self._primed = False
        self._lock = threading.Lock()
        self.underruns = 0
        self.late = 0

    def _oldest_key(self) -> int:
        assert self._next_seq is not None
        return min(self._buf, key=lambda seq: _distance(self._next_seq, seq))

    def push(self, seq: int, pcm: np.ndarray) -> None:
        seq &= _SEQ_MASK
        with self._lock:
            if self._next_seq is None:
                self._next_seq = seq
            elif _seq_before(seq, self._next_seq):
                # 对端重启后序号归零，与旧序号相距很远时自动重同步，
                # 避免后续所有包被当成过期包永久丢弃。
                if _distance(seq, self._next_seq) > _RESYNC_GAP:
                    self._buf.clear()
                    self._next_seq = seq
                    self._primed = False
                else:
                    self.late += 1          # 已过期，直接丢弃
                    return
            elif _distance(self._next_seq, seq) > _RESYNC_GAP:
                self._buf.clear()
                self._next_seq = seq
                self._primed = False
            if seq in self._buf:
                return                 # 重复 UDP 包不应覆盖排队帧
            self._buf[seq] = pcm
            if len(self._buf) > self.max_depth:
                # 缓冲过深说明链路恢复后积压，丢最老的包把延迟真正拉回到 target。
                while len(self._buf) > self.target:
                    oldest = self._oldest_key()
                    del self._buf[oldest]
                    self._next_seq = (oldest + 1) & _SEQ_MASK

    def pop(self) -> Optional[np.ndarray]:
        """取下一帧。未完成预缓冲或欠载时返回 None。"""
        with self._lock:
            if self._next_seq is None:
                return None
            if not self._primed:
                if len(self._buf) < self.target:
                    return None
                self._primed = True
                if self._next_seq not in self._buf:
                    self._next_seq = self._oldest_key()
            if self._next_seq in self._buf:
                pcm = self._buf.pop(self._next_seq)
                self._next_seq = (self._next_seq + 1) & _SEQ_MASK
                return pcm
            if len(self._buf) >= self.target:
                # 缺包但后面已有足够缓冲：计入欠载，立即跳到最早可用帧并播放，
                # 不多塞一帧静音导致缓冲持续膨大。
                self.underruns += 1
                oldest = self._oldest_key()
                pcm = self._buf.pop(oldest)
                self._next_seq = (oldest + 1) & _SEQ_MASK
                return pcm
            if not self._buf:
                # 缓冲彻底抽空，回到预缓冲态避免一帧静音一帧声音地反复抖动。
                self.underruns += 1
                self._primed = False
            return None

    def set_target(self, target_depth: int) -> None:
        depth = max(1, min(self.max_depth, int(target_depth)))
        with self._lock:
            self.target = depth

    def depth(self) -> int:
        with self._lock:
            return len(self._buf)

    def reset(self) -> None:
        with self._lock:
            self._buf.clear()
            self._next_seq = None
            self._primed = False
            self.underruns = 0
            self.late = 0


class Transport:
    """UDP 收发。每个来源地址对应一台手机。"""

    def __init__(self, port: int = P.PORT):
        self.port = port
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        if sys.platform == "win32":
            # Windows 下 SO_REUSEADDR 会允许双开静默抢占同一 UDP 端口导致收不到包；
            # 使用独占绑定让端口冲突立即暴露。
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                try:
                    self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                except OSError:
                    pass
            # 关闭 ICMP Port Unreachable 触发的 WinError 10054（WSAECONNRESET），
            # 否则对端关闭后 recvfrom 会持续抛错。
            if hasattr(socket, "SIO_UDP_CONNRESET"):
                try:
                    self.sock.ioctl(socket.SIO_UDP_CONNRESET, False)
                except OSError:
                    pass
        else:
            self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 20)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 1 << 20)
        try:
            self.sock.bind(("0.0.0.0", port))
        except OSError:
            self.sock.close()
            raise
        self.sock.settimeout(0.2)

        self._seq = 0
        self._seq_lock = threading.Lock()
        # 音频必须用独立序号：若与心跳/广播共用计数器，音频序号就不连续，
        # 接收端按 seq+1 取帧会把心跳占用的序号当成缺包，反复卡顿。
        self._audio_seq = 0
        self._audio_seq_lock = threading.Lock()
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self.on_packet: Optional[Callable[[Tuple[str, int], int, int, int, bytes], None]] = None

    def next_seq(self) -> int:
        with self._seq_lock:
            self._seq = (self._seq + 1) & _SEQ_MASK
            return self._seq

    def next_audio_seq(self) -> int:
        with self._audio_seq_lock:
            self._audio_seq = (self._audio_seq + 1) & _SEQ_MASK
            return self._audio_seq

    @staticmethod
    def now_ms() -> int:
        return int(time.monotonic() * 1000) & 0xFFFFFFFFFFFFFFFF

    def send(self, addr, msg_type: int, payload: bytes = b"", flags: int = 0) -> None:
        try:
            pkt = P.pack(msg_type, self.next_seq(), self.now_ms(), payload, flags)
            self.sock.sendto(pkt, addr)
        except (OSError, socket.error, ValueError):
            pass

    def send_json(self, addr, msg_type: int, obj: dict) -> None:
        self.send(addr, msg_type, json.dumps(obj, ensure_ascii=False).encode("utf-8"))

    def broadcast_json(self, msg_type: int, obj: dict) -> None:
        payload = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        try:
            pkt = P.pack(msg_type, self.next_seq(), self.now_ms(), payload)
        except ValueError:
            return
        for target in broadcast_addresses():
            try:
                self.sock.sendto(pkt, (target, self.port))
            except (OSError, socket.error):
                pass

    def send_audio(self, addr, pcm: np.ndarray, channels: int) -> None:
        if channels < 1:
            return
        arr = np.asarray(pcm, dtype=np.int16)
        if arr.ndim == 1:
            if arr.size % channels:
                return
            arr = arr.reshape(-1, channels)
        if arr.ndim != 2 or arr.shape[1] != channels or arr.size == 0:
            return
        # 保证截断不会留下半个采样帧。
        max_frames = P.MAX_PAYLOAD // (2 * channels)
        payload = np.ascontiguousarray(arr[:max_frames], dtype=np.int16).tobytes()
        try:
            pkt = P.pack(P.T_AUDIO, self.next_audio_seq(), self.now_ms(), payload)
            self.sock.sendto(pkt, addr)
        except (OSError, socket.error, ValueError):
            pass

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._recv_loop, daemon=True,
                                        name="sb-recv")
        self._thread.start()

    def _recv_loop(self) -> None:
        while self._running:
            try:
                data, addr = self.sock.recvfrom(2048)
            except socket.timeout:
                continue
            except OSError:
                if self._running:
                    continue
                break
            parsed = P.unpack(data)
            if parsed is None:
                continue
            mtype, seq, ts, flags, payload = parsed
            if self.on_packet:
                try:
                    self.on_packet(addr, mtype, seq, ts, payload)
                except Exception:
                    # 单个坏包/回调不应杀掉整个接收线程。
                    pass

    def stop(self) -> None:
        self._running = False
        if self._thread:
            self._thread.join(timeout=1.0)
        try:
            self.sock.close()
        except Exception:
            pass


def pcm_from_payload(payload: bytes, channels: int) -> Optional[np.ndarray]:
    """把音频包 payload 还原成 (frames, channels) 数组。"""
    if channels < 1 or not payload or len(payload) % (2 * channels) != 0:
        return None
    return np.frombuffer(payload, dtype=np.int16).reshape(-1, channels)


def check_firewall_rule(port: int = P.PORT) -> Optional[bool]:
    """检测 Windows 防火墙是否已存在 SoundBridge UDP 放行规则。

    返回 True=已配置，False=未配置，None=非 Windows 或检测失败。
    """
    if sys.platform != "win32":
        return None
    try:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        res = subprocess.run(
            ["netsh", "advfirewall", "firewall", "show", "rule", f"name={_FIREWALL_RULE_IN}"],
            capture_output=True,
            timeout=3,
            creationflags=creationflags,
        )
        return res.returncode == 0
    except Exception:
        return None


def request_add_firewall_rule(port: int = P.PORT) -> bool:
    """触发 Windows UAC 提权，添加 UDP 端口入站与出站放行规则。"""
    if sys.platform != "win32":
        return False
    try:
        cmd = (
            f'netsh advfirewall firewall delete rule name="{_FIREWALL_RULE_IN}" >nul 2>&1 & '
            f'netsh advfirewall firewall delete rule name="{_FIREWALL_RULE_OUT}" >nul 2>&1 & '
            f'netsh advfirewall firewall add rule name="{_FIREWALL_RULE_IN}" '
            f'dir=in action=allow protocol=UDP localport={int(port)} profile=any & '
            f'netsh advfirewall firewall add rule name="{_FIREWALL_RULE_OUT}" '
            f'dir=out action=allow protocol=UDP localport={int(port)} profile=any'
        )
        ret = ctypes.windll.shell32.ShellExecuteW(
            None, "runas", "cmd.exe", f"/c {cmd}", None, 0
        )
        return int(ret) > 32
    except Exception:
        return False
