"""Thèmes clair / sombre : couleurs, feuille de style Qt et palette."""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtGui import QColor, QPalette


@dataclass(frozen=True)
class Theme:
    name: str
    bg: str            # fond des fenêtres et des graphiques
    panel: str         # cartes, tableaux, champs
    side: str          # barre latérale
    header: str        # en-têtes de tableaux
    border: str
    border_btn: str
    grid: str
    table_grid: str
    ink: str
    ink2: str
    ink3: str
    disabled: str
    hover: str
    sel: str           # sélection
    primary: str
    primary_hover: str
    good: str
    bad: str
    series: tuple
    good_strong: str = "#12c24f"     # vert vif (accélération forte)
    bad_strong: str = "#f01e2c"      # rouge vif (décélération forte)
    neutral: str = "#b7791f"         # jaune/ambre (tendance stable)


LIGHT = Theme(
    name="clair", bg="#fcfcfb", panel="#ffffff", side="#f3f2ee", header="#f7f6f3", border="#e6e5e1",
    border_btn="#d6d5d0", grid="#e6e5e1", table_grid="#f0efeb", ink="#0b0b0b", ink2="#52514e", ink3="#8a8985",
    disabled="#a3a29d", hover="#f3f2ee", sel="#dfe9f8", primary="#2a78d6", primary_hover="#2368bd",
    good="#0a7a3b", bad="#c4372f",
    series=("#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6", "#e34948"),
    good_strong="#00b341", bad_strong="#ee1c2a", neutral="#a86f00",
)

DARK = Theme(
    name="sombre", bg="#1a1a19", panel="#242423", side="#141413", header="#2a2a29", border="#353533",
    border_btn="#464644", grid="#343432", table_grid="#2c2c2a", ink="#f0efec", ink2="#c3c2b7", ink3="#8d8c86",
    disabled="#6f6e69", hover="#2e2e2c", sel="#27415f", primary="#2a78d6", primary_hover="#3987e5",
    good="#4cc38a", bad="#f2766b",
    series=("#3987e5", "#d95926", "#199e70", "#c98500", "#d55181", "#008300", "#9085e9", "#e66767"),
    good_strong="#2bff8f", bad_strong="#ff3b30", neutral="#f0c040",
)

T: Theme = LIGHT          # thème courant (toujours lu via theme.T)

_TEMPLATE = """
QWidget { font-size: 10pt; color: @ink@; }
QMainWindow, QDialog { background: @bg@; }
QMenuBar, QMenu { background: @bg@; color: @ink@; }
QMenu::item:selected, QMenuBar::item:selected { background: @sel@; }
QToolTip { background: @panel@; color: @ink@; border: 1px solid @border@; }
#sidebar { background: @side@; border-right: 1px solid @border@; }
#sidebar QListWidget { background: transparent; border: none; outline: 0; }
#sidebar QListWidget::item { padding: 9px 12px; border-radius: 6px; margin: 1px 6px; }
#sidebar QListWidget::item:selected { background: @sel@; color: @ink@; }
#brand { font-size: 13pt; font-weight: 600; padding: 14px 16px 6px 16px; }
#kpi { background: @panel@; border: 1px solid @border@; border-radius: 10px; }
#kpiTitle { color: @ink2@; font-size: 9pt; }
#kpiValue { font-size: 16pt; font-weight: 600; }
#kpiSub { font-size: 9pt; color: @ink2@; }
#hint { color: @ink2@; font-size: 9pt; }
#title { font-size: 17pt; font-weight: 600; }
QPushButton { background: @panel@; border: 1px solid @border_btn@; border-radius: 6px; padding: 6px 12px; }
QPushButton:hover { background: @hover@; }
QPushButton:disabled { color: @disabled@; }
QCheckBox { spacing: 8px; }
QCheckBox::indicator { width: 16px; height: 16px; border: 1px solid @ink2@; border-radius: 4px; background: @panel@; }
QCheckBox::indicator:hover { border-color: @primary@; }
QCheckBox::indicator:checked { background: @primary@; border-color: @primary@; image: url("@checkicon@"); }
QCheckBox::indicator:disabled { border-color: @disabled@; }
QPushButton#primary { background: @primary@; color: white; border: 1px solid @primary@; font-weight: 600; }
QPushButton#primary:hover { background: @primary_hover@; }
QPushButton#range { padding: 3px 10px; border-radius: 12px; }
QPushButton#range:checked { background: @sel@; border-color: @primary@; }
QLineEdit, QComboBox, QDateEdit, QListWidget { background: @panel@; border: 1px solid @border_btn@; border-radius: 5px; padding: 3px 6px; }
QDateEdit QLineEdit { border: none; padding: 0; background: transparent; }
QComboBox QAbstractItemView { background: @panel@; color: @ink@; selection-background-color: @sel@; selection-color: @ink@; }
QTableWidget { background: @panel@; border: 1px solid @border@; gridline-color: @table_grid@; selection-background-color: @sel@; selection-color: @ink@; }
QTableWidget::item { padding: 0 6px; }
QHeaderView::section { background: @header@; border: none; border-bottom: 1px solid @border@; padding: 6px; color: @ink2@; font-weight: 600; }
QTableCornerButton::section { background: @header@; border: none; }
QTabWidget::pane { border: none; }
QTabBar::tab { padding: 8px 16px; color: @ink2@; border-bottom: 3px solid transparent; border-top-left-radius: 6px; border-top-right-radius: 6px; }
QTabBar::tab:hover { background: @panel@; }
QTabBar::tab:selected { color: @ink@; font-weight: bold; background: @panel@; border-bottom: 3px solid @primary@; }
QStatusBar { color: @ink2@; }
QScrollBar:vertical { background: @bg@; width: 12px; margin: 0; }
QScrollBar::handle:vertical { background: @border_btn@; border-radius: 5px; min-height: 24px; }
QScrollBar:horizontal { background: @bg@; height: 12px; margin: 0; }
QScrollBar::handle:horizontal { background: @border_btn@; border-radius: 5px; min-width: 24px; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
"""


def _check_icon() -> str:
    """Coche blanche (PNG) dessinée au premier lancement dans le dossier temporaire ; renvoie son chemin."""
    import os
    import tempfile

    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QPainter, QPen, QPixmap

    path = os.path.join(tempfile.gettempdir(), "suivibourse_check.png")
    if not os.path.exists(path):
        pm = QPixmap(32, 32)
        pm.fill(Qt.transparent)
        painter = QPainter(pm)
        painter.setRenderHint(QPainter.Antialiasing)
        pen = QPen(QColor("white"), 3.6)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        painter.setPen(pen)
        painter.drawPolyline([QPointF(8, 17), QPointF(14, 23), QPointF(24, 10)])
        painter.end()
        pm.save(path, "PNG")
    return path.replace("\\", "/")


def stylesheet(t: Theme) -> str:
    s = _TEMPLATE.replace("@checkicon@", _check_icon())
    for k, v in vars(t).items():
        if isinstance(v, str):
            s = s.replace(f"@{k}@", v)
    return s


def palette(t: Theme) -> QPalette:
    p = QPalette()
    c = QColor
    for role, col in ((QPalette.Window, t.bg), (QPalette.WindowText, t.ink), (QPalette.Base, t.panel),
                      (QPalette.AlternateBase, t.header), (QPalette.Text, t.ink), (QPalette.Button, t.panel),
                      (QPalette.ButtonText, t.ink), (QPalette.Highlight, t.primary), (QPalette.HighlightedText, "#ffffff"),
                      (QPalette.ToolTipBase, t.panel), (QPalette.ToolTipText, t.ink), (QPalette.PlaceholderText, t.ink3),
                      (QPalette.Link, t.primary)):
        p.setColor(role, c(col))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        p.setColor(QPalette.Disabled, role, c(t.disabled))
    return p


def system_is_dark(app) -> bool:
    try:
        from PySide6.QtCore import Qt
        return app.styleHints().colorScheme() == Qt.ColorScheme.Dark
    except Exception:  # noqa: BLE001 - Qt ancien : on reste en clair
        return False


def resolve(mode: str, app) -> Theme:
    if mode == "sombre":
        return DARK
    if mode == "auto":
        return DARK if system_is_dark(app) else LIGHT
    return LIGHT


def apply(app, mode: str) -> Theme:
    """Applique le thème ('clair', 'sombre' ou 'auto') à toute l'application."""
    global T
    T = resolve(mode, app)
    app.setStyle("Fusion")
    app.setPalette(palette(T))
    app.setStyleSheet(stylesheet(T))
    return T
