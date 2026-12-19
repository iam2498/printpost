"""5-Step First-Run Setup Wizard."""
from __future__ import annotations

import secrets
import threading

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QTextEdit,
    QVBoxLayout,
    QWizard,
    QWizardPage,
)

from printpost.core.config import AppConfig
from printpost.mail.imap_client import test_imap_login
from printpost.printing.base import list_windows_printers
from printpost.printing.manager import PrintManager


class MailboxPage(QWizardPage):
    _test_done = Signal(bool, str)

    def __init__(self, cfg: AppConfig):
        super().__init__()
        self.cfg = cfg
        self.setTitle("Step 1 of 5: Mailbox Setup (Email Account)")
        self.setSubTitle("PrintPost checks this dedicated mailbox for print requests.")

        layout = QVBoxLayout(self)

        self.rb_gmail = QRadioButton("Gmail + App Password (Recommended)")
        self.rb_imap = QRadioButton("Other IMAP Server")
        self.rb_outlook = QRadioButton("Outlook / Microsoft 365 (OAuth — Coming in a future update)")
        self.rb_outlook.setEnabled(False)

        self.grp = QButtonGroup(self)
        self.grp.addButton(self.rb_gmail)
        self.grp.addButton(self.rb_imap)
        self.grp.addButton(self.rb_outlook)

        if cfg.mailbox_type == "imap":
            self.rb_imap.setChecked(True)
        else:
            self.rb_gmail.setChecked(True)

        layout.addWidget(self.rb_gmail)
        guide = QLabel(
            "Gmail Guide: 1) Turn on 2-Step Verification in your Google Account. "
            "2) Create a 16-letter App Password for 'Mail'. "
            "3) Enable IMAP in Gmail Settings."
        )
        guide.setWordWrap(True)
        guide.setStyleSheet("color: gray; margin-left: 20px;")
        layout.addWidget(guide)

        link_btn = QPushButton("Open Google 2-Step Verification & App Passwords")
        link_btn.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl("https://myaccount.google.com/security"))
        )
        layout.addWidget(link_btn)

        layout.addWidget(self.rb_imap)
        layout.addWidget(self.rb_outlook)

        form = QFormLayout()
        self.ed_email = QLineEdit(cfg.email)
        self.ed_email.setPlaceholderText("office.printer@gmail.com")
        self.ed_password = QLineEdit(cfg.app_password)
        self.ed_password.setEchoMode(QLineEdit.EchoMode.Password)
        self.ed_password.setPlaceholderText("16-character App Password")
        self.ed_host = QLineEdit(cfg.imap_host or "imap.gmail.com")
        self.sp_port = QSpinBox()
        self.sp_port.setRange(1, 65535)
        self.sp_port.setValue(cfg.imap_port or 993)

        form.addRow("Email Address:", self.ed_email)
        form.addRow("App Password / Password:", self.ed_password)
        form.addRow("IMAP Host:", self.ed_host)
        form.addRow("IMAP Port:", self.sp_port)
        layout.addLayout(form)

        row = QHBoxLayout()
        self.btn_test = QPushButton("Test Login")
        self.lbl_test = QLabel("")
        self.lbl_test.setWordWrap(True)
        row.addWidget(self.btn_test)
        row.addWidget(self.lbl_test, 1)
        layout.addLayout(row)

        self.rb_gmail.toggled.connect(self._toggle_imap_fields)
        self._toggle_imap_fields()
        self.btn_test.clicked.connect(self._run_test)
        self._test_done.connect(self._on_test_done)

    def _toggle_imap_fields(self) -> None:
        is_imap = self.rb_imap.isChecked()
        self.ed_host.setEnabled(is_imap)
        self.sp_port.setEnabled(is_imap)
        if not is_imap:
            self.ed_host.setText("imap.gmail.com")
            self.sp_port.setValue(993)

    def _run_test(self) -> None:
        self.btn_test.setEnabled(False)
        self.lbl_test.setText("Testing connection...")
        temp = AppConfig(
            mailbox_type="imap" if self.rb_imap.isChecked() else "gmail",
            email=self.ed_email.text().strip(),
            app_password=self.ed_password.text().replace(" ", "").strip(),
            imap_host=self.ed_host.text().strip(),
            imap_port=self.sp_port.value(),
        )
        threading.Thread(
            target=lambda: self._test_done.emit(*test_imap_login(temp)),
            daemon=True,
        ).start()

    def _on_test_done(self, ok: bool, msg: str) -> None:
        self.btn_test.setEnabled(True)
        self.lbl_test.setText(f"{'OK' if ok else 'FAIL'}: {msg}")

    def validatePage(self) -> bool:
        if not self.ed_email.text().strip() or not self.ed_password.text().strip():
            QMessageBox.warning(self, "PrintPost", "Please enter Email and App Password.")
            return False
        self.cfg.mailbox_type = "imap" if self.rb_imap.isChecked() else "gmail"
        self.cfg.email = self.ed_email.text().strip()
        self.cfg.app_password = self.ed_password.text().replace(" ", "").strip()
        self.cfg.imap_host = self.ed_host.text().strip() or "imap.gmail.com"
        self.cfg.imap_port = self.sp_port.value()
        return True


class PrinterPage(QWizardPage):
    def __init__(self, cfg: AppConfig, print_manager: PrintManager):
        super().__init__()
        self.cfg = cfg
        self.pm = print_manager
        self.setTitle("Step 2 of 5: Choose Printer & Print Method")
        self.setSubTitle("Select the printer and test which print method gives crisp, full-size pages.")

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.cmb_printer = QComboBox()
        self._load_printers()
        self.cmb_backend = QComboBox()
        self.cmb_backend.addItem("Auto (SumatraPDF -> GDI -> IPP -> Spooler)", "")
        for b in self.pm.backends:
            self.cmb_backend.addItem(b.display_name, b.name)

        self.ed_ip = QLineEdit(cfg.printer_ip)
        self.ed_ip.setPlaceholderText("Optional: e.g. 192.168.1.50 (for Direct IPP)")

        form.addRow("Printer:", self.cmb_printer)
        form.addRow("Print Method:", self.cmb_backend)
        form.addRow("Printer IP (optional):", self.ed_ip)
        layout.addLayout(form)

        btn_row = QHBoxLayout()
        self.btn_refresh = QPushButton("Refresh Printers")
        self.btn_autodetect = QPushButton("Auto-detect Best Method (Prints Test Page)")
        btn_row.addWidget(self.btn_refresh)
        btn_row.addWidget(self.btn_autodetect)
        layout.addLayout(btn_row)

        self.lbl_status = QLabel("Tip: Click 'Auto-detect Best Method' to verify 10cm/5cm calibration.")
        self.lbl_status.setWordWrap(True)
        layout.addWidget(self.lbl_status)

        self.btn_refresh.clicked.connect(self._load_printers)
        self.btn_autodetect.clicked.connect(self._auto_detect)

        if cfg.printer_name:
            idx = self.cmb_printer.findText(cfg.printer_name)
            if idx >= 0:
                self.cmb_printer.setCurrentIndex(idx)
            pref = cfg.preferred_backend_for(cfg.printer_name)
            b_idx = self.cmb_backend.findData(pref)
            if b_idx >= 0:
                self.cmb_backend.setCurrentIndex(b_idx)

    def _load_printers(self) -> None:
        self.cmb_printer.clear()
        printers = list_windows_printers()
        default_idx = 0
        for i, p in enumerate(printers):
            label = f"{p.name}" + (" (Default)" if p.is_default else "")
            self.cmb_printer.addItem(label, p.name)
            if p.is_default:
                default_idx = i
        if printers:
            self.cmb_printer.setCurrentIndex(default_idx)

    def _auto_detect(self) -> None:
        printer_name = self.cmb_printer.currentData() or self.cmb_printer.currentText()
        if not printer_name:
            QMessageBox.warning(self, "PrintPost", "No Windows printer found.")
            return
        self.cfg.printer_ip = self.ed_ip.text().strip()

        for backend in self.pm.backends:
            if not backend.is_available(self.cfg, printer_name):
                continue
            self.lbl_status.setText(f"Sending calibration page via {backend.display_name}...")
            QApplication.processEvents()
            res = self.pm.print_calibration_page(self.cfg, printer_name, backend.name)
            if not res.success:
                self.lbl_status.setText(f"{backend.display_name} failed: {res.message}")
                continue
            ans = QMessageBox.question(
                self,
                "Check Printed Page",
                f"Sent calibration page via {backend.display_name}.\n\n"
                "Did it print correctly? (Full page, 10 cm & 5 cm squares look normal, "
                "not half-size and not garbage text)",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if ans == QMessageBox.StandardButton.Yes:
                idx = self.cmb_backend.findData(backend.name)
                if idx >= 0:
                    self.cmb_backend.setCurrentIndex(idx)
                self.lbl_status.setText(f"Selected {backend.display_name} for {printer_name}.")
                return

        QMessageBox.warning(
            self,
            "Auto-detect",
            "No method was confirmed. You can leave 'Auto' selected or check printer connection.",
        )

    def validatePage(self) -> bool:
        printer_name = self.cmb_printer.currentData() or self.cmb_printer.currentText()
        if not printer_name:
            QMessageBox.warning(self, "PrintPost", "Please select a printer.")
            return False
        self.cfg.printer_name = printer_name
        self.cfg.printer_ip = self.ed_ip.text().strip()
        pref = self.cmb_backend.currentData() or ""
        if pref:
            self.cfg.printer_backends[printer_name] = pref
        else:
            self.cfg.printer_backends.pop(printer_name, None)
        return True


class SecurityPage(QWizardPage):
    def __init__(self, cfg: AppConfig):
        super().__init__()
        self.cfg = cfg
        self.setTitle("Step 3 of 5: Security & Limits")
        self.setSubTitle("Only emails from allowed senders with the secret PIN will print.")

        form = QFormLayout(self)
        self.ed_senders = QLineEdit(", ".join(cfg.allowed_senders))
        self.ed_senders.setPlaceholderText("you@gmail.com, staff@company.com")

        pin_row = QHBoxLayout()
        default_pin = cfg.pin or f"{secrets.randbelow(9000) + 1000}"
        self.ed_pin = QLineEdit(default_pin)
        btn_gen = QPushButton("New PIN")
        btn_gen.clicked.connect(lambda: self.ed_pin.setText(f"{secrets.randbelow(9000) + 1000}"))
        pin_row.addWidget(self.ed_pin)
        pin_row.addWidget(btn_gen)

        self.sp_pages = QSpinBox()
        self.sp_pages.setRange(1, 200)
        self.sp_pages.setValue(cfg.max_pages)

        self.sp_copies = QSpinBox()
        self.sp_copies.setRange(1, 20)
        self.sp_copies.setValue(cfg.max_copies)

        self.sp_mb = QSpinBox()
        self.sp_mb.setRange(1, 50)
        self.sp_mb.setValue(cfg.max_file_mb)

        self.chk_lockout = QCheckBox("Lock out a sender for 24h after 5 wrong-PIN mails in 1 hour")
        self.chk_lockout.setChecked(cfg.lockout_enabled)

        form.addRow("Allowed Sender Emails (comma-separated):", self.ed_senders)
        form.addRow("Print PIN (required in subject):", pin_row)
        form.addRow("Max Pages per Mail:", self.sp_pages)
        form.addRow("Max Copies:", self.sp_copies)
        form.addRow("Max File Size (MB):", self.sp_mb)
        form.addRow("", self.chk_lockout)

    def validatePage(self) -> bool:
        senders = [s.strip().lower() for s in self.ed_senders.text().split(",") if s.strip()]
        if not senders:
            QMessageBox.warning(self, "PrintPost", "Please add at least one allowed sender email.")
            return False
        pin = self.ed_pin.text().strip()
        if len(pin) < 4:
            QMessageBox.warning(self, "PrintPost", "PIN must be at least 4 characters.")
            return False
        self.cfg.allowed_senders = senders
        self.cfg.pin = pin
        self.cfg.max_pages = self.sp_pages.value()
        self.cfg.max_copies = self.sp_copies.value()
        self.cfg.max_file_mb = self.sp_mb.value()
        self.cfg.lockout_enabled = self.chk_lockout.isChecked()
        return True


class RulesPage(QWizardPage):
    def __init__(self, cfg: AppConfig):
        super().__init__()
        self.cfg = cfg
        self.setTitle("Step 4 of 5: Print Rules")
        self.setSubTitle("Choose allowed file types, paper size, color, and duplex.")

        layout = QVBoxLayout(self)
        types_box = QGroupBox("Allowed File Types")
        t_lay = QHBoxLayout(types_box)
        self.chk_pdf = QCheckBox("PDF")
        self.chk_jpg = QCheckBox("JPG")
        self.chk_png = QCheckBox("PNG")
        self.chk_webp = QCheckBox("WEBP")
        self.chk_docx = QCheckBox("DOCX (off by default)")

        current = {t.lower() for t in cfg.allowed_types}
        self.chk_pdf.setChecked(".pdf" in current)
        self.chk_jpg.setChecked(".jpg" in current)
        self.chk_png.setChecked(".png" in current)
        self.chk_webp.setChecked(".webp" in current)
        self.chk_docx.setChecked(cfg.allow_docx)

        for w in (self.chk_pdf, self.chk_jpg, self.chk_png, self.chk_webp, self.chk_docx):
            t_lay.addWidget(w)
        layout.addWidget(types_box)

        form = QFormLayout()
        self.cmb_paper = QComboBox()
        self.cmb_paper.addItem("A4", "a4")
        self.cmb_paper.addItem("Letter", "letter")
        self.cmb_paper.addItem("Auto", "auto")
        self.cmb_paper.setCurrentIndex(max(0, self.cmb_paper.findData(cfg.paper_size)))

        self.cmb_color = QComboBox()
        self.cmb_color.addItem("Grayscale (Black & White)", False)
        self.cmb_color.addItem("Colour", True)
        self.cmb_color.setCurrentIndex(1 if cfg.color else 0)

        self.cmb_duplex = QComboBox()
        self.cmb_duplex.addItem("Single-sided (Simplex)", "none")
        self.cmb_duplex.addItem("Double-sided (Long edge)", "long")
        self.cmb_duplex.addItem("Double-sided (Short edge)", "short")
        self.cmb_duplex.setCurrentIndex(max(0, self.cmb_duplex.findData(cfg.duplex)))

        self.chk_autostart = QCheckBox("Start PrintPost automatically with Windows")
        self.chk_autostart.setChecked(cfg.start_with_windows)

        form.addRow("Paper Size:", self.cmb_paper)
        form.addRow("Color Mode:", self.cmb_color)
        form.addRow("Duplex (if driver supports):", self.cmb_duplex)
        form.addRow("", self.chk_autostart)
        layout.addLayout(form)

    def validatePage(self) -> bool:
        types = []
        if self.chk_pdf.isChecked():
            types.append(".pdf")
        if self.chk_jpg.isChecked():
            types.extend([".jpg", ".jpeg"])
        if self.chk_png.isChecked():
            types.append(".png")
        if self.chk_webp.isChecked():
            types.append(".webp")
        if not types and not self.chk_docx.isChecked():
            QMessageBox.warning(self, "PrintPost", "Select at least one file type.")
            return False
        self.cfg.allowed_types = list(dict.fromkeys(types))
        self.cfg.allow_docx = self.chk_docx.isChecked()
        self.cfg.paper_size = self.cmb_paper.currentData()
        self.cfg.color = bool(self.cmb_color.currentData())
        self.cfg.duplex = self.cmb_duplex.currentData()
        self.cfg.start_with_windows = self.chk_autostart.isChecked()
        return True


class SummaryPage(QWizardPage):
    def __init__(self, cfg: AppConfig):
        super().__init__()
        self.cfg = cfg
        self.setTitle("Step 5 of 5: Ready! How to Use PrintPost")
        self.setSubTitle("Save these instructions or send them to your phone.")

        layout = QVBoxLayout(self)
        self.txt = QTextEdit()
        self.txt.setReadOnly(True)
        layout.addWidget(self.txt)

        btn_copy = QPushButton("Copy Test Mail Instructions")
        btn_copy.clicked.connect(self._copy_instructions)
        layout.addWidget(btn_copy)

    def initializePage(self) -> None:
        self.txt.setPlainText(
            f"1. Send an email TO: {self.cfg.email}\n"
            f"2. FROM one of: {', '.join(self.cfg.allowed_senders)}\n"
            f"3. Exact SUBJECT format:\n"
            f"   PRINT {self.cfg.pin} copies=1\n"
            f"   (Example for 2 copies: PRINT {self.cfg.pin} copies=2)\n\n"
            f"4. Attach a PDF or photo ({', '.join(self.cfg.allowed_types)})\n"
            f"5. Printer: {self.cfg.printer_name}\n"
            f"   Method: {self.cfg.preferred_backend_for() or 'Auto'}\n\n"
            f"Even if the printer is OFF, PrintPost keeps retrying for {self.cfg.expire_hours}h "
            f"and prints once the printer is back ON."
        )

    def _copy_instructions(self) -> None:
        QApplication.clipboard().setText(self.txt.toPlainText())
        QMessageBox.information(self, "PrintPost", "Instructions copied to clipboard!")


class SetupWizard(QWizard):
    def __init__(self, cfg: AppConfig, print_manager: PrintManager, parent=None):
        super().__init__(parent)
        self.cfg = AppConfig(**cfg.__dict__)
        self.cfg.allowed_senders = list(cfg.allowed_senders)
        self.cfg.allowed_types = list(cfg.allowed_types)
        self.cfg.printer_backends = dict(cfg.printer_backends)

        self.setWindowTitle("PrintPost Setup Wizard")
        self.setMinimumSize(620, 480)
        self.addPage(MailboxPage(self.cfg))
        self.addPage(PrinterPage(self.cfg, print_manager))
        self.addPage(SecurityPage(self.cfg))
        self.addPage(RulesPage(self.cfg))
        self.addPage(SummaryPage(self.cfg))
