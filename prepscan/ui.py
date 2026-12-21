"""Інтерфейс: мінімалістичний, темний."""
from __future__ import annotations

import os
import re
import time
import subprocess
import sys
import threading
from typing import Dict, List, Optional

from PySide6.QtCore import (QEasingCurve, QEvent, QPropertyAnimation, QRectF, QSize, Qt, QThread, QTimer,
                            QUrl, Property, Signal)
from PySide6.QtGui import (QColor, QCursor, QDesktopServices, QFont, QGuiApplication, QIcon,
                           QKeySequence, QPainter, QPainterPath, QPixmap, QShortcut)
from PySide6.QtWidgets import (QAbstractButton, QApplication, QButtonGroup, QColorDialog, QComboBox, QDialog,
                               QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
                               QPushButton, QScrollArea, QSizePolicy, QSlider, QSpinBox, QStackedWidget,
                               QVBoxLayout, QWidget)

from . import capture, glass, updater
from .ai import MODELS
from .db import Database, parse_docx
from .engine import Engine
from .hotkey import HOTKEY_RULE, GlobalHotkey, hotkey_text, qt_mods_to_carbon, valid_hotkey
from . import platform_win
from .voice import SITE_URL, Voice, list_mics
from .voiceq import load_index

IS_WIN = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"
from .paths import active_db_dir, bundled_data_dir, user_db_dir, user_dir
from .settings import Settings

# ------------------------------------------------------------------ палітра («рідке скло»)
BG = "#0A0C11"
TEXT = "#F2F4F8"
MUTED = "#A3AAB8"
FAINT = "#7C8494"
ACCENT = "#7FA8FF"
GREEN = "#5BE49B"
AMBER = "#FFC46B"
RED = "#FF7A72"
# скло: напівпрозорі заливки поверх статичного фону (без розмиття в реальному часі —
# ідеально чіткий текст і майже нульове навантаження)
GLASS = "rgba(255, 255, 255, 18)"
GLASS_HI = "rgba(255, 255, 255, 30)"
GLASS_PRESS = "rgba(255, 255, 255, 12)"
EDGE = "rgba(255, 255, 255, 34)"
EDGE_TOP = "rgba(255, 255, 255, 70)"
SURFACE2 = "#1F232C"     # для випадаючих списків і підказок (суцільний, щоб читалося)
BORDER = "#2C313C"

QSS = f"""
QWidget {{ color: {TEXT}; font-size: 13px; }}
QWidget#Root {{ background: transparent; }}
QStackedWidget, QWidget#Page {{ background: transparent; }}
QLabel {{ background: transparent; }}
QLabel[role="title"] {{ font-size: 20px; font-weight: 700; letter-spacing: 0.2px; }}
QLabel[role="sub"] {{ color: {MUTED}; font-size: 12px; }}
QLabel[role="muted"] {{ color: {MUTED}; }}
QLabel[role="faint"] {{ color: {FAINT}; font-size: 11px; }}
QLabel[role="caps"] {{ color: {FAINT}; font-size: 10px; font-weight: 700; letter-spacing: 1.3px; padding-left: 6px; }}
QLabel[role="cardtitle"] {{ font-size: 15px; font-weight: 650; }}
QLabel[role="field"] {{ color: #D9DDE5; font-size: 12px; }}
QLabel[role="feature"] {{ color: {TEXT}; font-size: 13px; }}
QLabel[role="desc"] {{ color: #D9DDE5; font-size: 12px; }}
QLabel[role="empty"] {{ color: {FAINT}; font-size: 13px; }}
QLabel[role="answer"] {{ color: #E6E9EF; font-size: 13px; }}
QLabel[role="qtitle"] {{ font-size: 15px; font-weight: 650; }}
QPushButton#Tab {{ background: transparent; border: none; padding: 0 14px 0 0; font-size: 20px; font-weight: 700;
                  color: {FAINT}; letter-spacing: 0.2px; text-align: left; }}
QPushButton#Tab:checked {{ color: {TEXT}; }}
QPushButton#Tab:hover:!checked {{ color: {MUTED}; }}

QPushButton {{ background: {GLASS}; border: 1px solid {EDGE}; border-top-color: {EDGE_TOP};
              border-radius: 14px; padding: 7px 14px; color: {TEXT}; }}
QPushButton:hover {{ background: {GLASS_HI}; }}
QPushButton:pressed {{ background: {GLASS_PRESS}; }}
QPushButton:disabled {{ color: {FAINT}; }}
QPushButton#Primary {{ background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #FFFFFF, stop:1 #DDE3EE);
                      color: #0B0E14; border: 1px solid rgba(255,255,255,200); border-radius: 18px;
                      padding: 12px 18px; font-size: 14px; font-weight: 650; }}
QPushButton#Primary:hover {{ background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #FFFFFF, stop:1 #EBEFF6); }}
QPushButton#Primary:pressed {{ background: #CDD4E0; }}
QPushButton#Primary:disabled {{ background: rgba(255,255,255,40); color: rgba(255,255,255,110); border-color: {EDGE}; }}
QPushButton#Icon {{ background: {GLASS}; border: 1px solid {EDGE}; border-top-color: {EDGE_TOP};
                   border-radius: 17px; min-width: 34px; max-width: 34px; min-height: 34px; max-height: 34px;
                   padding: 0; font-size: 16px; color: {TEXT}; }}
QPushButton#Icon:hover {{ background: {GLASS_HI}; }}
QPushButton#Seg {{ background: transparent; border: none; border-radius: 13px; padding: 7px 0;
                  color: {MUTED}; font-weight: 600; }}
QPushButton#Seg:checked {{ background: rgba(255,255,255,235); color: #0B0E14; }}
QPushButton#Seg:hover:!checked {{ color: {TEXT}; background: rgba(255,255,255,10); }}
QPushButton#Hotkey {{ font-size: 14px; font-weight: 650; min-width: 110px; }}
QPushButton#Hotkey[recording="true"] {{ border: 1px solid {ACCENT}; color: {ACCENT}; }}
QPushButton#Link {{ background: transparent; border: none; color: {ACCENT}; padding: 2px 0; text-align: left; }}

QFrame#VoiceBar {{ background: {GLASS}; border: 1px solid {EDGE}; border-top-color: {EDGE_TOP}; border-radius: 13px; }}
QFrame#SegBox {{ background: {GLASS}; border: 1px solid {EDGE}; border-top-color: {EDGE_TOP}; border-radius: 17px; }}
QFrame#Card {{ background: {GLASS}; border: 1px solid {EDGE}; border-top-color: {EDGE_TOP}; border-radius: 22px; }}
QFrame#Card[kind="ai"] {{ border: 1px solid rgba(255,196,107,70); border-top-color: rgba(255,214,150,120); }}
QFrame#Card[kind="banner"] {{ background: rgba(255,196,107,22); border: 1px solid rgba(255,196,107,80); }}
QFrame#Card[kind="update"] {{ background: rgba(127,168,255,26); border: 1px solid rgba(127,168,255,90); }}
QFrame#Group {{ background: {GLASS}; border: 1px solid {EDGE}; border-top-color: {EDGE_TOP}; border-radius: 22px; }}
QFrame#Sep {{ background: rgba(255,255,255,22); max-height: 1px; min-height: 1px; border: none; }}

QLabel#Chip {{ background: rgba(255,255,255,20); border: 1px solid rgba(255,255,255,34); border-radius: 9px;
              padding: 2px 8px; font-size: 11px; font-weight: 600; color: #E3E7EE; }}
QLabel#Chip[tone="green"] {{ color: {GREEN}; border-color: rgba(91,228,155,90); background: rgba(91,228,155,26); }}
QLabel#Chip[tone="amber"] {{ color: {AMBER}; border-color: rgba(255,196,107,90); background: rgba(255,196,107,26); }}
QLabel#Chip[tone="accent"] {{ color: {ACCENT}; border-color: rgba(127,168,255,90); background: rgba(127,168,255,26); }}

QLineEdit, QSpinBox, QComboBox {{ background: rgba(255,255,255,14); border: 1px solid {EDGE}; border-radius: 12px;
              padding: 6px 10px; selection-background-color: {ACCENT}; selection-color: #0B0E14; }}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus {{ border: 1px solid rgba(127,168,255,160); }}
QComboBox::drop-down {{ border: none; width: 24px; }}
QComboBox::down-arrow {{ image: url("__CHEVRON__"); width: 10px; height: 6px; }}
QComboBox QAbstractItemView {{ background: {SURFACE2}; border: 1px solid {BORDER}; border-radius: 10px;
              selection-background-color: rgba(127,168,255,60); outline: none; padding: 4px; }}
QSpinBox::up-button, QSpinBox::down-button {{ width: 0; border: none; }}

QSlider::groove:horizontal {{ height: 4px; background: rgba(255,255,255,40); border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {ACCENT}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: #FFFFFF; width: 16px; height: 16px; margin: -6px 0; border-radius: 8px; }}
QScrollArea {{ background: transparent; border: none; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 8px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: rgba(255,255,255,40); border-radius: 3px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: rgba(255,255,255,70); }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QToolTip {{ background: {SURFACE2}; color: {TEXT}; border: 1px solid {BORDER}; padding: 4px; }}
QMessageBox, QDialog {{ background: {BG}; }}
"""


QSS = QSS.replace("__CHEVRON__", os.path.join(bundled_data_dir(), "ui", "chevron.png").replace("\\", "/"))


def label(text: str = "", role: str = "", wrap: bool = False, select: bool = False) -> QLabel:
    lb = QLabel(text)
    if role:
        lb.setProperty("role", role)
    lb.setWordWrap(wrap)
    if select:
        lb.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lb.setCursor(Qt.CursorShape.IBeamCursor)
    return lb


def chip(text: str, tone: str = "") -> QLabel:
    c = QLabel(text)
    c.setObjectName("Chip")
    if tone:
        c.setProperty("tone", tone)
    c.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
    return c


def sep() -> QFrame:
    f = QFrame()
    f.setObjectName("Sep")
    return f


def rounded_pixmap(path: str, w: int, h: int, radius: int = 10, dpr: float = 2.0) -> QPixmap:
    src = QPixmap(path)
    out = QPixmap(int(w * dpr), int(h * dpr))
    out.setDevicePixelRatio(dpr)
    out.fill(Qt.GlobalColor.transparent)
    if src.isNull():
        return out
    scaled = src.scaled(QSize(int(w * dpr), int(h * dpr)), Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                        Qt.TransformationMode.SmoothTransformation)
    scaled.setDevicePixelRatio(dpr)
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    path_ = QPainterPath()
    path_.addRoundedRect(QRectF(0, 0, w, h), radius, radius)
    p.setClipPath(path_)
    sw, sh = scaled.width() / dpr, scaled.height() / dpr
    p.drawPixmap(QRectF((w - sw) / 2, (h - sh) / 2, sw, sh), scaled, QRectF(scaled.rect()))
    p.end()
    return out


# ------------------------------------------------------------------ віджети
class Toggle(QAbstractButton):
    def __init__(self, checked: bool = False, parent=None) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(checked)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(38, 22)
        self._pos = 1.0 if checked else 0.0
        self._anim = QPropertyAnimation(self, b"knob", self)     # не «pos»: це положення самого віджета
        self._anim.setDuration(140)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.toggled.connect(self._animate)

    def _animate(self, on: bool) -> None:
        self._anim.stop()
        self._anim.setStartValue(self._pos)
        self._anim.setEndValue(1.0 if on else 0.0)
        self._anim.start()

    def _get(self) -> float:
        return self._pos

    def _set(self, v: float) -> None:
        self._pos = v
        self.update()

    knob = Property(float, _get, _set)

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        off, on = QColor(255, 255, 255, 42), QColor(ACCENT)
        t = self._pos
        c = QColor(int(off.red() + (on.red() - off.red()) * t),
                   int(off.green() + (on.green() - off.green()) * t),
                   int(off.blue() + (on.blue() - off.blue()) * t),
                   int(off.alpha() + (on.alpha() - off.alpha()) * t))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(c)
        p.drawRoundedRect(QRectF(0, 0, 38, 22), 11, 11)
        p.setBrush(QColor(0, 0, 0, 50))
        x = 3 + self._pos * 16
        p.drawEllipse(QRectF(x, 3.6, 16, 16))          # м'яка тінь під повзунком
        p.setBrush(QColor("#FFFFFF"))
        p.drawEllipse(QRectF(x, 3, 16, 16))
        p.end()


class Dot(QWidget):
    COLORS = {"info": FAINT, "busy": ACCENT, "ok": GREEN, "warn": AMBER, "error": RED}

    def __init__(self) -> None:
        super().__init__()
        self.setFixedSize(8, 8)
        self.level = "info"

    def set_level(self, level: str) -> None:
        self.level = level
        self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(self.COLORS.get(self.level, FAINT)))
        p.drawEllipse(QRectF(0, 0, 8, 8))
        p.end()


class LevelMeter(QWidget):
    """Рівень звуку: видно, що програма чує."""

    def __init__(self) -> None:
        super().__init__()
        self.setFixedSize(34, 14)
        self.v, self.voice = 0.0, False
        self.off = False

    def set_level(self, v: float, voice: bool) -> None:
        v = max(v, self.v * 0.75) if v < self.v else v
        if abs(v - self.v) > 0.01 or voice != self.voice:
            self.v, self.voice = v, voice
            self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        lit = 0 if self.off else round(self.v * 6)
        for i in range(6):
            c = QColor(GREEN if self.voice else MUTED) if i < lit else QColor(255, 255, 255, 34)
            p.setBrush(c)
            h = 4 + i * 2
            p.drawRoundedRect(QRectF(i * 6, 14 - h, 4, h), 1.5, 1.5)
        p.end()


class ElidedLabel(QLabel):
    """Один рядок: довгий текст скорочується зліва (важливі останні слова)."""

    def __init__(self, role: str) -> None:
        super().__init__("")
        self.setProperty("role", role)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._full = ""

    def set_full(self, text: str) -> None:
        self._full = text
        self.setToolTip(text)
        self._fit()

    def _fit(self) -> None:
        self.setText(self.fontMetrics().elidedText(self._full, Qt.TextElideMode.ElideLeft, max(10, self.width() - 2)))

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._fit()


class HotkeyButton(QPushButton):
    changed = Signal(dict)
    recording_changed = Signal(bool)

    def __init__(self, hk: Dict) -> None:
        super().__init__(hotkey_text(hk))
        self.setObjectName("Hotkey")
        self.hk = dict(hk)
        self.recording = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.clicked.connect(self.start)

    def _set_recording(self, on: bool) -> None:
        self.recording = on
        self.setProperty("recording", "true" if on else "false")
        self.style().unpolish(self)
        self.style().polish(self)
        self.recording_changed.emit(on)

    def start(self) -> None:
        self._set_recording(True)
        self.setText("Натисніть комбінацію…")
        self.setFocus()
        self.grabKeyboard()

    def stop(self, text: Optional[str] = None) -> None:
        self.releaseKeyboard()
        self._set_recording(False)
        self.setText(text or hotkey_text(self.hk))

    def focusOutEvent(self, e) -> None:
        if self.recording:
            self.stop()
        super().focusOutEvent(e)

    def keyPressEvent(self, e) -> None:
        if not self.recording:
            return super().keyPressEvent(e)
        if e.key() == Qt.Key.Key_Escape:
            self.stop()
            return
        if e.key() in (Qt.Key.Key_Shift, Qt.Key.Key_Control, Qt.Key.Key_Meta, Qt.Key.Key_Alt):
            mods = qt_mods_to_carbon(e.modifiers())
            self.setText(hotkey_text({"keycode": -1, "mods": mods}))
            return
        code = int(e.nativeVirtualKey())
        mods = qt_mods_to_carbon(e.modifiers())
        if (IS_MAC or IS_WIN) and not valid_hotkey({"keycode": code, "mods": mods}):
            self.setText(HOTKEY_RULE)
            QTimer.singleShot(1300, lambda: self.recording and self.setText("Натисніть комбінацію…"))
            return
        self.hk = {"keycode": code, "mods": mods}
        self.stop()
        self.changed.emit(dict(self.hk))


class ClickableLabel(QLabel):
    clicked = Signal()

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(e)


class ImageDialog(QDialog):
    def __init__(self, parent, db: Database, entry: Dict) -> None:
        super().__init__(parent)
        self.setWindowTitle(f'{entry["id"]}. {entry["title"]}')
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 18, 18, 18)
        lay.setSpacing(12)
        t = label(f'{entry["id"]}. {entry["title"]}', "cardtitle", wrap=True)
        lay.addWidget(t)
        row = QHBoxLayout()
        row.setSpacing(12)
        for im in entry["images"]:
            col = QVBoxLayout()
            pm = rounded_pixmap(db.image_path(im["file"]), 340, 250, 12)
            lb = QLabel()
            lb.setPixmap(pm)
            col.addWidget(lb)
            col.addWidget(label(im.get("label", ""), "faint"))
            row.addLayout(col)
        lay.addLayout(row)
        self.setStyleSheet(QSS)


# ------------------------------------------------------------------ картка результату
class ResultCard(QFrame):
    def __init__(self, db: Database, *, entry: Optional[Dict] = None, match: Optional[Dict] = None,
                 ai_item: Optional[Dict] = None, open_images=None, expand_desc: bool = True) -> None:
        super().__init__()
        self.setObjectName("Card")
        is_ai = ai_item is not None
        if is_ai:
            self.setProperty("kind", "ai")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 14, 14, 12)
        lay.setSpacing(10)

        top = QHBoxLayout()
        top.setSpacing(12)
        thumb_file = None
        if match:
            thumb_file = match["image"]
        elif entry and entry["images"]:
            thumb_file = entry["images"][0]["file"]
        if thumb_file:
            th = ClickableLabel()
            th.setPixmap(rounded_pixmap(db.image_path(thumb_file), 92, 70, 10))
            th.setFixedSize(92, 70)
            th.setCursor(Qt.CursorShape.PointingHandCursor)
            th.setToolTip("Відкрити зображення з бази")
            if open_images and entry:
                th.clicked.connect(lambda e=entry: open_images(e))
            top.addWidget(th, 0, Qt.AlignmentFlag.AlignTop)

        head = QVBoxLayout()
        head.setSpacing(6)
        if entry:
            title = f'{entry["title"]}'
        else:
            title = ai_item["name"]
        head.addWidget(label(title, "cardtitle", wrap=True, select=True))
        chips = QHBoxLayout()
        chips.setSpacing(6)
        tag = (entry or {}).get("tag") or (ai_item or {}).get("type", "")
        if tag:
            short = (tag.replace("МІКРОПРЕПАРАТ", "МІКРО").replace("МАКРОПРЕПАРАТ", "МАКРО")
                     .replace(" — імуногістохімія (ІГХ)", " · ІГХ").replace(" — імунофлюоресценція", " · ІФ"))
            chips.addWidget(chip(short))
        if is_ai:
            conf = ai_item.get("confidence", 0)
            chips.addWidget(chip(f"ШІ · {int(round(conf * 100))}%" if conf else "ШІ", "amber"))
        elif match:
            chips.addWidget(chip(f"● {int(round(match['confidence'] * 100))}%", "green"))
        if entry:
            chips.addWidget(chip(f'№ {entry["id"]}', "accent"))
        chips.addStretch(1)
        head.addLayout(chips)
        if entry and entry.get("section"):
            head.addWidget(label(entry["section"], "faint", wrap=True))
        top.addLayout(head, 1)
        lay.addLayout(top)

        # поля
        if entry:
            f = entry.get("fields", {})
            fields = [("Орган", f.get("Орган", "")), ("Процес", f.get("Патологічний процес", "")),
                      ("Забарвлення", f.get("Забарвлення", ""))]
            features = entry.get("features", [])
        else:
            fields = [("Орган", ai_item.get("organ", "")), ("Процес", ai_item.get("process", "")),
                      ("Забарвлення", ai_item.get("stain", ""))]
            features = ai_item.get("features", [])
        fl = QVBoxLayout()
        fl.setSpacing(4)
        for k, v in fields:
            if v:
                fl.addWidget(label(f'<span style="color:{FAINT}">{k}</span>&nbsp;&nbsp;{_esc(v)}',
                                   "field", wrap=True, select=True))
        if fl.count():
            lay.addLayout(fl)

        desc = (entry or {}).get("desc") or []
        if desc:
            lay.addWidget(sep())
            lay.addWidget(DescBlock(desc, expand_desc))

        if features:
            lay.addWidget(sep())
            lay.addWidget(label("ОЗНАКИ, ЗА ЯКИМИ ВИЗНАЧАЄТЬСЯ", "caps"))
            for ft in features:
                lay.addWidget(label(f'<span style="color:{ACCENT}">•</span>&nbsp;&nbsp;{_esc(ft)}',
                                    "feature", wrap=True, select=True))
        if is_ai:
            seen = list(ai_item.get("observations") or [])
            if entry:
                seen += [f for f in ai_item.get("features") or [] if f not in seen]
            if seen:
                lay.addWidget(label("ЩО ПОБАЧИВ ШІ", "caps"))
                for ft in seen:
                    lay.addWidget(label(f'<span style="color:{AMBER}">•</span>&nbsp;&nbsp;{_esc(ft)}',
                                        "feature", wrap=True, select=True))
            alts = ai_item.get("differential") or []
            if alts:
                lay.addWidget(label("ТАКОЖ МОЖЛИВО", "caps"))
                lay.addWidget(label(_esc(" · ".join(alts)), "field", wrap=True, select=True))

        foot = ""
        if match:
            lbl = db.image_label(entry["id"], match["image"]) if entry else ""
            foot = f'Збіг із зображенням бази{(" «" + lbl + "»") if lbl else ""} · {match["inliers"]} точок'
        elif is_ai:
            foot = ("Не знайдено в базі — здогадка ШІ, звірте з базою" if entry
                    else "Не знайдено в базі — здогадка ШІ, перевірте")
        if foot:
            lay.addWidget(label(foot, "faint", wrap=True))


def _esc(s: str) -> str:
    return (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


class DescBlock(QWidget):
    """Опис препарату (з презентації): розгортається/згортається кліком по заголовку."""

    def __init__(self, desc: List, expanded: bool = True) -> None:
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.head = ClickableLabel()
        self.head.setProperty("role", "caps")
        self.head.setCursor(Qt.CursorShape.PointingHandCursor)
        self.head.setToolTip("Показати / сховати опис")
        lay.addWidget(self.head)
        self.body = QWidget()
        bl = QVBoxLayout(self.body)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(5)
        for h, t in desc:
            h, t = (h or "").strip(), (t or "").strip()
            if h and not t:                      # підзаголовок групи (Макро/Мікро…)
                bl.addWidget(label(_esc(h).upper(), "caps"))
                continue
            body = _esc(t).replace("\n", "<br>")
            html = (f'<span style="color:{ACCENT}">{_esc(h)}:</span>&nbsp; {body}' if h else body)
            bl.addWidget(label(html, "desc", wrap=True, select=True))
        lay.addWidget(self.body)
        self.head.clicked.connect(lambda: self.set_expanded(not self.body.isVisible()))
        self.set_expanded(expanded)

    def set_expanded(self, on: bool) -> None:
        self.body.setVisible(on)
        self.head.setText(("▾  " if on else "▸  ") + "ОПИС")


# ------------------------------------------------------------------ відповіді на питання
def _inline_md(t: str) -> str:
    t = _esc(t)
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
    return re.sub(r"(?<![\*\w])\*(?!\s)([^*\n]+?)(?<!\s)\*(?![\*\w])", r"<i>\1</i>", t)


def md_html(text: str, k: float = 1.0) -> str:
    """Спрощений markdown відповіді → HTML для QLabel: пункти, нумерація, жирний, таблиці.
    k — масштаб відступів (менший шрифт — менші відступи)."""
    def px(v: float) -> int:
        return max(1, int(round(v * k)))
    out: List[str] = []
    lines = (text or "").split("\n")
    i = 0
    while i < len(lines):
        ln = lines[i]
        if ln.strip().startswith("|"):
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                if not all(re.fullmatch(r":?-+:?", c) for c in cells):
                    rows.append(cells)
                i += 1
            html = [f'<table cellspacing="0" cellpadding="{px(4)}" style="margin:{px(4)}px 0">']
            for r, row in enumerate(rows):
                tag = "th" if r == 0 else "td"
                html.append("<tr>" + "".join(
                    f'<{tag} style="border-bottom:1px solid #3A404C; color:{"#FFFFFF" if r == 0 else "#E6E9EF"}">'
                    f"{_inline_md(c)}</{tag}>" for c in row) + "</tr>")
            html.append("</table>")
            out.append("".join(html))
            continue
        m = re.match(r"^(\s*)([-*]|\d+\.)\s+(.*)$", ln)
        if m:
            lvl = 2 if len(m.group(1)) >= 2 else 1
            mark = m.group(2) if m.group(2)[0].isdigit() else ("•" if lvl == 1 else "◦")
            ind = px(16 * lvl)
            out.append(f'<p style="margin:0 0 {px(3)}px {ind}px; text-indent:-{px(12)}px">'
                       f'<span style="color:{ACCENT}">{mark}</span>&nbsp;{_inline_md(m.group(3))}</p>')
        elif ln.strip():
            out.append(f'<p style="margin:0 0 {px(4)}px 0">{_inline_md(ln.strip())}</p>')
        i += 1
    return "".join(out)


def sheet_html(blocks: List[Dict], px: int, flow: bool) -> str:
    """HTML аркуша відповідей. blocks: [{"title": заголовок питання або None,
    "subs": [{"head", "body", "fmt": "seg"|"md", "ai": bool, "choice": str|None}]}].
    flow=True — частини відповіді йдуть одним абзацом (компактніше), інакше кожна з нового рядка."""
    k = px / 14.0

    def g(v: float) -> int:
        return max(0, int(round(v * k)))

    out: List[str] = []
    for bi, blk in enumerate(blocks):
        first = True
        if blk.get("title"):
            out.append(f'<p style="margin:{g(12) if bi else 0}px 0 {g(1)}px 0; color:{MUTED}; '
                       f'font-size:{max(9, px - 1)}px">{_esc(blk["title"])}</p>')
            first = False
        for sub in blk["subs"]:
            top = (g(12) if bi else 0) if first else g(6)
            first = False
            mark = (f'&nbsp; <span style="color:{AMBER}; font-size:{max(8, px - 3)}px">ШІ</span>'
                    if sub.get("ai") else "")
            out.append(f'<p style="margin:{top}px 0 {g(1)}px 0; color:#FFFFFF"><b>{_esc(sub["head"])}</b>{mark}</p>')
            if sub.get("choice"):
                out.append(f'<p style="margin:0 0 {g(1)}px 0"><span style="color:{GREEN}">✓</span> '
                           f'<b>{_esc(sub["choice"])}</b></p>')
            body = sub.get("body") or ""
            if sub.get("fmt") == "md":
                out.append(md_html(body, k))
                continue
            segs = [_inline_md(re.sub(r"^\s*[-•*]\s+", "", ln.strip())) for ln in body.split("\n") if ln.strip()]
            if not segs:
                continue
            if flow:
                out.append(f'<p style="margin:0">{" ".join(segs)}</p>')
            else:
                out += [f'<p style="margin:0 0 {g(1)}px 0">{sg}</p>' for sg in segs]
    return "".join(out)


class AnswerSheet(QFrame):
    """Аркуш відповідей вкладки «Питання»: один простий блок тексту — заголовок питання,
    під ним підпитання з відповідями. Без плашок і підписів."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("Card")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 12)
        self.lb = label("", "answer", wrap=True, select=True)
        self.lb.setTextFormat(Qt.TextFormat.RichText)
        lay.addWidget(self.lb)
        self._blocks: List[Dict] = []
        self._state = None

    def set_blocks(self, blocks: List[Dict]) -> None:
        self._blocks = blocks
        self._state = None

    def apply(self, px: int, flow: bool) -> None:
        if self._state == (px, flow):
            return
        self._state = (px, flow)
        self.lb.setStyleSheet(f"font-size: {px}px;")
        self.lb.setText(sheet_html(self._blocks, px, flow))
        self.lb.updateGeometry()
        self.layout().invalidate()
        self.updateGeometry()

    def height_for(self, width: int) -> int:
        m = self.layout().contentsMargins()
        self.lb.ensurePolished()
        h = self.lb.heightForWidth(max(50, width - m.left() - m.right()))
        if h < 0:
            h = self.lb.sizeHint().height()
        return h + m.top() + m.bottom() + 2


# ------------------------------------------------------------------ головне вікно
class MainWindow(QWidget):
    req_load = Signal(str)
    req_scan = Signal(dict)
    req_qscan = Signal(dict)
    req_qload = Signal()
    req_qcheck = Signal()
    req_qask = Signal(dict)
    voice_key_pressed = Signal()
    mics_found = Signal(list)
    upd_found = Signal(object, bool)      # UpdateInfo|None, ручна перевірка
    upd_error = Signal(str, bool)
    upd_progress = Signal(int, int)
    upd_done = Signal(str)                # mode
    hotkey_pressed = Signal()

    @property
    def ready(self) -> bool:
        return self.ready_tabs.get(self.tab, False)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("Root")
        self.setWindowTitle("Препарати")
        self.resize(470, 780)
        self.setMinimumSize(380, 520)
        self.s = Settings()
        self.db: Optional[Database] = None
        self.busy = False
        self.ready_tabs = {"preps": False, "questions": False}
        self.tab = self.s["tab"] if self.s["tab"] in ("preps", "questions") else "preps"
        self._status = {"preps": ("", "info"), "questions": ("", "info")}
        self._sub = {"preps": "Завантаження…", "questions": "Завантаження питань…"}
        self.q_bank = None
        self._q_sig = ""
        self._q_local: List = []
        self._q_empty_w = None
        self._q_total_h = 0
        self.q_wait_frame = None
        self._q_limit = QTimer(self)              # ліміт часу на відповідь ШІ («Питання»)
        self._q_limit.setSingleShot(True)
        self._q_limit.timeout.connect(self._on_q_limit)
        self.q_shown: List = []
        self.q_feed: List[Dict] = []              # стрічка відповідей: [{"key", "items", "sheet"}], нові — перші
        self._q_screen: set = set()               # що знайдено на екрані останнього разу (авто не показує те саме двічі)
        self._q_wait_auto = False
        self.q_voice_frame = None                 # кадр, для якого ШІ відповідає на почуте питання
        self._v_limit = QTimer(self)
        self._v_limit.setSingleShot(True)
        self._v_limit.timeout.connect(self._on_v_limit)
        self.current_frame = 0
        self.has_matches = False
        self.ai_wait_frame = None
        self.display_kind = "none"
        self._shown_ids = None
        self._pending_manual = False

        # фоновий рушій
        self.thread = QThread(self)
        self.engine = Engine()
        self.engine.moveToThread(self.thread)
        self.thread.start()
        self.engine.status.connect(lambda t, lv: self.set_status(t, lv, tab="preps"))
        self.engine.indexed.connect(self.on_indexed)
        self.engine.result.connect(self.on_result)
        self.engine.ai_result.connect(self.on_ai)
        self.engine.ai_error.connect(self.on_ai_error)
        self.engine.usage.connect(self.on_usage)
        self.req_load.connect(self.engine.load_db)
        self.req_scan.connect(self.engine.scan)
        self.engine.q_ready.connect(self.on_q_ready)
        self.engine.q_result.connect(self.on_q_result)
        self.engine.q_ai_result.connect(self.on_q_ai)
        self.engine.q_ai_error.connect(self.on_q_ai_error)
        self.req_qscan.connect(self.engine.scan_questions)
        self.req_qload.connect(self.engine.load_questions)
        self.req_qcheck.connect(self.engine.check_ocr)
        self.engine.q_check.connect(self.on_q_check)
        self.req_qask.connect(self.engine.ask_text)
        self.engine.q_asked.connect(self._on_q_asked)
        self._load = self.req_load.emit
        self._scan = self.req_scan.emit

        # голос (опція): слухає лише коли ввімкнено в налаштуваннях і відкрито вкладку «Питання»
        self.voice = Voice()
        self.voice.state.connect(self.on_voice_state)
        self.voice.level.connect(self.on_voice_level)
        self.voice.heard.connect(self.on_voice_heard)
        self.voice.hit.connect(self.on_voice_hit)
        self.voice.miss.connect(self.on_voice_miss)
        self.voice.tested.connect(self.on_voice_tested)
        self.voice.usage.connect(self.on_voice_usage)
        self._voice_timer = QTimer(self)
        self._voice_timer.setSingleShot(True)
        self._voice_timer.setInterval(350)
        self._voice_timer.timeout.connect(self.apply_voice)

        self.stack = QStackedWidget()
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(self.stack)
        self.stack.addWidget(self._build_main())
        self.stack.addWidget(self._build_settings())

        self.timer = QTimer(self)
        self.timer.timeout.connect(lambda: self.trigger(auto=True))

        self.hotkey_pressed.connect(lambda: self.trigger(auto=False))
        self.hotkey = GlobalHotkey(self.hotkey_pressed.emit)
        self._local_shortcut: Optional[QShortcut] = None
        self.voice_key_pressed.connect(self.voice_replay)
        self.voice_hotkey = GlobalHotkey(self.voice_key_pressed.emit)
        self.mics_found.connect(self._on_mics)
        self.apply_hotkey()
        self.apply_mode()
        self.apply_on_top(first=True)

        # прозорий фон зі справжнім розмиттям (вмикається до першого показу вікна)
        self._blur_ok = False
        self._bg_note = ""
        if glass.backdrop_crashed_last_time():
            glass.mark_backdrop(False)
            self.s["bg_transparency"] = 0
            self._bg_note = "Прозорість вимкнено: минулого разу система не дала її увімкнути"
        self._translucent = int(self.s["bg_transparency"]) > 0
        if self._translucent:
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
            QTimer.singleShot(150, self._apply_backdrop)

        if not capture.has_screen_permission():
            self.banner.show()
        self.update_info = None
        self.upd_found.connect(self.on_update_found)
        self.upd_error.connect(self.on_update_error)
        self.upd_progress.connect(self.on_update_progress)
        self.upd_done.connect(self.on_update_done)
        self.set_tab(self.tab)
        self.req_qload.emit()
        self.load_db()
        if self.s["check_updates"]:
            QTimer.singleShot(1500, lambda: self.check_updates(manual=False))
            threading.Thread(target=updater.cleanup_temp, daemon=True).start()

    # ---------------------------------------------------------- головна сторінка
    def _build_main(self) -> QWidget:
        page = QWidget()
        page.setObjectName("Page")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(18, 16, 18, 14)
        lay.setSpacing(12)

        hdr = QHBoxLayout()
        tcol = QVBoxLayout()
        tcol.setSpacing(1)
        tabs = QHBoxLayout()
        tabs.setSpacing(0)
        self.tab_btns = {}
        self.tab_group = QButtonGroup(self)
        for key, text in (("preps", "Препарати"), ("questions", "Питання")):
            b = QPushButton(text)
            b.setObjectName("Tab")
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _c=False, k=key: self.set_tab(k))
            self.tab_group.addButton(b)
            self.tab_btns[key] = b
            tabs.addWidget(b)
        tabs.addStretch(1)
        tcol.addLayout(tabs)
        self.sub = label("Завантаження…", "sub")
        tcol.addWidget(self.sub)
        hdr.addLayout(tcol, 1)
        gear = QPushButton("⚙")
        gear.setObjectName("Icon")
        gear.setToolTip("Налаштування")
        gear.setCursor(Qt.CursorShape.PointingHandCursor)
        gear.clicked.connect(lambda: self.stack.setCurrentIndex(1))
        hdr.addWidget(gear, 0, Qt.AlignmentFlag.AlignTop)
        lay.addLayout(hdr)

        # банер дозволу
        self.banner = QFrame()
        self.banner.setObjectName("Card")
        self.banner.setProperty("kind", "banner")
        bl = QVBoxLayout(self.banner)
        bl.setContentsMargins(14, 12, 14, 12)
        bl.setSpacing(8)
        bl.addWidget(label("Потрібен дозвіл «Запис екрана»", "cardtitle"))
        bl.addWidget(label("Без нього macOS показує програмі лише шпалери, тому сканування вимкнене. "
                           "Натисніть «Надати дозвіл», увімкніть «Препарати» у списку «Запис екрана», "
                           "потім — «Перезапустити».", "muted", wrap=True))
        brow = QHBoxLayout()
        brow.setSpacing(8)
        bb = QPushButton("Надати дозвіл")
        bb.setObjectName("Primary")
        bb.setStyleSheet("padding: 7px 16px; font-size: 13px; border-radius: 14px;")
        bb.setCursor(Qt.CursorShape.PointingHandCursor)
        bb.clicked.connect(self._fix_permission)
        br2 = QPushButton("Перезапустити")
        br2.clicked.connect(self.restart_app)
        brow.addWidget(bb)
        brow.addWidget(br2)
        brow.addStretch(1)
        bl.addLayout(brow)
        self.banner.hide()
        lay.addWidget(self.banner)

        # банер оновлення
        self.upd_box = QFrame()
        self.upd_box.setObjectName("Card")
        self.upd_box.setProperty("kind", "update")
        ul = QVBoxLayout(self.upd_box)
        ul.setContentsMargins(14, 12, 14, 12)
        ul.setSpacing(8)
        self.upd_title = label("", "cardtitle")
        ul.addWidget(self.upd_title)
        self.upd_notes = label("", "muted", wrap=True, select=True)
        ul.addWidget(self.upd_notes)
        ub = QHBoxLayout()
        ub.setSpacing(8)
        self.upd_btn = QPushButton("Оновити")
        self.upd_btn.setObjectName("Primary")
        self.upd_btn.setStyleSheet("padding: 7px 16px; font-size: 13px; border-radius: 14px;")
        self.upd_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.upd_btn.clicked.connect(self.apply_update)
        self.upd_later = QPushButton("Пізніше")
        self.upd_later.clicked.connect(self.upd_box.hide)
        ub.addWidget(self.upd_btn)
        ub.addWidget(self.upd_later)
        ub.addStretch(1)
        ul.addLayout(ub)
        self.upd_box.hide()
        lay.addWidget(self.upd_box)

        # режим
        seg = QFrame()
        seg.setObjectName("SegBox")
        sl = QHBoxLayout(seg)
        sl.setContentsMargins(3, 3, 3, 3)
        sl.setSpacing(3)
        self.seg_manual = QPushButton("Вручну")
        self.seg_auto = QPushButton("Авто")
        self.mode_group = QButtonGroup(self)
        for b in (self.seg_manual, self.seg_auto):
            b.setObjectName("Seg")
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            self.mode_group.addButton(b)
            sl.addWidget(b)
        self.seg_manual.clicked.connect(lambda: self.set_mode("manual"))
        self.seg_auto.clicked.connect(lambda: self.set_mode("auto"))
        lay.addWidget(seg)

        self.scan_btn = QPushButton("Сканувати екран")
        self.scan_btn.setObjectName("Primary")
        self.scan_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.scan_btn.clicked.connect(lambda: self.trigger(auto=False))
        self.scan_btn.setEnabled(False)
        lay.addWidget(self.scan_btn)

        st = QHBoxLayout()
        st.setSpacing(8)
        self.dot = Dot()
        st.addWidget(self.dot, 0, Qt.AlignmentFlag.AlignVCenter)
        self.status_lb = label("", "muted")
        st.addWidget(self.status_lb, 1)
        self.q_clear = QPushButton("Очистити")
        self.q_clear.setObjectName("Link")
        self.q_clear.setToolTip("Прибрати всі відповіді зі стрічки")
        self.q_clear.setCursor(Qt.CursorShape.PointingHandCursor)
        self.q_clear.clicked.connect(self._feed_clear)
        self.q_clear.hide()
        st.addWidget(self.q_clear)
        lay.addLayout(st)

        self.voice_bar = QFrame()
        self.voice_bar.setObjectName("VoiceBar")
        vb = QHBoxLayout(self.voice_bar)
        vb.setContentsMargins(12, 3, 4, 3)
        vb.setSpacing(8)
        self.v_meter = LevelMeter()
        vb.addWidget(self.v_meter, 0, Qt.AlignmentFlag.AlignVCenter)
        self.v_heard = ElidedLabel("faint")
        vb.addWidget(self.v_heard, 1)
        self.v_replay = QPushButton("Що сказали?")
        self.v_pause = QPushButton("Пауза")
        self.v_pause.setCheckable(True)
        for b in (self.v_replay, self.v_pause):
            b.setObjectName("Seg")
            b.setStyleSheet("padding: 5px 11px; font-size: 12px;")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            vb.addWidget(b)
        self.v_replay.clicked.connect(self.voice_replay)
        self.v_pause.toggled.connect(self.voice_pause)
        self.v_pause.setToolTip("Поки натиснуто, почуте не змінює відповідей на екрані й нікуди не надсилається")
        self.voice_bar.hide()
        lay.addWidget(self.voice_bar)

        self.res_stack = QStackedWidget()
        self.scroll, self.rl = self._make_results()
        self.qscroll, self.qrl = self._make_results()
        self.res_stack.addWidget(self.scroll)
        self.res_stack.addWidget(self.qscroll)
        # зміна розміру вікна — заново підбираємо шрифт відповіді, щоб вона вміщалася
        self._q_fit_timer = QTimer(self)
        self._q_fit_timer.setSingleShot(True)
        self._q_fit_timer.setInterval(60)
        self._q_fit_timer.timeout.connect(self._q_fit)
        # повернення з налаштувань на головну сторінку: розмір тексту чи обсяг відповіді могли змінитися
        self.stack.currentChanged.connect(lambda i: self._q_fit_timer.start() if i == 0 else None)
        self._q_vp = self.qscroll.viewport()
        self._q_vp.installEventFilter(self)
        self.q_sheet = AnswerSheet()
        self.q_sheet.hide()
        self.qrl.insertWidget(0, self.q_sheet)
        lay.addWidget(self.res_stack, 1)
        self._show_empty()
        self._q_empty()
        return page

    def _make_results(self):
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 2, 4, 2)
        lay.setSpacing(10)
        lay.addStretch(1)
        sc.setWidget(w)
        return sc, lay

    # ---------------------------------------------------------- налаштування
    def _build_settings(self) -> QWidget:
        page = QWidget()
        page.setObjectName("Page")
        outer = QVBoxLayout(page)
        outer.setContentsMargins(18, 16, 18, 14)
        outer.setSpacing(12)
        hdr = QHBoxLayout()
        back = QPushButton("‹")
        back.setObjectName("Icon")
        back.setStyleSheet("font-size: 20px; padding: 0 0 2px 0;")
        back.setCursor(Qt.CursorShape.PointingHandCursor)
        back.clicked.connect(lambda: self.stack.setCurrentIndex(0))
        hdr.addWidget(back)
        hdr.addWidget(label("Налаштування", "title"), 1)
        outer.addLayout(hdr)

        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(0, 0, 12, 0)
        lay.setSpacing(14)
        sc.setWidget(body)
        outer.addWidget(sc, 1)

        def group(title: str):
            lay.addWidget(label(title.upper(), "caps"))
            g = QFrame()
            g.setObjectName("Group")
            gl = QVBoxLayout(g)
            gl.setContentsMargins(14, 10, 14, 10)
            gl.setSpacing(10)
            lay.addWidget(g)
            return gl

        def row(gl, text: str, w: QWidget, hint: str = ""):
            r = QHBoxLayout()
            col = QVBoxLayout()
            col.setSpacing(1)
            col.addWidget(label(text))
            if hint:
                col.addWidget(label(hint, "faint", wrap=True))
            r.addLayout(col, 1)
            r.addWidget(w, 0, Qt.AlignmentFlag.AlignVCenter)
            if gl.count():
                gl.addWidget(sep())
            gl.addLayout(r)

        # --- захоплення
        g = group("Захоплення")
        self.hk_btn = HotkeyButton(self.s["hotkey"])
        self.hk_btn.changed.connect(self.on_hotkey_changed)
        self.hk_btn.recording_changed.connect(lambda rec: self.hotkey.unregister() if rec else self.apply_hotkey())
        row(g, "Гаряча клавіша", self.hk_btn, "Працює з будь-якої програми")
        self.interval = QSpinBox()
        self.interval.setRange(1, 3600)
        self.interval.setSuffix(" с")
        self.interval.setValue(int(self.s["interval"]))
        self.interval.setFixedWidth(90)
        self.interval.valueChanged.connect(self.on_interval)
        row(g, "Інтервал авто-режиму", self.interval,
            "Як часто робити знімок. Змінився хоч один піксель — екран сканується")
        self.screen_cb = QComboBox()
        self._fill_screens()
        self.screen_cb.currentIndexChanged.connect(self.on_screen)
        row(g, "Екран", self.screen_cb)
        self.quality_cb = QComboBox()
        self.quality_cb.addItem("Висока", "high")
        self.quality_cb.addItem("Швидка", "fast")
        self.quality_cb.setCurrentIndex(0 if self.s["quality"] == "high" else 1)
        self.quality_cb.currentIndexChanged.connect(lambda _i: self._set("quality", self.quality_cb.currentData()))
        row(g, "Точність", self.quality_cb, "Висока краще бачить дрібні зображення")
        self.ontop = Toggle(bool(self.s["on_top"]))
        self.ontop.toggled.connect(lambda v: (self._set("on_top", v), self.apply_on_top()))
        row(g, "Поверх усіх вікон", self.ontop)

        # --- вигляд
        g = group("Вигляд")
        self.bg_cb = QComboBox()
        for key, (name, *_rest) in glass.PRESETS.items():
            self.bg_cb.addItem(name, key)
        self.bg_cb.addItem("Свій колір…", "custom")
        self.bg_cb.setCurrentIndex(max(0, self.bg_cb.findData(self.s["bg_preset"])))
        self.bg_cb.setFixedWidth(190)
        self.bg_cb.activated.connect(self.on_bg_preset)
        row(g, "Колір фону", self.bg_cb)
        self.pat_cb = QComboBox()
        for key, name in glass.PATTERNS:
            self.pat_cb.addItem(name, key)
        self.pat_cb.setCurrentIndex(max(0, self.pat_cb.findData(self.s["bg_pattern"])))
        self.pat_cb.setFixedWidth(190)
        self.pat_cb.currentIndexChanged.connect(
            lambda _i: (self._set("bg_pattern", self.pat_cb.currentData()), self._bg_changed()))
        row(g, "Візерунок", self.pat_cb)
        trow = QHBoxLayout()
        trow.setSpacing(10)
        self.tr_sl = QSlider(Qt.Orientation.Horizontal)
        self.tr_sl.setRange(0, 100)
        self.tr_sl.setSingleStep(5)
        self.tr_sl.setPageStep(10)
        self.tr_sl.setValue(int(self.s["bg_transparency"]))
        self.tr_sl.setFixedWidth(140)
        self.tr_val = label(f'{int(self.s["bg_transparency"])}%', "muted")
        self.tr_val.setFixedWidth(40)
        self.tr_sl.valueChanged.connect(self.on_transparency)
        trow.addWidget(self.tr_sl)
        trow.addWidget(self.tr_val)
        tw = QWidget()
        tw.setLayout(trow)
        trow.setContentsMargins(0, 0, 0, 0)
        row(g, "Прозорість фону", tw, "Більше 0% — справжнє розмиття того, що під вікном, як у системному склі"
            if glass.backdrop_supported() else "Розмиття під вікном у цій системі недоступне")
        self.tr_note = QWidget()
        nl = QHBoxLayout(self.tr_note)
        nl.setContentsMargins(0, 0, 0, 0)
        nl.addWidget(label("Щоб увімкнути або вимкнути прозорість, перезапустіть програму", "faint", wrap=True), 1)
        rb = QPushButton("Перезапустити")
        rb.clicked.connect(self.restart_app)
        nl.addWidget(rb)
        self.tr_note.hide()
        g.addWidget(self.tr_note)

        # --- ШІ
        g = group("Здогадка ШІ (якщо немає в базі)")
        self.ai_tg = Toggle(bool(self.s["ai_enabled"]))
        self.ai_tg.toggled.connect(lambda v: self._set("ai_enabled", v))
        row(g, "Увімкнено", self.ai_tg, "Знімок надсилається в Claude API")
        self.ai_auto_tg = Toggle(bool(self.s["ai_in_auto"]))
        self.ai_auto_tg.toggled.connect(lambda v: self._set("ai_in_auto", v))
        row(g, "В авто-режимі", self.ai_auto_tg, "Лише для нового екрана; повтори — з кешу, без оплати")
        key = QLineEdit(self.s["api_key"])
        key.setEchoMode(QLineEdit.EchoMode.Password)
        key.setPlaceholderText("sk-ant-…")
        key.setFixedWidth(190)
        key.editingFinished.connect(lambda: self._set("api_key", key.text().strip()))
        row(g, "API-ключ Anthropic", key, "console.anthropic.com → API Keys")
        self.model_cb = QComboBox()
        self.model_cb.setEditable(True)
        for mid, desc in MODELS:
            self.model_cb.addItem(mid)
            self.model_cb.setItemData(self.model_cb.count() - 1, desc, Qt.ItemDataRole.ToolTipRole)
        self.model_cb.setCurrentText(self.s["model"])
        self.model_cb.setFixedWidth(190)
        self.model_cb.currentTextChanged.connect(lambda t: self._set("model", t.strip()))
        self.deep_tg = Toggle(bool(self.s["ai_deep"]))
        self.deep_tg.toggled.connect(lambda v: self._set("ai_deep", v))
        row(g, "Ретельний аналіз", self.deep_tg, "ШІ спершу «думає» покроково — точніше, але на 3–8 с довше")
        row(g, "Модель", self.model_cb, "Opus — найточніша, Sonnet — баланс, Haiku — дешева, але слабша в гістології")
        self.idle_cb = QComboBox()
        for mins, txt in ((5, "5 хв"), (10, "10 хв"), (30, "30 хв"), (0, "Ніколи")):
            self.idle_cb.addItem(txt, mins)
        self.idle_cb.setCurrentIndex(max(0, self.idle_cb.findData(int(self.s["idle_pause_min"]))))
        self.idle_cb.setFixedWidth(110)
        self.idle_cb.currentIndexChanged.connect(lambda _i: self._set("idle_pause_min", int(self.idle_cb.currentData())))
        row(g, "Пауза при бездіяльності", self.idle_cb, "Якщо ви нічого не натискаєте — ШІ в авто не питається")
        self.usage_lb = label("За цей запуск: 0 запитів", "faint", wrap=True)
        g.addWidget(sep())
        g.addWidget(self.usage_lb)

        # --- питання
        g = group("Питання")
        self.q_info = label("Перевірка розпізнавання тексту…", "muted", wrap=True)
        g.addWidget(self.q_info)
        g.addWidget(label("Питання з бази відповідаються миттєво й безкоштовно. На інші питання відповідає "
                          "ШІ (ключ і модель — у розділі вище). Якщо вбудоване розпізнавання не впізнало "
                          "питання, ШІ читає його зі знімка екрана.", "faint", wrap=True))
        self.q_detail_cb = QComboBox()
        for name, val in (("Середній", "m"), ("Короткий", "s"), ("Повний", "a")):
            self.q_detail_cb.addItem(name, val)
        self.q_detail_cb.setCurrentIndex(max(0, self.q_detail_cb.findData(self.s["q_detail"])))
        self.q_detail_cb.setFixedWidth(120)
        self.q_detail_cb.currentIndexChanged.connect(
            lambda _i: (self._set("q_detail", self.q_detail_cb.currentData()), self._q_rerender()))
        row(g, "Обсяг відповіді", self.q_detail_cb,
            "Середній — суть у кількох реченнях, усі підпитання видно одразу")
        self.q_limit_sp = QSpinBox()
        self.q_limit_sp.setRange(0, 120)
        self.q_limit_sp.setSuffix(" с")
        self.q_limit_sp.setSpecialValueText("Без ліміту")
        self.q_limit_sp.setValue(int(self.s["q_ai_limit"]))
        self.q_limit_sp.setFixedWidth(120)
        self.q_limit_sp.valueChanged.connect(lambda v: self._set("q_ai_limit", int(v)))
        row(g, "Скільки чекати на ШІ", self.q_limit_sp,
            "Лише для питань, яких немає в базі. 0 — без ліміту")
        self.q_feed_tg = Toggle(bool(self.s["q_feed"]))
        self.q_feed_tg.toggled.connect(self._feed_toggle)
        row(g, "Стрічка відповідей", self.q_feed_tg,
            "Нова відповідь з'являється зверху, а попередні не зникають — зсуваються вниз")
        self.q_px_cb = QComboBox()
        for px in range(11, 21):
            self.q_px_cb.addItem(f"{px} px", px)
        self.q_px_cb.setCurrentIndex(max(0, self.q_px_cb.findData(int(self.s["q_font_px"]))))
        self.q_px_cb.setFixedWidth(90)
        self.q_px_cb.currentIndexChanged.connect(
            lambda _i: (self._set("q_font_px", int(self.q_px_cb.currentData())), self._q_fit_reset()))
        row(g, "Розмір тексту відповіді", self.q_px_cb, "Звичайний розмір тексту відповідей")
        self.q_fit_tg = Toggle(bool(self.s["q_fit"]))
        self.q_fit_tg.toggled.connect(lambda v: (self._set("q_fit", v), self._q_fit_reset(),
                                                 self.q_min_cb.setEnabled(v)))
        row(g, "Зменшувати, щоб вміститися", self.q_fit_tg,
            "Довга відповідь показується трохи дрібніше, щоб уся була видна")
        self.q_min_cb = QComboBox()
        for px in range(9, 17):
            self.q_min_cb.addItem(f"{px} px", px)
        self.q_min_cb.setCurrentIndex(max(0, self.q_min_cb.findData(int(self.s["q_min_px"]))))
        self.q_min_cb.setFixedWidth(90)
        self.q_min_cb.setEnabled(bool(self.s["q_fit"]))
        self.q_min_cb.currentIndexChanged.connect(
            lambda _i: (self._set("q_min_px", int(self.q_min_cb.currentData())), self._q_fit_reset()))
        row(g, "Не дрібніше ніж", self.q_min_cb,
            "Не вміщається й так — повторне натискання кнопки чи гарячої клавіші показує наступну частину")
        g.addWidget(sep())
        self.q_install = QPushButton("Встановити розпізнавання кирилиці…")
        self.q_install.clicked.connect(self._q_install)
        self.q_install.hide()
        g.addWidget(self.q_install)
        self.q_check_btn = QPushButton("Перевірити розпізнавання")
        self.q_check_btn.clicked.connect(self._q_check)
        g.addWidget(self.q_check_btn)
        self.q_check_lb = label("", "faint", wrap=True, select=True)
        self.q_check_lb.hide()
        g.addWidget(self.q_check_lb)
        self.q_diag_btn = QPushButton("Показати діагностику останнього сканування")
        self.q_diag_btn.clicked.connect(self._q_diag)
        g.addWidget(self.q_diag_btn)

        self._build_voice_settings(group("Голос"), row)

        # --- база
        g = group("База препаратів")
        self.db_info = label("", "muted", wrap=True)
        g.addWidget(self.db_info)
        b1 = QPushButton("Імпортувати DOCX…")
        b1.clicked.connect(self.import_docx)
        b2 = QPushButton("Вбудована база")
        b2.clicked.connect(self.reset_db)
        b3 = QPushButton("Папка даних")
        b3.clicked.connect(lambda: _open_path(user_dir()))
        from PySide6.QtWidgets import QGridLayout
        br = QGridLayout()
        br.setHorizontalSpacing(8)
        br.setVerticalSpacing(8)
        br.addWidget(b1, 0, 0)
        br.addWidget(b2, 0, 1)
        br.addWidget(b3, 1, 0, 1, 2)
        g.addWidget(sep())
        g.addLayout(br)

        # --- оновлення
        g = group("Оновлення")
        self.upd_auto = Toggle(bool(self.s["check_updates"]))
        self.upd_auto.toggled.connect(lambda v: self._set("check_updates", v))
        row(g, "Перевіряти при запуску", self.upd_auto, f"Версія {updater.current_version()} · {updater.mode_text()}")
        self.upd_check_btn = QPushButton("Перевірити зараз")
        self.upd_check_btn.clicked.connect(lambda: self.check_updates(manual=True))
        self.upd_state = label("", "faint", wrap=True)
        r = QHBoxLayout()
        r.addWidget(self.upd_state, 1)
        r.addWidget(self.upd_check_btn)
        g.addWidget(sep())
        g.addLayout(r)

        # --- дозволи
        if IS_MAC:
            g = group("Дозволи macOS")
            pb = QPushButton("Запис екрана…")
            pb.clicked.connect(self._fix_permission)
            row(g, "Запис екрана", pb, "Потрібен для знімків. Після надання — перезапуск програми")
        lay.addStretch(1)
        lay.addWidget(label("Ознаки препаратів у базі складено за класичними морфологічними "
                            "критеріями. Здогадка ШІ може помилятися — звіряйте.", "faint", wrap=True))
        return page

    # ---------------------------------------------------------- допоміжне
    def _q_install_btn_update(self) -> None:
        from . import ocr
        st = ocr.status()
        self.q_install.setVisible(IS_WIN and not st.get("cyrillic"))

    def _build_voice_settings(self, g, row) -> None:
        def combo(items, key: str, width: int, after=None) -> QComboBox:
            cb = QComboBox()
            for name, val in items:
                cb.addItem(name, val)
            cb.setCurrentIndex(max(0, cb.findData(self.s[key])))
            cb.setFixedWidth(width)
            cb.currentIndexChanged.connect(lambda _i: (self._set(key, cb.currentData()), after and after(),
                                                       self._voice_timer.start()))
            return cb

        self.v_on = Toggle(bool(self.s["voice_on"]))
        self.v_on.toggled.connect(self._on_voice_toggle)
        row(g, "Слухати питання", self.v_on,
            "Програма чує питання, знаходить його в базі й показує відповідь. Працює на вкладці «Питання»")
        self.v_box = QWidget()
        bl = QVBoxLayout(self.v_box)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(10)
        g.addWidget(self.v_box)
        self.v_src = combo((("Мікрофон", "mic"), ("Звук комп'ютера", "sys"), ("Обидва", "both")), "voice_source", 160,
                           self._voice_rows)
        row(bl, "Що слухати", self.v_src,
            "Викладач у кімнаті або з колонок — мікрофон. Викладач у Zoom, а ви в навушниках — звук комп'ютера: "
            "тоді ваш власний голос відповідей не перемикає")
        self.v_dev = QComboBox()
        self.v_dev.addItem("Системний", "")
        if self.s["voice_device"]:
            self.v_dev.addItem(self.s["voice_device"], self.s["voice_device"])
            self.v_dev.setCurrentIndex(1)
        self.v_dev.setFixedWidth(160)
        self.v_dev.currentIndexChanged.connect(lambda _i: (self._set("voice_device", self.v_dev.currentData() or ""),
                                                           self._voice_timer.start()))
        row(bl, "Мікрофон", self.v_dev)
        self.v_via = combo((("Сервер сайту", "site"), ("Мій ключ OpenAI", "openai")), "voice_via", 160,
                           self._voice_rows)
        row(bl, "Розпізнавання мови", self.v_via,
            "Фрази (не тиша) надсилаються на розпізнавання в OpenAI — через сервер сайту «Препарати» або напряму")

        def secret(key: str, ph: str) -> QLineEdit:
            e = QLineEdit(self.s[key])
            e.setEchoMode(QLineEdit.EchoMode.Password)
            e.setPlaceholderText(ph)
            e.setFixedWidth(160)
            e.editingFinished.connect(lambda: e.text().strip() != self.s[key]
                                      and (self._set(key, e.text().strip()), self._voice_timer.start()))
            return e

        self.v_pw = secret("voice_pw", "пароль")
        self.v_pw_row = QWidget()
        pl = QVBoxLayout(self.v_pw_row)
        pl.setContentsMargins(0, 0, 0, 0)
        row(pl, "Пароль сайту", self.v_pw, "Той самий, яким відкривається сайт")
        bl.addWidget(self.v_pw_row)
        self.v_key = secret("voice_key", "sk-…")
        self.v_key_row = QWidget()
        kl = QVBoxLayout(self.v_key_row)
        kl.setContentsMargins(0, 0, 0, 0)
        row(kl, "API-ключ OpenAI", self.v_key, "platform.openai.com → API keys")
        bl.addWidget(self.v_key_row)
        self.v_auto = Toggle(bool(self.s["voice_auto"]))
        self.v_auto.toggled.connect(lambda v: (self._set("voice_auto", v), self._voice_rows(), self._voice_timer.start()))
        row(bl, "Автопідказки", self.v_auto,
            "Відповідь з'являється сама, щойно прозвучало питання. Вимкнено — лише за кнопкою «Що сказали?»")
        self.v_sens = combo((("Максимальна", "max"), ("Висока", "high"), ("Середня", "mid"), ("Низька", "low")),
                            "voice_sens", 160)
        row(bl, "Чутливість", self.v_sens, "Тихо або здалеку — максимальна; шумно — нижча")
        self.v_win = QSpinBox()
        self.v_win.setRange(3, 12)
        self.v_win.setSuffix(" с")
        self.v_win.setValue(int(self.s["voice_win"]))
        self.v_win.setFixedWidth(90)
        self.v_win.valueChanged.connect(lambda v: (self._set("voice_win", int(v)), self._voice_timer.start()))
        row(bl, "«Що сказали?» — скільки назад", self.v_win,
            "Знаходить питання в щойно сказаному. Якщо в базі його немає — відповідає ШІ")
        self.v_hk = HotkeyButton(self.s["voice_hotkey"])
        self.v_hk.changed.connect(lambda hk: (self._set("voice_hotkey", hk), self._voice_key_apply()))
        self.v_hk.recording_changed.connect(
            lambda rec: (self.hotkey.unregister(), self.voice_hotkey.unregister()) if rec
            else (self.apply_hotkey(), self._voice_key_apply()))
        row(bl, "Клавіша «Що сказали?»", self.v_hk)
        self.v_test = QPushButton("Перевірити: скажіть щось протягом 4 с")
        self.v_test.clicked.connect(self._voice_test)
        bl.addWidget(self.v_test)
        self.v_test_lb = label("", "faint", wrap=True, select=True)
        self.v_test_lb.hide()
        bl.addWidget(self.v_test_lb)
        self.v_usage = label("За цей запуск: 0 хв", "faint")
        bl.addWidget(self.v_usage)
        self._voice_rows()

    def _voice_rows(self) -> None:
        self.v_box.setVisible(bool(self.s["voice_on"]))
        self.v_pw_row.setVisible(self.s["voice_via"] != "openai")
        self.v_key_row.setVisible(self.s["voice_via"] == "openai")
        self.v_dev.setEnabled(self.s["voice_source"] != "sys")
        self.v_sens.setEnabled(True)

    def _on_voice_toggle(self, v: bool) -> None:
        self._set("voice_on", v)
        self._voice_rows()
        if v:
            self._mics_refresh()
        self._voice_timer.start()

    def _mics_refresh(self) -> None:
        def run() -> None:
            try:
                self.mics_found.emit(list_mics())
            except Exception:
                self.mics_found.emit([])

        threading.Thread(target=run, daemon=True, name="mics").start()

    def _on_mics(self, names: List[str]) -> None:
        cur = self.s["voice_device"]
        self.v_dev.blockSignals(True)
        self.v_dev.clear()
        self.v_dev.addItem("Системний", "")
        for n in dict.fromkeys(names + ([cur] if cur else [])):
            self.v_dev.addItem(n, n)
        self.v_dev.setCurrentIndex(max(0, self.v_dev.findData(cur)))
        self.v_dev.blockSignals(False)

    def _voice_cfg(self) -> Dict:
        return {"source": self.s["voice_source"], "device": self.s["voice_device"], "via": self.s["voice_via"],
                "url": self.s["voice_url"] or SITE_URL, "password": self.s["voice_pw"], "key": self.s["voice_key"],
                "auto": self.s["voice_auto"], "sens": self.s["voice_sens"], "window": self.s["voice_win"]}

    def _voice_test(self) -> None:
        self.v_pw.clearFocus()
        self.v_key.clearFocus()
        self.v_test.setEnabled(False)
        self.v_test_lb.setText("Слухаю… скажіть, наприклад: «Розкажіть про класифікацію гіпоксії»")
        self.v_test_lb.show()
        self.voice.test(self._voice_cfg())

    def on_voice_tested(self, ok: bool, text: str) -> None:
        self.v_test.setEnabled(True)
        self.v_test_lb.setText(("✓ " if ok else "✕ ") + text)
        self.v_test_lb.show()
        self._voice_timer.start()

    def on_voice_usage(self, minutes: float, usd: float) -> None:
        self.v_usage.setText(f"За цей запуск: {minutes:.1f} хв мовлення · ≈ ${usd:.3f}")

    def _q_rerender(self) -> None:
        if self.q_feed:
            for f in self.q_feed:
                f["sheet"].set_blocks(self._q_blocks(f["items"]))
            self._q_fit()
        elif self.q_shown:
            self._q_sig = ""
            self._q_render()

    def _q_fit_reset(self) -> None:
        for sh in [self.q_sheet] + [f["sheet"] for f in self.q_feed]:
            sh._state = None
        self._q_fit()

    def _q_diag(self) -> None:
        p = os.path.join(user_dir(), "last_scan.txt")
        if not os.path.exists(p):
            QMessageBox.information(self, "Діагностика", "Ще не було жодного сканування на вкладці «Питання».")
            return
        _open_path(p)

    def _q_check(self) -> None:
        self.q_check_btn.setEnabled(False)
        self.q_check_lb.setText("Перевіряю…")
        self.q_check_lb.show()
        self.req_qcheck.emit()

    def on_q_check(self, ok: bool, text: str) -> None:
        self.q_check_btn.setEnabled(True)
        self.q_check_lb.setText(("✓ " if ok else "✗ ") + text)
        self.q_check_lb.setStyleSheet(f"color: {GREEN if ok else AMBER};")
        self.q_check_lb.show()

    def _q_install(self) -> None:
        from . import ocr
        try:
            msg = ocr.install_cyrillic_windows()
        except Exception as e:
            msg = f"Не вдалося запустити встановлення: {e}"
        QMessageBox.information(self, "Розпізнавання тексту", msg)

    def _set(self, k: str, v) -> None:
        self.s[k] = v

    def _fill_screens(self) -> None:
        self.screen_cb.blockSignals(True)
        self.screen_cb.clear()
        self.screen_cb.addItem("Під курсором", "cursor")
        if IS_WIN:
            sizes = [(w, h) for (_x, _y, w, h) in platform_win.monitors()]
        else:
            sizes = [(scr.geometry().width(), scr.geometry().height()) for scr in QGuiApplication.screens()]
        for i, (w, h) in enumerate(sizes, 1):
            self.screen_cb.addItem(f"Екран {i} · {w}×{h}", str(i))
        if len(sizes) > 1:
            self.screen_cb.addItem("Усі екрани", "all")
        idx = self.screen_cb.findData(str(self.s["screen"]))
        self.screen_cb.setCurrentIndex(max(0, idx))
        self.screen_cb.blockSignals(False)

    def on_bg_preset(self, _i: int) -> None:
        key = self.bg_cb.currentData()
        if key == "custom":
            c = QColorDialog.getColor(QColor(self.s["bg_custom"]), self, "Колір фону")
            if not c.isValid():
                self.bg_cb.setCurrentIndex(max(0, self.bg_cb.findData(self.s["bg_preset"])))
                return
            self._set("bg_custom", c.name())
        self._set("bg_preset", key)
        self._bg_changed()

    def on_transparency(self, v: int) -> None:
        self._set("bg_transparency", int(v))
        self.tr_val.setText(f"{int(v)}%")
        self.tr_note.setVisible((int(v) > 0) != self._translucent)
        self.update()

    def on_screen(self, _i: int) -> None:
        self._set("screen", self.screen_cb.currentData())

    def on_interval(self, v: int) -> None:
        self._set("interval", int(v))
        if self.s["mode"] == "auto":
            self.timer.start(int(v) * 1000)
        self._update_mode_text()

    def _ask_permission(self) -> None:
        capture.request_screen_permission()
        capture.open_privacy_settings()

    def _fix_permission(self) -> None:
        """Скидає старий (зламаний) запис дозволу і просить заново — лікує ситуацію,
        коли перемикач у налаштуваннях увімкнений, але дозволу фактично немає."""
        capture.reset_screen_permission()
        capture.request_screen_permission()
        QTimer.singleShot(400, capture.open_privacy_settings)
        self.set_status("Увімкніть «Препарати» у списку і натисніть «Перезапустити»", "warn")

    def restart_app(self) -> None:
        self._shutdown()
        if IS_WIN and getattr(sys, "frozen", False):
            subprocess.Popen([sys.executable], creationflags=0x00000008 | 0x00000200, close_fds=True)
            QApplication.quit()
            return
        app = updater.app_bundle_path()
        if app:
            subprocess.Popen(["/bin/sh", "-c", f'sleep 1; /usr/bin/open -n "{app}"'],
                             start_new_session=True)
            QApplication.quit()
        else:
            updater.restart_source()

    def capture_rect(self):
        if IS_WIN:
            return self._capture_rect_win()
        screens = QGuiApplication.screens()
        sel = str(self.s["screen"])
        if sel == "all" and screens:
            r = screens[0].geometry()
            for scr in screens[1:]:
                r = r.united(scr.geometry())
        elif sel.isdigit() and 1 <= int(sel) <= len(screens):
            r = screens[int(sel) - 1].geometry()
        else:
            scr = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
            r = scr.geometry()
        return (r.x(), r.y(), r.width(), r.height())

    def _capture_rect_win(self):
        sel = str(self.s["screen"])
        mons = platform_win.monitors()
        r = None
        if sel == "all":
            r = platform_win.all_monitors()
        elif sel.isdigit() and 1 <= int(sel) <= len(mons):
            r = mons[int(sel) - 1]
        if r is None:
            r = platform_win.cursor_monitor() or (mons[0] if mons else (0, 0, 1920, 1080))
        return r

    def own_window_masks(self):
        if not self.isVisible() or self.isMinimized():
            return []
        if IS_WIN:
            r = platform_win.window_rect(int(self.winId()))
            return [r] if r else []
        g = self.frameGeometry()
        return [(g.x(), g.y(), g.width(), g.height())]

    # ---------------------------------------------------------- режими / клавіші
    def set_mode(self, mode: str) -> None:
        self._set("mode", mode)
        self.apply_mode()

    def apply_mode(self) -> None:
        auto = self.s["mode"] == "auto"
        self.seg_auto.setChecked(auto)
        self.seg_manual.setChecked(not auto)
        if auto:
            self.timer.start(int(self.s["interval"]) * 1000)
            if self.ready:
                self.trigger(auto=True)
        else:
            self.timer.stop()
        self._update_mode_text()

    def _update_mode_text(self) -> None:
        self.seg_auto.setText(f'Авто · {self.s["interval"]} с')
        hk = hotkey_text(self.s["hotkey"])
        self.scan_btn.setText(f"Сканувати екран     {hk}")

    def apply_hotkey(self) -> None:
        ok = self.hotkey.register(self.s["hotkey"])
        if self._local_shortcut is None:
            self._local_shortcut = QShortcut(QKeySequence("Ctrl+Return"), self)
            self._local_shortcut.activated.connect(lambda: self.trigger(auto=False))
        if self.hotkey.available and not ok:
            self.set_status("Ця комбінація зайнята або недоступна — оберіть іншу", "warn")

    def on_hotkey_changed(self, hk: Dict) -> None:
        self._set("hotkey", hk)
        self.apply_hotkey()
        self._update_mode_text()

    def apply_on_top(self, first: bool = False) -> None:
        on = bool(self.s["on_top"])
        if first:
            self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, on)
            return
        vis = self.isVisible()
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, on)
        if vis:
            self.show()
            if self._translucent:
                QTimer.singleShot(150, self._apply_backdrop)

    # ---------------------------------------------------------- фон
    def _apply_backdrop(self) -> None:
        if not self._translucent or not self.isVisible():
            return
        glass.mark_backdrop(True)            # якщо програма впаде тут — наступний запуск вимкне прозорість
        self._blur_ok = glass.apply_backdrop(self)
        QTimer.singleShot(4000, lambda: glass.mark_backdrop(False))
        self.update()

    def _bg_opacity(self) -> float:
        if not self._translucent:
            return 1.0
        o = 1.0 - int(self.s["bg_transparency"]) / 100.0
        if not self._blur_ok:
            o = max(o, 0.88)                 # без розмиття повна прозорість зробила б текст нечитабельним
        return o

    def _bg_changed(self) -> None:
        self._bg_key = None
        self.update()

    # ---------------------------------------------------------- база
    def load_db(self) -> None:
        self.ready_tabs["preps"] = False
        self.scan_btn.setEnabled(self.ready)
        folder = active_db_dir()
        try:
            self.db = Database(folder)
        except Exception as e:
            self.set_status(f"Не вдалося відкрити базу: {e}", "error")
            return
        self._load(folder)

    def on_indexed(self, n_img: int, n_entries: int) -> None:
        self.ready_tabs["preps"] = True
        self.scan_btn.setEnabled(self.ready)
        src = "імпортована" if active_db_dir() != bundled_data_dir() else "вбудована"
        self._set_sub("preps", f"{n_entries} препаратів · {n_img} зображень")
        self.db_info.setText(f"{src.capitalize()} база: {n_entries} препаратів, {n_img} зображень.")
        self.set_status(f"Готово · {hotkey_text(self.s['hotkey'])} — сканувати", "ok", tab="preps")
        if self._bg_note:
            self.set_status(self._bg_note, "warn", tab="preps")
            self._bg_note = ""
        if self.s["mode"] == "auto" and self.tab == "preps":
            self.trigger(auto=True)

    # ---------------------------------------------------------- вкладки
    def set_tab(self, key: str) -> None:
        self.tab = key
        if self.s["tab"] != key:
            self.s["tab"] = key
        self.tab_btns[key].setChecked(True)
        self.res_stack.setCurrentIndex(0 if key == "preps" else 1)
        if key == "questions" and hasattr(self, "_q_fit_timer"):
            self._q_fit_timer.start()
        self.sub.setText(self._sub[key])
        t, lv = self._status[key]
        self.status_lb.setText(t)
        self.dot.set_level(lv)
        self.scan_btn.setEnabled(self.ready)
        self._voice_bar_update()
        self._voice_timer.start()
        if self.s["mode"] == "auto" and self.ready and not self.busy:
            self.trigger(auto=True)

    def _set_sub(self, tab: str, text: str) -> None:
        self._sub[tab] = text
        if self.tab == tab:
            self.sub.setText(text)

    def on_q_ready(self, n_q: int, n_sub: int, ocr_text: str) -> None:
        self.q_bank = self.engine.bank
        if hasattr(self, "q_info"):
            self.q_info.setText(ocr_text)
            self._q_install_btn_update()
        if not n_q:
            self._set_sub("questions", ocr_text)
            self.set_status(ocr_text, "error", tab="questions")
            return
        self.ready_tabs["questions"] = True
        self.voice.set_index(load_index(self.q_bank, bundled_data_dir()))
        self._voice_timer.start()
        if self.s["voice_on"]:
            self._mics_refresh()
        self._set_sub("questions", f"{n_q} питань · {n_sub} підпитань")
        self.set_status(f"Готово · {hotkey_text(self.s['hotkey'])} — сканувати", "ok", tab="questions")
        from . import ocr
        if not ocr.usable():
            self.set_status("Немає розпізнавання кирилиці — див. Налаштування → Питання" if IS_WIN else
                            "Текст з екрана не читається — питання читатиме ШІ зі знімка", "warn", tab="questions")
        if self.tab == "questions":
            self.scan_btn.setEnabled(True)
            if self.s["mode"] == "auto":
                self.trigger(auto=True)

    def import_docx(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Оберіть DOCX з препаратами", os.path.expanduser("~"),
                                              "Word (*.docx)")
        if not path:
            return
        try:
            self.set_status("Імпорт DOCX…", "busy")
            QApplication.processEvents()
            n = parse_docx(path, user_db_dir(), old=self.db)
        except Exception as e:
            QMessageBox.warning(self, "Імпорт", f"Не вдалося імпортувати:\n{e}")
            self.set_status("Імпорт не вдався", "error")
            return
        self.set_status(f"Імпортовано {n} препаратів", "ok")
        self.load_db()

    def reset_db(self) -> None:
        import shutil
        if os.path.exists(user_db_dir()):
            shutil.rmtree(user_db_dir(), ignore_errors=True)
        self.load_db()

    # ---------------------------------------------------------- оновлення
    def check_updates(self, manual: bool) -> None:
        if updater.mode() == "none":
            if manual:
                self.upd_state.setText("Джерело оновлень не налаштоване (див. README → Оновлення).")
            return
        if manual:
            self.upd_state.setText("Перевіряю…")
            self.upd_check_btn.setEnabled(False)

        def work():
            try:
                self.upd_found.emit(updater.check(), manual)
            except Exception as e:
                self.upd_error.emit(str(e), manual)

        threading.Thread(target=work, daemon=True).start()

    def on_update_found(self, info, manual: bool) -> None:
        self.upd_check_btn.setEnabled(True)
        if info is None:
            if manual:
                self.upd_state.setText(f"У вас остання версія ({updater.current_version()}).")
            return
        self.update_info = info
        self.upd_state.setText(f"Доступна версія {info.version}.")
        self.upd_title.setText(f"Доступна версія {info.version}")
        notes = info.notes or ""
        if info.mode == "git" and info.behind:
            notes = (notes + "\n" if notes else "") + f"Нових змін: {info.behind}"
        self.upd_notes.setText(notes)
        self.upd_notes.setVisible(bool(notes))
        self.upd_btn.setEnabled(True)
        self.upd_btn.setText("Оновити")
        self.upd_later.setEnabled(True)
        self.upd_box.show()
        if manual:
            self.stack.setCurrentIndex(0)

    def on_update_error(self, msg: str, manual: bool) -> None:
        self.upd_check_btn.setEnabled(True)
        if manual:
            self.upd_state.setText(msg)
        elif self.update_info is not None:
            self.upd_notes.setText(msg)
            self.upd_notes.show()
            self.upd_btn.setEnabled(True)
            self.upd_btn.setText("Спробувати ще")
            self.upd_later.setEnabled(True)
            self.set_status("Оновлення не вдалося", "error")

    def apply_update(self) -> None:
        info = self.update_info
        if info is None:
            return
        if info.mode == "app":
            ok, why = updater.can_self_update()
            if not ok:
                QMessageBox.information(self, "Оновлення", why + "\n\nМожна завантажити нову версію вручну "
                                        "зі сторінки релізів на GitHub.")
                QDesktopServices.openUrl(QUrl(f"https://github.com/{updater.repo()}/releases/latest"))
                return
        self.upd_btn.setEnabled(False)
        self.upd_later.setEnabled(False)
        self.upd_btn.setText("Оновлюю…")
        self.set_status("Завантаження оновлення…", "busy")

        def work():
            try:
                if info.mode == "app":
                    dmg = updater.download(info, lambda d, t: self.upd_progress.emit(d, t))
                    self.upd_progress.emit(-1, 0)
                    updater.install_app(dmg)
                else:
                    updater.install_git(info)
                self.upd_done.emit(info.mode)
            except Exception as e:
                self.upd_error.emit(str(e), False)

        threading.Thread(target=work, daemon=True).start()

    def on_update_progress(self, done: int, total: int) -> None:
        if done < 0:
            self.set_status("Встановлення оновлення…", "busy")
        elif total:
            self.set_status(f"Завантаження оновлення… {int(100 * done / total)}%", "busy")
        else:
            self.set_status(f"Завантаження оновлення… {done // (1 << 20)} МБ", "busy")

    def on_update_done(self, mode: str) -> None:
        self.set_status("Встановлення оновлення — програма відкриється сама…" if IS_WIN else "Перезапуск…",
                        "busy")
        self._shutdown()
        if mode == "git":
            updater.restart_source()
        QApplication.quit()

    # ---------------------------------------------------------- сканування
    def trigger(self, auto: bool) -> None:
        if not self.ready:
            return
        if self.busy:
            if not auto:
                self._pending_manual = True     # натиснули під час сканування — виконаємо одразу після
            return
        if self.hk_btn.recording:
            return
        if not capture.has_screen_permission():
            self.banner.show()
            if not auto:
                self.set_status("Немає дозволу «Запис екрана» — див. банер вище", "error")
            return
        self.busy = True
        if not auto:
            self.set_status("Сканування…", "busy")
        if self.tab == "questions":
            self._scan_tab = "questions"
            self.req_qscan.emit({"rect": self.capture_rect(), "masks": self.own_window_masks(), "auto": auto,
                                 "capture": self.s["capture"], "ai_enabled": self.s["ai_enabled"],
                                 "ai_in_auto": self.s["ai_in_auto"], "api_key": self.s["api_key"],
                                 "model": self.s["model"], "idle_pause_min": self.s["idle_pause_min"],
                                 "interval": self.s["interval"],
                                 "page_if_same": bool(not auto and self.q_shown and self.q_wait_frame is None
                                                      and self._q_pages() > 1)})
            return
        self._scan_tab = "preps"
        job = {"rect": self.capture_rect(), "masks": self.own_window_masks(), "auto": auto,
               "quality": self.s["quality"], "min_inliers": self.s["min_inliers"],
               "capture": self.s["capture"], "ai_enabled": self.s["ai_enabled"],
               "ai_in_auto": self.s["ai_in_auto"], "api_key": self.s["api_key"],
               "model": self.s["model"], "idle_pause_min": self.s["idle_pause_min"],
               "interval": self.s["interval"], "ai_deep": self.s["ai_deep"]}
        self._scan(job)

    def on_result(self, res: Dict) -> None:
        self.busy = False
        try:
            self._handle_result(res)
        finally:
            if self._pending_manual:
                self._pending_manual = False
                QTimer.singleShot(0, lambda: self.trigger(auto=False))

    def _handle_result(self, res: Dict) -> None:
        if res.get("skipped"):
            if res.get("reason") == "error":
                self.set_status(res.get("error", "Помилка"), "error", tab="preps")
                if not capture.has_screen_permission():
                    self.banner.show()
            return
        self.current_frame = res["frame"]
        t = res["time"]
        ms = res["matches"]
        auto = res.get("auto")
        if ms:
            self.has_matches = True
            self.ai_wait_frame = None
            ids = tuple(dict.fromkeys((m["entry_id"], m.get("image")) for m in ms))
            if not (auto and self.display_kind == "match" and ids == self._shown_ids):
                self._render([("match", m) for m in ms])       # ті самі препарати — не збиваємо прокрутку
                self._shown_ids = ids
            self.display_kind = "match"
            n = len({m["entry_id"] for m in ms})
            self.set_status(f"Знайдено в базі: {n} · {t:.2f} с", "ok", tab="preps")
            return
        self.has_matches = False
        if res.get("ai_pending"):
            self.ai_wait_frame = res["frame"]
            if self.display_kind != "ai" or not auto:
                self._render([])
                self._show_empty("Не знайдено в базі.\nШІ аналізує знімок…", busy=True)
                self.display_kind = "wait"
            self.set_status("Немає в базі · питаю ШІ…", "busy", tab="preps")
        elif res.get("ai_hint"):
            if not auto or self.display_kind == "none":
                self._render([])
                self._show_empty("Не знайдено в базі.\nДодайте API-ключ у налаштуваннях,\nщоб отримувати здогадку ШІ.")
            self.set_status(f"Не знайдено · {t:.2f} с", "warn", tab="preps")
        elif res.get("quiet"):
            return
        else:
            if not auto:
                self._render([])
                self._show_empty("На екрані не знайдено препаратів з бази.")
                self.display_kind = "none"
            if not auto or self.display_kind in ("none", "wait"):
                self.set_status(res.get("ai_note") or f"Не знайдено · {t:.2f} с", "warn", tab="preps")
            elif res.get("ai_note"):
                self.set_status(res["ai_note"], "warn", tab="preps")

    def on_ai(self, r: Dict) -> None:
        if r.get("frame") != self.ai_wait_frame or self.has_matches:
            return
        self.ai_wait_frame = None
        items = r.get("items", [])
        src = "з кешу, без запиту" if r.get("cached") else f"{r.get('time', 0):.1f} с"
        if not items:
            self._render([])
            self._show_empty("ШІ не побачив препаратів на екрані.")
            self.display_kind = "none"
            self.set_status(f"ШІ: нічого не знайдено · {src}", "warn", tab="preps")
            return
        ids = ("ai", repr(items))
        if not (r.get("cached") and self.display_kind == "ai" and self._shown_ids == ids):
            self._render([("ai", it) for it in items])        # та сама здогадка — не збиваємо прокрутку
            self._shown_ids = ids
        self.display_kind = "ai"
        self.set_status(f"Здогадка ШІ · {src}", "warn", tab="preps")

    def on_ai_error(self, frame: int, msg: str) -> None:
        if frame != self.ai_wait_frame or self.has_matches:
            return
        self.ai_wait_frame = None
        self._render([])
        self._show_empty("Не знайдено в базі.\n" + msg)
        self.display_kind = "none"
        self.set_status("ШІ недоступний", "error", tab="preps")

    def on_usage(self, calls: int, cost: float) -> None:
        self.usage_lb.setText(f"За цей запуск: {calls} запит(ів) · ≈ ${cost:.3f}")

    # ---------------------------------------------------------- питання: результати
    def on_q_result(self, res: Dict) -> None:
        self.busy = False
        try:
            self._q_handle(res)
        finally:
            if self._pending_manual:
                self._pending_manual = False
                QTimer.singleShot(0, lambda: self.trigger(auto=False))

    def _q_now(self) -> str:
        return time.strftime("%H:%M")

    def _q_handle(self, res: Dict) -> None:
        T = "questions"
        if res.get("skipped"):
            if res.get("reason") == "error":
                self.set_status(res.get("error", "Помилка"), "error", tab=T)
                if not capture.has_screen_permission():
                    self.banner.show()
            elif res.get("reason") == "same_screen":
                self._q_page_next()
                self.set_status(f"{self._q_now()} · " + self._q_page_text(), "ok", tab=T)
            return
        auto = res.get("auto")
        t = res["time"]
        pending = bool(res.get("ai_pending"))
        items: List = []
        for m in res["matches"]:
            it = self.q_bank.by_id.get(m["qid"]) if self.q_bank else None
            if it is not None and not any(it is x[1] for x in items):
                items.append(("db", it))
        # Чекаємо ШІ лише для цього кадру. Якщо для нового екрана ШІ не потрібен, відповідь, що ще в дорозі
        # для попереднього, показувати вже не можна (вона збережеться і з'явиться, коли той екран повернеться).
        self.q_wait_frame = res["frame"] if pending else None
        self._q_wait_auto = bool(auto)
        if pending and int(self.s["q_ai_limit"]) > 0:
            self._q_limit.start(int(self.s["q_ai_limit"]) * 1000)
        else:
            self._q_limit.stop()
        read = f"прочитано рядків: {res.get('n_lines', 0)}" if res.get("ocr") else "текст не прочитано"
        self._q_local = items
        if items:
            shown_db = {x[1].qid for x in self.q_shown if x[0] == "db"}
            ids = {x[1].qid for x in items}
            # Той самий набір питань не перемальовуємо: не збиваємо прокрутку й не прибираємо вже показані
            # відповіді ШІ. Так само — коли розпізнавання цього разу прочитало лише частину вже показаних
            # питань. В авто-режимі порівнюємо з тим, що було НА ЕКРАНІ минулого разу: якщо там нічого нового,
            # то відповідь на почуте голосом питання не витісняється тим самим старим екраном.
            keep = (auto and self.q_shown and ids <= self._q_screen) or (pending and ids <= shown_db)
            if not keep:
                self._q_present(items)
            if not (auto and ids <= self._q_screen):
                self._q_screen = ids
            msg = f"{self._q_now()} · з бази · {t:.1f} с"
            if pending:
                self.set_status(msg + " · решту шукає ШІ…", "busy", tab=T)
            else:
                page = self._q_page_text()
                self.set_status(msg + (" · " + page if page else ""), "ok", tab=T)
            return
        if pending:
            if self._q_may_clear(auto):
                self.q_shown = []
                self._q_empty("ШІ читає питання з екрана…" if res.get("ai_mode") == "image" else
                              "Питання не з бази.\nШІ готує відповідь…", busy=True)
            self.set_status("Питаю ШІ…", "busy", tab=T)
            return
        note = res.get("ai_note")
        if res.get("ai_hint"):
            if self._q_may_clear(auto):
                self.q_shown = []
                if res.get("ocr"):
                    self._q_empty("Питання не знайдено в базі.\nДодайте API-ключ у налаштуваннях,\n"
                                  "щоб ШІ прочитав екран і відповів на інші питання.")
                else:
                    self._q_empty("Не вдалося прочитати текст з екрана.\n"
                                  + ((res.get("ocr_error") or "") + "\n" if res.get("ocr_error") else "")
                                  + ("Встановіть розпізнавання кирилиці (Налаштування → Питання)\nабо додайте "
                                     if IS_WIN else "Додайте ")
                                  + "API-ключ — тоді питання читатиме ШІ зі знімка.")
            self.set_status(f"{self._q_now()} · не знайдено · {read}", "warn", tab=T)
            return
        self._q_screen = set()                # на екрані питань немає: коли з'являться знову — покажемо
        if not auto and self._q_may_clear(auto):
            self.q_shown = []
            if not res.get("ocr"):
                self._q_empty("Не вдалося прочитати текст з екрана.\n" + (res.get("ocr_error") or ""))
            elif not res.get("n_lines"):
                self._q_empty("На екрані не знайдено тексту.")
            else:
                self._q_empty("На екрані не знайдено питань.")
        if not auto:
            self.set_status(note or f"{self._q_now()} · не знайдено · {read}", "warn", tab=T)
        elif note:
            self.set_status(note, "warn", tab=T)
        elif self.q_shown:
            # авто: на новому екрані питань не видно — відповідь лишаємо (її, можливо, саме читають),
            # але чесно кажемо, що вона від попереднього екрана
            self.set_status(f"{self._q_now()} · нових питань не видно — показано попередню відповідь", "warn", tab=T)
        else:
            self.set_status(f"{self._q_now()} · не знайдено · {read}", "warn", tab=T)

    # ---------------------------------------------------------- голос
    def _voice_bar_update(self) -> None:
        on = bool(self.s["voice_on"]) and self.tab == "questions"
        self.voice_bar.setVisible(on)
        self.v_replay.setToolTip("Знайти питання в щойно сказаному · " + hotkey_text(self.s["voice_hotkey"]))

    def apply_voice(self) -> None:
        """Вмикає або вимикає слухання відповідно до налаштувань і відкритої вкладки."""
        self._voice_bar_update()
        want = bool(self.s["voice_on"]) and self.tab == "questions" and self.ready_tabs["questions"]
        self._voice_key_apply()
        if not want:
            self.voice.stop()
            return
        self.v_meter.off = False
        self.v_heard.set_full("Слухаю…" if self.s["voice_auto"] else "Слухаю — натисніть «Що сказали?»")
        self.voice.start(self._voice_cfg())

    def _voice_key_apply(self) -> None:
        if self.s["voice_on"] and self.s["voice_hotkey"] != self.s["hotkey"]:
            ok = self.voice_hotkey.register(self.s["voice_hotkey"])
            if self.voice_hotkey.available and not ok:
                self.set_status(f"Клавіша {hotkey_text(self.s['voice_hotkey'])} зайнята — оберіть іншу "
                                "(Налаштування → Голос)", "warn", tab="questions")
        else:
            self.voice_hotkey.unregister()

    def voice_replay(self) -> None:
        if not self.s["voice_on"]:
            return
        if self.tab != "questions":
            self.set_tab("questions")
        if not self.voice.replay():
            self.apply_voice()
            return
        self.v_heard.set_full("Шукаю в щойно сказаному…")

    def voice_pause(self, on: bool) -> None:
        self.voice.set_paused(on)
        self.v_pause.setText("Далі" if on else "Пауза")
        self.v_meter.off = on
        self.v_meter.update()
        self.v_heard.set_full("Пауза — відповіді не змінюються" if on else "Слухаю…")

    def on_voice_state(self, text: str, level: str) -> None:
        if level == "error" or level == "warn":
            self.v_heard.setStyleSheet(f"color: {RED if level == 'error' else AMBER};")
        else:
            self.v_heard.setStyleSheet("")
        self.v_heard.set_full(text or ("Пауза — відповіді не змінюються" if self.voice.paused else "Слухаю…"))

    def on_voice_level(self, v: float, voice: bool) -> None:
        self.v_meter.set_level(v, voice)

    def on_voice_heard(self, text: str) -> None:
        if not self.voice.paused:
            self.v_heard.setStyleSheet("")
            self.v_heard.set_full(f"«{text}»")

    def on_voice_hit(self, r: Dict) -> None:
        if r.get("auto") and self.voice.paused:
            return
        self.q_voice_frame = None
        self._v_limit.stop()
        self._q_present([("db", it) for it in r["items"]], voice=True)
        page = self._q_page_text()
        self.set_status(f"{self._q_now()} · почуто · з бази · {r.get('time', 0):.1f} с" + (" · " + page if page else ""),
                        "ok", tab="questions")

    def on_voice_miss(self, text: str, why: str) -> None:
        T = "questions"
        if not text:
            self.v_heard.set_full({"тиша": f"За останні {self.s['voice_win']} с нічого не почуто",
                                   "не розібрати": "Не вдалося розібрати — спробуйте ще раз"}.get(why, why))
            return
        if not (self.s["ai_enabled"] and self.s["api_key"]):
            self.set_status(f"{self._q_now()} · почутого питання немає в базі", "warn", tab=T)
            return
        self.set_status("Почутого питання немає в базі · питаю ШІ…", "busy", tab=T)
        self.req_qask.emit({"text": text, "api_key": self.s["api_key"], "model": self.s["model"]})

    def _on_q_asked(self, frame: int) -> None:
        self.q_voice_frame = frame
        if int(self.s["q_ai_limit"]) > 0:
            self._v_limit.start(int(self.s["q_ai_limit"]) * 1000)

    def _on_v_limit(self) -> None:
        if self.q_voice_frame is not None:
            self.q_voice_frame = None
            self.set_status(f"{self._q_now()} · ШІ не вклався в {self.s['q_ai_limit']} с", "warn", tab="questions")

    def _on_voice_ai(self, r: Dict) -> None:
        self.q_voice_frame = None
        self._v_limit.stop()
        items = [("ai", e) for e in r.get("entries", []) if e.get("answer") or e.get("choice")]
        if not items:
            self.set_status(f"{self._q_now()} · у почутому немає питання", "warn", tab="questions")
            return
        self._q_present(items, voice=True)
        self.set_status(f"{self._q_now()} · почуто · відповідь ШІ · "
                        + ("з кешу" if r.get("cached") else f"{r.get('time', 0):.1f} с"), "ok", tab="questions")

    # ---------------------------------------------------------- питання: відповідь ШІ
    def on_q_ai(self, r: Dict) -> None:
        T = "questions"
        if r.get("frame") is not None and r.get("frame") == self.q_voice_frame:
            self._on_voice_ai(r)
            return
        if r.get("frame") != self.q_wait_frame:
            return
        partial = bool(r.get("partial"))          # знайдене в базі; на решту питань ШІ ще відповідає
        if not partial:
            self.q_wait_frame = None
            self._q_limit.stop()
        src = "з кешу" if r.get("cached") else f"{r.get('time', 0):.1f} с"
        base = list(self._q_local)                      # знайдене в базі вбудованим розпізнаванням
        got: List = []
        for e in r.get("entries", []):
            if e.get("kind") == "db":
                it = self.q_bank.by_id.get(e.get("qid") or "") if self.q_bank else None
                if it is not None:
                    got.append(("db", it))
            elif e.get("answer") or e.get("choice"):
                got.append(("ai", e))
        # ШІ бачив увесь екран — порядок беремо його; знайдене лише локально додаємо слідом
        items = self._q_order((got + base) if r.get("mode") == "image" else (base + got))
        if not items:
            if not self.q_feed:
                self.q_shown = []
                self._q_empty("ШІ не знайшов питань на екрані.")
            self.set_status(f"{self._q_now()} · питань немає · {src}", "warn", tab=T)
            return
        ids = {self._q_id(x) for x in items}
        if not (self._q_wait_auto and self.q_shown and ids <= self._q_screen):
            self._q_present(items)
        self._q_screen = ids
        parts = []
        n_db = sum(1 for x in items if x[0] == "db")
        if n_db:
            by_ai = r.get("mode") == "image" and any(
                x[0] == "db" and not any(x[1] is b[1] for b in base) for x in items)
            parts.append("з бази" + (" (екран прочитав ШІ)" if by_ai else ""))
        if n_db < len(items):
            parts.append("відповідь ШІ")
        if partial:
            self.set_status(f"{self._q_now()} · " + " · ".join(parts) + f" · {src} · решту шукає ШІ…", "busy", tab=T)
            return
        page = self._q_page_text()
        self.set_status(f"{self._q_now()} · " + " · ".join(parts) + f" · {src}" + (" · " + page if page else ""),
                        "ok", tab=T)

    def _on_q_limit(self) -> None:
        """ШІ не вклався у відведений час: більше не чекаємо. Відповідь, якщо вона все ж надійде,
        збережеться в кеші — її покаже повторне сканування цього екрана."""
        if self.q_wait_frame is None:
            return
        self.q_wait_frame = None
        n = int(self.s["q_ai_limit"])
        if not self.q_shown:
            self._q_empty(f"ШІ не відповів за {n} с.\nНатисніть «Сканувати екран» ще раз —\n"
                          "готова відповідь з'явиться одразу.")
        self.set_status(f"{self._q_now()} · " + ("з бази · " if self.q_shown else "")
                        + f"ШІ не вклався в {n} с", "warn", tab="questions")

    def on_q_ai_error(self, frame: int, msg: str) -> None:
        if frame == self.q_voice_frame:
            self.q_voice_frame = None
            self._v_limit.stop()
            self.set_status("ШІ недоступний: " + msg[:80], "error", tab="questions")
            return
        if frame != self.q_wait_frame:
            return
        self.q_wait_frame = None
        self._q_limit.stop()
        if not self.q_shown:
            self._q_empty("ШІ не відповів.\n" + msg)
        self.set_status("ШІ недоступний: " + msg[:80], "error", tab="questions")

    @staticmethod
    def _q_order(items: List) -> List:
        """Прибирає повтори і збирає підпитання одного питання разом, у порядку їхніх номерів
        (на місці першого з них). Якщо питання показано цілком — окремі його підпитання зайві."""
        groups: Dict = {}
        out: List = []
        for kind, obj in items:
            if kind != "db":
                out.append((kind, obj))
                continue
            key = (obj.part, obj.parent["n"])
            if key not in groups:
                groups[key] = []
                out.append(("grp", key))
            if not any(obj is o for o in groups[key]):
                groups[key].append(obj)
        res: List = []
        for kind, obj in out:
            if kind != "grp":
                res.append((kind, obj))
                continue
            g = groups[obj]
            whole = [o for o in g if not o.sub]
            if whole:
                res.append(("db", whole[0]))
                continue
            subs = g[0].parent["subs"]
            g.sort(key=lambda o: next((i for i, sb in enumerate(subs) if sb is o.sub), 0))
            res += [("db", o) for o in g]
        return res

    # ---- аркуш відповідей
    @staticmethod
    def _q_id(x) -> str:
        kind, obj = x
        return obj.qid if kind == "db" else "ai:" + re.sub(r"\W+", " ", str(obj.get("question", "")).lower()).strip()

    def _q_may_clear(self, auto: bool) -> bool:
        """Чи можна замінити показане повідомленням («читаю…», «не знайдено»): стрічка відповідей не зникає ніколи."""
        return not self.q_feed and (not auto or not self.q_shown)

    def _q_present(self, items: List, voice: bool = False) -> None:
        """Показати відповіді: одним аркушем або — у режимі стрічки — додати зверху до попередніх."""
        self.voice.shown = [x[1] for x in items if x[0] == "db"]
        self.q_shown = items
        if self.s["q_feed"]:
            self._feed_push(items)
        else:
            self._q_render()

    # ---- стрічка («водоспад»): нове зверху, старе сповзає вниз
    FEED_MAX = 40

    @staticmethod
    def _feed_groups(items: List) -> List[Dict]:
        out: List[Dict] = []
        for x in items:
            kind, obj = x
            key = f'{obj.part}-{obj.parent["n"]}' if kind == "db" else (
                "ai:" + obj["title"] if obj.get("title") else MainWindow._q_id(x))
            g = next((g for g in out if g["key"] == key), None)
            if g is None:
                out.append({"key": key, "items": [x]})
            else:
                g["items"].append(x)
        return out

    def _feed_push(self, items: List) -> None:
        self.q_sheet.hide()
        self._q_sig = ""
        self._q_empty_drop()
        groups = self._feed_groups(items)
        have = {f["key"]: f for f in self.q_feed}
        new = [g for g in groups if g["key"] not in have]
        for g in groups:                              # те саме питання: доповнюємо підпитаннями, яких ще не було
            f = have.get(g["key"])
            if f is None:
                continue
            ids = {self._q_id(x) for x in f["items"]}
            add = [x for x in g["items"] if self._q_id(x) not in ids]
            whole = any(k == "db" and not o.sub for k, o in f["items"])
            if add and not whole:
                f["items"] = self._q_order(f["items"] + add)
                f["sheet"].set_blocks(self._q_blocks(f["items"]))
        if not new:
            keys = [g["key"] for g in groups]
            if self.q_feed and self.q_feed[0]["key"] in keys:
                self._q_fit()
                self._feed_scroll(None)
                return
            new = [have[k] for k in keys if k in have]        # питання вже було нижче — піднімаємо нагору
            for f in new:
                self.q_feed.remove(f)
                self.qrl.removeWidget(f["sheet"])
        old = self.q_feed[0]["sheet"] if self.q_feed else None      # найновіша з попередніх
        here = self.qscroll.verticalScrollBar().value()
        anchor = None                                 # давніша відповідь, яку зараз читають, і де вона у вікні
        if old is not None and here > old.y() + old.height():
            f = next((f for f in self.q_feed if f["sheet"].y() + f["sheet"].height() > here), None)
            anchor = (f["sheet"], f["sheet"].y() - here) if f else None
        for i, g in enumerate(new):
            if "sheet" not in g:
                g["sheet"] = AnswerSheet()
                g["sheet"].set_blocks(self._q_blocks(g["items"]))
            self.qrl.insertWidget(1 + i, g["sheet"])
            g["sheet"].show()
            self.q_feed.insert(i, g)
        while len(self.q_feed) > self.FEED_MAX:
            f = self.q_feed.pop()
            self.qrl.removeWidget(f["sheet"])
            f["sheet"].hide()
            f["sheet"].deleteLater()
        self.q_clear.show()
        self._q_fit()
        self._feed_scroll(old, anchor)

    def _feed_scroll(self, old: Optional[QWidget], anchor=None) -> None:
        """Плавно «зсуває» старі відповіді вниз. Якщо людина саме читає давнішу відповідь нижче — лишає її на місці."""
        sb = self.qscroll.verticalScrollBar()
        if getattr(self, "_feed_anim", None) is not None:
            self._feed_anim.stop()
        vp = self.qscroll.viewport()
        if not old or not self.isVisible():
            sb.setValue(0)
            return
        vp.setUpdatesEnabled(False)

        def go() -> None:
            vp.setUpdatesEnabled(True)
            if not self.q_feed:
                return
            if anchor is not None:
                sb.setValue(anchor[0].y() - anchor[1])
                self.set_status(self.status_lb.text() + " · ↑ нова вгорі", "ok", tab="questions")
                return
            sb.setValue(min(max(0, old.y() - self.q_feed[0]["sheet"].y()), sb.maximum()))
            a = QPropertyAnimation(sb, b"value", self)
            a.setDuration(280)
            a.setStartValue(sb.value())
            a.setEndValue(0)
            a.setEasingCurve(QEasingCurve.Type.OutCubic)
            self._feed_anim = a
            a.start()

        QTimer.singleShot(0, go)

    def _feed_drop(self) -> None:
        if getattr(self, "_feed_anim", None) is not None:
            self._feed_anim.stop()
        for f in self.q_feed:
            self.qrl.removeWidget(f["sheet"])
            f["sheet"].hide()
            f["sheet"].deleteLater()
        self.q_feed = []
        self.q_clear.hide()

    def _feed_clear(self) -> None:
        self._feed_drop()
        self.q_shown = []
        self.voice.shown = []
        self._q_screen = set()
        self._q_empty()

    def _feed_toggle(self, on: bool) -> None:
        self._set("q_feed", on)
        items = self.q_shown
        self._feed_drop()
        self._q_sig = ""
        if items:
            self._q_present(items)

    def _q_blocks(self, items: Optional[List] = None) -> List[Dict]:
        """Записи (з бази / ШІ) → блоки аркуша. Підпитання одного питання, що стоять поруч, — один блок."""
        detail = self.s["q_detail"]

        def sub_entry(sub: Dict) -> Dict:
            head = f'{sub["n"]} {sub["q"]}'
            if detail == "a":
                return {"head": head, "body": sub["a"], "fmt": "md"}
            if detail == "s":
                return {"head": head, "body": sub.get("s") or sub.get("m") or sub["a"], "fmt": "md"}
            return {"head": head, "body": sub.get("m") or sub["a"], "fmt": "seg" if sub.get("m") else "md"}

        blocks: List[Dict] = []
        for kind, obj in (self.q_shown if items is None else items):
            if kind == "db":
                par = obj.parent
                pid = (obj.part, par["n"])
                title = f'{par["n"]}. {par["title"]}'
                if obj.sub:
                    if blocks and blocks[-1].get("pid") == pid and not blocks[-1].get("whole"):
                        blocks[-1]["subs"].append(sub_entry(obj.sub))
                    else:
                        blocks.append({"pid": pid, "title": title, "subs": [sub_entry(obj.sub)]})
                else:
                    blocks.append({"pid": pid, "whole": True, "title": title,
                                   "subs": [sub_entry(sb) for sb in par["subs"]]})
            else:
                entry = {"head": obj.get("question", ""), "body": obj.get("answer", ""), "fmt": "seg",
                         "ai": True, "choice": obj.get("choice")}
                title = obj.get("title") or None
                if title and blocks and blocks[-1].get("pid") == ("ai", title):
                    blocks[-1]["subs"].append(entry)
                else:
                    blocks.append({"pid": ("ai", title) if title else None, "title": title, "subs": [entry]})
        return blocks

    def _q_render(self) -> None:
        blocks = self._q_blocks()
        sig = repr(blocks)
        if sig == self._q_sig and self.q_sheet.isVisible():
            return
        keep_scroll = bool(self._q_sig) and self.q_sheet.isVisible() and sig.startswith(self._q_sig[:-1])
        self._q_sig = sig
        self._q_empty_drop()
        self.q_sheet.set_blocks(blocks)
        self.q_sheet.show()
        self._q_fit()
        if not keep_scroll:
            self.qscroll.verticalScrollBar().setValue(0)

    def _q_empty_drop(self) -> None:
        if self._q_empty_w is not None:
            self.qrl.removeWidget(self._q_empty_w)
            self._q_empty_w.hide()
            self._q_empty_w.deleteLater()
            self._q_empty_w = None

    def _q_inner(self) -> int:
        """Ширина аркуша. У стрічці смуга прокрутки є майже завжди, тому рахуємо одразу з нею."""
        vp = self.qscroll.viewport()
        sb = self.qscroll.verticalScrollBar()
        m = self.qrl.contentsMargins()
        w = vp.width() + (sb.width() if sb.isVisible() else 0)
        if len(self.q_feed) > 1:
            w -= sb.sizeHint().width()
        return w - m.left() - m.right()

    def _q_fit(self) -> None:
        """Підбирає вигляд аркуша, щоб уся відповідь вміщалася у вікно без прокрутки: спершу звичайний
        шрифт і кожна частина відповіді з нового рядка, далі — трохи менший шрифт, суцільні абзаци,
        і так до найменшого дозволеного шрифту. Не вміщається й так — лишається прокрутка (листання
        повторним натисканням кнопки)."""
        self._q_total_h = 0
        base = int(self.s["q_font_px"])
        if self.q_feed:
            sheet = self.q_feed[0]["sheet"]                  # у вікно вміщаємо найновішу; старіші — звичайним розміром
            for f in self.q_feed[1:]:
                f["sheet"].apply(base, False)
        else:
            sheet = self.q_sheet
            if sheet.isHidden() or not self.q_shown:
                return
        width, height = self.qscroll.viewport().width(), self.qscroll.viewport().height()
        if not self.res_stack.isVisible() or width < 120 or height < 120:
            sheet.apply(base, False)
            return                                                     # вікно ще не показане
        lo = max(8, min(base, int(self.s["q_min_px"])))
        if self.s["q_fit"]:
            order = [(base, False)]
            if base - 1 >= lo:
                order.append((base - 1, False))
            order += [(px, True) for px in range(base, lo - 1, -1)]
        else:
            order = [(base, False)]
        m = self.qrl.contentsMargins()
        inner = self._q_inner()
        for px, flow in order:
            sheet.apply(px, flow)
            self._q_total_h = sheet.height_for(inner) + m.top() + m.bottom()
            if self._q_total_h <= height - 4:
                return
        if len(order) > 1:
            # не вміщається навіть найдрібнішим шрифтом — тоді краще звичайний розмір і листання
            sheet.apply(*order[0])
            self._q_total_h = sheet.height_for(inner) + m.top() + m.bottom()

    # ---- листання: відповідь не вміщається, а прокручувати руками не можна —
    # повторне натискання кнопки / гарячої клавіші на тому самому екрані показує наступну частину
    def _q_step(self) -> int:
        return max(80, self.qscroll.viewport().height() - 40)

    def _q_pages(self) -> int:
        extra = getattr(self, "_q_total_h", 0) - self.qscroll.viewport().height()
        return 1 if extra <= 6 else 1 + -(-extra // self._q_step())

    def _q_page_max(self) -> int:
        """Докуди гортає клавіша: у стрічці — лише в межах найновішої відповіді."""
        mx = self.qscroll.verticalScrollBar().maximum()
        return min(mx, max(0, self._q_total_h - self.qscroll.viewport().height())) if self.q_feed else mx

    def _q_page_text(self) -> str:
        n = self._q_pages()
        if n <= 1:
            return ""
        sb = self.qscroll.verticalScrollBar()
        k = n if sb.value() >= self._q_page_max() > 0 else 1 + round(sb.value() / self._q_step())
        k = max(1, min(n, k))
        hk = hotkey_text(self.s["hotkey"])
        return f"частина {k}/{n} · {hk} — " + ("на початок" if k == n else "далі")

    def _q_page_next(self) -> None:
        sb = self.qscroll.verticalScrollBar()
        if sb.value() >= self._q_page_max():
            sb.setValue(0)
        else:
            sb.setValue(min(self._q_page_max(), sb.value() + self._q_step()))

    def eventFilter(self, obj, ev):  # noqa: N802
        if ev.type() == QEvent.Type.Resize and obj is getattr(self, "_q_vp", None):
            self._q_fit_timer.start()
        return super().eventFilter(obj, ev)

    def _q_empty(self, text: str = "", busy: bool = False) -> None:
        if not text:
            text = ("Відкрийте питання на екрані (білет, документ, тест)\nі натисніть «Сканувати екран»\n"
                    "або гарячу клавішу.")
        self._q_sig = ""
        self._q_total_h = 0
        self.q_sheet.hide()
        self.voice.shown = []
        self._q_empty_drop()
        box = QWidget()
        bl = QVBoxLayout(box)
        bl.setContentsMargins(10, 60, 10, 10)
        if busy:
            icon = label("ШІ", "empty")
            icon.setStyleSheet(f"font-size: 12px; font-weight: 700; color: {AMBER}; letter-spacing: 1.5px;")
            icon.setAlignment(Qt.AlignmentFlag.AlignHCenter)
            bl.addWidget(icon)
        t = label(text, "empty", wrap=True)
        t.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        bl.addWidget(t)
        self.qrl.insertWidget(0, box)
        self._q_empty_w = box
        self.qscroll.verticalScrollBar().setValue(0)

    # ---------------------------------------------------------- відмальовка
    def _clear(self) -> None:
        while self.rl.count() > 1:
            it = self.rl.takeAt(0)
            w = it.widget()
            if w:
                w.hide()                 # одразу ховаємо: картки напівпрозорі, старе не має просвічувати
                w.deleteLater()

    def _show_empty(self, text: str = "", busy: bool = False) -> None:
        self._clear()
        if not text:
            text = ("Відкрийте зображення препарату на екрані\nі натисніть «Сканувати екран»\n"
                    "або гарячу клавішу.")
        box = QWidget()
        bl = QVBoxLayout(box)
        bl.setContentsMargins(10, 60, 10, 10)
        if busy:
            icon = label("ШІ", "empty")
            icon.setStyleSheet(f"font-size: 12px; font-weight: 700; color: {AMBER}; letter-spacing: 1.5px;")
            icon.setAlignment(Qt.AlignmentFlag.AlignHCenter)
            bl.addWidget(icon)
        t = label(text, "empty", wrap=True)
        t.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        bl.addWidget(t)
        self.rl.insertWidget(0, box)

    def _render(self, items: List) -> None:
        self._shown_ids = None
        self._clear()
        if not items or self.db is None:
            return
        cards = []
        seen = set()
        for kind, it in items:
            if kind == "match":
                if it["entry_id"] in seen:
                    continue
                seen.add(it["entry_id"])
                e = self.db.by_id.get(it["entry_id"])
                if e:
                    cards.append(ResultCard(self.db, entry=e, match=it, open_images=self.open_images,
                                            expand_desc=not cards))
            else:
                e = self.db.by_id.get(it.get("db_n") or "") if it.get("db_n") else None
                cards.append(ResultCard(self.db, entry=e, ai_item=it, open_images=self.open_images,
                                        expand_desc=not cards))
        for i, c in enumerate(cards):
            self.rl.insertWidget(i, c)
        self.scroll.verticalScrollBar().setValue(0)

    def open_images(self, entry: Dict) -> None:
        if self.db:
            ImageDialog(self, self.db, entry).exec()

    def set_status(self, text: str, level: str = "info", tab: Optional[str] = None) -> None:
        tab = tab or self.tab
        self._status[tab] = (text, level)
        if tab == self.tab:
            self.status_lb.setText(text)
            self.dot.set_level(level)

    def paintEvent(self, e) -> None:
        dpr = self.devicePixelRatioF()
        key = (self.width(), self.height(), dpr, self.s["bg_preset"], self.s["bg_custom"], self.s["bg_pattern"])
        if getattr(self, "_bg_key", None) != key:
            self._bg = glass.make_background(self.width(), self.height(), dpr, self.s["bg_preset"],
                                             self.s["bg_custom"], self.s["bg_pattern"])
            self._bg_key = key
        p = QPainter(self)
        if self._translucent:
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
            p.fillRect(self.rect(), Qt.GlobalColor.transparent)
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
            p.setOpacity(self._bg_opacity())
        p.drawPixmap(0, 0, self._bg)
        p.end()

    def _shutdown(self) -> None:
        self.timer.stop()
        self.voice.stop(2.0)
        self.hotkey.unregister()
        self.voice_hotkey.unregister()
        if self.thread.isRunning():
            self.thread.quit()
            self.thread.wait(3000)

    def closeEvent(self, e) -> None:
        self._shutdown()
        super().closeEvent(e)


def _open_path(p: str) -> None:
    if sys.platform == "darwin":
        subprocess.Popen(["open", p])
    elif sys.platform == "win32":
        os.startfile(p)  # type: ignore[attr-defined]
    elif sys.platform.startswith("linux"):
        subprocess.Popen(["xdg-open", p])


def run() -> int:
    if hasattr(Qt, "HighDpiScaleFactorRoundingPolicy"):
        QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    platform_win.set_app_id("ua.prepscanner.app")
    app = QApplication(sys.argv)
    app.setApplicationName("Препарати")
    if IS_WIN:
        app.setFont(QFont("Segoe UI", 10))
    app.setOrganizationName("PrepScanner")
    try:
        app.styleHints().setColorScheme(Qt.ColorScheme.Dark)
    except Exception:
        pass
    app.setStyle("Fusion")
    app.setStyleSheet(QSS)
    icon = os.path.join(bundled_data_dir(), "ui", "icon.png")
    if os.path.exists(icon):
        app.setWindowIcon(QIcon(icon))
    w = MainWindow()
    w.show()
    return app.exec()
