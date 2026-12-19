"""Application entry point: single-instance lock, sleep/wake detection, tray, and dashboard."""
from __future__ import annotations

import ctypes
import logging
import os
import socket
import sys
import threading
from pathlib import Path

from PySide6.QtCore import QAbstractNativeEventFilter, QObject, Signal
from PySide6.QtWidgets import QApplication, QDialog, QWizard

from printpost import APP_NAME
from printpost.core.config import AppConfig, load_config, save_config
from printpost.core.logging import LOG_FILE, setup_logging
from printpost.core.state import StateStore
from printpost.mail.poller import MailPoller
from printpost.printing.manager import PrintManager
from printpost.ui.dashboard import DashboardWindow
from printpost.ui.settings import SettingsDialog
from printpost.ui.theme import configure_app_style
from printpost.ui.tray import PrintPostTray
from printpost.ui.wizard import SetupWizard

log = logging.getLogger("printpost.app")
LOCK_PORT = 47662
WM_POWERBROADCAST = 0x0218
PBT_APMRESUMESUSPEND = 0x0007


def set_autostart(enabled: bool) -> None:
    if sys.platform != "win32":
        return
    try:
        import winreg

        key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                if getattr(sys, "frozen", False):
                    cmd = f'"{sys.executable}"'
                else:
                    pyw = Path(sys.executable).with_name("pythonw.exe")
                    exe = pyw if pyw.exists() else Path(sys.executable)
                    cmd = f'"{exe}" "{Path(__file__).resolve().parents[1] / "run.py"}"'
                winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, cmd)
            else:
                try:
                    winreg.DeleteValue(key, APP_NAME)
                except FileNotFoundError:
                    pass
    except Exception as exc:
        log.warning("Could not update Windows startup key: %s", exc)


class WakeEventFilter(QAbstractNativeEventFilter):
    """Detects Windows resume-from-sleep to trigger immediate IMAP reconnect."""

    def __init__(self, on_wake):
        super().__init__()
        self.on_wake = on_wake

    def nativeEventFilter(self, event_type, message):
        if sys.platform == "win32" and event_type == b"windows_generic_MSG":
            try:
                msg = ctypes.wintypes.MSG.from_address(int(message))  # type: ignore[attr-defined]
                if msg.message == WM_POWERBROADCAST and msg.wParam == PBT_APMRESUMESUSPEND:
                    log.info("System resumed from sleep; reconnecting mail")
                    self.on_wake()
            except Exception:
                pass
        return False, 0


class AppSignals(QObject):
    show_dashboard = Signal()
    status_changed = Signal(str, str)
    notify = Signal(str)


def _acquire_single_instance_lock() -> socket.socket | None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", LOCK_PORT))
        sock.listen(2)
        return sock
    except OSError:
        sock.close()
        return None


def main() -> int:
    setup_logging()
    lock_sock = _acquire_single_instance_lock()
    if lock_sock is None:
        # Signal existing instance to open its dashboard
        try:
            socket.create_connection(("127.0.0.1", LOCK_PORT), timeout=2).close()
        except OSError:
            pass
        return 0

    app = QApplication(sys.argv)
    configure_app_style(app)

    cfg_box: dict[str, AppConfig] = {"cfg": load_config()}
    state = StateStore()
    pm = PrintManager()

    if not cfg_box["cfg"].is_configured():
        wizard = SetupWizard(cfg_box["cfg"], pm)
        if wizard.exec() != QWizard.DialogCode.Accepted:
            lock_sock.close()
            return 0
        cfg_box["cfg"] = wizard.cfg
        save_config(cfg_box["cfg"])

    set_autostart(cfg_box["cfg"].start_with_windows)

    signals = AppSignals()
    poller = MailPoller(
        get_cfg=lambda: cfg_box["cfg"],
        state=state,
        print_manager=pm,
        on_status=lambda s, m: signals.status_changed.emit(s, m),
        on_notify=lambda m: signals.notify.emit(m),
    )

    tray = PrintPostTray()
    dashboard = DashboardWindow(lambda: cfg_box["cfg"], state, pm, poller)

    def open_dashboard() -> None:
        dashboard.refresh()
        dashboard.show()
        dashboard.raise_()
        dashboard.activateWindow()

    def open_settings() -> None:
        dlg = SettingsDialog(cfg_box["cfg"], pm, dashboard if dashboard.isVisible() else None)
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.updated_cfg:
            cfg_box["cfg"] = dlg.updated_cfg
            save_config(cfg_box["cfg"])
            set_autostart(cfg_box["cfg"].start_with_windows)
            poller.request_reconnect()
            dashboard.refresh()

    def open_log() -> None:
        if sys.platform == "win32":
            try:
                os.startfile(LOG_FILE)
            except OSError as exc:
                tray.showMessage(APP_NAME, f"Could not open log: {exc}")

    def on_exit() -> None:
        poller.stop_event.set()
        poller.wake_now()
        tray.hide()
        lock_sock.close()
        app.quit()

    signals.show_dashboard.connect(open_dashboard)
    signals.status_changed.connect(
        lambda s, m: tray.update_status(s, m, poller.paused)
    )
    signals.notify.connect(lambda m: tray.showMessage(APP_NAME, m))

    tray.open_dashboard_requested.connect(open_dashboard)
    tray.open_settings_requested.connect(open_settings)
    tray.test_print_requested.connect(dashboard._send_test_page)
    tray.open_log_requested.connect(open_log)
    tray.toggle_pause_requested.connect(lambda: poller.set_paused(not poller.paused))
    tray.exit_requested.connect(on_exit)

    dashboard.open_settings_requested.connect(open_settings)
    dashboard.retry_job_requested.connect(poller.retry_job)
    dashboard.cancel_job_requested.connect(poller.cancel_job)

    wake_filter = WakeEventFilter(poller.request_reconnect)
    app.installNativeEventFilter(wake_filter)

    def lock_listener() -> None:
        while not poller.stop_event.is_set():
            try:
                conn, _ = lock_sock.accept()
                conn.close()
                signals.show_dashboard.emit()
            except OSError:
                break

    threading.Thread(target=lock_listener, daemon=True).start()
    tray.show()
    poller.start()
    open_dashboard()

    return app.exec()
