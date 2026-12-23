"""Windows 默认录音设备（输入端点）自动查询、切换与恢复（纯标准库 ctypes COM）。"""

from __future__ import annotations

import ctypes
from dataclasses import dataclass
import sys
from typing import Dict, List, Optional
import uuid

E_CAPTURE = 1
DEVICE_STATE_ACTIVE = 1
ROLE_CONSOLE = 0
ROLE_MULTIMEDIA = 1
ROLE_COMMUNICATIONS = 2
ALL_ROLES = (ROLE_CONSOLE, ROLE_MULTIMEDIA, ROLE_COMMUNICATIONS)


@dataclass(frozen=True)
class CaptureEndpoint:
    id: str
    name: str


def match_virtual_capture_endpoint(
    output_device_name: str,
    endpoints: List[CaptureEndpoint],
) -> Optional[CaptureEndpoint]:
    """根据 PC 端选择的注入输出设备名，匹配对应的虚拟麦克风录制端。

    仅对已知虚拟声卡返回匹配结果，绝不把系统默认麦克风切到普通物理设备上。
    """
    out_lower = (output_device_name or "").lower()
    if not out_lower:
        return None
    if "cable" in out_lower and "input" in out_lower:
        # 优先精确匹配 VB-Cable 标准端 "CABLE Output"
        for ep in endpoints:
            if "cable output" in ep.name.lower():
                return ep
        # 16ch 或多实例 VB-Cable 兜底
        for ep in endpoints:
            ep_l = ep.name.lower()
            if "cable" in ep_l and "output" in ep_l:
                return ep
        return None
    if "virtual" in out_lower and ("speaker" in out_lower or "input" in out_lower):
        for ep in endpoints:
            ep_l = ep.name.lower()
            if "virtual" in ep_l and ("mic" in ep_l or "output" in ep_l):
                return ep
    if "voicemeeter" in out_lower and "input" in out_lower:
        for ep in endpoints:
            ep_l = ep.name.lower()
            if "voicemeeter" in ep_l and "output" in ep_l:
                return ep
    return None


if sys.platform == "win32":
    from ctypes import wintypes as wt

    class _GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", ctypes.c_uint32),
            ("Data2", ctypes.c_uint16),
            ("Data3", ctypes.c_uint16),
            ("Data4", ctypes.c_ubyte * 8),
        ]

        @classmethod
        def from_str(cls, text: str) -> "_GUID":
            g = uuid.UUID(text)
            raw = g.bytes_le
            return cls.from_buffer_copy(raw)

    class _PROPERTYKEY(ctypes.Structure):
        _fields_ = [("fmtid", _GUID), ("pid", ctypes.c_uint32)]

    class _PROPVARIANT(ctypes.Structure):
        _fields_ = [
            ("vt", ctypes.c_uint16),
            ("wReserved1", ctypes.c_uint16),
            ("wReserved2", ctypes.c_uint16),
            ("wReserved3", ctypes.c_uint16),
            ("ptr", ctypes.c_void_p),
            ("pad", ctypes.c_uint64),
        ]

    _CLSID_MMDeviceEnumerator = _GUID.from_str("{BCDE0395-E52F-467C-8E3D-C4579291692E}")
    _IID_IMMDeviceEnumerator = _GUID.from_str("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
    _CLSID_PolicyConfigClient = _GUID.from_str("{870AF99C-171D-4F9E-AF0D-E63DF40C2BC9}")
    _IID_IPolicyConfig = _GUID.from_str("{F8679F50-850A-41CF-9C72-430F290290C8}")
    _PKEY_FriendlyName = _PROPERTYKEY(_GUID.from_str("{a45c254e-df1c-4efd-8020-67d146a850e0}"), 14)

    _COINIT_APARTMENTTHREADED = 0x2
    _CLSCTX_ALL = 23  # INPROC_SERVER | INPROC_HANDLER | LOCAL_SERVER | REMOTE_SERVER
    _RPC_E_CHANGED_MODE = 0x80010106
    _VT_LPWSTR = 31

    _ole32 = ctypes.windll.ole32
    _ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wt.DWORD]
    _ole32.CoInitializeEx.restype = ctypes.c_long
    _ole32.CoUninitialize.argtypes = []
    _ole32.CoUninitialize.restype = None
    _ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
    _ole32.CoTaskMemFree.restype = None
    _ole32.CoCreateInstance.argtypes = [
        ctypes.POINTER(_GUID), ctypes.c_void_p, wt.DWORD,
        ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p),
    ]
    _ole32.CoCreateInstance.restype = ctypes.c_long

    def _vtbl_fn(obj_ptr: int, index: int, restype, *argtypes):
        vtable = ctypes.cast(obj_ptr, ctypes.POINTER(ctypes.c_void_p)).contents.value
        fn_addr = ctypes.cast(vtable, ctypes.POINTER(ctypes.c_void_p))[index]
        return ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(fn_addr)

    def _release(obj_ptr: int) -> None:
        if obj_ptr:
            _vtbl_fn(obj_ptr, 2, ctypes.c_ulong)(obj_ptr)

    class _ComScope:
        def __init__(self) -> None:
            self._should_uninit = False

        def __enter__(self) -> "_ComScope":
            hr = _ole32.CoInitializeEx(None, _COINIT_APARTMENTTHREADED)
            # S_OK=0, S_FALSE=1 都需要配对 CoUninitialize；RPC_E_CHANGED_MODE 不需要。
            if hr in (0, 1):
                self._should_uninit = True
            return self

        def __exit__(self, *_exc) -> None:
            if self._should_uninit:
                _ole32.CoUninitialize()

    def _create_com(clsid: _GUID, iid: _GUID) -> int:
        out = ctypes.c_void_p()
        hr = _ole32.CoCreateInstance(ctypes.byref(clsid), None, _CLSCTX_ALL, ctypes.byref(iid), ctypes.byref(out))
        if hr != 0 or not out.value:
            return 0
        return int(out.value)

    def _get_device_id(dev_ptr: int) -> str:
        # IMMDevice::GetId = vtbl[5]
        get_id = _vtbl_fn(dev_ptr, 5, ctypes.c_long, ctypes.POINTER(ctypes.c_void_p))
        id_ptr = ctypes.c_void_p()
        hr = get_id(dev_ptr, ctypes.byref(id_ptr))
        if hr != 0 or not id_ptr.value:
            return ""
        try:
            return ctypes.wstring_at(id_ptr.value)
        finally:
            _ole32.CoTaskMemFree(id_ptr)

    def _get_device_name(dev_ptr: int) -> str:
        # IMMDevice::OpenPropertyStore = vtbl[4]
        open_store = _vtbl_fn(dev_ptr, 4, ctypes.c_long, wt.DWORD, ctypes.POINTER(ctypes.c_void_p))
        store_ptr = ctypes.c_void_p()
        if open_store(dev_ptr, 0, ctypes.byref(store_ptr)) != 0 or not store_ptr.value:
            return ""
        try:
            # IPropertyStore::GetValue = vtbl[5]
            get_val = _vtbl_fn(
                store_ptr.value, 5, ctypes.c_long,
                ctypes.POINTER(_PROPERTYKEY), ctypes.POINTER(_PROPVARIANT),
            )
            pv = _PROPVARIANT()
            hr = get_val(store_ptr.value, ctypes.byref(_PKEY_FriendlyName), ctypes.byref(pv))
            if hr != 0:
                return ""
            try:
                if pv.vt == _VT_LPWSTR and pv.ptr:
                    return ctypes.wstring_at(pv.ptr)
                return ""
            finally:
                _ole32.PropVariantClear(ctypes.byref(pv))
        finally:
            _release(store_ptr.value)

    def list_capture_endpoints() -> List[CaptureEndpoint]:
        """枚举当前处于活动状态的 Windows 录音设备。"""
        with _ComScope():
            enum_ptr = _create_com(_CLSID_MMDeviceEnumerator, _IID_IMMDeviceEnumerator)
            if not enum_ptr:
                return []
            try:
                # IMMDeviceEnumerator::EnumAudioEndpoints = vtbl[3]
                enum_eps = _vtbl_fn(
                    enum_ptr, 3, ctypes.c_long,
                    ctypes.c_int, wt.DWORD, ctypes.POINTER(ctypes.c_void_p),
                )
                col_ptr = ctypes.c_void_p()
                if enum_eps(enum_ptr, E_CAPTURE, DEVICE_STATE_ACTIVE, ctypes.byref(col_ptr)) != 0 or not col_ptr.value:
                    return []
                try:
                    get_count = _vtbl_fn(col_ptr.value, 3, ctypes.c_long, ctypes.POINTER(wt.UINT))
                    get_item = _vtbl_fn(col_ptr.value, 4, ctypes.c_long, wt.UINT, ctypes.POINTER(ctypes.c_void_p))
                    cnt = wt.UINT(0)
                    if get_count(col_ptr.value, ctypes.byref(cnt)) != 0:
                        return []
                    results: List[CaptureEndpoint] = []
                    for i in range(cnt.value):
                        dev_ptr = ctypes.c_void_p()
                        if get_item(col_ptr.value, i, ctypes.byref(dev_ptr)) != 0 or not dev_ptr.value:
                            continue
                        try:
                            dev_id = _get_device_id(dev_ptr.value)
                            name = _get_device_name(dev_ptr.value)
                            if dev_id and name:
                                results.append(CaptureEndpoint(id=dev_id, name=name))
                        finally:
                            _release(dev_ptr.value)
                    return results
                finally:
                    _release(col_ptr.value)
            finally:
                _release(enum_ptr)

    def get_default_capture_endpoints() -> Dict[int, str]:
        """返回 {role: device_id}，覆盖 eConsole / eMultimedia / eCommunications。"""
        with _ComScope():
            enum_ptr = _create_com(_CLSID_MMDeviceEnumerator, _IID_IMMDeviceEnumerator)
            if not enum_ptr:
                return {}
            try:
                # IMMDeviceEnumerator::GetDefaultAudioEndpoint = vtbl[4]
                get_def = _vtbl_fn(
                    enum_ptr, 4, ctypes.c_long,
                    ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p),
                )
                result: Dict[int, str] = {}
                for role in ALL_ROLES:
                    dev_ptr = ctypes.c_void_p()
                    if get_def(enum_ptr, E_CAPTURE, role, ctypes.byref(dev_ptr)) == 0 and dev_ptr.value:
                        try:
                            dev_id = _get_device_id(dev_ptr.value)
                            if dev_id:
                                result[role] = dev_id
                        finally:
                            _release(dev_ptr.value)
                return result
            finally:
                _release(enum_ptr)

    def set_default_capture_endpoint(device_id: str, role: Optional[int] = None) -> bool:
        """设置指定 Windows 录音设备为默认输入端点。"""
        if not device_id:
            return False
        roles = (role,) if role is not None else ALL_ROLES
        with _ComScope():
            pc_ptr = _create_com(_CLSID_PolicyConfigClient, _IID_IPolicyConfig)
            if not pc_ptr:
                return False
            try:
                # IPolicyConfig::SetDefaultEndpoint = vtbl[13] (IUnknown=3 + 10 个方法)
                set_def = _vtbl_fn(pc_ptr, 13, ctypes.c_long, wt.LPCWSTR, ctypes.c_int)
                ok = True
                for r in roles:
                    if set_def(pc_ptr, device_id, int(r)) != 0:
                        ok = False
                return ok
            finally:
                _release(pc_ptr)

else:

    def list_capture_endpoints() -> List[CaptureEndpoint]:
        return []

    def get_default_capture_endpoints() -> Dict[int, str]:
        return {}

    def set_default_capture_endpoint(device_id: str, role: Optional[int] = None) -> bool:
        return False
