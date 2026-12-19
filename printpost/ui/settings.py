"""Settings dialog for editing configuration after initial setup."""
from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLineEdit,
    QMessageBox,
    QSpinBox,
    QVBoxLayout,
)

from printpost.core.config import AppConfig
from printpost.printing.base import list_windows_printers
from printpost.printing.manager import PrintManager


class SettingsDialog(QDialog):
    def __init__(self, cfg: AppConfig, print_manager: PrintManager, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.pm = print_manager
        self.updated_cfg: AppConfig | None = None

        self.setWindowTitle("PrintPost Settings")
        self.setMinimumWidth(460)

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.ed_email = QLineEdit(cfg.email)
        self.ed_password = QLineEdit(cfg.app_password)
        self.ed_password.setEchoMode(QLineEdit.EchoMode.Password)
        self.ed_host = QLineEdit(cfg.imap_host)

        self.cmb_printer = QComboBox()
        for p in list_windows_printers():
            self.cmb_printer.addItem(p.name, p.name)
        idx = self.cmb_printer.findData(cfg.printer_name)
        if idx >= 0:
            self.cmb_printer.setCurrentIndex(idx)

        self.cmb_backend = QComboBox()
        self.cmb_backend.addItem("Auto", "")
        for b in self.pm.backends:
            self.cmb_backend.addItem(b.display_name, b.name)
        b_idx = self.cmb_backend.findData(cfg.preferred_backend_for())
        if b_idx >= 0:
            self.cmb_backend.setCurrentIndex(b_idx)

        self.ed_ip = QLineEdit(cfg.printer_ip)
        self.ed_senders = QLineEdit(", ".join(cfg.allowed_senders))
        self.ed_pin = QLineEdit(cfg.pin)
        self.sp_pages = QSpinBox()
        self.sp_pages.setRange(1, 200)
        self.sp_pages.setValue(cfg.max_pages)
        self.sp_copies = QSpinBox()
        self.sp_copies.setRange(1, 20)
        self.sp_copies.setValue(cfg.max_copies)
        self.sp_expire = QSpinBox()
        self.sp_expire.setRange(1, 168)
        self.sp_expire.setValue(cfg.expire_hours)
        self.chk_autostart = QCheckBox("Start with Windows")
        self.chk_autostart.setChecked(cfg.start_with_windows)

        form.addRow("Email:", self.ed_email)
        form.addRow("App Password:", self.ed_password)
        form.addRow("IMAP Host:", self.ed_host)
        form.addRow("Printer:", self.cmb_printer)
        form.addRow("Print Method:", self.cmb_backend)
        form.addRow("Printer IP (optional):", self.ed_ip)
        form.addRow("Allowed Senders:", self.ed_senders)
        form.addRow("PIN:", self.ed_pin)
        form.addRow("Max Pages:", self.sp_pages)
        form.addRow("Max Copies:", self.sp_copies)
        form.addRow("Retry Hours:", self.sp_expire)
        form.addRow("", self.chk_autostart)
        layout.addLayout(form)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._on_save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _on_save(self) -> None:
        email = self.ed_email.text().strip()
        pw = self.ed_password.text().replace(" ", "").strip()
        pin = self.ed_pin.text().strip()
        senders = [s.strip().lower() for s in self.ed_senders.text().split(",") if s.strip()]
        printer = self.cmb_printer.currentData() or self.cmb_printer.currentText()
        if not email or not pw or not pin or not senders or not printer:
            QMessageBox.warning(self, "PrintPost", "Email, Password, PIN, Senders, and Printer are required.")
            return

        new_cfg = AppConfig(**self.cfg.__dict__)
        new_cfg.allowed_types = list(self.cfg.allowed_types)
        new_cfg.printer_backends = dict(self.cfg.printer_backends)
        new_cfg.email = email
        new_cfg.app_password = pw
        new_cfg.imap_host = self.ed_host.text().strip() or "imap.gmail.com"
        new_cfg.printer_name = printer
        new_cfg.printer_ip = self.ed_ip.text().strip()
        new_cfg.allowed_senders = senders
        new_cfg.pin = pin
        new_cfg.max_pages = self.sp_pages.value()
        new_cfg.max_copies = self.sp_copies.value()
        new_cfg.expire_hours = self.sp_expire.value()
        new_cfg.start_with_windows = self.chk_autostart.isChecked()

        pref = self.cmb_backend.currentData() or ""
        if pref:
            new_cfg.printer_backends[printer] = pref
        else:
            new_cfg.printer_backends.pop(printer, None)

        self.updated_cfg = new_cfg
        self.accept()
