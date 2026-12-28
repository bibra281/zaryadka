# -*- coding: utf-8 -*-
"""Настройки «Зарядки» — отдельное окно для изменения параметров уведомлений.

Меняет файл %LOCALAPPDATA%\\zaryadka\\settings.json, который читает app.py.
Запуск без консоли: настройки.bat
"""

import ctypes
import json
import os
import subprocess
import sys
import time
from ctypes import wintypes

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QColorDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
APP_DIR = os.path.join(os.environ.get("LOCALAPPDATA") or BASE_DIR, "zaryadka")
SETTINGS_PATH = os.path.join(APP_DIR, "settings.json")
PID_PATH = os.path.join(APP_DIR, "zaryadka.pid")
STARTUP_LNK_NAME = "Zaryadka.lnk"

DEFAULTS = {
    "hold_battery_ms": 2400,
    "hold_device_ms": 2800,
    "hold_low_ms": 3800,
    "burst_ms": 900,
    "low_battery_pct": 20,
    "sound_enabled": True,
    "sound_volume": 0.22,
    "wifi_enabled": True,
    "music_enabled": True,
    "startup_greeting_enabled": True,
    "card_opacity": 236,
    "camera_color": "#5caaff",
    "mic_color": "#ba82ff",
    "wifi_color": "#4cc9f0",
    "charge_colors": ["#38e88d", "#10a860"],
    "battery_colors": ["#ffbe5c", "#e27e22"],
    "low_colors": ["#ff6a6a", "#c42230"],
    "music_colors": ["#ff70b2", "#7854ff"],
}

# (ключ, минимум, максимум, шаг, подпись, формат значения)
SLIDERS = [
    ("hold_battery_ms", 500, 8000, 100, "Зарядка висит", "sec1"),
    ("hold_device_ms", 500, 8000, 100, "Устройство висит", "sec1"),
    ("hold_low_ms", 1000, 8000, 100, "Критический заряд висит", "sec1"),
    ("burst_ms", 200, 3000, 50, "Склейка событий", "sec2"),
    ("low_battery_pct", 2, 50, 1, "Порог низкого заряда", "pct"),
]


def _clamp(value, lo, hi, fallback):
    try:
        if isinstance(value, bool):
            return fallback
        num = float(value)
        if num != num:
            return fallback
        return max(lo, min(hi, num))
    except (TypeError, ValueError):
        return fallback


def _valid_color(value, fallback):
    if isinstance(value, str) and QColor(value).isValid():
        return QColor(value).name()
    return fallback


def load_settings():
    data = dict(DEFAULTS)
    data["charge_colors"] = list(DEFAULTS["charge_colors"])
    data["battery_colors"] = list(DEFAULTS["battery_colors"])
    data["low_colors"] = list(DEFAULTS["low_colors"])
    data["music_colors"] = list(DEFAULTS["music_colors"])
    try:
        with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except Exception:
        raw = {}
    if not isinstance(raw, dict):
        raw = {}

    for key, lo, hi, _step, _label, _fmt in SLIDERS:
        data[key] = int(round(_clamp(raw.get(key), lo, hi, DEFAULTS[key])))
    for key in ("sound_enabled", "wifi_enabled", "music_enabled", "startup_greeting_enabled"):
        if key in raw:
            data[key] = bool(raw[key])
    data["sound_volume"] = round(_clamp(raw.get("sound_volume"), 0.0, 1.0, DEFAULTS["sound_volume"]), 3)
    data["card_opacity"] = int(round(_clamp(raw.get("card_opacity"), 100, 255, DEFAULTS["card_opacity"])))
    data["camera_color"] = _valid_color(raw.get("camera_color"), DEFAULTS["camera_color"])
    data["mic_color"] = _valid_color(raw.get("mic_color"), DEFAULTS["mic_color"])
    data["wifi_color"] = _valid_color(raw.get("wifi_color"), DEFAULTS["wifi_color"])
    for key in ("charge_colors", "battery_colors", "low_colors", "music_colors"):
        vals = raw.get(key)
        if isinstance(vals, (list, tuple)) and len(vals) == 2:
            data[key] = [
                _valid_color(vals[0], DEFAULTS[key][0]),
                _valid_color(vals[1], DEFAULTS[key][1]),
            ]
    return data


def write_settings(data):
    os.makedirs(APP_DIR, exist_ok=True)
    tmp = SETTINGS_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, SETTINGS_PATH)


def _pythonw_exe():
    exe = os.path.abspath(sys.executable)
    if os.path.basename(exe).lower() == "python.exe":
        candidate = os.path.join(os.path.dirname(exe), "pythonw.exe")
        if os.path.exists(candidate):
            return candidate
    return exe


def _no_window():
    return getattr(subprocess, "CREATE_NO_WINDOW", 0)


# --- Автозагрузка (ярлык Zaryadka.lnk в папке «Автозагрузка») -----------------


def _startup_lnk_path():
    appdata = os.environ.get("APPDATA")
    if not appdata:
        return None
    return os.path.join(
        appdata, "Microsoft", "Windows", "Start Menu", "Programs", "Startup", STARTUP_LNK_NAME
    )


def is_autostart_enabled():
    lnk = _startup_lnk_path()
    return bool(lnk and os.path.exists(lnk))


def set_autostart(enabled):
    """Включает/выключает автозагрузку «Зарядки». True — если получилось."""
    lnk = _startup_lnk_path()
    if not lnk:
        return False
    try:
        if not enabled:
            if os.path.exists(lnk):
                os.remove(lnk)
            return True
        app = os.path.join(BASE_DIR, "app.py")
        env = dict(os.environ)
        env["ZARYADKA_LNK"] = lnk
        env["ZARYADKA_TARGET"] = _pythonw_exe()
        env["ZARYADKA_ARGS"] = '"%s"' % app
        env["ZARYADKA_WORKDIR"] = BASE_DIR
        script = (
            "$ws = New-Object -ComObject WScript.Shell; "
            "$s = $ws.CreateShortcut($env:ZARYADKA_LNK); "
            "$s.TargetPath = $env:ZARYADKA_TARGET; "
            "$s.Arguments = $env:ZARYADKA_ARGS; "
            "$s.WorkingDirectory = $env:ZARYADKA_WORKDIR; "
            "$s.WindowStyle = 7; "
            "$s.Save()"
        )
        res = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-WindowStyle",
                "Hidden",
                "-Command",
                script,
            ],
            env=env,
            creationflags=_no_window(),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=20,
        )
        return res.returncode == 0 and os.path.exists(lnk)
    except Exception:
        return False


# --- Запуск / остановка / статус «Зарядки» ------------------------------------


def _pid_alive(pid):
    try:
        pid = int(pid)
        if pid <= 0:
            return False
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        # PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE
        handle = k32.OpenProcess(0x1000 | 0x00100000, False, pid)
        if not handle:
            return False
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(len(buf))
            k32.QueryFullProcessImageNameW.argtypes = [
                wintypes.HANDLE,
                wintypes.DWORD,
                wintypes.LPWSTR,
                ctypes.POINTER(wintypes.DWORD),
            ]
            k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
            k32.WaitForSingleObject.restype = wintypes.DWORD
            ok = k32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size))
            if not ok or "python" not in os.path.basename(buf.value).lower():
                return False
            return k32.WaitForSingleObject(handle, 0) == 0x102  # WAIT_TIMEOUT — жив
        finally:
            k32.CloseHandle(handle)
    except Exception:
        return False


def is_zaryadka_running():
    try:
        with open(PID_PATH, "r", encoding="ascii") as f:
            pid = int(f.read().strip())
    except Exception:
        return False
    if _pid_alive(pid):
        return True
    try:
        os.remove(PID_PATH)
    except OSError:
        pass
    return False


def stop_zaryadka():
    """Останавливает все pythonw-процессы «Зарядки» (app.py)."""
    script = (
        "Get-CimInstance Win32_Process -Filter \"Name='pythonw.exe'\" | "
        "Where-Object { $_.CommandLine -like '*zaryadka*app.py*' } | "
        "ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
        cwd=BASE_DIR,
        creationflags=_no_window(),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=20,
    )
    for _ in range(15):
        if not is_zaryadka_running():
            break
        time.sleep(0.1)


def start_zaryadka():
    """Запускает «Зарядку» в фоне (pythonw, без консоли)."""
    if is_zaryadka_running():
        return
    subprocess.Popen(
        [_pythonw_exe(), os.path.join(BASE_DIR, "app.py")],
        cwd=BASE_DIR,
        creationflags=_no_window(),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def restart_zaryadka():
    stop_zaryadka()
    start_zaryadka()


def start_test():
    """Демо-режим «Зарядки» (~22 с, 9 плашек) с текущими настройками."""
    subprocess.Popen(
        [_pythonw_exe(), os.path.join(BASE_DIR, "app.py"), "--test"],
        cwd=BASE_DIR,
        creationflags=_no_window(),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _fmt_value(mode, value):
    if mode == "sec1":
        return ("%.1f с" % (value / 1000.0)).replace(".", ",")
    if mode == "sec2":
        return ("%.2f с" % (value / 1000.0)).replace(".", ",")
    if mode == "pct":
        return "%d%%" % value
    if mode == "alpha":
        return "%d%%" % round(value / 255.0 * 100)
    return str(value)


def _text_color_for(hex_color):
    c = QColor(hex_color)
    lum = 0.2126 * c.red() + 0.7152 * c.green() + 0.0722 * c.blue()
    return "#0b0e12" if lum > 140 else "#f4f6fa"


class ColorButton(QPushButton):
    def __init__(self, color, title, on_change=None):
        super().__init__()
        self._title = title
        self._on_change = on_change
        self._color = QColor(color).name()
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(30)
        self.setMinimumWidth(108)
        self.clicked.connect(self._pick)
        self._refresh()

    def color(self):
        return self._color

    def set_color(self, color):
        self._color = QColor(color).name()
        self._refresh()

    def _refresh(self):
        self.setText(self._color.upper())
        self.setStyleSheet(
            "QPushButton { background-color: %s; color: %s; border: 1px solid #2c323c;"
            " border-radius: 8px; font-size: 12px; font-weight: 700; padding: 3px 8px; }"
            "QPushButton:hover { border: 1px solid #f4f6fa; }" % (self._color, _text_color_for(self._color))
        )

    def _pick(self):
        chosen = QColorDialog.getColor(QColor(self._color), self, self._title)
        if chosen.isValid():
            self._color = chosen.name()
            self._refresh()
            if self._on_change:
                self._on_change()


class SliderRow(QWidget):
    def __init__(self, label, lo, hi, step, mode, on_change=None):
        super().__init__()
        self._mode = mode
        self._on_change = on_change
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(12)

        self.label = QLabel(label)
        self.label.setObjectName("rowLabel")
        self.label.setFixedWidth(210)

        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(lo, hi)
        self.slider.setSingleStep(step)
        self.slider.setPageStep(step * 5)
        self.slider.valueChanged.connect(self._value_changed)

        self.value_label = QLabel()
        self.value_label.setObjectName("valueLabel")
        self.value_label.setFixedWidth(62)
        self.value_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        row.addWidget(self.label)
        row.addWidget(self.slider, 1)
        row.addWidget(self.value_label)

    def set_value(self, value):
        self.slider.setValue(int(value))
        self._update_text()

    def value(self):
        return int(self.slider.value())

    def _update_text(self):
        self.value_label.setText(_fmt_value(self._mode, self.value()))

    def _value_changed(self, _value):
        self._update_text()
        if self._on_change:
            self._on_change()


class SettingsWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setObjectName("root")
        self.setWindowTitle("Настройки — Зарядка")
        self.setFixedSize(700, 1020)
        self.setStyleSheet(QSS)

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 16, 24, 16)
        root.setSpacing(9)

        title = QLabel("Настройки «Зарядки»")
        title.setObjectName("title")
        subtitle = QLabel("Вид, звук, запуск и автозагрузка уведомлений. Файл: %LOCALAPPDATA%\\zaryadka\\settings.json")
        subtitle.setObjectName("subtitle")
        root.addWidget(title)
        root.addWidget(subtitle)

        # --- Приложение: статус, запуск/остановка, автозагрузка --------------
        app_card, app_layout = self._card("Приложение")
        app_row = QHBoxLayout()
        app_row.setSpacing(8)
        self.state_label = QLabel("●  Зарядка остановлена")
        self.state_label.setObjectName("stateLabel")
        app_row.addWidget(self.state_label, 1)

        self.start_btn = QPushButton("Запустить")
        self.stop_btn = QPushButton("Остановить")
        self.restart_btn = QPushButton("Перезапустить")
        for btn in (self.start_btn, self.stop_btn, self.restart_btn):
            btn.setObjectName("mini")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setMinimumHeight(32)
        self.start_btn.clicked.connect(self._start_clicked)
        self.stop_btn.clicked.connect(self._stop_clicked)
        self.restart_btn.clicked.connect(self._restart_clicked)
        app_row.addWidget(self.start_btn)
        app_row.addWidget(self.stop_btn)
        app_row.addWidget(self.restart_btn)
        app_layout.addLayout(app_row)

        self.autostart_cb = QCheckBox("Автозагрузка при входе в Windows (ярлык в папке «Автозагрузка»)")
        self.autostart_cb.setCursor(Qt.CursorShape.PointingHandCursor)
        app_layout.addWidget(self.autostart_cb)
        root.addWidget(app_card)

        # --- Время и пороги --------------------------------------------------
        time_card, time_layout = self._card("Время и пороги")
        self.rows = {}
        for key, lo, hi, step, label, mode in SLIDERS:
            row = SliderRow(label, lo, hi, step, mode)
            self.rows[key] = row
            time_layout.addWidget(row)
        root.addWidget(time_card)

        # --- Звук -------------------------------------------------------------
        sound_card, sound_layout = self._card("Звук")
        self.sound_cb = QCheckBox("Звуки событий (зарядка, устройства, критический заряд)")
        self.sound_cb.setCursor(Qt.CursorShape.PointingHandCursor)
        self.sound_cb.toggled.connect(self._update_sound_enabled)
        sound_layout.addWidget(self.sound_cb)

        self.volume_row = SliderRow("Громкость звуков", 0, 100, 5, "pct")
        self.volume_row.slider.setSingleStep(5)
        sound_layout.addWidget(self.volume_row)
        root.addWidget(sound_card)

        # --- События -----------------------------------------------------------
        events_card, events_layout = self._card("События")
        erow = QHBoxLayout()
        erow.setSpacing(24)
        self.wifi_cb = QCheckBox("Wi-Fi: подключён / отключён")
        self.music_cb = QCheckBox("Музыка: трек и обложка")
        for cb in (self.wifi_cb, self.music_cb):
            cb.setCursor(Qt.CursorShape.PointingHandCursor)
            erow.addWidget(cb)
        erow.addStretch(1)
        events_layout.addLayout(erow)
        self.greeting_cb = QCheckBox(
            "Приветствие при входе в систему («Здравствуйте, имя!» · «Приложение работает в фоне»)"
        )
        self.greeting_cb.setCursor(Qt.CursorShape.PointingHandCursor)
        events_layout.addWidget(self.greeting_cb)
        root.addWidget(events_card)

        # --- Цвета ------------------------------------------------------------
        color_card, color_layout = self._card("Цвета и прозрачность")
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(6)
        color_layout.addLayout(grid)

        self.camera_btn = ColorButton(DEFAULTS["camera_color"], "Цвет точки «Камера»")
        self.mic_btn = ColorButton(DEFAULTS["mic_color"], "Цвет точки «Микрофон»")
        self.wifi_btn = ColorButton(DEFAULTS["wifi_color"], "Цвет точки «Wi-Fi»")
        self.music_btns = [
            ColorButton(DEFAULTS["music_colors"][0], "Иконка музыки — верх"),
            ColorButton(DEFAULTS["music_colors"][1], "Иконка музыки — низ"),
        ]
        self.charge_btns = [
            ColorButton(DEFAULTS["charge_colors"][0], "Градиент зарядки — верх"),
            ColorButton(DEFAULTS["charge_colors"][1], "Градиент зарядки — низ"),
        ]
        self.battery_btns = [
            ColorButton(DEFAULTS["battery_colors"][0], "Градиент батареи — верх"),
            ColorButton(DEFAULTS["battery_colors"][1], "Градиент батареи — низ"),
        ]
        self.low_btns = [
            ColorButton(DEFAULTS["low_colors"][0], "Градиент критического заряда — верх"),
            ColorButton(DEFAULTS["low_colors"][1], "Градиент критического заряда — низ"),
        ]

        self._add_color_row(grid, 0, "Камера (точка)", [self.camera_btn])
        self._add_color_row(grid, 1, "Микрофон (точка)", [self.mic_btn])
        self._add_color_row(grid, 2, "Зарядка (градиент)", self.charge_btns)
        self._add_color_row(grid, 3, "От батареи (градиент)", self.battery_btns)
        self._add_color_row(grid, 4, "Критический заряд (градиент)", self.low_btns)
        self._add_color_row(grid, 5, "Wi-Fi (точка)", [self.wifi_btn])
        self._add_color_row(grid, 6, "Музыка (иконка, градиент)", self.music_btns)

        self.opacity_row = SliderRow("Плотность карточек", 100, 255, 5, "alpha")
        color_layout.addSpacing(2)
        color_layout.addWidget(self.opacity_row)
        root.addWidget(color_card)

        root.addStretch(1)

        # --- Кнопки -----------------------------------------------------------
        self.status = QLabel("")
        self.status.setObjectName("status")
        self.status.setWordWrap(True)
        self.status.setMinimumHeight(20)
        root.addWidget(self.status)

        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        self.save_btn = QPushButton("Сохранить")
        self.save_btn.setObjectName("primary")
        self.save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.save_btn.setMinimumHeight(42)
        self.save_btn.clicked.connect(self._save_clicked)

        self.test_btn = QPushButton("Тест")
        self.test_btn.setObjectName("secondary")
        self.test_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.test_btn.setMinimumHeight(42)
        self.test_btn.clicked.connect(self._test_clicked)

        self.reset_btn = QPushButton("Сброс")
        self.reset_btn.setObjectName("ghost")
        self.reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reset_btn.setMinimumHeight(42)
        self.reset_btn.clicked.connect(self._reset_clicked)

        buttons.addWidget(self.save_btn, 1)
        buttons.addWidget(self.test_btn)
        buttons.addWidget(self.reset_btn)
        root.addLayout(buttons)

        self._load_into_controls(load_settings())
        self.autostart_cb.setChecked(is_autostart_enabled())
        self._set_status("")

        self._state_timer = QTimer(self)
        self._state_timer.setInterval(1200)
        self._state_timer.timeout.connect(self._refresh_state)
        self._state_timer.start()
        self._refresh_state()

    @staticmethod
    def _card(title):
        card = QFrame()
        card.setObjectName("card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 10, 16, 12)
        layout.setSpacing(6)
        label = QLabel(title)
        label.setObjectName("cardTitle")
        layout.addWidget(label)
        return card, layout

    @staticmethod
    def _add_color_row(grid, row_index, label_text, buttons):
        label = QLabel(label_text)
        label.setObjectName("rowLabel")
        grid.addWidget(label, row_index, 0)
        for i, btn in enumerate(buttons):
            grid.addWidget(btn, row_index, 1 + i)
        if len(buttons) == 1:
            grid.addWidget(QLabel(""), row_index, 2)
        grid.setColumnStretch(3, 1)

    def _update_sound_enabled(self, enabled):
        self.volume_row.setEnabled(bool(enabled))

    def _set_status(self, text, kind="ok"):
        self.status.setText(text)
        color = "#38e88d" if kind == "ok" else ("#ff8a8a" if kind == "err" else "#8b93a1")
        self.status.setStyleSheet("color: %s; font-size: 12px;" % color)

    def _load_into_controls(self, data):
        for key, row in self.rows.items():
            row.set_value(data[key])
        self.sound_cb.setChecked(bool(data["sound_enabled"]))
        self.volume_row.set_value(int(round(data["sound_volume"] * 100)))
        self._update_sound_enabled(data["sound_enabled"])
        self.wifi_cb.setChecked(bool(data["wifi_enabled"]))
        self.music_cb.setChecked(bool(data["music_enabled"]))
        self.greeting_cb.setChecked(bool(data["startup_greeting_enabled"]))
        self.opacity_row.set_value(int(data["card_opacity"]))
        self.camera_btn.set_color(data["camera_color"])
        self.mic_btn.set_color(data["mic_color"])
        self.wifi_btn.set_color(data["wifi_color"])
        for btn, val in zip(self.music_btns, data["music_colors"]):
            btn.set_color(val)
        for btn, val in zip(self.charge_btns, data["charge_colors"]):
            btn.set_color(val)
        for btn, val in zip(self.battery_btns, data["battery_colors"]):
            btn.set_color(val)
        for btn, val in zip(self.low_btns, data["low_colors"]):
            btn.set_color(val)

    def collect(self):
        return {
            "hold_battery_ms": self.rows["hold_battery_ms"].value(),
            "hold_device_ms": self.rows["hold_device_ms"].value(),
            "hold_low_ms": self.rows["hold_low_ms"].value(),
            "burst_ms": self.rows["burst_ms"].value(),
            "low_battery_pct": self.rows["low_battery_pct"].value(),
            "sound_enabled": bool(self.sound_cb.isChecked()),
            "sound_volume": round(self.volume_row.value() / 100.0, 2),
            "wifi_enabled": bool(self.wifi_cb.isChecked()),
            "music_enabled": bool(self.music_cb.isChecked()),
            "startup_greeting_enabled": bool(self.greeting_cb.isChecked()),
            "card_opacity": self.opacity_row.value(),
            "camera_color": self.camera_btn.color(),
            "mic_color": self.mic_btn.color(),
            "wifi_color": self.wifi_btn.color(),
            "music_colors": [b.color() for b in self.music_btns],
            "charge_colors": [b.color() for b in self.charge_btns],
            "battery_colors": [b.color() for b in self.battery_btns],
            "low_colors": [b.color() for b in self.low_btns],
        }

    def save(self, notify=True):
        """Сохраняет settings.json и применяет автозагрузку. True — если всё ок."""
        try:
            write_settings(self.collect())
        except Exception as exc:
            self._set_status("Не удалось сохранить настройки: %s" % exc, "err")
            return False
        auto_ok = set_autostart(self.autostart_cb.isChecked())
        if notify:
            if not auto_ok:
                self._set_status(
                    "Настройки сохранены, но автозагрузку изменить не удалось", "err"
                )
            elif is_zaryadka_running():
                self._set_status(
                    "Сохранено · настройки применятся после перезапуска «Зарядки»", "ok"
                )
            else:
                self._set_status(
                    "Сохранено · «Зарядка» не запущена — нажми «Запустить»", "ok"
                )
        return True

    def _refresh_state(self):
        running = is_zaryadka_running()
        self.state_label.setText(
            "●  Зарядка работает" if running else "●  Зарядка остановлена"
        )
        self.state_label.setStyleSheet(
            "color: %s; font-size: 13px; font-weight: 700;"
            % ("#38e88d" if running else "#ff8a8a")
        )
        self.start_btn.setEnabled(not running)
        self.stop_btn.setEnabled(running)

    def _save_clicked(self):
        self.save(notify=True)

    def _start_clicked(self):
        if not self.save(notify=False):
            return
        try:
            start_zaryadka()
        except Exception as exc:
            self._set_status("Не удалось запустить: %s" % exc, "err")
            return
        for _ in range(25):
            if is_zaryadka_running():
                break
            time.sleep(0.1)
        self._refresh_state()
        if is_zaryadka_running():
            self._set_status("Настройки сохранены · «Зарядка» запущена", "ok")
        else:
            self._set_status("«Зарядка» не запустилась — смотри zaryadka.log", "err")

    def _stop_clicked(self):
        try:
            stop_zaryadka()
        except Exception as exc:
            self._set_status("Не удалось остановить: %s" % exc, "err")
            return
        self._refresh_state()
        if not is_zaryadka_running():
            self._set_status("«Зарядка» остановлена", "ok")
        else:
            self._set_status("«Зарядка» всё ещё работает", "err")

    def _restart_clicked(self):
        if not self.save(notify=False):
            return
        try:
            restart_zaryadka()
        except Exception as exc:
            self._set_status("Не удалось перезапустить: %s" % exc, "err")
            return
        for _ in range(25):
            if is_zaryadka_running():
                break
            time.sleep(0.1)
        self._refresh_state()
        if is_zaryadka_running():
            self._set_status(
                "Настройки сохранены · «Зарядка» перезапущена с новыми настройками", "ok"
            )
        else:
            self._set_status("«Зарядка» не перезапустилась — смотри zaryadka.log", "err")

    def _test_clicked(self):
        if not self.save(notify=False):
            return
        try:
            start_test()
        except Exception as exc:
            self._set_status("Не удалось запустить тест: %s" % exc, "err")
            return
        self._set_status("Тест запущен: 9 плашек примерно на 22 секунды", "ok")

    def _reset_clicked(self):
        self._load_into_controls(load_settings_from_defaults())
        self._set_status("Значения сброшены в окне — нажми «Сохранить»", "warn")


def load_settings_from_defaults():
    data = dict(DEFAULTS)
    for key in ("charge_colors", "battery_colors", "low_colors", "music_colors"):
        data[key] = list(DEFAULTS[key])
    return data


QSS = """
QWidget#root {
    background-color: #101216;
}
QLabel#title {
    color: #f4f6fa;
    font-size: 24px;
    font-weight: 700;
}
QLabel#subtitle {
    color: #7f8794;
    font-size: 11px;
}
QFrame#card {
    background-color: #171a1f;
    border: 1px solid #262b33;
    border-radius: 14px;
}
QLabel#cardTitle {
    color: #38e88d;
    font-size: 13px;
    font-weight: 700;
}
QLabel#rowLabel {
    color: #e7eaf0;
    font-size: 13px;
}
QLabel#valueLabel {
    color: #b7bfcc;
    font-size: 13px;
    font-weight: 600;
}
QCheckBox {
    color: #e7eaf0;
    font-size: 13px;
    spacing: 8px;
}
QCheckBox::indicator {
    width: 18px;
    height: 18px;
    border-radius: 5px;
    border: 1px solid #3a424e;
    background: #1a1e24;
}
QCheckBox::indicator:hover { border: 1px solid #38e88d; }
QCheckBox::indicator:checked {
    background-color: #38e88d;
    border: 1px solid #38e88d;
}
QSlider::groove:horizontal {
    height: 6px;
    background: #2a3039;
    border-radius: 3px;
}
QSlider::sub-page:horizontal {
    background: #38e88d;
    border-radius: 3px;
}
QSlider::handle:horizontal {
    background: #38e88d;
    width: 16px;
    margin: -6px 0;
    border-radius: 8px;
}
QSlider::handle:horizontal:hover { background: #5cf2a6; }
QSlider::groove:horizontal:disabled { background: #22262d; }
QSlider::sub-page:horizontal:disabled { background: #3a424e; }
QSlider::handle:horizontal:disabled { background: #4a525e; }
QPushButton#primary {
    background-color: #38e88d;
    color: #07130c;
    border: none;
    border-radius: 11px;
    font-size: 14px;
    font-weight: 700;
    padding: 8px 16px;
}
QPushButton#primary:hover { background-color: #4ff09b; }
QPushButton#primary:pressed { background-color: #2bc978; }
QPushButton#secondary {
    background-color: #1c2027;
    color: #f4f6fa;
    border: 1px solid #2c323c;
    border-radius: 11px;
    font-size: 13px;
    font-weight: 600;
    padding: 8px 14px;
}
QPushButton#secondary:hover { background-color: #252b34; }
QPushButton#ghost {
    background-color: transparent;
    color: #b7bfcc;
    border: 1px solid #2c323c;
    border-radius: 11px;
    font-size: 13px;
    font-weight: 600;
    padding: 8px 14px;
}
QPushButton#ghost:hover { background-color: #1c2027; color: #f4f6fa; }
QPushButton#mini {
    background-color: #1c2027;
    color: #f4f6fa;
    border: 1px solid #2c323c;
    border-radius: 8px;
    font-size: 12px;
    font-weight: 600;
    padding: 4px 12px;
}
QPushButton#mini:hover { background-color: #252b34; border-color: #3a424e; }
QPushButton#mini:disabled {
    background-color: #15181d;
    color: #5b626d;
    border-color: #22262d;
}
QMessageBox { background-color: #171a1f; }
QMessageBox QLabel { color: #f4f6fa; }
"""


def main():
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    win = SettingsWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
