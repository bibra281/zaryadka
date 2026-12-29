# -*- coding: utf-8 -*-
"""Зарядка — мини-уведомления Windows.

Показывает плавные тосты:
  * подключение / отключение зарядки — внизу, чуть выше кнопки «Пуск»;
  * подключение / отключение устройств — сверху по центру.

Окна без рамки, поверх всех приложений, без кнопок закрытия и сворачивания,
не перетаскиваются и не ловят клики. В трее и на панели задач не висят.

Запуск без консоли: start.bat
Настройки и управление (запуск/остановка/перезапуск, автозагрузка, тест):
                    настройки.bat
"""

import asyncio
import ctypes
import datetime
import json
import math
import os
import re
import struct
import subprocess
import sys
import threading
import time
import wave
import winreg
from ctypes import wintypes

from PyQt6.QtCore import (
    QEasingCurve,
    QObject,
    QParallelAnimationGroup,
    QPoint,
    QPropertyAnimation,
    QRectF,
    Qt,
    QTimer,
    pyqtSignal,
)
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PyQt6.QtWidgets import QApplication, QWidget

# ---------------------------------------------------------------------------
#  Общие настройки внешнего вида
# ---------------------------------------------------------------------------

CARD_BG = QColor(16, 18, 22, 236)
CARD_BORDER = QColor(255, 255, 255, 30)
TEXT_MAIN = QColor(244, 246, 250)
TEXT_DIM = QColor(178, 184, 196)
ACCENT_OK = QColor(56, 232, 141)
ACCENT_OFF = QColor(255, 112, 112)
ACCENT_CHARGE = (QColor(56, 232, 141), QColor(16, 168, 96))
ACCENT_BATTERY = (QColor(255, 190, 92), QColor(226, 126, 34))
ACCENT_LOW = (QColor(255, 106, 106), QColor(196, 34, 48))
ACCENT_CAMERA = QColor(92, 170, 255)
ACCENT_MIC = QColor(186, 130, 255)
ACCENT_WIFI = QColor(76, 201, 240)
MUSIC_COLORS = (QColor(255, 112, 178), QColor(120, 84, 255))

HOLD_BATTERY_MS = 2400
HOLD_DEVICE_MS = 2800
HOLD_LOW_MS = 3800
BURST_MS = 900
LOW_BATTERY_PCT = 20
SOUND_ENABLED = True
SOUND_VOLUME = 0.22
WIFI_ENABLED = True
MUSIC_ENABLED = True
STARTUP_GREETING_ENABLED = True
GREETING_DELAY_MS = 800

TOAST_FLAGS = (
    Qt.WindowType.FramelessWindowHint
    | Qt.WindowType.WindowStaysOnTopHint
    | Qt.WindowType.Tool
    | Qt.WindowType.WindowTransparentForInput
    | Qt.WindowType.WindowDoesNotAcceptFocus
    | Qt.WindowType.NoDropShadowWindowHint
)


def _font(px, weight=QFont.Weight.Normal):
    f = QFont("Segoe UI")
    f.setPixelSize(px)
    f.setWeight(weight)
    return f


# ---------------------------------------------------------------------------
#  Журнал (для отладки): %LOCALAPPDATA%\zaryadka\zaryadka.log
# ---------------------------------------------------------------------------

LOG_DIR = os.path.join(
    os.environ.get("LOCALAPPDATA") or os.path.dirname(os.path.abspath(__file__)), "zaryadka"
)
LOG_PATH = os.path.join(LOG_DIR, "zaryadka.log")
SETTINGS_PATH = os.path.join(LOG_DIR, "settings.json")
PID_PATH = os.path.join(LOG_DIR, "zaryadka.pid")
_log_lock = threading.Lock()


def log(msg):
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        with _log_lock:
            with open(LOG_PATH, "a", encoding="utf-8") as f:
                stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
                f.write("[%s] %s\n" % (stamp, msg))
    except Exception:
        pass


# ---------------------------------------------------------------------------
#  Пользовательские настройки: %LOCALAPPDATA%\zaryadka\settings.json
#  (меняются через settings_app.py / «настройки.bat»)
# ---------------------------------------------------------------------------


def _clamp(value, lo, hi, fallback):
    try:
        if isinstance(value, bool):
            return fallback
        num = float(value)
        if num != num:  # NaN
            return fallback
        return max(lo, min(hi, num))
    except (TypeError, ValueError):
        return fallback


def _parse_color(value, fallback):
    if not isinstance(value, str):
        return fallback
    c = QColor(value)
    return c if c.isValid() else fallback


def load_user_settings():
    try:
        with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def apply_user_settings():
    """Накладывает settings.json на константы модуля (неизвестные ключи игнорируются)."""
    global HOLD_BATTERY_MS, HOLD_DEVICE_MS, HOLD_LOW_MS, BURST_MS
    global LOW_BATTERY_PCT, SOUND_ENABLED, SOUND_VOLUME
    global WIFI_ENABLED, MUSIC_ENABLED, STARTUP_GREETING_ENABLED
    global CARD_BG, ACCENT_CHARGE, ACCENT_BATTERY, ACCENT_LOW
    global ACCENT_CAMERA, ACCENT_MIC, ACCENT_WIFI, MUSIC_COLORS

    s = load_user_settings()
    if not s:
        return

    HOLD_BATTERY_MS = int(round(_clamp(s.get("hold_battery_ms"), 500, 15000, HOLD_BATTERY_MS)))
    HOLD_DEVICE_MS = int(round(_clamp(s.get("hold_device_ms"), 500, 15000, HOLD_DEVICE_MS)))
    HOLD_LOW_MS = int(round(_clamp(s.get("hold_low_ms"), 1000, 15000, HOLD_LOW_MS)))
    BURST_MS = int(round(_clamp(s.get("burst_ms"), 150, 5000, BURST_MS)))
    LOW_BATTERY_PCT = int(round(_clamp(s.get("low_battery_pct"), 2, 50, LOW_BATTERY_PCT)))
    if "sound_enabled" in s:
        SOUND_ENABLED = bool(s["sound_enabled"])
    SOUND_VOLUME = _clamp(s.get("sound_volume"), 0.0, 1.0, SOUND_VOLUME)
    if "wifi_enabled" in s:
        WIFI_ENABLED = bool(s["wifi_enabled"])
    if "music_enabled" in s:
        MUSIC_ENABLED = bool(s["music_enabled"])
    if "startup_greeting_enabled" in s:
        STARTUP_GREETING_ENABLED = bool(s["startup_greeting_enabled"])

    if "card_opacity" in s:
        alpha = int(round(_clamp(s.get("card_opacity"), 100, 255, CARD_BG.alpha())))
        CARD_BG = QColor(CARD_BG.red(), CARD_BG.green(), CARD_BG.blue(), alpha)

    ACCENT_CAMERA = _parse_color(s.get("camera_color"), ACCENT_CAMERA)
    ACCENT_MIC = _parse_color(s.get("mic_color"), ACCENT_MIC)
    ACCENT_WIFI = _parse_color(s.get("wifi_color"), ACCENT_WIFI)

    def pair(key, current):
        vals = s.get(key)
        if not isinstance(vals, (list, tuple)) or len(vals) != 2:
            return current
        return (
            _parse_color(vals[0], current[0]),
            _parse_color(vals[1], current[1]),
        )

    ACCENT_CHARGE = pair("charge_colors", ACCENT_CHARGE)
    ACCENT_BATTERY = pair("battery_colors", ACCENT_BATTERY)
    ACCENT_LOW = pair("low_colors", ACCENT_LOW)
    MUSIC_COLORS = pair("music_colors", MUSIC_COLORS)
    log("settings applied: %r" % (sorted(s.keys()),))


apply_user_settings()


# ---------------------------------------------------------------------------
#  Звуки событий: короткие «дзынь»/«пиу» через winsound (WAV делаем сами)
# ---------------------------------------------------------------------------

SOUND_RATE = 22050
SOUND_DIR = os.path.join(LOG_DIR, "sounds")

# Ноты: (частота Гц, длительность мс); 0 — пауза.
SOUND_NOTES = {
    "charge_on": [(659.25, 90), (880.0, 90), (1318.51, 190)],
    "charge_off": [(880.0, 100), (659.25, 130), (493.88, 190)],
    "device_on": [(783.99, 80), (1046.5, 140)],
    "device_off": [(1046.5, 80), (698.46, 160)],
    "low": [(987.77, 130), (0, 70), (987.77, 130), (0, 70), (783.99, 230)],
}
_sounds_ready = False


def _synth_wav(path, notes):
    frames = bytearray()
    attack = 0.006
    att_n = max(1, int(attack * SOUND_RATE))
    rel_n = max(1, int(0.015 * SOUND_RATE))
    for freq, dur_ms in notes:
        n = max(1, int(SOUND_RATE * dur_ms / 1000.0))
        if freq <= 0:
            frames.extend(b"\x00\x00" * n)
            continue
        phase = 0.0
        step = 2.0 * math.pi * freq / SOUND_RATE
        for i in range(n):
            env = math.exp(-3.4 * i / n)
            if i < att_n:
                env *= i / att_n
            if i > n - rel_n:
                env *= (n - i) / rel_n
            val = math.sin(phase) + 0.32 * math.sin(2.0 * phase)
            phase += step
            sample = int(max(-1.0, min(1.0, val * env * SOUND_VOLUME / 1.32)) * 32767)
            frames += struct.pack("<h", sample)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        with wave.open(f, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(SOUND_RATE)
            w.writeframes(bytes(frames))


def _ensure_sounds():
    global _sounds_ready
    if _sounds_ready:
        return
    _sounds_ready = True
    if not SOUND_ENABLED:
        return
    for name, notes in SOUND_NOTES.items():
        path = os.path.join(SOUND_DIR, name + ".wav")
        try:
            if not os.path.exists(path):
                _synth_wav(path, notes)
        except Exception as exc:
            log("sound synth error %s: %r" % (name, exc))


def play_sound(name):
    if not SOUND_ENABLED:
        return
    try:
        _ensure_sounds()
        path = os.path.join(SOUND_DIR, name + ".wav")
        if not os.path.exists(path):
            return
        import winsound

        winsound.PlaySound(
            path,
            winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT,
        )
    except Exception as exc:
        log("sound error %s: %r" % (name, exc))


# ---------------------------------------------------------------------------
#  Базовый тост: плавное появление, пауза, плавное исчезновение
# ---------------------------------------------------------------------------


class Toast(QWidget):
    offset_in = QPoint(0, 24)
    offset_out = QPoint(0, 18)

    def __init__(self):
        super().__init__(None, TOAST_FLAGS)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setWindowOpacity(0.0)

        self._home = QPoint(0, 0)
        self._hold = QTimer(self)
        self._hold.setSingleShot(True)
        self._hold.timeout.connect(self._start_hide)
        self._anim_in = None
        self._anim_out = None

    # -- позиционирование --------------------------------------------------
    def _compute_home(self):
        raise NotImplementedError

    def place(self):
        self._compute_home()
        self.move(self._home)

    # -- показ -------------------------------------------------------------
    def present(self, hold_ms):
        if self.isVisible() and self.windowOpacity() > 0.4:
            self._hold.start(hold_ms)
            return
        self._compute_home()
        start = self._home + self.offset_in
        self.move(start)
        self.setWindowOpacity(0.0)
        self.show()
        self.raise_()

        group = QParallelAnimationGroup(self)
        pos = QPropertyAnimation(self, b"pos", self)
        pos.setDuration(300)
        pos.setStartValue(start)
        pos.setEndValue(self._home)
        pos.setEasingCurve(QEasingCurve.Type.OutCubic)
        op = QPropertyAnimation(self, b"windowOpacity", self)
        op.setDuration(240)
        op.setStartValue(0.0)
        op.setEndValue(1.0)
        group.addAnimation(pos)
        group.addAnimation(op)
        self._anim_in = group
        group.start()
        self._hold.start(hold_ms)

    # -- скрытие -----------------------------------------------------------
    def _start_hide(self):
        end = self._home + self.offset_out
        group = QParallelAnimationGroup(self)
        pos = QPropertyAnimation(self, b"pos", self)
        pos.setDuration(340)
        pos.setStartValue(self.pos())
        pos.setEndValue(end)
        pos.setEasingCurve(QEasingCurve.Type.InCubic)
        op = QPropertyAnimation(self, b"windowOpacity", self)
        op.setDuration(340)
        op.setStartValue(self.windowOpacity())
        op.setEndValue(0.0)
        group.addAnimation(pos)
        group.addAnimation(op)
        group.finished.connect(self.hide)
        self._anim_out = group
        group.start()

    # -- отрисовка карточки ------------------------------------------------
    def _paint_card(self, painter, radius=18.0):
        w, h = float(self.width()), float(self.height())
        path = QPainterPath()
        path.addRoundedRect(QRectF(0.5, 0.5, w - 1.0, h - 1.0), radius, radius)
        painter.fillPath(path, CARD_BG)
        painter.setPen(QPen(CARD_BORDER, 1.0))
        painter.drawPath(path)


# ---------------------------------------------------------------------------
#  Тост зарядки (внизу, над «Пуском»)
# ---------------------------------------------------------------------------


class BatteryToast(Toast):
    offset_in = QPoint(0, 26)
    offset_out = QPoint(0, 18)

    def __init__(self):
        super().__init__()
        self._charging = True
        self._percent = -1
        self._text = ""
        self._text_font = _font(15, QFont.Weight.DemiBold)

    def set_state(self, charging, percent):
        self._charging = bool(charging)
        self._percent = percent
        self._text = "Зарядка началась" if charging else "От батареи"
        fm = QFontMetrics(self._text_font)
        width = 10 + 44 + 13 + fm.horizontalAdvance(self._text) + 20
        self.setFixedSize(int(width), 64)
        self.update()

    def _compute_home(self):
        avail = QGuiApplication.primaryScreen().availableGeometry()
        self._home = QPoint(avail.left() + 26, avail.bottom() - self.height() - 24)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self._paint_card(p)

        square = QRectF(10.0, 10.0, 44.0, 44.0)
        sq = QPainterPath()
        sq.addRoundedRect(square, 14.0, 14.0)
        top, bottom = ACCENT_CHARGE if self._charging else ACCENT_BATTERY
        grad = QLinearGradient(square.topLeft(), square.bottomRight())
        grad.setColorAt(0.0, top)
        grad.setColorAt(1.0, bottom)
        p.fillPath(sq, QBrush(grad))

        glyph = square.adjusted(11.0, 11.0, -11.0, -11.0)
        if self._charging:
            self._draw_bolt(p, glyph)
        else:
            self._draw_battery(p, glyph, self._percent)

        p.setFont(self._text_font)
        p.setPen(TEXT_MAIN)
        p.drawText(
            QRectF(67.0, 0.0, float(self.width()) - 81.0, float(self.height())),
            int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
            self._text,
        )

    @staticmethod
    def _draw_bolt(p, rect):
        x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()
        path = QPainterPath()
        path.moveTo(x + w * 0.57, y + h * 0.10)
        path.lineTo(x + w * 0.28, y + h * 0.55)
        path.lineTo(x + w * 0.47, y + h * 0.55)
        path.lineTo(x + w * 0.43, y + h * 0.90)
        path.lineTo(x + w * 0.72, y + h * 0.43)
        path.lineTo(x + w * 0.53, y + h * 0.43)
        path.closeSubpath()
        p.fillPath(path, QColor(255, 255, 255, 242))

    @staticmethod
    def _draw_battery(p, rect, percent):
        body = QRectF(
            rect.x() + rect.width() * 0.06,
            rect.y() + rect.height() * 0.20,
            rect.width() * 0.72,
            rect.height() * 0.60,
        )
        pen = QPen(QColor(255, 255, 255, 236), 2.2)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(body, 3.5, 3.5)

        nub = QRectF(
            body.right() + 2.0,
            body.center().y() - body.height() * 0.18,
            rect.width() * 0.10,
            body.height() * 0.36,
        )
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, 236))
        p.drawRoundedRect(nub, 1.6, 1.6)

        if percent is not None and percent >= 0:
            inner = body.adjusted(3.4, 3.4, -3.4, -3.4)
            level = max(0.04, min(1.0, percent / 100.0))
            p.setBrush(QColor(255, 255, 255, 236))
            p.drawRoundedRect(
                QRectF(inner.x(), inner.y(), inner.width() * level, inner.height()),
                2.0,
                2.0,
            )


# ---------------------------------------------------------------------------
#  Тост «критический заряд» (внизу слева, как зарядка)
# ---------------------------------------------------------------------------


class LowBatteryToast(Toast):
    offset_in = QPoint(0, 26)
    offset_out = QPoint(0, 18)

    def __init__(self):
        super().__init__()
        self._percent = -1
        self._title = "Критический заряд ниже %d%%" % LOW_BATTERY_PCT
        self._sub = ""
        self._title_font = _font(15, QFont.Weight.DemiBold)
        self._sub_font = _font(13)

    def set_state(self, percent):
        self._percent = percent
        self._title = "Критический заряд ниже %d%%" % LOW_BATTERY_PCT
        if percent is not None and percent >= 0:
            self._sub = "Поставьте на зарядку! · осталось %d%%" % percent
        else:
            self._sub = "Поставьте на зарядку!"
        fm_title = QFontMetrics(self._title_font)
        fm_sub = QFontMetrics(self._sub_font)
        text_w = max(
            fm_title.horizontalAdvance(self._title),
            fm_sub.horizontalAdvance(self._sub),
        )
        self.setFixedSize(int(10 + 44 + 13 + text_w + 20), 74)
        self.update()

    def _compute_home(self):
        avail = QGuiApplication.primaryScreen().availableGeometry()
        self._home = QPoint(avail.left() + 26, avail.bottom() - self.height() - 24)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self._paint_card(p)

        square = QRectF(10.0, 15.0, 44.0, 44.0)
        sq = QPainterPath()
        sq.addRoundedRect(square, 14.0, 14.0)
        top, bottom = ACCENT_LOW
        grad = QLinearGradient(square.topLeft(), square.bottomRight())
        grad.setColorAt(0.0, top)
        grad.setColorAt(1.0, bottom)
        p.fillPath(sq, QBrush(grad))

        glyph = square.adjusted(11.0, 11.0, -11.0, -11.0)
        BatteryToast._draw_battery(p, glyph, self._percent)

        p.setFont(self._title_font)
        p.setPen(TEXT_MAIN)
        p.drawText(
            QRectF(67.0, 12.0, float(self.width()) - 81.0, 30.0),
            int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
            self._title,
        )
        p.setFont(self._sub_font)
        p.setPen(TEXT_DIM)
        p.drawText(
            QRectF(67.0, 40.0, float(self.width()) - 81.0, 22.0),
            int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
            self._sub,
        )


# ---------------------------------------------------------------------------
#  Тост устройств (сверху по центру)
# ---------------------------------------------------------------------------


class DeviceToast(Toast):
    offset_in = QPoint(0, -22)
    offset_out = QPoint(0, -26)
    _live = []

    def __init__(self):
        super().__init__()
        self._title = ""
        self._name = ""
        self._accent = ACCENT_OK
        self._title_font = _font(15, QFont.Weight.DemiBold)
        self._name_font = _font(13)
        DeviceToast._live.append(self)

    def dismiss(self):
        """Сразу убрать плашку (без анимации), чтобы не налезала на новую."""
        try:
            self._hold.stop()
        except Exception:
            pass
        for name in ("_anim_in", "_anim_out"):
            anim = getattr(self, name, None)
            if anim is not None:
                try:
                    anim.stop()
                except Exception:
                    pass
                setattr(self, name, None)
        self.setWindowOpacity(0.0)
        self.hide()

    def present(self, hold_ms):
        # Верхняя плашка одна: если уже висит другая (устройство/камера/микрофон/Wi-Fi) —
        # убираем её сразу, иначе две карточки накладываются друг на друга.
        for other in list(DeviceToast._live):
            if other is self:
                continue
            try:
                if other.isVisible():
                    other.dismiss()
            except RuntimeError:
                pass
        super().present(hold_ms)

    def set_status(self, title, subtitle, accent):
        """Любая верхняя плашка: заголовок, подпись, цвет точки."""
        self._title = title
        self._name = subtitle or ""
        self._accent = accent

        fm_title = QFontMetrics(self._title_font)
        fm_name = QFontMetrics(self._name_font)
        text_w = max(
            fm_title.horizontalAdvance(self._title),
            min(fm_name.horizontalAdvance(self._name), 330),
        )
        width = 22 + 9 + 14 + text_w + 22
        self.setFixedSize(int(width), 74)
        self.update()

    def set_state(self, connected, name):
        self.set_status(
            "Устройство подключено" if connected else "Устройство отключено",
            name or "Устройство",
            ACCENT_OK if connected else ACCENT_OFF,
        )

    def _compute_home(self):
        avail = QGuiApplication.primaryScreen().availableGeometry()
        self._home = QPoint(
            avail.left() + (avail.width() - self.width()) // 2,
            avail.top() + 18,
        )

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self._paint_card(p)

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self._accent)
        p.drawEllipse(QRectF(24.0, 33.5, 9.0, 9.0))

        p.setFont(self._title_font)
        p.setPen(TEXT_MAIN)
        p.drawText(
            QRectF(45.0, 12.0, float(self.width()) - 63.0, 30.0),
            int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
            self._title,
        )

        fm = QFontMetrics(self._name_font)
        name = fm.elidedText(self._name, Qt.TextElideMode.ElideRight, self.width() - 63 - 6)
        p.setFont(self._name_font)
        p.setPen(TEXT_DIM)
        p.drawText(
            QRectF(45.0, 40.0, float(self.width()) - 63.0, 22.0),
            int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
            name,
        )


# ---------------------------------------------------------------------------
#  Тост «Сейчас играет»: обложка + название + исполнитель (внизу слева)
# ---------------------------------------------------------------------------


class MusicToast(Toast):
    offset_in = QPoint(0, 26)
    offset_out = QPoint(0, 18)

    def __init__(self):
        super().__init__()
        self._title = ""
        self._artist = ""
        self._cover = None
        self._stack_above = False
        self._title_font = _font(14, QFont.Weight.DemiBold)
        self._artist_font = _font(12)

    def set_track(self, title, artist, cover=None):
        self._title = (title or "").strip() or "Без названия"
        self._artist = (artist or "").strip()
        self._cover = cover
        fm_t = QFontMetrics(self._title_font)
        fm_a = QFontMetrics(self._artist_font)
        text_w = max(
            fm_t.horizontalAdvance(self._title),
            min(fm_a.horizontalAdvance(self._artist), 330),
        )
        text_w = max(90, min(text_w, 330))
        self.setFixedSize(int(12 + 52 + 12 + text_w + 18), 76)
        self.update()

    def _compute_home(self):
        avail = QGuiApplication.primaryScreen().availableGeometry()
        lift = 76 if self._stack_above else 0
        self._home = QPoint(avail.left() + 26, avail.bottom() - self.height() - 24 - lift)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self._paint_card(p)

        art_rect = QRectF(12.0, 12.0, 52.0, 52.0)
        clip = QPainterPath()
        clip.addRoundedRect(art_rect, 12.0, 12.0)
        p.save()
        p.setClipPath(clip)
        if self._cover is not None and not self._cover.isNull():
            size = int(art_rect.width())
            scaled = self._cover.scaled(
                size,
                size,
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            sx = max(0, (scaled.width() - size) // 2)
            sy = max(0, (scaled.height() - size) // 2)
            p.drawPixmap(int(art_rect.x()), int(art_rect.y()), scaled, sx, sy, size, size)
        else:
            grad = QLinearGradient(art_rect.topLeft(), art_rect.bottomRight())
            grad.setColorAt(0.0, MUSIC_COLORS[0])
            grad.setColorAt(1.0, MUSIC_COLORS[1])
            p.fillRect(art_rect, QBrush(grad))
            p.setFont(_font(28, QFont.Weight.Bold))
            p.setPen(QColor(255, 255, 255, 238))
            p.drawText(art_rect, int(Qt.AlignmentFlag.AlignCenter), "♪")
        p.restore()

        x = 76.0
        avail_w = float(self.width()) - x - 14.0
        fm_t = QFontMetrics(self._title_font)
        title = fm_t.elidedText(self._title, Qt.TextElideMode.ElideRight, int(avail_w))
        p.setFont(self._title_font)
        p.setPen(TEXT_MAIN)
        p.drawText(
            QRectF(x, 14.0, avail_w, 26.0),
            int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
            title,
        )

        fm_a = QFontMetrics(self._artist_font)
        artist = fm_a.elidedText(self._artist, Qt.TextElideMode.ElideRight, int(avail_w))
        p.setFont(self._artist_font)
        p.setPen(TEXT_DIM)
        p.drawText(
            QRectF(x, 40.0, avail_w, 22.0),
            int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
            artist,
        )


# ---------------------------------------------------------------------------
#  Питание: GetSystemPowerStatus
# ---------------------------------------------------------------------------


class SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [
        ("ACLineStatus", ctypes.c_ubyte),
        ("BatteryFlag", ctypes.c_ubyte),
        ("BatteryLifePercent", ctypes.c_ubyte),
        ("SystemStatusFlag", ctypes.c_ubyte),
        ("BatteryLifeTime", wintypes.DWORD),
        ("BatteryFullLifeTime", wintypes.DWORD),
    ]


def read_power():
    st = SYSTEM_POWER_STATUS()
    if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(st)):
        return None
    percent = st.BatteryLifePercent
    if percent > 100:
        percent = -1
    return st.ACLineStatus, percent


# ---------------------------------------------------------------------------
#  Устройства: WM_DEVICECHANGE + имя через cfgmgr32
# ---------------------------------------------------------------------------


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class DEVPROPKEY(ctypes.Structure):
    _fields_ = [("fmtid", GUID), ("pid", wintypes.ULONG)]


class DEV_BROADCAST_HDR(ctypes.Structure):
    _fields_ = [
        ("dbch_size", wintypes.DWORD),
        ("dbch_devicetype", wintypes.DWORD),
        ("dbch_reserved", wintypes.DWORD),
    ]


class DEV_BROADCAST_DEVICEINTERFACE(ctypes.Structure):
    _fields_ = [
        ("dbcc_size", wintypes.DWORD),
        ("dbcc_devicetype", wintypes.DWORD),
        ("dbcc_reserved", wintypes.DWORD),
        ("dbcc_classguid", GUID),
        ("dbcc_name", ctypes.c_wchar * 1),
    ]


class DEV_BROADCAST_VOLUME(ctypes.Structure):
    _fields_ = [
        ("dbcv_size", wintypes.DWORD),
        ("dbcv_devicetype", wintypes.DWORD),
        ("dbcv_reserved", wintypes.DWORD),
        ("dbcv_unitmask", wintypes.DWORD),
        ("dbcv_flags", wintypes.WORD),
    ]


WNDPROC = ctypes.WINFUNCTYPE(
    ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
)


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
        ("hIconSm", wintypes.HICON),
    ]


WM_DEVICECHANGE = 0x0219
DBT_DEVICEARRIVAL = 0x8000
DBT_DEVICEREMOVECOMPLETE = 0x8004
DBT_DEVNODES_CHANGED = 0x0007
DBT_DEVTYP_OEM = 0x00000000
DBT_DEVTYP_VOLUME = 0x00000002
DBT_DEVTYP_DEVICEINTERFACE = 0x00000005
DBT_DEVTYP_HANDLE = 0x00000006
DEVICE_NOTIFY_ALL_INTERFACE_CLASSES = 0x00000004
DBTF_MEDIA = 0x0001
DBTF_NET = 0x0002

CR_SUCCESS = 0
DEVPROP_TYPE_STRING = 0x00000012

_FMTID_DEVICE = GUID(
    0xA45C254E,
    0xDF1C,
    0x4EFD,
    (ctypes.c_ubyte * 8)(0x80, 0x20, 0x67, 0xD1, 0x46, 0xA8, 0x50, 0xE0),
)
PK_FRIENDLY_NAME = DEVPROPKEY(_FMTID_DEVICE, 14)
PK_CLASS = DEVPROPKEY(_FMTID_DEVICE, 9)
PK_DEVICE_DESC = DEVPROPKEY(_FMTID_DEVICE, 2)

_cfgmgr32 = ctypes.WinDLL("cfgmgr32", use_last_error=True)
_cfgmgr32.CM_Locate_DevNodeW.argtypes = [
    ctypes.POINTER(wintypes.DWORD),
    wintypes.LPCWSTR,
    wintypes.ULONG,
]
_cfgmgr32.CM_Locate_DevNodeW.restype = wintypes.LONG
_cfgmgr32.CM_Get_DevNode_PropertyW.argtypes = [
    wintypes.DWORD,
    ctypes.POINTER(DEVPROPKEY),
    ctypes.POINTER(wintypes.ULONG),
    ctypes.POINTER(ctypes.c_ubyte),
    ctypes.POINTER(wintypes.ULONG),
    wintypes.ULONG,
]
_cfgmgr32.CM_Get_DevNode_PropertyW.restype = wintypes.LONG


def _locate_devnode(instance_id):
    """Находит devnode: сначала среди работающих, потом среди «фантомных»
    (уже отключённых — чтобы всё равно узнать имя при отключении)."""
    for flags in (0, 1):  # CM_LOCATE_DEVNODE_NORMAL, CM_LOCATE_DEVNODE_PHANTOM
        devinst = wintypes.DWORD(0)
        rc = _cfgmgr32.CM_Locate_DevNodeW(ctypes.byref(devinst), instance_id, flags)
        if rc == CR_SUCCESS:
            return devinst
    return None


def _devnode_prop(instance_id, key):
    devinst = _locate_devnode(instance_id)
    if devinst is None:
        return None
    prop_type = wintypes.ULONG(0)
    size = wintypes.ULONG(0)
    _cfgmgr32.CM_Get_DevNode_PropertyW(
        devinst, ctypes.byref(key), ctypes.byref(prop_type), None, ctypes.byref(size), 0
    )
    if size.value == 0 or size.value > 8192:
        return None
    buf = (ctypes.c_ubyte * size.value)()
    rc = _cfgmgr32.CM_Get_DevNode_PropertyW(
        devinst, ctypes.byref(key), ctypes.byref(prop_type), buf, ctypes.byref(size), 0
    )
    if rc != CR_SUCCESS or prop_type.value != DEVPROP_TYPE_STRING:
        return None
    return bytes(buf[: size.value]).decode("utf-16-le", "replace").rstrip("\x00")


def _instance_from_interface(path):
    if not path:
        return ""
    s = path
    if s.startswith("\\\\?\\"):
        s = s[4:]
    cut = s.rfind("#")
    if cut > 0:
        s = s[:cut]
    return s.replace("#", "\\")


def _device_info(path):
    instance = _instance_from_interface(path)
    if not instance:
        return None
    name = _devnode_prop(instance, PK_FRIENDLY_NAME) or _devnode_prop(instance, PK_DEVICE_DESC) or ""
    cls = _devnode_prop(instance, PK_CLASS) or ""
    return {"id": instance, "name": name.strip(), "cls": cls.strip()}


def _volume_name(letter):
    root = letter + ":\\"
    buf = ctypes.create_unicode_buffer(261)
    ok = ctypes.windll.kernel32.GetVolumeInformationW(root, buf, 261, None, None, None, None, 0)
    label = buf.value.strip() if ok else ""
    if label:
        return "%s (%s:)" % (label, letter)
    return "Съёмный диск (%s:)" % letter


def _volume_infos(unitmask, flags):
    if flags & DBTF_NET:
        return []
    out = []
    for bit in range(26):
        if unitmask & (1 << bit):
            letter = chr(ord("A") + bit)
            out.append({"id": "VOLUME:" + letter, "name": _volume_name(letter), "cls": "Volume"})
    return out


class DeviceWatcher(QObject):
    """Слушает WM_DEVICECHANGE в отдельном потоке и отдаёт сигналы в Qt."""

    changed = pyqtSignal(object, object)  # (added, removed) — списки словарей

    def __init__(self, parent=None):
        super().__init__(parent)
        self._thread = None
        self._hwnd = None

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run, name="device-watcher", daemon=True)
        self._thread.start()

    def _run(self):
        try:
            self._message_loop()
        except Exception:
            # Тихо: уведомления об устройствах просто не будут показываться.
            pass

    def _message_loop(self):
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        user32.DefWindowProcW.argtypes = [
            wintypes.HWND,
            wintypes.UINT,
            wintypes.WPARAM,
            wintypes.LPARAM,
        ]
        user32.DefWindowProcW.restype = ctypes.c_ssize_t
        user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
        user32.RegisterClassExW.restype = wintypes.ATOM
        user32.CreateWindowExW.restype = wintypes.HWND
        user32.RegisterDeviceNotificationW.restype = wintypes.HANDLE
        user32.GetMessageW.argtypes = [
            ctypes.POINTER(wintypes.MSG),
            wintypes.HWND,
            wintypes.UINT,
            wintypes.UINT,
        ]
        user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
        user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
        user32.DispatchMessageW.restype = ctypes.c_ssize_t

        def wnd_proc(hwnd, msg, wparam, lparam):
            if msg == WM_DEVICECHANGE:
                try:
                    if wparam in (DBT_DEVICEARRIVAL, DBT_DEVICEREMOVECOMPLETE) and lparam:
                        header = ctypes.cast(lparam, ctypes.POINTER(DEV_BROADCAST_HDR)).contents
                        dtype = header.dbch_devicetype
                        if dtype == DBT_DEVTYP_DEVICEINTERFACE:
                            iface = ctypes.cast(
                                lparam, ctypes.POINTER(DEV_BROADCAST_DEVICEINTERFACE)
                            ).contents
                            name_addr = (
                                ctypes.addressof(iface)
                                + DEV_BROADCAST_DEVICEINTERFACE.dbcc_name.offset
                            )
                            path = ctypes.wstring_at(name_addr)
                            info = _device_info(path)
                            log("EVENT iface wparam=0x%04X path=%s -> %r" % (wparam, path, info))
                            if info:
                                if wparam == DBT_DEVICEARRIVAL:
                                    self.changed.emit([info], [])
                                else:
                                    self.changed.emit([], [info])
                        elif dtype == DBT_DEVTYP_VOLUME:
                            vol = ctypes.cast(
                                lparam, ctypes.POINTER(DEV_BROADCAST_VOLUME)
                            ).contents
                            infos = _volume_infos(vol.dbcv_unitmask, vol.dbcv_flags)
                            log("EVENT volume wparam=0x%04X mask=0x%X flags=0x%X -> %r"
                                % (wparam, vol.dbcv_unitmask, vol.dbcv_flags, infos))
                            if infos:
                                if wparam == DBT_DEVICEARRIVAL:
                                    self.changed.emit(infos, [])
                                else:
                                    self.changed.emit([], infos)
                        else:
                            log("EVENT other wparam=0x%04X devicetype=%d" % (wparam, dtype))
                except Exception as exc:
                    log("EVENT error: %r" % (exc,))
            return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        proc = WNDPROC(wnd_proc)

        hinst = kernel32.GetModuleHandleW(None)
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = proc
        wc.hInstance = hinst
        wc.lpszClassName = "ZaryadkaDeviceWatcher"
        user32.RegisterClassExW(ctypes.byref(wc))

        hwnd = user32.CreateWindowExW(
            0, wc.lpszClassName, "", 0, 0, 0, 0, 0, None, None, hinst, None
        )
        if not hwnd:
            log("watcher: CreateWindowExW failed err=%d" % ctypes.get_last_error())
            return
        self._hwnd = hwnd

        iface = DEV_BROADCAST_DEVICEINTERFACE()
        iface.dbcc_size = ctypes.sizeof(DEV_BROADCAST_DEVICEINTERFACE)
        iface.dbcc_devicetype = DBT_DEVTYP_DEVICEINTERFACE
        hnotify = user32.RegisterDeviceNotificationW(
            hwnd, ctypes.byref(iface), DEVICE_NOTIFY_ALL_INTERFACE_CLASSES
        )
        log("watcher: hwnd=%s hnotify=%s err=%d"
            % (hwnd, hnotify, ctypes.get_last_error()))

        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))


# ---------------------------------------------------------------------------
#  Фильтр «шума» и выбор самого понятного имени из пачки событий
# ---------------------------------------------------------------------------

# Что НЕ показываем никогда: хабы, контроллеры, «составные USB», встроенное
# Bluetooth-радио, сетевые/сервисные узлы BT (RFCOMM, PAN, AVRCP, Hands-Free,
# GATT-службы, SMS/SIM и т.п.) — всё это перечисляется при включении радио
# и не является «устройством, которое ты воткнул».
EXCLUDE_RE = re.compile(
    r"(root hub|корневой usb|usb hub|usb-концентратор|концентратор usb|"
    r"универсальный usb-концентратор|составное usb|composite device|"
    r"host controller|хост-контроллер|расширяемый хост|enumerator|"
    r"usb 2\.0|usb 3\.0|usb 3\.1|usb 3\.2|"
    r"bluetooth radio|радио bluetooth|wireless bluetooth|"
    r"generic volume|volume shadow|"
    r"usb-устройство ввода|usb input device|"
    r"bluetooth device \(|rfcomm|personal area|tdi\b|"
    r"hands-free|avrcp|транспорт|a2dp|"
    r"служба|профиль доступа|профиль атрибутов|gatt|"
    r"gateway|sms/mms|sim-карт|nearby|"
    r"периферическое устройство bluetooth|универсальная служба атрибутов)",
    re.IGNORECASE,
)

# Какие классы устройств считаем «настоящим» подключаемым устройством.
ALLOWED_CLASSES = {
    "WPD",
    "PortableDevice",
    "DiskDrive",
    "Volume",
    "AudioEndpoint",
    "Bluetooth",
    "HIDClass",
    "Keyboard",
    "Mouse",
    "Camera",
    "Image",
    "Printer",
    "USB",
    "USBDevice",
}

CLASS_RANK = {
    "WPD": 0,
    "PortableDevice": 0,
    "DiskDrive": 1,
    "Volume": 2,
    "AudioEndpoint": 3,
    "Bluetooth": 4,
    "Camera": 5,
    "Image": 5,
    "Printer": 5,
    "HIDClass": 6,
    "Keyboard": 6,
    "Mouse": 6,
    "USB": 7,
    "USBDevice": 7,
}

# Порог «массового перечисления» (включение/выключение Bluetooth-радио,
# перезапуск USB-стека и т.п.): столько событий/имён за одну пачку — это не
# одно устройство, а шум перечисления. После такого — пауза, чтобы не сыпать
# случайными тостами.
BULK_EVENTS = 40
BULK_NAMES = 3
MUTE_AFTER_BULK_S = 8.0


def _candidate(dev):
    """Имя, если устройство похоже на настоящее и понятное человеку, иначе None."""
    name = (dev.get("name") or "").strip()
    cls = (dev.get("cls") or "").strip()
    if not name or cls not in ALLOWED_CLASSES:
        return None
    if EXCLUDE_RE.search(name):
        return None
    return name


def collect_names(devices):
    """Уникальные имена-кандидаты в порядке приоритета классов."""
    ordered = sorted(
        devices,
        key=lambda d: CLASS_RANK.get((d.get("cls") or "").strip(), 99),
    )
    names = []
    for dev in ordered:
        name = _candidate(dev)
        if name and name not in names:
            names.append(name)
    return names


# ---------------------------------------------------------------------------
#  Камера и микрофон: кто прямо сейчас их использует
#  (журнал ConsentStore в реестре Windows 10/11)
# ---------------------------------------------------------------------------

CONSENT_ROOT = (
    r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore"
)

MEDIA_APP_NAMES = {
    "chrome": "Google Chrome",
    "msedge": "Microsoft Edge",
    "firefox": "Mozilla Firefox",
    "browser": "Браузер",
    "telegram": "Telegram",
    "discord": "Discord",
    "zoom": "Zoom",
    "obs64": "OBS Studio",
    "obs32": "OBS Studio",
    "skype": "Skype",
    "teams": "Microsoft Teams",
    "ms-teams": "Microsoft Teams",
    "whatsapp": "WhatsApp",
    "max": "MAX",
    "max-service": "MAX",
    "code": "Visual Studio Code",
    "javaw": "Minecraft",
    "java": "Java",
    "python": "Python",
    "pythonw": "Python",
    "windowscamera": "Камера",
    "whatsappdesktop": "WhatsApp",
    "turbowarpdesktop": "TurboWarp",
    "windowssecurity": "Безопасность Windows",
}

_media_name_cache = {}


def _reg_active_start(path):
    """FILETIME запуска, если приложение СЕЙЧАС использует камеру/микрофон."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as k:
            start, _ = winreg.QueryValueEx(k, "LastUsedTimeStart")
            stop, _ = winreg.QueryValueEx(k, "LastUsedTimeStop")
    except OSError:
        return None
    try:
        start_i, stop_i = int(start), int(stop)
    except (TypeError, ValueError):
        return None
    if start_i > 0 and stop_i == 0:
        return start_i
    return None


def _media_app_name(raw, nonpackaged):
    key = (nonpackaged, raw)
    if key in _media_name_cache:
        return _media_name_cache[key]
    if nonpackaged:
        path = raw.replace("#", "\\")
        low = path.lower()
        exe = os.path.basename(path).lower()
        stem = exe[:-4] if exe.endswith(".exe") else exe
        if "yandexbrowser" in low:
            name = "Яндекс Браузер"
        elif "minecraft" in low:
            name = "Minecraft"
        elif "capcut" in low:
            name = "CapCut"
        elif "nvidia" in low:
            name = "NVIDIA"
        else:
            name = (
                MEDIA_APP_NAMES.get(stem)
                or MEDIA_APP_NAMES.get(stem.replace("-", " "))
                or (stem[:1].upper() + stem[1:] if stem else "Приложение")
            )
    else:
        tail = raw.split("_")[0].split(".")[-1]
        low = tail.lower()
        name = MEDIA_APP_NAMES.get(low) or re.sub(r"(?<=[a-z])(?=[A-Z])", " ", tail)
    _media_name_cache[key] = name
    return name


def active_consent_apps(subkey):
    """Список (время_запуска, имя_приложения), кто сейчас использует
    камеру ('webcam') или микрофон ('microphone')."""
    base = CONSENT_ROOT + "\\" + subkey
    active = []
    try:
        root = winreg.OpenKey(winreg.HKEY_CURRENT_USER, base)
    except OSError:
        return active
    with root:
        idx = 0
        while True:
            try:
                child = winreg.EnumKey(root, idx)
            except OSError:
                break
            idx += 1
            child_path = base + "\\" + child
            if child.lower() == "nonpackaged":
                try:
                    np = winreg.OpenKey(winreg.HKEY_CURRENT_USER, child_path)
                except OSError:
                    continue
                with np:
                    j = 0
                    while True:
                        try:
                            app_key = winreg.EnumKey(np, j)
                        except OSError:
                            break
                        j += 1
                        st = _reg_active_start(child_path + "\\" + app_key)
                        if st:
                            active.append((st, _media_app_name(app_key, True)))
            else:
                st = _reg_active_start(child_path)
                if st:
                    active.append((st, _media_app_name(child, False)))
    active.sort(reverse=True)
    return active


# ---------------------------------------------------------------------------
#  Wi-Fi: подключение / отключение (netsh wlan show interfaces)
# ---------------------------------------------------------------------------


def _decode_console(raw):
    for enc in ("utf-8", "cp866", "cp1251"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def parse_wifi_output(text):
    """Возвращает имя сети (SSID), если Wi-Fi подключён, иначе None."""
    ssid = None
    for line in text.splitlines():
        m = re.match(r"^\s*SSID\s*:\s*(.*?)\s*$", line)
        if m:
            val = m.group(1).strip()
            if val:
                ssid = val
    return ssid


def read_wifi_state():
    """(connected, ssid) или None, если netsh не ответил."""
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        res = subprocess.run(
            ["netsh", "wlan", "show", "interfaces"],
            capture_output=True,
            creationflags=flags,
            timeout=4,
        )
        if res.returncode != 0:
            return None
        ssid = parse_wifi_output(_decode_console(res.stdout))
        return (ssid is not None, ssid or "")
    except Exception:
        return None


class WifiWatcher(QObject):
    changed = pyqtSignal(object)  # (connected, ssid, old_ssid)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._thread = None
        self._stop = threading.Event()

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="wifi-watcher", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.5)

    def _run(self):
        try:
            last = read_wifi_state()
            if last is None:
                last = (False, "")
            log("WIFI initial connected=%s ssid=%r" % (last[0], last[1]))
            while not self._stop.wait(2.5):
                cur = read_wifi_state()
                if cur is None or cur == last:
                    continue
                old = last
                last = cur
                log("WIFI %r -> %r" % (old, cur))
                self.changed.emit((cur[0], cur[1], old[1]))
        except Exception as exc:
            log("wifi watcher error: %r" % (exc,))


# ---------------------------------------------------------------------------
#  Музыка: Windows SMTC — что играет сейчас (название, исполнитель, обложка)
# ---------------------------------------------------------------------------


class MediaWatcher(QObject):
    track_changed = pyqtSignal(object)  # {"title", "artist", "thumb": bytes|None}

    def __init__(self, parent=None):
        super().__init__(parent)
        self._thread = None
        self._stop = threading.Event()

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="media-watcher", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.5)

    def _run(self):
        try:
            ctypes.windll.ole32.CoInitializeEx(None, 0x0)  # COINIT_MULTITHREADED
        except Exception:
            pass
        try:
            asyncio.run(self._loop())
        except Exception as exc:
            log("media watcher stopped: %r" % (exc,))
        finally:
            try:
                ctypes.windll.ole32.CoUninitialize()
            except Exception:
                pass

    async def _loop(self):
        try:
            from winrt.windows.media.control import (
                GlobalSystemMediaTransportControlsSessionManager as MediaManager,
                GlobalSystemMediaTransportControlsSessionPlaybackStatus as PlaybackStatus,
            )
            from winrt.windows.storage.streams import DataReader
        except Exception as exc:
            log("media: winrt unavailable: %r" % (exc,))
            return

        log("MUSIC watcher started")
        mgr = None
        last_playing = False
        last_key = None
        last_diag = "?"
        errors = 0
        while not self._stop.is_set():
            try:
                if mgr is None:
                    mgr = await MediaManager.request_async()
                cur = mgr.get_current_session()
                if cur is None:
                    diag = None
                    if diag != last_diag:
                        last_diag = diag
                        log("media state: no active session")
                    last_playing = False
                    last_key = None
                else:
                    info = await cur.try_get_media_properties_async()
                    status = cur.get_playback_info().playback_status
                    playing = status == PlaybackStatus.PLAYING
                    title = (info.title or "").strip()
                    artist = (info.artist or "").strip()
                    key = (title, artist)
                    diag = (int(status), title, artist, bool(info.thumbnail))
                    if diag != last_diag:
                        last_diag = diag
                        log("media state: status=%r title=%r artist=%r thumb=%s"
                            % (int(status), title, artist, diag[3]))
                    if playing and (not last_playing or key != last_key):
                        thumb = None
                        try:
                            if info.thumbnail is not None:
                                stream = await info.thumbnail.open_read_async()
                                size = int(stream.size)
                                if 0 < size <= 2_000_000:
                                    reader = DataReader(stream.get_input_stream_at(0))
                                    await reader.load_async(size)
                                    thumb = bytes(reader.read_buffer(size))
                        except Exception as exc:
                            log("media thumb error: %r" % (exc,))
                        if title or artist:
                            log(
                                "MUSIC track title=%r artist=%r thumb=%s"
                                % (title, artist, len(thumb) if thumb else 0)
                            )
                            self.track_changed.emit(
                                {"title": title, "artist": artist, "thumb": thumb}
                            )
                    last_playing = playing
                    last_key = key
                errors = 0
            except Exception as exc:
                errors += 1
                if errors <= 3 or errors % 20 == 0:
                    log("media poll error #%d: %r" % (errors, exc))
                if errors % 10 == 0:
                    mgr = None
            await asyncio.sleep(1.0)


# ---------------------------------------------------------------------------
#  Приложение
# ---------------------------------------------------------------------------


def get_display_username():
    """Имя пользователя Windows: отображаемое, если задано, иначе логин."""
    try:
        buf = ctypes.create_unicode_buffer(256)
        size = wintypes.ULONG(256)
        fn = ctypes.windll.secur32.GetUserNameExW
        fn.argtypes = [wintypes.ULONG, wintypes.LPWSTR, ctypes.POINTER(wintypes.ULONG)]
        fn.restype = wintypes.BOOLEAN
        if fn(3, buf, ctypes.byref(size)) and buf.value.strip():  # NameDisplay
            return buf.value.strip()
    except Exception:
        pass
    try:
        user = os.environ.get("USERNAME") or os.getlogin()
    except Exception:
        user = ""
    return (user or "пользователь").strip()


class App(QObject):
    def __init__(self, monitor=True):
        super().__init__()
        self.battery = BatteryToast()
        self.device = DeviceToast()
        self.low = LowBatteryToast()
        self.wifi = DeviceToast()
        self.music = MusicToast()
        self.monitor = bool(monitor)
        _ensure_sounds()

        self._last_ac = None
        self._low_warned = False
        self._media_prev = {}
        self._add_burst = []
        self._remove_burst = []
        self._pending_removal = None
        self._names = {}
        self._mute_until = 0.0
        self._last_shown = (None, None, 0.0)
        self._wifi_name = ""

        self._power_timer = QTimer(self)
        self._power_timer.setInterval(700)
        self._power_timer.timeout.connect(self._poll_power)

        self._media_timer = QTimer(self)
        self._media_timer.setInterval(600)
        self._media_timer.timeout.connect(self._poll_media)

        self._burst = QTimer(self)
        self._burst.setSingleShot(True)
        self._burst.timeout.connect(self._flush_devices)

        self._chain = QTimer(self)
        self._chain.setSingleShot(True)
        self._chain.timeout.connect(self._flush_devices)

        self.watcher = DeviceWatcher(self)
        self.watcher.changed.connect(self._on_devices)

        self.wifi_watcher = WifiWatcher(self)
        self.wifi_watcher.changed.connect(self._on_wifi)

        self.media_watcher = MediaWatcher(self)
        self.media_watcher.track_changed.connect(self._on_music)

        if self.monitor:
            self._power_timer.start()
            self._media_timer.start()
            self.watcher.start()
            self.wifi_watcher.start()
            self.media_watcher.start()
            QTimer.singleShot(GREETING_DELAY_MS, self._show_greeting)

    def shutdown(self):
        """Останавливает опросы/watchers и прячет плашки (для демо-режима)."""
        for timer in (self._power_timer, self._media_timer, self._burst, self._chain):
            try:
                timer.stop()
            except Exception:
                pass
        for watcher in (self.watcher, self.wifi_watcher, self.media_watcher):
            try:
                watcher.stop()
            except Exception:
                pass
        for toast in (self.battery, self.device, self.low, self.wifi, self.music):
            try:
                toast.hide()
                toast.deleteLater()
            except Exception:
                pass

    # -- приветствие при запуске / входе в систему --------------------------
    def _show_greeting(self):
        if not STARTUP_GREETING_ENABLED:
            log("GREETING skipped (disabled in settings)")
            return
        title = "Здравствуйте, %s!" % get_display_username()
        log("GREETING TOAST %r" % title)
        self.device.set_status(title, "Приложение работает в фоне", ACCENT_OK)
        self.device.present(HOLD_DEVICE_MS)

    # -- Wi-Fi --------------------------------------------------------------
    def _on_wifi(self, state):
        connected, ssid, old_ssid = state
        if connected:
            self._wifi_name = ssid or self._wifi_name
            title, accent, sound = "Wi-Fi подключён", ACCENT_WIFI, "device_on"
            name = ssid or "Сеть"
        else:
            title, accent, sound = "Wi-Fi отключён", ACCENT_OFF, "device_off"
            name = old_ssid or self._wifi_name or "Подключение потеряно"
        log("WIFI TOAST %r name=%r enabled=%s" % (title, name, WIFI_ENABLED))
        if not WIFI_ENABLED:
            return
        self.wifi.set_status(title, name, accent)
        self.wifi.present(HOLD_DEVICE_MS)
        play_sound(sound)

    # -- Музыка -------------------------------------------------------------
    def _on_music(self, info):
        if not MUSIC_ENABLED:
            log("MUSIC toast skipped (disabled in settings)")
            return
        title = (info.get("title") or "").strip() or "Без названия"
        artist = (info.get("artist") or "").strip()
        cover = None
        raw = info.get("thumb")
        if raw:
            try:
                pm = QPixmap()
                if pm.loadFromData(raw):
                    cover = pm
            except Exception:
                cover = None
        log("MUSIC TOAST %r — %r cover=%s" % (title, artist, bool(cover)))
        self.music._stack_above = self.battery.isVisible() or self.low.isVisible()
        self.music.set_track(title, artist, cover)
        self.music.present(HOLD_BATTERY_MS + 800)

    # -- питание -----------------------------------------------------------
    def _show_low(self, percent):
        if self._low_warned:
            return
        self._low_warned = True
        log("LOW pct=%r -> warning" % (percent,))
        self.low.set_state(percent)
        self.low.present(HOLD_LOW_MS)
        play_sound("low")

    def _poll_power(self):
        state = read_power()
        if state is None:
            return
        ac, percent = state
        if self._last_ac is None:
            self._last_ac = ac
        elif ac != self._last_ac:
            self._last_ac = ac
            log("POWER ac=%d pct=%d (%s)" % (ac, percent, "charging" if ac == 1 else "battery"))
            low_now = (
                ac == 0
                and percent is not None
                and 0 <= percent <= LOW_BATTERY_PCT
            )
            if low_now:
                # Вместо «От батареи» сразу показываем критический заряд.
                self._show_low(percent)
            else:
                self.battery.set_state(ac == 1, percent)
                self.battery.present(HOLD_BATTERY_MS)
                play_sound("charge_on" if ac == 1 else "charge_off")

        if ac == 1:
            self._low_warned = False
        elif percent is not None and 0 <= percent <= LOW_BATTERY_PCT:
            self._show_low(percent)

    # -- камера и микрофон -------------------------------------------------
    def _show_media(self, category, on, app):
        if category == "camera":
            title = "Камера включена" if on else "Камера выключена"
            accent = ACCENT_CAMERA if on else ACCENT_OFF
        else:
            title = "Микрофон подключен" if on else "Микрофон отключен"
            accent = ACCENT_MIC if on else ACCENT_OFF
        log("MEDIA TOAST %s %r app=%r" % (category, title, app))
        self.device.set_status(title, app, accent)
        self.device.present(HOLD_DEVICE_MS)
        play_sound("device_on" if on else "device_off")

    def _poll_media(self):
        events = []
        for category, subkey in (("camera", "webcam"), ("microphone", "microphone")):
            active = active_consent_apps(subkey)
            app = active[0][1] if active else None
            if category not in self._media_prev:
                self._media_prev[category] = app
                if app:
                    log("MEDIA initial %s active app=%r" % (category, app))
                continue
            prev = self._media_prev[category]
            if app == prev:
                continue
            self._media_prev[category] = app
            log("MEDIA %s %r -> %r" % (category, prev, app))
            if app:
                events.append((category, True, app))
            else:
                events.append((category, False, prev or "Приложение"))
        # Если камера и микрофон включились разом (Zoom, Discord и т.п.) —
        # показываем плашки по очереди, а не одну поверх другой.
        for i, (category, on, app) in enumerate(events):
            if i == 0:
                self._show_media(category, on, app)
            else:
                QTimer.singleShot(
                    i * (HOLD_DEVICE_MS + 400),
                    lambda c=category, o=on, a=app: self._show_media(c, o, a),
                )

    # -- устройства --------------------------------------------------------
    def _on_devices(self, added, removed):
        log(
            "APP added=%r removed=%r"
            % (
                [(d.get("name"), d.get("cls")) for d in added],
                [(d.get("name"), d.get("cls")) for d in removed],
            )
        )
        for dev in added:
            self._names[dev.get("id")] = dev.get("name")
            self._add_burst.append(dev)
        for dev in removed:
            dev = dict(dev)
            if not dev.get("name"):
                dev["name"] = self._names.get(dev.get("id")) or ""
            self._names.pop(dev.get("id"), None)
            self._remove_burst.append(dev)
        self._burst.start(BURST_MS)

    def _flush_devices(self):
        added, removed = self._add_burst, self._remove_burst
        self._add_burst, self._remove_burst = [], []
        pending = self._pending_removal
        self._pending_removal = None

        add_names = collect_names(added)
        rem_names = collect_names(removed)
        if pending and pending not in rem_names:
            rem_names.insert(0, pending)

        now = time.monotonic()
        bulk = (
            len(added) + len(removed) > BULK_EVENTS
            or len(add_names) > BULK_NAMES
            or len(rem_names) > BULK_NAMES
        )
        log(
            "BURST events=%d add_names=%r rem_names=%r bulk=%s muted=%s"
            % (
                len(added) + len(removed),
                add_names,
                rem_names,
                bulk,
                now < self._mute_until,
            )
        )
        if bulk:
            # Перечисление кучи устройств разом (радио BT, USB-стек и т.п.) —
            # не повод сыпать тостами; заодно притихнем на несколько секунд.
            self._mute_until = now + MUTE_AFTER_BULK_S
            return
        if now < self._mute_until:
            return

        best_add = add_names[0] if add_names else None
        best_rem = rem_names[0] if rem_names else None

        if best_add and best_rem:
            self._show(True, best_add, now)
            self._pending_removal = best_rem
            self._chain.start(HOLD_DEVICE_MS + 500)
        elif best_add:
            self._show(True, best_add, now)
        elif best_rem:
            self._show(False, best_rem, now)

    def _show(self, connected, name, now):
        kind = bool(connected)
        last_kind, last_name, last_at = self._last_shown
        if last_kind is kind and last_name == name and now - last_at < 4.0:
            log("TOAST skipped duplicate %s %r" % ("on" if kind else "off", name))
            return
        self._last_shown = (kind, name, now)
        log("TOAST %s %r" % ("on" if kind else "off", name))
        self.device.set_state(kind, name)
        self.device.present(HOLD_DEVICE_MS)
        play_sound("device_on" if kind else "device_off")


# ---------------------------------------------------------------------------
#  Демо-режим для проверки вида (python app.py --test)
# ---------------------------------------------------------------------------


def run_demo(app: QApplication):
    controller = App(monitor=False)

    def show_charge():
        controller.battery.set_state(True, 76)
        controller.battery.present(3000)
        play_sound("charge_on")

    def show_device_on():
        controller.device.set_state(True, "Redmi Note 14S")
        controller.device.present(3000)
        play_sound("device_on")

    def show_battery():
        controller.battery.set_state(False, 76)
        controller.battery.present(3000)
        play_sound("charge_off")

    def show_device_off():
        controller.device.set_state(False, "Redmi Note 14S")
        controller.device.present(3000)
        play_sound("device_off")

    def show_low():
        controller.low.set_state(15)
        controller.low.present(3800)
        play_sound("low")

    def show_camera():
        controller.device.set_status("Камера включена", "Google Chrome", ACCENT_CAMERA)
        controller.device.present(3000)
        play_sound("device_on")

    def show_mic():
        controller.device.set_status("Микрофон подключен", "OBS Studio", ACCENT_MIC)
        controller.device.present(3000)
        play_sound("device_on")

    def show_wifi():
        controller.wifi.set_status("Wi-Fi подключён", "Home 6_2 5G", ACCENT_WIFI)
        controller.wifi.present(3000)
        play_sound("device_on")

    def show_music():
        pm = QPixmap(104, 104)
        pm.fill(QColor(0, 0, 0, 0))
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        grad = QLinearGradient(0.0, 0.0, 104.0, 104.0)
        grad.setColorAt(0.0, MUSIC_COLORS[0])
        grad.setColorAt(1.0, MUSIC_COLORS[1])
        p.fillRect(0, 0, 104, 104, QBrush(grad))
        p.setFont(_font(44, QFont.Weight.Bold))
        p.setPen(QColor(255, 255, 255, 235))
        p.drawText(pm.rect(), int(Qt.AlignmentFlag.AlignCenter), "♪")
        p.end()
        controller.music.set_track("Название песни", "Исполнитель", pm)
        controller.music.present(3000)

    QTimer.singleShot(400, show_charge)
    QTimer.singleShot(2300, show_device_on)
    QTimer.singleShot(4300, show_battery)
    QTimer.singleShot(6300, show_device_off)
    QTimer.singleShot(8300, show_low)
    QTimer.singleShot(9800, show_camera)
    QTimer.singleShot(13200, show_mic)
    QTimer.singleShot(15600, show_wifi)
    QTimer.singleShot(18600, show_music)
    QTimer.singleShot(22400, app.quit)
    return controller


# ---------------------------------------------------------------------------
#  PID-файл: по нему окно настроек понимает, запущена ли «Зарядка»
# ---------------------------------------------------------------------------


def _write_pid():
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        with open(PID_PATH, "w", encoding="ascii") as f:
            f.write(str(os.getpid()))
    except OSError:
        pass


def _clear_pid():
    try:
        with open(PID_PATH, "r", encoding="ascii") as f:
            owner = f.read().strip()
        if owner == str(os.getpid()):
            os.remove(PID_PATH)
    except OSError:
        pass


def main():
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)

    if "--test" in sys.argv:
        run_demo(app)
        return app.exec()

    log("=== start pid=%d ===" % os.getpid())
    _write_pid()
    controller = App()
    app._controller = controller
    try:
        return app.exec()
    finally:
        _clear_pid()


if __name__ == "__main__":
    sys.exit(main())
