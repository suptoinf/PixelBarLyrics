from __future__ import annotations

import ctypes
import os
import queue
import sys
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QAction, QCloseEvent, QFont, QIcon
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QSlider,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from pixelbar import __version__
from pixelbar.engine import LyricSyncEngine
from pixelbar.models import EngineEvent
from pixelbar.settings import Settings, set_start_with_windows


ICON_PATH = Path(__file__).resolve().parent / "assets" / "PixelBarLyrics.ico"
BG = "#0B0F17"
CARD = "#141B27"
CARD_2 = "#111823"
TEXT = "#F5F7FA"
MUTED = "#94A3B8"
CYAN = "#5DE4F1"
PURPLE = "#9B87F5"
GREEN = "#5EE6A8"
RED = "#FF7A90"


class Card(QFrame):
    def __init__(self, color: str = CARD, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("card")
        self.setStyleSheet(f"QFrame#card {{ background: {color}; border-radius: 12px; }}")


class PixelBarLyricsWindow(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.settings = Settings.load()
        self.events: queue.Queue[EngineEvent] = queue.Queue()
        self.engine = LyricSyncEngine(self.events.put, self.settings.offset_ms, self.settings.auto_clock)
        self._allow_close = False
        self._shutdown_complete = False
        self._tray_notice_shown = False
        self._build_window()
        self._build_tray()
        self.engine.enabled = self.settings.enabled
        self.engine.start()
        self._set_enabled_visual(self.settings.enabled)
        self.event_timer = QTimer(self)
        self.event_timer.timeout.connect(self._poll_events)
        self.event_timer.start(80)

    def _build_window(self) -> None:
        self.setWindowTitle(f"PixelBar Lyrics {__version__}")
        self.resize(680, 760)
        self.setMinimumSize(640, 680)
        self.setStyleSheet(
            f"""
            QWidget {{ background: {BG}; color: {TEXT}; font-family: 'Microsoft YaHei UI'; }}
            QLabel {{ background: transparent; }}
            QLabel#muted {{ color: {MUTED}; }}
            QPushButton {{ background: #1B2635; color: {TEXT}; border: 0; border-radius: 8px;
                           padding: 9px 14px; font-weight: 600; }}
            QPushButton:hover {{ background: #25354A; }}
            QSlider::groove:horizontal {{ height: 5px; background: #273244; border-radius: 2px; }}
            QSlider::sub-page:horizontal {{ background: {CYAN}; border-radius: 2px; }}
            QSlider::handle:horizontal {{ background: {TEXT}; width: 15px; margin: -5px 0; border-radius: 7px; }}
            QCheckBox {{ background: transparent; color: {MUTED}; spacing: 7px; }}
            QCheckBox::indicator {{ width: 15px; height: 15px; }}
            """
        )

        outer = QVBoxLayout(self)
        outer.setContentsMargins(30, 24, 30, 20)
        outer.setSpacing(12)

        header = QHBoxLayout()
        mark = QLabel()
        mark.setPixmap(self.windowIcon().pixmap(QSize(36, 36), self.devicePixelRatioF()))
        header.addWidget(mark)
        header.addSpacing(6)
        brand = QLabel("PIXELBAR <span style='color:#5DE4F1'>LYRICS</span>")
        brand.setTextFormat(Qt.TextFormat.RichText)
        brand.setFont(QFont("Microsoft YaHei UI", 20, QFont.Weight.Bold))
        header.addWidget(brand)
        header.addStretch()
        badge = QLabel("蓝牙版")
        badge.setStyleSheet(f"background:#223246;color:{CYAN};border-radius:8px;padding:5px 11px;font-weight:700;")
        header.addWidget(badge)
        outer.addLayout(header)

        route = QLabel("QQ 音乐电脑端  →  Windows AVRCP  →  Halo PixelBar")
        route.setObjectName("muted")
        outer.addWidget(route)

        status_card = Card()
        status_layout = QVBoxLayout(status_card)
        status_layout.setContentsMargins(18, 15, 18, 15)
        status_top = QHBoxLayout()
        self.status_dot = QLabel("●")
        self.status_dot.setStyleSheet(f"color:{PURPLE};font-size:15px;")
        self.status_title = QLabel("正在启动")
        self.status_title.setFont(QFont("Microsoft YaHei UI", 12, QFont.Weight.Bold))
        status_top.addWidget(self.status_dot)
        status_top.addWidget(self.status_title)
        status_top.addStretch()
        self.toggle_button = QPushButton("暂停歌词")
        self.toggle_button.setStyleSheet(f"background:#203345;color:{CYAN};")
        self.toggle_button.clicked.connect(self._toggle_sync)
        status_top.addWidget(self.toggle_button)
        status_layout.addLayout(status_top)
        self.status_detail = QLabel("正在初始化 Windows 媒体服务")
        self.status_detail.setObjectName("muted")
        self.status_detail.setContentsMargins(23, 0, 0, 0)
        status_layout.addWidget(self.status_detail)
        outer.addWidget(status_card)

        player_card = Card(CARD_2)
        player_layout = QVBoxLayout(player_card)
        player_layout.setContentsMargins(18, 14, 18, 15)
        source = QLabel("QQ 音乐")
        source.setStyleSheet(f"color:{PURPLE};font-weight:700;")
        player_layout.addWidget(source)
        self.track_title = QLabel("等待播放…")
        self.track_title.setFont(QFont("Microsoft YaHei UI", 15, QFont.Weight.Bold))
        player_layout.addWidget(self.track_title)
        self.track_artist = QLabel("打开 QQ 音乐并播放歌曲")
        self.track_artist.setObjectName("muted")
        player_layout.addWidget(self.track_artist)
        outer.addWidget(player_card)

        lyric_card = Card("#10202A")
        lyric_layout = QVBoxLayout(lyric_card)
        lyric_layout.setContentsMargins(20, 17, 20, 17)
        lyric_caption = QLabel("音响当前显示")
        lyric_caption.setStyleSheet(f"color:{CYAN};font-weight:700;")
        lyric_layout.addWidget(lyric_caption)
        self.lyric_text = QLabel("等待歌词")
        self.lyric_text.setFont(QFont("Microsoft YaHei UI", 17, QFont.Weight.Bold))
        self.lyric_text.setWordWrap(True)
        self.lyric_text.setMinimumHeight(48)
        lyric_layout.addWidget(self.lyric_text)
        self.lyric_detail = QLabel("--:-- / --:--")
        self.lyric_detail.setObjectName("muted")
        lyric_layout.addWidget(self.lyric_detail)
        outer.addWidget(lyric_card)

        control_card = Card()
        control_layout = QVBoxLayout(control_card)
        control_layout.setContentsMargins(18, 13, 18, 13)
        offset_top = QHBoxLayout()
        offset_title = QLabel("歌词偏移")
        offset_title.setFont(QFont("Microsoft YaHei UI", 10, QFont.Weight.Bold))
        self.offset_value = QLabel(f"{self.settings.offset_ms:+d} ms")
        self.offset_value.setStyleSheet(f"color:{CYAN};")
        offset_top.addWidget(offset_title)
        offset_top.addStretch()
        offset_top.addWidget(self.offset_value)
        control_layout.addLayout(offset_top)
        self.offset_slider = QSlider(Qt.Orientation.Horizontal)
        self.offset_slider.setRange(-3000, 3000)
        self.offset_slider.setSingleStep(50)
        self.offset_slider.setPageStep(250)
        self.offset_slider.setValue(self.settings.offset_ms)
        self.offset_slider.valueChanged.connect(self._offset_changed)
        control_layout.addWidget(self.offset_slider)
        hint = QLabel("歌词太慢就向左调，太快就向右调")
        hint.setStyleSheet(f"color:{MUTED};font-size:11px;")
        control_layout.addWidget(hint)
        outer.addWidget(control_card)

        clock_card = Card()
        clock_layout = QHBoxLayout(clock_card)
        clock_layout.setContentsMargins(18, 12, 18, 12)
        clock_info = QVBoxLayout()
        self.auto_clock = QCheckBox("每小时自动校准音响时钟")
        self.auto_clock.setChecked(self.settings.auto_clock)
        self.auto_clock.setToolTip("启动、蓝牙重连和每小时校时，使用电脑本地时间。暂停歌词不影响校时。")
        self.auto_clock.toggled.connect(self._auto_clock_changed)
        clock_info.addWidget(self.auto_clock)
        self.clock_status = QLabel("等待蓝牙连接" if self.settings.auto_clock else "自动校时已关闭")
        self.clock_status.setWordWrap(True)
        self.clock_status.setObjectName("muted")
        clock_info.addWidget(self.clock_status)
        clock_layout.addLayout(clock_info, 1)
        self.clock_button = QPushButton("立即校时")
        self.clock_button.clicked.connect(self.engine.sync_clock_now)
        clock_layout.addWidget(self.clock_button)
        outer.addWidget(clock_card)

        actions = QHBoxLayout()
        bluetooth = QPushButton("打开蓝牙设置")
        bluetooth.clicked.connect(self._open_bluetooth)
        test = QPushButton("测试音响显示")
        test.clicked.connect(self.engine.test_display)
        self.device_label = QLabel("○ 未检测")
        self.device_label.setObjectName("muted")
        actions.addWidget(bluetooth)
        actions.addWidget(test)
        actions.addStretch()
        actions.addWidget(self.device_label)
        outer.addLayout(actions)

        setup_title = QLabel("首次使用")
        setup_title.setFont(QFont("Microsoft YaHei UI", 10, QFont.Weight.Bold))
        outer.addWidget(setup_title)
        setup = QLabel(
            "1   Windows 蓝牙连接“花再 Halo PixelBar”\n"
            "2   曾用手机 EDIFIER Connect 打开一次“音乐可视化”\n"
            "3   打开 QQ 音乐播放；此窗口保持运行"
        )
        setup.setObjectName("muted")
        setup.setStyleSheet(f"color:{MUTED};")
        outer.addWidget(setup)
        outer.addStretch()

        footer = QHBoxLayout()
        self.autostart = QCheckBox("开机自动运行")
        self.autostart.setChecked(self.settings.start_with_windows)
        self.autostart.toggled.connect(self._autostart_changed)
        footer.addWidget(self.autostart)
        footer.addStretch()
        privacy = QLabel(f"v{__version__} · 本地运行，不读取 QQ 账号")
        privacy.setStyleSheet("color:#5F6B7A;font-size:11px;")
        footer.addWidget(privacy)
        outer.addLayout(footer)

    def _build_tray(self) -> None:
        self.tray_icon = QSystemTrayIcon(self.windowIcon(), self)
        self.tray_icon.setToolTip("PixelBar Lyrics · 蓝牙歌词与校时")
        self.tray_menu = QMenu()
        self.show_action = QAction("显示主窗口", self)
        self.show_action.triggered.connect(self._restore_window)
        self.close_action = QAction("关闭程序", self)
        self.close_action.setShortcut("Ctrl+Q")
        self.addAction(self.close_action)
        self.close_action.triggered.connect(self._exit_from_tray)
        self.tray_menu.addAction(self.show_action)
        self.tray_menu.addSeparator()
        self.tray_menu.addAction(self.close_action)
        self.tray_icon.setContextMenu(self.tray_menu)
        self.tray_icon.activated.connect(self._tray_activated)
        self.tray_icon.show()

    def _restore_window(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self._restore_window()

    def _exit_from_tray(self) -> None:
        self._allow_close = True
        self.close()
        application = QApplication.instance()
        if application is not None:
            application.quit()

    def _poll_events(self) -> None:
        while True:
            try:
                self._handle_event(self.events.get_nowait())
            except queue.Empty:
                break

    def _handle_event(self, event: EngineEvent) -> None:
        if event.kind == "status":
            self.status_title.setText(event.message)
            self.status_detail.setText(event.detail)
            self.status_dot.setStyleSheet(f"color:{GREEN if '同步' in event.message else PURPLE};font-size:15px;")
        elif event.kind == "error":
            self.status_title.setText(event.message)
            self.status_detail.setText(event.detail)
            self.status_dot.setStyleSheet(f"color:{RED};font-size:15px;")
        elif event.kind == "player":
            self.track_title.setText(event.message)
            self.track_artist.setText(event.detail)
        elif event.kind == "lyric":
            self.lyric_text.setText(event.message)
            self.lyric_detail.setText(event.detail)
        elif event.kind == "clock":
            self.clock_status.setText(event.message)
            self.clock_button.setEnabled(not event.message.startswith("正在"))
        elif event.kind == "device":
            found = event.message.startswith("已")
            self.device_label.setText(("● " if found else "○ ") + event.message)
            self.device_label.setStyleSheet(f"color:{GREEN if found else MUTED};")

    def _toggle_sync(self) -> None:
        self.settings.enabled = not self.settings.enabled
        self.settings.save()
        self.engine.set_enabled(self.settings.enabled)
        self._set_enabled_visual(self.settings.enabled)

    def _set_enabled_visual(self, enabled: bool) -> None:
        self.toggle_button.setText("暂停歌词" if enabled else "开始歌词同步")
        if not enabled:
            self.status_dot.setStyleSheet(f"color:{MUTED};font-size:15px;")

    def _offset_changed(self, value: int) -> None:
        offset = int(round(value / 50.0) * 50)
        self.settings.offset_ms = offset
        self.offset_value.setText(f"{offset:+d} ms")
        self.engine.set_offset(offset)
        self.settings.save()

    def _auto_clock_changed(self, enabled: bool) -> None:
        self.settings.auto_clock = enabled
        self.settings.save()
        self.engine.set_auto_clock(enabled)

    def _autostart_changed(self, enabled: bool) -> None:
        try:
            set_start_with_windows(enabled)
            self.settings.start_with_windows = enabled
            self.settings.save()
        except OSError as exc:
            self.autostart.blockSignals(True)
            self.autostart.setChecked(not enabled)
            self.autostart.blockSignals(False)
            QMessageBox.critical(self, "无法修改开机启动", str(exc))

    @staticmethod
    def _open_bluetooth() -> None:
        os.startfile("ms-settings:bluetooth")

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802 - Qt naming
        if not self._allow_close and QSystemTrayIcon.isSystemTrayAvailable():
            event.ignore()
            self.hide()
            if not self._tray_notice_shown:
                self.tray_icon.showMessage(
                    "PixelBar Lyrics 仍在运行",
                    "程序已转入后台。右击托盘图标可关闭程序。",
                    QSystemTrayIcon.MessageIcon.Information,
                    3000,
                )
                self._tray_notice_shown = True
            return

        self.shutdown()
        event.accept()

    def shutdown(self) -> None:
        if self._shutdown_complete:
            return
        self._shutdown_complete = True
        self.engine.stop()
        self.settings.save()
        self.tray_icon.hide()


def main() -> None:
    if sys.platform != "win32":
        raise SystemExit("PixelBar Lyrics 仅支持 Windows 10/11。")
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("PixelBarLyrics.Desktop")
    except (AttributeError, OSError):
        pass
    application = QApplication(sys.argv)
    application.setApplicationName("PixelBar Lyrics")
    application.setWindowIcon(QIcon(str(ICON_PATH)))
    application.setQuitOnLastWindowClosed(False)
    window = PixelBarLyricsWindow()
    application.aboutToQuit.connect(window.shutdown)
    if "--minimized" not in sys.argv or not QSystemTrayIcon.isSystemTrayAvailable():
        window.show()
    raise SystemExit(application.exec())


if __name__ == "__main__":
    main()
