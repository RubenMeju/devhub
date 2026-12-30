"""Central dark theme: palette, fonts and global Qt stylesheet."""

from __future__ import annotations

from PySide6.QtGui import QColor, QFont, QLinearGradient, QPalette
from PySide6.QtWidgets import QApplication

# Shared colour tokens -------------------------------------------------
# Fondo principal negro puro; superficies elevadas entre #0B0B0D y
# #121214; bordes/separadores #1C1C20. Tarjetas/paneles siempre con
# borde para no fundirse con el fondo #000.
BG = "#000000"
SURFACE = "#0B0B0D"
SURFACE_ALT = "#121214"
SURFACE_HOVER = "#1A1A1E"
BORDER = "#1C1C20"
BORDER_LIGHT = "#2A2A2E"
TEXT = "#F2F2F5"
TEXT_MUTED = "#A8A8B3"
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
ROW_HOVER = "#1A1A1E"
TEXT_FAINT = "#8A8A92"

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
    color: {TEXT};
}}

/* ---------- Menus / dialogs ---------- */
QMenu {{
    background-color: {SURFACE_ALT};
    color: {TEXT};
    border: 1px solid {BORDER};
    border-radius: 8px;
    padding: 4px;
}}
QMenu::item {{
    padding: 6px 22px 6px 28px;
    border-radius: 6px;
}}
QMenu::item:selected {{
    background-color: {SURFACE_HOVER};
    color: {TEXT};
}}
QMenu::item:disabled {{
    color: {TEXT_FAINT};
    background: transparent;
}}
QMenu::indicator {{
    width: 14px;
    height: 14px;
}}
QMenu::separator {{
    height: 1px;
    background: {BORDER};
    margin: 4px 8px;
}}
QMessageBox {{
    background-color: {BG};
}}
QMessageBox QLabel {{
    color: {TEXT};
}}
QComboBox QAbstractItemView {{
    background-color: {SURFACE_ALT};
    color: {TEXT};
    border: 1px solid {BORDER};
    selection-background-color: {ACCENT};
    selection-color: #08111c;
    outline: none;
}}

/* ---------- Buttons ---------- */
QPushButton {{
    background-color: {SURFACE_ALT};
    color: {TEXT};
    border: 1px solid {BORDER_LIGHT};
    border-radius: 8px;
    padding: 7px 16px;
    min-height: 18px;
}}
QPushButton:hover {{
    background-color: {SURFACE_HOVER};
    border-color: {BORDER_LIGHT};
}}
QPushButton:pressed {{
    background-color: {SURFACE};
}}
QPushButton:focus {{
    border-color: {ACCENT};
    outline: 2px solid {ACCENT};
    outline-offset: 1px;
}}
QPushButton:disabled {{
    background-color: {SURFACE};
    color: {TEXT_FAINT};
    border-color: {BORDER};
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
    background-color: {SURFACE_ALT};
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
    color: {TEXT_FAINT};
    background-color: {SURFACE};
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
    color: {TEXT_FAINT};
}}

/* ---------- Tables ---------- */
QTableWidget, QTableView {{
    background-color: {SURFACE};
    alternate-background-color: {SURFACE_ALT};
    color: {TEXT};
    border: 1px solid {BORDER};
    border-radius: 9px;
    gridline-color: {BORDER};
    selection-background-color: #2d4a6b;
    selection-color: #ffffff;
    outline: none;
}}
QTableWidget::item, QTableView::item {{
    padding: 6px 8px;
    border: none;
}}
QTableWidget::item:selected, QTableView::item:selected {{
    background-color: #2d4a6b;
}}
QHeaderView::section {{
    background-color: {SURFACE_ALT};
    color: {TEXT_MUTED};
    padding: 7px 8px;
    border: none;
    border-bottom: 1px solid {BORDER_LIGHT};
    font-weight: 600;
}}
QTableCornerButton::section {{
    background-color: {SURFACE_ALT};
    border: none;
}}

/* ---------- Group boxes ---------- */
QGroupBox {{
    color: {TEXT_MUTED};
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
    background: {SURFACE_HOVER};
    border-radius: 4px;
    min-height: 28px;
}}
QScrollBar::handle:vertical:hover {{
    background: {BORDER_LIGHT};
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
    background: {SURFACE_HOVER};
    border-radius: 4px;
    min-width: 28px;
}}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
    background: none;
    width: 0;
}}
QScrollBar::handle:horizontal:hover {{
    background: {BORDER_LIGHT};
}}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
    background: none;
    width: 0;
}}

/* ---------- Misc labels ---------- */
QLabel#heading {{
    color: {TEXT};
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
    background-color: {SURFACE};
    border-bottom: 1px solid {BORDER};
}}
QFrame#gaugeCard {{
    background-color: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: 14px;
}}
QLabel#gaugeTitle {{
    color: {TEXT};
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
    background-color: {SURFACE};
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
    color: {TEXT_MUTED};
    font-size: 12px;
    font-weight: 600;
}}
QGroupBox#usagePanel {{
    background-color: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: 12px;
    margin-top: 10px;
    padding: 14px 16px 16px 16px;
}}
QGroupBox#usagePanel::title {{
    subcontrol-origin: margin;
    left: 14px;
    padding: 0 6px;
    color: {TEXT};
    font-size: 14px;
    font-weight: 700;
}}
QFrame#usageMeter {{
    background: transparent;
    border: none;
}}
QFrame#usageMeter[variant="hero"] {{
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #19150E, stop:0.55 #111113, stop:1 #0C0C0E);
    border: 1px solid #3A2E1A;
    border-radius: 14px;
}}
QFrame#usageMeter[variant="secondary"] {{
    background-color: {SURFACE_ALT};
    border: 1px solid {BORDER};
    border-radius: 10px;
}}
QLabel#usageName {{
    color: {TEXT_MUTED};
    font-size: 12px;
    font-weight: 600;
}}
QLabel#usageNameHero {{
    color: {TEXT};
    font-size: 14px;
    font-weight: 700;
}}
QLabel#usageHeroPercent {{
    color: {TEXT};
    font-size: 30px;
    font-weight: 800;
}}
QLabel#usageRingCaption {{
    color: {TEXT_MUTED};
    font-size: 11px;
    font-weight: 600;
}}
QLabel#usageHeroDetail {{
    color: #D6D6DE;
    font-size: 12px;
    font-weight: 600;
}}
QLabel#usageValue {{
    color: {TEXT};
    font-size: 22px;
    font-weight: 800;
}}
QLabel#usageDetail {{
    color: {TEXT_MUTED};
    font-size: 11px;
}}
QLabel#usageValueHero {{
    color: {TEXT};
    font-size: 18px;
    font-weight: 800;
}}
QLabel#usageReset {{
    color: {TEXT_MUTED};
    font-size: 11px;
}}
QLabel#usageResetHero {{
    color: #D6D6DE;
    font-size: 12px;
    font-weight: 600;
}}
QLabel#usagePlanPill {{
    background-color: {SURFACE_ALT};
    border: 1px solid {BORDER_LIGHT};
    border-radius: 9px;
    padding: 3px 10px;
    color: {TEXT};
    font-size: 11px;
    font-weight: 700;
}}
QPushButton#usageRefreshButton {{
    background-color: {SURFACE_ALT};
    color: {TEXT};
    border: 1px solid {BORDER_LIGHT};
    border-radius: 7px;
    padding: 6px 12px;
    font-size: 12px;
    font-weight: 600;
}}
QPushButton#usageRefreshButton:hover {{
    background-color: {SURFACE_HOVER};
    border-color: #3A3A40;
}}
QPushButton#usageRefreshButton:disabled {{
    background-color: {SURFACE};
    color: {TEXT_FAINT};
    border-color: {BORDER};
}}
QPushButton#usageInfoButton {{
    background: transparent;
    color: {TEXT_MUTED};
    border: 1px solid {BORDER_LIGHT};
    border-radius: 11px;
    padding: 0;
    font-size: 12px;
    font-weight: 700;
}}
QPushButton#usageInfoButton:hover {{
    color: {TEXT};
    background-color: {SURFACE_HOVER};
    border-color: #3A3A40;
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
/* Batería de auriculares (Dashboard): color por nivel vía la
   propiedad dinámica ``level`` (ok/warn/low). El reposicionado del
   estilo (unpolish/polish) lo hace el propio DashboardTab. El % va
   en una etiqueta grande fuera de la barra (sin texto en la barra). */
QProgressBar#headsetBar {{
    background-color: {SURFACE_ALT};
    border: 1px solid {BORDER};
    border-radius: 7px;
    min-height: 14px;
    max-height: 14px;
    text-align: center;
}}
QProgressBar#headsetBar[level="ok"]::chunk {{
    background-color: {SUCCESS};
    border-radius: 6px;
}}
QProgressBar#headsetBar[level="warn"]::chunk {{
    background-color: {WARNING};
    border-radius: 6px;
}}
QProgressBar#headsetBar[level="low"]::chunk {{
    background-color: {DANGER};
    border-radius: 6px;
}}
QLabel#headsetPercent {{
    color: {TEXT};
    font-size: 22px;
    font-weight: 700;
}}
/* Pill de carga: estado visual vía la propiedad dinámica ``state``
   (charging/completado); el reposicionado lo hace DashboardTab. */
QLabel#headsetChargeBadge {{
    font-size: 11px;
    font-weight: 700;
    border: 1px solid {BORDER_LIGHT};
    border-radius: 8px;
    padding: 2px 8px;
    color: {TEXT_MUTED};
    background-color: {SURFACE_ALT};
}}
QLabel#headsetChargeBadge[state="charging"] {{
    color: {WARNING};
    background-color: {WARNING_BG};
    border: 1px solid {WARNING_BORDER};
}}
QLabel#headsetChargeBadge[state="completado"] {{
    color: {SUCCESS};
    background-color: {SUCCESS_BG};
    border: 1px solid {SUCCESS_BORDER};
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
    background-color: {SURFACE};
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
    background-color: {INFO_BG};
    color: #ffffff;
    border-left: 3px solid {ACCENT};
}}
QTableWidget#opencodeSessions::item:selected:!active {{
    background-color: {INFO_BG};
    color: #ffffff;
    border-left: 3px solid {BORDER_LIGHT};
}}
QTableWidget#opencodeSessions::item:selected:hover {{
    background-color: {INFO_BG};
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
    color: {TEXT};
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

/* ---------- Ajustes (navegación lateral + contenido) ---------- */
QFrame#settingsSidebar {{
    background-color: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: 10px;
}}
QLabel#settingsNavCaption {{
    color: {TEXT_FAINT};
    font-size: 11px;
    font-weight: 700;
    padding: 0 6px;
}}
QPushButton#settingsNavButton {{
    background-color: transparent;
    border: 1px solid transparent;
    border-left: 3px solid transparent;
    border-radius: 8px;
    color: {TEXT_MUTED};
    font-size: 13px;
    font-weight: 600;
    padding: 8px 10px;
    text-align: left;
}}
QPushButton#settingsNavButton:hover {{
    background-color: {SURFACE_HOVER};
    color: {TEXT};
}}
QPushButton#settingsNavButton:focus {{
    border: 1px solid {ACCENT};
    border-left: 3px solid {ACCENT};
    color: {TEXT};
}}
QPushButton#settingsNavButton[active="true"] {{
    background-color: {SURFACE_ALT};
    border-left: 3px solid {ACCENT};
    color: {TEXT};
}}
QStackedWidget#settingsContent {{
    background-color: transparent;
    border: none;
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
        bg, surface, _border, text, muted = (
            "#000000",
            "#141416",
            "#8e8e99",
            "#ffffff",
            "#d0d0d8",
        )
        base, button, highlight = "#000000", "#1c1c22", "#66b3ff"
    else:
        bg, surface, _border, text, muted = (
            BG,
            SURFACE,
            BORDER,
            TEXT,
            TEXT_MUTED,
        )
        base, button, highlight = SURFACE_ALT, SURFACE_ALT, ACCENT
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
    palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(TEXT_FAINT))
    palette.setColor(
        QPalette.ColorGroup.Disabled,
        QPalette.ColorRole.Text,
        QColor(TEXT_FAINT if theme == "dark" else muted),
    )
    palette.setColor(
        QPalette.ColorGroup.Disabled,
        QPalette.ColorRole.ButtonText,
        QColor(TEXT_FAINT if theme == "dark" else muted),
    )
    app.setPalette(palette)
    stylesheet = APP_QSS + WEATHER_QSS + DASH_QSS + VAULT_QSS + MUSIC_QSS
    if theme == "dark-high-contrast":
        stylesheet += HIGH_CONTRAST_QSS + WEATHER_HC_QSS + MUSIC_HC_QSS
    if density == "compact":
        stylesheet += COMPACT_QSS + WEATHER_COMPACT_QSS + MUSIC_COMPACT_QSS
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


# Tokens del reproductor (Fase 0 rediseño player). Aditivos: no alteran
# la base. Un único color de acento (ACCENT) para play/seek; todo lo
# demás en blanco/gris translúcido. Sin ámbar/rojo/morado/azul/cian.
# Excepción deliberada: PLAYER_NEXT (esmeralda, extremo del gradiente
# del icono de la app) solo tiñe el botón «siguiente episodio» para
# distinguirlo del resto de controles fantasma.
PLAYER_NEXT = "#34d399"
PLAYER_NEXT_HOVER = "#4ade80"
PLAYER_NEXT_BG = "rgba(52, 211, 153, 32)"
PLAYER_NEXT_BG_HOVER = "rgba(52, 211, 153, 52)"
PLAYER_NEXT_BORDER = "rgba(52, 211, 153, 120)"
PLAYER_NEXT_BORDER_HOVER = "rgba(74, 222, 128, 180)"
PLAYER_OSD_TOP = "rgba(0, 0, 0, 0)"
PLAYER_OSD_MID = "rgba(0, 0, 0, 110)"
PLAYER_OSD_BOTTOM = "rgba(0, 0, 0, 190)"
PLAYER_BAR_BG = "rgba(15, 15, 20, 0.75)"
PLAYER_ICON = "#ffffff"
PLAYER_ICON_MUTED = "#dbe2ef"
PLAYER_ICON_DISABLED = TEXT_FAINT
PLAYER_GHOST_BG = "rgba(255, 255, 255, 10)"
PLAYER_GHOST_BG_HOVER = "rgba(255, 255, 255, 22)"
PLAYER_GHOST_BG_PRESSED = "rgba(255, 255, 255, 32)"
PLAYER_GHOST_BORDER = "rgba(255, 255, 255, 22)"
PLAYER_GHOST_BORDER_HOVER = "rgba(255, 255, 255, 45)"
PLAYER_TRACK_BG = "rgba(255, 255, 255, 30)"
# Pista del seek: gris pizarra casi opaco. A propósito NO es blanco
# translúcido: así el brillo del vídeo de detrás no lo aclara y el
# gris oscuro se ve igual en escenas claras y oscuras.
PLAYER_TRACK_SEEK = "rgba(58, 64, 76, 235)"
PLAYER_TRACK_BG_SOFT = "rgba(255, 255, 255, 28)"
PLAYER_TRACK_REMAIN = "rgba(255, 255, 255, 85)"
PLAYER_PLAY_SIZE = 64
PLAYER_BTN_SIZE = 52
PLAYER_ICON_PX = 26
PLAYER_SEEK_H = 8
PLAYER_SEEK_H_HOVER = 11
PLAYER_SEEK_HANDLE = 14
PLAYER_SEEK_HANDLE_HOVER = 16
PLAYER_VOL_H = 4
PLAYER_VOL_HANDLE = 12
PLAYER_VOL_MIN_W = 90
PLAYER_VOL_MAX_W = 140


def player_icon_button_qss(*, size_px: int = 52, radius_px: int = 9) -> str:
    """QSS para botón del reproductor solo-icono (monocromo translúcido)."""
    return (
        "QPushButton {"
        f" color: {PLAYER_ICON}; background: {PLAYER_GHOST_BG};"
        f" border: 1px solid {PLAYER_GHOST_BORDER}; border-radius: {radius_px}px;"
        f" min-width: {size_px}px; max-width: {size_px}px;"
        f" min-height: {size_px}px; max-height: {size_px}px;"
        " padding: 0px; }"
        "QPushButton:hover {"
        f" background: {PLAYER_GHOST_BG_HOVER};"
        f" border-color: {PLAYER_GHOST_BORDER_HOVER}; }}"
        "QPushButton:pressed {"
        f" background: {PLAYER_GHOST_BG_PRESSED}; }}"
        "QPushButton:disabled {"
        f" color: {PLAYER_ICON_DISABLED}; background: transparent;"
        f" border-color: {PLAYER_GHOST_BORDER}; }}"
    )


def player_next_button_qss(*, size_px: int = 52, radius_px: int = 26) -> str:
    """Botón «siguiente episodio»: fantasma esmeralda (PLAYER_NEXT).

    El color del texto/QSS solo cubre el fallback textual: el glifo SVG
    se tiñe en esmeralda vía ``set_button_icon(color=PLAYER_NEXT)``.
    """
    return (
        "QPushButton {"
        f" color: {PLAYER_NEXT}; background: {PLAYER_NEXT_BG};"
        f" border: 1px solid {PLAYER_NEXT_BORDER}; border-radius: {radius_px}px;"
        f" min-width: {size_px}px; max-width: {size_px}px;"
        f" min-height: {size_px}px; max-height: {size_px}px;"
        " padding: 0px; }"
        "QPushButton:hover {"
        f" background: {PLAYER_NEXT_BG_HOVER};"
        f" border-color: {PLAYER_NEXT_BORDER_HOVER}; }}"
        "QPushButton:pressed {"
        f" background: {PLAYER_NEXT_BG_HOVER}; }}"
        "QPushButton:disabled {"
        f" color: {PLAYER_ICON_DISABLED}; background: transparent;"
        f" border-color: {PLAYER_GHOST_BORDER}; }}"
    )


def center_flash_qss(*, playing: bool, size_px: int = 104) -> str:
    """QSS del icono central play/pausa estilo YouTube.

    - ``playing=True`` (se acaba de dar a play): círculo en acento.
    - ``playing=False`` (pausa): círculo negro translúcido con borde.
    """
    radius = max(16, int(size_px) // 2)
    if playing:
        return (
            "QLabel {"
            f" color: #ffffff; background-color: {ACCENT};"
            " border: none;"
            f" border-radius: {radius}px; }}"
        )
    return (
        "QLabel {"
        " color: #ffffff; background: rgba(0, 0, 0, 140);"
        " border: 1px solid rgba(255, 255, 255, 80);"
        f" border-radius: {radius}px; }}"
    )


def player_play_button_qss(*, size_px: int = 64, playing: bool = False) -> str:
    """Play/pausa principal: círculo relleno con el acento, icono blanco.

    ``playing`` se conserva por compatibilidad pero ya no cambia el
    color: siempre acento (el estado se lee por icono play/pausa).
    """
    _ = playing
    radius = max(16, int(size_px) // 2)
    return (
        "QPushButton {"
        f" background-color: {ACCENT}; color: #ffffff;"
        f" border: none; border-radius: {radius}px;"
        f" min-width: {size_px}px; max-width: {size_px}px;"
        f" min-height: {size_px}px; max-height: {size_px}px;"
        " padding: 0px; font-weight: 800; }"
        "QPushButton:hover {"
        f" background-color: {ACCENT_HOVER}; }}"
        "QPushButton:pressed { background-color: rgba(0,0,0,45); }"
        "QPushButton:disabled {"
        f" background-color: {SURFACE}; color: {TEXT_FAINT};"
        f" border: 1px solid {BORDER}; }}"
    )


def player_solid_button_qss(*, height_px: int = 44, radius_px: int = 9) -> str:
    """Botón sólido secundario del reproductor (un único acento)."""
    return (
        "QPushButton {"
        f" background-color: {ACCENT}; color: #ffffff;"
        f" border: none; border-radius: {radius_px}px;"
        f" min-height: {height_px}px;"
        " padding: 9px 14px; font-size: 15px; font-weight: 700; }"
        "QPushButton:hover {"
        f" background-color: {ACCENT_HOVER}; color: #ffffff; }}"
        "QPushButton:pressed { background-color: rgba(0,0,0,40); }"
        "QPushButton:disabled {"
        f" background-color: {SURFACE}; color: {TEXT_FAINT};"
        f" border: 1px solid {BORDER}; }}"
    )


def player_slider_qss(
    *,
    track_h: int = 8,
    track_h_hover: int = 11,
    handle_px: int = 14,
    handle_hover_px: int = 18,
) -> str:
    """Seek estilo streaming: parte recorrida en acento, resto gris oscuro.

    Pista gris pizarra casi opaca (no la aclara el vídeo de detrás) que
    crece en hover; tirador blanco visible solo en hover o arrastre
    (propiedad dinámica ``hovering`` de ``ClickSeekSlider``, con
    ``:hover`` como respaldo para QSlider estándar). El tramo recorrido
    aclara al acento hover al pasar el ratón, como feedback.

    OJO: cada variante con pseudo-estado repite su ``background`` de
    forma explícita. Sin eso, al activarse ``:hover`` Qt resolvía el
    surco con el blanco por defecto del estilo y aparecía el
    "contenedor claro" alrededor de la barra.
    """
    margin = max(0, (handle_px - track_h) // 2)
    margin_hover = max(0, (handle_hover_px - track_h_hover) // 2)
    return (
        "QSlider { background: transparent; min-height: 28px; }"
        "QSlider:hover { background: transparent; }"
        "QSlider::groove:horizontal {"
        f" height: {track_h}px; border-radius: {max(2, track_h // 2)}px;"
        f" background: {PLAYER_TRACK_SEEK}; margin: 0px 0px; }}"
        "QSlider:hover::groove:horizontal {"
        f" height: {track_h_hover}px;"
        f" border-radius: {max(2, track_h_hover // 2)}px;"
        f" background: {PLAYER_TRACK_SEEK}; margin: 0px 0px; }}"
        "QSlider::sub-page:horizontal {"
        f" background: {ACCENT}; border-radius: {max(2, track_h // 2)}px; }}"
        "QSlider:hover::sub-page:horizontal {"
        f" background: {ACCENT_HOVER};"
        f" border-radius: {max(2, track_h_hover // 2)}px; }}"
        "QSlider::handle:horizontal {"
        " background: transparent; border: none;"
        f" border-radius: {handle_px // 2}px;"
        f" width: {handle_px}px; height: {handle_px}px;"
        f" margin: -{margin}px 0px; }}"
        'QSlider[hovering="true"]::handle:horizontal,'
        "QSlider:hover::handle:horizontal {"
        " background: #ffffff;"
        f" width: {handle_hover_px}px; height: {handle_hover_px}px;"
        f" border-radius: {handle_hover_px // 2}px;"
        f" margin: -{margin_hover}px 0px; }}"
        "QSlider::add-page:horizontal { background: transparent; }"
        "QSlider:hover::add-page:horizontal { background: transparent; }"
    )


def player_volume_slider_qss(*, track_h: int = 4, handle_px: int = 12) -> str:
    """Volumen compacto: pista fina blanca con handle pequeño."""
    margin = max(0, (handle_px - track_h) // 2)
    return (
        "QSlider { background: transparent; min-height: 20px; }"
        "QSlider::groove:horizontal {"
        f" height: {track_h}px; border-radius: {max(2, track_h // 2)}px;"
        f" background: {PLAYER_TRACK_BG_SOFT}; }}"
        "QSlider::sub-page:horizontal {"
        f" background: {PLAYER_TRACK_REMAIN};"
        f" border-radius: {max(2, track_h // 2)}px; }}"
        "QSlider::handle:horizontal {"
        " background: #ffffff; border: none;"
        f" border-radius: {handle_px // 2}px;"
        f" width: {handle_px}px; height: {handle_px}px;"
        f" margin: -{margin}px 0px; }}"
        "QSlider::handle:horizontal:hover { background: #ffffff; }"
    )


# Tokens del Home de Ocio. Aditivos: no alteran la base.
OCIO_BG = "#000000"
OCIO_SECTION_BG = "#111111"
HERO_HEIGHT = 260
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
    background-color: {OCIO_BG};
    border: 1px solid {BORDER};
    border-radius: 10px;
}}
QFrame#ocioStatusBar {{
    background-color: {OCIO_BG};
    border: none;
}}
QFrame#topBarSeparator {{
    background-color: {BORDER};
    border: none;
    max-width: 1px;
    min-width: 1px;
}}
QWidget#ocioHomeView {{
    background-color: {OCIO_BG};
}}
QScrollArea#ocioHomeScroll {{
    background-color: {OCIO_BG};
    border: none;
}}
QWidget#ocioHomeContainer {{
    background-color: {OCIO_BG};
}}
QWidget#ocioRowsContainer {{
    background-color: {OCIO_BG};
}}
QWidget#ocioGridPage {{
    background-color: {OCIO_BG};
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
QPushButton#topBarButton:focus {{
    color: {TEXT};
    border: 1px solid {ACCENT};
}}
QPushButton#topBarButton[active="true"] {{
    color: {TEXT};
    background-color: {SURFACE_ALT};
    border-bottom: 2px solid {ACCENT};
}}
QFrame#railWidget {{
    background-color: {OCIO_SECTION_BG};
    border: 1px solid {BORDER_LIGHT};
    border-radius: 14px;
}}
QScrollArea#railScroll {{
    background-color: transparent;
    border: none;
}}
QLabel#railTitle {{
    color: {TEXT};
    font-size: {RAIL_TITLE_SIZE}px;
    font-weight: 700;
}}
QLabel#railBadge {{
    color: {ACCENT};
    font-size: 11px;
    font-weight: 700;
    border: 1px solid {ACCENT};
    border-radius: 8px;
    padding: 2px 8px;
}}
QPushButton#railArrow {{
    background-color: {SURFACE_HOVER};
    border: 1px solid {ACCENT};
    border-radius: 8px;
    color: {TEXT};
    font-size: 12px;
    font-weight: 700;
    padding: 4px 10px;
}}
QPushButton#railArrow:hover {{
    background-color: {ACCENT};
    border-color: {ACCENT_HOVER};
    color: #08111c;
}}
QPushButton#railArrow:pressed {{
    background-color: {ACCENT_HOVER};
    border-color: {ACCENT_HOVER};
    color: #08111c;
}}
QPushButton#railArrow:focus {{
    border: 2px solid {ACCENT};
}}
QPushButton#railArrow:disabled {{
    background-color: {SURFACE_ALT};
    border: 1px solid {BORDER_LIGHT};
    color: {TEXT_FAINT};
}}
"""

# Estadísticas de Ocio. QSS scoped por objectName para no tocar el resto
# de la app; se aplica solo sobre StatsView.
OCIO_STATS_QSS = f"""
QWidget#ocioStatsView {{
    background-color: {OCIO_BG};
}}
QWidget#ocioStatsContainer {{
    background: transparent;
}}
QLabel#ocioStatsTitle {{
    color: {TEXT};
    font-size: 22px;
    font-weight: 700;
}}
QLabel#ocioStatsSubtitle {{
    color: {TEXT_MUTED};
    font-size: 12px;
}}
QFrame#ocioStatsCard {{
    background-color: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: 12px;
}}
QLabel#ocioStatsCaption {{
    color: {TEXT_MUTED};
    font-size: 11px;
    font-weight: 600;
}}
QLabel#ocioStatsValue {{
    color: {TEXT};
    font-size: 20px;
    font-weight: 700;
}}
QLabel#ocioStatsSub {{
    color: {TEXT_MUTED};
    font-size: 11px;
}}
QLabel#ocioStatsComparison {{
    color: {TEXT_MUTED};
    font-size: 11px;
    font-weight: 700;
}}
QLabel#ocioStatsComparison[trend="up"] {{
    color: {ACCENT};
}}
QLabel#ocioStatsComparison[trend="down"] {{
    color: {TEXT_MUTED};
}}
QLabel#ocioStatsComparison[trend="flat"] {{
    color: {TEXT_MUTED};
}}
QFrame#ocioStatsPanel {{
    background-color: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: 12px;
}}
QLabel#ocioStatsPanelTitle {{
    color: {TEXT};
    font-size: 14px;
    font-weight: 700;
}}
QLabel#ocioStatsNote {{
    color: {TEXT_MUTED};
    font-size: 11px;
}}
QLabel#ocioStatsAxis {{
    color: {TEXT_MUTED};
    font-size: 10px;
}}
QLabel#ocioStatsMetricKey {{
    color: {TEXT_MUTED};
    font-size: 11px;
}}
QLabel#ocioStatsMetricValue {{
    color: {TEXT};
    font-size: 15px;
    font-weight: 700;
}}
QLabel#ocioStatsRowTitle {{
    color: {TEXT};
    font-size: 13px;
    font-weight: 600;
}}
QLabel#ocioStatsRowMeta {{
    color: {TEXT_MUTED};
    font-size: 11px;
}}
QLabel#ocioStatsEmpty {{
    color: {TEXT_MUTED};
    font-size: 14px;
    font-weight: 600;
}}
QFrame#ocioStatsEmptyCard {{
    background-color: {SURFACE};
    border: 1px dashed {BORDER_LIGHT};
    border-radius: 12px;
}}
"""

# Historial de Ocio (rediseño). QSS scoped por objectName, mismo patrón
# que OCIO_STATS_QSS: se aplica solo sobre HistoryView.
OCIO_HISTORY_QSS = f"""
QWidget#ocioHistoryView {{
    background-color: {OCIO_BG};
}}
QLabel#ocioHistoryTitle {{
    color: {TEXT};
    font-size: 22px;
    font-weight: 700;
}}
QLabel#ocioHistorySubtitle {{
    color: {TEXT_MUTED};
    font-size: 12px;
}}
QLabel#ocioHistoryCount {{
    color: {TEXT_MUTED};
    font-size: 12px;
}}
QLabel#ocioHistoryDateHeading {{
    color: {TEXT_MUTED};
    font-size: 12px;
    font-weight: 700;
}}
QLineEdit#ocioHistorySearch {{
    background-color: {SURFACE_ALT};
    color: {TEXT};
    border: 1px solid {BORDER_LIGHT};
    border-radius: 8px;
    padding: 7px 9px;
}}
QLineEdit#ocioHistorySearch:focus {{
    border-color: {ACCENT};
}}
QFrame#ocioHistoryUndoBar {{
    background-color: {INFO_BG};
    border: 1px solid {INFO_BORDER};
    border-radius: 10px;
}}
QLabel#ocioHistoryUndoText {{
    color: {TEXT};
    font-size: 12px;
}}
QPushButton#ocioHistoryUndoButton {{
    background-color: {ACCENT};
    color: #08111c;
    border: none;
    border-radius: 6px;
    padding: 6px 12px;
    font-weight: 700;
}}
QFrame#ocioHistoryContinueCard {{
    background-color: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: 10px;
}}
QFrame#ocioHistoryContinueCard:hover {{
    border-color: {ACCENT};
}}
QLabel#ocioHistoryContinueTitle {{
    color: {TEXT};
    font-size: 13px;
    font-weight: 700;
}}
QLabel#ocioHistoryContinueSub {{
    color: {TEXT_MUTED};
    font-size: 11px;
}}
QLabel#ocioHistoryPageLabel {{
    color: {TEXT_MUTED};
    font-size: 12px;
}}
"""

# ---------- Música de Ocio: selectores acotados ----------
# Solo objectName de ui/music_page.py, ui/music_mini_player.py,
# ui/music_queue_panel.py y la carátula de audio de ui/player_widget.py.
# Se compone en apply_theme ANTES de las capas HC/compacta (como DASH_QSS)
# para que esas variantes prevalezcan a igual especificidad. Los botones
# reutilizan #primaryButton/#ghostButton/#segmentButton de APP_QSS.
MUSIC_QSS = f"""
QWidget#musicMiniPlayer {{
    background-color: {SURFACE};
    border-top: 1px solid {BORDER};
}}
QWidget#musicMiniPlayer QLabel {{
    color: {TEXT};
    background: transparent;
    border: none;
}}
QLabel#miniTitle {{
    font-size: 13px;
    font-weight: 700;
}}
QLabel#miniArtist {{
    color: {TEXT_MUTED};
    font-size: 12px;
}}
QLabel#musicStatus {{
    color: {TEXT_MUTED};
    font-size: 12px;
}}
QLabel#musicEq {{
    color: {ACCENT};
    font-size: 12px;
    font-weight: 700;
}}
QWidget#ocioMusicPage QListWidget#musicTrackList,
QWidget#ocioMusicPage QListWidget#musicAlbumList,
QListWidget#musicQueueList {{
    background: transparent;
    border: none;
    outline: none;
    font-size: 13px;
}}
QWidget#ocioMusicPage QListWidget#musicTrackList::item,
QWidget#ocioMusicPage QListWidget#musicAlbumList::item,
QListWidget#musicQueueList::item {{
    padding: 6px 8px;
    border-radius: 7px;
    color: {TEXT};
}}
QWidget#ocioMusicPage QListWidget#musicTrackList::item:hover,
QWidget#ocioMusicPage QListWidget#musicAlbumList::item:hover,
QListWidget#musicQueueList::item:hover {{
    background-color: {SURFACE_HOVER};
}}
QWidget#ocioMusicPage QListWidget#musicTrackList::item:selected,
QWidget#ocioMusicPage QListWidget#musicAlbumList::item:selected,
QListWidget#musicQueueList::item:selected {{
    background-color: {INFO_BG};
    color: {TEXT};
}}
QWidget#ocioMusicPage QPushButton:focus {{
    border: 1px solid {ACCENT};
}}
QLabel#musicPageTitle {{
    color: {TEXT};
    font-size: 15px;
    font-weight: 700;
}}
QLabel#musicStats,
QLabel#musicCrumb {{
    color: {TEXT_MUTED};
    font-size: 12px;
}}
QLabel#musicSectionLabel {{
    color: {TEXT_MUTED};
    font-size: 12px;
    font-weight: 700;
}}
QLabel#musicDetailTitle {{
    color: {TEXT};
    font-size: 22px;
    font-weight: 800;
}}
QLabel#musicDetailSub {{
    color: {TEXT_MUTED};
    font-size: 13px;
}}
QLabel#musicEmptyView {{
    color: {TEXT_MUTED};
    font-size: 13px;
}}
QLabel#musicQueueCount {{
    color: {TEXT};
    font-size: 14px;
    font-weight: 700;
}}
QLabel#musicQueueHint {{
    color: {TEXT_MUTED};
    font-size: 12px;
}}
QLabel#musicNowTitle {{
    color: {TEXT};
    font-size: 17px;
    font-weight: 800;
    background: transparent;
}}
QLabel#musicNowArtist {{
    color: {TEXT};
    font-size: 13px;
    background: transparent;
}}
QLabel#musicNowAlbum {{
    color: {TEXT_MUTED};
    font-size: 12px;
    background: transparent;
}}
QLabel#musicNowCover {{
    background: transparent;
}}
QPushButton#musicRepeatBtn[repeat_one="true"] {{
    background-color: {INFO_BG};
    border: 1px solid {ACCENT};
    color: {TEXT};
}}
QPushButton#musicAlbumArtistBtn {{
    background: transparent;
    border: none;
    padding: 0px;
    color: {TEXT_MUTED};
    font-size: 13px;
    text-align: left;
}}
QPushButton#musicAlbumArtistBtn:hover {{
    color: {TEXT};
    background: transparent;
}}
QFrame#musicAlbumHeader,
QFrame#musicTrackRow {{
    background-color: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: 10px;
}}
QLabel#musicDialogTitle {{
    color: {TEXT};
    font-size: 18px;
    font-weight: 800;
}}
QLabel#musicDialogSub,
QLabel#musicTrackSub {{
    color: {TEXT_MUTED};
    font-size: 12px;
}}
QLabel#musicDialogSection {{
    color: {TEXT_MUTED};
    font-size: 12px;
    font-weight: 700;
}}
QLabel#musicDialogEmpty {{
    color: {TEXT_MUTED};
    font-size: 13px;
}}
QLabel#musicTrackTitle {{
    color: {TEXT};
    font-size: 14px;
    font-weight: 700;
}}
QLabel#musicTrackNum {{
    color: {TEXT_MUTED};
    font-size: 16px;
    font-weight: 800;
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
QPushButton:focus {
    border: 2px solid #66b3ff;
    outline: 2px solid #66b3ff;
    outline-offset: 1px;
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
QTableWidget, QTableView {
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
QFrame#settingsSidebar {
    background-color: #0a0a0c;
    border: 1px solid #8e8e99;
}
QFrame#dashKpiCard {
    background-color: #0a0a0c;
    border: 1px solid #8e8e99;
}
QLabel#dashKpiDetail {
    color: #d0d0d8;
}
QLabel#settingsNavCaption {
    color: #d0d0d8;
}
QPushButton#settingsNavButton {
    color: #d0d0d8;
    border-left: 3px solid transparent;
}
QPushButton#settingsNavButton:hover {
    background-color: #1c1c22;
    color: #ffffff;
}
QPushButton#settingsNavButton:focus {
    border: 1px solid #66b3ff;
    border-left: 3px solid #66b3ff;
    color: #ffffff;
}
QPushButton#settingsNavButton[active="true"] {
    background-color: #1c1c22;
    border-left: 3px solid #66b3ff;
    color: #ffffff;
}
QFrame#vaultLockedCard, QFrame#vaultBackupStrip {
    background-color: #0a0a0c;
    border-color: #8e8e99;
}
QLabel#vaultStatePill, QLabel#vaultAutolockChip {
    color: #ffffff;
    border-color: #8e8e99;
}
QLabel#vaultStatePill[state="open"] {
    color: #ffffff;
    background-color: #1c1c22;
    border-color: #66b3ff;
}
QLabel#vaultStatus[state="ok"] { color: #ffffff; }
QLabel#vaultStatus[state="warn"] { color: #ffd479; }
QLabel#vaultStatus[state="error"] { color: #ff9d97; }
QLabel#vaultStatus[state="neutral"] { color: #d0d0d8; }
QLabel#vaultBanner {
    background-color: #141416;
    color: #ffd479;
    border-color: #ffd479;
}
QLabel#vaultDialogError { color: #ff9d97; }
QLabel#vaultStrength { color: #d0d0d8; }
QLabel#vaultStrength[state="weak"] { color: #ff9d97; }
QLabel#vaultStrength[state="fair"] { color: #ffd479; }
QLabel#vaultStrength[state="strong"] { color: #ffffff; }
QTableWidget#vaultTable::item:selected {
    background-color: #2d4a6b;
    border-left: 3px solid #66b3ff;
}
QPushButton#vaultRowButton { color: #d0d0d8; }
QPushButton#vaultRowButton:hover { color: #ffffff; border-color: #8e8e99; }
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
QTableWidget::item, QTableView::item {
    padding: 3px 6px;
}
QTableWidget#taskTable::item, QTableWidget#opencodeTable::item,
QTableWidget#opencodeSessions::item, QTableWidget#vaultTable::item {
    padding: 4px 7px;
}
QLabel#settingsNavCaption {
    font-size: 10px;
}
QLabel#dashKpiValue {
    font-size: 19px;
}
QLabel#dashKpiDetail {
    font-size: 10px;
}
QPushButton#settingsNavButton {
    font-size: 12px;
    padding: 6px 9px;
}
"""

# ---------- Dashboard rediseñado: KPI + tarjetas compactas ----------
# Bloque acotado por objectName (mismo patrón que Actividad/Ocio):
# solo lo consumen ui/dashboard_tab.py, ui/widgets.KpiCard,
# ui/drives_widget.py y ui/weather_widget.py (compact). No altera la
# base ni el resto de pestañas.
DASH_QSS = f"""
QFrame#dashKpiCard {{
    background-color: {SURFACE};
    border: 1px solid {BORDER};
    border-left: 3px solid {ACCENT};
    border-radius: 12px;
}}
QFrame#dashKpiCard[level="warn"] {{ border-left-color: {WARNING}; }}
QFrame#dashKpiCard[level="crit"] {{ border-left-color: {DANGER}; }}
QFrame#dashKpiCard[emphasis="primary"] {{
    background-color: #0F1217;
}}
QFrame#dashKpiCard[emphasis="primary"] QLabel#dashKpiValue {{
    font-size: 26px;
}}
QFrame#dashKpiCard[emphasis="hero"] {{
    background-color: #111720;
}}
QFrame#dashKpiCard[emphasis="hero"] QLabel#dashKpiValue {{
    font-size: 28px;
}}
QFrame#dashKpiCard[emphasis="compact"] QLabel#dashKpiValue {{
    font-size: 20px;
}}
QFrame#dashKpiCard[emphasis="compact"] QLabel#dashKpiDetail {{
    font-size: 10px;
}}
QFrame#dashKpiCard[emphasis="compact"] QProgressBar#dashKpiBar {{
    min-height: 8px;
    max-height: 8px;
}}
QLabel#dashKpiTitle {{
    color: {TEXT};
    font-size: 12px;
    font-weight: 700;
    letter-spacing: 1px;
}}
QLabel#dashKpiValue {{
    color: {TEXT};
    font-size: 23px;
    font-weight: 800;
}}
QFrame#dashKpiCard[level="warn"] QLabel#dashKpiValue {{ color: {WARNING}; }}
QFrame#dashKpiCard[level="crit"] QLabel#dashKpiValue {{ color: {DANGER}; }}
QLabel#dashKpiState {{
    font-size: 11px;
    font-weight: 700;
    border-radius: 8px;
    padding: 2px 8px;
    color: {TEXT_MUTED};
    background-color: {SURFACE_ALT};
    border: 1px solid {BORDER_LIGHT};
}}
QFrame#dashKpiCard[level="warn"] QLabel#dashKpiState {{
    color: {WARNING};
    background-color: {WARNING_BG};
    border: 1px solid {WARNING_BORDER};
}}
QFrame#dashKpiCard[level="crit"] QLabel#dashKpiState {{
    color: #ff8a80;
    background-color: {DANGER_BG};
    border: 1px solid {DANGER_BORDER};
}}
QLabel#dashKpiDetail {{
    color: {TEXT_MUTED};
    font-size: 11px;
}}
QProgressBar#dashKpiBar {{
    background-color: {SURFACE_ALT};
    border: 1px solid {BORDER};
    border-radius: 6px;
    text-align: center;
}}
QProgressBar#dashKpiBar::chunk {{
    background-color: {ACCENT};
    border-radius: 5px;
}}
QProgressBar#dashKpiBar[level="warn"]::chunk {{ background-color: {WARNING}; }}
QProgressBar#dashKpiBar[level="crit"]::chunk {{ background-color: {DANGER}; }}
QProgressBar#dashLevelBar {{
    background-color: {SURFACE_ALT};
    border: 1px solid {BORDER};
    border-radius: 4px;
    min-height: 8px;
    max-height: 8px;
    text-align: center;
}}
QProgressBar#dashLevelBar::chunk {{
    background-color: {ACCENT};
    border-radius: 3px;
}}
QProgressBar#driveBar[level="warn"]::chunk {{ background-color: {WARNING}; }}
QProgressBar#driveBar[level="crit"]::chunk {{ background-color: {DANGER}; }}
QLabel#netRate {{
    color: {TEXT};
    font-size: 14px;
    font-weight: 700;
}}
QLabel#headsetTitle {{
    color: {TEXT};
    font-size: 14px;
    font-weight: 700;
}}
QLabel#dashEmptyLabel {{
    color: {TEXT_FAINT};
    font-size: 14px;
    padding: 18px;
}}
QLabel#muted[state="error"] {{ color: {DANGER}; }}
QPushButton#dockerActionButton {{
    background-color: {SURFACE_ALT};
    color: {TEXT};
    border: 1px solid {BORDER_LIGHT};
    border-radius: 7px;
    padding: 4px 7px;
    min-height: 26px;
    font-size: 11px;
    font-weight: 600;
}}
QPushButton#dockerActionButton:hover {{
    background-color: {SURFACE_HOVER};
    border-color: {BORDER_LIGHT};
}}
QPushButton#dockerActionButton:disabled {{
    background-color: {SURFACE};
    color: {TEXT_FAINT};
    border-color: {BORDER};
}}
QTableWidget:focus, QTableView#dashProcessTable:focus, QTableView#processTable:focus {{
    border: 1px solid {ACCENT};
}}
QTableView#dashProcessTable::item, QTableView#processTable::item {{ padding: 4px 8px; }}
QLineEdit#processFilter {{ padding: 4px 8px; }}
QPushButton#pauseButton[paused="true"] {{
    background-color: {WARNING_BG};
    color: {WARNING};
    border-color: {WARNING_BORDER};
}}
QLabel#liveDot {{ font-size: 10px; }}
QLabel#liveDot[state="live"] {{ color: {SUCCESS}; }}
QLabel#liveDot[state="paused"] {{ color: {WARNING}; }}
QLabel#liveDot[state="error"] {{ color: {DANGER}; }}
QLabel#netDownDot {{ color: {ACCENT}; font-size: 10px; }}
QLabel#netUpDot {{ color: {SUCCESS}; font-size: 10px; }}
QTableWidget#drivesTable::item:hover {{ background-color: {SURFACE_HOVER}; }}
/* Tira meteorológica compacta del Dashboard: fondo oscuro y acentos
   discretos por condición, para dar contexto sin competir con los KPI. */
QGroupBox#weatherCard[compact="true"] {{
    margin-top: 10px;
    padding: 6px 10px 8px 10px;
    border-radius: 10px;
}}
QGroupBox#weatherCard[compact="true"] QLabel#weatherTemp {{
    color: {TEXT}; font-size: 14pt;
}}
QGroupBox#weatherCard[compact="true"] QLabel#weatherIcon {{
    color: {TEXT}; font-size: 16pt;
}}
QGroupBox#weatherCard[compact="true"] QLabel#weatherDesc {{
    color: {TEXT}; font-size: 10pt;
}}
QGroupBox#weatherCard[compact="true"] QLabel#weatherPlace,
QGroupBox#weatherCard[compact="true"] QLabel#weatherDetail,
QGroupBox#weatherCard[compact="true"] QLabel#weatherStatus {{
    color: {TEXT_MUTED}; font-size: 11px;
}}
QGroupBox#weatherCard[compact="true"][condition="sunny"] {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #211a10, stop:1 #14120f);
    border: 1px solid #574126;
    border-left: 3px solid #c98f2e;
}}
QGroupBox#weatherCard[compact="true"][condition="partly"] {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #151c25, stop:1 #111317);
    border: 1px solid #34485e;
    border-left: 3px solid #7fa8d0;
}}
QGroupBox#weatherCard[compact="true"][condition="cloudy"] {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #191d23, stop:1 #111317);
    border: 1px solid #343b46;
    border-left: 3px solid #8494a8;
}}
QGroupBox#weatherCard[compact="true"][condition="rain"] {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #101b28, stop:1 #101417);
    border: 1px solid #29445b;
    border-left: 3px solid #438fc5;
}}
QGroupBox#weatherCard[compact="true"][condition="drizzle"] {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #111e22, stop:1 #111516);
    border: 1px solid #31534f;
    border-left: 3px solid #4f9d90;
}}
QGroupBox#weatherCard[compact="true"][condition="storm"] {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #191722, stop:1 #121318);
    border: 1px solid #443a55;
    border-left: 3px solid #8d78ba;
}}
QGroupBox#weatherCard[compact="true"][condition="snow"] {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #171d25, stop:1 #111317);
    border: 1px solid #394b5e;
    border-left: 3px solid #a9c5e0;
}}
QGroupBox#weatherCard[compact="true"][condition="fog"] {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #1b1d20, stop:1 #121416);
    border: 1px solid #444a50;
    border-left: 3px solid #9aa4ae;
}}
QGroupBox#weatherCard[compact="true"][condition="wind"] {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #121d26, stop:1 #111516);
    border: 1px solid #31504d;
    border-left: 3px solid #58a69a;
}}
QGroupBox#headsetPanel {{
    background-color: {SURFACE};
    border-color: {BORDER};
}}
"""

# ---------- Tarjeta meteorológica dinámica (solo Dashboard) ----------
# Cada selector apunta a objectName usados ÚNICAMENTE por
# ui/weather_widget.py. La tarjeta fija la propiedad dinámica
# ``condition`` (sunny/partly/cloudy/fog/drizzle/rain/snow/storm/wind/
# unknown + neutros disabled/empty/idle) y estos selectores pintan el
# degradado y los colores de texto correspondientes.
# Base (tamaños y geometría; sin ``condition`` para que COMPACT_QSS
# pueda prevalecer por orden con igual especificidad).
WEATHER_QSS = (
    """
QGroupBox#weatherCard {"""
    + f"""
    border: 1px solid {BORDER};
"""
    + """    border-radius: 14px;
    margin-top: 12px;
    padding: 10px 12px 12px 12px;
    font-size: 12px;
    font-weight: 600;
}
QGroupBox#weatherCard::title {
    subcontrol-origin: margin;
    left: 12px;
    padding: 0 5px;
}
QLabel#weatherTemp {
    font-size: 32pt;
    font-weight: 700;
}
QLabel#weatherIcon {
    font-size: 48pt;
}
QLabel#weatherDesc {
    font-size: 14pt;
    font-weight: 600;
}
QLabel#weatherPlace {
    font-size: 12px;
    font-weight: 600;
}
QLabel#weatherDetail {
    font-size: 12px;
}
QLabel#weatherStatus {
    font-size: 12px;
}
QFrame#weatherSeparator {
    border: none;
    min-height: 1px;
    max-height: 1px;
    background-color: rgba(255, 255, 255, 90);
}
QGroupBox#weatherCard[condition="sunny"] {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #f7b733, stop:0.55 #f08a1d, stop:1 #e0530f);
    border: 1px solid #a34a08;
}
QGroupBox#weatherCard[condition="partly"] {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #6db9f2, stop:0.55 #a8d4f5, stop:1 #ffe3a3);
    border: 1px solid #4a7ba6;
}
QGroupBox#weatherCard[condition="cloudy"] {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #5b6b82, stop:1 #93a3bb);
    border: 1px solid #434f63;
}
QGroupBox#weatherCard[condition="rain"] {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #14315e, stop:1 #1f7d99);
    border: 1px solid #0e2547;
}
QGroupBox#weatherCard[condition="drizzle"] {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #2f6390, stop:1 #4fb3a9);
    border: 1px solid #234c6e;
}
QGroupBox#weatherCard[condition="storm"] {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #10164a, stop:1 #5b2a86);
    border: 1px solid #9d7bea;
}
QGroupBox#weatherCard[condition="snow"] {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #9fc3e8, stop:1 #f2f8ff);
    border: 1px solid #6e93b8;
}
QGroupBox#weatherCard[condition="fog"] {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #8b949d, stop:1 #ccd4dc);
    border: 1px solid #6b747d;
}
QGroupBox#weatherCard[condition="wind"] {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #2563a8, stop:1 #43c6b8);
    border: 1px solid #1a4a80;
}
QGroupBox#weatherCard[condition="disabled"],
QGroupBox#weatherCard[condition="empty"],
QGroupBox#weatherCard[condition="idle"],
QGroupBox#weatherCard[condition="unknown"] {"""
    + f"""
    background-color: {BG};
    border: 1px solid {BORDER};
"""
    + """}
QLabel#weatherTemp[condition="sunny"],
QLabel#weatherDesc[condition="sunny"],
QLabel#weatherIcon[condition="sunny"],
QLabel#weatherPlace[condition="sunny"],
QLabel#weatherDetail[condition="sunny"],
QLabel#weatherStatus[condition="sunny"],
QLabel#weatherTemp[condition="partly"],
QLabel#weatherDesc[condition="partly"],
QLabel#weatherIcon[condition="partly"],
QLabel#weatherPlace[condition="partly"],
QLabel#weatherDetail[condition="partly"],
QLabel#weatherStatus[condition="partly"],
QLabel#weatherTemp[condition="snow"],
QLabel#weatherDesc[condition="snow"],
QLabel#weatherIcon[condition="snow"],
QLabel#weatherPlace[condition="snow"],
QLabel#weatherDetail[condition="snow"],
QLabel#weatherStatus[condition="snow"],
QLabel#weatherTemp[condition="fog"],
QLabel#weatherDesc[condition="fog"],
QLabel#weatherIcon[condition="fog"],
QLabel#weatherPlace[condition="fog"],
QLabel#weatherDetail[condition="fog"],
QLabel#weatherStatus[condition="fog"] {
    color: #16222e;
}
QLabel#weatherTemp[condition="cloudy"],
QLabel#weatherDesc[condition="cloudy"],
QLabel#weatherIcon[condition="cloudy"],
QLabel#weatherPlace[condition="cloudy"],
QLabel#weatherDetail[condition="cloudy"],
QLabel#weatherStatus[condition="cloudy"],
QLabel#weatherTemp[condition="rain"],
QLabel#weatherDesc[condition="rain"],
QLabel#weatherIcon[condition="rain"],
QLabel#weatherPlace[condition="rain"],
QLabel#weatherDetail[condition="rain"],
QLabel#weatherStatus[condition="rain"],
QLabel#weatherTemp[condition="drizzle"],
QLabel#weatherDesc[condition="drizzle"],
QLabel#weatherIcon[condition="drizzle"],
QLabel#weatherPlace[condition="drizzle"],
QLabel#weatherDetail[condition="drizzle"],
QLabel#weatherStatus[condition="drizzle"],
QLabel#weatherTemp[condition="storm"],
QLabel#weatherDesc[condition="storm"],
QLabel#weatherIcon[condition="storm"],
QLabel#weatherPlace[condition="storm"],
QLabel#weatherDetail[condition="storm"],
QLabel#weatherStatus[condition="storm"],
QLabel#weatherTemp[condition="wind"],
QLabel#weatherDesc[condition="wind"],
QLabel#weatherIcon[condition="wind"],
QLabel#weatherPlace[condition="wind"],
QLabel#weatherDetail[condition="wind"],
QLabel#weatherStatus[condition="wind"] {
    color: #ffffff;
}
QLabel#weatherTemp[condition="disabled"],
QLabel#weatherDesc[condition="disabled"],
QLabel#weatherIcon[condition="disabled"],
QLabel#weatherPlace[condition="disabled"],
QLabel#weatherDetail[condition="disabled"],
QLabel#weatherStatus[condition="disabled"],
QLabel#weatherTemp[condition="empty"],
QLabel#weatherDesc[condition="empty"],
QLabel#weatherIcon[condition="empty"],
QLabel#weatherPlace[condition="empty"],
QLabel#weatherDetail[condition="empty"],
QLabel#weatherStatus[condition="empty"],
QLabel#weatherTemp[condition="idle"],
QLabel#weatherDesc[condition="idle"],
QLabel#weatherIcon[condition="idle"],
QLabel#weatherPlace[condition="idle"],
QLabel#weatherDetail[condition="idle"],
QLabel#weatherStatus[condition="idle"],
QLabel#weatherTemp[condition="unknown"],
QLabel#weatherDesc[condition="unknown"],
QLabel#weatherIcon[condition="unknown"],
QLabel#weatherPlace[condition="unknown"],
QLabel#weatherDetail[condition="unknown"],
QLabel#weatherStatus[condition="unknown"] {"""
    + f"""
    color: {TEXT};
"""
    + """}
QFrame#weatherSeparator[condition="sunny"],
QFrame#weatherSeparator[condition="partly"],
QFrame#weatherSeparator[condition="snow"],
QFrame#weatherSeparator[condition="fog"] {
    background-color: rgba(0, 0, 0, 70);
}
"""
)

# Alto contraste: prevalece sobre los degradados meteorológicos.
# Fondos oscuros planos + texto blanco + bordes visibles garantizan
# lectura en todas las condiciones.
WEATHER_HC_QSS = """
QGroupBox#weatherCard {
    background: #101014;
    border: 1px solid #8e8e99;
}
QGroupBox#weatherCard QLabel#weatherTemp,
QGroupBox#weatherCard QLabel#weatherDesc,
QGroupBox#weatherCard QLabel#weatherIcon,
QGroupBox#weatherCard QLabel#weatherPlace,
QGroupBox#weatherCard QLabel#weatherDetail,
QGroupBox#weatherCard QLabel#weatherStatus {
    color: #ffffff;
}
QGroupBox#weatherCard QFrame#weatherSeparator {
    background-color: #8e8e99;
}
"""

# ---------- Bóveda rediseñada: componentes scoped por objectName ----------
# Solo los consumen ui/vault_tab.py y ui/vault_dialogs.py (prefijo
# ``vault``). No altera la base ni el resto de pestañas; las capas de
# alto contraste/compacto de arriba siguen aplicando por orden.
VAULT_QSS = f"""
QFrame#vaultLockedCard {{
    background-color: {SURFACE};
    border: 1px solid {BORDER_LIGHT};
    border-radius: 14px;
}}
QLabel#vaultStatePill {{
    font-size: 11px;
    font-weight: 700;
    border-radius: 8px;
    padding: 2px 8px;
    color: {TEXT_MUTED};
    background-color: {SURFACE_ALT};
    border: 1px solid {BORDER_LIGHT};
}}
QLabel#vaultStatePill[state="open"] {{
    color: {SUCCESS};
    background-color: {SUCCESS_BG};
    border: 1px solid {SUCCESS_BORDER};
}}
QLabel#vaultStatePill[state="closed"] {{
    color: {TEXT_MUTED};
    background-color: {SURFACE_ALT};
    border: 1px solid {BORDER_LIGHT};
}}
QLabel#vaultAutolockChip {{
    font-size: 11px;
    font-weight: 600;
    border-radius: 8px;
    padding: 2px 8px;
    color: {TEXT_MUTED};
    background-color: transparent;
    border: 1px solid {BORDER};
}}
QLabel#vaultStatus {{
    color: {TEXT_MUTED};
    font-size: 12px;
}}
QLabel#vaultStatus[state="ok"] {{ color: {SUCCESS}; }}
QLabel#vaultStatus[state="warn"] {{ color: {WARNING}; }}
QLabel#vaultStatus[state="error"] {{ color: #ff7a72; }}
QLabel#vaultStatus[state="neutral"] {{ color: {TEXT_MUTED}; }}
QLabel#vaultBanner {{
    background-color: {WARNING_BG};
    color: #ffd479;
    font-size: 12px;
    padding: 8px 10px;
    border: 1px solid {WARNING_BORDER};
    border-radius: 8px;
}}
QLabel#vaultDialogError {{
    color: {DANGER};
    font-size: 12px;
}}
QLabel#vaultStrength {{
    color: {TEXT_MUTED};
    font-size: 12px;
}}
QLabel#vaultStrength[state="weak"] {{ color: {DANGER}; }}
QLabel#vaultStrength[state="fair"] {{ color: {WARNING}; }}
QLabel#vaultStrength[state="strong"] {{ color: {SUCCESS}; }}
QProgressBar#vaultStrengthBar {{
    background-color: {SURFACE_ALT};
    border: 1px solid {BORDER};
    border-radius: 4px;
    min-height: 6px;
    max-height: 6px;
    text-align: center;
}}
QProgressBar#vaultStrengthBar::chunk {{ background-color: {BORDER_LIGHT}; border-radius: 3px; }}
QProgressBar#vaultStrengthBar[strength="weak"]::chunk {{ background-color: {DANGER}; }}
QProgressBar#vaultStrengthBar[strength="fair"]::chunk {{ background-color: {WARNING}; }}
QProgressBar#vaultStrengthBar[strength="strong"]::chunk {{ background-color: {SUCCESS}; }}
QTableWidget#vaultTable {{
    alternate-background-color: {SURFACE};
}}
QTableWidget#vaultTable::item {{
    padding: 7px 10px;
    border: none;
}}
QTableWidget#vaultTable::item:hover {{
    background-color: {ROW_HOVER};
}}
QTableWidget#vaultTable::item:selected {{
    background-color: {INFO_BG};
    color: #ffffff;
    border-left: 3px solid {ACCENT};
}}
QTableWidget#vaultTable::item:selected:!active {{
    background-color: {INFO_BG};
    color: #ffffff;
    border-left: 3px solid {BORDER_LIGHT};
}}
QTableWidget#vaultTable::item:selected:hover {{
    background-color: {INFO_BG};
}}
QPushButton#vaultRowButton {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 6px;
    padding: 0px;
    color: {TEXT_MUTED};
}}
QPushButton#vaultRowButton:hover {{
    background-color: {SURFACE_HOVER};
    color: {TEXT};
    border: 1px solid {BORDER_LIGHT};
}}
QPushButton#vaultRowButton:pressed {{
    background-color: {SURFACE_ALT};
}}
QFrame#vaultBackupStrip {{
    background-color: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: 10px;
}}
QLabel#vaultBackupTitle {{
    color: {TEXT};
    font-size: 12px;
    font-weight: 700;
}}
"""

# Densidad compacta: reduce tamaños y relleno sin perder jerarquía.
WEATHER_COMPACT_QSS = """
QGroupBox#weatherCard {
    padding: 6px 8px 8px 8px;
    border-radius: 12px;
}
QLabel#weatherTemp {
    font-size: 26pt;
}
QLabel#weatherIcon {
    font-size: 40pt;
}
QLabel#weatherDesc {
    font-size: 12pt;
}
"""

# Música de Ocio bajo apariencia: alto contraste refuerza selección/bordes;
# densidad compacta solo recorta rellenos, sin bajar de 12px los metadatos.
MUSIC_HC_QSS = """
QWidget#ocioMusicPage QListWidget#musicTrackList::item:selected,
QWidget#ocioMusicPage QListWidget#musicAlbumList::item:selected,
QListWidget#musicQueueList::item:selected {
    background-color: #66b3ff;
    color: #000000;
}
QLabel#musicStatus,
QLabel#miniArtist,
QLabel#musicStats,
QLabel#musicCrumb,
QLabel#musicSectionLabel,
QLabel#musicDetailSub,
QLabel#musicEmptyView,
QLabel#musicQueueHint,
QLabel#musicNowAlbum {
    color: #d0d0d8;
}
QLabel#musicNowTitle,
QLabel#musicDetailTitle,
QLabel#musicPageTitle,
QLabel#miniTitle {
    color: #ffffff;
}
QPushButton#musicRepeatBtn[repeat_one="true"] {
    border: 1px solid #66b3ff;
    color: #ffffff;
}
"""

MUSIC_COMPACT_QSS = """
QWidget#ocioMusicPage QListWidget#musicTrackList::item,
QWidget#ocioMusicPage QListWidget#musicAlbumList::item,
QListWidget#musicQueueList::item {
    padding: 4px 8px;
}
QLabel#musicDetailTitle {
    font-size: 19px;
}
QLabel#musicNowTitle {
    font-size: 15px;
}
"""
