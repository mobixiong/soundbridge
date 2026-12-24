"""PySide6 界面：设备配对、信任管理、系统托盘、双向音控、延迟档位与音画同步助手。"""

from __future__ import annotations

import ctypes
from pathlib import Path
import sys
import threading
import time
from typing import Optional

from PySide6.QtCore import Qt, QTimer, Signal, QObject, QRectF
from PySide6.QtGui import (
    QAction, QColor, QFont, QIcon, QLinearGradient, QPainter, QPainterPath, QPixmap,
)
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFrame, QGraphicsDropShadowEffect,
    QGridLayout, QHBoxLayout, QInputDialog, QLabel, QMainWindow, QMenu,
    QMessageBox, QProgressDialog, QPushButton, QScrollArea, QSizePolicy, QSlider,
    QStyle, QStyleOptionComboBox, QStylePainter, QSystemTrayIcon,
    QVBoxLayout, QWidget,
)

from . import __version__ as APP_VERSION
from . import audio as A
from . import autostart as AS
from . import config as C
from . import network as N
from . import protocol as P
from . import updater as U
from .engine import Engine, PhoneDevice, ST_CONNECTED, ST_PENDING, ST_DISCONNECTED

# ---------------------------------------------------------------- 配色与样式

C_BG = "#F4F5F7"
C_CARD = "#FFFFFF"
C_BORDER = "#E4E7EB"
C_TEXT = "#14171A"
C_MUTED = "#6B7280"
C_FAINT = "#9AA1A9"
C_ACCENT = "#2F6BFF"
C_ACCENT_SOFT = "#EAF0FF"
C_OK = "#12A150"
C_OK_SOFT = "#E7F6EE"
C_WARN = "#D97706"
C_WARN_SOFT = "#FEF3E2"
C_BAD = "#DC2626"
C_BAD_SOFT = "#FDECEC"

QSS = f"""
QWidget {{
    color: {C_TEXT};
    font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
    font-size: 13px;
}}
QMainWindow, #root {{ background: {C_BG}; }}

#sidebar {{
    background: {C_CARD};
    border-right: 1px solid {C_BORDER};
}}
#brand {{ font-size: 19px; font-weight: 600; }}
#brandSub {{ color: {C_MUTED}; font-size: 12px; }}

.card {{
    background: {C_CARD};
    border: 1px solid {C_BORDER};
    border-radius: 12px;
}}
.cardTitle {{ font-size: 14px; font-weight: 600; }}
.sectionLabel {{
    color: {C_MUTED};
    font-size: 12px;
    font-weight: 600;
}}
.muted {{ color: {C_MUTED}; }}
.faint {{ color: {C_FAINT}; font-size: 12px; }}
.mono {{ font-family: "Cascadia Mono", Consolas, monospace; }}

.statKey {{ color: {C_MUTED}; font-size: 12px; }}
.statVal {{ font-size: 19px; font-weight: 600; }}
.statUnit {{ color: {C_MUTED}; font-size: 12px; }}

#deviceCard {{
    background: {C_CARD};
    border: 1px solid {C_BORDER};
    border-radius: 12px;
}}
#deviceCard:hover {{ border-color: #C9D2DE; }}
#deviceCardConnected {{
    background: {C_CARD};
    border: 1.5px solid {C_ACCENT};
    border-radius: 12px;
}}

QLabel#deviceName {{ font-size: 15px; font-weight: 600; }}

QPushButton {{
    background: {C_CARD};
    border: 1px solid {C_BORDER};
    border-radius: 8px;
    padding: 6px 13px;
    color: {C_TEXT};
}}
QPushButton:hover {{ background: #F7F8FA; border-color: #D2D8E0; }}
QPushButton:pressed {{ background: #EEF1F5; }}
QPushButton:disabled {{ color: #B6BDC6; background: #FAFBFC; }}

QPushButton#primary {{
    background: {C_ACCENT};
    border: 1px solid {C_ACCENT};
    color: #FFFFFF;
    font-weight: 600;
    padding: 7px 16px;
}}
QPushButton#primary:hover {{ background: #2559DB; border-color: #2559DB; }}
QPushButton#primary:disabled {{ background: #A9BEF5; border-color: #A9BEF5; color: #FFFFFF; }}

QPushButton#danger {{
    background: {C_CARD};
    border: 1px solid #F0B9B9;
    color: {C_BAD};
    font-weight: 600;
    padding: 7px 16px;
}}
QPushButton#danger:hover {{ background: {C_BAD_SOFT}; }}

QPushButton#ghost {{
    background: transparent;
    border: 1px solid transparent;
    color: {C_ACCENT};
    padding: 4px 9px;
}}
QPushButton#ghost:hover {{ background: {C_ACCENT_SOFT}; }}

QPushButton#ghostMuted {{
    background: transparent;
    border: 1px solid transparent;
    color: {C_MUTED};
    padding: 3px 8px;
    font-size: 12px;
}}
QPushButton#ghostMuted:hover {{ background: #EEF1F5; color: {C_TEXT}; }}

QPushButton#smallBtn {{
    background: #F7F8FA;
    border: 1px solid {C_BORDER};
    border-radius: 7px;
    padding: 4px 10px;
    font-size: 12px;
    color: {C_TEXT};
}}
QPushButton#smallBtn:hover {{ background: #EEF1F5; border-color: #D2D8E0; }}

QPushButton#muteBtn {{
    background: #F7F8FA;
    border: 1px solid {C_BORDER};
    border-radius: 7px;
    padding: 4px 10px;
    font-size: 12px;
    color: {C_MUTED};
    min-width: 64px;
}}
QPushButton#muteBtn:hover {{ background: #EEF1F5; }}
QPushButton#muteBtn:checked {{
    background: {C_BAD_SOFT};
    border: 1px solid #F0B9B9;
    color: {C_BAD};
    font-weight: 600;
}}

/* 角色开关与延迟档位 */
QPushButton#toggle {{
    background: #F7F8FA;
    border: 1px solid {C_BORDER};
    border-radius: 9px;
    padding: 7px 16px;
    color: {C_MUTED};
    font-weight: 500;
}}
QPushButton#toggle:hover {{ background: #F0F2F5; border-color: #D2D8E0; }}
QPushButton#toggle:checked {{
    background: {C_ACCENT_SOFT};
    border: 1.5px solid {C_ACCENT};
    color: {C_ACCENT};
    font-weight: 600;
}}

QPushButton#segBtn {{
    background: #F7F8FA;
    border: 1px solid {C_BORDER};
    border-radius: 7px;
    padding: 4px 10px;
    font-size: 12px;
    color: {C_MUTED};
}}
QPushButton#segBtn:hover {{ background: #EEF1F5; }}
QPushButton#segBtn:checked {{
    background: {C_ACCENT_SOFT};
    border: 1px solid {C_ACCENT};
    color: {C_ACCENT};
    font-weight: 600;
}}

QComboBox {{
    background: {C_CARD};
    border: 1px solid {C_BORDER};
    border-radius: 8px;
    padding: 5px 10px;
    min-height: 20px;
}}
QComboBox:hover {{ border-color: #D2D8E0; }}
QComboBox::drop-down {{ border: none; width: 22px; }}
QComboBox QAbstractItemView {{
    background: {C_CARD};
    border: 1px solid {C_BORDER};
    border-radius: 8px;
    padding: 4px;
    selection-background-color: {C_ACCENT_SOFT};
    selection-color: {C_TEXT};
    outline: none;
}}

QCheckBox {{
    spacing: 8px;
    color: {C_TEXT};
    font-size: 12px;
}}
QCheckBox::indicator {{
    width: 15px;
    height: 15px;
    border-radius: 4px;
    border: 1px solid #C5CCD6;
    background: {C_CARD};
}}
QCheckBox::indicator:checked {{
    background: {C_ACCENT};
    border-color: {C_ACCENT};
}}

QSlider::groove:horizontal {{
    height: 4px;
    background: #E5E9F0;
    border-radius: 2px;
}}
QSlider::sub-page:horizontal {{
    background: {C_ACCENT};
    border-radius: 2px;
}}
QSlider::handle:horizontal {{
    background: {C_CARD};
    border: 1.5px solid {C_ACCENT};
    width: 12px;
    height: 12px;
    margin: -5px 0;
    border-radius: 7px;
}}

QScrollArea {{ background: transparent; border: none; }}
QScrollBar:vertical {{
    background: transparent; width: 8px; margin: 2px;
}}
QScrollBar::handle:vertical {{
    background: #D5DAE1; border-radius: 4px; min-height: 30px;
}}
QScrollBar::handle:vertical:hover {{ background: #BCC3CC; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}

QFrame#meter {{
    background: #EDF0F3;
    border: none;
    border-radius: 3px;
}}
QFrame#meterFill {{
    background: {C_OK};
    border: none;
    border-radius: 3px;
}}
QFrame#meterFillWarn {{ background: {C_WARN}; border: none; border-radius: 3px; }}

QLabel#pillOk, QLabel#pillWarn, QLabel#pillBad, QLabel#pillIdle, QLabel#pillInfo {{
    border-radius: 10px;
    padding: 2px 9px;
    font-size: 12px;
    font-weight: 600;
}}
QLabel#pillOk {{ background: {C_OK_SOFT}; color: {C_OK}; }}
QLabel#pillWarn {{ background: {C_WARN_SOFT}; color: {C_WARN}; }}
QLabel#pillBad {{ background: {C_BAD_SOFT}; color: {C_BAD}; }}
QLabel#pillIdle {{ background: #EEF1F5; color: {C_MUTED}; }}
QLabel#pillInfo {{ background: {C_ACCENT_SOFT}; color: {C_ACCENT}; }}

QLabel#banner {{
    background: {C_WARN_SOFT};
    border: 1px solid #F3D9A8;
    border-radius: 10px;
    padding: 9px 12px;
    color: #8A5206;
}}

QFrame#codeBox {{
    background: #F7F8FA;
    border: 1px solid {C_BORDER};
    border-radius: 8px;
}}
"""


# ---------------------------------------------------------------- 事件桥与图标

class Bridge(QObject):
    event = Signal(str, dict)
    firewallChecked = Signal(object)
    updateChecked = Signal(object, bool, str)  # (manifest_or_none, manual, err_msg)
    updateProgress = Signal(int, int)
    updateFinished = Signal(bool, str)


def _paint_emblem(p: QPainter, rect: QRectF, connected: bool = False) -> None:
    """绘制新版 5 柱声波桥接渐变品牌标。"""
    p.setRenderHint(QPainter.Antialiasing)
    s = min(rect.width(), rect.height())
    path = QPainterPath()
    path.addRoundedRect(rect, s * 0.25, s * 0.25)

    grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
    grad.setColorAt(0.0, QColor("#3B82F6"))
    grad.setColorAt(1.0, QColor("#1D4ED8"))
    p.fillPath(path, grad)

    # 顶部柔和反光层
    p.save()
    p.setClipPath(path)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(255, 255, 255, 36))
    p.drawEllipse(QRectF(rect.x() - s * 0.15, rect.y() - s * 0.48, s * 1.3, s * 0.96))
    p.restore()

    # 5 根对称圆角声波柱
    p.setPen(Qt.NoPen)
    bars = [
        (0.24, QColor(207, 226, 255, 235)),
        (0.46, QColor("#FFFFFF")),
        (0.64, QColor("#FFFFFF")),
        (0.46, QColor("#FFFFFF")),
        (0.24, QColor(207, 226, 255, 235)),
    ]
    bw = s * 0.088
    gap = s * 0.056
    total = bw * len(bars) + gap * (len(bars) - 1)
    x = rect.x() + (rect.width() - total) / 2.0
    cy = rect.y() + rect.height() / 2.0
    for h_ratio, color in bars:
        bh = s * h_ratio
        p.setBrush(color)
        p.drawRoundedRect(QRectF(x, cy - bh / 2.0, bw, bh), bw / 2.0, bw / 2.0)
        x += bw + gap

    if connected:
        d = s * 0.30
        bx = rect.right() - d + s * 0.04
        by = rect.bottom() - d + s * 0.04
        p.setBrush(QColor("#FFFFFF"))
        p.drawEllipse(QRectF(bx, by, d, d))
        pad = d * 0.16
        p.setBrush(QColor(C_OK))
        p.drawEllipse(QRectF(bx + pad, by + pad, d - pad * 2, d - pad * 2))


def build_app_icon(connected: bool = False) -> QIcon:
    """加载多尺寸 .ico 或渲染带连接状态点的窗口/托盘图标。"""
    if not connected:
        ico_path = Path(__file__).resolve().parent / "assets" / "soundbridge.ico"
        if ico_path.is_file():
            ico = QIcon(str(ico_path))
            if not ico.isNull():
                return ico
    icon = QIcon()
    for size in (16, 24, 32, 48, 64, 128):
        pm = QPixmap(size, size)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        m = max(1.0, size * 0.04)
        _paint_emblem(p, QRectF(m, m, size - m * 2, size - m * 2), connected=connected)
        p.end()
        icon.addPixmap(pm)
    return icon


# ---------------------------------------------------------------- 基础部件

def _set_obj_name(widget: QWidget, name: str) -> None:
    """仅在 objectName 实际变化时重算样式，避免 200ms 轮询导致按钮悬停闪烁。"""
    if widget.objectName() != name:
        widget.setObjectName(name)
        widget.style().unpolish(widget)
        widget.style().polish(widget)


def shadow(widget: QWidget, blur: int = 24, dy: int = 3, alpha: int = 16) -> QWidget:
    eff = QGraphicsDropShadowEffect(widget)
    eff.setBlurRadius(blur)
    eff.setOffset(0, dy)
    eff.setColor(QColor(16, 24, 40, alpha))
    widget.setGraphicsEffect(eff)
    return widget


class Card(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setProperty("class", "card")
        shadow(self)


class Logo(QWidget):
    def __init__(self, size: int = 36, parent=None):
        super().__init__(parent)
        self.setFixedSize(size, size)
        self._size = size

    def paintEvent(self, _e):
        p = QPainter(self)
        _paint_emblem(p, QRectF(0, 0, self._size, self._size), connected=False)
        p.end()


class StatusDot(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(10, 10)
        self._color = QColor(C_FAINT)
        self._pulse = False
        self._phase = 0
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._step)

    def setState(self, color: str, pulse: bool = False) -> None:
        self._color = QColor(color)
        self._pulse = pulse
        if pulse:
            if not self._timer.isActive():
                self._timer.start(60)
        else:
            self._timer.stop()
            self._phase = 0
        self.update()

    def _step(self) -> None:
        self._phase = (self._phase + 1) % 30
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        if self._pulse:
            k = self._phase / 30.0
            halo = QColor(self._color)
            halo.setAlpha(int(60 * (1 - k)))
            p.setBrush(halo)
            p.drawEllipse(0, 0, 10, 10)
        p.setBrush(self._color)
        p.drawEllipse(2, 2, 6, 6)
        p.end()


class EmptyState(QWidget):
    copyIpRequested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._primary_ip = ""
        lay = QVBoxLayout(self)
        lay.setAlignment(Qt.AlignCenter)
        lay.setSpacing(12)
        lay.addWidget(_EmptyArt(), 0, Qt.AlignHCenter)
        title = QLabel("还没有发现手机")
        title.setStyleSheet("font-size:15px;font-weight:600;")
        title.setAlignment(Qt.AlignCenter)
        lay.addWidget(title)

        self.ipBox = QFrame()
        self.ipBox.setObjectName("codeBox")
        ipLay = QHBoxLayout(self.ipBox)
        ipLay.setContentsMargins(14, 8, 10, 8)
        ipLay.setSpacing(10)
        self.ipHint = QLabel("")
        self.ipHint.setProperty("class", "faint")
        ipLay.addWidget(self.ipHint)
        self.ipVal = QLabel("")
        self.ipVal.setProperty("class", "mono")
        self.ipVal.setStyleSheet("font-size:14px;font-weight:600;color:#111827;")
        self.ipVal.setTextInteractionFlags(Qt.TextSelectableByMouse)
        ipLay.addWidget(self.ipVal)
        self.ipCopyBtn = QPushButton("复制 IP")
        self.ipCopyBtn.setObjectName("smallBtn")
        self.ipCopyBtn.setCursor(Qt.PointingHandCursor)
        self.ipCopyBtn.clicked.connect(self._on_copy_ip)
        ipLay.addWidget(self.ipCopyBtn)
        self.ipBox.hide()
        lay.addWidget(self.ipBox, 0, Qt.AlignHCenter)

        sub = QLabel(
            "手机和电脑需要在同一局域网并打开 SoundBridge App。\n"
            "如果校园网/公司 Wi-Fi 隔离广播，请在手机端「手动连接 IP」输入上方本机 IP，\n"
            "也可点右上角「手动连接 IP」输入手机 IP，或插线开启 USB 共享网络。"
        )
        sub.setProperty("class", "muted")
        sub.setAlignment(Qt.AlignCenter)
        lay.addWidget(sub)

    def setPrimaryAddress(self, entry: Optional[N.AddressEntry]) -> None:
        if entry is None:
            self._primary_ip = ""
            self.ipBox.hide()
            return
        self._primary_ip = entry.ip
        tag = entry.name or "局域网"
        if entry.is_virtual:
            tag += " · VPN"
        self.ipHint.setText(f"本机 IP（{tag}）")
        self.ipVal.setText(entry.ip)
        self.ipBox.show()

    def _on_copy_ip(self) -> None:
        if not self._primary_ip:
            return
        self.copyIpRequested.emit(self._primary_ip)
        self.ipCopyBtn.setText("已复制")
        QTimer.singleShot(1200, lambda: self.ipCopyBtn.setText("复制 IP"))


class _EmptyArt(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(96, 68)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setBrush(Qt.NoBrush)
        p.setPen(QColor("#D5DBE3"))
        p.drawRoundedRect(QRectF(4, 12, 52, 40), 6, 6)
        p.setPen(QColor("#C9D2DE"))
        p.drawLine(10, 24, 30, 24)
        p.drawLine(10, 32, 40, 32)
        p.drawLine(10, 40, 24, 40)
        phone = QPainterPath()
        phone.addRoundedRect(QRectF(66, 6, 26, 52), 5, 5)
        p.drawPath(phone)
        p.setBrush(QColor(C_ACCENT))
        p.setPen(Qt.NoPen)
        for i, h in enumerate((8, 16, 11)):
            p.drawRoundedRect(QRectF(71 + i * 6, 32 - h / 2, 3.4, h), 1.7, 1.7)
        p.end()


# ---------------------------------------------------------------- 小部件

class Meter(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(6)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.track = QFrame(self)
        self.track.setObjectName("meter")
        self.fill = QFrame(self.track)
        self.fill.setObjectName("meterFill")
        self._value = 0.0

    def setValue(self, v: float) -> None:
        v = max(0.0, min(1.0, v))
        self._value = v
        w = self.track.width()
        self.fill.setGeometry(0, 0, max(0, int(w * v)), 6)
        _set_obj_name(self.fill, "meterFillWarn" if v > 0.92 else "meterFill")

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.track.setGeometry(0, 0, self.width(), 6)
        self.setValue(self._value)


class ElidedComboBox(QComboBox):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setMinimumWidth(0)

    def paintEvent(self, event):
        painter = QStylePainter(self)
        opt = QStyleOptionComboBox()
        self.initStyleOption(opt)
        text = self.currentText()
        avail = max(0, self.width() - 36)
        opt.currentText = self.fontMetrics().elidedText(text, Qt.ElideRight, avail)
        painter.drawComplexControl(QStyle.CC_ComboBox, opt)
        painter.drawControl(QStyle.CE_ComboBoxLabel, opt)

    def setCurrentIndex(self, index):
        super().setCurrentIndex(index)
        self.setToolTip(self.currentText())


class RoleToggles(QWidget):
    changed = Signal(str)

    def __init__(self, initial_role: str = P.ROLE_SPEAKER, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        self.micBtn = self._make("麦克风")
        self.spkBtn = self._make("音响")
        lay.addWidget(self.spkBtn)
        lay.addWidget(self.micBtn)
        self.setRole(initial_role)

    def _make(self, label: str) -> QPushButton:
        btn = QPushButton()
        btn.setObjectName("toggle")
        btn.setCheckable(True)
        btn.setCursor(Qt.PointingHandCursor)
        btn.setMinimumWidth(98)
        btn._label = label
        btn.toggled.connect(lambda v, b=btn: self._sync_text(b, v))
        btn.toggled.connect(lambda _v: self.changed.emit(self.role()))
        self._sync_text(btn, False)
        return btn

    @staticmethod
    def _sync_text(btn: QPushButton, on: bool) -> None:
        btn.setText(("●  " if on else "○  ") + btn._label)

    def role(self) -> str:
        mic, spk = self.micBtn.isChecked(), self.spkBtn.isChecked()
        if mic and spk:
            return P.ROLE_BOTH
        if mic:
            return P.ROLE_MIC
        if spk:
            return P.ROLE_SPEAKER
        return ""

    def setRole(self, role: str) -> None:
        mic_on = role in (P.ROLE_MIC, P.ROLE_BOTH)
        spk_on = role in (P.ROLE_SPEAKER, P.ROLE_BOTH)
        self.micBtn.blockSignals(True)
        self.spkBtn.blockSignals(True)
        self.micBtn.setChecked(mic_on)
        self.spkBtn.setChecked(spk_on)
        self._sync_text(self.micBtn, mic_on)
        self._sync_text(self.spkBtn, spk_on)
        self.micBtn.blockSignals(False)
        self.spkBtn.blockSignals(False)

    def micOn(self) -> bool:
        return self.micBtn.isChecked()

    def speakerOn(self) -> bool:
        return self.spkBtn.isChecked()


class DeviceCard(QFrame):
    pairRequested = Signal(str, str)
    disconnectRequested = Signal(str)
    roleChanged = Signal(str, str)
    revokeTrustRequested = Signal(str)
    pushApkRequested = Signal(str)

    def __init__(self, dev: PhoneDevice, parent=None):
        super().__init__(parent)
        self.dev_id = dev.id
        self.setObjectName("deviceCard")
        self._connected = False
        self._pending = False
        self._actual_role = dev.role
        self._last_state = None
        self.dev_bt = dev.bluetooth
        shadow(self, blur=20, dy=3, alpha=14)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 14, 18, 14)
        lay.setSpacing(10)

        # 顶部：名称 + 状态
        top = QHBoxLayout()
        top.setSpacing(10)
        self.dot = StatusDot()
        top.addWidget(self.dot, 0, Qt.AlignVCenter)
        self.name = QLabel(dev.name)
        self.name.setObjectName("deviceName")
        top.addWidget(self.name)
        self.ipLabel = QLabel(dev.ip)
        self.ipLabel.setProperty("class", "faint")
        top.addWidget(self.ipLabel)
        top.addStretch(1)
        self.pill = QLabel("未连接")
        self.pill.setObjectName("pillIdle")
        top.addWidget(self.pill)
        lay.addLayout(top)

        # 徽章行
        self.badges = QHBoxLayout()
        self.badges.setSpacing(6)
        self.trustBadge = QLabel("已信任 · 免确认")
        self.trustBadge.setObjectName("pillOk")
        self.trustBadge.hide()
        self.badges.addWidget(self.trustBadge)
        self.btBadge = QLabel("蓝牙耳机已连接")
        self.btBadge.setObjectName("pillInfo")
        self.btBadge.hide()
        self.badges.addWidget(self.btBadge)
        self.modelBadge = QLabel("")
        self.modelBadge.setObjectName("pillIdle")
        self.modelBadge.hide()
        self.badges.addWidget(self.modelBadge)
        self.verBadge = QLabel("")
        self.verBadge.setObjectName("pillIdle")
        self.verBadge.hide()
        self.badges.addWidget(self.verBadge)
        self.badges.addStretch(1)
        self.pushApkBtn = QPushButton("推送新版到手机")
        self.pushApkBtn.setObjectName("ghost")
        self.pushApkBtn.setCursor(Qt.PointingHandCursor)
        self.pushApkBtn.clicked.connect(lambda: self.pushApkRequested.emit(self.dev_id))
        self.pushApkBtn.hide()
        self.badges.addWidget(self.pushApkBtn)
        self.revokeBtn = QPushButton("取消信任")
        self.revokeBtn.setObjectName("ghostMuted")
        self.revokeBtn.setCursor(Qt.PointingHandCursor)
        self.revokeBtn.clicked.connect(lambda: self.revokeTrustRequested.emit(self.dev_id))
        self.revokeBtn.hide()
        self.badges.addWidget(self.revokeBtn)
        lay.addLayout(self.badges)

        # 角色开关 + 操作
        bottom = QHBoxLayout()
        bottom.setSpacing(12)
        self.seg = RoleToggles(dev.role)
        self.seg.changed.connect(self._on_role_clicked)
        bottom.addWidget(self.seg)
        bottom.addStretch(1)
        self.codeLabel = QLabel("")
        self.codeLabel.setProperty("class", "mono")
        self.codeLabel.hide()
        bottom.addWidget(self.codeLabel)
        self.action = QPushButton("连接")
        self.action.setObjectName("primary")
        self.action.setCursor(Qt.PointingHandCursor)
        self.action.clicked.connect(self._on_action)
        bottom.addWidget(self.action)
        lay.addLayout(bottom)

        # 警告条
        self.warn = QLabel("")
        self.warn.setObjectName("banner")
        self.warn.setWordWrap(True)
        self.warn.hide()
        lay.addWidget(self.warn)

    def _on_action(self) -> None:
        if self._connected or self._pending:
            self.disconnectRequested.emit(self.dev_id)
        else:
            role = self.seg.role()
            if role:
                self.pairRequested.emit(self.dev_id, role)

    def _on_role_clicked(self, role: str) -> None:
        if self._connected:
            if role:
                self._actual_role = role
                self.roleChanged.emit(self.dev_id, role)
            else:
                self.seg.setRole(self._actual_role)
        self._refresh_warn()

    def _refresh_warn(self) -> None:
        if self.dev_bt and self.seg.micOn():
            self.warn.setText(
                "这台手机连着蓝牙耳机。打开「麦克风」会让蓝牙从 A2DP 切到 HFP，"
                "音响方向的音质会掉到 8/16 kHz 单声道。只用「音响」时音质不受影响。")
            self.warn.show()
        elif not self.seg.micOn() and not self.seg.speakerOn():
            self.warn.setText("至少打开一个开关才能连接。")
            self.warn.show()
        else:
            self.warn.hide()

    def update(self, dev: PhoneDevice, local_apk: Optional[U.LocalApkInfo] = None) -> None:
        self.dev_bt = dev.bluetooth
        self.name.setText(dev.name)
        self.ipLabel.setText(dev.ip)
        if dev.model:
            self.modelBadge.setText(dev.model)
            self.modelBadge.show()
        else:
            self.modelBadge.hide()
        if dev.app_version:
            self.verBadge.setText(f"v{dev.app_version}")
            self.verBadge.show()
        else:
            self.verBadge.hide()
        self.btBadge.setVisible(dev.bluetooth)
        self.trustBadge.setVisible(dev.trusted)
        self.revokeBtn.setVisible(dev.trusted)

        can_push = (
            local_apk is not None
            and dev.online
            and U.is_apk_newer_for_phone(
                local_apk,
                dev.app_version,
                dev.app_version_code,
                phone_connected=(dev.state == ST_CONNECTED),
            )
        )
        if can_push and local_apk is not None:
            self.pushApkBtn.setText(f"局域网推 v{local_apk.version}")
            self.pushApkBtn.show()
        else:
            self.pushApkBtn.hide()

        connected = dev.state == ST_CONNECTED
        pending = dev.state == ST_PENDING
        self._connected = connected
        self._pending = pending

        # 状态变化或手机端反向改角色时同步开关
        if self._last_state != dev.state or (connected and dev.role != self._actual_role):
            self._last_state = dev.state
            if dev.role:
                self._actual_role = dev.role
                self.seg.setRole(dev.role)

        _set_obj_name(self, "deviceCardConnected" if connected else "deviceCard")
        self.seg.setEnabled(not pending)

        if connected:
            self.pill.setText("已连接")
            _set_obj_name(self.pill, "pillOk")
            self.action.setText("断开")
            _set_obj_name(self.action, "danger")
            self.codeLabel.hide()
            self.dot.setState(C_OK, pulse=True)
        elif pending:
            self.pill.setText("等待手机确认")
            _set_obj_name(self.pill, "pillWarn")
            self.action.setText("取消")
            _set_obj_name(self.action, "")
            self.codeLabel.setText(f"配对码 {dev.pair_code}")
            self.codeLabel.show()
            self.dot.setState(C_WARN, pulse=True)
        else:
            self.pill.setText("在线" if dev.online else "离线")
            _set_obj_name(self.pill, "pillIdle" if dev.online else "pillBad")
            self.action.setText("连接")
            _set_obj_name(self.action, "primary")
            self.codeLabel.hide()
            self.dot.setState(C_OK if dev.online else C_FAINT)

        has_role = bool(self.seg.role())
        if connected or pending:
            self.action.setEnabled(True)
        else:
            self.action.setEnabled(dev.online and has_role)
        self._refresh_warn()


class StatTile(QWidget):
    def __init__(self, key: str, unit: str = "", parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        self.keyLabel = QLabel(key)
        self.keyLabel.setProperty("class", "statKey")
        lay.addWidget(self.keyLabel)
        row = QHBoxLayout()
        row.setSpacing(4)
        self.val = QLabel("—")
        self.val.setProperty("class", "statVal")
        row.addWidget(self.val)
        self.unit = QLabel(unit)
        self.unit.setProperty("class", "statUnit")
        row.addWidget(self.unit)
        row.addStretch(1)
        lay.addLayout(row)

    def setKey(self, key: str) -> None:
        if self.keyLabel.text() != key:
            self.keyLabel.setText(key)

    def setUnit(self, unit: str) -> None:
        if self.unit.text() != unit:
            self.unit.setText(unit)

    def set(self, text: str) -> None:
        self.val.setText(text)


# ---------------------------------------------------------------- 主窗口

class MainWindow(QMainWindow):
    def __init__(self, engine: Engine):
        super().__init__()
        self.setWindowTitle(f"SoundBridge v{APP_VERSION} — 手机当麦克风 / 音响")
        self.resize(1140, 800)
        self.setMinimumSize(980, 660)

        self.engine = engine
        self.bridge = Bridge()
        self.bridge.event.connect(self._on_engine_event)
        self.bridge.firewallChecked.connect(self._on_firewall_checked)
        self.bridge.updateChecked.connect(self._on_update_checked)
        self.bridge.updateProgress.connect(self._on_update_progress)
        self.bridge.updateFinished.connect(self._on_update_finished)
        self.engine.on_event = lambda k, d: self.bridge.event.emit(k, d)

        self._cards: dict[str, DeviceCard] = {}
        self._toast_text = ""
        self._toast_until = 0.0
        self._quitting = False
        self._tray_notified = False
        self._last_tray_connected: Optional[bool] = None
        self._latest_manifest: Optional[U.UpdateManifest] = None
        self._local_apk: Optional[U.LocalApkInfo] = U.find_local_apk()
        self._notified_apk_phones: set[str] = set()
        self._update_dlg: Optional[QProgressDialog] = None

        self._icon_idle = build_app_icon(connected=False)
        self._icon_conn = build_app_icon(connected=True)
        self.setWindowIcon(self._icon_idle)

        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        main = QHBoxLayout(root)
        main.setContentsMargins(0, 0, 0, 0)
        main.setSpacing(0)

        main.addWidget(self._build_sidebar())
        main.addWidget(self._build_content(), 1)

        self._setup_tray()
        self._refresh_devices(initial=True)
        self._sync_audio_controls_from_engine()

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(200)

        self.engine.start()
        self._show_addresses()
        self._check_firewall_async()
        QTimer.singleShot(2000, lambda: self._check_update_async(manual=False))

    # ------------------------------------------------------------ 系统托盘

    def _setup_tray(self) -> None:
        self._tray: Optional[QSystemTrayIcon] = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        tray = QSystemTrayIcon(self._icon_idle, self)
        tray.setToolTip("SoundBridge — 未连接")
        menu = QMenu()

        self._trayStatus = QAction("未连接", self)
        self._trayStatus.setEnabled(False)
        menu.addAction(self._trayStatus)
        menu.addSeparator()

        actShow = QAction("显示主窗口", self)
        actShow.triggered.connect(self._restore_from_tray)
        menu.addAction(actShow)

        self._traySpkMute = QAction("静音播放（电脑 → 手机）", self)
        self._traySpkMute.setCheckable(True)
        self._traySpkMute.toggled.connect(self._on_tray_spk_mute)
        menu.addAction(self._traySpkMute)

        self._trayMicMute = QAction("闭麦（手机 → 电脑）", self)
        self._trayMicMute.setCheckable(True)
        self._trayMicMute.toggled.connect(self._on_tray_mic_mute)
        menu.addAction(self._trayMicMute)

        self._trayDisconnect = QAction("断开当前连接", self)
        self._trayDisconnect.setEnabled(False)
        self._trayDisconnect.triggered.connect(self._disconnect_active)
        menu.addAction(self._trayDisconnect)

        menu.addSeparator()
        actQuit = QAction("退出 SoundBridge", self)
        actQuit.triggered.connect(self._quit_app)
        menu.addAction(actQuit)

        tray.setContextMenu(menu)
        tray.activated.connect(self._on_tray_activated)
        tray.show()
        self._tray = tray

    def _on_tray_activated(self, reason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.DoubleClick,
            QSystemTrayIcon.ActivationReason.Trigger,
        ):
            self._restore_from_tray()

    def _restore_from_tray(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _on_tray_spk_mute(self, checked: bool) -> None:
        if checked != self.engine.speaker_muted:
            self.engine.set_speaker_muted(checked)
            self._sync_audio_controls_from_engine()

    def _on_tray_mic_mute(self, checked: bool) -> None:
        if checked != self.engine.mic_muted:
            self.engine.set_mic_muted(checked)
            self._sync_audio_controls_from_engine()

    def _disconnect_active(self) -> None:
        dev = self.engine.connected_device()
        if dev is not None:
            self.engine.disconnect(dev.id)
            return
        pending = next((p for p in self.engine.snapshot() if p.state == ST_PENDING), None)
        if pending is not None:
            self.engine.disconnect(pending.id)

    def _quit_app(self) -> None:
        self._quitting = True
        self.engine.stop()
        if self._tray:
            self._tray.hide()
        QApplication.quit()

    # ------------------------------------------------------------ 侧栏

    def _build_sidebar(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setFixedWidth(308)
        scroll.setObjectName("sidebar")

        side = QWidget()
        side.setMinimumWidth(0)
        side.setStyleSheet(f"background: {C_CARD};")
        lay = QVBoxLayout(side)
        lay.setContentsMargins(18, 20, 18, 20)
        lay.setSpacing(14)

        brand = QHBoxLayout()
        brand.setSpacing(12)
        brand.addWidget(Logo(34), 0, Qt.AlignVCenter)
        bcol = QVBoxLayout()
        bcol.setSpacing(1)
        b = QLabel("SoundBridge")
        b.setObjectName("brand")
        bcol.addWidget(b)
        sub = QLabel(f"v{APP_VERSION} · 手机当麦克风 / 音响")
        sub.setObjectName("brandSub")
        bcol.addWidget(sub)
        brand.addLayout(bcol)
        brand.addStretch(1)
        lay.addLayout(brand)

        # 本机信息与防火墙
        pc = Card()
        pcLay = QVBoxLayout(pc)
        pcLay.setContentsMargins(14, 12, 14, 12)
        pcLay.setSpacing(6)
        t = QLabel("这台电脑")
        t.setProperty("class", "sectionLabel")
        pcLay.addWidget(t)
        self.pcName = QLabel(self.engine.pc_name)
        self.pcName.setStyleSheet("font-size:14px;font-weight:600;")
        pcLay.addWidget(self.pcName)

        self.pcAddrHint = QLabel("本机局域网 IP")
        self.pcAddrHint.setProperty("class", "faint")
        pcLay.addWidget(self.pcAddrHint)

        addrBox = QFrame()
        addrBox.setObjectName("codeBox")
        addrBoxLay = QHBoxLayout(addrBox)
        addrBoxLay.setContentsMargins(10, 6, 6, 6)
        addrBoxLay.setSpacing(6)
        self.pcPrimaryIp = QLabel("检测中...")
        self.pcPrimaryIp.setProperty("class", "mono")
        self.pcPrimaryIp.setStyleSheet("font-size:13px;font-weight:600;color:#111827;")
        self.pcPrimaryIp.setMinimumWidth(0)
        self.pcPrimaryIp.setTextInteractionFlags(Qt.TextSelectableByMouse)
        addrBoxLay.addWidget(self.pcPrimaryIp, 1)
        self.pcCopyIpBtn = QPushButton("复制")
        self.pcCopyIpBtn.setObjectName("smallBtn")
        self.pcCopyIpBtn.setStyleSheet("padding: 3px 8px; font-size: 12px;")
        self.pcCopyIpBtn.setCursor(Qt.PointingHandCursor)
        self.pcCopyIpBtn.setMinimumWidth(46)
        self.pcCopyIpBtn.clicked.connect(self._on_copy_primary_ip)
        addrBoxLay.addWidget(self.pcCopyIpBtn)
        pcLay.addWidget(addrBox)
        self._primary_ip = ""

        self.pcOtherAddrsHost = QWidget()
        self.pcOtherAddrsLay = QVBoxLayout(self.pcOtherAddrsHost)
        self.pcOtherAddrsLay.setContentsMargins(0, 2, 0, 0)
        self.pcOtherAddrsLay.setSpacing(3)
        self.pcOtherAddrsHost.hide()
        pcLay.addWidget(self.pcOtherAddrsHost)

        fwRow = QHBoxLayout()
        fwRow.setSpacing(6)
        port = QLabel(f"UDP {P.PORT}")
        port.setProperty("class", "faint")
        fwRow.addWidget(port)
        fwRow.addStretch(1)
        self.fwLabel = QLabel("检查防火墙...")
        self.fwLabel.setProperty("class", "faint")
        fwRow.addWidget(self.fwLabel)
        pcLay.addLayout(fwRow)

        self.fwBtn = QPushButton("一键放行防火墙端口")
        self.fwBtn.setObjectName("smallBtn")
        self.fwBtn.setCursor(Qt.PointingHandCursor)
        self.fwBtn.clicked.connect(self._on_allow_firewall)
        self.fwBtn.hide()
        pcLay.addWidget(self.fwBtn)
        lay.addWidget(pc)

        # 音频设备
        dev = Card()
        devLay = QVBoxLayout(dev)
        devLay.setContentsMargins(14, 12, 14, 12)
        devLay.setSpacing(7)
        t2 = QLabel("音频设备")
        t2.setProperty("class", "sectionLabel")
        devLay.addWidget(t2)

        capHead = QHBoxLayout()
        l1 = QLabel("采集电脑声音（环回）")
        l1.setProperty("class", "faint")
        capHead.addWidget(l1)
        capHead.addStretch(1)
        self.capInfo = QLabel("")
        self.capInfo.setProperty("class", "faint")
        capHead.addWidget(self.capInfo)
        devLay.addLayout(capHead)
        self.capCombo = ElidedComboBox()
        self.capCombo.currentIndexChanged.connect(self._on_capture_changed)
        devLay.addWidget(self.capCombo)

        micHead = QHBoxLayout()
        l2 = QLabel("手机麦克风注入到")
        l2.setProperty("class", "faint")
        micHead.addWidget(l2)
        micHead.addStretch(1)
        self.outInfo = QLabel("")
        self.outInfo.setProperty("class", "faint")
        micHead.addWidget(self.outInfo)
        devLay.addLayout(micHead)
        self.micCombo = ElidedComboBox()
        self.micCombo.currentIndexChanged.connect(self._on_mic_changed)
        devLay.addWidget(self.micCombo)

        self.micHint = QLabel("")
        self.micHint.setProperty("class", "faint")
        self.micHint.setWordWrap(True)
        devLay.addWidget(self.micHint)

        self.testToneBtn = QPushButton("测试发声")
        self.testToneBtn.setObjectName("smallBtn")
        self.testToneBtn.setCursor(Qt.PointingHandCursor)
        self.testToneBtn.clicked.connect(self._on_test_tone)
        devLay.addWidget(self.testToneBtn)
        lay.addWidget(dev)

        # 偏好设置
        pref = Card()
        prefLay = QVBoxLayout(pref)
        prefLay.setContentsMargins(14, 12, 14, 12)
        prefLay.setSpacing(8)
        t3 = QLabel("偏好设置")
        t3.setProperty("class", "sectionLabel")
        prefLay.addWidget(t3)

        self.autoStartChk = QCheckBox("开机自启动（后台常驻托盘）")
        self.autoStartChk.setToolTip(
            "登录 Windows 后自动无黑框启动到系统托盘，自动发现并重连已信任手机。"
        )
        self.autoStartChk.setChecked(self.engine.auto_start)
        if AS.is_supported():
            self.autoStartChk.toggled.connect(self._on_auto_start_toggled)
        else:
            self.autoStartChk.setEnabled(False)
            self.autoStartChk.setToolTip("当前系统暂不支持自动写入开机启动项。")
        prefLay.addWidget(self.autoStartChk)

        self.autoReconnChk = QCheckBox("自动重连已信任手机")
        self.autoReconnChk.setChecked(self.engine.auto_reconnect)
        self.autoReconnChk.toggled.connect(self.engine.set_auto_reconnect)
        prefLay.addWidget(self.autoReconnChk)

        self.trayChk = QCheckBox("关闭窗口时最小化到托盘")
        self.trayChk.setChecked(self.engine.minimize_to_tray)
        self.trayChk.toggled.connect(self.engine.set_minimize_to_tray)
        prefLay.addWidget(self.trayChk)

        self.autoMicChk = QCheckBox("连麦时自动切换系统默认输入")
        self.autoMicChk.setToolTip(
            "开启手机麦克风并选中虚拟声卡（如 VB-Cable）时，自动把 Windows 默认麦克风"
            "切到对应的 CABLE Output；断开或退出时自动恢复原麦克风。"
        )
        self.autoMicChk.setChecked(self.engine.auto_switch_default_mic)
        self.autoMicChk.toggled.connect(self._on_auto_switch_mic_toggled)
        prefLay.addWidget(self.autoMicChk)

        updRow = QHBoxLayout()
        updRow.setSpacing(6)
        self.verStatusLabel = QLabel(f"当前 v{APP_VERSION}")
        self.verStatusLabel.setProperty("class", "faint")
        updRow.addWidget(self.verStatusLabel)
        updRow.addStretch(1)
        self.checkUpdBtn = QPushButton("检查更新")
        self.checkUpdBtn.setObjectName("smallBtn")
        self.checkUpdBtn.setCursor(Qt.PointingHandCursor)
        self.checkUpdBtn.clicked.connect(lambda: self._check_update_async(manual=True))
        updRow.addWidget(self.checkUpdBtn)
        prefLay.addLayout(updRow)

        self.applyUpdBtn = QPushButton("发现新版本 · 立即更新")
        self.applyUpdBtn.setObjectName("primary")
        self.applyUpdBtn.setCursor(Qt.PointingHandCursor)
        self.applyUpdBtn.clicked.connect(self._prompt_pc_update)
        self.applyUpdBtn.hide()
        prefLay.addWidget(self.applyUpdBtn)
        lay.addWidget(pref)

        lay.addStretch(1)

        tip = QLabel(
            "电脑不想出声时，把系统默认输出切到虚拟声卡（如 VB-Cable），"
            "本工具从该虚拟声卡环回采集即可避免回声。"
        )
        tip.setProperty("class", "faint")
        tip.setWordWrap(True)
        lay.addWidget(tip)

        scroll.setWidget(side)
        return scroll

    # ------------------------------------------------------------ 主区

    def _build_content(self) -> QWidget:
        wrap = QWidget()
        lay = QVBoxLayout(wrap)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(14)

        # 连接状态 & 实时音控
        hero = Card()
        hLay = QVBoxLayout(hero)
        hLay.setContentsMargins(20, 16, 20, 16)
        hLay.setSpacing(12)

        head = QHBoxLayout()
        head.setSpacing(10)
        self.heroDot = StatusDot()
        head.addWidget(self.heroDot, 0, Qt.AlignVCenter)
        self.heroTitle = QLabel("尚未连接")
        self.heroTitle.setStyleSheet("font-size:17px;font-weight:600;")
        head.addWidget(self.heroTitle)
        self.routePill = QLabel("")
        self.routePill.setObjectName("pillInfo")
        self.routePill.hide()
        head.addWidget(self.routePill)
        head.addStretch(1)
        self.heroPill = QLabel("空闲")
        self.heroPill.setObjectName("pillIdle")
        head.addWidget(self.heroPill)
        hLay.addLayout(head)

        self.heroSub = QLabel("在下方选择一台手机并连接")
        self.heroSub.setProperty("class", "muted")
        hLay.addWidget(self.heroSub)

        stats = QGridLayout()
        stats.setHorizontalSpacing(24)
        stats.setVerticalSpacing(8)
        self.sRtt = StatTile("网络往返", "ms")
        self.sBuf = StatTile("手机缓冲", "ms")
        self.sUnder = StatTile("欠载 / 迟到")
        self.sRate = StatTile("实时码率", "kbps")
        stats.addWidget(self.sRtt, 0, 0)
        stats.addWidget(self.sBuf, 0, 1)
        stats.addWidget(self.sUnder, 0, 2)
        stats.addWidget(self.sRate, 0, 3)
        hLay.addLayout(stats)

        # 双向电平 + 音量 / 增益 / 静音
        audioGrid = QGridLayout()
        audioGrid.setHorizontalSpacing(10)
        audioGrid.setVerticalSpacing(8)

        m1 = QLabel("电脑 → 手机")
        m1.setProperty("class", "statKey")
        self.meterOut = Meter()
        self.spkVolSlider = QSlider(Qt.Horizontal)
        self.spkVolSlider.setRange(0, 150)
        self.spkVolSlider.setFixedWidth(110)
        self.spkVolSlider.valueChanged.connect(self._on_spk_vol_changed)
        self.spkVolLabel = QLabel("100%")
        self.spkVolLabel.setProperty("class", "faint")
        self.spkVolLabel.setFixedWidth(36)
        self.spkMuteBtn = QPushButton("静音")
        self.spkMuteBtn.setObjectName("muteBtn")
        self.spkMuteBtn.setCheckable(True)
        self.spkMuteBtn.setCursor(Qt.PointingHandCursor)
        self.spkMuteBtn.toggled.connect(self._on_spk_mute_toggled)

        m2 = QLabel("手机 → 电脑")
        m2.setProperty("class", "statKey")
        self.meterIn = Meter()
        self.micGainSlider = QSlider(Qt.Horizontal)
        self.micGainSlider.setRange(0, 200)
        self.micGainSlider.setFixedWidth(110)
        self.micGainSlider.valueChanged.connect(self._on_mic_gain_changed)
        self.micGainLabel = QLabel("100%")
        self.micGainLabel.setProperty("class", "faint")
        self.micGainLabel.setFixedWidth(36)
        self.micMuteBtn = QPushButton("闭麦")
        self.micMuteBtn.setObjectName("muteBtn")
        self.micMuteBtn.setCheckable(True)
        self.micMuteBtn.setCursor(Qt.PointingHandCursor)
        self.micMuteBtn.toggled.connect(self._on_mic_mute_toggled)

        audioGrid.addWidget(m1, 0, 0)
        audioGrid.addWidget(self.meterOut, 0, 1)
        audioGrid.addWidget(self.spkVolSlider, 0, 2)
        audioGrid.addWidget(self.spkVolLabel, 0, 3)
        audioGrid.addWidget(self.spkMuteBtn, 0, 4)

        audioGrid.addWidget(m2, 1, 0)
        audioGrid.addWidget(self.meterIn, 1, 1)
        audioGrid.addWidget(self.micGainSlider, 1, 2)
        audioGrid.addWidget(self.micGainLabel, 1, 3)
        audioGrid.addWidget(self.micMuteBtn, 1, 4)
        audioGrid.setColumnStretch(1, 1)
        hLay.addLayout(audioGrid)

        # 缓冲档位 + 噪声门
        dspRow = QHBoxLayout()
        dspRow.setSpacing(8)
        bufLbl = QLabel("延迟档位")
        bufLbl.setProperty("class", "statKey")
        dspRow.addWidget(bufLbl)

        self._presetBtns: dict[str, QPushButton] = {}
        for key, (_depth, label) in C.BUFFER_PRESETS.items():
            btn = QPushButton(label)
            btn.setObjectName("segBtn")
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda _c, k=key: self._on_preset_clicked(k))
            self._presetBtns[key] = btn
            dspRow.addWidget(btn)

        dspRow.addStretch(1)
        ngLbl = QLabel("麦克风噪声门")
        ngLbl.setProperty("class", "statKey")
        dspRow.addWidget(ngLbl)
        self.gateCombo = QComboBox()
        self.gateCombo.setFixedWidth(90)
        for thresh, label in C.NOISE_GATE_LEVELS:
            self.gateCombo.addItem(label, thresh)
        self.gateCombo.currentIndexChanged.connect(self._on_gate_changed)
        dspRow.addWidget(self.gateCombo)
        hLay.addLayout(dspRow)

        lay.addWidget(hero)

        # 音画同步
        sync = Card()
        sLay = QVBoxLayout(sync)
        sLay.setContentsMargins(20, 14, 20, 14)
        sLay.setSpacing(8)
        st = QLabel("音画同步补偿")
        st.setProperty("class", "cardTitle")
        sLay.addWidget(st)
        self.syncText = QLabel("连接后自动估算全链路延迟")
        self.syncText.setProperty("class", "muted")
        self.syncText.setWordWrap(True)
        sLay.addWidget(self.syncText)

        cmdRow = QHBoxLayout()
        cmdRow.setSpacing(8)
        code = QFrame()
        code.setObjectName("codeBox")
        codeLay = QHBoxLayout(code)
        codeLay.setContentsMargins(12, 6, 12, 6)
        self.syncCmd = QLabel("—")
        self.syncCmd.setProperty("class", "mono")
        self.syncCmd.setTextInteractionFlags(Qt.TextSelectableByMouse)
        codeLay.addWidget(self.syncCmd)
        cmdRow.addWidget(code, 1)
        self.copyBtn = QPushButton("复制命令")
        self.copyBtn.setEnabled(False)
        self.copyBtn.clicked.connect(self._copy_sync)
        cmdRow.addWidget(self.copyBtn)
        sLay.addLayout(cmdRow)
        self.syncNote = QLabel("")
        self.syncNote.setProperty("class", "faint")
        self.syncNote.setWordWrap(True)
        sLay.addWidget(self.syncNote)
        lay.addWidget(sync)

        # 设备列表
        listHead = QHBoxLayout()
        listHead.setSpacing(8)
        lt = QLabel("发现的手机")
        lt.setProperty("class", "cardTitle")
        listHead.addWidget(lt)
        self.countLabel = QLabel("")
        self.countLabel.setProperty("class", "faint")
        listHead.addWidget(self.countLabel)
        listHead.addStretch(1)

        self.manualIpBtn = QPushButton("+ 手动连接 IP")
        self.manualIpBtn.setObjectName("ghost")
        self.manualIpBtn.setCursor(Qt.PointingHandCursor)
        self.manualIpBtn.clicked.connect(self._on_manual_ip)
        listHead.addWidget(self.manualIpBtn)

        self.refreshBtn = QPushButton("重新扫描")
        self.refreshBtn.setObjectName("ghost")
        self.refreshBtn.setCursor(Qt.PointingHandCursor)
        self.refreshBtn.clicked.connect(self._rescan)
        listHead.addWidget(self.refreshBtn)
        lay.addLayout(listHead)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.listHost = QWidget()
        self.listLay = QVBoxLayout(self.listHost)
        self.listLay.setContentsMargins(0, 2, 6, 2)
        self.listLay.setSpacing(10)
        self.listLay.addStretch(1)
        self.scroll.setWidget(self.listHost)
        lay.addWidget(self.scroll, 1)

        self.empty = EmptyState()
        self.empty.copyIpRequested.connect(self._copy_ip_text)
        self.listLay.insertWidget(0, self.empty)

        return wrap

    # ------------------------------------------------------------ 自动更新与局域网推包

    def _check_update_async(self, manual: bool = False) -> None:
        manifest_url = U.resolve_manifest_url(self.engine.cfg.get("update_manifest_url", ""))
        if not manifest_url:
            if manual:
                QMessageBox.information(
                    self, "未配置在线更新源",
                    "当前版本未配置在线更新地址。\n"
                    "你可以通过环境变量 SOUNDBRIDGE_UPDATE_URL 或配置文件指定更新清单，"
                    "局域网推包功能不受影响。"
                )
            return
        if manual:
            self.checkUpdBtn.setEnabled(False)
            self.checkUpdBtn.setText("检查中...")

        def _worker():
            try:
                manifest = U.fetch_manifest(manifest_url)
                self._local_apk = U.find_local_apk(manifest)
                self.bridge.updateChecked.emit(manifest, manual, "")
            except Exception as exc:
                self.bridge.updateChecked.emit(None, manual, str(exc))

        threading.Thread(target=_worker, daemon=True, name="sb-upd-check").start()

    def _on_update_checked(self, manifest, manual: bool, err: str) -> None:
        self.checkUpdBtn.setEnabled(True)
        self.checkUpdBtn.setText("检查更新")
        if manifest is None:
            if manual:
                QMessageBox.information(
                    self, "检查更新失败",
                    f"暂时无法连接更新服务器：\n{err}\n\n请稍后再试。"
                )
            return
        self._latest_manifest = manifest
        pc_asset = manifest.pc
        has_pc_update = pc_asset is not None and U.is_newer_version(pc_asset.version, APP_VERSION)
        if has_pc_update and pc_asset is not None:
            self.verStatusLabel.setText(f"v{APP_VERSION} → v{pc_asset.version}")
            self.verStatusLabel.setStyleSheet(f"color:{C_ACCENT};font-size:12px;font-weight:600;")
            self.applyUpdBtn.setText(f"更新到 v{pc_asset.version}")
            self.applyUpdBtn.show()
            if manual:
                self._prompt_pc_update()
            else:
                self._toast(f"发现新版本 v{pc_asset.version}，可在左侧一键更新", duration=6.0)
        else:
            self.verStatusLabel.setText(f"v{APP_VERSION}（已是最新）")
            self.verStatusLabel.setStyleSheet(f"color:{C_OK};font-size:12px;")
            self.applyUpdBtn.hide()
            if manual:
                QMessageBox.information(
                    self, "已是最新版本",
                    f"当前电脑端 SoundBridge v{APP_VERSION} 已是最新版本。"
                )

    def _prompt_pc_update(self) -> None:
        manifest = self._latest_manifest
        if manifest is None or manifest.pc is None:
            return
        asset = manifest.pc
        notes = manifest.notes.strip() or "包含最新修复与功能优化。"
        ret = QMessageBox.question(
            self,
            f"更新到 SoundBridge v{asset.version}",
            f"检测到新版本 v{asset.version}（当前 v{APP_VERSION}）：\n\n{notes}\n\n"
            "更新完成后将自动重启，不会丢失任何配置与信任设备。立即更新？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if ret != QMessageBox.StandardButton.Yes:
            return

        dlg = QProgressDialog(f"正在下载 SoundBridge v{asset.version}...", None, 0, 100, self)
        dlg.setWindowTitle("自动更新")
        dlg.setWindowModality(Qt.WindowModality.WindowModal)
        dlg.setCancelButton(None)
        dlg.setMinimumDuration(0)
        dlg.setValue(0)
        dlg.show()
        self._update_dlg = dlg

        def _worker():
            try:
                U.apply_pc_update(
                    asset,
                    on_progress=lambda done, total: self.bridge.updateProgress.emit(done, total),
                )
                self.bridge.updateFinished.emit(True, asset.version)
            except Exception as exc:
                self.bridge.updateFinished.emit(False, str(exc))

        threading.Thread(target=_worker, daemon=True, name="sb-upd-apply").start()

    def _on_update_progress(self, done: int, total: int) -> None:
        if self._update_dlg is None:
            return
        if total > 0:
            pct = max(0, min(100, int(done * 100 / total)))
            self._update_dlg.setValue(pct)
        else:
            self._update_dlg.setRange(0, 0)

    def _on_update_finished(self, ok: bool, detail: str) -> None:
        if self._update_dlg is not None:
            self._update_dlg.close()
            self._update_dlg = None
        if not ok:
            QMessageBox.warning(self, "更新失败", f"自动更新未能完成：\n{detail}")
            return
        self._quitting = True
        self.engine.stop()
        if self._tray:
            self._tray.hide()
        try:
            U.relaunch_pc_app()
        except Exception as exc:
            QMessageBox.information(
                self, "更新完成",
                f"已更新到 v{detail}，请重新打开 SoundBridge。\n（自动重启失败：{exc}）"
            )
        QApplication.quit()

    def _on_push_apk(self, phone_id: str) -> None:
        self._local_apk = U.find_local_apk(self._latest_manifest)
        apk = self._local_apk
        if apk is None:
            QMessageBox.information(self, "未找到手机安装包", "当前电脑本地没有找到 SoundBridge APK 文件。")
            return
        if self.engine.notify_phone_update(phone_id, apk):
            self._toast(f"已向手机推送 v{apk.version} 局域网更新通知，请在手机上点击安装")
        else:
            QMessageBox.warning(self, "推送失败", "无法通知该手机，请确认手机在线。")

    # ------------------------------------------------------------ 防火墙与网络

    def _check_firewall_async(self) -> None:
        def _worker():
            status = N.check_firewall_rule(P.PORT)
            self.bridge.firewallChecked.emit(status)
        threading.Thread(target=_worker, daemon=True, name="sb-fw").start()

    def _on_firewall_checked(self, status) -> None:
        if status is True:
            self.fwLabel.setText("防火墙已放行")
            self.fwLabel.setStyleSheet(f"color:{C_OK};font-size:12px;")
            self.fwBtn.hide()
        elif status is False:
            self.fwLabel.setText("防火墙未放行")
            self.fwLabel.setStyleSheet(f"color:{C_WARN};font-size:12px;")
            self.fwBtn.show()
        else:
            self.fwLabel.setText("")
            self.fwBtn.hide()

    def _on_allow_firewall(self) -> None:
        ok = N.request_add_firewall_rule(P.PORT)
        if ok:
            self._toast("已请求管理员权限放行 UDP 47120，正在重新检测...")
            QTimer.singleShot(2500, self._check_firewall_async)
        else:
            QMessageBox.information(
                self, "防火墙放行",
                "未能启动管理员提权窗口。你也可以在 Windows 防火墙中手动放行 UDP 47120。"
            )

    def _on_manual_ip(self) -> None:
        recent = self.engine.manual_hosts()
        if recent:
            default_ip = recent[0]
        elif self._primary_ip and self._primary_ip.count(".") == 3:
            parts = self._primary_ip.split(".")
            default_ip = ".".join(parts[:2] + [""]) if parts[0] == "10" else ".".join(parts[:3] + [""])
        else:
            default_ip = "192.168."
        hint_self = f"\n（本机当前 IP：{self._primary_ip}）" if self._primary_ip else ""
        text, ok = QInputDialog.getText(
            self, "手动连接手机 IP",
            f"输入手机的局域网 IP（可在手机 WiFi 详情里查看）：{hint_self}",
            text=default_ip,
        )
        if not ok or not text.strip():
            return
        ip = self.engine.probe_host(text)
        if ip is None:
            QMessageBox.warning(self, "无效地址", f"无法解析地址：{text.strip()}")
            return
        self._toast(f"已向 {ip} 发送探测包，请确认手机端 SoundBridge 已打开")

    def _rescan(self) -> None:
        self._refresh_devices(initial=False)
        self._show_addresses()
        self._check_firewall_async()
        self.refreshBtn.setText("已刷新")
        QTimer.singleShot(1200, lambda: self.refreshBtn.setText("重新扫描"))

    # ------------------------------------------------------------ 音控与预设

    def _sync_audio_controls_from_engine(self) -> None:
        vol_pct = int(round(self.engine.speaker_volume * 100))
        self.spkVolSlider.blockSignals(True)
        self.spkVolSlider.setValue(vol_pct)
        self.spkVolSlider.blockSignals(False)
        self.spkVolLabel.setText(f"{vol_pct}%")

        gain_pct = int(round(self.engine.mic_gain * 100))
        self.micGainSlider.blockSignals(True)
        self.micGainSlider.setValue(gain_pct)
        self.micGainSlider.blockSignals(False)
        self.micGainLabel.setText(f"{gain_pct}%")

        self.spkMuteBtn.blockSignals(True)
        self.spkMuteBtn.setChecked(self.engine.speaker_muted)
        self.spkMuteBtn.setText("已静音" if self.engine.speaker_muted else "静音")
        self.spkMuteBtn.blockSignals(False)

        self.micMuteBtn.blockSignals(True)
        self.micMuteBtn.setChecked(self.engine.mic_muted)
        self.micMuteBtn.setText("已闭麦" if self.engine.mic_muted else "闭麦")
        self.micMuteBtn.blockSignals(False)

        for k, btn in self._presetBtns.items():
            btn.blockSignals(True)
            btn.setChecked(k == self.engine.buffer_preset)
            btn.blockSignals(False)

        # 选中最接近当前噪声门阈值的挡位
        cur_ng = self.engine.noise_gate_threshold
        best_idx = min(
            range(len(C.NOISE_GATE_LEVELS)),
            key=lambda i: abs(C.NOISE_GATE_LEVELS[i][0] - cur_ng),
        )
        self.gateCombo.blockSignals(True)
        self.gateCombo.setCurrentIndex(best_idx)
        self.gateCombo.blockSignals(False)

        if self._tray is not None:
            self._traySpkMute.blockSignals(True)
            self._traySpkMute.setChecked(self.engine.speaker_muted)
            self._traySpkMute.blockSignals(False)
            self._trayMicMute.blockSignals(True)
            self._trayMicMute.setChecked(self.engine.mic_muted)
            self._trayMicMute.blockSignals(False)

    def _on_spk_vol_changed(self, value: int) -> None:
        self.spkVolLabel.setText(f"{value}%")
        self.engine.set_speaker_volume(value / 100.0)

    def _on_mic_gain_changed(self, value: int) -> None:
        self.micGainLabel.setText(f"{value}%")
        self.engine.set_mic_gain(value / 100.0)

    def _on_spk_mute_toggled(self, checked: bool) -> None:
        self.spkMuteBtn.setText("已静音" if checked else "静音")
        self.engine.set_speaker_muted(checked)
        self._sync_audio_controls_from_engine()

    def _on_mic_mute_toggled(self, checked: bool) -> None:
        self.micMuteBtn.setText("已闭麦" if checked else "闭麦")
        self.engine.set_mic_muted(checked)
        self._sync_audio_controls_from_engine()

    def _on_preset_clicked(self, key: str) -> None:
        self.engine.set_buffer_preset(key)
        for k, btn in self._presetBtns.items():
            btn.setChecked(k == key)

    def _on_gate_changed(self, idx: int) -> None:
        thresh = self.gateCombo.itemData(idx)
        if thresh is not None:
            self.engine.set_noise_gate(float(thresh))

    def _on_test_tone(self) -> None:
        msg = self.engine.play_test_tone()
        self._toast(msg)

    # ------------------------------------------------------------ 设备下拉

    def _copy_ip_text(self, ip: str) -> None:
        if not ip:
            return
        QApplication.clipboard().setText(ip)
        self._toast(f"已复制本机 IP：{ip}")

    def _on_copy_primary_ip(self) -> None:
        if not self._primary_ip:
            return
        self._copy_ip_text(self._primary_ip)
        self.pcCopyIpBtn.setText("已复制")
        QTimer.singleShot(1200, lambda: self.pcCopyIpBtn.setText("复制"))

    def _clear_other_addrs(self) -> None:
        while self.pcOtherAddrsLay.count():
            item = self.pcOtherAddrsLay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

    def _show_addresses(self) -> None:
        entries = self.engine.address_entries()
        self._clear_other_addrs()
        if not entries:
            self._primary_ip = ""
            self.pcAddrHint.setText("本机局域网 IP")
            self.pcPrimaryIp.setText("未检测到")
            self.pcCopyIpBtn.setEnabled(False)
            self.pcOtherAddrsHost.hide()
            self.empty.setPrimaryAddress(None)
            return

        primary = entries[0]
        self._primary_ip = primary.ip
        label_name = primary.name or "局域网"
        if primary.is_virtual:
            self.pcAddrHint.setText(f"{label_name}（虚拟/VPN 网卡）")
        elif primary.is_default:
            self.pcAddrHint.setText(f"{label_name} · 推荐给手机连接")
        else:
            self.pcAddrHint.setText(f"{label_name} · 局域网直连")
        self.pcPrimaryIp.setText(primary.ip)
        self.pcPrimaryIp.setToolTip(f"{primary.name}\n{primary.description}\n点击右侧按钮复制 IP")
        self.pcCopyIpBtn.setEnabled(True)
        self.empty.setPrimaryAddress(primary)

        others = entries[1:]
        if others:
            sep = QLabel("其他活动网卡（点击 IP 复制）")
            sep.setProperty("class", "faint")
            sep.setStyleSheet("font-size:11px;margin-top:2px;")
            self.pcOtherAddrsLay.addWidget(sep)
            for e in others:
                row = QWidget()
                rl = QHBoxLayout(row)
                rl.setContentsMargins(0, 0, 0, 0)
                rl.setSpacing(4)
                tag = e.name or "网卡"
                if e.is_virtual and "vpn" not in tag.lower():
                    tag += " (VPN)"
                name_lbl = QLabel(tag)
                name_lbl.setProperty("class", "faint")
                name_lbl.setStyleSheet("font-size:11px;")
                name_lbl.setMinimumWidth(0)
                name_lbl.setToolTip(f"{e.name}\n{e.description}")
                rl.addWidget(name_lbl, 1)
                ip_btn = QPushButton(e.ip)
                ip_btn.setObjectName("ghostMuted")
                ip_btn.setCursor(Qt.PointingHandCursor)
                ip_btn.setStyleSheet(
                    "font-family:'Cascadia Mono','Consolas','Courier New',monospace;"
                    "font-size:11px;padding:1px 3px;"
                )
                ip_btn.setToolTip(f"点击复制 {e.ip}（{e.name or e.description}）")
                ip_btn.clicked.connect(lambda _c=False, addr=e.ip: self._copy_ip_text(addr))
                rl.addWidget(ip_btn)
                self.pcOtherAddrsLay.addWidget(row)
            self.pcOtherAddrsHost.show()
        else:
            self.pcOtherAddrsHost.hide()

    def _select_by_device(self, combo: QComboBox, target) -> bool:
        if target is None:
            return False
        for i in range(combo.count()):
            item = combo.itemData(i)
            if item is not None and item.index == target.index and item.name == target.name:
                combo.setCurrentIndex(i)
                return True
        for i in range(combo.count()):
            item = combo.itemData(i)
            if item is not None and item.name == target.name:
                combo.setCurrentIndex(i)
                return True
        return False

    def _select_by_name(self, combo: QComboBox, name: str) -> bool:
        if not name:
            return False
        for i in range(combo.count()):
            item = combo.itemData(i)
            if item is not None and item.name == name:
                combo.setCurrentIndex(i)
                return True
        return False

    def _refresh_devices(self, initial: bool = False) -> None:
        prev_cap = self.engine.capture_device
        prev_mic = self.engine.mic_output_device
        A.refresh_pa()

        self.capCombo.blockSignals(True)
        self.micCombo.blockSignals(True)
        self.capCombo.clear()
        self.micCombo.clear()

        for d in A.list_capture_devices():
            self.capCombo.addItem(d.label, d)
        if initial:
            if not self._select_by_name(self.capCombo, self.engine.cfg.get("capture_device_name", "")):
                self._select_by_device(self.capCombo, A.default_capture_device())
        else:
            if not self._select_by_device(self.capCombo, prev_cap):
                self._select_by_device(self.capCombo, A.default_capture_device())
        self.engine.capture_device = self.capCombo.currentData()

        for d in A.list_output_devices():
            self.micCombo.addItem(d.label, d)
        if initial:
            if not self._select_by_name(self.micCombo, self.engine.cfg.get("mic_output_device_name", "")):
                self._select_by_device(self.micCombo, A.guess_virtual_cable())
        else:
            if not self._select_by_device(self.micCombo, prev_mic):
                self._select_by_device(self.micCombo, A.guess_virtual_cable())
        self.engine.mic_output_device = self.micCombo.currentData()

        self.capCombo.blockSignals(False)
        self.micCombo.blockSignals(False)
        self.capCombo.setToolTip(self.capCombo.currentText())
        self.micCombo.setToolTip(self.micCombo.currentText())
        self._update_mic_hint()

        if not initial:
            cap_changed = (prev_cap is not None and self.engine.capture_device != prev_cap)
            mic_changed = (prev_mic is not None and self.engine.mic_output_device != prev_mic)
            if cap_changed or mic_changed:
                self.engine.save_device_prefs()
                self.engine.restart_audio()

    def _update_mic_hint(self) -> None:
        dev = self.micCombo.currentData()
        if dev is None:
            self.micHint.setText("没有可用输出设备")
            return
        if "cable" in dev.name.lower() or "virtual" in dev.name.lower():
            if self.engine.auto_switch_default_mic:
                self.micHint.setText(
                    "已选中虚拟声卡。连上手机麦克风会自动切为系统默认输入（断开自动恢复）。"
                )
            else:
                self.micHint.setText(
                    "已选中虚拟声卡。在会议/录音软件中选择对应的「CABLE Output」即可使用手机麦克风。"
                )
        else:
            self.micHint.setText(
                "未检测到虚拟声卡（推荐安装免费 VB-Cable）。直接选物理扬声器会把手机麦声音外放出来。"
            )

    def _on_capture_changed(self, _i: int) -> None:
        self.engine.capture_device = self.capCombo.currentData()
        self.engine.save_device_prefs()
        self.engine.restart_audio()

    def _on_auto_start_toggled(self, checked: bool) -> None:
        if not AS.set_auto_start(checked):
            self.autoStartChk.blockSignals(True)
            self.autoStartChk.setChecked(not checked)
            self.autoStartChk.blockSignals(False)
            QMessageBox.warning(
                self, "设置开机自启动失败",
                "无法修改 Windows 当前用户开机启动项（HKCU Run）。\n"
                "请检查是否被安全软件拦截，或稍后重试。",
            )
            return
        self.engine.set_auto_start(checked)
        self._toast(
            "已开启开机自启动（登录后静默常驻托盘）" if checked else "已关闭开机自启动"
        )

    def _on_auto_switch_mic_toggled(self, checked: bool) -> None:
        self.engine.set_auto_switch_default_mic(checked)
        self._update_mic_hint()

    def _on_mic_changed(self, _i: int) -> None:
        self.engine.mic_output_device = self.micCombo.currentData()
        self.engine.save_device_prefs()
        self.engine.restart_audio()
        self._update_mic_hint()

    # ------------------------------------------------------------ 事件与刷新

    def _on_engine_event(self, kind: str, data: dict) -> None:
        if kind == "error":
            QMessageBox.warning(self, "音频错误", data.get("msg", ""))
        elif kind == "connected":
            pid = data.get("id", "")
            dev = self.engine.phones.get(pid)
            if dev:
                self._toast(f"已连接 {dev.name}（{P.ROLE_LABELS.get(dev.role, dev.role)}）")
                # 若本机有比手机更新的 APK，自动发送局域网更新通知（每台手机本次会话提醒一次）。
                apk = self._local_apk
                if (
                    apk is not None
                    and pid not in self._notified_apk_phones
                    and U.is_apk_newer_for_phone(
                        apk, dev.app_version, dev.app_version_code, phone_connected=False
                    )
                ):
                    self._notified_apk_phones.add(pid)
                    self.engine.notify_phone_update(pid, apk)
        elif kind == "pair_rejected":
            QMessageBox.information(self, "配对被拒绝", "手机拒绝了这次配对请求。")
        elif kind == "mute_changed":
            self._sync_audio_controls_from_engine()
        elif kind == "sys_mic_changed":
            mode = data.get("mode", "")
            name = data.get("name", "")
            if mode == "switched" and name:
                self._toast(f"已自动将系统默认麦克风切到 {name}")
            elif mode == "restored" and name:
                self._toast(f"已自动恢复系统默认麦克风：{name}")
        elif kind == "disconnected":
            reason = data.get("reason")
            if reason == "timeout":
                self._toast("手机已掉线，连接已断开")
            elif reason == "pair_timeout":
                self._toast("手机长时间未响应配对请求，已自动取消")
            elif reason == "bye":
                self._toast("手机已主动断开连接")

    def _toast(self, msg: str, duration: float = 4.0) -> None:
        self._toast_text = msg
        self._toast_until = time.monotonic() + duration
        self.heroSub.setText(msg)

    def _tick(self) -> None:
        phones = self.engine.snapshot()
        phone_ids = {p.id for p in phones}
        online = [p for p in phones if p.online or p.state != ST_DISCONNECTED]

        for dev in phones:
            card = self._cards.get(dev.id)
            if card is None:
                card = DeviceCard(dev)
                card.pairRequested.connect(self._on_pair)
                card.disconnectRequested.connect(self._on_disconnect)
                card.roleChanged.connect(self._on_role_change)
                card.revokeTrustRequested.connect(self._on_revoke_trust)
                card.pushApkRequested.connect(self._on_push_apk)
                self._cards[dev.id] = card
                self.listLay.insertWidget(self.listLay.count() - 1, card)
            card.update(dev, self._local_apk)

        for pid in list(self._cards):
            if pid not in phone_ids:
                card = self._cards.pop(pid)
                self.listLay.removeWidget(card)
                card.deleteLater()

        self.empty.setVisible(len(self._cards) == 0)
        self.countLabel.setText(f"{len(online)} 台在线" if online else "")

        self.capInfo.setText(self.engine.capture_stream_info)
        self.outInfo.setText(self.engine.output_stream_info)
        self._update_hero()

    def _update_hero(self) -> None:
        dev = self.engine.connected_device()
        pending = None if dev is not None else next(
            (p for p in self.engine.snapshot() if p.state == ST_PENDING), None
        )

        if dev is None:
            self.routePill.hide()
            if pending:
                self.heroTitle.setText(f"等待 {pending.name} 确认")
                self.heroSub.setText(f"配对码 {pending.pair_code}，请在手机上核对并接受")
                self.heroPill.setText("配对中")
                _set_obj_name(self.heroPill, "pillWarn")
                self.heroDot.setState(C_WARN, pulse=True)
            else:
                self.heroTitle.setText("尚未连接")
                if time.monotonic() < self._toast_until and self._toast_text:
                    self.heroSub.setText(self._toast_text)
                else:
                    self.heroSub.setText("在下方选择一台手机，或直接在手机端点击本电脑发起连接")
                self.heroPill.setText("空闲")
                _set_obj_name(self.heroPill, "pillIdle")
                self.heroDot.setState(C_FAINT)
            for tile in (self.sRtt, self.sBuf, self.sUnder, self.sRate):
                tile.set("—")
                tile.setToolTip("")
            self.meterOut.setValue(0)
            self.meterIn.setValue(0)
            self.syncCmd.setText("—")
            self.copyBtn.setEnabled(False)
            self.syncText.setText("连接后自动估算全链路延迟")
            self.syncNote.setText("")
        else:
            self.heroTitle.setText(dev.name)
            if dev.output_route:
                self.routePill.setText(dev.output_route)
                self.routePill.show()
            else:
                self.routePill.hide()

            if time.monotonic() < self._toast_until and self._toast_text:
                self.heroSub.setText(self._toast_text)
            else:
                parts = [P.ROLE_LABELS.get(dev.role, dev.role), dev.ip]
                if dev.focus_paused:
                    parts.append("手机来电/其他媒体占用，播放已自动暂停")
                elif dev.mic_active and dev.mic_mode == "voice":
                    parts.append("手机语音降噪已开")
                self.heroSub.setText(" · ".join(parts))

            self.heroPill.setText("已连接")
            _set_obj_name(self.heroPill, "pillOk")
            self.heroDot.setState(C_OK, pulse=True)

            self.sRtt.set(f"{dev.rtt_ms:.1f}" if dev.rtt_ms else "—")
            self.sBuf.set(f"{dev.phone_buffer_ms:.0f}" if dev.phone_buffer_ms else "—")
            total_under = dev.phone_underruns + dev.underruns
            total_late = dev.phone_late + dev.late
            self.sUnder.set(f"{total_under} / {total_late}")
            self.sUnder.setToolTip(
                f"手机欠载 {dev.phone_underruns} · 手机迟到 {dev.phone_late}\n"
                f"电脑欠载 {dev.underruns} · 电脑迟到 {dev.late}"
            )
            self.sRate.set(f"{dev.bitrate_kbps:.0f}" if dev.bitrate_kbps else "—")
            self.sRate.setToolTip(f"已发 {dev.packets_sent:,} 包 · 已收 {dev.packets_recv:,} 包")

            self.meterOut.setValue(dev.level_out if dev.speaker_active else 0)
            self.meterIn.setValue(dev.level_in if dev.mic_active else 0)
            self._update_sync(dev)

        # 同步托盘图标与菜单状态
        is_conn = dev is not None
        if self._tray is not None:
            if self._last_tray_connected != is_conn:
                self._last_tray_connected = is_conn
                icon = self._icon_conn if is_conn else self._icon_idle
                self._tray.setIcon(icon)
                self.setWindowIcon(icon)
            if dev is not None:
                status_text = f"已连接：{dev.name}（{P.ROLE_LABELS.get(dev.role, dev.role)}）"
            elif pending is not None:
                status_text = f"正在配对：{pending.name}"
            else:
                status_text = "未连接"
            self._trayStatus.setText(status_text)
            self._tray.setToolTip(f"SoundBridge — {status_text}")
            self._trayDisconnect.setEnabled(dev is not None or pending is not None)

    def _update_sync(self, dev: PhoneDevice) -> None:
        if not dev.speaker_active:
            self.syncText.setText("当前角色不含音响方向，无需补偿")
            self.syncCmd.setText("—")
            self.copyBtn.setEnabled(False)
            self.syncNote.setText("")
            return
        net = dev.rtt_ms / 2 if dev.rtt_ms else 3.0
        default_buf = C.preset_depth(self.engine.buffer_preset) * (1000.0 * P.SAMPLES_PER_PACKET / P.SAMPLE_RATE)
        buf = dev.phone_buffer_ms or default_buf
        bt = 200.0 if dev.bluetooth else 0.0
        total = 10 + net + buf + 30 + bt
        self.syncText.setText(
            f"估算全链路延迟约 {total:.0f} ms"
            f"（采集 10 + 网络 {net:.0f} + 缓冲 {buf:.0f} + 播放 30"
            + (f" + 蓝牙 {bt:.0f}" if bt else "") + "）。"
            "画面需要相应延后，才能和手机里听到的声音对齐。")
        cmd = f'mpv --audio-delay=-{total / 1000:.2f} 视频文件'
        self.syncCmd.setText(cmd)
        self.copyBtn.setEnabled(True)
        self.syncNote.setText(
            "PotPlayer：播放 → 视频延迟 → 输入该毫秒数。"
            "VLC：工具 → 效果与滤镜 → 同步 → 视频轨同步。")

    # ------------------------------------------------------------ 操作

    def _on_pair(self, phone_id: str, role: str) -> None:
        code = self.engine.request_pair(phone_id, role)
        if code is None:
            QMessageBox.information(
                self, "无法配对",
                self.engine.last_pair_error or "当前无法发起配对，请稍后重试。")

    def _on_disconnect(self, phone_id: str) -> None:
        self.engine.disconnect(phone_id)

    def _on_role_change(self, phone_id: str, role: str) -> None:
        self.engine.set_role(phone_id, role)

    def _on_revoke_trust(self, phone_id: str) -> None:
        self.engine.revoke_trust(phone_id)
        self._toast("已取消该手机的免确认信任，下次连接将重新核对配对码")

    def _copy_sync(self) -> None:
        QApplication.clipboard().setText(self.syncCmd.text())
        self.copyBtn.setText("已复制")
        QTimer.singleShot(1400, lambda: self.copyBtn.setText("复制命令"))

    def closeEvent(self, e):
        if (
            not self._quitting
            and self.engine.minimize_to_tray
            and self._tray is not None
            and self._tray.isVisible()
        ):
            e.ignore()
            self.hide()
            if not self._tray_notified:
                self._tray_notified = True
                self._tray.showMessage(
                    "SoundBridge 已转入后台",
                    "音频链路会继续在系统托盘运行。双击托盘图标可重新打开窗口，右键可退出。",
                    QSystemTrayIcon.MessageIcon.Information,
                    3000,
                )
            return
        self.engine.stop()
        if self._tray:
            self._tray.hide()
        super().closeEvent(e)


def main() -> int:
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("SoundBridge.Desktop.App")
        except Exception:
            pass
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setStyleSheet(QSS)
    app.setFont(QFont("Microsoft YaHei UI", 10))
    app.setWindowIcon(build_app_icon(connected=False))
    if QSystemTrayIcon.isSystemTrayAvailable():
        app.setQuitOnLastWindowClosed(False)
    try:
        engine = Engine()
    except OSError as exc:
        QMessageBox.critical(
            None, "无法启动 SoundBridge",
            f"无法绑定 UDP 端口 {P.PORT}：\n{exc}\n\n"
            "请检查是否已经打开了另一个 SoundBridge 窗口（可能缩在右下角托盘里），或有其他程序占用了该端口。")
        return 1
    win = MainWindow(engine)
    if AS.is_supported():
        AS.sync_auto_start(engine.auto_start)
    start_hidden = (
        AS.AUTOSTART_FLAG in sys.argv[1:]
        and win._tray is not None
        and win._tray.isVisible()
    )
    if not start_hidden:
        win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
