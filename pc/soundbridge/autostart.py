"""Windows 用户级开机自启动管理（HKCU Run，免管理员权限）。"""

from __future__ import annotations

from pathlib import Path
import sys
from typing import Optional

RUN_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
APP_VALUE_NAME = "SoundBridge"
AUTOSTART_FLAG = "--autostart"


def default_launcher_path() -> Path:
    """定位 pc/launcher.pyw 的绝对路径。"""
    return (Path(__file__).resolve().parent.parent / "launcher.pyw").resolve()


def resolve_pythonw(executable: Optional[Path] = None) -> Path:
    """优先解析为同目录下的 pythonw.exe，确保开机启动零黑框。"""
    exe = Path(executable) if executable is not None else Path(sys.executable)
    if sys.platform == "win32" and exe.name.lower() == "python.exe":
        cand = exe.with_name("pythonw.exe")
        if cand.is_file():
            return cand
    return exe


def build_launch_command(
    launcher_path: Optional[Path] = None,
    executable: Optional[Path] = None,
    hidden: bool = True,
) -> str:
    """生成写入 HKCU\\...\\Run 的完整启动命令行。"""
    pyw = resolve_pythonw(executable)
    launcher = Path(launcher_path) if launcher_path is not None else default_launcher_path()
    cmd = f'"{pyw}" "{launcher}"'
    if hidden:
        cmd += f" {AUTOSTART_FLAG}"
    return cmd


if sys.platform == "win32":
    import winreg

    def is_supported() -> bool:
        return True

    def get_auto_start_command(name: str = APP_VALUE_NAME) -> Optional[str]:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_READ) as key:
                value, _reg_type = winreg.QueryValueEx(key, name)
                text = str(value).strip()
                return text or None
        except OSError:
            return None

    def is_auto_start_enabled(name: str = APP_VALUE_NAME) -> bool:
        return get_auto_start_command(name) is not None

    def set_auto_start(
        enabled: bool,
        command: Optional[str] = None,
        name: str = APP_VALUE_NAME,
    ) -> bool:
        try:
            with winreg.CreateKeyEx(
                winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_SET_VALUE
            ) as key:
                if enabled:
                    target_cmd = command or build_launch_command()
                    winreg.SetValueEx(key, name, 0, winreg.REG_SZ, target_cmd)
                else:
                    try:
                        winreg.DeleteValue(key, name)
                    except FileNotFoundError:
                        pass
            return True
        except OSError:
            return False

    def sync_auto_start(
        enabled: bool,
        command: Optional[str] = None,
        name: str = APP_VALUE_NAME,
    ) -> bool:
        """按配置同步注册表自启动项（路径变更或首次默认开启时自动补齐）。"""
        current = get_auto_start_command(name)
        if enabled:
            target = command or build_launch_command()
            if current == target:
                return True
            return set_auto_start(True, target, name)
        if current is None:
            return True
        return set_auto_start(False, name=name)

else:

    def is_supported() -> bool:
        return False

    def get_auto_start_command(name: str = APP_VALUE_NAME) -> Optional[str]:
        return None

    def is_auto_start_enabled(name: str = APP_VALUE_NAME) -> bool:
        return False

    def set_auto_start(
        enabled: bool,
        command: Optional[str] = None,
        name: str = APP_VALUE_NAME,
    ) -> bool:
        return False

    def sync_auto_start(
        enabled: bool,
        command: Optional[str] = None,
        name: str = APP_VALUE_NAME,
    ) -> bool:
        return False
