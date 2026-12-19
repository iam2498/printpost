"""High-DPI, dark/light mode, and icon helpers for PySide6."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QApplication


def configure_app_style(app: QApplication) -> None:
    app.setStyle("Fusion")
    app.setQuitOnLastWindowClosed(False)


def make_status_icon(state: str = "ok") -> QIcon:
    """Draws a crisp 64x64 printer tray icon colored green (ok), orange (paused), or red (error)."""
    colors = {
        "ok": "#1a9e4b",
        "paused": "#e08a00",
        "error": "#d32f2f",
    }
    bg = QColor(colors.get(state, "#1a9e4b"))
    pm = QPixmap(64, 64)
    pm.fill(Qt.GlobalColor.transparent)

    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(bg)
    p.setPen(Qt.PenStyle.NoPen)
    p.drawRoundedRect(4, 4, 56, 56, 12, 12)

    p.setBrush(QColor("white"))
    p.drawRect(22, 12, 20, 14)
    p.drawRoundedRect(12, 24, 40, 18, 4, 4)
    p.drawRect(22, 36, 20, 16)

    p.setPen(bg)
    p.drawLine(25, 42, 39, 42)
    p.drawLine(25, 47, 39, 47)
    p.end()
    return QIcon(pm)
