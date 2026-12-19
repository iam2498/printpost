"""System tray icon and menu."""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from printpost import APP_NAME
from printpost.ui.theme import make_status_icon


class PrintPostTray(QSystemTrayIcon):
    open_dashboard_requested = Signal()
    open_settings_requested = Signal()
    test_print_requested = Signal()
    open_log_requested = Signal()
    toggle_pause_requested = Signal()
    exit_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(make_status_icon("ok"), parent)
        self.setToolTip(f"{APP_NAME} - Starting...")

        self._menu = QMenu()
        self.status_action = self._menu.addAction("Status: Starting...")
        self.status_action.setEnabled(False)
        self._menu.addSeparator()

        self.pause_action = self._menu.addAction("Pause")
        self.pause_action.triggered.connect(self.toggle_pause_requested.emit)

        dash_act = self._menu.addAction("Open dashboard")
        dash_act.triggered.connect(self.open_dashboard_requested.emit)

        test_act = self._menu.addAction("Test print")
        test_act.triggered.connect(self.test_print_requested.emit)

        settings_act = self._menu.addAction("Settings")
        settings_act.triggered.connect(self.open_settings_requested.emit)

        log_act = self._menu.addAction("Open log")
        log_act.triggered.connect(self.open_log_requested.emit)

        self._menu.addSeparator()
        exit_act = self._menu.addAction("Exit")
        exit_act.triggered.connect(self.exit_requested.emit)

        self.setContextMenu(self._menu)
        self.activated.connect(self._on_activated)

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.DoubleClick,
            QSystemTrayIcon.ActivationReason.Trigger,
        ):
            self.open_dashboard_requested.emit()

    def update_status(self, state: str, text: str, paused: bool) -> None:
        self.setIcon(make_status_icon(state))
        self.setToolTip(f"{APP_NAME} - {text}"[:120])
        self.status_action.setText(f"Status: {text}")
        self.pause_action.setText("Resume" if paused else "Pause")
