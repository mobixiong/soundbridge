"""PC 端配置与信任设备持久化存储。"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict
import uuid

from . import protocol as P

BUFFER_PRESETS = {
    "low": (2, "极速 (~13 ms)"),
    "balanced": (4, "标准 (~27 ms)"),
    "stable": (8, "稳定 (~53 ms)"),
}

NOISE_GATE_LEVELS = [
    (0.0, "关闭"),
    (0.015, "轻度"),
    (0.035, "中度"),
    (0.065, "强力"),
]


def config_path() -> Path:
    base = os.environ.get("APPDATA")
    if base:
        return Path(base) / "SoundBridge" / "config.json"
    return Path.home() / ".soundbridge" / "config.json"


def default_config() -> Dict[str, Any]:
    return {
        "pc_id": "",
        "capture_device_name": "",
        "mic_output_device_name": "",
        "default_role": P.ROLE_SPEAKER,
        "speaker_volume": 1.0,
        "speaker_muted": False,
        "mic_gain": 1.0,
        "mic_muted": False,
        "noise_gate": 0.0,
        "buffer_preset": "balanced",
        "auto_reconnect": True,
        "last_phone_id": "",
        "minimize_to_tray": True,
        "auto_start": True,
        "auto_switch_default_mic": True,
        "saved_default_capture_ids": {},
        "update_manifest_url": "",
        "manual_hosts": [],
        "trusted_phones": {},
    }


def load_config(path: Path | None = None) -> Dict[str, Any]:
    cfg = default_config()
    target = path or config_path()
    needs_save = False
    try:
        if target.is_file():
            raw = json.loads(target.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for key, default_val in cfg.items():
                    if key in raw and isinstance(raw[key], type(default_val)):
                        cfg[key] = raw[key]
                    elif key in ("speaker_volume", "mic_gain", "noise_gate") and isinstance(
                        raw.get(key), (int, float)
                    ):
                        cfg[key] = float(raw[key])
    except Exception:
        pass
    if not cfg["pc_id"]:
        cfg["pc_id"] = uuid.uuid4().hex[:8]
        needs_save = True
    if cfg["buffer_preset"] not in BUFFER_PRESETS:
        cfg["buffer_preset"] = "balanced"
    if cfg["default_role"] not in (P.ROLE_MIC, P.ROLE_SPEAKER, P.ROLE_BOTH):
        cfg["default_role"] = P.ROLE_SPEAKER
    cfg["speaker_volume"] = max(0.0, min(1.5, float(cfg["speaker_volume"])))
    cfg["mic_gain"] = max(0.0, min(2.0, float(cfg["mic_gain"])))
    cfg["noise_gate"] = max(0.0, min(0.2, float(cfg["noise_gate"])))
    cfg["manual_hosts"] = [
        str(h).strip() for h in cfg.get("manual_hosts", []) if str(h).strip()
    ][:10]
    cleaned_trust: Dict[str, Dict[str, str]] = {}
    for pid, entry in cfg.get("trusted_phones", {}).items():
        if isinstance(entry, dict) and entry.get("token"):
            cleaned_trust[str(pid)] = {
                "token": str(entry["token"]),
                "name": str(entry.get("name", "")),
            }
    cfg["trusted_phones"] = cleaned_trust
    raw_saved = cfg.get("saved_default_capture_ids", {})
    cleaned_saved: Dict[str, str] = {}
    if isinstance(raw_saved, dict):
        for role_k, dev_id in raw_saved.items():
            if str(role_k) in ("0", "1", "2") and isinstance(dev_id, str) and dev_id.strip():
                cleaned_saved[str(role_k)] = dev_id.strip()
    cfg["saved_default_capture_ids"] = cleaned_saved
    if needs_save and path is None:
        save_config(cfg, target)
    return cfg


def save_config(cfg: Dict[str, Any], path: Path | None = None) -> None:
    target = path or config_path()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".tmp")
        tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(target)
    except Exception:
        pass


def preset_depth(preset: str) -> int:
    return BUFFER_PRESETS.get(preset, BUFFER_PRESETS["balanced"])[0]
