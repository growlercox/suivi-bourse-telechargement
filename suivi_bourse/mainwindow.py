"""Fenêtre principale."""
from __future__ import annotations

import csv
import unicodedata
import json
import shutil
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QThread, QTimer, QUrl, Qt, Signal
from PySide6.QtGui import QAction, QActionGroup, QColor, QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QDialog, QDialogButtonBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout,
                               QHeaderView, QLabel, QComboBox, QMenu, QScrollArea, QListWidget, QListWidgetItem, QApplication, QInputDialog, QLineEdit, QMainWindow, QMessageBox,
                               QCheckBox, QPushButton, QSplitter, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout,
                               QWidget)

from . import APP_NAME, __version__, alloc, autoclass, bench, calc, indices, licence, prices, stats, updates
from .db import KIND_LABELS, Database, Envelope
from .dialogs import (DotHistoryDialog, MmDialog, MmHistoryDialog, TypeAheadTable, AiSettingsDialog, BenchListDialog, AssetDialog, GuideDialog, AssetsDialog, AutoClassifyDialog, CashAdjustDialog, ClassifyDialog, PruAdjustDialog, ColumnsDialog, EnvelopeDialog, ImportDialog, ManualPriceDialog, OperationDialog,
                      TargetDialog)
from . import theme
from .airbag_tab import AirbagTab
from .widgets import (KpiCard, LineChart, NumItem, PieChart, StackedBar, arrow, eur, fmt_num, pct,
                      qty_fmt, tone, native)

RANGES = [("1 mois", 31), ("3 mois", 92), ("6 mois", 183), ("1 an", 365), ("Tout", None)]


# colonnes de l'onglet Positions : (clé, titre, n° de colonne) ; « Actif » est toujours affiché
POS_COLUMNS = [
    ("env", "Enveloppe", 1), ("ticker", "Ticker", 2), ("qty", "Quantité", 3), ("pru", "PRU", 4),
    ("price", "Cours", 5), ("value", "Montant", 6), ("pnl", "+/- value (€)", 7), ("pnlpct", "+/- value (%)", 8),
    ("weight", "Poids (%)", 9), ("day", "Var. veille", 10), ("target", "Objectif", 11),
    ("gap", "Écart objectif", 12), ("perf1m", "Perf. 1 mois/an", 20), ("perf3", "Perf. 3 mois/an", 16), ("perf1", "Perf. 1 an", 13), ("perf3y", "Perf. 3 ans/an", 17), ("perf5", "Perf. 5 ans/an", 14),
    ("sector", "Secteur", 15), ("roce", "ROCE", 18), ("stop", "Stop (Airbag)", 19), ("mm", "Signal MM", 21), ("reb", "Rebond MM", 22),
]
POS_LABELS = {"env": "Enveloppe", "ticker": "Ticker", "qty": "Quantité", "pru": "PRU", "price": "Cours",
              "value": "Montant", "pnl": "+/- value (€)", "pnlpct": "+/- value (%) : plus ou moins-value en % du prix de revient",
              "weight": "Poids dans l'enveloppe (%) : part de chaque actif, liquidités comprises",
              "day": "Variation depuis la veille (%)", "target": "Objectif de cours (saisi à la main)",
              "gap": "Écart entre le cours et l'objectif (%)",
              "perf1": "Performance sur 1 an, avec flèche de tendance vs la moyenne 5 ans (ou 3 ans à défaut)",
              "perf3y": "Performance annualisée sur 3 ans (cours seul) ; sert de référence aux flèches quand il n'y a pas de 5 ans",
              "perf5": "Performance annualisée sur 5 ans (cours seul)",
              "perf3": "Performance des 3 derniers mois transposée en annualisée (à comparer à celle de 5 ans)",
              "perf1m": "Performance du dernier mois transposée en annualisée : très sensible, un seul mois est multiplié par 12",
              "mm": "Signal de moyennes mobiles : MM longue descendante et MM courte qui croise à la hausse la MM moyenne (réglages : bouton « Réglages MM… »)",
              "reb": "Rebond de la MM courte sur la MM moyenne : elle s'en approche sans la croiser à la baisse, puis remonte (réglages : bouton « Réglages MM… »)",
              "sector": "Secteur économique (onglet Répartition ou fiche de l'actif)",
              "stop": "Stop de l'achat préparé dans l'onglet Airbag (projet marqué « acheté »), avec l'écart au cours",
              "roce": "ROCE : rentabilité des capitaux employés du dernier exercice, avec la tendance (actions seulement)"}
# colonnes de l'onglet Actifs vendus : « Date vente » (0) et « Actif » (1) sont toujours affichées
SOLD_COLUMNS = [
    ("env", "Enveloppe", 2), ("qty", "Quantité vendue", 3), ("price", "Prix de vente", 4), ("value", "Valeur vendue", 5),
    ("cur", "Cours actuel", 6), ("diff", "Sauvé / loupé (€)", 7), ("diffpct", "Sauvé / loupé (%)", 8),
    ("perf1m", "Perf. 1 mois/an", 12), ("perf3", "Perf. 3 mois/an", 9), ("perf1", "Perf. 1 an", 10), ("perf5", "Perf. 5 ans/an", 11),
    ("mm", "Signal MM", 13), ("reb", "Rebond MM", 14),
]
SOLD_LABELS = {k: t for k, t, _c in SOLD_COLUMNS}
# colonnes de l'onglet Enveloppes : « Enveloppe » (0) est toujours affichée en premier
ENV_COLUMNS = [
    ("type", "Type", 1), ("value", "Valeur", 2), ("net", "Net investi", 3), ("gain", "Gain", 4), ("gainpct", "Gain %", 5),
    ("tri", "TRI", 6), ("liq", "Liquidités", 7), ("liqpct", "Liquidités %", 8),
]
ENV_LABELS = {k: t for k, t, _c in ENV_COLUMNS}
POS_DEFAULT = ["env", "ticker", "qty", "pru", "price", "value", "pnl", "pnlpct", "weight"]


DOTS = {"new": "🟢 ", "up": "🟠 "}      # pastille : colonne passée au vert depuis la veille / passée de ↗ à ⇑


def _dot(change: Optional[tuple]) -> str:
    return DOTS[change[0]] if change else ""


def _dot_tip(change: Optional[tuple], unit: str = "") -> str:
    """Phrase d'infobulle expliquant la pastille (valeur de la veille comprise)."""
    if not change:
        return ""
    kind, before = change
    if kind == "new":
        return f"{DOTS[kind]}Vient de passer au vert : la veille, {pct(before)}{unit} (pas encore vert)."
    return f"{DOTS[kind]}Passé de ↗ à ⇑ (vert fort) : la veille, {pct(before)}{unit}."

# flèche de tendance (perf 1 an comparée à la moyenne annualisée sur 5 ans) : symbole + couleur du thème courant
TREND_STYLE = {
    "up2": ("⇑", lambda: theme.T.good_strong), "up1": ("↗", lambda: theme.T.good),
    "flat": ("→", lambda: theme.T.neutral),
    "down1": ("↘", lambda: theme.T.bad), "down2": ("⇓", lambda: theme.T.bad_strong),
}


class RefreshWorker(QThread):
    progress = Signal(str)
    finished_with = Signal(object, object, object)

    def __init__(self, reqs, currencies, start, provider, ref_provider=None, fin_provider=None):
        super().__init__()
        self.reqs, self.currencies, self.start_date, self.provider = reqs, currencies, start, provider
        self.ref_provider, self.fin_provider = ref_provider, fin_provider

    def run(self) -> None:  # noqa: D102
        try:
            res, fx = prices.fetch_all(self.reqs, self.currencies, self.start_date, self.provider, self.progress.emit,
                                       self.ref_provider, self.fin_provider)
            self.finished_with.emit(res, fx, "")
        except Exception as e:  # noqa: BLE001
            self.finished_with.emit([], [], str(e))


class LowWorker(QThread):
    """Plus bas de séance depuis l'achat, pour les positions suivies par l'Airbag (hors du thread de l'interface)."""
    finished_with = Signal(object)

    def __init__(self, jobs, provider):
        super().__init__()
        self.jobs, self.provider = jobs, provider          # jobs : [(id du projet, ticker, date d'achat)]

    def run(self) -> None:  # noqa: D102
        out = {}
        for tid, ticker, since in self.jobs:
            try:
                r = self.provider(ticker, since)
            except Exception:  # noqa: BLE001 - réseau ou Yahoo indisponible : on garde l'ancienne valeur
                r = None
            if r:
                out[tid] = r
        self.finished_with.emit(out)


class ClassifyWorker(QThread):
    """Classement automatique (Yahoo puis IA) hors du thread de l'interface."""
    progress = Signal(str)
    finished_with = Signal(object, object, object)

    def __init__(self, db_path, asset_ids, chain, yahoo):
        super().__init__()
        self.db_path, self.asset_ids, self.chain, self.yahoo = db_path, asset_ids, chain, yahoo

    def run(self) -> None:  # noqa: D102
        try:
            from .db import Database
            db = Database(self.db_path)        # connexion propre à ce thread
            assets = [a for a in db.assets() if a.id in self.asset_ids]
            props, notes = autoclass.propose(db, assets, yahoo=self.yahoo, progress=self.progress.emit, chain=self.chain)
            db.conn.close()
            self.finished_with.emit(props, notes, "")
        except Exception as e:  # noqa: BLE001
            self.finished_with.emit([], [], str(e))


class IndexWorker(QThread):
    """Récupère la variation du jour des indices (hors du thread de l'interface)."""
    finished_with = Signal(object, object)

    def __init__(self, symbols, provider):
        super().__init__()
        self.symbols, self.provider = symbols, provider

    def run(self) -> None:  # noqa: D102
        try:
            self.finished_with.emit(self.provider(self.symbols), "")
        except Exception as e:  # noqa: BLE001
            self.finished_with.emit({}, str(e))


class BenchWorker(QThread):
    """Télécharge l'historique des benchmarks (hors du thread de l'interface)."""
    finished_with = Signal(object)

    def __init__(self, jobs, provider):
        super().__init__()
        self.jobs, self.provider = jobs, provider

    def run(self) -> None:  # noqa: D102
        out = []
        for sym, start in self.jobs:
            r = prices.fetch_benchmark(sym, start, self.provider)
            out.append(r)
            if r.error and prices.is_rate_limited(r.error):
                break
        self.finished_with.emit(out)


class _Table(TypeAheadTable):
    """Tableau aux colonnes aussi étroites que leur contenu (titre compris), avec un plafond pour les textes longs."""
    stretch_col = 0          # colonne du libellé principal (plafond plus large, largeur minimale)
    MAX_TEXT = 380
    MAX_OTHER = 260

    def __init__(self, *a):
        super().__init__(*a)
        self.caps: dict[int, int] = {}     # plafonds particuliers (n° de colonne -> pixels)
        self.horizontalHeader().setStretchLastSection(False)
        self._was_selected = False
        self._dbl = False

    # Un clic sur la seule ligne déjà sélectionnée la désélectionne ; un clic dans le vide aussi.
    def mousePressEvent(self, e) -> None:  # noqa: N802 - API Qt
        idx = self.indexAt(e.position().toPoint())
        self._dbl = False
        self._was_selected = bool(e.button() == Qt.LeftButton and not (e.modifiers() & (Qt.ControlModifier | Qt.ShiftModifier))
                                  and idx.isValid() and self.selectionModel().isSelected(idx)
                                  and len({i.row() for i in self.selectionModel().selectedIndexes()}) == 1)
        if e.button() == Qt.LeftButton and not idx.isValid():
            self.clearSelection()
            self.setCurrentItem(None)
            return
        super().mousePressEvent(e)

    def mouseDoubleClickEvent(self, e) -> None:  # noqa: N802
        self._dbl = True
        super().mouseDoubleClickEvent(e)

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802
        super().mouseReleaseEvent(e)
        if self._was_selected and not self._dbl and e.button() == Qt.LeftButton:
            idx = self.indexAt(e.position().toPoint())
            if idx.isValid():
                self.clearSelection()
                self.setCurrentItem(None)
        self._was_selected = False

    def fit(self) -> None:
        """Ajuste chaque colonne à son contenu. Les colonnes restent redimensionnables à la main."""
        h = self.horizontalHeader()
        for c in range(self.columnCount()):
            h.setSectionResizeMode(c, QHeaderView.Interactive)
            self.resizeColumnToContents(c)
            main = c == self.stretch_col
            cap = self.caps.get(c, self.MAX_TEXT if main else self.MAX_OTHER)
            self.setColumnWidth(c, min(max(self.columnWidth(c), 110 if main else 40), cap))

    # Remplissage rapide : sans cela, chaque cellule ajoutée recalcule la largeur de toutes les colonnes
    # (« taille selon le contenu »), ce qui rend le logiciel quasi figé quand le tableau est affiché.
    def begin_fill(self) -> None:
        h = self.horizontalHeader()
        for c in range(self.columnCount()):
            h.setSectionResizeMode(c, QHeaderView.Interactive)
        self.setUpdatesEnabled(False)

    def end_fill(self) -> None:
        self.setUpdatesEnabled(True)
        self.fit()


def roce_item(db, asset_id: int) -> "NumItem":
    """Cellule ROCE : valeur du dernier exercice + flèche de tendance ; l'infobulle détaille l'évolution par exercice.

    Si les exercices sont irréguliers (résultat d'exploitation perturbé par des éléments exceptionnels), on affiche
    plutôt la moyenne sur les exercices disponibles, avec un ⚠ et sans flèche."""
    sm = stats.roce_summary(db, asset_id)
    if sm["last"] is None:
        it = NumItem("—", -1e18)
        it.setToolTip("ROCE indisponible : Yahoo n'a pas les états financiers de cet actif (ETF, crypto, banque, assurance, "
                      "petite valeur…) ou ils n'ont pas encore été téléchargés (Actualiser les cours).")
        return it
    last, prev, years = sm["last"], sm["prev"], sm["years"]

    def m(x):          # montants des comptes, en millions (devise de publication de la société)
        return "?" if x is None else f"{fmt_num(x / 1e6, 0)} M"

    lines = []
    for d, v, e, cap, ne in years:
        l = f"{d[:4]} (clôture {date.fromisoformat(d).strftime('%d/%m/%Y')}) : {pct(v, 1, sign=False)}   [EBIT {m(e)} ÷ capitaux investis {m(cap)}"
        if ne is not None and e is not None and abs(ne - e) > 0.02 * abs(e):
            l += f" ; EBIT normalisé Yahoo {m(ne)}"
        lines.append(l + "]")
    head = "ROCE = résultat d'exploitation (EBIT) ÷ capitaux investis (fonds propres + dettes financières)\n"
    if sm["irregular"]:
        it = NumItem(f"≈ {pct(sm['avg'], 1, sign=False)} ⚠", sm["avg"], theme.T.warn if hasattr(theme.T, "warn") else None)
        it.setToolTip("⚠ Exercices irréguliers : le résultat d'exploitation de Yahoo varie fortement d'une année à l'autre "
                      "(éléments exceptionnels, couvertures de change…). Le ROCE du dernier exercice (" + pct(last, 1, sign=False) +
                      ") n'est donc pas représentatif : la valeur affichée est la moyenne sur " + str(len(years)) +
                      " exercices (somme des EBIT ÷ somme des capitaux), sans flèche de tendance.\n\n" + head + "\n".join(lines))
        return it
    diff = None if prev is None else (last - prev) * 100
    sym = "" if diff is None else ("↑" if diff >= 1 else "↓" if diff <= -1 else "→")
    tone_fn = None if diff is None or abs(diff) < 1 else tone(diff)
    it = NumItem(f"{pct(last, 1, sign=False)}  {sym}".rstrip(), last, tone_fn)
    it.setToolTip(head + "\n".join(lines) +
                  "\nLa flèche compare le dernier exercice au précédent (± 1 point). Données Yahoo, à titre indicatif.")
    return it


def _table(headers: list[str], stretch: int = 0, left_cols: tuple = (0,)) -> QTableWidget:
    t = _Table(0, len(headers))
    t.stretch_col = stretch
    t.setHorizontalHeaderLabels(headers)
    for c in range(len(headers)):  # titre aligné comme les données de la colonne
        al = Qt.AlignLeft if c in left_cols else Qt.AlignRight
        t.horizontalHeaderItem(c).setTextAlignment(al | Qt.AlignVCenter)
    t.setEditTriggers(QAbstractItemView.NoEditTriggers)
    t.setSelectionBehavior(QAbstractItemView.SelectRows)
    t.setSelectionMode(QAbstractItemView.SingleSelection)
    t.verticalHeader().hide()
    t.setAlternatingRowColors(False)
    t.setSortingEnabled(True)
    return t


def _item(text: str, color: Optional[str] = None) -> QTableWidgetItem:
    it = QTableWidgetItem(text)
    if color:
        it.setForeground(QColor(color))
    return it


class MainWindow(QMainWindow):
    INDEX_AUTOSTART = True        # les tests le désactivent : pas de requêtes réseau au démarrage
    def __init__(self, db: Database):
        super().__init__()
        self.db = db
        self.provider = prices.yahoo_history      # remplaçable (tests)
        self.search_provider = None
        self.update_provider = updates.fetch_latest
        self._now = lambda: datetime.now(timezone.utc)      # remplaçable (tests)
        self._last_refresh_at = self._now()
        self._pause_until: Optional[datetime] = None
        self._refresh_auto = False
        self.ref_provider = prices.yahoo_ref      # remplaçable (tests)
        self.low_provider = prices.yahoo_lowest   # plus bas depuis l'achat (alerte de stop) ; remplaçable pour les tests
        self.low_worker: Optional[LowWorker] = None
        self.atr_provider = prices.yahoo_atr      # ATR de l'onglet Airbag (remplaçable pour les tests)
        self.fin_provider = prices.yahoo_roce     # remplaçable (tests)
        self.bench_provider = prices.yahoo_history    # remplaçable (tests)
        self.bench_worker: Optional[BenchWorker] = None
        self._bench_done: dict[str, date] = {}        # symbole -> jour du dernier téléchargement (cette session)
        self._bench_errors: dict[str, str] = {}
        self._bench_dirty = True
        self.index_provider = indices.yahoo_indices   # remplaçable (tests)
        self.index_worker: Optional[IndexWorker] = None
        self.index_quotes: dict = {}
        self.index_error = ""
        self.index_timer = QTimer(self)               # actualisation de la bande des indices toutes les 10 minutes
        self.index_timer.setInterval(10 * 60_000)
        self.index_timer.timeout.connect(self.refresh_indices)
        self.auto_timer = QTimer(self)
        self.auto_timer.setInterval(60_000)
        self.auto_timer.timeout.connect(self._auto_tick)
        self.auto_timer.start()
        self.update_worker: Optional[updates.UpdateWorker] = None
        self.worker: Optional[RefreshWorker] = None
        self.scope: Optional[int] = None          # None = vue globale
        self.range_days: Optional[int] = None
        self.setWindowTitle(f"{APP_NAME}")
        self.resize(1240, 800)
        self._build_menu()
        self._build_ui()
        self.reload_sidebar()
        self.reload()
        if self.INDEX_AUTOSTART:
            self.index_timer.start()
            QTimer.singleShot(1500, self.refresh_indices)
        try:
            QApplication.instance().styleHints().colorSchemeChanged.connect(lambda *_: self.on_system_scheme_changed())
        except Exception:  # noqa: BLE001 - Qt sans cette fonctionnalité
            pass
        self.last_lbl = QLabel("")
        self.statusBar().addPermanentWidget(self.last_lbl)
        self._show_last_refresh()
        self.statusBar().showMessage("Prêt.")

    def _show_last_refresh(self) -> None:
        raw = self.db.get_meta("last_refresh_at", "")
        try:
            txt = "Derniers cours : " + datetime.fromisoformat(raw).strftime("%d/%m/%Y %H:%M")
        except ValueError:
            txt = "Derniers cours : jamais actualisés"
        self.last_lbl.setText(txt)

    # ------------------------------------------------------------ construction
    def _build_menu(self) -> None:
        mb = self.menuBar()
        f = mb.addMenu("&Fichier")
        for text, fn in (("Importer un historique CSV…", self.import_csv), ("Exporter les opérations (CSV)…", self.export_csv),
                         (None, None), ("Sauvegarder la base…", self.backup), ("Restaurer une sauvegarde…", self.restore),
                         (None, None), ("Quitter", self.close)):
            if text is None:
                f.addSeparator()
            else:
                a = QAction(text, self)
                a.triggered.connect(fn)
                f.addAction(a)
        o = mb.addMenu("&Outils")
        for text, fn in (("Actualiser les cours", self.refresh_prices), ("Mes actifs…", self.manage_assets),
                         ("Réglages IA (clé Gemini ou Groq)…", self.ai_settings),
                         ("Ouvrir le dossier des données", self.open_data_folder)):
            a = QAction(text, self)
            a.triggered.connect(fn)
            o.addAction(a)
        auto = o.addMenu("Actualisation automatique des cours")
        self.auto_group = QActionGroup(self)
        self.auto_group.setExclusive(True)
        cur_min = self.db.get_meta("auto_refresh_min", "0")
        for minutes, label in ((0, "Désactivée (au démarrage seulement)"), (30, "Toutes les 30 minutes"),
                               (60, "Toutes les heures (conseillé)"), (120, "Toutes les 2 heures")):
            a = QAction(label, self)
            a.setCheckable(True)
            a.setChecked(str(minutes) == cur_min)
            self.auto_group.addAction(a)
            a.triggered.connect(lambda _=False, m=minutes: self.set_auto_refresh(m))
            auto.addAction(a)
        v = mb.addMenu("&Affichage")
        group = QActionGroup(self)
        group.setExclusive(True)
        self.theme_actions: dict[str, QAction] = {}
        for mode, label in (("clair", "Thème clair"), ("sombre", "Thème sombre"), ("auto", "Automatique (suit Windows)")):
            a = QAction(label, self)
            a.setCheckable(True)
            a.setChecked(mode == self.db.get_meta("theme", "clair"))
            group.addAction(a)
            a.triggered.connect(lambda _=False, m=mode: self.set_theme(m))
            self.theme_actions[mode] = a
            v.addAction(a)
        v.addSeparator()
        self.act_env_sort = QAction("Classer les enveloppes par ordre alphabétique", self)
        self.act_env_sort.setCheckable(True)
        self.act_env_sort.setChecked(self.db.get_meta("env_sort", "") == "az")
        self.act_env_sort.toggled.connect(self.set_env_sort)
        v.addAction(self.act_env_sort)
        self.act_index_bar = QAction("Afficher la bande des indices (variation du jour)", self)
        self.act_index_bar.setCheckable(True)
        self.act_index_bar.setChecked(self.db.get_meta(indices.BAR_KEY, "1") != "0")
        self.act_index_bar.toggled.connect(self.set_index_bar)
        v.addAction(self.act_index_bar)
        a = QAction("Choisir les indices affichés…", self)
        a.triggered.connect(self.edit_indices)
        v.addAction(a)
        h = mb.addMenu("&Aide")
        a = QAction("Mode d'emploi", self)
        a.setShortcut("F1")
        a.triggered.connect(lambda: GuideDialog(self).exec())
        h.addAction(a)
        h.addSeparator()
        if licence.ENABLED:
            a = QAction("Ma clé de licence…", self)
            a.triggered.connect(self.saisir_licence)
            h.addAction(a)
        a = QAction("Rechercher une mise à jour…", self)
        a.triggered.connect(lambda: self.check_updates(manual=True))
        h.addAction(a)
        self.act_auto_update = QAction("Vérifier automatiquement au démarrage", self)
        self.act_auto_update.setCheckable(True)
        self.act_auto_update.setChecked(self.db.get_meta("maj_auto", "1") != "0")
        self.act_auto_update.toggled.connect(lambda on: self.db.set_meta("maj_auto", "1" if on else "0"))
        h.addAction(self.act_auto_update)
        h.addSeparator()
        a = QAction("À propos", self)
        a.triggered.connect(self.about)
        h.addAction(a)

    def _build_ui(self) -> None:
        split = QSplitter()
        self.setCentralWidget(split)
        # barre latérale
        side = QFrame()
        side.setObjectName("sidebar")
        side.setMinimumWidth(230)
        side.setMaximumWidth(300)
        sl = QVBoxLayout(side)
        sl.setContentsMargins(0, 0, 0, 10)
        brand = QLabel("◆  " + APP_NAME)
        brand.setObjectName("brand")
        sl.addWidget(brand)
        self.side_list = QListWidget()
        self.side_list.currentRowChanged.connect(self.on_select)
        sl.addWidget(self.side_list, 1)
        for text, fn, name in (("+  Nouvelle enveloppe", self.new_envelope, "primary"), ("Modifier l'enveloppe", self.edit_envelope, ""),
                               ("Corriger le solde espèces", self.adjust_cash, ""),
                               ("Supprimer l'enveloppe", self.delete_envelope, "")):
            b = QPushButton(text)
            if name:
                b.setObjectName(name)
            b.clicked.connect(fn)
            sl.addWidget(b)
            sl.setAlignment(b, Qt.AlignHCenter)
            b.setMinimumWidth(190)
            if text.startswith("Modifier"):
                self.btn_edit = b
            if text.startswith("Supprimer"):
                self.btn_del = b
            if text.startswith("Corriger"):
                self.btn_cash = b
        split.addWidget(side)

        # contenu
        main = QWidget()
        ml = QVBoxLayout(main)
        ml.setContentsMargins(22, 6, 22, 10)
        self.index_bar = QLabel("")
        self.index_bar.setObjectName("hint")
        self.index_bar.setTextFormat(Qt.RichText)
        self.index_bar.setMinimumHeight(24)
        ml.addWidget(self.index_bar)
        head = QHBoxLayout()
        self.title = QLabel("Vue globale")
        self.title.setObjectName("title")
        self.subtitle = QLabel("")
        self.subtitle.setObjectName("hint")
        tcol = QVBoxLayout()
        tcol.addWidget(self.title)
        tcol.addWidget(self.subtitle)
        self.stop_banner = QLabel("")
        self.stop_banner.setTextFormat(Qt.RichText)
        self.stop_banner.setWordWrap(True)
        self.stop_banner.setVisible(False)
        tcol.addWidget(self.stop_banner)
        self.dot_banner = QLabel("")
        self.dot_banner.setTextFormat(Qt.RichText)
        self.dot_banner.setWordWrap(True)
        self.dot_banner.setVisible(False)
        tcol.addWidget(self.dot_banner)
        self.mm_banner = QLabel("")
        self.mm_banner.setTextFormat(Qt.RichText)
        self.mm_banner.setWordWrap(True)
        self.mm_banner.setVisible(False)
        tcol.addWidget(self.mm_banner)
        head.addLayout(tcol, 1)
        self.btn_op = QPushButton("+  Opération")
        self.btn_op.setObjectName("primary")
        self.btn_op.clicked.connect(self.add_operation)
        self.btn_refresh = QPushButton("⟳  Actualiser les cours")
        self.btn_refresh.clicked.connect(self.refresh_prices)
        self.btn_theme = QPushButton("◐  Thème")
        self.btn_theme.setToolTip("Basculer entre le mode clair et le mode sombre")
        self.btn_theme.clicked.connect(self.toggle_theme)
        head.addWidget(self.btn_theme)
        head.addWidget(self.btn_refresh)
        head.addWidget(self.btn_op)
        ml.addLayout(head)

        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        self.k_value = KpiCard("Valeur totale")
        self.k_invested = KpiCard("Net investi")
        self.k_gain = KpiCard("Gain total")
        self.k_irr = KpiCard("TRI annualisé")
        self.k_latent = KpiCard("Plus-value latente")
        self.k_real = KpiCard("Réalisé + dividendes")
        for i, k in enumerate((self.k_value, self.k_invested, self.k_gain, self.k_irr, self.k_latent, self.k_real)):
            grid.addWidget(k, 0, i)
        ml.addLayout(grid)

        self.tabs = QTabWidget()
        ml.addWidget(self.tabs, 1)
        # Évolution
        evo = QWidget()
        el = QVBoxLayout(evo)
        rr = QHBoxLayout()
        self.range_group = QButtonGroup(self)
        self.range_group.setExclusive(True)
        for i, (label, days) in enumerate(RANGES):
            b = QPushButton(label)
            b.setObjectName("range")
            b.setCheckable(True)
            b.setChecked(days is None)
            b.clicked.connect(lambda _=False, d=days: self.set_range(d))
            self.range_group.addButton(b, i)
            rr.addWidget(b)
        rr.addStretch()
        el.addLayout(rr)
        self.chart = LineChart()
        el.addWidget(self.chart, 1)
        self.tabs.addTab(evo, "Évolution")
        # Enveloppes (vue globale)
        self.env_tab = QWidget()
        vl = QVBoxLayout(self.env_tab)
        self.alloc = StackedBar()
        vl.addWidget(self.alloc)
        self.env_table = _table(["Enveloppe", "Type", "Valeur", "Net investi", "Gain", "Gain %", "TRI", "Liquidités", "Liquidités %"],
                                 left_cols=(0, 1))
        self.env_table.doubleClicked.connect(self.open_selected_envelope)
        vl.addWidget(self.env_table, 1)
        hint = QLabel("Double-clique sur une ligne pour ouvrir l'enveloppe.")
        hint.setObjectName("hint")
        self.env_hint = hint
        hrow = QHBoxLayout()
        hrow.addWidget(hint, 1)
        benv = QPushButton("Colonnes…")
        benv.setToolTip("Choisir les colonnes affichées et leur ordre pour cet onglet.")
        benv.clicked.connect(self.choose_env_columns)
        hrow.addWidget(benv)
        vl.addLayout(hrow)
        self.tabs.addTab(self.env_tab, "Enveloppes")
        # Positions
        pos = QWidget()
        pl = QVBoxLayout(pos)
        self.pos_table = _table(["Actif", "Enveloppe", "Ticker", "Quantité", "PRU", "Cours", "Montant", "+/- value (€)", "+/- value (%)", "Poids (%)",
                                     "Var. veille", "Objectif", "Écart objectif", "Perf. 1 an", "Perf. 5 ans/an", "Secteur", "Perf. 3 mois/an", "Perf. 3 ans/an", "ROCE", "Stop (Airbag)", "Perf. 1 mois/an", "Signal MM", "Rebond MM"], left_cols=(0, 1, 2, 15))
        self.pos_table.itemDoubleClicked.connect(self._on_pos_double_click)
        self.pos_table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.pos_table.customContextMenuRequested.connect(self._pos_menu)
        pl.addWidget(self.pos_table, 1)
        prow = QHBoxLayout()
        b = QPushButton("Saisir un cours à la main…")
        b.clicked.connect(self.manual_price)
        prow.addWidget(b)
        b2 = QPushButton("Mes actifs…")
        b2.clicked.connect(self.manage_assets)
        prow.addWidget(b2)
        b3 = QPushButton("Objectif de cours…")
        b3.clicked.connect(self.set_target)
        prow.addWidget(b3)
        b3b = QPushButton("Corriger le PRU…")
        b3b.setToolTip("Aligner le PRU d'une ligne sur celui de ton courtier (écarts de frais, arrondis)")
        b3b.clicked.connect(lambda: self.adjust_pru())
        prow.addWidget(b3b)
        self.btn_pos_buy = QPushButton("Acheter")
        self.btn_pos_buy.setToolTip("Acheter (renforcer) l'actif sélectionné : ouvre la saisie d'une opération d'achat.")
        self.btn_pos_buy.clicked.connect(lambda: self.trade_selected(self.pos_table, "achat"))
        prow.addWidget(self.btn_pos_buy)
        self.btn_pos_sell = QPushButton("Vendre")
        self.btn_pos_sell.setToolTip("Vendre l'actif sélectionné : ouvre la saisie d'une opération de vente.")
        self.btn_pos_sell.clicked.connect(lambda: self.trade_selected(self.pos_table, "vente"))
        prow.addWidget(self.btn_pos_sell)
        b4 = QPushButton("Colonnes…")
        b4.setToolTip("Choisir les colonnes affichées : variation du jour, objectif de cours, performance sur 5 ans…")
        b4.clicked.connect(self.choose_columns)
        prow.addWidget(b4)
        prow.addStretch()
        pl.addLayout(prow)
        prow = QHBoxLayout()              # seconde ligne : la première, trop large, élargissait toute la fenêtre
        self.chk_merge = QCheckBox("Regrouper les actifs identiques")
        self.chk_merge.setToolTip("Si un même actif est détenu dans plusieurs enveloppes, l'afficher sur une seule ligne.")
        self.chk_merge.setChecked(self.db.get_meta("regrouper_positions", "0") == "1")
        self.chk_merge.toggled.connect(self._on_merge_toggled)
        prow.addWidget(self.chk_merge)
        self.chk_dots = QCheckBox("Pastilles seulement")
        self.chk_dots.setToolTip("N'afficher que les positions avec une pastille 🟢 ou 🟠 aujourd'hui (voir « Perf. 3 mois/an » et « Perf. 1 an »).")
        self.chk_dots.toggled.connect(lambda _on: self._fill_positions(self.summary) if getattr(self, "summary", None) else None)
        prow.addWidget(self.chk_dots)
        mrow = QHBoxLayout()                    # 3e ligne : le signal de moyennes mobiles (une ligne de plus évite d'élargir la fenêtre)
        self.chk_mm = QCheckBox("Signal MM seulement")
        self.chk_mm.setToolTip("N'afficher que les positions dont la moyenne mobile longue descend et dont la moyenne courte vient de croiser "
                               "à la hausse la moyenne moyenne (réglages : bouton « Réglages MM… »).")
        self.chk_mm.toggled.connect(lambda _on: self._fill_positions(self.summary) if getattr(self, "summary", None) else None)
        mrow.addWidget(self.chk_mm)
        self.chk_reb = QCheckBox("Rebond MM seulement")
        self.chk_reb.setToolTip("N'afficher que les positions dont la moyenne courte s'est rapprochée de la moyenne moyenne sans la croiser "
                                "à la baisse, puis remonte (réglages : bouton « Réglages MM… »).")
        self.chk_reb.toggled.connect(lambda _on: self._fill_positions(self.summary) if getattr(self, "summary", None) else None)
        mrow.addWidget(self.chk_reb)
        b_mm = QPushButton("Réglages MM…")
        b_mm.setToolTip("Durées des moyennes mobiles et fenêtres du signal (par défaut MM10 / MM40 / MM150).")
        b_mm.clicked.connect(self.mm_settings)
        mrow.addWidget(b_mm)
        mrow.addWidget(self._mm_history_button())
        mrow.addStretch()
        b_dots = QPushButton("Historique des pastilles…")
        b_dots.setToolTip("Les pastilles des derniers jours, pour retrouver ce qui a bougé pendant ton absence.")
        b_dots.clicked.connect(self.show_dot_history)
        prow.addWidget(b_dots)
        prow.addStretch()
        self.pos_hint = QLabel("")
        self.pos_hint.setObjectName("hint")
        prow.addWidget(self.pos_hint)
        pl.addLayout(prow)
        pl.addLayout(mrow)
        self.tabs.addTab(pos, "Positions")
        # Opérations
        ops = QWidget()
        ol = QVBoxLayout(ops)
        self.op_table = _table(["Date", "Enveloppe", "Type", "Actif", "Quantité", "Prix", "Frais", "Montant"], stretch=3, left_cols=(0, 1, 2, 3))
        self.op_table.search_col = 3                # on tape le nom de l'actif
        self.op_table.doubleClicked.connect(self.edit_operation)
        ol.addWidget(self.op_table, 1)
        orow = QHBoxLayout()
        for text, fn in (("+  Ajouter", self.add_operation), ("Modifier", self.edit_operation),
                         ("Dupliquer", self.duplicate_operation), ("Supprimer", self.delete_operation),
                         ("Importer un CSV…", self.import_csv)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            orow.addWidget(b)
        orow.addStretch()
        ol.addLayout(orow)
        self.tabs.addTab(ops, "Opérations")
        self._build_alloc_tab()
        self._build_bench_tab()
        self._last_tab = self.tabs.currentIndex()
        self.tabs.currentChanged.connect(self._on_tab_changed)
        split.addWidget(main)
        split.setStretchFactor(1, 1)

    # ------------------------------------------------------------ thème
    def set_theme(self, mode: str) -> None:
        self.db.set_meta("theme", mode)
        self.theme_actions[mode].setChecked(True)
        theme.apply(QApplication.instance(), mode)
        self.reload()
        self.chart.update()
        self.alloc.update()

    def toggle_theme(self) -> None:
        self.set_theme("clair" if theme.T.name == "sombre" else "sombre")

    def on_system_scheme_changed(self) -> None:
        if self.db.get_meta("theme", "clair") == "auto":
            self.set_theme("auto")

    # ------------------------------------------------------------ données
    def envelopes(self) -> list[Envelope]:
        envs = self.db.envelopes()
        if self.db.get_meta("env_sort", "") == "az":       # classement alphabétique (sans tenir compte des accents ni des majuscules)
            envs = sorted(envs, key=lambda e: unicodedata.normalize("NFD", e.name).encode("ascii", "ignore").decode().casefold())
        return envs

    def real_envelopes(self) -> list[Envelope]:
        """Les vraies enveloppes : les portefeuilles virtuels (entraînement) n'entrent jamais dans les totaux."""
        return [e for e in self.envelopes() if not e.virtual]

    def _in_scope(self, e: Envelope) -> bool:
        """Vrai si l'enveloppe fait partie de la vue courante (vue globale = vraies enveloppes seulement)."""
        return (not e.virtual) if self.scope is None else e.id == self.scope

    def set_env_sort(self, on: bool) -> None:
        self.db.set_meta("env_sort", "az" if on else "")
        self.reload_sidebar(select=self.scope)
        self.reload()

    def _book(self, ops) -> calc.PriceBook:
        assets = {a.id: a for a in self.db.assets()}
        ps = {a.id: self.db.price_series(a.id) for a in assets.values()}
        fx = {c: self.db.fx_series(c) for c in {a.currency for a in assets.values()} if c != "EUR"}
        return calc.PriceBook(assets, ps, fx, ops)

    def reload_sidebar(self, select: Optional[int] = None) -> None:
        self.side_list.blockSignals(True)
        self.side_list.clear()
        it = QListWidgetItem("◎  Vue globale")
        it.setData(Qt.UserRole, None)
        self.side_list.addItem(it)
        target_row = 0
        envs = self.envelopes()
        for virtual in (False, True):               # vraies enveloppes d'abord, puis les portefeuilles virtuels
            group = [e for e in envs if e.virtual == virtual]
            if virtual and group:
                sep = QListWidgetItem("— Portefeuilles virtuels (entraînement) —")
                sep.setFlags(Qt.NoItemFlags)
                self.side_list.addItem(sep)
            for e in group:
                it = QListWidgetItem(f"🧪 {e.name}   ·  virtuel" if virtual else f"{e.name}   ·  {e.kind}")
                it.setData(Qt.UserRole, e.id)
                self.side_list.addItem(it)
                if select is not None and e.id == select:
                    target_row = self.side_list.count() - 1
        self.side_list.setCurrentRow(target_row)
        self.side_list.blockSignals(False)
        self.scope = self.side_list.item(target_row).data(Qt.UserRole)

    def on_select(self, row: int) -> None:
        if row < 0 or not (self.side_list.item(row).flags() & Qt.ItemIsSelectable):
            return                                  # l'intitulé « Portefeuilles virtuels » n'est pas une destination
        self.scope = self.side_list.item(row).data(Qt.UserRole)
        self.reload()

    def open_selected_envelope(self) -> None:
        r = self.env_table.currentRow()
        if r < 0:
            return
        env_id = self.env_table.item(r, 0).data(Qt.UserRole)
        for i in range(self.side_list.count()):
            if self.side_list.item(i).data(Qt.UserRole) == env_id:
                self.side_list.setCurrentRow(i)
                return

    def set_range(self, days: Optional[int]) -> None:
        self.range_days = days
        self.reload_chart()

    # ------------------------------------------------------------ affichage
    def reload(self) -> None:
        self._render_index_bar()
        all_envs = self.envelopes()
        envs = [e for e in all_envs if not e.virtual or e.id == self.scope]     # vue globale : sans les portefeuilles virtuels
        all_ops = self.db.operations()
        self.book = self._book(all_ops)
        self.ops_by_env = {e.id: self.db.operations(e.id) for e in all_envs}
        scoped = [(e, self.ops_by_env[e.id]) for e in envs if self._in_scope(e)]
        is_global = self.scope is None
        self.btn_edit.setVisible(not is_global)
        self.btn_del.setVisible(not is_global)
        self.btn_op.setEnabled(bool(envs))
        env = next((e for e in envs if e.id == self.scope), None)
        self.btn_cash.setVisible(bool(env and env.track_cash))
        self.title.setText("Vue globale" if is_global else env.name)
        if is_global:
            held = {p.asset_id for p in calc.summarize([(e, self.ops_by_env[e.id]) for e in envs], self.book).positions}
            nx, ne = len(held), len(envs)
            self.subtitle.setText(f"Total de {nx} actif{'s' if nx > 1 else ''} répartis sur {ne} enveloppe{'s' if ne > 1 else ''}")
        else:
            held = {p.asset_id for p in calc.summarize([(env, self.ops_by_env[env.id])], self.book).positions}
            n = len(held)
            self.subtitle.setText(("Portefeuille virtuel (entraînement) · " if env.virtual else "") + env.kind + (" · espèces suivies (versements / retraits)" if env.track_cash
                                              else " · suivi par achats / ventes")
                                  + f" · {n} actif{'s' if n > 1 else ''}")
        self.tabs.setTabVisible(1, is_global)
        if not is_global and self.tabs.currentIndex() == 1:
            self.tabs.setCurrentIndex(0)

        s = calc.summarize(scoped, self.book)
        self.summary = s
        self._fill_kpis(s)
        self._fill_positions(s)
        self._fill_alloc(s)
        self._fill_sold(envs)
        self._fill_watch()
        self.airbag_tab.refresh()
        self._fill_ops(envs)
        if is_global:
            self._fill_envelopes(envs)
        self.reload_chart(scoped)
        self._bench_dirty = True
        self._maybe_fill_bench()
        if not envs:
            self.subtitle.setText("Commence par créer une enveloppe (bouton en bas à gauche).")
        self._update_stop_banner()
        self._update_dot_banner()
        self._update_mm_banner()

    # ------------------------------------------------------------ pastilles du jour
    def _dot_assets(self) -> list:
        """Actifs détenus (toutes les vraies enveloppes) et actifs des listes de suivi, sans doublon."""
        envs = self.real_envelopes()
        held = calc.summarize([(e, self.ops_by_env.get(e.id) or self.db.operations(e.id)) for e in envs], self.book).positions
        seen: dict[int, str] = {p.asset_id: p.name for p in held}
        for lid, _n in self.db.watchlists():
            for a in self.db.watch_assets(lid):
                seen.setdefault(a.id, a.name)
        return list(seen.items())

    def dot_summary(self) -> dict[str, list[tuple[str, str]]]:
        """{"new": [(actif, colonne)], "up": [...]} des pastilles du jour ; les mémorise pour l'historique."""
        out: dict[str, list[tuple[str, str]]] = {"new": [], "up": []}
        for aid, name in self._dot_assets():
            g3, g1 = stats.turned_green(self.db, aid)
            if g3 is None and g1 is None:
                continue
            stats.record_dots(self.db, aid, g3, g1)
            for g, label in ((g3, "3 mois"), (g1, "1 an")):
                if g is not None:
                    out[g[0]].append((name, label))
        return out

    def _update_dot_banner(self) -> None:
        import html
        sm = self.dot_summary()
        parts = []
        for kind in ("new", "up"):
            if sm[kind]:
                parts.append(DOTS[kind].strip() + " " + ", ".join(f"<b>{html.escape(n)}</b> ({c})" for n, c in sm[kind]))
        if not parts:
            self.dot_banner.setVisible(False)
            return
        self.dot_banner.setText("Pastilles du jour : " + "  ·  ".join(parts))
        self.dot_banner.setToolTip("🟢 vient de passer au vert · 🟠 passée de ↗ à ⇑ (par rapport à la clôture précédente). "
                                   "Onglet Positions › « Historique des pastilles… » pour les jours précédents.")
        self.dot_banner.setVisible(True)

    def show_dot_history(self) -> None:
        names = dict(self._dot_assets())
        for aid in {e[1] for e in stats.dot_history(self.db)}:
            if aid not in names:
                a = self.db.asset(aid)
                names[aid] = a.name if a else "?"
        DotHistoryDialog(self, stats.dot_history(self.db), names, stats.DOT_HISTORY_DAYS).exec()

    # ------------------------------------------------------------ alerte « stop de l'Airbag touché »
    def _executed_stops(self) -> dict[int, list]:
        """Projets Airbag marqués « acheté », par actif, le plus récent d'abord.

        Ne sont plus suivis : les projets clôturés à la main, et ceux dont la quantité a été entièrement vendue depuis l'achat."""
        stops: dict[int, list] = {}
        trades = [tr for tr in self.db.airbag_trades() if tr.executed and tr.asset_id is not None and not tr.closed]
        sales_of: dict[int, list] = {}
        if trades:
            for o in self.db.operations():
                if o.kind == "vente" and o.asset_id is not None:
                    sales_of.setdefault(o.asset_id, []).append(o)
        for tr in trades:
            sold = sum(o.quantity for o in sales_of.get(tr.asset_id, [])
                       if o.date >= tr.executed and (tr.envelope_id is None or o.envelope_id == tr.envelope_id))
            if tr.quantity > 0 and sold >= tr.quantity - calc.EPS:
                continue                      # tous les titres du projet ont été vendus : plus rien à surveiller
            stops.setdefault(tr.asset_id, []).append(tr)
        for lst in stops.values():
            lst.sort(key=lambda x: (x.executed, x.id), reverse=True)
        return stops

    @staticmethod
    def _stop_trade(p, stops: dict, env_names: dict):
        """Projet « acheté » dont le stop concerne cette position (même actif, même enveloppe), sinon None."""
        here = {n.strip() for n in p.envelope.split(",")}
        return next((x for x in stops.get(p.asset_id, []) if x.envelope_id is None or env_names.get(x.envelope_id) in here), None)

    @staticmethod
    def _native_now(p) -> Optional[float]:
        """Dernier cours de la position dans la devise de cotation (None si inconnu ou estimé)."""
        if p.native_price is not None and not p.estimated:
            return p.native_price
        return p.price if (p.currency == "EUR" and p.price) else None

    def _stored_low(self, trade_id: int) -> Optional[tuple]:
        """(plus bas depuis l'achat, date) mémorisé pour un projet acheté, sinon None."""
        try:
            v, d = self.db.get_meta(f"low_{trade_id}", "").split("|")
            return float(v), date.fromisoformat(d)
        except ValueError:
            return None

    def check_lows(self) -> None:
        """Demande à Yahoo le plus bas de séance depuis l'achat des projets suivis ; l'alerte est réévaluée à l'arrivée."""
        if self.low_worker and self.low_worker.isRunning():
            return
        envs = self.real_envelopes()            # pas d'alerte de stop pour les portefeuilles virtuels
        held = {(p.asset_id, p.envelope) for p in calc.summarize(
            [(e, self.ops_by_env.get(e.id) or self.db.operations(e.id)) for e in envs], self.book).positions_by_env if p.qty > 0}
        names = {e.id: e.name for e in envs}
        jobs = []
        for tr in self.db.airbag_trades():
            a = self.db.asset(tr.asset_id) if (tr.executed and tr.asset_id is not None and not tr.closed) else None
            if a and a.ticker and (tr.asset_id, names.get(tr.envelope_id)) in held:
                jobs.append((tr.id, a.ticker, tr.executed))
        if not jobs:
            return
        self.low_worker = LowWorker(jobs, self.low_provider)
        self.low_worker.finished_with.connect(self._on_lows)
        self.low_worker.start()

    def _on_lows(self, found: dict) -> None:
        for tid, (low, day) in found.items():
            self.db.set_meta(f"low_{tid}", f"{float(low)!r}|{day.isoformat()}")
        self._update_stop_banner()
        self.pos_table.setSortingEnabled(False)
        self._fill_positions(self.summary)
        self._notify_stops()

    def stop_alerts(self) -> list[tuple]:
        """[(projet, position, cours, plus bas)] des positions détenues dont le stop de l'Airbag a été atteint.

        Atteint = le dernier cours est au stop ou en dessous, ou le plus bas de séance depuis l'achat (Yahoo) l'a été.
        `plus bas` est (prix, date) ou None."""
        stops = self._executed_stops()
        if not stops:
            return []
        envs = self.real_envelopes()
        names = {e.id: e.name for e in envs}
        s = calc.summarize([(e, self.ops_by_env.get(e.id) or self.db.operations(e.id)) for e in envs], self.book)
        out = []
        for p in s.positions_by_env:
            tr = self._stop_trade(p, stops, names)
            if tr is None or p.qty <= 0:
                continue
            cur = self._native_now(p)
            low = self._stored_low(tr.id)
            if (cur is not None and cur <= tr.stop) or (low is not None and low[0] <= tr.stop):
                out.append((tr, p, cur, low))
        return out

    @staticmethod
    def _stop_text(tr, cur, low) -> str:
        fmt = (lambda x: native(x, tr.currency)) if tr.currency != "EUR" else eur
        if cur is not None and cur <= tr.stop:
            return f"cours {fmt(cur)}, stop {fmt(tr.stop)}"
        return f"plus bas {fmt(low[0])} le {low[1].strftime('%d/%m/%Y')}, stop {fmt(tr.stop)}"

    def _update_stop_banner(self) -> None:
        alerts = self.stop_alerts()
        if not alerts:
            self.stop_banner.setVisible(False)
            return
        parts = []
        for tr, p, cur, low in alerts:
            parts.append(f"<b>{p.name}</b> ({p.envelope}) : {self._stop_text(tr, cur, low)}")
        self.stop_banner.setText(f"<span style='color:{theme.T.bad}'><b>⚠ Stop de l'Airbag touché</b> — " + " · ".join(parts)
                                 + ". Vérifie chez ton courtier que l'ordre a bien été exécuté.</span>")
        self.stop_banner.setVisible(True)

    def _notify_stops(self) -> None:
        """Une fenêtre d'avertissement par stop touché et par jour (après une actualisation des cours)."""
        today = date.today().isoformat()
        fresh = [a for a in self.stop_alerts() if self.db.get_meta(f"stopalert_{a[0].id}", "") != today]
        if not fresh:
            return
        lines = []
        for tr, p, cur, low in fresh:
            lines.append(f"• {p.name} ({p.envelope}) : {self._stop_text(tr, cur, low)}")
            self.db.set_meta(f"stopalert_{tr.id}", today)
        QMessageBox.warning(self, "Stop de l'Airbag touché", "\n".join(lines)
                            + "\n\nLe logiciel ne passe aucun ordre : vérifie chez ton courtier que la vente a bien eu lieu "
                              "(ou que le stop était bien placé), puis saisis la vente avec « Vendre » si elle a été exécutée.")

    def _fill_kpis(self, s: calc.Summary) -> None:
        self.k_value.set(eur(s.value, 0), f"dont espèces {eur(s.cash, 0)}" if abs(s.cash) > 0.5 else "", exact=s.value)
        self.k_invested.set(eur(s.net_invested, 0), "argent sorti de ta poche", exact=s.net_invested)
        gp = f"{arrow(s.gain)}{pct(s.gain_pct)}" if s.gain_pct is not None else ""
        self.k_gain.set(eur(s.gain, 0, sign=True), gp, tone(s.gain), exact=s.gain, sign=True)
        if s.irr is None:
            self.k_irr.set("—", "pas assez de recul", theme.T.ink, "Le TRI nécessite au moins une sortie et une entrée d'argent à des dates différentes.")
        elif s.span_days < 30:
            self.k_irr.set("n.s.", f"seulement {s.span_days} j de recul", theme.T.ink,
                           "Annualiser sur moins d'un mois donnerait un chiffre trompeur.")
        else:
            yrs, months = s.span_days // 365, (s.span_days % 365) // 30
            span = (f"sur {yrs} an{'s' if yrs > 1 else ''}" + (f" {months} mois" if months else "")) if yrs else f"sur {max(1, s.span_days // 30)} mois"
            self.k_irr.set(pct(s.irr), f"{arrow(s.irr)}{span}".strip(), tone(s.irr),
                           "Taux de rentabilité interne annualisé (équivalent de la fonction XIRR d'Excel).")
        pct_l = (s.latent / sum(p.cost for p in s.positions)) if sum(p.cost for p in s.positions) > 1 else None
        self.k_latent.set(eur(s.latent, 0, sign=True), f"{arrow(s.latent)}{pct(pct_l)}" if pct_l is not None else "", tone(s.latent),
                          "Écart entre la valeur actuelle des titres détenus et leur prix de revient.", exact=s.latent, sign=True)
        self.k_real.set(eur(s.realized + s.dividends, 0, sign=True), f"réalisé {eur(s.realized, 0)} · divid. {eur(s.dividends, 0)}",
                        tone(s.realized + s.dividends), exact=s.realized + s.dividends, sign=True)

    def _stop_item(self, p, stops: dict, env_names: dict) -> NumItem:
        """Cellule « Stop (Airbag) » : stop du dernier achat préparé dans l'Airbag pour cet actif (et cette enveloppe)."""
        tr = self._stop_trade(p, stops, env_names)
        if tr is None:
            return NumItem("—", -1e18)
        cur = self._native_now(p)
        gap = (tr.stop - cur) / cur if cur else None
        low = self._stored_low(tr.id)
        touched = (cur is not None and cur <= tr.stop) or (low is not None and low[0] <= tr.stop)
        text = native(tr.stop, tr.currency) if tr.currency != "EUR" else eur(tr.stop)
        it = NumItem(("⚠ " if touched else "") + text + (f"  ({pct(gap, 1)})" if gap is not None else ""), tr.stop,
                     theme.T.bad, bold=touched)
        it.setToolTip(f"Stop prévu dans l'Airbag pour l'achat du {tr.executed.strftime('%d/%m/%Y')} ({tr.label}) : "
                      f"target {native(tr.target, tr.currency) if tr.currency != 'EUR' else eur(tr.target)}. "
                      + (f"Plus bas depuis l'achat : {native(low[0], tr.currency) if tr.currency != 'EUR' else eur(low[0])} "
                         f"le {low[1].strftime('%d/%m/%Y')}. " if low else "")
                      + "Rappel : le logiciel ne place aucun ordre, le stop se règle chez ton courtier.")
        return it

    def _on_merge_toggled(self, on: bool) -> None:
        self.db.set_meta("regrouper_positions", "1" if on else "0")
        self.reload()

    def _fill_positions(self, s: calc.Summary) -> None:
        t = self.pos_table
        self.chk_merge.setVisible(self.scope is None)   # sans objet pour une seule enveloppe
        rows = s.positions if (self.scope is None and self.chk_merge.isChecked()) else s.positions_by_env
        if self.chk_dots.isChecked():                   # filtre « Pastilles seulement »
            rows = [p for p in rows if any(stats.turned_green(self.db, p.asset_id))]
        if self.chk_mm.isChecked():                     # filtre « Signal MM seulement »
            rows = [p for p in rows if self._mm(p.asset_id).ok]
        if self.chk_reb.isChecked():                    # filtre « Rebond MM seulement »
            rows = [p for p in rows if self._reb(p.asset_id).ok]
        self._apply_pos_columns()
        t.setSortingEnabled(False)
        t.begin_fill()
        t.setRowCount(len(rows))
        # poids = part de la valeur de l'enveloppe, liquidités comprises (en vue globale : du patrimoine total)
        today = date.today()
        env_cash = {e.name: calc.compute_state(self.ops_by_env[e.id], e.track_cash, today).cash for e in self.envelopes()
                    if self._in_scope(e)}
        env_sec: dict[str, float] = {}
        for p in s.positions_by_env:
            env_sec[p.envelope] = env_sec.get(p.envelope, 0.0) + p.value
        env_total = {n: env_sec.get(n, 0.0) + max(0.0, c) for n, c in env_cash.items()}
        global_total = (s.securities + max(0.0, s.cash)) or 1.0
        by_env_rows = not (self.scope is None and self.chk_merge.isChecked())
        env_names = {e.id: e.name for e in self.envelopes()}
        stops = self._executed_stops()
        est = False
        for r, p in enumerate(rows):
            it = _item(p.name)
            it.setData(Qt.UserRole, p.asset_id)
            it.setData(Qt.UserRole + 1, p.envelope)          # nom de l'enveloppe (plusieurs si actifs regroupés)
            t.setItem(r, 0, it)
            env_it = _item(p.envelope)
            env_it.setToolTip(p.envelope)
            t.setItem(r, 1, env_it)
            t.setItem(r, 2, _item(p.ticker or "manuel"))
            t.setItem(r, 3, NumItem(qty_fmt(p.qty), p.qty))
            t.setItem(r, 4, NumItem(eur(p.pru), p.pru))
            price_txt = eur(p.price) + (" *" if p.estimated else "")
            if p.currency != "EUR" and p.native_price is not None and not p.estimated:
                price_txt += f"  ({native(p.native_price, p.currency)})"
            t.setItem(r, 5, NumItem(price_txt, p.price or 0))
            t.setItem(r, 6, NumItem(eur(p.value), p.value, bold=True))
            t.setItem(r, 7, NumItem(f"{arrow(p.pnl)}{eur(p.pnl, sign=True)}", p.pnl, tone(p.pnl)))
            t.setItem(r, 8, NumItem(f"{arrow(p.pnl_pct)}{pct(p.pnl_pct)}" if p.pnl_pct is not None else "—", p.pnl_pct or 0, tone(p.pnl_pct)))
            den = (env_total.get(p.envelope) or global_total) if (by_env_rows and self.scope is None) else global_total
            t.setItem(r, 9, NumItem(pct(p.value / den, 1, sign=False), p.value / den))
            # colonnes facultatives
            day = stats.day_change(self.db, p.asset_id)
            di = NumItem(f"{arrow(day)}{pct(day)}" if day is not None else "—", day if day is not None else -1e18, tone(day))
            di.setToolTip("Variation du dernier cours par rapport à la clôture précédente (devise de cotation)")
            t.setItem(r, 10, di)
            target, gap = stats.target_gap(self.db, p.asset_id)
            ti = NumItem(native(target, p.currency) if target else "—", target or -1e18)
            ti.setToolTip("Double-clique pour saisir ou modifier l'objectif de cours")
            t.setItem(r, 11, ti)
            t.setItem(r, 12, NumItem(f"{arrow(gap)}{pct(gap)}" if gap is not None else "—", gap if gap is not None else -1e18, tone(gap)))
            p1, perf, diff, level = stats.trend(self.db, p.asset_id)
            lref, lyrs = stats.long_ref(self.db, p.asset_id)
            p3y = stats.perf_3y_annualized(self.db, p.asset_id)
            sym, col = TREND_STYLE.get(level, ("", None))
            g3, g1 = stats.turned_green(self.db, p.asset_id)
            t1 = NumItem(_dot(g1) + (f"{pct(p1)}  {sym}".rstrip() if p1 is not None else "—"),
                         p1 if p1 is not None else -1e18, col() if col else None, bold=level in ("up2", "down2"))
            if p1 is not None and diff is not None:
                t1.setToolTip(f"1 an : {pct(p1)}  ·  {lyrs} ans : {pct(lref)}/an  ·  écart : {diff:+.1f} points".replace(".", ","))
            elif p1 is not None:
                t1.setToolTip("Pas de performance sur 5 ans disponible pour comparer (actif trop récent ou cours manuel).")
            else:
                t1.setToolTip("Performance du cours sur 12 mois (hors dividendes). Disponible après une actualisation des cours.")
            if g1 is not None:
                t1.setToolTip(t1.toolTip() + "\n" + _dot_tip(g1))
            t.setItem(r, 13, t1)
            pi = NumItem(f"{arrow(perf)}{pct(perf)}" if perf is not None else "—", perf if perf is not None else -1e18, tone(perf))
            pi.setToolTip("Performance annualisée du cours sur 5 ans, hors dividendes (indisponible si l'actif a moins de 5 ans)")
            t.setItem(r, 14, pi)
            raw3, ann3 = stats.perf_3m(self.db, p.asset_id)
            # mêmes règles de flèche et de couleur que « Perf. 1 an » : écart entre cette perf annualisée et celle de 5 ans
            level3 = stats.trend_level((ann3 - lref) * 100) if (ann3 is not None and lref is not None) else None
            diff3 = (ann3 - lref) * 100 if level3 else None
            sym3, col3 = TREND_STYLE.get(level3, ("", None))
            i3 = NumItem(_dot(g3) + (f"{pct(ann3)}  {sym3}".rstrip() if ann3 is not None else "—"),
                         ann3 if ann3 is not None else -1e18, col3() if col3 else None, bold=level3 in ("up2", "down2"))
            if ann3 is not None and diff3 is not None:
                i3.setToolTip(f"3 mois : {pct(raw3)}  →  annualisée : {pct(ann3)}/an  ·  {lyrs} ans : {pct(lref)}/an  ·  écart : {diff3:+.1f} points"
                              .replace(".", ","))
            elif ann3 is not None:
                i3.setToolTip(f"3 mois : {pct(raw3)}  →  annualisée : {pct(ann3)}/an  ·  pas de performance 3 ou 5 ans pour comparer")
            else:
                i3.setToolTip("Performance des 3 derniers mois, transposée en annualisée (cours seul, hors dividendes). "
                              "Disponible après une actualisation des cours.")
            if g3 is not None:
                i3.setToolTip(i3.toolTip() + "\n" + _dot_tip(g3, "/an"))
            t.setItem(r, 16, i3)
            p3i = NumItem(f"{arrow(p3y)}{pct(p3y)}" if p3y is not None else "—", p3y if p3y is not None else -1e18, tone(p3y))
            p3i.setToolTip("Performance annualisée du cours sur 3 ans, hors dividendes (indisponible si l'actif a moins de 3 ans)")
            t.setItem(r, 17, p3i)
            t.setItem(r, 18, roce_item(self.db, p.asset_id))
            t.setItem(r, 19, self._stop_item(p, stops, env_names))
            raw1m, ann1m = stats.perf_1m(self.db, p.asset_id)
            level1m = stats.trend_level((ann1m - lref) * 100) if (ann1m is not None and lref is not None) else None
            sym1m, col1m = TREND_STYLE.get(level1m, ("", None))
            i1m = NumItem(f"{pct(ann1m)}  {sym1m}".rstrip() if ann1m is not None else "—",
                          ann1m if ann1m is not None else -1e18, col1m() if col1m else None, bold=level1m in ("up2", "down2"))
            if ann1m is not None and level1m:
                i1m.setToolTip(f"1 mois : {pct(raw1m)}  →  annualisée : {pct(ann1m)}/an  ·  {lyrs} ans : {pct(lref)}/an  ·  "
                               f"écart : {(ann1m - lref) * 100:+.1f} points".replace(".", ","))
            elif ann1m is not None:
                i1m.setToolTip(f"1 mois : {pct(raw1m)}  →  annualisée : {pct(ann1m)}/an  ·  pas de performance 3 ou 5 ans pour comparer")
            else:
                i1m.setToolTip("Performance du dernier mois, transposée en annualisée (cours seul, hors dividendes). "
                               "Indisponible si l'historique des cours ne remonte pas à un mois (actif récent).")
            t.setItem(r, 20, i1m)
            t.setItem(r, 21, self._mm_item(p.asset_id))
            t.setItem(r, 22, self._reb_item(p.asset_id))
            sec = self.db.classification(p.asset_id).get("secteur")
            si = _item(alloc.short(sec))
            si.setToolTip(alloc.describe(sec) if sec else "Non classé : onglet Répartition ou fiche de l'actif")
            t.setItem(r, 15, si)
            est = est or p.estimated
        t.setSortingEnabled(True)
        t.end_fill()
        t.caps[1] = 190          # « Enveloppe » : plusieurs noms → tronqué (info-bulle = texte complet)
        t.fit()
        hint = ("* pas de cours disponible : valorisé au prix de revient. Utilise « Saisir un cours… » ou renseigne le ticker."
                if est else "")
        if s.cash > 0.5:
            hint = (hint + "   " if hint else "") + f"Liquidités : {eur(s.cash, 0)} ({pct(s.cash / global_total, 1, sign=False)} de la valeur totale)"
        self.pos_hint.setText(hint)

    def _fill_ops(self, envs: list[Envelope]) -> None:
        t = self.op_table
        t.setSortingEnabled(False)
        t.begin_fill()
        names = {e.id: e.name for e in envs}
        assets = {a.id: a for a in self.db.assets()}
        ids = {e.id for e in envs}
        ops = [o for o in self.db.operations() if o.envelope_id in ids and (self.scope is None or o.envelope_id == self.scope)]
        ops.sort(key=lambda o: (o.date, o.id), reverse=True)
        t.setRowCount(len(ops))
        t.setColumnHidden(1, self.scope is not None)
        for r, o in enumerate(ops):
            a = assets.get(o.asset_id) if o.asset_id else None
            trade = o.kind in ("achat", "vente")
            pru_fix = o.kind == "correction_pru"
            d = NumItem(o.date.strftime("%d/%m/%Y"), o.date.toordinal())
            d.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            d.setData(Qt.UserRole, o.id)
            t.setItem(r, 0, d)
            t.setItem(r, 1, _item(names.get(o.envelope_id, "?")))
            t.setItem(r, 2, _item(KIND_LABELS[o.kind].split(" (")[0]))
            t.setItem(r, 3, _item(a.name if a else ""))
            t.setItem(r, 4, NumItem(qty_fmt(o.quantity) if trade else "", o.quantity))
            if trade:
                cur = a.currency if a else "EUR"
                t.setItem(r, 5, NumItem(f"{fmt_num(o.price, 4).rstrip('0').rstrip(',')} {cur}", o.price))
                t.setItem(r, 6, NumItem(eur(o.fees) if o.fees else "", o.fees))
                gross = o.gross_eur
                total = gross + o.fees if o.kind == "achat" else gross - o.fees
                t.setItem(r, 7, NumItem(eur(-total if o.kind == "achat" else total, sign=True), total))
            elif pru_fix:           # PRU imposé : affiché dans la colonne prix, aucun montant
                t.setItem(r, 5, NumItem(eur(o.price * o.fx), o.price * o.fx))
                t.setItem(r, 6, NumItem("", 0))
                t.setItem(r, 7, NumItem("", 0))
            else:
                for c in (5, 6):
                    t.setItem(r, c, NumItem("", 0))
                if o.kind == "regularisation":      # montant déjà signé
                    t.setItem(r, 7, NumItem(eur(o.amount, sign=True), o.amount))
                else:
                    sign = -1 if o.kind in ("retrait", "frais") else 1
                    t.setItem(r, 7, NumItem(eur(sign * o.amount, sign=True), o.amount))
        t.setSortingEnabled(True)
        t.end_fill()
        t.fit()

    def _fill_envelopes(self, envs: list[Envelope]) -> None:
        t = self.env_table
        t.setSortingEnabled(False)
        t.begin_fill()
        t.setRowCount(len(envs))
        items = []
        total_liquid = 0.0
        for r, e in enumerate(envs):
            s = calc.summarize([(e, self.ops_by_env[e.id])], self.book)
            it = _item(e.name)
            it.setData(Qt.UserRole, e.id)
            t.setItem(r, 0, it)
            t.setItem(r, 1, _item(e.kind))
            t.setItem(r, 2, NumItem(eur(s.value, 0), s.value, bold=True))
            t.setItem(r, 3, NumItem(eur(s.net_invested, 0), s.net_invested))
            t.setItem(r, 4, NumItem(f"{arrow(s.gain)}{eur(s.gain, 0, sign=True)}", s.gain, tone(s.gain)))
            t.setItem(r, 5, NumItem(f"{arrow(s.gain_pct)}{pct(s.gain_pct)}" if s.gain_pct is not None else "—", s.gain_pct or 0, tone(s.gain_pct)))
            irr_txt = "—" if s.irr is None else ("n.s." if s.span_days < 30 else f"{arrow(s.irr)}{pct(s.irr)}")
            t.setItem(r, 6, NumItem(irr_txt, s.irr or 0, tone(s.irr) if s.span_days >= 30 else theme.T.ink))
            # liquidités = espèces + fonds en euros + actifs classés « Liquidités » (réserve pour acheter des UC, etc.)
            fonds, autres, unclass = alloc.liquid_split(
                [(p.asset_id, p.value) for p in s.positions], {p.asset_id: self.db.classification(p.asset_id) for p in s.positions})
            liquid = max(s.cash, 0.0) + fonds + autres
            share = liquid / s.value if s.value > 0 else None
            total_liquid += liquid
            lt = NumItem(eur(liquid, 0), liquid)
            lt.setToolTip(f"Espèces : {eur(s.cash, 0)}\nFonds en euros : {eur(fonds, 0)}\nActifs classés « Liquidités » : {eur(autres, 0)}"
                          + (f"\n{unclass} actif(s) sans classe d'actifs (non comptés : voir Répartition)" if unclass else ""))
            t.setItem(r, 7, lt)
            t.setItem(r, 8, NumItem(pct(share, 1, sign=False) if share is not None else "—", share or 0))
            items.append((e.name, s.value, theme.T.series[r % len(theme.T.series)]))
        self.env_hint.setText("Double-clique sur une ligne pour ouvrir l'enveloppe.   Liquidités = espèces + fonds en euros + actifs "
                              f"classés « Liquidités » ; total : {eur(total_liquid, 0)}.")
        t.setSortingEnabled(True)
        t.end_fill()
        self._apply_env_columns()
        t.fit()
        self.alloc.set_items(items)

    def reload_chart(self, scoped=None) -> None:
        if scoped is None:
            scoped = [(e, self.ops_by_env[e.id]) for e in self.envelopes() if self._in_scope(e)]
        hist = calc.history(scoped, self.book)
        if self.range_days and hist:
            cutoff = date.today() - timedelta(days=self.range_days)
            hist = [h for h in hist if h[0] >= cutoff]
        self.chart.set_series([
            {"name": "Valeur", "color": theme.T.series[0], "points": [(d, v) for d, v, _ in hist]},
            {"name": "Net investi", "color": theme.T.series[1], "points": [(d, i) for d, _, i in hist]},
        ])

    # ------------------------------------------------------------ actions : enveloppes
    def new_envelope(self) -> None:
        dlg = EnvelopeDialog(self)
        if dlg.exec():
            eid = self.db.add_envelope(*dlg.values())
            self.reload_sidebar(select=eid)
            self.reload()

    def edit_envelope(self) -> None:
        env = next((e for e in self.envelopes() if e.id == self.scope), None)
        if not env:
            return
        dlg = EnvelopeDialog(self, env)
        if dlg.exec():
            self.db.update_envelope(env.id, *dlg.values())
            self.reload_sidebar(select=env.id)
            self.reload()

    def adjust_cash(self) -> None:
        env = next((e for e in self.envelopes() if e.id == self.scope), None)
        if not env or not env.track_cash:
            return
        dlg = CashAdjustDialog(self, self.db, env)
        if dlg.exec():
            self.db.add_operation(dlg.operation())
            self.after_data_change()

    def adjust_pru(self, row: Optional[int] = None) -> None:
        r = self.pos_table.currentRow() if row is None else row
        if r < 0 or r >= self.pos_table.rowCount():
            QMessageBox.information(self, "Corriger le PRU", "Sélectionne d'abord la ligne (l'actif) dont tu veux corriger le PRU.")
            return
        aid = self.pos_table.item(r, 0).data(Qt.UserRole)
        env_txt = self.pos_table.item(r, 1).text()
        envs = self.envelopes()
        env_id = next((e.id for e in envs if e.name == env_txt), None)
        dlg = PruAdjustDialog(self, self.db, envs, aid, env_id)
        if dlg.env.count() == 0:
            QMessageBox.information(self, "Corriger le PRU", "Cet actif n'est détenu dans aucune enveloppe.")
            return
        if dlg.exec():
            self.db.add_operation(dlg.operation())
            self.after_data_change()

    def delete_envelope(self) -> None:
        env = next((e for e in self.envelopes() if e.id == self.scope), None)
        if not env:
            return
        n = len(self.db.operations(env.id))
        nt = len(self.db.airbag_trades(env.id))
        extra = f" et ses {nt} projet(s) de trade (onglet Airbag)" if nt else ""
        if QMessageBox.question(self, "Supprimer l'enveloppe",
                                f"Supprimer « {env.name} », ses {n} opération(s){extra} ? Cette action est définitive.") == QMessageBox.Yes:
            self.db.delete_envelope(env.id)
            self.reload_sidebar()
            self.reload()

    # ------------------------------------------------------------ actions : opérations
    def _selected_op_id(self) -> Optional[int]:
        r = self.op_table.currentRow()
        return self.op_table.item(r, 0).data(Qt.UserRole) if r >= 0 else None

    def add_operation(self) -> None:
        envs = self.envelopes()
        if not envs:
            QMessageBox.information(self, "Aucune enveloppe", "Crée d'abord une enveloppe.")
            return
        before = self._assets_snapshot()
        dlg = OperationDialog(self, self.db, envs, default_env=self.scope)
        if dlg.exec():
            self.db.add_operation(dlg.operation())
            self.after_data_change()
        self._refresh_changed_assets(before)

    def _row_asset(self, table) -> tuple[Optional[int], Optional[int]]:
        """(actif, enveloppe) de la ligne sélectionnée d'un tableau d'actifs ; None si aucune ligne n'est sélectionnée."""
        r = table.currentRow()
        if r < 0 or not table.selectionModel().isRowSelected(r, table.rootIndex()):
            return None, None
        it = table.item(r, 1 if table is self.sold_table else 0)
        if it is None:
            return None, None
        aid = it.data(Qt.UserRole)
        env = None
        if table is self.sold_table:
            env = table.item(r, 2).data(Qt.UserRole)
        elif table is self.pos_table:
            name = table.item(r, 0).data(Qt.UserRole + 1)
            env = next((e.id for e in self.envelopes() if e.name == name), None)
        return aid, env

    def trade_selected(self, table, kind: str) -> None:
        """Boutons Acheter / Vendre : saisie d'opération préremplie avec l'actif sélectionné."""
        aid, env = self._row_asset(table)
        if aid is None:
            QMessageBox.information(self, "Sélection", "Sélectionne d'abord la ligne d'un actif dans le tableau.")
            return
        envs = self.envelopes()
        if not envs:
            QMessageBox.information(self, "Aucune enveloppe", "Crée d'abord une enveloppe.")
            return
        before = self._assets_snapshot()
        dlg = OperationDialog(self, self.db, envs, default_env=self.scope if self.scope is not None else env,
                              preset_kind=kind, preset_asset=aid)
        if dlg.exec():
            self.db.add_operation(dlg.operation())
            self.after_data_change()
        self._refresh_changed_assets(before)

    def airbag_for(self, table) -> None:
        aid, _env = self._row_asset(table)
        if aid is None:
            QMessageBox.information(self, "Sélection", "Sélectionne d'abord la ligne d'un actif dans le tableau.")
            return
        self.tabs.setCurrentWidget(self.airbag_tab)
        self.airbag_tab.set_asset(aid)

    def edit_operation(self) -> None:
        oid = self._selected_op_id()
        if oid is None:
            return
        op = next((o for o in self.db.operations() if o.id == oid), None)
        if not op:
            return
        if op.kind == "correction_pru":
            dlg = PruAdjustDialog(self, self.db, self.envelopes(), op.asset_id, op.envelope_id, op)
        elif op.kind == "regularisation":
            env = next((e for e in self.envelopes() if e.id == op.envelope_id), None)
            dlg = CashAdjustDialog(self, self.db, env, op)
        else:
            dlg = OperationDialog(self, self.db, self.envelopes(), op)
        before = self._assets_snapshot()
        if dlg.exec():
            self.db.update_operation(dlg.operation())
            self.after_data_change()
        self._refresh_changed_assets(before)

    def duplicate_operation(self) -> None:
        """Nouvelle opération pré-remplie avec la ligne sélectionnée (idéal pour un DCA) : on change la date, on vérifie, on enregistre."""
        oid = self._selected_op_id()
        if oid is None:
            QMessageBox.information(self, "Sélection", "Sélectionne d'abord l'opération à dupliquer dans le tableau.")
            return
        op = next((o for o in self.db.operations() if o.id == oid), None)
        if not op:
            return
        if op.kind == "correction_pru":
            QMessageBox.information(self, "Dupliquer", "Une correction de PRU ne se duplique pas : utilise « Corriger le PRU… » dans Positions.")
            return
        if op.kind == "regularisation":
            QMessageBox.information(self, "Dupliquer", "Une régularisation ne se duplique pas : utilise « Corriger le solde espèces ».")
            return
        before = self._assets_snapshot()
        dlg = OperationDialog(self, self.db, self.envelopes(), op, copy=True)
        if dlg.exec():
            self.db.add_operation(dlg.operation())
            self.after_data_change()
        self._refresh_changed_assets(before)

    def delete_operation(self) -> None:
        oid = self._selected_op_id()
        if oid is None:
            return
        if QMessageBox.question(self, "Supprimer", "Supprimer cette opération ?") == QMessageBox.Yes:
            self.db.delete_operation(oid)
            self.after_data_change()

    def after_data_change(self) -> None:
        self.reload()
        # un nouvel actif avec ticker mais sans cours : on actualise automatiquement
        missing = [a for a in self.db.assets() if a.ticker and not self.db.last_price(a.id) and self.db.asset_in_use(a.id)]
        if missing:
            self.refresh_prices()

    # ------------------------------------------------------------ actifs vendus
    def _build_sold_tab(self) -> None:
        w = QWidget()
        vl = QVBoxLayout(w)
        self.sold_sum = QLabel("")
        self.sold_sum.setWordWrap(True)
        vl.addWidget(self.sold_sum)
        self.sold_table = _table(["Date vente", "Actif", "Enveloppe", "Qté vendue", "Prix de vente", "Valeur vendue",
                                  "Cours actuel", "Sauvé / loupé (€)", "Sauvé / loupé (%)", "Perf. 3 mois/an", "Perf. 1 an", "Perf. 5 ans/an", "Perf. 1 mois/an", "Signal MM", "Rebond MM"],
                                 stretch=1, left_cols=(0, 1, 2))
        self.sold_table.search_col = 1              # on tape le nom de l'actif (colonne 1), pas la date
        self.sold_table.itemDoubleClicked.connect(lambda _i: self.trade_selected(self.sold_table, "achat"))
        vl.addWidget(self.sold_table, 1)
        srow = QHBoxLayout()
        for text, fn, tip in (("Acheter", lambda: self.trade_selected(self.sold_table, "achat"),
                               "Racheter l'actif sélectionné : ouvre la saisie d'une opération d'achat."),
                              ("Airbag", lambda: self.airbag_for(self.sold_table),
                               "Préparer un trade sur l'actif sélectionné dans l'onglet Airbag.")):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(fn)
            srow.addWidget(b)
        bsc = QPushButton("Colonnes…")
        bsc.setToolTip("Choisir les colonnes affichées et leur ordre pour cet onglet.")
        bsc.clicked.connect(self.choose_sold_columns)
        srow.addWidget(bsc)
        srow.addStretch()
        vl.addLayout(srow)
        smrow = QHBoxLayout()                   # signal de moyennes mobiles : sur sa propre ligne pour ne pas élargir la fenêtre
        self.chk_mm_s = QCheckBox("Signal MM seulement")
        self.chk_mm_s.setToolTip("N'afficher que les ventes dont l'actif a aujourd'hui un signal de moyennes mobiles "
                                 "(MM longue descendante et MM courte qui croise à la hausse la MM moyenne) : "
                                 "des candidats à un rachat.")
        self.chk_mm_s.toggled.connect(lambda _on: self.reload())
        smrow.addWidget(self.chk_mm_s)
        self.chk_reb_s = QCheckBox("Rebond MM seulement")
        self.chk_reb_s.setToolTip("N'afficher que les ventes dont l'actif présente aujourd'hui un rebond de la moyenne courte sur la moyenne moyenne "
                                  "(sans croisement à la baisse) : des candidats à un rachat.")
        self.chk_reb_s.toggled.connect(lambda _on: self.reload())
        smrow.addWidget(self.chk_reb_s)
        b_mms = QPushButton("Réglages MM…")
        b_mms.clicked.connect(self.mm_settings)
        smrow.addWidget(b_mms)
        smrow.addWidget(self._mm_history_button())
        smrow.addStretch()
        vl.addLayout(smrow)
        h = QLabel("Sauvé / loupé : on compare ce que tu as encaissé à ce que vaudraient aujourd'hui les mêmes titres. "
                   "Sauvé (vert) : le cours a baissé depuis ta vente, tu as bien fait de vendre. "
                   "Loupé (rouge) : le cours a monté depuis, tu aurais gagné plus en gardant. "
                   "Dividendes et frais non pris en compte. Les performances sont celles du cours de l'actif.")
        h.setObjectName("hint")
        h.setWordWrap(True)
        vl.addWidget(h)
        self.tabs.addTab(w, "Actifs vendus")

    def _fill_sold(self, envs: list[Envelope]) -> None:
        t = self.sold_table
        t.setSortingEnabled(False)
        t.begin_fill()
        names = {e.id: e.name for e in envs}
        assets = {a.id: a for a in self.db.assets()}
        ids = {e.id for e in envs}
        sales = [o for o in self.db.operations() if o.kind == "vente" and o.asset_id in assets and o.envelope_id in ids
                 and (self.scope is None or o.envelope_id == self.scope)]
        sales.sort(key=lambda o: (o.date, o.id), reverse=True)
        if self.chk_mm_s.isChecked():
            sales = [o for o in sales if self._mm(o.asset_id).ok]
        if self.chk_reb_s.isChecked():
            sales = [o for o in sales if self._reb(o.asset_id).ok]
        t.setRowCount(len(sales))
        self._apply_sold_columns()
        today = date.today()
        tot_sold = tot_now = tot_saved = tot_missed = 0.0
        for r, o in enumerate(sales):
            a = assets[o.asset_id]
            sold = o.gross_eur
            cur = self.book.unit_price_eur(a.id, today) or 0.0
            now_val = o.quantity * cur
            diff = sold - now_val
            dpct = diff / now_val if now_val else None
            tot_sold += sold
            tot_now += now_val
            p1, p5, _d, _l = stats.trend(self.db, a.id)
            lref, yrs = stats.long_ref(self.db, a.id)
            t.setItem(r, 0, NumItem(o.date.strftime("%d/%m/%Y"), o.date.toordinal()))
            it_a = _item(a.name)
            it_a.setData(Qt.UserRole, a.id)
            t.setItem(r, 1, it_a)
            it_e = _item(names.get(o.envelope_id, ""))
            it_e.setData(Qt.UserRole, o.envelope_id)
            t.setItem(r, 2, it_e)
            t.setItem(r, 3, NumItem(qty_fmt(o.quantity), o.quantity))
            unit = o.price * o.fx
            t.setItem(r, 4, NumItem(eur(unit), unit))
            t.setItem(r, 5, NumItem(eur(sold), sold, bold=True))
            t.setItem(r, 6, NumItem(eur(cur), cur))
            word = "Sauvé" if diff >= 0 else "Loupé"
            if diff >= 0:
                tot_saved += diff
            else:
                tot_missed += -diff
            t.setItem(r, 7, NumItem(f"{arrow(diff)}{word} {eur(abs(diff))}", diff, tone(diff), bold=True))
            t.setItem(r, 8, NumItem(f"{word} {pct(abs(dpct), sign=False)}" if dpct is not None else "—",
                                    dpct if dpct is not None else -1e18, tone(dpct)))
            # perf 3 mois annualisée : mêmes flèches / couleurs que l'onglet Positions (écart avec la perf 5 ans)
            _r3, ann3 = stats.perf_3m(self.db, a.id)
            lv3 = stats.trend_level((ann3 - lref) * 100) if (ann3 is not None and lref is not None) else None
            sym3, col3 = TREND_STYLE.get(lv3, ("", None))
            i3 = NumItem(f"{pct(ann3)}  {sym3}".rstrip() if ann3 is not None else "—", ann3 if ann3 is not None else -1e18,
                         col3() if col3 else None, bold=lv3 in ("up2", "down2"))
            i3.setToolTip("Performance des 3 derniers mois transposée en annualisée (comparée à la perf 5 ans)")
            t.setItem(r, 9, i3)
            t.setItem(r, 10, NumItem(pct(p1) if p1 is not None else "—", p1 if p1 is not None else -1e18, tone(p1)))
            t.setItem(r, 11, NumItem(pct(p5) if p5 is not None else "—", p5 if p5 is not None else -1e18, tone(p5)))
            t.setItem(r, 12, self._perf1m_item(a.id, lref, yrs))
            t.setItem(r, 13, self._mm_item(a.id))
            t.setItem(r, 14, self._reb_item(a.id))
        t.setSortingEnabled(True)
        t.end_fill()
        t.fit()
        if not sales:
            self.sold_sum.setText("Aucune vente enregistrée pour le moment.")
        else:
            d = tot_saved - tot_missed
            net = (f"Bilan net : {eur(abs(d), 0)} sauvé" if d >= 0 else f"Bilan net : {eur(abs(d), 0)} loupé")
            self.sold_sum.setText(f"{len(sales)} vente(s) · vendu {eur(tot_sold, 0)} · vaudrait {eur(tot_now, 0)} aujourd'hui · "
                                  f"sauvé {eur(tot_saved, 0)} · loupé {eur(tot_missed, 0)} · {net}.")

    # ------------------------------------------------------------ listes de surveillance
    def _build_watch_tab(self) -> None:
        w = QWidget()
        vl = QVBoxLayout(w)
        top = QHBoxLayout()
        top.addWidget(QLabel("Liste :"))
        self.watch_combo = QComboBox()
        self.watch_combo.setMinimumWidth(220)
        self.watch_combo.currentIndexChanged.connect(lambda _i: self._fill_watch())
        top.addWidget(self.watch_combo)
        for text, fn in (("Nouvelle liste…", self.watch_new), ("Renommer…", self.watch_rename),
                         ("Supprimer la liste", self.watch_delete)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            top.addWidget(b)
        top.addStretch()
        self.btn_watch_add = QPushButton("Ajouter un actif…")
        self.btn_watch_add.clicked.connect(self.watch_add_asset)
        self.btn_watch_remove = QPushButton("Retirer de la liste")
        self.btn_watch_remove.clicked.connect(self.watch_remove_asset)
        top.addWidget(self.btn_watch_add)
        top.addWidget(self.btn_watch_remove)
        vl.addLayout(top)
        self.btn_watch_buy = QPushButton("Acheter")
        self.btn_watch_buy.setToolTip("Acheter l'actif sélectionné : ouvre la saisie d'une opération d'achat "
                                      "(en vue globale, choisis l'enveloppe dans la fenêtre).")
        self.btn_watch_buy.clicked.connect(lambda: self.trade_selected(self.watch_table, "achat"))
        self.btn_watch_airbag = QPushButton("Airbag")
        self.btn_watch_airbag.setToolTip("Préparer un trade sur l'actif sélectionné dans l'onglet Airbag.")
        self.btn_watch_airbag.clicked.connect(lambda: self.airbag_for(self.watch_table))
        self.watch_table = _table(["Actif", "Ticker", "Secteur", "Cours", "Var. veille", "Perf. 3 mois/an", "Perf. 1 an",
                                   "Perf. 3 ans/an", "Perf. 5 ans/an", "Objectif", "Écart objectif", "ROCE", "Perf. 1 mois/an", "Signal MM", "Rebond MM"],
                                   stretch=0, left_cols=(0, 1, 2))
        self.watch_table.horizontalHeader().moveSection(12, 5)      # « Perf. 1 mois/an » s'affiche juste avant « Perf. 3 mois/an »
        self.watch_table.setContextMenuPolicy(Qt.NoContextMenu)
        self.watch_table.itemDoubleClicked.connect(self._on_watch_double_click)
        vl.addWidget(self.watch_table, 1)
        self.watch_hint = QLabel("Actions et ETF que tu veux suivre sans les détenir. Les cours sont mis à jour avec ceux de tes "
                                 "autres actifs (bouton « Actualiser les cours »). Les performances sont celles du cours, "
                                 "hors dividendes ; les flèches comparent chaque période à la performance 5 ans (ou 3 ans si l'actif a moins de 5 ans).")
        self.watch_hint.setObjectName("hint")
        self.watch_hint.setWordWrap(True)
        vl.addWidget(self.watch_hint)
        wrow = QHBoxLayout()
        wrow.addWidget(self.btn_watch_buy)
        wrow.addWidget(self.btn_watch_airbag)
        wrow.addStretch()
        vl.addLayout(wrow)
        wmrow = QHBoxLayout()                   # signal MM : sur sa propre ligne pour ne pas élargir la fenêtre
        self.chk_mm_w = QCheckBox("Signal MM seulement")
        self.chk_mm_w.setToolTip("N'afficher que les actifs dont la moyenne mobile longue descend et dont la moyenne courte vient de croiser "
                                 "à la hausse la moyenne moyenne.")
        self.chk_mm_w.toggled.connect(lambda _on: self._fill_watch())
        wmrow.addWidget(self.chk_mm_w)
        self.chk_reb_w = QCheckBox("Rebond MM seulement")
        self.chk_reb_w.setToolTip("N'afficher que les actifs dont la moyenne courte s'est rapprochée de la moyenne moyenne sans la croiser "
                                  "à la baisse, puis remonte.")
        self.chk_reb_w.toggled.connect(lambda _on: self._fill_watch())
        wmrow.addWidget(self.chk_reb_w)
        b_mmw = QPushButton("Réglages MM…")
        b_mmw.clicked.connect(self.mm_settings)
        wmrow.addWidget(b_mmw)
        wmrow.addWidget(self._mm_history_button())
        wmrow.addStretch()
        vl.addLayout(wmrow)
        self.tabs.addTab(w, "Listes")

    def _current_watch(self) -> Optional[int]:
        return self.watch_combo.currentData()

    def _fill_watch(self) -> None:
        combo = self.watch_combo
        lists = self.db.watchlists()
        keep = combo.currentData()
        combo.blockSignals(True)
        combo.clear()
        for lid, name in lists:
            combo.addItem(name, lid)
        i = combo.findData(keep)
        combo.setCurrentIndex(i if i >= 0 else 0)
        combo.blockSignals(False)
        lid = self._current_watch()
        has = lid is not None
        for b in (self.btn_watch_add, self.btn_watch_remove):
            b.setEnabled(has)
        t = self.watch_table
        t.setSortingEnabled(False)
        t.begin_fill()
        assets = self.db.watch_assets(lid) if has else []
        if self.chk_mm_w.isChecked():
            assets = [a for a in assets if self._mm(a.id).ok]
        if self.chk_reb_w.isChecked():
            assets = [a for a in assets if self._reb(a.id).ok]
        t.setRowCount(len(assets))
        for r, a in enumerate(assets):
            p1, p5, _d, _l = stats.trend(self.db, a.id)
            p3y = stats.perf_3y_annualized(self.db, a.id)
            lref, yrs = stats.long_ref(self.db, a.id)
            sec = self.db.classification(a.id).get("secteur")
            it = _item(a.name)
            it.setData(Qt.UserRole, a.id)
            t.setItem(r, 0, it)
            t.setItem(r, 1, _item(a.ticker or "—"))
            si = _item(alloc.short(sec))
            si.setToolTip(alloc.describe(sec) if sec else "Non classé : Outils › Mes actifs › Modifier")
            t.setItem(r, 2, si)
            lp = self.db.last_price(a.id)
            t.setItem(r, 3, NumItem(f"{fmt_num(lp[1], 2)} {a.currency}" if lp else "—", lp[1] if lp else -1e18))
            day = stats.day_change(self.db, a.id)
            t.setItem(r, 4, NumItem(f"{arrow(day)}{pct(day, sign=True)}" if day is not None else "—",
                                    day if day is not None else -1e18, tone(day)))
            _r3, ann3 = stats.perf_3m(self.db, a.id)
            lv3 = stats.trend_level((ann3 - lref) * 100) if (ann3 is not None and lref is not None) else None
            sym3, col3 = TREND_STYLE.get(lv3, ("", None))
            g3, g1 = stats.turned_green(self.db, a.id)
            i3 = NumItem(_dot(g3) + (f"{pct(ann3)}  {sym3}".rstrip() if ann3 is not None else "—"),
                         ann3 if ann3 is not None else -1e18, col3() if col3 else None, bold=lv3 in ("up2", "down2"))
            if g3 is not None:
                i3.setToolTip(_dot_tip(g3, "/an"))
            t.setItem(r, 5, i3)
            lv1 = stats.trend_level((p1 - lref) * 100) if (p1 is not None and lref is not None) else None
            sym1, col1 = TREND_STYLE.get(lv1, ("", None))
            i1 = NumItem(_dot(g1) + (f"{pct(p1)}  {sym1}".rstrip() if p1 is not None else "—"),
                         p1 if p1 is not None else -1e18, col1() if col1 else None, bold=lv1 in ("up2", "down2"))
            if g1 is not None:
                i1.setToolTip(_dot_tip(g1))
            t.setItem(r, 6, i1)
            t.setItem(r, 7, NumItem(pct(p3y) if p3y is not None else "—", p3y if p3y is not None else -1e18, tone(p3y)))
            t.setItem(r, 8, NumItem(pct(p5) if p5 is not None else "—", p5 if p5 is not None else -1e18, tone(p5)))
            target, gap = stats.target_gap(self.db, a.id)
            ti = NumItem(native(target, a.currency) if target else "—", target or -1e18)
            ti.setToolTip("Double-clique pour saisir ou modifier l'objectif de cours")
            t.setItem(r, 9, ti)
            gi = NumItem(f"{arrow(gap)}{pct(gap)}" if gap is not None else "—", gap if gap is not None else -1e18, tone(gap))
            gi.setToolTip("Hausse (ou baisse) à réaliser depuis le cours actuel pour atteindre l'objectif")
            t.setItem(r, 10, gi)
            t.setItem(r, 11, roce_item(self.db, a.id))
            t.setItem(r, 12, self._perf1m_item(a.id, lref, yrs))
            t.setItem(r, 13, self._mm_item(a.id))
            t.setItem(r, 14, self._reb_item(a.id))
        t.setSortingEnabled(True)
        t.end_fill()
        t.fit()
        if not lists:
            self.watch_hint.setText("Aucune liste pour le moment : clique sur « Nouvelle liste… » pour en créer une "
                                    "(ex. « À surveiller », « ETF monde »).")
        elif not assets:
            self.watch_hint.setText("Liste vide : clique sur « Ajouter un actif… » (recherche par nom, ISIN ou ticker Yahoo).")
        else:
            self.watch_hint.setText("Les cours sont mis à jour avec ceux de tes autres actifs (bouton « Actualiser les cours »). "
                                    "Performances du cours, hors dividendes ; les flèches comparent chaque période à la perf. 5 ans.")

    def _ask_list_name(self, title: str, default: str = "") -> Optional[str]:
        name, ok = QInputDialog.getText(self, title, "Nom de la liste :", text=default)
        name = name.strip()
        if not ok or not name:
            return None
        if any(n.lower() == name.lower() and lid != self._current_watch() for lid, n in self.db.watchlists()):
            QMessageBox.information(self, "Nom déjà pris", "Une liste porte déjà ce nom.")
            return None
        return name

    def watch_new(self) -> None:
        name = self._ask_list_name("Nouvelle liste")
        if name:
            lid = self.db.add_watchlist(name)
            self._fill_watch()
            self.watch_combo.setCurrentIndex(self.watch_combo.findData(lid))

    def watch_rename(self) -> None:
        lid = self._current_watch()
        if lid is None:
            return
        name = self._ask_list_name("Renommer la liste", self.watch_combo.currentText())
        if name:
            self.db.rename_watchlist(lid, name)
            self._fill_watch()

    def watch_delete(self) -> None:
        lid = self._current_watch()
        if lid is None:
            return
        if QMessageBox.question(self, "Supprimer la liste", f"Supprimer la liste « {self.watch_combo.currentText()} » ? "
                                "Les actifs eux-mêmes ne sont pas supprimés de tes données.") == QMessageBox.Yes:
            self.db.delete_watchlist(lid)
            self._fill_watch()

    def watch_add_asset(self) -> None:
        lid = self._current_watch()
        if lid is None:
            return
        dlg = AssetDialog(self, db=self.db, search_provider=self.search_provider)
        dlg.setWindowTitle("Ajouter un actif à la liste")
        if not dlg.exec():
            return
        t, n, c = dlg.values()
        if not t.strip():
            QMessageBox.information(self, "Ticker nécessaire", "Pour suivre les cours d'un actif, renseigne son ticker Yahoo "
                                    "(ex. AIR.PA) : utilise la recherche.")
            return
        a = self.db.find_asset(ticker=t.strip())
        if a is None:
            aid = self.db.add_asset(t, n or t, c)
            if dlg.classif:
                self.db.set_classification(aid, dlg.classif)
        else:
            aid = a.id
            if dlg.classif and not self.db.classification(aid).get("secteur"):
                self.db.set_classification(aid, dlg.classif)
        self.db.watch_add(lid, aid)
        self.reload()
        self._start_refresh(only={aid})

    def _on_watch_double_click(self, item) -> None:
        if item.column() not in (9, 10):
            self.trade_selected(self.watch_table, "achat")          # double-clic ailleurs que sur l'objectif : acheter
            return
        aid = self.watch_table.item(item.row(), 0).data(Qt.UserRole)
        a = self.db.asset(aid)
        if a is None:
            return
        dlg = TargetDialog(self, a, self.db.target_price(aid))
        if dlg.exec():
            self.db.set_target_price(aid, dlg.value())
            self.reload()

    def watch_remove_asset(self) -> None:
        lid = self._current_watch()
        r = self.watch_table.currentRow()
        if lid is None or r < 0 or self.watch_table.item(r, 0) is None:
            QMessageBox.information(self, "Sélection", "Sélectionne d'abord l'actif à retirer dans le tableau.")
            return
        self.db.watch_remove(lid, self.watch_table.item(r, 0).data(Qt.UserRole))
        self._fill_watch()

    # ------------------------------------------------------------ répartition
    def _build_alloc_tab(self) -> None:
        w = QWidget()
        vl = QVBoxLayout(w)
        self.alloc_pies: dict[str, PieChart] = {}
        row = QHBoxLayout()
        row.setSpacing(28)
        for key, title, _presets in alloc.AXES:
            pie = PieChart(title)
            self.alloc_pies[key] = pie
            row.addWidget(pie, 1, Qt.AlignTop)
        box = QWidget()
        box.setLayout(row)
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setFrameShape(QFrame.NoFrame)
        sc.setWidget(box)
        sc.setMinimumHeight(320)
        sc.setMaximumHeight(380)
        vl.addWidget(sc)
        self.class_table = _table(["Actif", "Montant", "Classe d'actifs", "Zone géographique", "Secteur"],
                                  stretch=0, left_cols=(0, 2, 3, 4))
        self.class_table.itemDoubleClicked.connect(lambda it: self.classify_asset(self.class_table.item(it.row(), 0).data(Qt.UserRole)))
        vl.addWidget(self.class_table, 1)
        brow = QHBoxLayout()
        b = QPushButton("Classer l'actif sélectionné…")
        b.clicked.connect(self.classify_selected)
        brow.addWidget(b)
        b2 = QPushButton("Classer les actifs non classés, un par un…")
        b2.clicked.connect(self.classify_unclassified)
        brow.addWidget(b2)
        self.btn_auto = QPushButton("Classer avec Yahoo / l'IA…")
        self.btn_auto.setToolTip("Propose un classement pour les actifs incomplets : Yahoo d'abord, puis l'IA (clé Gemini) pour le reste. "
                                 "Tu valides avant l'enregistrement.")
        self.btn_auto.clicked.connect(self.auto_classify)
        brow.addWidget(self.btn_auto)
        brow.addStretch()
        self.alloc_hint = QLabel("Double-clique sur un actif pour le classer. Les espèces comptent dans « Liquidités ».")
        self.alloc_hint.setObjectName("hint")
        brow.addWidget(self.alloc_hint)
        vl.addLayout(brow)
        self.tabs.addTab(w, "Répartition")

    def _fill_alloc(self, s: calc.Summary) -> None:
        pos = s.positions
        items = [(p.asset_id, p.value) for p in pos]
        classif = alloc.load_all(self.db, [a for a, _ in items])
        for key, pie in self.alloc_pies.items():
            pie.set_items(alloc.breakdown(items, classif, key, cash=s.cash))
        t = self.class_table
        t.setSortingEnabled(False)
        t.begin_fill()
        t.setRowCount(len(pos))
        for r, p in enumerate(pos):
            it = _item(p.name)
            it.setData(Qt.UserRole, p.asset_id)
            t.setItem(r, 0, it)
            t.setItem(r, 1, NumItem(eur(p.value, 0), p.value, bold=True))
            cl = classif.get(p.asset_id, {})
            for c, (key, _t, _p) in enumerate(alloc.AXES, start=2):
                txt = alloc.describe(cl.get(key))
                ci = _item(txt, theme.T.ink3 if txt == "—" else None)
                ci.setToolTip(txt)
                t.setItem(r, c, ci)
        t.setSortingEnabled(True)
        t.end_fill()

    # ------------------------------------------------------------ classement automatique (Yahoo + IA)
    def ai_settings(self) -> None:
        cfg = {"provider": self.db.get_meta("ai_provider", "gemini"), "order": self.db.get_meta("ai_order", "")}
        for prov in autoclass.PROVIDERS:
            cfg[f"{prov}_key"] = self.db.get_meta(f"{prov}_key", "")
            cfg[f"{prov}_model"] = self.db.get_meta(f"{prov}_model", "")
        dlg = AiSettingsDialog(self, cfg)
        if dlg.exec():
            new = dlg.values()
            for k, v in new.items():
                self.db.set_meta({"provider": "ai_provider", "order": "ai_order"}.get(k, k), v)
            has_key = bool(autoclass.ai_chain(self.db))
            self.statusBar().showMessage("Réglages IA enregistrés." if has_key else "Aucune IA utilisable (clé manquante ou « Aucune IA ») : seul Yahoo sera utilisé.", 5000)

    def auto_classify(self) -> None:
        if getattr(self, "classify_worker", None) and self.classify_worker.isRunning():
            return
        ids = [p.asset_id for p in self.summary.positions
               if autoclass.missing_axes(self.db.classification(p.asset_id))]
        if not ids:
            QMessageBox.information(self, "Classement", "Tous les actifs de cette vue sont déjà classés.")
            return
        chain = autoclass.ai_chain(self.db, getattr(self, "ai_class_provider", None))
        txt = f"{len(ids)} actif(s) à classer. Yahoo Finance est interrogé d'abord."
        if chain:
            names = " puis ".join(c[0] for c in chain)
            txt += ("\nPour ceux que Yahoo ne sait pas classer, leur nom et leur ticker seront envoyés à l'IA : " + names + ". "
                    "Aucun montant n'est envoyé.")
        else:
            txt += "\nAucune clé IA n'est enregistrée (Outils › Réglages IA) : seul Yahoo sera utilisé."
        if QMessageBox.question(self, "Classer automatiquement", txt + "\n\nContinuer ?") != QMessageBox.Yes:
            return
        self.btn_auto.setEnabled(False)
        self.classify_worker = ClassifyWorker(str(self.db.path), set(ids), chain,
                                              getattr(self, "yahoo_class_provider", autoclass.yahoo_info))
        self.classify_worker.progress.connect(lambda m: self.statusBar().showMessage(m))
        self.classify_worker.finished_with.connect(self._on_classified)
        self.classify_worker.start()

    def _on_classified(self, props, notes, error: str) -> None:
        self.btn_auto.setEnabled(True)
        self.statusBar().clearMessage()
        if error:
            QMessageBox.warning(self, "Classement", f"Échec du classement : {error}")
            return
        if not props:
            QMessageBox.information(self, "Classement", "Aucune proposition." + ("\n\n" + "\n".join(notes) if notes else ""))
            return
        dlg = AutoClassifyDialog(self, props, notes)
        if dlg.exec():
            n = 0
            for p in dlg.accepted_proposals():
                cur = self.db.classification(p.asset_id)
                for ax, parts in p.data.items():
                    if not cur.get(ax):
                        cur[ax] = parts
                self.db.set_classification(p.asset_id, cur)
                n += 1
            self.reload()
            self.statusBar().showMessage(f"{n} actif(s) classé(s).", 6000)

    def classify_asset(self, asset_id: Optional[int]) -> bool:
        a = self.db.asset(asset_id) if asset_id is not None else None
        if not a:
            return False
        dlg = ClassifyDialog(self, a, self.db.classification(a.id))
        if dlg.exec():
            self.db.set_classification(a.id, dlg.values())
            return True
        return False

    def classify_selected(self) -> None:
        r = self.class_table.currentRow()
        if r < 0:
            QMessageBox.information(self, "Sélection", "Sélectionne d'abord un actif dans le tableau.")
            return
        if self.classify_asset(self.class_table.item(r, 0).data(Qt.UserRole)):
            self.reload()

    def classify_unclassified(self) -> None:
        todo = [p.asset_id for p in self.summary.positions
                if any(k not in self.db.classification(p.asset_id) for k, _t, _p in alloc.AXES)]
        if not todo:
            QMessageBox.information(self, "Répartition", "Tous les actifs sont déjà classés.")
            return
        for aid in todo:
            if not self.classify_asset(aid):
                break
        self.reload()

    def _pos_menu(self, pos) -> None:
        r = self.pos_table.rowAt(pos.y())
        if r < 0:
            return
        self.pos_table.selectRow(r)
        aid = self.pos_table.item(r, 0).data(Qt.UserRole)
        m = QMenu(self)
        m.addAction("Classer cet actif (répartition)…", lambda: (self.classify_asset(aid) and self.reload()))
        m.addAction("Objectif de cours…", lambda: self.set_target(r))
        m.addAction("Saisir un cours à la main…", self.manual_price)
        m.addAction("Corriger le PRU…", lambda: self.adjust_pru(r))
        m.exec(self.pos_table.viewport().mapToGlobal(pos))

    # ------------------------------------------------------------ benchmark
    def _build_bench_tab(self) -> None:
        w = QWidget()
        vl = QVBoxLayout(w)
        top = QHBoxLayout()
        top.addWidget(QLabel("Benchmark :"))
        self.bench_combo = QComboBox()
        self.bench_combo.setEditable(True)
        self.bench_combo.setMinimumWidth(300)
        self._refill_bench_combo()
        self.bench_combo.lineEdit().setPlaceholderText("Symbole Yahoo d'un ETF, par exemple CW8.PA")
        top.addWidget(self.bench_combo)
        self.bench_apply = QPushButton("Appliquer")
        self.bench_apply.setObjectName("primary")
        self.bench_apply.clicked.connect(self.apply_benchmark)
        top.addWidget(self.bench_apply)
        self.bench_remove = QPushButton("Retirer")
        self.bench_remove.clicked.connect(self.remove_benchmark)
        top.addWidget(self.bench_remove)
        self.bench_list_btn = QPushButton("Ma liste…")
        self.bench_list_btn.setToolTip("Choisis les ETF ou actifs proposés comme benchmark")
        self.bench_list_btn.clicked.connect(self.edit_bench_list)
        top.addWidget(self.bench_list_btn)
        top.addStretch()
        self.bench_status = QLabel("")
        self.bench_status.setObjectName("hint")
        top.addWidget(self.bench_status)
        vl.addLayout(top)
        cards = QHBoxLayout()
        self.bk_port = KpiCard("Tes titres")
        self.bk_bench = KpiCard("Même somme dans le benchmark")
        self.bk_diff = KpiCard("Écart (toi − benchmark)")
        for k in (self.bk_port, self.bk_bench, self.bk_diff):
            cards.addWidget(k)
        vl.addLayout(cards)
        self.bench_chart = LineChart()
        self.bench_chart.setMinimumHeight(220)
        vl.addWidget(self.bench_chart, 1)
        self.bench_table = _table(["Actif", "Net investi", "Gain (toi)", "Gain benchmark", "Écart", "TRI (toi)", "TRI benchmark"],
                                  left_cols=(0,))
        self.bench_table.setMaximumHeight(210)
        vl.addWidget(self.bench_table)
        self.bench_hint = QLabel("")
        self.bench_hint.setObjectName("hint")
        self.bench_hint.setWordWrap(True)
        vl.addWidget(self.bench_hint)
        self._bench_widget = w
        self.tabs.addTab(w, "Benchmark")
        self._build_sold_tab()
        self._build_watch_tab()
        self.airbag_tab = AirbagTab(self, _table)
        self.tabs.addTab(self.airbag_tab, "Airbag")

    def _refill_bench_combo(self) -> None:
        txt = self.bench_combo.currentText()
        self.bench_combo.clear()
        for sym, label in bench.load_list(self.db):
            self.bench_combo.addItem(f"{sym} — {label}" if label else sym)
        self.bench_combo.setCurrentIndex(-1)
        self.bench_combo.setEditText(txt)

    def edit_bench_list(self) -> None:
        dlg = BenchListDialog(self, self.db)
        if dlg.exec():
            items = dlg.values()
            bench.save_list(self.db, items if items else list(bench.SUGGESTIONS))
            self._refill_bench_combo()

    def _bench_key(self) -> str:
        return f"bench_sym_{'all' if self.scope is None else self.scope}"

    def _bench_symbol(self) -> tuple[str, bool]:
        """(symbole actif pour cette vue, True s'il vient du réglage de la vue globale)."""
        own = self.db.get_meta(self._bench_key(), "")
        if own:
            return own, False
        if self.scope is not None:
            g = self.db.get_meta("bench_sym_all", "")
            if g:
                return g, True
        return "", False

    def _all_bench_symbols(self) -> set[str]:
        rows = self.db.conn.execute("SELECT value FROM meta WHERE key LIKE 'bench_sym_%'").fetchall()
        return {r["value"] for r in rows if r["value"]}

    def apply_benchmark(self) -> None:
        sym = self.bench_combo.currentText().split("—")[0].strip().upper()
        if not sym:
            self.remove_benchmark()
            return
        self.db.set_meta(self._bench_key(), sym)
        self._bench_done.pop(sym, None)
        self._bench_errors.pop(sym, None)
        self.refresh_benchmarks(force=True)
        self._bench_dirty = True
        self._maybe_fill_bench()

    def remove_benchmark(self) -> None:
        self.db.conn.execute("DELETE FROM meta WHERE key=?", (self._bench_key(),))
        self.db.conn.commit()
        self.bench_combo.setCurrentIndex(-1)
        self.bench_combo.setEditText("")
        self._bench_dirty = True
        self._maybe_fill_bench()

    def refresh_benchmarks(self, force: bool = False) -> None:
        """Télécharge les cours des benchmarks configurés (une fois par jour et par session, sauf `force`)."""
        if self.bench_worker and self.bench_worker.isRunning():
            return
        today = date.today()
        jobs = [(sym, prices.bench_start(self.db, sym)) for sym in sorted(self._all_bench_symbols())
                if force or self._bench_done.get(sym) != today]
        if not jobs:
            return
        self.bench_status.setText("Téléchargement du benchmark…")
        self.bench_worker = BenchWorker(jobs, self.bench_provider)
        self.bench_worker.finished_with.connect(self._on_bench_fetched)
        self.bench_worker.start()

    def _on_bench_fetched(self, results) -> None:
        for r in results:
            if r.error:
                self._bench_errors[r.symbol] = r.error
                continue
            self._bench_errors.pop(r.symbol, None)
            self.db.save_bench_prices(r.symbol, r.rows)
            self._bench_done[r.symbol] = date.today()
        self.bench_status.setText("")
        self._bench_dirty = True
        self._maybe_fill_bench()

    def _maybe_fill_bench(self) -> None:
        if self._bench_dirty and self.tabs.currentWidget() is self.bench_tab_widget():
            self._bench_dirty = False
            self._fill_bench()

    def bench_tab_widget(self) -> QWidget:
        return self._bench_widget

    def _fill_bench(self) -> None:
        scoped = [(e, self.ops_by_env[e.id]) for e in self.envelopes() if self._in_scope(e)]
        sym, inherited = self._bench_symbol()
        if not self.bench_combo.hasFocus():
            shown = next((f"{s} — {lab}" if lab else s for s, lab in bench.load_list(self.db) if s == sym), sym)
            self.bench_combo.setEditText(shown)
        self.bench_remove.setEnabled(bool(self.db.get_meta(self._bench_key(), "")))
        t = self.bench_table
        t.setSortingEnabled(False)
        t.setRowCount(0)
        for k in (self.bk_port, self.bk_bench, self.bk_diff):
            k.set("—")
        self.bench_chart.set_series([])
        base = ("Comparaison sur les titres uniquement (espèces, versements et retraits ignorés). Pour chaque achat, on simule l'achat de la "
                "même somme du benchmark au cours du jour ; idem pour les ventes. Choisis un ETF capitalisant (dividendes réinvestis), "
                "sinon la comparaison est injuste. Les performances passées ne préjugent pas des performances futures.")
        if not sym:
            self.bench_hint.setText("Choisis un benchmark ci-dessus (par exemple un ETF MSCI World capitalisant) puis clique sur « Appliquer ».\n" + base)
            return
        rows = self.db.bench_series(sym)
        err = self._bench_errors.get(sym, "")
        if not rows:
            msg = (f"Impossible de récupérer les cours de {sym} : {err}. Vérifie le symbole (celui de Yahoo Finance)."
                   if err else f"Pas encore de cours pour {sym} : clique sur « Appliquer » ou « Actualiser les cours » (connexion internet requise).")
            self.bench_hint.setText(msg)
            return
        res = bench.compare(scoped, self.book, rows, sym)
        if res.first_date is None:
            self.bench_hint.setText("Aucun achat à comparer pour l'instant.\n" + base)
            return
        self.bk_port.set(eur(res.port_gain, 0, sign=True), f"{arrow(res.port_irr)}TRI {pct(res.port_irr)}" if res.port_irr is not None else "TRI —",
                         tone(res.port_gain), exact=res.port_gain, sign=True)
        self.bk_bench.set(eur(res.bench_gain, 0, sign=True), f"{arrow(res.bench_irr)}TRI {pct(res.bench_irr)}" if res.bench_irr is not None else "TRI —",
                          tone(res.bench_gain), f"Si les mêmes sommes avaient été placées dans {sym}", exact=res.bench_gain, sign=True)
        dirr = res.diff_irr
        self.bk_diff.set(eur(res.diff_gain, 0, sign=True),
                         (f"{arrow(dirr)}{fmt_num(abs(dirr) * 100, 2)} points de TRI" if dirr is not None else "TRI —"), tone(res.diff_gain),
                         "Positif : tes choix ont fait mieux que le benchmark. Négatif : le benchmark aurait fait mieux.", exact=res.diff_gain, sign=True)
        self.bench_chart.set_series([
            {"name": "Tes titres", "color": theme.T.series[0], "points": [(d, v) for d, v, _ in res.points]},
            {"name": f"Même somme dans {sym}", "color": theme.T.series[1], "points": [(d, b) for d, _, b in res.points]},
        ])
        # un actif par ligne
        ids = sorted({o.asset_id for _e, ops in scoped for o in ops if o.kind in bench.TRADE_KINDS and o.asset_id is not None})
        lines = []
        for aid in ids:
            r = bench.compare(scoped, self.book, rows, sym, asset_id=aid, with_points=False)
            if r.first_date is not None:
                lines.append((aid, r))
        lines.sort(key=lambda x: -abs(x[1].net_invested))
        t.begin_fill()
        t.setRowCount(len(lines))
        for i, (aid, r) in enumerate(lines):
            a = self.book.assets.get(aid)
            t.setItem(i, 0, _item(a.name if a else "?"))
            t.setItem(i, 1, NumItem(eur(r.net_invested, 0), r.net_invested))
            t.setItem(i, 2, NumItem(eur(r.port_gain, 0, sign=True), r.port_gain, tone(r.port_gain)))
            t.setItem(i, 3, NumItem(eur(r.bench_gain, 0, sign=True), r.bench_gain, tone(r.bench_gain)))
            t.setItem(i, 4, NumItem(f"{arrow(r.diff_gain)}{eur(r.diff_gain, 0, sign=True)}", r.diff_gain, tone(r.diff_gain), bold=True))
            for c, v in ((5, r.port_irr), (6, r.bench_irr)):
                t.setItem(i, c, NumItem(pct(v) if v is not None else "—", v if v is not None else -1e18))
        t.setSortingEnabled(True)
        t.end_fill()
        t.fit()
        notes = []
        if inherited:
            notes.append("Benchmark défini dans la vue globale ; tu peux en choisir un autre pour cette enveloppe.")
        if res.before_history:
            notes.append(f"Les cours de {sym} commencent le {res.bench_first_date.strftime('%d/%m/%Y')} : "
                         "les opérations plus anciennes sont comparées au premier cours disponible.")
        if res.clipped:
            notes.append("Certaines ventes dépassent les parts simulées du benchmark : elles ont été plafonnées.")
        if err:
            notes.append(f"Dernière mise à jour impossible ({err}) : cours déjà en mémoire utilisés.")
        notes.append("Écart par actif : gain de l'actif (ventes et dividendes compris) moins ce qu'aurait rapporté le benchmark pour les mêmes sommes.")
        self.bench_hint.setText("\n".join(notes) + "\n" + base)

    # ------------------------------------------------------------ colonnes & objectifs
    def _cols_key(self, base: str, write: bool = False) -> str:
        """Clé de mémorisation des colonnes : propre à l'enveloppe affichée, sinon celle de la vue globale.

        En lecture, une enveloppe sans réglage personnel reprend celui de la vue globale ; en écriture,
        le réglage est rangé pour l'enveloppe affichée."""
        if self.scope is None:
            return base
        own = f"{base}_{self.scope}"
        return own if write or self.db.get_meta(own, "") != "" else base

    def _pos_visible(self) -> set[str]:
        try:
            keys = json.loads(self.db.get_meta(self._cols_key("pos_cols"), ""))
            return {k for k in keys if k in POS_LABELS}
        except ValueError:
            return set(POS_DEFAULT)
        except TypeError:
            return set(POS_DEFAULT)

    def _pos_order(self) -> list[str]:
        """Ordre des colonnes choisi par l'utilisateur (clés), complété par les colonnes absentes de la sauvegarde."""
        keys = [k for k, _t, _c in POS_COLUMNS]
        try:
            saved = [k for k in json.loads(self.db.get_meta(self._cols_key("pos_order"), "")) if k in keys]
        except (ValueError, TypeError):
            saved = []
        missing = [k for k in keys if k not in saved]
        if "perf1m" in missing and "perf3" in saved:      # nouvelle colonne en 1.0.39 : juste avant « Perf. 3 mois/an »
            saved.insert(saved.index("perf3"), "perf1m")
            missing.remove("perf1m")
        return saved + missing

    def _migrate_perf1m(self) -> None:
        """1.0.39 : la colonne « Perf. 1 mois/an » apparaît d'office chez ceux qui avaient déjà réglé leurs colonnes (une seule fois)."""
        if self.db.get_meta("mig_perf1m", "") != "1":
            for key, val in self.db.meta_items("pos_cols"):
                try:
                    keys = json.loads(val)
                except (ValueError, TypeError):
                    continue
                if isinstance(keys, list) and "perf1m" not in keys:
                    self.db.set_meta(key, json.dumps(sorted(keys + ["perf1m"])))
            self.db.set_meta("mig_perf1m", "1")
        if self.db.get_meta("mig_mm_sold", "") != "1":              # 1.0.42 : colonne « Signal MM » dans Actifs vendus
            for key, val in self.db.meta_items("sold_cols"):
                try:
                    keys = json.loads(val)
                except (ValueError, TypeError):
                    continue
                if isinstance(keys, list) and "mm" not in keys:
                    self.db.set_meta(key, json.dumps(sorted(keys + ["mm"])))
            self.db.set_meta("mig_mm_sold", "1")
        if self.db.get_meta("mig_mm", "") != "1":                  # 1.0.41 : colonne « Signal MM » dans Positions
            for key, val in self.db.meta_items("pos_cols"):
                try:
                    keys = json.loads(val)
                except (ValueError, TypeError):
                    continue
                if isinstance(keys, list) and "mm" not in keys:
                    self.db.set_meta(key, json.dumps(sorted(keys + ["mm"])))
            self.db.set_meta("mig_mm", "1")
        if self.db.get_meta("mig_reb", "") != "1":                 # 1.0.44 : colonne « Rebond MM » (Positions et Actifs vendus)
            for base in ("pos_cols", "sold_cols"):
                for key, val in self.db.meta_items(base):
                    try:
                        keys = json.loads(val)
                    except (ValueError, TypeError):
                        continue
                    if isinstance(keys, list) and "reb" not in keys:
                        self.db.set_meta(key, json.dumps(sorted(keys + ["reb"])))
            self.db.set_meta("mig_reb", "1")
        if self.db.get_meta("mig_perf1m_sold", "") != "1":       # 1.0.40 : idem pour « Actifs vendus »
            for key, val in self.db.meta_items("sold_cols"):
                try:
                    keys = json.loads(val)
                except (ValueError, TypeError):
                    continue
                if isinstance(keys, list) and "perf1m" not in keys:
                    self.db.set_meta(key, json.dumps(sorted(keys + ["perf1m"])))
            self.db.set_meta("mig_perf1m_sold", "1")

    def _apply_pos_columns(self) -> None:
        self._migrate_perf1m()
        vis = self._pos_visible()
        for key, _title, col in POS_COLUMNS:
            hide = key not in vis or (key == "env" and self.scope is not None)   # « Enveloppe » : vue globale seulement
            self.pos_table.setColumnHidden(col, hide)
        col_of = {k: c for k, _t, c in POS_COLUMNS}
        header = self.pos_table.horizontalHeader()
        for target, key in enumerate(self._pos_order(), start=1):      # « Actif » (colonne 0) reste en tête
            cur = header.visualIndex(col_of[key])
            if cur != target:
                header.moveSection(cur, target)

    def choose_columns(self) -> None:
        order = self._pos_order()
        shown = [k for k in order if k != "env" or self.scope is None]
        own = self.scope is not None and self.db.get_meta(f"pos_cols_{self.scope}", "") != ""
        dlg = ColumnsDialog(self, [(k, POS_LABELS[k]) for k in shown], self._pos_visible(), can_reset=own)
        if dlg.exec():
            if getattr(dlg, "reset_requested", False):
                for base in ("pos_cols", "pos_order"):
                    self.db.conn.execute("DELETE FROM meta WHERE key=?", (f"{base}_{self.scope}",))
                self.db.conn.commit()
                self._apply_pos_columns()
                self.pos_table.fit()
                return
            vis = dlg.visible() | ({"env"} if (self.scope is not None and "env" in self._pos_visible()) else set())
            self.db.set_meta(self._cols_key("pos_cols", write=True), json.dumps(sorted(vis)))
            it = iter(dlg.order())                     # colonnes masquées de la boîte (Enveloppe en vue d'une enveloppe) : place conservée
            self.db.set_meta(self._cols_key("pos_order", write=True), json.dumps([k if k not in shown else next(it) for k in order]))
            self._apply_pos_columns()
            self.pos_table.fit()

    def _env_visible(self) -> set[str]:
        try:
            return {k for k in json.loads(self.db.get_meta("env_cols", "")) if k in ENV_LABELS}
        except (ValueError, TypeError):
            return set(ENV_LABELS)

    def _env_order(self) -> list[str]:
        keys = [k for k, _t, _c in ENV_COLUMNS]
        try:
            saved = [k for k in json.loads(self.db.get_meta("env_order", "")) if k in keys]
        except (ValueError, TypeError):
            saved = []
        return saved + [k for k in keys if k not in saved]

    def _apply_env_columns(self) -> None:
        vis = self._env_visible()
        col_of = {k: c for k, _t, c in ENV_COLUMNS}
        for key, _title, col in ENV_COLUMNS:
            self.env_table.setColumnHidden(col, key not in vis)
        header = self.env_table.horizontalHeader()
        for target, key in enumerate(self._env_order(), start=1):       # « Enveloppe » reste en tête
            cur = header.visualIndex(col_of[key])
            if cur != target:
                header.moveSection(cur, target)

    def choose_env_columns(self) -> None:
        order = self._env_order()
        dlg = ColumnsDialog(self, [(k, ENV_LABELS[k]) for k in order], self._env_visible(), tab="Enveloppes",
                            fixed="La colonne « Enveloppe » reste toujours en premier.")
        if dlg.exec():
            self.db.set_meta("env_cols", json.dumps(sorted(dlg.visible())))
            self.db.set_meta("env_order", json.dumps(list(dlg.order())))
            self._apply_env_columns()
            self.env_table.fit()

    # ------------------------------------------------------------ signal de moyennes mobiles
    def _mm_history_button(self) -> QPushButton:
        b = QPushButton("Historique des signaux MM…")
        b.setToolTip("Les signaux de moyennes mobiles des derniers jours, pour retrouver ce qui est apparu pendant ton absence.")
        b.clicked.connect(self.show_mm_history)
        return b

    def _mm(self, asset_id: int):
        """Signal MM d'un actif (mis en cache tant que les cours et les réglages ne changent pas)."""
        cfg = stats.mm_config(self.db)
        last = self.db.last_price(asset_id)
        key = (asset_id, last[0] if last else None, tuple(sorted(cfg.items())))
        cache = self.__dict__.setdefault("_mm_cache", {})
        if key not in cache:
            if len(cache) > 2000:
                cache.clear()
            cache[key] = stats.mm_signal(self.db, asset_id, cfg)
        return cache[key]

    def _mm_item(self, asset_id: int) -> NumItem:
        cfg = stats.mm_config(self.db)
        sg = self._mm(asset_id)
        name = f"MM{cfg['short']}↗MM{cfg['mid']}"
        if sg.ok is None:
            it = NumItem("—", -1)
            it.setToolTip("Signal indisponible : " + sg.reason)
            return it
        lines = [f"MM{cfg['long']} : {fmt_num(sg.long, 2)} (il y a {cfg['slope']} séances : {fmt_num(sg.long_prev, 2)}) → "
                 + ("descendante ✓" if sg.falling else "pas descendante ✗"),
                 f"MM{cfg['short']} : {fmt_num(sg.short, 2)} · MM{cfg['mid']} : {fmt_num(sg.mid, 2)} → "
                 + (f"croisement à la hausse le {sg.cross_date.strftime('%d/%m/%Y')} ✓" if sg.crossed
                    else f"pas de croisement à la hausse dans les {cfg['window']} dernières séances ✗")]
        if sg.ok:
            it = NumItem(f"🔀 {name}", 2, theme.T.good_strong, bold=True)
        else:
            it = NumItem("—", 1 if (sg.falling or sg.crossed) else 0)
        it.setToolTip("\n".join(lines))
        return it

    def _reb(self, asset_id: int):
        """Rebond MM d'un actif (mis en cache tant que les cours et les réglages ne changent pas)."""
        cfg, reb = stats.mm_config(self.db), stats.reb_config(self.db)
        last = self.db.last_price(asset_id)
        key = (asset_id, last[0] if last else None, tuple(sorted(cfg.items())), tuple(sorted(reb.items())))
        cache = self.__dict__.setdefault("_reb_cache", {})
        if key not in cache:
            if len(cache) > 2000:
                cache.clear()
            cache[key] = stats.mm_rebound(self.db, asset_id, cfg, reb)
        return cache[key]

    def _reb_item(self, asset_id: int) -> NumItem:
        cfg, reb = stats.mm_config(self.db), stats.reb_config(self.db)
        rb = self._reb(asset_id)
        if rb.ok is None:
            it = NumItem("—", -1)
            it.setToolTip("Rebond indisponible : " + rb.reason)
            return it
        sh, md = f"MM{cfg['short']}", f"MM{cfg['mid']}"
        f = lambda g: fmt_num(g * 100, 1) + " %"          # noqa: E731
        lines = [f"Avant le repli : écart {sh}/{md} jusqu'à {f(rb.gap_peak)} (il faut au moins {reb['gap']} %) → " + ("✓" if rb.context else "✗"),
                 (f"Contact : écart minimal {f(rb.gap_min)} le {rb.touch_date.strftime('%d/%m/%Y')} (au plus {reb['prox']} %) → ✓" if rb.approached
                  else (f"Croisement à la baisse : l'écart est passé à {f(rb.gap_min)} dans les {reb['window']} dernières séances ✗" if rb.crossed_down
                        else f"Pas de contact : écart minimal {f(rb.gap_min)} dans les {reb['window']} dernières séances (au plus {reb['prox']} %) ✗")),
                 f"Redémarrage : écart {f(rb.gap_now)} aujourd'hui, en hausse depuis {reb['up']} séances → " + ("✓" if rb.rising else "✗")]
        if rb.mid_up is not None:
            lines.append(f"{md} orientée à la hausse → " + ("✓" if rb.mid_up else "✗"))
        if rb.ok:
            it = NumItem(f"↩ {md}", 2, theme.T.good_strong, bold=True)
        else:
            it = NumItem("—", 1 if rb.approached and rb.context else 0)
        it.setToolTip("\n".join(lines))
        return it

    def _mm_assets(self) -> dict[int, str]:
        """Actifs surveillés pour le signal : détenus, en listes, et déjà vendus dans une vraie enveloppe."""
        names = dict(self._dot_assets())
        real = {e.id for e in self.real_envelopes()}
        for o in self.db.operations():
            if o.kind == "vente" and o.asset_id is not None and o.envelope_id in real and o.asset_id not in names:
                a = self.db.asset(o.asset_id)
                if a:
                    names[a.id] = a.name
        return names

    def _update_mm_banner(self) -> None:
        """Relève les signaux MM du jour (pour l'historique, même sans bannière) et affiche la bannière si elle est activée."""
        import html
        fresh: list[str] = []
        ongoing: list[str] = []
        for aid, name in self._mm_assets().items():
            sg = self._mm(aid)
            new = stats.record_mm_signal(self.db, aid, sg)
            if new is not None:
                (fresh if new else ongoing).append(f"<b>{html.escape(name)}</b> (croisement le {sg.cross_date.strftime('%d/%m')})")
            rb = self._reb(aid)
            new = stats.record_mm_rebound(self.db, aid, rb)
            if new is not None and self.db.get_meta("mm_banner_reb", "1") == "1":
                label = f"<b>{html.escape(name)}</b> (rebond, contact le {rb.touch_date.strftime('%d/%m')})"
                (fresh if new else ongoing).append(label)
        if self.db.get_meta("mm_banner", "1") != "1" or not (fresh or ongoing):
            self.mm_banner.setVisible(False)
            return
        parts = []
        if fresh:
            parts.append("nouveau : " + ", ".join(fresh))
        if ongoing:
            parts.append("déjà signalé : " + ", ".join(ongoing))
        self.mm_banner.setText("🔀 Signaux MM — " + "  ·  ".join(parts))
        cfg = stats.mm_config(self.db)
        self.mm_banner.setToolTip(f"Croisement : MM{cfg['long']} descendante et MM{cfg['short']} qui croise à la hausse la MM{cfg['mid']}. "
                                  f"Rebond : MM{cfg['short']} qui touche la MM{cfg['mid']} sans la croiser à la baisse, puis remonte. "
                                  "« Historique des signaux MM… » pour les jours précédents ; la bannière se règle dans « Réglages MM… ».")
        self.mm_banner.setVisible(True)

    def show_mm_history(self) -> None:
        names = self._mm_assets()
        entries = [(*e, "cross") for e in stats.mm_signal_history(self.db)] + [(*e, "reb") for e in stats.mm_rebound_history(self.db)]
        entries.sort(key=lambda x: (x[0], x[1]), reverse=True)
        for e in entries:
            if e[1] not in names:
                a = self.db.asset(e[1])
                names[e[1]] = a.name if a else "?"
        MmHistoryDialog(self, entries, names, stats.SIGNAL_KEEP_DAYS, stats.mm_config(self.db)).exec()

    def mm_settings(self) -> None:
        dlg = MmDialog(self, stats.mm_config(self.db), stats.MM_DEFAULTS, banner=self.db.get_meta("mm_banner", "1") == "1",
                       reb=stats.reb_config(self.db), reb_defaults=stats.REB_DEFAULTS,
                       banner_reb=self.db.get_meta("mm_banner_reb", "1") == "1")
        if dlg.exec():
            stats.set_mm_config(self.db, dlg.values())
            stats.set_reb_config(self.db, dlg.reb_values())
            self.db.set_meta("mm_banner", "1" if dlg.banner_on() else "0")
            self.db.set_meta("mm_banner_reb", "1" if dlg.banner_reb_on() else "0")
            self.reload()

    def _perf1m_item(self, asset_id: int, lref: Optional[float], lyrs) -> NumItem:
        """Cellule « Perf. 1 mois/an » (même présentation que dans Positions) : à comparer à la 3 mois/an pour voir une accélération."""
        raw1m, ann1m = stats.perf_1m(self.db, asset_id)
        level = stats.trend_level((ann1m - lref) * 100) if (ann1m is not None and lref is not None) else None
        sym, col = TREND_STYLE.get(level, ("", None))
        it = NumItem(f"{pct(ann1m)}  {sym}".rstrip() if ann1m is not None else "—",
                     ann1m if ann1m is not None else -1e18, col() if col else None, bold=level in ("up2", "down2"))
        if ann1m is not None and level:
            it.setToolTip(f"1 mois : {pct(raw1m)}  →  annualisée : {pct(ann1m)}/an  ·  {lyrs} ans : {pct(lref)}/an  ·  "
                          f"écart : {(ann1m - lref) * 100:+.1f} points".replace(".", ","))
        elif ann1m is not None:
            it.setToolTip(f"1 mois : {pct(raw1m)}  →  annualisée : {pct(ann1m)}/an  ·  pas de performance 3 ou 5 ans pour comparer")
        else:
            it.setToolTip("Performance du dernier mois, transposée en annualisée (cours seul, hors dividendes). "
                          "Indisponible si l'historique des cours ne remonte pas à un mois (actif récent).")
        return it

    def _sold_visible(self) -> set[str]:
        try:
            keys = json.loads(self.db.get_meta(self._cols_key("sold_cols"), ""))
            return {k for k in keys if k in SOLD_LABELS}
        except (ValueError, TypeError):
            return set(SOLD_LABELS)

    def _sold_order(self) -> list[str]:
        keys = [k for k, _t, _c in SOLD_COLUMNS]
        try:
            saved = [k for k in json.loads(self.db.get_meta(self._cols_key("sold_order"), "")) if k in keys]
        except (ValueError, TypeError):
            saved = []
        missing = [k for k in keys if k not in saved]
        if "perf1m" in missing and "perf3" in saved:      # nouvelle colonne en 1.0.40 : juste avant « Perf. 3 mois/an »
            saved.insert(saved.index("perf3"), "perf1m")
            missing.remove("perf1m")
        return saved + missing

    def _apply_sold_columns(self) -> None:
        vis = self._sold_visible()
        for key, _title, col in SOLD_COLUMNS:
            self.sold_table.setColumnHidden(col, key not in vis or (key == "env" and self.scope is not None))
        col_of = {k: c for k, _t, c in SOLD_COLUMNS}
        header = self.sold_table.horizontalHeader()
        for target, key in enumerate(self._sold_order(), start=2):     # « Date vente » et « Actif » restent en tête
            cur = header.visualIndex(col_of[key])
            if cur != target:
                header.moveSection(cur, target)

    def choose_sold_columns(self) -> None:
        order = self._sold_order()
        shown = [k for k in order if k != "env" or self.scope is None]
        own = self.scope is not None and self.db.get_meta(f"sold_cols_{self.scope}", "") != ""
        dlg = ColumnsDialog(self, [(k, SOLD_LABELS[k]) for k in shown], self._sold_visible(), can_reset=own, tab="Actifs vendus",
                            fixed="Les colonnes « Date vente » et « Actif » restent toujours en premier.")
        if dlg.exec():
            if getattr(dlg, "reset_requested", False):
                for base in ("sold_cols", "sold_order"):
                    self.db.conn.execute("DELETE FROM meta WHERE key=?", (f"{base}_{self.scope}",))
                self.db.conn.commit()
            else:
                vis = dlg.visible() | ({"env"} if (self.scope is not None and "env" in self._sold_visible()) else set())
                self.db.set_meta(self._cols_key("sold_cols", write=True), json.dumps(sorted(vis)))
                it = iter(dlg.order())
                self.db.set_meta(self._cols_key("sold_order", write=True),
                                 json.dumps([k if k not in shown else next(it) for k in order]))
            self._apply_sold_columns()
            self.sold_table.fit()

    def _on_pos_double_click(self, item) -> None:
        if item.column() == 11:
            self.set_target(item.row())

    def set_target(self, row: Optional[int] = None) -> None:
        r = self.pos_table.currentRow() if row is None else row
        if r < 0:
            QMessageBox.information(self, "Sélection", "Sélectionne d'abord une ligne dans le tableau.")
            return
        a = self.db.asset(self.pos_table.item(r, 0).data(Qt.UserRole))
        dlg = TargetDialog(self, a, self.db.target_price(a.id))
        if dlg.exec():
            self.db.set_target_price(a.id, dlg.value())
            self.reload()
            # la colonne Objectif doit être visible pour voir le résultat
            if "target" not in self._pos_visible():
                self.db.set_meta(self._cols_key("pos_cols", write=True), json.dumps(sorted(self._pos_visible() | {"target", "gap"})))
                self._apply_pos_columns()
                self.pos_table.fit()

    def manual_price(self) -> None:
        r = self.pos_table.currentRow()
        if r < 0:
            QMessageBox.information(self, "Sélection", "Sélectionne d'abord une ligne dans le tableau.")
            return
        a = self.db.asset(self.pos_table.item(r, 0).data(Qt.UserRole))
        dlg = ManualPriceDialog(self, a)
        if dlg.exec():
            d, p = dlg.values()
            self.db.save_prices(a.id, [(d, p)], "manuel")
            self.reload()

    # ------------------------------------------------------------ bande des indices
    def set_index_bar(self, on: bool) -> None:
        self.db.set_meta(indices.BAR_KEY, "1" if on else "0")
        self._render_index_bar()
        if on:
            self.refresh_indices()

    def edit_indices(self) -> None:
        dlg = BenchListDialog(self, self.db, kind="indices")
        if dlg.exec():
            items = dlg.values()
            indices.save_list(self.db, items if items else list(indices.DEFAULTS))
            self.index_quotes = {}
            self._render_index_bar()
            self.refresh_indices()

    def refresh_indices(self) -> None:
        if self.db.get_meta(indices.BAR_KEY, "1") == "0" or (self.index_worker and self.index_worker.isRunning()):
            return
        if not self.INDEX_AUTOSTART and self.index_provider is indices.yahoo_indices:
            return          # tests : jamais de vraie requête Yahoo sans fournisseur de remplacement
        syms = [s for s, _n in indices.load_list(self.db)]
        self.index_worker = IndexWorker(syms, self.index_provider)
        self.index_worker.finished_with.connect(self._on_indices)
        self.index_worker.start()

    def _on_indices(self, quotes, error: str) -> None:
        if quotes:
            self.index_quotes.update(quotes)
            self.index_error = ""
        else:
            self.index_error = error or "aucune donnée reçue"
        self._render_index_bar()

    def _render_index_bar(self) -> None:
        if self.db.get_meta(indices.BAR_KEY, "1") == "0":
            self.index_bar.hide()
            return
        self.index_bar.show()
        known = indices.load_list(self.db)
        parts, tips = [], []
        for sym, name in known:
            q = self.index_quotes.get(sym)
            ch = indices.change(q)
            label = name or indices.label_for(sym, known)
            if ch is None:
                parts.append(f"<b>{label}</b> <span style='color:{theme.T.ink3}'>—</span>")
                continue
            col = tone(ch)
            parts.append(f"<b>{label}</b> <span style='color:{col}'>{(arrow(ch) + pct(ch)).strip()}</span>")
            tips.append(f"{label} : {fmt_num(q[0], 2)} points ({pct(ch)} par rapport à la clôture précédente)" + (f" — {q[2]}" if q[2] else ""))
        if not self.index_quotes:
            msg = "Indices : chargement…" if not self.index_error else f"Indices indisponibles ({self.index_error})"
            self.index_bar.setText(f"<span style='color:{theme.T.ink3}'>{msg}</span>")
            self.index_bar.setToolTip("")
            return
        self.index_bar.setText("&nbsp;&nbsp;·&nbsp;&nbsp;".join(parts))
        self.index_bar.setToolTip("\n".join(tips) + "\nDonnées Yahoo, retardées d'environ 15 minutes ; actualisées toutes les 10 minutes "
                                  "et à chaque « Actualiser les cours ».")

    def _on_tab_changed(self, index: int) -> None:
        previous, self._last_tab = self._last_tab, index
        self._maybe_fill_bench()
        airbag = getattr(self, "airbag_tab", None)
        if airbag is not None and self.tabs.widget(index) is airbag and 0 <= previous < self.tabs.count():
            aid = self._selected_asset_in(self.tabs.widget(previous))
            if aid is not None:
                airbag.set_asset(aid)           # l'actif sélectionné dans Positions (ou Listes, Répartition) devient le titre

    def _selected_asset_in(self, page: QWidget) -> Optional[int]:
        """Actif sélectionné dans le tableau d'actifs de l'onglet `page` (Positions, Listes, Répartition), sinon None."""
        for t in (self.pos_table, self.watch_table, self.class_table):
            if page.isAncestorOf(t):
                r = t.currentRow()
                if r >= 0 and t.item(r, 0) is not None and t.selectionModel().isRowSelected(r, t.rootIndex()):
                    return t.item(r, 0).data(Qt.UserRole)
        return None

    def _selected_asset_id(self) -> Optional[int]:
        """Actif sélectionné dans le tableau d'actifs actuellement affiché (Positions, Listes, Répartition), sinon None."""
        for t in (self.pos_table, self.watch_table, self.class_table):
            if t.isVisible():
                r = t.currentRow()
                if r >= 0 and t.item(r, 0) is not None and t.selectionModel().isRowSelected(r, t.rootIndex()):
                    return t.item(r, 0).data(Qt.UserRole)
        return None

    def manage_assets(self) -> None:
        before = self._assets_snapshot()
        dlg = AssetsDialog(self, self.db, self._selected_asset_id())
        dlg.exec()
        self.reload()
        if dlg.to_refresh:
            self._start_refresh(only=set(dlg.to_refresh), full=True)
        else:
            self._refresh_changed_assets(before)

    # ------------------------------------------------------------ import / export / sauvegarde
    def import_csv(self) -> None:
        envs = self.envelopes()
        if not envs:
            QMessageBox.information(self, "Aucune enveloppe", "Crée d'abord l'enveloppe qui recevra l'import.")
            return
        path, _ = QFileDialog.getOpenFileName(self, "Choisir un fichier CSV", str(Path.home()), "Fichiers CSV (*.csv *.txt);;Tous (*)")
        if not path:
            return
        try:
            dlg = ImportDialog(self, self.db, envs, path, self.scope, self.search_provider)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "Lecture impossible", f"Le fichier n'a pas pu être lu : {e}")
            return
        if not dlg.headers:
            QMessageBox.warning(self, "Fichier vide", "Aucune donnée trouvée dans ce fichier.")
            return
        if dlg.exec():
            added, skipped = dlg.result_counts
            QMessageBox.information(self, "Import terminé", f"{added} opération(s) importée(s)"
                                    + (f", {skipped} ignorée(s) (doublons ou actif non identifié)." if skipped else "."))
            self.after_data_change()
            self.refresh_prices()

    def export_csv(self) -> None:
        envs = self.real_envelopes()            # les portefeuilles virtuels ne sont pas exportés
        chosen = self._ask_export_envelopes(envs)
        if chosen is None:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Exporter les opérations", str(Path.home() / "operations.csv"), "CSV (*.csv)")
        if not path:
            return
        names = {e.id: e.name for e in self.envelopes()}
        assets = {a.id: a for a in self.db.assets()}
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(["date", "enveloppe", "type", "actif", "ticker", "devise", "quantite", "prix", "taux_change", "frais_eur", "montant_eur", "note"])
            for o in self.db.operations():
                if o.envelope_id not in chosen:
                    continue
                a = assets.get(o.asset_id) if o.asset_id else None
                w.writerow([o.date.isoformat(), names.get(o.envelope_id, ""), o.kind, a.name if a else "", a.ticker if a else "",
                            a.currency if a else "", str(o.quantity).replace(".", ","), str(o.price).replace(".", ","),
                            str(o.fx).replace(".", ","), str(o.fees).replace(".", ","), str(o.amount).replace(".", ","), o.note])
        self.statusBar().showMessage(f"Exporté : {path}", 6000)

    def _ask_export_envelopes(self, envs) -> Optional[set]:
        """Demande quelles enveloppes exporter (toutes par défaut). None = annulé."""
        if len(envs) <= 1:
            return {e.id for e in envs}
        dlg = QDialog(self)
        dlg.setWindowTitle("Exporter les opérations")
        lay = QVBoxLayout(dlg)
        lay.addWidget(QLabel("Quelles enveloppes exporter ?"))
        lst = QListWidget()
        for e in envs:
            it = QListWidgetItem(e.name)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if (self.scope is None or self.scope == e.id) else Qt.Unchecked)
            it.setData(Qt.UserRole, e.id)
            lst.addItem(it)
        lay.addWidget(lst)
        row = QHBoxLayout()
        for text, st in (("Tout cocher", Qt.Checked), ("Tout décocher", Qt.Unchecked)):
            b = QPushButton(text)
            b.clicked.connect(lambda _=False, st=st: [lst.item(i).setCheckState(st) for i in range(lst.count())])
            row.addWidget(b)
        row.addStretch()
        lay.addLayout(row)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        lay.addWidget(bb)
        if not dlg.exec():
            return None
        ids = {lst.item(i).data(Qt.UserRole) for i in range(lst.count()) if lst.item(i).checkState() == Qt.Checked}
        if not ids:
            QMessageBox.information(self, "Export", "Coche au moins une enveloppe.")
            return None
        return ids

    def backup(self) -> None:
        default = Path.home() / f"suivi_bourse_{date.today().isoformat()}.db"
        path, _ = QFileDialog.getSaveFileName(self, "Sauvegarder la base", str(default), "Base Suivi Bourse (*.db)")
        if not path:
            return
        self.db.conn.commit()
        import sqlite3
        dest = sqlite3.connect(path)
        with dest:
            self.db.conn.backup(dest)
        dest.close()
        self.statusBar().showMessage(f"Sauvegarde créée : {path}", 6000)

    def restore(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Restaurer une sauvegarde", str(Path.home()), "Base Suivi Bourse (*.db)")
        if not path:
            return
        if QMessageBox.question(self, "Restaurer", "Cela remplace TOUTES les données actuelles par celles de la sauvegarde. Continuer ?") != QMessageBox.Yes:
            return
        current = self.db.path
        self.db.close()
        shutil.copyfile(path, current)
        self.db = Database(current)
        self.reload_sidebar()
        self.reload()
        self.statusBar().showMessage("Sauvegarde restaurée.", 6000)

    def open_data_folder(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(self.db.path).parent)))

    def saisir_licence(self) -> None:
        current = self.db.get_meta("cle_licence", "")
        text, ok = QInputDialog.getText(
            self, "Ma clé de licence", "Colle la clé reçue par e-mail (format SB-XXXX-XXXX-XXXX) :",
            QLineEdit.Normal, current)
        if not ok:
            return
        if not text.strip():
            self.db.set_meta("cle_licence", "")
            return
        if not licence.is_valid_format(text):
            QMessageBox.warning(self, "Clé non valide", "Ce n'est pas une clé au format SB-XXXX-XXXX-XXXX. Vérifie l'e-mail reçu.")
            return
        self.db.set_meta("cle_licence", licence.normalize(text))
        self.statusBar().showMessage("Clé de licence enregistrée.", 5000)

    def about(self) -> None:
        key = self.db.get_meta("cle_licence", "")
        if licence.ENABLED:
            lic = f"Licence : <b>{key}</b>" if key else "Clé de licence non renseignée (Aide › Ma clé de licence…)"
        else:
            lic = "Logiciel gratuit — aucune clé de licence requise."
        QMessageBox.about(self, "À propos", f"<b>{APP_NAME}</b> {__version__}<br>Suivi local de tes enveloppes d'investissement. Freeware.<br>{lic}<br><br>"
                          f"Tes données restent sur ton ordinateur :<br><small>{self.db.path}</small><br><br>"
                          "Cours : Yahoo Finance (via yfinance), à titre indicatif. Ne constitue pas un conseil en investissement.")

    # ------------------------------------------------------------ mises à jour
    def check_updates(self, manual: bool = False) -> None:
        """Compare la version installée à la dernière release publique (arrière-plan, silencieux si auto)."""
        if not manual and self.db.get_meta("maj_auto", "1") == "0":
            return
        if self.update_worker and self.update_worker.isRunning():
            return
        self.update_worker = updates.UpdateWorker(self.update_provider)
        self.update_worker.done.connect(lambda tag, url, err: self._on_update_checked(tag, url, err, manual))
        self.update_worker.start()

    def _on_update_checked(self, tag: str, url: str, err: str, manual: bool) -> None:
        if err or not tag:
            if manual:
                QMessageBox.information(self, "Mise à jour", "Impossible de vérifier pour le moment (pas de connexion ?).\n"
                                        f"Tu peux consulter la page de téléchargement :\n{updates.PAGE_URL}"
                                        + (f"\n\nDétail technique : {err}" if err else ""))
            return
        if not updates.is_newer(tag, __version__):
            if manual:
                QMessageBox.information(self, "Mise à jour", f"Tu as la dernière version ({__version__}).")
            return
        if not manual and self.db.get_meta("maj_ignoree", "") == tag:
            return
        box = QMessageBox(self)
        box.setWindowTitle("Mise à jour disponible")
        box.setText(f"<b>Une nouvelle version est disponible : {tag.lstrip('v')}</b><br>Tu utilises la version {__version__}.")
        box.setInformativeText("<b>Avant de lancer la mise à jour, ferme Suivi Bourse.</b><br>"
                               "Télécharge SuiviBourse-Setup.exe et lance-le : il met à jour l'installation existante "
                               "(ou, avec la version sans installation, remplace l'ancien SuiviBourse.exe). Tes données sont conservées.")
        b_dl = box.addButton("Télécharger", QMessageBox.AcceptRole)
        box.addButton("Plus tard", QMessageBox.RejectRole)
        b_skip = box.addButton("Ignorer cette version", QMessageBox.DestructiveRole)
        box.exec()
        if box.clickedButton() is b_dl:
            QDesktopServices.openUrl(QUrl(url or updates.PAGE_URL))
        elif box.clickedButton() is b_skip:
            self.db.set_meta("maj_ignoree", tag)

    # ------------------------------------------------------------ cours
    # --- actualisation automatique (programme : jours ouvrés, 6h00-21h30 UTC ~ heures de bourse Europe/USA)
    AUTO_START_H, AUTO_END_H = 6.0, 21.5

    def set_auto_refresh(self, minutes: int) -> None:
        self.db.set_meta("auto_refresh_min", str(minutes))
        self._pause_until = None
        if minutes == 30:
            n = sum(1 for a in self.db.assets() if a.ticker)
            if n > 100:
                QMessageBox.information(self, "Beaucoup d'actifs",
                                        f"Tu suis {n} actifs avec ticker. Une actualisation toutes les 30 minutes envoie beaucoup de "
                                        "requêtes à Yahoo, qui peut te bloquer temporairement. Une actualisation toutes les heures "
                                        "(ou toutes les 2 heures) est plus prudente.")
        self.statusBar().showMessage("Actualisation automatique : " + (f"toutes les {minutes} minutes." if minutes else "désactivée."), 6000)

    def _auto_tick(self) -> None:
        """Appelée chaque minute : lance une actualisation silencieuse si c'est le moment."""
        try:
            minutes = int(self.db.get_meta("auto_refresh_min", "0"))
        except ValueError:
            return
        if minutes <= 0 or (self.worker and self.worker.isRunning()):
            return
        now = self._now()
        if self._pause_until and now < self._pause_until:
            return
        hour = now.hour + now.minute / 60
        if now.weekday() >= 5 or not (self.AUTO_START_H <= hour <= self.AUTO_END_H):
            return
        if (now - self._last_refresh_at).total_seconds() < minutes * 60:
            return
        self._start_refresh(auto=True)

    def refresh_prices(self, *_args) -> None:
        self._start_refresh(auto=False)
        self.refresh_indices()

    def _assets_snapshot(self) -> dict[int, tuple[str, str]]:
        return {a.id: (a.ticker, a.currency) for a in self.db.assets()}

    def _refresh_changed_assets(self, before: dict) -> None:
        """Actualise tout de suite le cours des actifs créés ou dont le ticker a changé."""
        ids = {i for i, v in self._assets_snapshot().items() if before.get(i) != v and v[0]}
        if ids:
            self._start_refresh(only=ids)

    def _start_refresh(self, auto: bool = False, only: Optional[set] = None, full: bool = False) -> None:
        if self.worker and self.worker.isRunning():
            return
        reqs, currencies, earliest = prices.build_requests(self.db, only=only, full=full)
        if not reqs:
            if not auto:
                self.statusBar().showMessage("Aucun actif avec ticker à actualiser.", 5000)
            return
        self._refresh_auto = auto
        self._refresh_partial = only is not None     # actualisation ciblée (nouvel actif) : n'affecte pas « Derniers cours »
        if not self._refresh_partial:
            self._last_refresh_at = self._now()
        self.btn_refresh.setEnabled(False)
        self.worker = RefreshWorker(reqs, currencies, earliest, self.provider, self.ref_provider, self.fin_provider)
        self.worker.progress.connect(lambda s: self.statusBar().showMessage(f"Cours : {s}…"))
        self.worker.finished_with.connect(self.on_refreshed)
        self.worker.start()

    def on_refreshed(self, results, fx_results, error: str) -> None:
        self.btn_refresh.setEnabled(True)
        if error:
            self.statusBar().showMessage(f"Échec de l'actualisation : {error}", 8000)
            return
        msgs = prices.store(self.db, results, fx_results)
        prices.fix_operation_fx(self.db)
        self.reload()
        self.refresh_benchmarks()
        self._notify_stops()
        self.check_lows()
        ok = sum(1 for r in results if not r.error)
        if ok and not getattr(self, "_refresh_partial", False):
            self.db.set_meta("last_refresh_at", datetime.now().isoformat(timespec="seconds"))
            self._show_last_refresh()
        limited = prices.rate_limited(results)
        if limited:   # Yahoo refuse trop de requêtes : pause d'une heure pour l'actualisation automatique
            self._pause_until = self._now() + timedelta(hours=1)
        auto = self._refresh_auto
        self._refresh_auto = False
        when = datetime.now().strftime("%H:%M")
        if limited:
            self.statusBar().showMessage("Yahoo limite les requêtes : actualisation interrompue. "
                                         "L'actualisation automatique reprendra dans 1 heure.", 12000)
        else:
            self.statusBar().showMessage(f"Cours actualisés{' automatiquement' if auto else ''} à {when} : {ok}/{len(results)} actif(s)."
                                         + (f"  {len(msgs)} avertissement(s)." if msgs else ""), 8000)
        if msgs and not auto and not limited:
            QMessageBox.warning(self, "Actualisation partielle", "\n".join(msgs[:12])
                                + "\n\nCorrige le ticker dans Outils › Mes actifs, ou saisis le cours à la main.")

    def closeEvent(self, e) -> None:  # noqa: D102
        if self.worker and self.worker.isRunning():
            self.worker.wait(5000)
        if self.bench_worker and self.bench_worker.isRunning():
            self.bench_worker.wait(5000)
        if self.update_worker and self.update_worker.isRunning():
            self.update_worker.wait(7000)
        self.airbag_tab.wait_workers()
        if self.low_worker and self.low_worker.isRunning():
            self.low_worker.wait(5000)
        super().closeEvent(e)
