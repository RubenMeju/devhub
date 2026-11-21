"""Central dark theme: palette, fonts and global Qt stylesheet."""

from __future__ import annotations

from PySide6.QtGui import QColor, QFont, QLinearGradient, QPalette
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

# Semantic surfaces for the Tasks redesign (Fase 1). Additive tokens;
# the base rules below are untouched so other tabs are unaffected.
SUCCESS_BG = "#1e3328"
SUCCESS_BORDER = "#2f5f42"
WARNING_BG = "#3a2b00"
WARNING_BORDER = "#7a5b00"
DANGER_BG = "#3a2425"
DANGER_BORDER = "#6b3535"
INFO_BG = "#1b2b3d"
INFO_BORDER = "#2d4a6b"
ROW_HOVER = "#2c2c31"
TEXT_FAINT = "#70707a"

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

/* ---------- Tasks redesign: scoped components (Fase 1) ----------
   Every selector below targets an objectName used ONLY by
   ui/tasks_components.py, so Dashboard / Vault / Ocio are unaffected. */
QFrame#segmentBar {{
    background-color: {SURFACE_ALT};
    border: 1px solid {BORDER};
    border-radius: 10px;
}}
QPushButton#segmentButton {{
    background: transparent;
    border: none;
    border-radius: 7px;
    padding: 7px 18px;
    color: {TEXT_MUTED};
    font-weight: 600;
}}
QPushButton#segmentButton:hover:!checked {{
    color: {TEXT};
    background-color: {SURFACE_HOVER};
}}
QPushButton#segmentButton:checked {{
    background-color: {INFO_BG};
    color: {TEXT};
    border: 1px solid {INFO_BORDER};
}}
QPushButton#kpiChip {{
    background-color: {SURFACE};
    border: 1px solid {BORDER};
    border-left: 3px solid {BORDER_LIGHT};
    border-radius: 8px;
    padding: 6px 12px;
    color: {TEXT_MUTED};
    font-weight: 600;
}}
QPushButton#kpiChip:hover {{
    color: {TEXT};
    border-color: {BORDER_LIGHT};
}}
QPushButton#kpiChip[tone="info"] {{ border-left-color: {ACCENT}; }}
QPushButton#kpiChip[tone="success"] {{ border-left-color: {SUCCESS}; }}
QPushButton#kpiChip[tone="warning"] {{ border-left-color: {WARNING}; }}
QPushButton#kpiChip[tone="danger"] {{ border-left-color: {DANGER}; }}
QPushButton#kpiChip:checked {{ color: {TEXT}; }}
QPushButton#kpiChip:checked[tone="info"] {{
    background-color: {INFO_BG};
    border-color: {ACCENT};
}}
QPushButton#kpiChip:checked[tone="success"] {{
    background-color: {SUCCESS_BG};
    border-color: {SUCCESS};
}}
QPushButton#kpiChip:checked[tone="warning"] {{
    background-color: {WARNING_BG};
    border-color: {WARNING};
}}
QPushButton#kpiChip:checked[tone="danger"] {{
    background-color: {DANGER_BG};
    border-color: {DANGER};
}}
QFrame#statStrip {{
    background-color: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: 10px;
}}
QLabel#statValue {{
    color: {TEXT};
    font-size: 16px;
    font-weight: 700;
}}
QLabel#statCaption {{
    color: {TEXT_MUTED};
    font-size: 11px;
}}
QFrame#statSeparator {{
    background-color: {BORDER};
    border: none;
}}
QFrame#usageCard {{
    background-color: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: 10px;
}}
QFrame#opencodeTop {{
    background-color: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: 10px;
}}
QLabel#usageCardTitle {{
    color: #c9c9d1;
    font-size: 12px;
    font-weight: 600;
}}
QLabel#usageName {{
    color: #cfcfd6;
    font-size: 12px;
    font-weight: 600;
}}
QLabel#usageNameHero {{
    color: {TEXT};
    font-size: 13px;
    font-weight: 700;
}}
QLabel#usageValue {{
    color: {TEXT};
    font-size: 13px;
    font-weight: 700;
}}
QLabel#usageValueHero {{
    color: {TEXT};
    font-size: 16px;
    font-weight: 700;
}}
QLabel#usageReset {{
    color: {TEXT_MUTED};
    font-size: 11px;
}}
QProgressBar#usageMeter {{
    background-color: {SURFACE_ALT};
    border: 1px solid {BORDER};
    border-radius: 4px;
    min-height: 6px;
    max-height: 6px;
    text-align: center;
}}
QProgressBar#usageMeter[hero="true"] {{
    min-height: 10px;
    max-height: 10px;
    border-radius: 5px;
}}
QProgressBar#driveBar {{
    background-color: {SURFACE_ALT};
    border: 1px solid {BORDER};
    border-radius: 4px;
    min-height: 8px;
    max-height: 8px;
    text-align: center;
}}
QProgressBar#driveBar::chunk {{
    background-color: {ACCENT};
    border-radius: 3px;
}}
/* Segmented usage bar (custom paint): orange consumed + green
   available. Threshold levels (ok/warn/crit) are intentionally NOT
   encoded with colour anymore; the widget keeps the ``level`` dynamic
   property only for backward compatibility. */
QWidget#usageSegmentBar {{
    background: transparent;
    border: none;
}}
QLabel#usageLegend {{
    color: {TEXT_MUTED};
    font-size: 11px;
}}
QFrame#usageSwatchConsumed {{
    background-color: {WARNING};
    border: 1px solid {WARNING};
    border-radius: 3px;
    min-width: 12px;
    max-width: 12px;
    min-height: 12px;
    max-height: 12px;
}}
QFrame#usageSwatchAvailable {{
    background-color: {SUCCESS};
    border: 1px solid {SUCCESS};
    border-radius: 3px;
    min-width: 12px;
    max-width: 12px;
    min-height: 12px;
    max-height: 12px;
}}
QFrame#filterPanel {{
    background-color: #232327;
    border: 1px solid {BORDER};
    border-radius: 10px;
}}
QLabel#sectionCaption {{
    color: {TEXT_MUTED};
    font-size: 11px;
    font-weight: 600;
}}
QLabel#emptyTitle {{
    color: {TEXT};
    font-size: 14px;
    font-weight: 700;
}}
QLabel#emptyHint {{
    color: {TEXT_MUTED};
    font-size: 12px;
}}
QTableWidget#taskTable, QTableWidget#opencodeTable {{
    alternate-background-color: {SURFACE};
}}
QTableWidget#taskTable::item, QTableWidget#opencodeTable::item {{
    padding: 7px 10px;
    border: none;
}}
QTableWidget#taskTable::item:hover, QTableWidget#opencodeTable::item:hover {{
    background-color: {ROW_HOVER};
}}

/* ---------- OpenCode activity (Fase 2): session + todo detail ------ */
QTableWidget#opencodeSessions {{
    alternate-background-color: {SURFACE};
}}
QTableWidget#opencodeSessions::item {{
    padding: 7px 10px;
    border: none;
}}
QTableWidget#opencodeSessions::item:hover {{
    background-color: {ROW_HOVER};
}}
QTableWidget#opencodeSessions::item:selected {{
    background-color: #24405e;
    color: #ffffff;
    border-left: 3px solid {ACCENT};
}}
QTableWidget#opencodeSessions::item:selected:!active {{
    background-color: {INFO_BG};
    color: #ffffff;
    border-left: 3px solid {BORDER_LIGHT};
}}
QTableWidget#opencodeSessions::item:selected:hover {{
    background-color: #24405e;
}}
QLabel#statusLine {{
    color: {TEXT_MUTED};
    font-size: 12px;
}}
QLabel#statusLine[state="ok"] {{
    color: {TEXT};
}}
QLabel#statusLine[state="warn"] {{
    color: {WARNING};
}}
QLabel#statusLine[state="error"] {{
    color: #ff7a72;
}}
QLabel#statusLine[state="unknown"] {{
    color: {TEXT_MUTED};
}}
QLabel#detailTitle {{
    color: #f2f2f5;
    font-size: 15px;
    font-weight: 700;
}}
QLabel#detailMeta {{
    color: {TEXT_MUTED};
    font-size: 12px;
}}
QLabel#detailStatus {{
    color: {TEXT_MUTED};
    font-size: 12px;
}}
QLabel#detailStatus[state="loading"] {{
    color: {TEXT};
}}
QLabel#todoGroup {{
    color: {TEXT};
    font-size: 12px;
    font-weight: 700;
    background-color: {SURFACE};
    border: 1px solid {BORDER};
    border-left: 3px solid {BORDER_LIGHT};
    border-radius: 8px;
    padding: 6px 10px;
    margin-top: 6px;
}}
QLabel#todoGroup[group="progress"] {{
    border-left-color: {ACCENT};
}}
QLabel#todoGroup[group="pending"] {{
    border-left-color: {WARNING};
}}
QLabel#todoGroup[group="done"] {{
    border-left-color: {SUCCESS};
}}
QLabel#todoGroup[group="other"] {{
    border-left-color: {BORDER_LIGHT};
}}
QLabel#todoItem {{
    color: {TEXT};
    background-color: {SURFACE};
    border: 1px solid {BORDER};
    border-left: 3px solid {BORDER_LIGHT};
    border-radius: 8px;
    padding: 7px 10px;
}}
QLabel#todoItem[group="progress"] {{
    border-left-color: {ACCENT};
}}
QLabel#todoItem[group="pending"] {{
    border-left-color: {WARNING};
}}
QLabel#todoItem[group="done"] {{
    border-left-color: {SUCCESS};
}}
QLabel#todoItem[group="other"] {{
    border-left-color: {BORDER_LIGHT};
}}
"""


def apply_theme(
    app: QApplication,
    theme: str = "dark",
    density: str = "comfortable",
) -> None:
    """Apply the dark theme to the whole application.

    Fase 4: ``theme`` admite ``"dark"`` (actual) y
    ``"dark-high-contrast"`` (mismo diseño, más contraste). ``density``
    admite ``"comfortable"`` (actual) y ``"compact"`` (menos relleno y
    letra base menor). Valores desconocidos caen al valor seguro.
    No existe tema claro en esta intervención. Sin QSS fuera de aquí.
    """
    if theme not in ("dark", "dark-high-contrast"):
        theme = "dark"
    if density not in ("comfortable", "compact"):
        density = "comfortable"
    app.setStyle("Fusion")

    font = QFont()
    font.setFamilies(["Noto Sans", "DejaVu Sans", "Segoe UI", "Sans Serif"])
    font.setPointSize(10 if density == "comfortable" else 9)
    app.setFont(font)

    palette = QPalette()
    if theme == "dark-high-contrast":
        bg, surface, border, text, muted = (
            "#000000", "#141416", "#8e8e99", "#ffffff", "#d0d0d8",
        )
        base, button, highlight = "#000000", "#1c1c22", "#66b3ff"
    else:
        bg, surface, border, text, muted = (
            BG, SURFACE, BORDER, TEXT, TEXT_MUTED,
        )
        base, button, highlight = "#202023", "#333338", ACCENT
    palette.setColor(QPalette.ColorRole.Window, QColor(bg))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(text))
    palette.setColor(QPalette.ColorRole.Base, QColor(base))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor(surface))
    palette.setColor(QPalette.ColorRole.Text, QColor(text))
    palette.setColor(QPalette.ColorRole.Button, QColor(button))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor(text))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(highlight))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor("#08111c"))
    palette.setColor(QPalette.ColorRole.ToolTipBase, QColor(surface))
    palette.setColor(QPalette.ColorRole.ToolTipText, QColor(text))
    palette.setColor(QPalette.ColorRole.PlaceholderText, QColor("#70707a"))
    palette.setColor(
        QPalette.ColorGroup.Disabled,
        QPalette.ColorRole.Text,
        QColor("#6c6c75" if theme == "dark" else muted),
    )
    palette.setColor(
        QPalette.ColorGroup.Disabled,
        QPalette.ColorRole.ButtonText,
        QColor("#6c6c75" if theme == "dark" else muted),
    )
    app.setPalette(palette)
    stylesheet = APP_QSS
    if theme == "dark-high-contrast":
        stylesheet += HIGH_CONTRAST_QSS
    if density == "compact":
        stylesheet += COMPACT_QSS
    app.setStyleSheet(stylesheet)


def hex_to_rgb(value: str) -> tuple[int, int, int]:
    """``#rrggbb`` a tupla, en Python puro (sin QColor)."""
    if not isinstance(value, str):
        raise ValueError(f"color inválido: {value!r}")
    text = value.strip().lstrip("#")
    if len(text) != 6:
        raise ValueError(f"color inválido: {value!r}")
    try:
        return (int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16))
    except ValueError as exc:
        raise ValueError(f"color inválido: {value!r}") from exc


_ACCENT_RGB = hex_to_rgb(ACCENT)

_gradient_cache: dict[tuple[int, int], QLinearGradient] = {}
_font_cache: dict[tuple[int, bool], QFont] = {}


def placeholder_gradient(height: int, peak_alpha: int = 38) -> QLinearGradient:
    """Degradado vertical del acento para placeholders (cacheado).

    Existe porque el dibujado línea a línea (cientos de ``drawLine`` por
    tarjeta) desencadena ``none_dealloc`` en el wheel PySide6 cp310 del
    bundle AppImage: un solo ``fillRect`` con este degradado es seguro.
    """
    key = (int(height), int(peak_alpha))
    gradient = _gradient_cache.get(key)
    if gradient is None:
        gradient = QLinearGradient(0, 0, 0, max(1, int(height)))
        r, g, b = _ACCENT_RGB
        gradient.setColorAt(0.0, QColor(r, g, b, max(0, min(255, int(peak_alpha)))))
        gradient.setColorAt(1.0, QColor(r, g, b, 0))
        _gradient_cache[key] = gradient
    return gradient


def placeholder_font(point_size: int, bold: bool = False) -> QFont:
    """Fuente cacheada para placeholders (evita construir miles de QFont)."""
    key = (int(point_size), bool(bold))
    font = _font_cache.get(key)
    if font is None:
        font = QFont()
        font.setPointSize(int(point_size))
        font.setBold(bool(bold))
        _font_cache[key] = font
    return font


# Tokens del Home cinematográfico (Fase 1). Aditivos: no alteran la base.
HERO_HEIGHT = 380
HERO_GRADIENT_TOP = "rgba(10, 12, 20, 0)"
HERO_GRADIENT_BOTTOM = "rgba(10, 12, 20, 235)"
HERO_TITLE_SIZE = 30
HERO_META_SIZE = 13
HERO_OVERVIEW_SIZE = 13
RAIL_CARD_WIDTH = 200
RAIL_CARD_WIDTH_COMPACT = 160
RAIL_TITLE_SIZE = 15
RAIL_ARROW_SIZE = 34
TOPBAR_HEIGHT = 46

OCIO_HOME_QSS = f"""
QFrame#ocioTopBar {{
    background-color: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: 10px;
}}
QPushButton#topBarButton {{
    background-color: transparent;
    border: none;
    border-radius: 8px;
    color: {TEXT_MUTED};
    font-size: 13px;
    font-weight: 600;
    padding: 8px 14px;
}}
QPushButton#topBarButton:hover {{
    color: {TEXT};
    background-color: {SURFACE_HOVER};
}}
QPushButton#topBarButton[active="true"] {{
    color: {TEXT};
    background-color: {SURFACE_ALT};
    border-bottom: 2px solid {ACCENT};
}}
QFrame#heroBanner {{
    background-color: #0a0c14;
    border: 1px solid {BORDER};
    border-radius: 14px;
}}
QFrame#railWidget {{
    background-color: transparent;
    border: none;
}}
QLabel#railTitle {{
    color: {TEXT};
    font-size: {RAIL_TITLE_SIZE}px;
    font-weight: 700;
}}
QPushButton#railArrow {{
    background-color: {SURFACE_ALT};
    border: 1px solid {BORDER};
    border-radius: {RAIL_ARROW_SIZE // 2}px;
    color: {TEXT};
    font-size: 15px;
    font-weight: 700;
}}
QPushButton#railArrow:hover {{
    background-color: {SURFACE_HOVER};
    border-color: {ACCENT};
}}
"""

# Fase 4: capas aditivas de apariencia. Se concatenan DESPUÉS de
# APP_QSS para que, a igual especificidad, prevalezcan. No alteran la
# base ni introducen QSS fuera de este módulo.
HIGH_CONTRAST_QSS = """
QWidget {
    color: #ffffff;
}
QMainWindow, QDialog {
    background-color: #000000;
}
QToolTip {
    background-color: #141416;
    color: #ffffff;
    border: 1px solid #8e8e99;
}
QTabBar::tab {
    color: #d0d0d8;
}
QTabBar::tab:selected {
    color: #ffffff;
    border-bottom: 2px solid #66b3ff;
}
QPushButton {
    background-color: #1c1c22;
    color: #ffffff;
    border: 1px solid #8e8e99;
}
QPushButton:disabled {
    background-color: #141416;
    color: #d0d0d8;
    border-color: #55555f;
}
QLineEdit, QSpinBox, QComboBox {
    background-color: #000000;
    color: #ffffff;
    border: 1px solid #8e8e99;
}
QLineEdit:disabled, QSpinBox:disabled {
    color: #d0d0d8;
    background-color: #141416;
}
QTableWidget {
    background-color: #0a0a0c;
    color: #ffffff;
    border: 1px solid #8e8e99;
    gridline-color: #55555f;
}
QHeaderView::section {
    background-color: #1c1c22;
    color: #ffffff;
    border-bottom: 1px solid #8e8e99;
}
QGroupBox {
    color: #ffffff;
    border: 1px solid #8e8e99;
}
QLabel#subheading, QLabel#muted, QLabel#usageLegend, QLabel#usageReset,
QLabel#statusLine, QLabel#sectionCaption, QLabel#emptyHint,
QLabel#detailMeta, QLabel#gaugeSubDetail {
    color: #d0d0d8;
}
"""

COMPACT_QSS = """
QWidget {
    font-size: 12px;
}
QTabBar::tab {
    padding: 6px 16px;
}
QPushButton {
    padding: 4px 10px;
    min-height: 14px;
}
QLineEdit, QSpinBox, QComboBox {
    padding: 4px 7px;
}
QTableWidget::item {
    padding: 3px 6px;
}
QTableWidget#taskTable::item, QTableWidget#opencodeTable::item,
QTableWidget#opencodeSessions::item {
    padding: 4px 7px;
}
"""
