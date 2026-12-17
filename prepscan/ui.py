"""Інтерфейс: мінімалістичний, темний."""
from __future__ import annotations

import os
import subprocess
import sys
import threading
from typing import Dict, List, Optional

from PySide6.QtCore import (QEasingCurve, QPropertyAnimation, QRectF, QSize, Qt, QThread, QTimer,
                            QUrl, Property, Signal)
from PySide6.QtGui import (QColor, QCursor, QDesktopServices, QFont, QGuiApplication, QIcon,
                           QKeySequence, QPainter, QPainterPath, QPixmap, QShortcut)
from PySide6.QtWidgets import (QAbstractButton, QApplication, QButtonGroup, QComboBox, QDialog,
                               QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
                               QPushButton, QScrollArea, QSizePolicy, QSpinBox, QStackedWidget,
                               QVBoxLayout, QWidget)

from . import capture, updater
from .ai import MODELS
from .db import Database, parse_docx
from .engine import Engine
from .hotkey import HOTKEY_RULE, GlobalHotkey, hotkey_text, qt_mods_to_carbon, valid_hotkey
from . import platform_win

IS_WIN = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"
from .paths import active_db_dir, bundled_data_dir, user_db_dir, user_dir
from .settings import Settings

# ------------------------------------------------------------------ палітра
BG = "#0E1014"
SURFACE = "#161920"
SURFACE2 = "#1C2028"
BORDER = "#252A34"
TEXT = "#E7E9EE"
MUTED = "#8A92A1"
FAINT = "#5D6573"
ACCENT = "#8B9BFF"
GREEN = "#4ADE95"
AMBER = "#F2B65A"
RED = "#F2716B"

QSS = f"""
QWidget {{ color: {TEXT}; font-size: 13px; }}
QWidget#Root, QStackedWidget, QWidget#Page {{ background: {BG}; }}
QLabel {{ background: transparent; }}
QLabel[role="title"] {{ font-size: 18px; font-weight: 600; letter-spacing: 0.2px; }}
QLabel[role="sub"] {{ color: {MUTED}; font-size: 12px; }}
QLabel[role="muted"] {{ color: {MUTED}; }}
QLabel[role="faint"] {{ color: {FAINT}; font-size: 11px; }}
QLabel[role="caps"] {{ color: {FAINT}; font-size: 10px; font-weight: 600; letter-spacing: 1.2px; }}
QLabel[role="cardtitle"] {{ font-size: 15px; font-weight: 600; }}
QLabel[role="field"] {{ color: #C9CED8; font-size: 12px; }}
QLabel[role="feature"] {{ color: {TEXT}; font-size: 13px; }}
QLabel[role="empty"] {{ color: {FAINT}; font-size: 13px; }}

QPushButton {{ background: {SURFACE2}; border: 1px solid {BORDER}; border-radius: 9px;
              padding: 7px 12px; color: {TEXT}; }}
QPushButton:hover {{ background: #232835; }}
QPushButton:pressed {{ background: #1A1E27; }}
QPushButton:disabled {{ color: {FAINT}; }}
QPushButton#Primary {{ background: {ACCENT}; color: #0B0D12; border: none; border-radius: 12px;
                      padding: 12px 16px; font-size: 14px; font-weight: 600; }}
QPushButton#Primary:hover {{ background: #9CAAFF; }}
QPushButton#Primary:pressed {{ background: #7A8AF0; }}
QPushButton#Primary:disabled {{ background: #3A4160; color: #8088A8; }}
QPushButton#Icon {{ background: transparent; border: none; border-radius: 8px; padding: 4px 8px;
                   font-size: 17px; color: {MUTED}; }}
QPushButton#Icon:hover {{ background: {SURFACE2}; color: {TEXT}; }}
QPushButton#Seg {{ background: transparent; border: none; border-radius: 8px; padding: 7px 0;
                  color: {MUTED}; font-weight: 500; }}
QPushButton#Seg:checked {{ background: #2A3040; color: {TEXT}; }}
QPushButton#Seg:hover:!checked {{ color: {TEXT}; }}
QPushButton#Hotkey {{ font-size: 14px; font-weight: 600; min-width: 110px; }}
QPushButton#Hotkey[recording="true"] {{ border: 1px solid {ACCENT}; color: {ACCENT}; }}
QPushButton#Link {{ background: transparent; border: none; color: {ACCENT}; padding: 2px 0; text-align: left; }}

QFrame#SegBox {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 10px; }}
QFrame#Card {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 14px; }}
QFrame#Card[kind="ai"] {{ border: 1px solid #4A3E22; }}
QFrame#Card[kind="banner"] {{ border: 1px solid #4A3E22; background: #1B1913; }}
QFrame#Card[kind="update"] {{ border: 1px solid #2E3666; background: #141729; }}
QFrame#Group {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 14px; }}
QFrame#Sep {{ background: {BORDER}; max-height: 1px; min-height: 1px; border: none; }}

QLabel#Chip {{ background: {SURFACE2}; border: 1px solid {BORDER}; border-radius: 7px;
              padding: 2px 7px; font-size: 11px; color: #C9CED8; }}
QLabel#Chip[tone="green"] {{ color: {GREEN}; border-color: #1F4A36; background: #12221B; }}
QLabel#Chip[tone="amber"] {{ color: {AMBER}; border-color: #4A3E22; background: #221C12; }}
QLabel#Chip[tone="accent"] {{ color: {ACCENT}; border-color: #2E3666; background: #171B30; }}

QLineEdit, QSpinBox, QComboBox {{ background: {SURFACE2}; border: 1px solid {BORDER}; border-radius: 9px;
              padding: 6px 9px; selection-background-color: {ACCENT}; selection-color: #0B0D12; }}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus {{ border: 1px solid #4B5791; }}
QComboBox::drop-down {{ border: none; width: 24px; }}
QComboBox::down-arrow {{ image: url("__CHEVRON__"); width: 10px; height: 6px; }}
QComboBox QAbstractItemView {{ background: {SURFACE2}; border: 1px solid {BORDER};
              selection-background-color: #2A3040; outline: none; }}
QSpinBox::up-button, QSpinBox::down-button {{ width: 0; border: none; }}

QScrollArea {{ background: transparent; border: none; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 8px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: #2A303C; border-radius: 3px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: #384050; }}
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
        self._anim = QPropertyAnimation(self, b"pos", self)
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

    pos = Property(float, _get, _set)

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        off, on = QColor("#2A303C"), QColor(ACCENT)
        c = QColor(int(off.red() + (on.red() - off.red()) * self._pos),
                   int(off.green() + (on.green() - off.green()) * self._pos),
                   int(off.blue() + (on.blue() - off.blue()) * self._pos))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(c)
        p.drawRoundedRect(QRectF(0, 0, 38, 22), 11, 11)
        p.setBrush(QColor("#F4F5F8"))
        x = 3 + self._pos * 16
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
                 ai_item: Optional[Dict] = None, open_images=None) -> None:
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

        if features:
            lay.addWidget(sep())
            lay.addWidget(label("ОЗНАКИ, ЗА ЯКИМИ ВИЗНАЧАЄТЬСЯ", "caps"))
            for ft in features:
                lay.addWidget(label(f'<span style="color:{ACCENT}">•</span>&nbsp;&nbsp;{_esc(ft)}',
                                    "feature", wrap=True, select=True))
        if is_ai and ai_item.get("features") and entry:
            lay.addWidget(label("ЩО ПОБАЧИВ ШІ", "caps"))
            for ft in ai_item["features"]:
                lay.addWidget(label(f'<span style="color:{AMBER}">•</span>&nbsp;&nbsp;{_esc(ft)}',
                                    "feature", wrap=True, select=True))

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


# ------------------------------------------------------------------ головне вікно
class MainWindow(QWidget):
    req_load = Signal(str)
    req_scan = Signal(dict)
    upd_found = Signal(object, bool)      # UpdateInfo|None, ручна перевірка
    upd_error = Signal(str, bool)
    upd_progress = Signal(int, int)
    upd_done = Signal(str)                # mode
    hotkey_pressed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("Root")
        self.setWindowTitle("Препарати")
        self.resize(470, 780)
        self.setMinimumSize(380, 520)
        self.s = Settings()
        self.db: Optional[Database] = None
        self.busy = False
        self.ready = False
        self.current_frame = 0
        self.has_matches = False

        # фоновий рушій
        self.thread = QThread(self)
        self.engine = Engine()
        self.engine.moveToThread(self.thread)
        self.thread.start()
        self.engine.status.connect(self.set_status)
        self.engine.indexed.connect(self.on_indexed)
        self.engine.result.connect(self.on_result)
        self.engine.ai_result.connect(self.on_ai)
        self.engine.ai_error.connect(self.on_ai_error)
        self.req_load.connect(self.engine.load_db)
        self.req_scan.connect(self.engine.scan)
        self._load = self.req_load.emit
        self._scan = self.req_scan.emit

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
        self.apply_hotkey()
        self.apply_mode()
        self.apply_on_top(first=True)

        if not capture.has_screen_permission():
            self.banner.show()
        self.update_info = None
        self.upd_found.connect(self.on_update_found)
        self.upd_error.connect(self.on_update_error)
        self.upd_progress.connect(self.on_update_progress)
        self.upd_done.connect(self.on_update_done)
        self.load_db()
        if self.s["check_updates"]:
            QTimer.singleShot(1500, lambda: self.check_updates(manual=False))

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
        tcol.addWidget(label("Препарати", "title"))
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
        bb.setStyleSheet("padding: 7px 14px; font-size: 13px; border-radius: 9px;")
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
        self.upd_btn.setStyleSheet("padding: 7px 16px; font-size: 13px; border-radius: 9px;")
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
        lay.addLayout(st)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.results = QWidget()
        self.rl = QVBoxLayout(self.results)
        self.rl.setContentsMargins(0, 2, 4, 2)
        self.rl.setSpacing(10)
        self.rl.addStretch(1)
        self.scroll.setWidget(self.results)
        lay.addWidget(self.scroll, 1)
        self._show_empty()
        return page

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
        back.setStyleSheet("font-size: 24px; padding: 0 8px 2px 4px;")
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
        lay.setContentsMargins(0, 0, 4, 0)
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
        row(g, "Інтервал авто-режиму", self.interval, "Незмінений екран пропускається")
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

        # --- ШІ
        g = group("Здогадка ШІ (якщо немає в базі)")
        self.ai_tg = Toggle(bool(self.s["ai_enabled"]))
        self.ai_tg.toggled.connect(lambda v: self._set("ai_enabled", v))
        row(g, "Увімкнено", self.ai_tg, "Знімок надсилається в Claude API")
        self.ai_auto_tg = Toggle(bool(self.s["ai_in_auto"]))
        self.ai_auto_tg.toggled.connect(lambda v: self._set("ai_in_auto", v))
        row(g, "В авто-режимі", self.ai_auto_tg, "Лише коли екран змінився")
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
        row(g, "Модель", self.model_cb, "Haiku — найшвидша, Sonnet — точніша")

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
        br = QHBoxLayout()
        br.setSpacing(8)
        for b in (b1, b2, b3):
            br.addWidget(b)
        br.addStretch(1)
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

    # ---------------------------------------------------------- база
    def load_db(self) -> None:
        self.ready = False
        self.scan_btn.setEnabled(False)
        folder = active_db_dir()
        try:
            self.db = Database(folder)
        except Exception as e:
            self.set_status(f"Не вдалося відкрити базу: {e}", "error")
            return
        self._load(folder)

    def on_indexed(self, n_img: int, n_entries: int) -> None:
        self.ready = True
        self.scan_btn.setEnabled(True)
        src = "імпортована" if active_db_dir() != bundled_data_dir() else "вбудована"
        self.sub.setText(f"{n_entries} препаратів · {n_img} зображень")
        self.db_info.setText(f"{src.capitalize()} база: {n_entries} препаратів, {n_img} зображень.")
        self.set_status(f"Готово · {hotkey_text(self.s['hotkey'])} — сканувати", "ok")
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
        self.set_status("Перезапуск…", "busy")
        self._shutdown()
        if mode == "git":
            updater.restart_source()
        QApplication.quit()

    # ---------------------------------------------------------- сканування
    def trigger(self, auto: bool) -> None:
        if not self.ready or self.busy:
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
        job = {"rect": self.capture_rect(), "masks": self.own_window_masks(), "auto": auto,
               "quality": self.s["quality"], "min_inliers": self.s["min_inliers"],
               "capture": self.s["capture"], "ai_enabled": self.s["ai_enabled"],
               "ai_in_auto": self.s["ai_in_auto"], "api_key": self.s["api_key"],
               "model": self.s["model"]}
        self._scan(job)

    def on_result(self, res: Dict) -> None:
        self.busy = False
        if res.get("skipped"):
            reason = res.get("reason")
            if reason == "error":
                self.set_status(res.get("error", "Помилка"), "error")
                if not capture.has_screen_permission():
                    self.banner.show()
            elif reason == "unchanged":
                pass
            return
        self.current_frame = res["frame"]
        t = res["time"]
        ms = res["matches"]
        if ms:
            self.has_matches = True
            self._render([("match", m) for m in ms])
            n = len({m["entry_id"] for m in ms})
            self.set_status(f"Знайдено в базі: {n} · {t:.2f} с", "ok")
        else:
            self.has_matches = False
            if res.get("ai_pending"):
                self._render([])
                self._show_empty("Не знайдено в базі.\nШІ аналізує знімок…", busy=True)
                self.set_status(f"Немає в базі ({t:.2f} с) · питаю ШІ…", "busy")
            elif res.get("ai_hint"):
                self._render([])
                self._show_empty("Не знайдено в базі.\nДодайте API-ключ у налаштуваннях,\nщоб отримувати здогадку ШІ.")
                self.set_status(f"Не знайдено · {t:.2f} с", "warn")
            else:
                if not res.get("auto"):
                    self._render([])
                    self._show_empty("На екрані не знайдено препаратів з бази.")
                self.set_status(f"Не знайдено · {t:.2f} с", "warn")

    def on_ai(self, r: Dict) -> None:
        if r.get("frame") != self.current_frame or self.has_matches:
            return
        items = r.get("items", [])
        if not items:
            self._render([])
            self._show_empty("ШІ не побачив препаратів на екрані.")
            self.set_status(f"ШІ: нічого не знайдено · {r['time']:.1f} с", "warn")
            return
        self._render([("ai", it) for it in items])
        self.set_status(f"Здогадка ШІ · {r['time']:.1f} с", "warn")

    def on_ai_error(self, frame: int, msg: str) -> None:
        if frame != self.current_frame or self.has_matches:
            return
        self._render([])
        self._show_empty("Не знайдено в базі.\n" + msg)
        self.set_status("ШІ недоступний", "error")

    # ---------------------------------------------------------- відмальовка
    def _clear(self) -> None:
        while self.rl.count() > 1:
            it = self.rl.takeAt(0)
            w = it.widget()
            if w:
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
            icon.setStyleSheet(f"font-size: 12px; font-weight: 600; color: {AMBER}; letter-spacing: 1px;")
            icon.setAlignment(Qt.AlignmentFlag.AlignHCenter)
            bl.addWidget(icon)
        t = label(text, "empty", wrap=True)
        t.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        bl.addWidget(t)
        self.rl.insertWidget(0, box)

    def _render(self, items: List) -> None:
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
                    cards.append(ResultCard(self.db, entry=e, match=it, open_images=self.open_images))
            else:
                e = self.db.by_id.get(it.get("db_n") or "") if it.get("db_n") else None
                cards.append(ResultCard(self.db, entry=e, ai_item=it, open_images=self.open_images))
        for i, c in enumerate(cards):
            self.rl.insertWidget(i, c)
        self.scroll.verticalScrollBar().setValue(0)

    def open_images(self, entry: Dict) -> None:
        if self.db:
            ImageDialog(self, self.db, entry).exec()

    def set_status(self, text: str, level: str = "info") -> None:
        self.status_lb.setText(text)
        self.dot.set_level(level)

    def _shutdown(self) -> None:
        self.timer.stop()
        self.hotkey.unregister()
        if self.thread.isRunning():
            self.thread.quit()
            self.thread.wait(3000)

    def closeEvent(self, e) -> None:
        self._shutdown()
        super().closeEvent(e)


def _open_path(p: str) -> None:
    if sys.platform == "darwin":
        subprocess.Popen(["open", p])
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
