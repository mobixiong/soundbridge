"""双通道自动更新：
1. 在线更新源（同时兼容静态 latest.json 与 GitHub Releases API）
   - PC 端检查、SHA-256 校验、静默覆盖更新并无黑框重启
   - 可缓存最新 Android APK 供局域网推送
2. 局域网直推 HTTP 服务
   - PC 有比手机更新的 APK 时，在本地临时端口提供 /apk 与 /info，
     手机直接从局域网 1 秒拉取安装，彻底绕过外网波动。
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from typing import Callable, Optional, Tuple
import urllib.request
import zipfile

from . import __version__ as APP_VERSION
from . import config as C

# 公开仓库默认留空（发布到 GitHub 后可填 GitHub Releases API 地址，
# 或通过环境变量 SOUNDBRIDGE_UPDATE_URL / config.json / update_channel.json 指定）。
DEFAULT_UPDATE_MANIFEST_URL = ""
_APK_NAME_RE = re.compile(r"SoundBridge-(\d+\.\d+\.\d+)\.apk$", re.IGNORECASE)
_PC_ZIP_RE = re.compile(r"SoundBridge-pc-(\d+\.\d+\.\d+)\.zip$", re.IGNORECASE)


def resolve_manifest_url(config_url: str = "") -> str:
    """按优先级解析更新清单地址：环境变量 > 用户配置 > 本地渠道文件 > 默认值。"""
    env_url = os.environ.get("SOUNDBRIDGE_UPDATE_URL", "").strip()
    if env_url:
        return env_url
    if config_url and config_url.strip():
        return config_url.strip()
    channel_file = Path(__file__).resolve().parent / "update_channel.json"
    if channel_file.is_file():
        try:
            raw = json.loads(channel_file.read_text(encoding="utf-8"))
            url = str(raw.get("manifest_url") or "").strip()
            if url:
                return url
        except Exception:
            pass
    return DEFAULT_UPDATE_MANIFEST_URL


def parse_version(ver: str) -> Tuple[int, int, int]:
    parts = re.findall(r"\d+", str(ver or ""))
    nums = [int(p) for p in parts[:3]]
    while len(nums) < 3:
        nums.append(0)
    return (nums[0], nums[1], nums[2])


def is_newer_version(remote_ver: str, local_ver: str = APP_VERSION) -> bool:
    return parse_version(remote_ver) > parse_version(local_ver)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(1 << 16)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest().lower()


@dataclass
class ReleaseAsset:
    version: str
    version_code: int
    filename: str
    url: str
    sha256: str
    size: int


@dataclass
class UpdateManifest:
    version: str
    version_code: int
    released_at: str
    notes: str
    pc: Optional[ReleaseAsset]
    android: Optional[ReleaseAsset]


@dataclass
class LocalApkInfo:
    path: Path
    version: str
    version_code: int
    sha256: str
    size: int
    notes: str = ""


def _parse_github_release(data: dict) -> UpdateManifest:
    tag = str(data.get("tag_name") or "").lstrip("vV")
    notes = str(data.get("body") or "")
    published = str(data.get("published_at") or "")
    pc_asset: Optional[ReleaseAsset] = None
    android_asset: Optional[ReleaseAsset] = None
    for item in data.get("assets") or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "")
        url = str(item.get("browser_download_url") or "")
        size = int(item.get("size") or 0)
        digest = str(item.get("digest") or "")
        sha = digest.split(":", 1)[1].lower() if digest.lower().startswith("sha256:") else ""
        if not url:
            continue
        m_apk = _APK_NAME_RE.match(name)
        m_zip = _PC_ZIP_RE.match(name)
        if m_apk:
            ver = m_apk.group(1)
            android_asset = ReleaseAsset(
                version=ver,
                version_code=0,
                filename=name,
                url=url,
                sha256=sha,
                size=size,
            )
        elif m_zip:
            ver = m_zip.group(1)
            pc_asset = ReleaseAsset(
                version=ver,
                version_code=0,
                filename=name,
                url=url,
                sha256=sha,
                size=size,
            )
    ver_final = tag or (pc_asset.version if pc_asset else (android_asset.version if android_asset else ""))
    return UpdateManifest(
        version=ver_final,
        version_code=0,
        released_at=published,
        notes=notes,
        pc=pc_asset,
        android=android_asset,
    )


def fetch_manifest(url: str = "", timeout: float = 8.0) -> UpdateManifest:
    target = url.strip() if url else resolve_manifest_url()
    if not target:
        raise ValueError("未配置在线更新地址")
    req = urllib.request.Request(
        target,
        headers={
            "User-Agent": f"SoundBridge-PC/{APP_VERSION}",
            "Accept": "application/vnd.github+json, application/json",
            "Cache-Control": "no-cache",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8")
    data = json.loads(raw)

    if isinstance(data, dict) and "tag_name" in data and "assets" in data:
        return _parse_github_release(data)

    def _asset(obj) -> Optional[ReleaseAsset]:
        if not isinstance(obj, dict) or not obj.get("url"):
            return None
        return ReleaseAsset(
            version=str(obj.get("version") or data.get("version") or ""),
            version_code=int(obj.get("version_code") or data.get("version_code") or 0),
            filename=str(obj.get("filename") or ""),
            url=str(obj.get("url") or ""),
            sha256=str(obj.get("sha256") or "").lower(),
            size=int(obj.get("size") or 0),
        )

    return UpdateManifest(
        version=str(data.get("version") or ""),
        version_code=int(data.get("version_code") or 0),
        released_at=str(data.get("released_at") or ""),
        notes=str(data.get("notes") or ""),
        pc=_asset(data.get("pc")),
        android=_asset(data.get("android")),
    )


def download_with_progress(
    url: str,
    dest: Path,
    expected_sha256: str = "",
    on_progress: Optional[Callable[[int, int], None]] = None,
    timeout: float = 30.0,
) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": f"SoundBridge-PC/{APP_VERSION}"})
    h = hashlib.sha256()
    downloaded = 0
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp, tmp.open("wb") as out:
            total = int(resp.headers.get("Content-Length") or 0)
            while True:
                chunk = resp.read(1 << 16)
                if not chunk:
                    break
                out.write(chunk)
                h.update(chunk)
                downloaded += len(chunk)
                if on_progress:
                    on_progress(downloaded, total)
        digest = h.hexdigest().lower()
        if expected_sha256 and digest != expected_sha256.lower():
            raise ValueError(f"校验失败：期望 {expected_sha256[:12]}，实际 {digest[:12]}")
        tmp.replace(dest)
        return dest
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except Exception:
            pass
        raise


def pc_root_dir() -> Path:
    return Path(__file__).resolve().parent.parent


def update_cache_dir() -> Path:
    return C.config_path().parent / "updates"


def apply_pc_update(
    asset: ReleaseAsset,
    on_progress: Optional[Callable[[int, int], None]] = None,
) -> None:
    """下载并校验 PC 更新压缩包，原子覆盖 pc/ 下代码文件。"""
    cache_dir = update_cache_dir()
    zip_path = cache_dir / (asset.filename or f"SoundBridge-pc-{asset.version}.zip")
    download_with_progress(asset.url, zip_path, asset.sha256, on_progress=on_progress)

    root = pc_root_dir()
    with tempfile.TemporaryDirectory(dir=cache_dir) as tmp_dir:
        tmp_root = Path(tmp_dir)
        with zipfile.ZipFile(zip_path, "r") as zf:
            for member in zf.infolist():
                # 防止路径穿越攻击
                target = (tmp_root / member.filename).resolve()
                if not str(target).startswith(str(tmp_root.resolve())):
                    raise ValueError(f"非法压缩包路径：{member.filename}")
                zf.extract(member, tmp_root)

        # 支持顶层带 pc/ 或直接是 soundbridge/ + main.py + launcher.pyw
        src_root = tmp_root / "pc" if (tmp_root / "pc" / "soundbridge").is_dir() else tmp_root
        if not (src_root / "soundbridge").is_dir():
            raise ValueError("更新包缺少 soundbridge 目录")

        for src in src_root.rglob("*"):
            rel = src.relative_to(src_root)
            if any(part == "__pycache__" for part in rel.parts):
                continue
            dst = root / rel
            if src.is_dir():
                dst.mkdir(parents=True, exist_ok=True)
            else:
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)


def relaunch_pc_app() -> None:
    """用 pythonw 无黑框重新拉起 SoundBridge。"""
    root = pc_root_dir()
    launcher = root / "launcher.pyw"
    script = str(launcher if launcher.is_file() else (root / "main.py"))
    exe = Path(sys.executable)
    if sys.platform == "win32" and exe.name.lower() == "python.exe":
        pyw = exe.with_name("pythonw.exe")
        if pyw.is_file():
            exe = pyw
    kwargs: dict = {"cwd": str(root)}
    if sys.platform == "win32":
        kwargs["creationflags"] = (
            getattr(subprocess, "DETACHED_PROCESS", 0)
            | getattr(subprocess, "CREATE_NO_WINDOW", 0)
        )
    subprocess.Popen([str(exe), script], **kwargs)


def is_apk_newer_for_phone(
    apk: Optional[LocalApkInfo],
    phone_version: str,
    phone_version_code: int,
    phone_connected: bool = False,
) -> bool:
    """判断本机 APK 是否比手机当前版本更新。"""
    if apk is None:
        return False
    if phone_version:
        local_t = parse_version(apk.version)
        phone_t = parse_version(phone_version)
        if local_t != phone_t:
            return local_t > phone_t
        return apk.version_code > 0 and phone_version_code > 0 and apk.version_code > phone_version_code
    if phone_version_code > 0 and apk.version_code > 0:
        return apk.version_code > phone_version_code
    return phone_connected


def find_local_apk(manifest: Optional[UpdateManifest] = None) -> Optional[LocalApkInfo]:
    """寻找本机最新的 APK（项目根目录或更新缓存目录）。"""
    candidates: list[Tuple[Tuple[int, int, int], Path]] = []
    search_dirs = [pc_root_dir().parent, update_cache_dir()]
    for folder in search_dirs:
        if not folder.is_dir():
            continue
        for p in folder.glob("SoundBridge-*.apk"):
            m = _APK_NAME_RE.match(p.name)
            if m and p.is_file():
                candidates.append((parse_version(m.group(1)), p))
    if not candidates:
        return None
    candidates.sort(key=lambda item: (item[0], item[1].stat().st_mtime), reverse=True)
    best_ver_tuple, best_path = candidates[0]
    ver_str = f"{best_ver_tuple[0]}.{best_ver_tuple[1]}.{best_ver_tuple[2]}"
    vcode = 0
    notes = ""
    if manifest and manifest.android and manifest.android.version == ver_str:
        if manifest.android.version_code > 0:
            vcode = manifest.android.version_code
        notes = manifest.notes
    return LocalApkInfo(
        path=best_path,
        version=ver_str,
        version_code=vcode,
        sha256=sha256_file(best_path),
        size=best_path.stat().st_size,
        notes=notes,
    )


class LanApkServer:
    """局域网 APK 极速分发服务：手机连着 PC 时可 1 秒拉取最新 APK。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._server: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None
        self._apk: Optional[LocalApkInfo] = None

    def set_apk(self, info: Optional[LocalApkInfo]) -> Optional[int]:
        with self._lock:
            self._apk = info
            if info is None:
                self._stop_locked()
                return None
            if self._server is None:
                self._start_locked()
            return self._server.server_port if self._server else None

    @property
    def port(self) -> Optional[int]:
        with self._lock:
            return self._server.server_port if self._server else None

    @property
    def apk_info(self) -> Optional[LocalApkInfo]:
        with self._lock:
            return self._apk

    def _start_locked(self) -> None:
        outer = self

        class _Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):  # noqa: A002
                pass

            def do_GET(self):
                info = outer.apk_info
                if info is None or not info.path.is_file():
                    self.send_error(404)
                    return
                if self.path == "/info":
                    body = json.dumps({
                        "version": info.version,
                        "version_code": info.version_code,
                        "sha256": info.sha256,
                        "size": info.size,
                        "notes": info.notes,
                    }, ensure_ascii=False).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if self.path == "/apk":
                    size = info.path.stat().st_size
                    self.send_response(200)
                    self.send_header("Content-Type", "application/vnd.android.package-archive")
                    self.send_header("Content-Disposition", f'attachment; filename="{info.path.name}"')
                    self.send_header("Content-Length", str(size))
                    self.end_headers()
                    with info.path.open("rb") as f:
                        while True:
                            chunk = f.read(1 << 16)
                            if not chunk:
                                break
                            try:
                                self.wfile.write(chunk)
                            except OSError:
                                break
                    return
                self.send_error(404)

        srv = ThreadingHTTPServer(("0.0.0.0", 0), _Handler)
        srv.daemon_threads = True
        self._server = srv
        self._thread = threading.Thread(target=srv.serve_forever, daemon=True, name="sb-lan-apk")
        self._thread.start()

    def _stop_locked(self) -> None:
        if self._server is not None:
            try:
                self._server.shutdown()
                self._server.server_close()
            except Exception:
                pass
            self._server = None
        self._thread = None

    def stop(self) -> None:
        with self._lock:
            self._stop_locked()
            self._apk = None
