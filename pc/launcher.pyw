"""SoundBridge 无黑框 GUI 启动器（由 pythonw.exe 直接运行）。

特性：
- 零命令行窗口，连闪一下都不会出现。
- 自动检查运行依赖，缺少时静默后台安装或弹出原生提示框。
- 捕获异常并写入 %APPDATA%\\SoundBridge\\crash.log，避免静默闪退无日志。
"""

from __future__ import annotations

import ctypes
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import traceback

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))


def _msgbox(title: str, text: str, icon: int = 0x10) -> None:
    if sys.platform == "win32":
        try:
            ctypes.windll.user32.MessageBoxW(None, text, title, icon)
            return
        except Exception:
            pass
    sys.stderr.write(f"[{title}] {text}\n")


def _ensure_deps() -> bool:
    missing = [
        m for m in ("PySide6", "pyaudiowpatch", "numpy")
        if importlib.util.find_spec(m) is None
    ]
    if not missing:
        return True

    py_exe = Path(sys.executable)
    if sys.platform == "win32" and py_exe.name.lower() == "pythonw.exe":
        cand = py_exe.with_name("python.exe")
        if cand.is_file():
            py_exe = cand

    req = BASE_DIR / "requirements.txt"
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    try:
        res = subprocess.run(
            [str(py_exe), "-m", "pip", "install", "-r", str(req)],
            cwd=str(BASE_DIR),
            capture_output=True,
            text=True,
            creationflags=creationflags,
        )
        if res.returncode == 0:
            return True
        _msgbox(
            "SoundBridge 依赖安装失败",
            f"缺少组件：{', '.join(missing)}\n自动安装失败，请检查网络或手动运行：\n"
            f"python -m pip install -r \"{req}\"\n\n{(res.stderr or res.stdout)[-400:]}",
        )
        return False
    except Exception as exc:
        _msgbox("SoundBridge 启动失败", f"自动安装依赖异常：{exc}")
        return False


def _log_crash(tb: str) -> Path:
    base = os.environ.get("APPDATA")
    log_dir = Path(base) / "SoundBridge" if base else (Path.home() / ".soundbridge")
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "crash.log"
    log_file.write_text(tb, encoding="utf-8")
    return log_file


def main() -> int:
    if not _ensure_deps():
        return 1
    try:
        from soundbridge.gui import main as gui_main
        return int(gui_main())
    except Exception:
        tb = traceback.format_exc()
        log_path = _log_crash(tb)
        _msgbox(
            "SoundBridge 异常退出",
            f"程序启动或运行发生错误，日志已保存到：\n{log_path}\n\n{tb[-500:]}",
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
