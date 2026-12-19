"""Dashboard window: status, pending/history jobs, Retry/Cancel, Test page, Diagnostics."""
from __future__ import annotations

import datetime
import threading

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from printpost import APP_NAME, VERSION
from printpost.core.config import AppConfig
from printpost.core.diagnostics import create_diagnostics_zip
from printpost.core.state import StateStore
from printpost.printing.manager import PrintManager


class DashboardWindow(QMainWindow):
    open_settings_requested = Signal()
    retry_job_requested = Signal(str)
    cancel_job_requested = Signal(str)
    _test_page_done = Signal(bool, str)

    def __init__(
        self,
        get_cfg,
        state: StateStore,
        print_manager: PrintManager,
        poller,
        parent=None,
    ):
        super().__init__(parent)
        self.get_cfg = get_cfg
        self.state = state
        self.pm = print_manager
        self.poller = poller

        self.setWindowTitle(f"{APP_NAME} Dashboard (v{VERSION})")
        self.setMinimumSize(540, 400)
        self.resize(860, 560)

        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)

        # Top status cards
        cards = QHBoxLayout()
        mail_box = QGroupBox("Mailbox")
        m_lay = QVBoxLayout(mail_box)
        self.lbl_mail = QLabel("Connecting...")
        self.lbl_mail.setWordWrap(True)
        m_lay.addWidget(self.lbl_mail)

        prn_box = QGroupBox("Printer")
        p_lay = QVBoxLayout(prn_box)
        self.lbl_printer = QLabel("-")
        self.lbl_printer.setWordWrap(True)
        p_lay.addWidget(self.lbl_printer)

        cards.addWidget(mail_box)
        cards.addWidget(prn_box)
        root.addLayout(cards)

        # Action bar
        actions = QHBoxLayout()
        self.btn_test = QPushButton("Send Test Page")
        self.btn_test.setMinimumHeight(40)
        self.btn_test.setStyleSheet("font-weight: bold;")
        self.btn_settings = QPushButton("Settings")
        self.btn_diag = QPushButton("Diagnostics (.zip)")

        actions.addWidget(self.btn_test, 2)
        actions.addWidget(self.btn_settings, 1)
        actions.addWidget(self.btn_diag, 1)
        root.addLayout(actions)

        # Jobs table
        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(
            ["Time", "Sender", "File", "Pages", "Copies", "Backend", "Result", "Actions"]
        )
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(7, QHeaderView.ResizeMode.ResizeToContents)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        root.addWidget(self.table, 1)

        self.btn_test.clicked.connect(self._send_test_page)
        self.btn_settings.clicked.connect(self.open_settings_requested.emit)
        self.btn_diag.clicked.connect(self._export_diagnostics)
        self._test_page_done.connect(self._on_test_page_done)

        self._timer = QTimer(self)
        self._timer.timeout.connect(self.refresh)
        self._timer.start(2000)
        self.refresh()

    def _send_test_page(self) -> None:
        cfg: AppConfig = self.get_cfg()
        if not cfg.printer_name:
            QMessageBox.warning(self, APP_NAME, "No printer configured.")
            return
        self.btn_test.setEnabled(False)
        self.btn_test.setText("Sending test page...")

        def work():
            res = self.pm.print_calibration_page(cfg, cfg.printer_name)
            self._test_page_done.emit(res.success, res.message)

        threading.Thread(target=work, daemon=True).start()

    def _on_test_page_done(self, ok: bool, msg: str) -> None:
        self.btn_test.setEnabled(True)
        self.btn_test.setText("Send Test Page")
        if ok:
            QMessageBox.information(self, APP_NAME, f"Test page sent!\n{msg}")
        else:
            QMessageBox.warning(self, APP_NAME, f"Test page failed:\n{msg}")

    def _export_diagnostics(self) -> None:
        dest, _ = QFileDialog.getSaveFileName(
            self,
            "Save Diagnostics Zip",
            "PrintPost_Diagnostics.zip",
            "Zip Files (*.zip)",
        )
        if not dest:
            return
        from pathlib import Path
        out = create_diagnostics_zip(self.get_cfg(), self.state, self.pm, Path(dest))
        QMessageBox.information(self, APP_NAME, f"Diagnostics saved to:\n{out}")

    def refresh(self) -> None:
        cfg: AppConfig = self.get_cfg()
        mail_state = "Paused" if self.poller.paused else ("Connected" if self.poller.mail_connected else "Connecting / Waiting")
        self.lbl_mail.setText(f"{cfg.email or '(not set)'}\nStatus: {mail_state}")
        pref = cfg.preferred_backend_for() or "Auto"
        self.lbl_printer.setText(f"{cfg.printer_name or '(not set)'}\nMethod: {pref}")

        jobs = self.state.list_jobs()
        self.table.setRowCount(len(jobs))
        for row, job in enumerate(jobs):
            ts = datetime.datetime.fromtimestamp(job.received_at or job.updated_at).strftime("%d-%m %H:%M")
            files_str = ", ".join(f.get("name", "?") for f in job.files) or "-"
            result_str = job.status if not job.error else f"{job.status}: {job.error[:50]}"

            vals = [
                ts,
                job.sender,
                files_str,
                str(job.total_pages),
                str(job.copies),
                job.backend or "-",
                result_str,
            ]
            for col, val in enumerate(vals):
                item = QTableWidgetItem(val)
                item.setToolTip(val)
                self.table.setItem(row, col, item)

            act_widget = QWidget()
            act_lay = QHBoxLayout(act_widget)
            act_lay.setContentsMargins(2, 2, 2, 2)
            if job.status in ("pending", "failed"):
                btn_retry = QPushButton("Retry")
                btn_retry.clicked.connect(lambda _, jid=job.job_id: self.retry_job_requested.emit(jid))
                act_lay.addWidget(btn_retry)
            if job.status in ("pending", "printing", "failed"):
                btn_cancel = QPushButton("Cancel")
                btn_cancel.clicked.connect(lambda _, jid=job.job_id: self.cancel_job_requested.emit(jid))
                act_lay.addWidget(btn_cancel)
            self.table.setCellWidget(row, 7, act_widget)
