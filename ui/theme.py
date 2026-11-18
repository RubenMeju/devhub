"""Central dark theme: palette, fonts and global Qt stylesheet."""

from __future__ import annotations

from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication

# Shared colour tokens -------------------------------------------------
BG = "#1e1e20"
SURFACE = "#252528"
SURFACE_ALT = "#2b2b2e"
SURFACE_HOVER = "#34343a"
BORDER = "#3a3a40"
BORDER_LIGHT = "#47474f"
TEXT = "#e6e6ea"
TEXT_MUTED = "#9a9aa4"
ACCENT = "#3b9dff"
ACCENT_HOVER = "#5aafff"
SUCCESS = "#34c759"
WARNING = "#ffb020"
DANGER = "#ff4f45"

APP_QSS = f"""
QWidget {{
    color: {TEXT};
    font-size: 13px;
}}
QMainWindow, QDialog {{
    background-color: {BG};
}}
QToolTip {{
    background-color: {SURFACE_ALT};
    color: {TEXT};
    border: 1px solid {BORDER_LIGHT};
    padding: 5px 7px;
    border-radius: 6px;
}}

/* ---------- Tabs ---------- */
QTabWidget::pane {{
    border: 1px solid {BORDER};
    border-radius: 12px;
    background-color: {BG};
    top: -1px;
}}
QTabBar {{
    background: transparent;
}}
QTabBar::tab {{
    background: transparent;
    color: {TEXT_MUTED};
    padding: 9px 22px;
    margin-right: 4px;
    border: none;
    border-bottom: 2px solid transparent;
    font-size: 13px;
    font-weight: 600;
}}
QTabBar::tab:selected {{
    color: {TEXT};
    border-bottom: 2px solid {ACCENT};
}}
QTabBar::tab:hover:!selected {{
    color: #c8c8d0;
}}

/* ---------- Buttons ---------- */
QPushButton {{
    background-color: #333338;
    color: {TEXT};
    border: 1px solid {BORDER_LIGHT};
    border-radius: 8px;
    padding: 7px 16px;
    min-height: 18px;
}}
QPushButton:hover {{
    background-color: {SURFACE_HOVER};
    border-color: #55555f;
}}
QPushButton:pressed {{
    background-color: #2a2a2f;
}}
QPushButton:disabled {{
    background-color: #2a2a2e;
    color: #6c6c75;
    border-color: #38383e;
}}
QPushButton#primaryButton {{
    background-color: {ACCENT};
    color: #08111c;
    border: 1px solid {ACCENT};
    font-weight: 700;
}}
QPushButton#primaryButton:hover {{
    background-color: {ACCENT_HOVER};
    border-color: {ACCENT_HOVER};
}}
QPushButton#dangerButton {{
    background-color: transparent;
    color: #ff7a72;
    border: 1px solid #6b3535;
}}
QPushButton#dangerButton:hover {{
    background-color: #3a2425;
    border-color: #a34843;
}}
QPushButton#ghostButton {{
    background-color: transparent;
    border: 1px solid transparent;
    color: {TEXT_MUTED};
}}
QPushButton#ghostButton:hover {{
    background-color: {SURFACE_ALT};
    color: {TEXT};
}}

/* ---------- Inputs ---------- */
QLineEdit, QSpinBox, QComboBox {{
    background-color: #202023;
    color: {TEXT};
    border: 1px solid {BORDER_LIGHT};
    border-radius: 7px;
    padding: 7px 9px;
    selection-background-color: {ACCENT};
    selection-color: #08111c;
}}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus {{
    border-color: {ACCENT};
}}
QLineEdit:disabled, QSpinBox:disabled {{
    color: #6c6c75;
    background-color: #242427;
}}
QSpinBox::up-button, QSpinBox::down-button {{
    width: 18px;
    background-color: {SURFACE_ALT};
    border: none;
}}
QCheckBox {{
    color: {TEXT};
    spacing: 7px;
}}
QCheckBox:disabled {{
    color: #6c6c75;
}}

/* ---------- Tables ---------- */
QTableWidget {{
    background-color: {SURFACE};
    alternate-background-color: #29292d;
    color: {TEXT};
    border: 1px solid {BORDER};
    border-radius: 9px;
    gridline-color: #33333a;
    selection-background-color: #2d4a6b;
    selection-color: #ffffff;
    outline: none;
}}
QTableWidget::item {{
    padding: 6px 8px;
    border: none;
}}
QTableWidget::item:selected {{
    background-color: #2d4a6b;
}}
QHeaderView::section {{
    background-color: #2f2f34;
    color: #b8b8c0;
    padding: 7px 8px;
    border: none;
    border-bottom: 1px solid {BORDER_LIGHT};
    font-weight: 600;
}}
QTableCornerButton::section {{
    background-color: #2f2f34;
    border: none;
}}

/* ---------- Group boxes ---------- */
QGroupBox {{
    color: #c9c9d1;
    border: 1px solid {BORDER};
    border-radius: 10px;
    margin-top: 12px;
    padding-top: 8px;
    font-size: 12px;
    font-weight: 600;
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    left: 12px;
    padding: 0 5px;
}}

/* ---------- Scroll areas ---------- */
QScrollArea {{
    background: transparent;
    border: none;
}}
QScrollBar:vertical {{
    background: transparent;
    width: 10px;
    margin: 2px;
}}
QScrollBar::handle:vertical {{
    background: #48484f;
    border-radius: 4px;
    min-height: 28px;
}}
QScrollBar::handle:vertical:hover {{
    background: #5b5b64;
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    background: none;
    height: 0;
}}
QScrollBar:horizontal {{
    background: transparent;
    height: 10px;
    margin: 2px;
}}
QScrollBar::handle:horizontal {{
    background: #48484f;
    border-radius: 4px;
    min-width: 28px;
}}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
    background: none;
    width: 0;
}}

/* ---------- Misc labels ---------- */
QLabel#heading {{
    color: #f2f2f5;
    font-size: 19px;
    font-weight: 700;
}}
QLabel#subheading {{
    color: {TEXT_MUTED};
    font-size: 12px;
}}
QLabel#muted {{
    color: {TEXT_MUTED};
    font-size: 12px;
}}
QLabel#appTitle {{
    color: {TEXT};
    font-size: 13px;
    font-weight: 700;
    letter-spacing: 1px;
}}

/* ---------- Custom widgets ---------- */
QWidget#titleBar {{
    background-color: #232326;
    border-bottom: 1px solid {BORDER};
}}
QFrame#gaugeCard {{
    background-color: #26262a;
    border: 1px solid {BORDER};
    border-radius: 14px;
}}
QLabel#gaugeTitle {{
    color: #cfcfd6;
    font-size: 13px;
    font-weight: 700;
    letter-spacing: 1px;
}}
QLabel#gaugeDetail {{
    color: {TEXT};
    font-size: 13px;
    font-weight: 600;
}}
QLabel#gaugeSubDetail {{
    color: {TEXT_MUTED};
    font-size: 11px;
}}
QFrame#panel {{
    background-color: #232327;
    border: 1px solid {BORDER};
    border-radius: 12px;
}}
"""


def apply_theme(app: QApplication) -> None:
    """Apply the dark theme to the whole application."""
    app.setStyle("Fusion")

    font = QFont()
    font.setFamilies(["Noto Sans", "DejaVu Sans", "Segoe UI", "Sans Serif"])
    font.setPointSize(10)
    app.setFont(font)

    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor(BG))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.Base, QColor("#202023"))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor(SURFACE_ALT))
    palette.setColor(QPalette.ColorRole.Text, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.Button, QColor("#333338"))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(ACCENT))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor("#08111c"))
    palette.setColor(QPalette.ColorRole.ToolTipBase, QColor(SURFACE_ALT))
    palette.setColor(QPalette.ColorRole.ToolTipText, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.PlaceholderText, QColor("#70707a"))
    palette.setColor(
        QPalette.ColorGroup.Disabled,
        QPalette.ColorRole.Text,
        QColor("#6c6c75"),
    )
    palette.setColor(
        QPalette.ColorGroup.Disabled,
        QPalette.ColorRole.ButtonText,
        QColor("#6c6c75"),
    )
    app.setPalette(palette)
    app.setStyleSheet(APP_QSS)
