"""Boîtes de dialogue : enveloppes, actifs, opérations, cours manuels, import CSV."""
from __future__ import annotations

import re
from datetime import date
from typing import Optional

from PySide6.QtCore import QDate, QPoint, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QKeyEvent, QPainter, QPen, QValidator
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDateEdit, QDialog, QDialogButtonBox,
                               QDoubleSpinBox, QFileDialog, QFormLayout, QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPushButton, QSpinBox, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from . import alloc, calc, importer, prices
from .db import ENVELOPE_TYPES, KIND_LABELS, KINDS, Asset, Database, Envelope, Operation
from . import theme
from .widgets import eur, fmt_num

CURRENCIES = ["EUR", "USD", "GBP", "CHF", "CAD", "JPY", "SEK", "NOK", "DKK", "AUD", "HKD"]


class BlankSpin(QDoubleSpinBox):
    """Champ numérique vide tant qu'il vaut 0 ; pas de zéros inutiles à l'affichage."""

    def __init__(self, decimals: int, min_decimals: int = 0):
        super().__init__()
        self._min_dec = min_decimals
        self.setDecimals(decimals)
        self.setFocusPolicy(Qt.StrongFocus)          # la molette ne agit que sur le champ qui a le focus

    # ---- confort de saisie
    def wheelEvent(self, e):  # noqa: N802
        if self.hasFocus():
            super().wheelEvent(e)
        else:
            e.ignore()                               # la molette fait défiler la page, pas changer la valeur

    def keyPressEvent(self, e):  # noqa: N802
        """« . » (ou le point du pavé numérique) devient la virgule décimale française."""
        sep = self.locale().decimalPoint()
        if e.text() == "." and sep != ".":
            e = QKeyEvent(e.type(), Qt.Key_Comma, e.modifiers(), sep)
        super().keyPressEvent(e)

    def _select_number(self) -> None:
        """Sélectionne le nombre (hors suffixe « ATR », « % », « € ») ; champ vide : curseur juste avant le suffixe."""
        le = self.lineEdit()
        if le is None:
            return
        if le.text() == self.suffix() or not le.text().strip():
            le.setCursorPosition(len(self.prefix()))
        else:
            le.setSelection(len(self.prefix()), len(le.text()) - len(self.prefix()) - len(self.suffix()))

    def focusInEvent(self, e):  # noqa: N802
        super().focusInEvent(e)
        QTimer.singleShot(0, self._select_number)

    def mouseReleaseEvent(self, e):  # noqa: N802
        super().mouseReleaseEvent(e)
        le = self.lineEdit()
        if le is not None and not le.hasSelectedText():           # un clic dans le suffixe place le curseur avant lui
            end = len(le.text()) - len(self.suffix())
            if le.cursorPosition() > end:
                le.setCursorPosition(end)

    def textFromValue(self, value: float) -> str:  # noqa: N802 - API Qt
        if abs(value) < 1e-12:
            return ""
        text = self.locale().toString(value, "f", self.decimals())
        sep = self.locale().decimalPoint()
        if sep in text:
            whole, frac = text.split(sep, 1)
            frac = frac.rstrip("0").ljust(self._min_dec, "0")
            text = whole + (sep + frac if frac else "")
        text = text.replace(self.locale().groupSeparator(), "")
        if abs(value) >= 10000:                       # 226 052,66 : milliers séparés par une espace
            whole, sep2, frac = text.partition(sep)
            whole = f"{int(whole):,}".replace(",", " ") if whole.lstrip("-").isdigit() else whole
            text = whole + sep2 + frac
        return text

    def _clean(self, text: str) -> str:
        """Retire les espaces entre chiffres (milliers) et accepte le point comme virgule."""
        text = re.sub(r"(?<=\d)[ \u00a0\u202f](?=\d)", "", text)
        sep = self.locale().decimalPoint()
        return text.replace(".", sep) if sep == "," else text

    def valueFromText(self, text: str) -> float:  # noqa: N802
        if not text.strip():
            return 0.0
        return super().valueFromText(self._clean(text))

    def validate(self, text: str, pos: int):  # noqa: D102
        if not text.strip():
            return QValidator.Acceptable, text, pos
        state, _t, _p = super().validate(self._clean(text), pos)
        return state, text, pos


def _spin(decimals: int, maximum: float = 1e12, minimum: float = 0.0, min_decimals: int = 0) -> QDoubleSpinBox:
    s = BlankSpin(decimals, min_decimals)
    s.setRange(minimum, maximum)
    s.setGroupSeparatorShown(False)
    s.setButtonSymbols(QDoubleSpinBox.NoButtons)
    s.setSingleStep(1)
    return s


def _buttons(dlg: QDialog, ok_text: str = "Enregistrer") -> QDialogButtonBox:
    bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    bb.button(QDialogButtonBox.Ok).setText(ok_text)
    bb.button(QDialogButtonBox.Cancel).setText("Annuler")
    bb.accepted.connect(dlg.accept)
    bb.rejected.connect(dlg.reject)
    return bb


# ------------------------------------------------------------------ Enveloppe
class EnvelopeDialog(QDialog):
    def __init__(self, parent=None, env: Optional[Envelope] = None):
        super().__init__(parent)
        self.setWindowTitle("Modifier l'enveloppe" if env else "Nouvelle enveloppe")
        self.setMinimumWidth(460)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.name = QLineEdit(env.name if env else "")
        self.name.setPlaceholderText("ex. PEA Boursorama")
        self.kind = QComboBox()
        self.kind.addItems(ENVELOPE_TYPES)
        self.kind.setEditable(True)
        if env:
            self.kind.setCurrentText(env.kind)
        self.cash = QCheckBox("Suivre aussi l'argent versé / retiré (compte espèces)")
        self.cash.setChecked(bool(env and env.track_cash))
        self.virtual = QCheckBox("Portefeuille virtuel (entraînement) : exclu de la vue globale")
        self.virtual.setChecked(bool(env and env.virtual))
        self.virtual.setToolTip("Pour t'exercer avec les mêmes actifs et les mêmes cours, sans que ces montants fictifs "
                                "n'entrent dans ta valeur totale, ta répartition, ton benchmark ni tes exports.")
        form.addRow("Nom", self.name)
        form.addRow("Type", self.kind)
        lay.addLayout(form)
        lay.addWidget(self.cash)
        lay.addWidget(self.virtual)
        hint = QLabel(
            "<b>Décoché (conseillé pour démarrer)</b> : tu saisis simplement tes achats / ventes, le TRI part "
            "de ces flux.<br><b>Coché</b> : tu saisis aussi les versements et retraits ; l'espèces disponible "
            "est suivi et compté dans la valeur de l'enveloppe.")
        hint.setWordWrap(True)
        hint.setObjectName("hint")
        lay.addWidget(hint)
        lay.addWidget(_buttons(self))

    def accept(self) -> None:  # noqa: D102
        if not self.name.text().strip():
            QMessageBox.warning(self, "Nom manquant", "Donne un nom à l'enveloppe.")
            return
        super().accept()

    def values(self) -> tuple[str, str, bool, bool]:
        return self.name.text().strip(), self.kind.currentText().strip(), self.cash.isChecked(), self.virtual.isChecked()


# ------------------------------------------------------------------ Actif
class AssetDialog(QDialog):
    def __init__(self, parent=None, asset: Optional[Asset] = None, search_provider=None, db=None, current=None,
                 class_providers=None):
        super().__init__(parent)
        self.db = db
        self.classif: Optional[dict] = None        # None = classement inchangé ; dict = à enregistrer
        self._current_classif = dict(current or {})
        self._class_providers = class_providers or {}
        self.setWindowTitle("Modifier l'actif" if asset else "Nouvel actif")
        self.setMinimumWidth(520)
        self._search = search_provider or prices.search_tickers
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Cherche sur Yahoo Finance (nom, ISIN ou symbole), ou renseigne les champs à la main."))
        row = QHBoxLayout()
        self.q = QLineEdit()
        self.q.setPlaceholderText("ex. Airbus, FR0000120073, CW8…")
        self.q.returnPressed.connect(self.do_search)
        b = QPushButton("Rechercher")
        b.clicked.connect(self.do_search)
        row.addWidget(self.q)
        row.addWidget(b)
        lay.addLayout(row)
        self.results = QListWidget()
        self.results.setMaximumHeight(130)
        self.results.itemClicked.connect(self.pick)
        lay.addWidget(self.results)
        form = QFormLayout()
        self.ticker = QLineEdit(asset.ticker if asset else "")
        self.ticker.setPlaceholderText("ex. AIR.PA — laisser vide pour un cours saisi à la main (fonds d'assurance-vie…)")
        self.name = QLineEdit(asset.name if asset else "")
        self.currency = QComboBox()
        self.currency.setEditable(True)
        self.currency.addItems(CURRENCIES)
        self.currency.setCurrentText(asset.currency if asset else "EUR")
        form.addRow("Ticker Yahoo", self.ticker)
        form.addRow("Nom", self.name)
        form.addRow("Devise de cotation", self.currency)
        lay.addLayout(form)
        crow = QHBoxLayout()
        self.class_lbl = QLabel("")
        self.class_lbl.setWordWrap(True)
        b1 = QPushButton("Proposer le classement (Yahoo / IA)")
        b1.setToolTip("Classe d'actifs, zone géographique et secteur : proposés par Yahoo puis par l'IA, que tu valides ou modifies.")
        b1.clicked.connect(self.propose_class)
        b2 = QPushButton("Classer à la main…")
        b2.clicked.connect(self.edit_class)
        crow.addWidget(b1)
        crow.addWidget(b2)
        crow.addStretch()
        lay.addLayout(crow)
        lay.addWidget(self.class_lbl)
        self._show_class()
        lay.addWidget(_buttons(self))

    def _classif(self) -> dict:
        return self.classif if self.classif is not None else self._current_classif

    def _show_class(self) -> None:
        c = self._classif()
        self.class_lbl.setText("Classement : " + " | ".join(f"{t} : {alloc.short(c.get(k))}" for k, t, _p in alloc.AXES)
                               if any(c.values()) else "Classement : non renseigné (facultatif).")

    def _open_class_dialog(self, data: dict, origin: str = "") -> None:
        stub = Asset(0, self.ticker.text().strip(), self.name.text().strip() or "nouvel actif", self.currency.currentText())
        dlg = ClassifyDialog(self, stub, data)
        if origin:
            dlg.setWindowTitle(dlg.windowTitle() + " — " + origin)
        if dlg.exec():
            self.classif = dlg.values()
            self._show_class()

    def edit_class(self) -> None:
        self._open_class_dialog(self._classif())

    def propose_class(self) -> None:
        from . import autoclass
        ticker, name = self.ticker.text().strip(), self.name.text().strip()
        if not ticker and not name:
            QMessageBox.information(self, "Classement", "Renseigne d'abord le nom ou le ticker de l'actif.")
            return
        chain = autoclass.ai_chain(self.db, self._class_providers.get("ai")) if self.db is not None else []
        yahoo = self._class_providers.get("yahoo") or autoclass.yahoo_info
        QGuiApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            data, source, notes = autoclass.propose_one(ticker, name, self._classif(), yahoo=yahoo, chain=chain)
        finally:
            QGuiApplication.restoreOverrideCursor()
        merged = {k: dict(v) for k, v in self._classif().items()}
        merged.update(data)
        if notes:
            QMessageBox.information(self, "Classement", "\n".join(notes))
        if not data and not any(merged.values()):
            return
        origin = ("proposé par : " + ", ".join(f"{ax} {src}" for ax, src in source.items())) if source else ""
        self._open_class_dialog(merged, origin)

    def do_search(self) -> None:
        q = self.q.text().strip()
        if not q:
            return
        self.results.clear()
        QGuiApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            res = self._search(q)
        except Exception as e:  # noqa: BLE001
            QGuiApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "Recherche impossible", f"Yahoo Finance ne répond pas : {e}")
            return
        QGuiApplication.restoreOverrideCursor()
        if not res:
            self.results.addItem("Aucun résultat")
            return
        for r in res:
            it = self.results.addItem(f"{r['symbol']} — {r['name']}  ({r['exchange']}, {r['type']})")
            self.results.item(self.results.count() - 1).setData(Qt.UserRole, r)

    def pick(self, item) -> None:
        r = item.data(Qt.UserRole)
        if not r:
            return
        self.ticker.setText(r["symbol"])
        if not self.name.text().strip() or self.name.text() == self.q.text():
            self.name.setText(r["name"] or r["symbol"])
        QGuiApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            from datetime import timedelta
            cur, _ = prices.yahoo_history(r["symbol"], date.today() - timedelta(days=10))
            if cur:
                self.currency.setCurrentText(cur)
        except Exception:  # noqa: BLE001 - la devise sera vérifiée à l'actualisation
            pass
        finally:
            QGuiApplication.restoreOverrideCursor()

    def accept(self) -> None:  # noqa: D102
        if not self.name.text().strip():
            QMessageBox.warning(self, "Nom manquant", "Donne un nom à l'actif.")
            return
        super().accept()

    def values(self) -> tuple[str, str, str]:
        return self.ticker.text().strip(), self.name.text().strip(), self.currency.currentText().strip()


# ------------------------------------------------------------------ Cours manuel
class ManualPriceDialog(QDialog):
    def __init__(self, parent, asset: Asset):
        super().__init__(parent)
        self.setWindowTitle(f"Cours de {asset.name}")
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.date = QDateEdit(QDate.currentDate())
        self.date.setCalendarPopup(True)
        self.date.setDisplayFormat("dd/MM/yyyy")
        self.price = _spin(4, min_decimals=2)
        form.addRow("Date", self.date)
        form.addRow(f"Cours ({asset.currency})", self.price)
        lay.addLayout(form)
        lay.addWidget(_buttons(self))

    def accept(self) -> None:  # noqa: D102
        if self.price.value() <= 0:
            QMessageBox.warning(self, "Cours manquant", "Saisis un cours supérieur à zéro.")
            return
        super().accept()

    def values(self) -> tuple[date, float]:
        return self.date.date().toPython(), self.price.value()


# ------------------------------------------------------------------ Objectif de cours
class TargetDialog(QDialog):
    def __init__(self, parent, asset: Asset, current: Optional[float]):
        super().__init__(parent)
        self.setWindowTitle(f"Objectif de cours — {asset.name}")
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Ton objectif de cours pour cet actif. Laisse vide pour l'effacer."))
        form = QFormLayout()
        self.target = _spin(4, min_decimals=2)
        if current:
            self.target.setValue(current)
        form.addRow(f"Objectif ({asset.currency})", self.target)
        lay.addLayout(form)
        lay.addWidget(_buttons(self))

    def value(self) -> Optional[float]:
        return self.target.value() or None


# ------------------------------------------------------------------ Classification (répartition)
class AxisEditor(QWidget):
    """Une ligne par catégorie (liste modifiable) avec son pourcentage ; le total doit faire 100 %."""

    changed = Signal()

    def __init__(self, presets: list[str], current: dict[str, float]):
        super().__init__()
        self.presets = presets
        self.rows: list[tuple[QComboBox, QDoubleSpinBox, QWidget]] = []
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.rows_lay = QVBoxLayout()
        self.rows_lay.setSpacing(4)
        lay.addLayout(self.rows_lay)
        foot = QHBoxLayout()
        self.add_btn = QPushButton("+  Ajouter une ligne")
        self.add_btn.clicked.connect(lambda: self.add_row())
        foot.addWidget(self.add_btn)
        foot.addStretch()
        self.total = QLabel("")
        foot.addWidget(self.total)
        lay.addLayout(foot)
        for k, v in sorted(current.items(), key=lambda kv: -kv[1]):
            self.add_row(k, v)
        self._refresh()

    def add_row(self, label: str = "", value: Optional[float] = None) -> None:
        box = QWidget()
        h = QHBoxLayout(box)
        h.setContentsMargins(0, 0, 0, 0)
        cb = QComboBox()
        cb.setEditable(True)
        cb.addItems(self.presets)
        cb.setMinimumWidth(220)
        cb.setCurrentText(label)
        if not label:
            cb.setCurrentIndex(-1)
            cb.lineEdit().setPlaceholderText("Choisis ou écris une catégorie")
        sp = _spin(2, maximum=100.0)
        sp.setSuffix(" %")
        sp.setMaximumWidth(90)
        if value is None:
            value = max(0.0, 100.0 - self.sum())
        sp.setValue(value)
        rm = QPushButton("✕")
        rm.setToolTip("Retirer cette ligne")
        rm.setMaximumWidth(34)
        h.addWidget(cb, 1)
        h.addWidget(sp)
        h.addWidget(rm)
        self.rows_lay.addWidget(box)
        entry = (cb, sp, box)
        self.rows.append(entry)
        sp.valueChanged.connect(self._refresh)
        cb.editTextChanged.connect(self._refresh)
        rm.clicked.connect(lambda: self._remove(entry))
        self._refresh()

    def _remove(self, entry) -> None:
        self.rows.remove(entry)
        entry[2].setParent(None)
        entry[2].deleteLater()
        self._refresh()

    def sum(self) -> float:
        return sum(sp.value() for _, sp, _ in self.rows)

    def values(self) -> dict[str, float]:
        out: dict[str, float] = {}
        for cb, sp, _ in self.rows:
            name = cb.currentText().strip()
            if name and sp.value() > 0:
                out[name] = out.get(name, 0.0) + sp.value()
        return out

    def is_valid(self) -> bool:
        v = self.values()
        return not v or abs(sum(v.values()) - 100.0) < 0.01

    def _refresh(self) -> None:
        v = self.values()
        if not v:
            self.total.setText("Non classé")
            self.total.setStyleSheet(f"color:{theme.T.ink3};")
        else:
            tot = sum(v.values())
            ok = abs(tot - 100.0) < 0.01
            self.total.setText(f"Total : {fmt_num(tot, 2).rstrip('0').rstrip(',')} %" + ("" if ok else "  (doit faire 100 %)"))
            self.total.setStyleSheet(f"color:{theme.T.good if ok else theme.T.bad};")
        self.changed.emit()


class ClassifyDialog(QDialog):
    """Classe un actif : classe d'actifs, zone géographique, secteur (chacun en pourcentages, ex. 60 % actions / 40 % obligations)."""

    def __init__(self, parent, asset: Asset, current: dict[str, dict[str, float]]):
        super().__init__(parent)
        self.setWindowTitle(f"Classer l'actif — {asset.name}")
        self.setMinimumWidth(520)
        lay = QVBoxLayout(self)
        intro = QLabel("Indique, pour chaque critère, comment cet actif se répartit (le total doit faire 100 %). "
                       "Un ETF mixte peut avoir plusieurs lignes, par exemple Actions 60 % et Obligations 40 %. "
                       "Un critère laissé vide sera compté « Non classé ».")
        intro.setWordWrap(True)
        lay.addWidget(intro)
        self.editors: dict[str, AxisEditor] = {}
        for key, title, presets in alloc.AXES:
            lab = QLabel(title)
            lab.setStyleSheet("font-weight:bold; margin-top:8px;")
            lay.addWidget(lab)
            ed = AxisEditor(presets, current.get(key, {}))
            ed.changed.connect(self._update_ok)
            self.editors[key] = ed
            lay.addWidget(ed)
        self.bb = _buttons(self)
        lay.addWidget(self.bb)
        self._update_ok()

    def _update_ok(self) -> None:
        if hasattr(self, "bb"):
            self.bb.button(QDialogButtonBox.Ok).setEnabled(all(e.is_valid() for e in self.editors.values()))

    def values(self) -> dict[str, dict[str, float]]:
        return {k: e.values() for k, e in self.editors.items() if e.values()}


# ------------------------------------------------------------------ Choix des colonnes
class _DragList(QListWidget):
    """Liste réordonnable par glisser-déposer, avec un trait bleu qui montre où la ligne sera déposée
    (partout sur la liste : pas besoin de viser la limite entre deux lignes)."""

    def __init__(self):
        super().__init__()
        self.setDragDropMode(QAbstractItemView.InternalMove)
        self.setDefaultDropAction(Qt.MoveAction)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setDropIndicatorShown(False)          # on dessine le nôtre
        self._slot: Optional[int] = None            # position d'insertion (0 … nombre de lignes)

    def _slot_at(self, y: int) -> int:
        idx = self.indexAt(QPoint(5, y))
        if not idx.isValid():
            return self.count()
        r = self.visualRect(idx)
        return idx.row() + (1 if y > r.center().y() else 0)

    def dragEnterEvent(self, e):  # noqa: D102
        e.acceptProposedAction()

    def dragMoveEvent(self, e):  # noqa: D102
        e.acceptProposedAction()
        self._slot = self._slot_at(int(e.position().y()))
        self.viewport().update()

    def dragLeaveEvent(self, e):  # noqa: D102
        self._slot = None
        self.viewport().update()

    def dropEvent(self, e):  # noqa: D102
        src = self.currentRow()
        slot = self._slot if self._slot is not None else self._slot_at(int(e.position().y()))
        self._slot = None
        self.viewport().update()
        e.setDropAction(Qt.IgnoreAction)            # on déplace nous-mêmes : Qt ne doit pas supprimer la ligne d'origine
        e.accept()
        if src < 0:
            return
        self.move_row(src, slot if slot <= src else slot - 1)

    def move_row(self, src: int, dst: int) -> None:
        dst = max(0, min(self.count() - 1, dst))
        if src == dst or src < 0:
            return
        it = self.takeItem(src)
        self.insertItem(dst, it)
        self.setCurrentRow(dst)

    def paintEvent(self, e):  # noqa: D102
        super().paintEvent(e)
        if self._slot is None:
            return
        n = self.count()
        if n == 0:
            return
        y = self.visualRect(self.model().index(self._slot, 0)).top() if self._slot < n \
            else self.visualRect(self.model().index(n - 1, 0)).bottom()
        p = QPainter(self.viewport())
        p.setPen(QPen(QColor("#3b82f6"), 3))
        p.drawLine(4, y, self.viewport().width() - 4, y)


class MmDialog(QDialog):
    """Réglages du signal « MM » : durées des moyennes mobiles et fenêtres de pente / de croisement."""

    FIELDS = [("short", "Moyenne courte (séances)", 2, 100), ("mid", "Moyenne moyenne (séances)", 3, 250),
              ("long", "Moyenne longue (séances)", 5, 400),
              ("slope", "Pente de la longue : comparée à il y a N séances", 1, 60),
              ("window", "Croisement recherché dans les N dernières séances", 1, 60)]

    REB_FIELDS = [("prox", "Contact : écart maximal entre les deux moyennes (%)", 1, 10),
                  ("gap", "Avant le repli : écart d'au moins (%)", 2, 40),
                  ("window", "Contact recherché dans les N dernières séances", 3, 30),
                  ("up", "Séances de remontée qui confirment le rebond", 1, 10)]

    def __init__(self, parent, cfg: dict[str, int], defaults: dict[str, int], banner: bool = True,
                 reb: Optional[dict[str, int]] = None, reb_defaults: Optional[dict[str, int]] = None, banner_reb: bool = True):
        super().__init__(parent)
        from . import stats as _stats
        self.defaults = defaults
        self.reb_defaults = reb_defaults or _stats.REB_DEFAULTS
        reb = reb or self.reb_defaults
        self.setWindowTitle("Réglages du signal de moyennes mobiles")
        self.setMinimumWidth(480)
        lay = QVBoxLayout(self)
        intro = QLabel("Signal : la moyenne longue est **descendante** (comparée à sa valeur d'il y a N séances) ET la moyenne courte "
                       "**croise à la hausse** la moyenne moyenne dans les N dernières séances.")
        intro.setTextFormat(Qt.MarkdownText)
        intro.setWordWrap(True)
        lay.addWidget(intro)
        form = QFormLayout()
        self.spins: dict[str, QSpinBox] = {}
        for key, label, lo, hi in self.FIELDS:
            sp = QSpinBox()
            sp.setRange(lo, hi)
            sp.setValue(cfg[key])
            self.spins[key] = sp
            form.addRow(label, sp)
        lay.addLayout(form)
        intro2 = QLabel("Rebond : la moyenne courte, d'abord **nettement au-dessus** de la moyenne moyenne, s'en **rapproche sans la croiser "
                        "à la baisse** (contact), puis **remonte**. Colonne « Rebond MM » et filtre à part du croisement.")
        intro2.setTextFormat(Qt.MarkdownText)
        intro2.setWordWrap(True)
        lay.addWidget(intro2)
        form2 = QFormLayout()
        self.reb_spins: dict[str, QSpinBox] = {}
        for key, label, lo, hi in self.REB_FIELDS:
            sp = QSpinBox()
            sp.setRange(lo, hi)
            sp.setValue(reb[key])
            self.reb_spins[key] = sp
            form2.addRow(label, sp)
        self.chk_reb_slope = QCheckBox("Exiger que la moyenne moyenne soit orientée à la hausse (comparée à il y a N séances, N de la pente ci-dessus)")
        self.chk_reb_slope.setChecked(bool(reb.get("slope")))
        self.chk_reb_slope.setToolTip("Un rebond sur un support qui monte est plus convaincant qu'un rebond sur un support qui s'affaisse.")
        form2.addRow(self.chk_reb_slope)
        lay.addLayout(form2)
        self.chk_banner_reb = QCheckBox("Inclure les rebonds dans la bannière")
        self.chk_banner_reb.setChecked(banner_reb)
        self.chk_banner_reb.setToolTip("Sans effet si la bannière est masquée. Les rebonds restent dans l'historique et dans la colonne.")
        lay.addWidget(self.chk_banner_reb)
        self.chk_banner = QCheckBox("Afficher la bannière « Signaux MM » en haut de la fenêtre")
        self.chk_banner.setChecked(banner)
        self.chk_banner.setToolTip("Liste les actifs (détenus, en listes ou déjà vendus) qui présentent le signal. "
                                   "L'historique reste disponible même sans la bannière.")
        lay.addWidget(self.chk_banner)
        hint = QLabel("Les moyennes utilisent les cours déjà enregistrés (aucune requête de plus). La moyenne longue a besoin d'au moins "
                      "autant de séances d'historique que sa durée : l'historique manquant est téléchargé une seule fois.")
        hint.setWordWrap(True)
        hint.setObjectName("hint")
        lay.addWidget(hint)
        bb = _buttons(self)
        reset = bb.addButton("Valeurs par défaut", QDialogButtonBox.ResetRole)
        reset.clicked.connect(self._reset)
        lay.addWidget(bb)

    def _reset(self) -> None:
        for k, sp in self.spins.items():
            sp.setValue(self.defaults[k])
        for k, sp in self.reb_spins.items():
            sp.setValue(self.reb_defaults[k])
        self.chk_reb_slope.setChecked(bool(self.reb_defaults["slope"]))

    def accept(self) -> None:  # noqa: D102
        v = self.values()
        if not (v["short"] < v["mid"] < v["long"]):
            QMessageBox.warning(self, "Durées", "La moyenne courte doit être plus courte que la moyenne moyenne, elle-même "
                                "plus courte que la moyenne longue.")
            return
        r = self.reb_values()
        if r["prox"] >= r["gap"]:
            QMessageBox.warning(self, "Rebond", "L'écart exigé avant le repli doit être plus grand que l'écart maximal du contact.")
            return
        if r["up"] >= r["window"]:
            QMessageBox.warning(self, "Rebond", "Les séances de remontée doivent être moins nombreuses que la fenêtre de recherche du contact.")
            return
        super().accept()

    def values(self) -> dict[str, int]:
        return {k: sp.value() for k, sp in self.spins.items()}

    def reb_values(self) -> dict[str, int]:
        v = {k: sp.value() for k, sp in self.reb_spins.items()}
        v["slope"] = 1 if self.chk_reb_slope.isChecked() else 0
        return v

    def banner_reb_on(self) -> bool:
        return self.chk_banner_reb.isChecked()

    def banner_on(self) -> bool:
        return self.chk_banner.isChecked()


class MmHistoryDialog(QDialog):
    """Historique des signaux de moyennes mobiles des derniers jours (un croisement ou un rebond = une ligne)."""

    KINDS = {"cross": "🔀 Croisement", "reb": "↩ Rebond"}

    def __init__(self, parent, entries: list[tuple], names: dict[int, str], days: int, cfg: dict[str, int]):
        super().__init__(parent)
        self.setWindowTitle("Historique des signaux MM")
        self.resize(720, 460)
        lay = QVBoxLayout(self)
        hint = QLabel(f"Signaux relevés ces {days} derniers jours : croisement (MM{cfg['long']} descendante et MM{cfg['short']} qui croise à "
                      f"la hausse la MM{cfg['mid']}) ou rebond (MM{cfg['short']} qui touche la MM{cfg['mid']} sans la croiser à la baisse, "
                      "puis remonte), à chaque ouverture ou actualisation des cours : un jour où le logiciel n'a pas été ouvert "
                      "n'apparaît pas. Un même croisement ou rebond n'est listé qu'une fois.")
        hint.setWordWrap(True)
        hint.setObjectName("hint")
        lay.addWidget(hint)
        self.table = QTableWidget(len(entries), 5)
        self.table.setHorizontalHeaderLabels(["Détecté le", "Actif", "Signal", "Date du croisement / du contact", "Dernier relevé"])
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        for r, (seen, aid, cross, last, kind) in enumerate(entries):
            for c, text in enumerate((seen.strftime("%d/%m/%Y"), names.get(aid, "?"), self.KINDS.get(kind, kind),
                                      cross.strftime("%d/%m/%Y"), last.strftime("%d/%m/%Y"))):
                self.table.setItem(r, c, QTableWidgetItem(text))
        self.table.resizeColumnsToContents()
        lay.addWidget(self.table, 1)
        if not entries:
            lay.addWidget(QLabel("Aucun signal pour l'instant."))
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.button(QDialogButtonBox.Close).setText("Fermer")
        bb.rejected.connect(self.reject)
        bb.accepted.connect(self.accept)
        lay.addWidget(bb)


class DotHistoryDialog(QDialog):
    """Historique des pastilles 🟢 / 🟠 des derniers jours (positions détenues et listes de suivi)."""

    COLS = {"3m": "Perf. 3 mois/an", "1y": "Perf. 1 an"}
    KINDS = {"new": "🟢 Passée au vert", "up": "🟠 Passée de ↗ à ⇑"}

    def __init__(self, parent, entries: list[tuple], names: dict[int, str], days: int):
        super().__init__(parent)
        from .widgets import pct
        self.setWindowTitle("Historique des pastilles")
        self.resize(720, 460)
        lay = QVBoxLayout(self)
        hint = QLabel(f"Pastilles des {days} derniers jours, relevées à chaque ouverture ou actualisation des cours : "
                      "un jour où le logiciel n'a pas été ouvert n'apparaît pas.")
        hint.setWordWrap(True)
        hint.setObjectName("hint")
        lay.addWidget(hint)
        self.table = QTableWidget(len(entries), 5)
        self.table.setHorizontalHeaderLabels(["Date", "Actif", "Colonne", "Pastille", "Valeur la veille"])
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        for r, (day, aid, col, kind, before) in enumerate(entries):
            for c, text in enumerate((day.strftime("%d/%m/%Y"), names.get(aid, "?"), self.COLS.get(col, col),
                                      self.KINDS.get(kind, kind), pct(before))):
                self.table.setItem(r, c, QTableWidgetItem(text))
        self.table.resizeColumnsToContents()
        lay.addWidget(self.table, 1)
        if not entries:
            lay.addWidget(QLabel("Aucune pastille pour l'instant."))
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.button(QDialogButtonBox.Close).setText("Fermer")
        bb.rejected.connect(self.reject)
        bb.accepted.connect(self.accept)
        lay.addWidget(bb)


class ColumnsDialog(QDialog):
    """Colonnes de l'onglet Positions : cases à cocher (affichées ou non) et ordre (glisser-déposer ou boutons Monter / Descendre)."""

    def __init__(self, parent, columns: list[tuple[str, str]], visible: set[str], can_reset: bool = False,
                 tab: str = "Positions", fixed: str = "La colonne « Actif » reste toujours en premier."):
        super().__init__(parent)
        self.reset_requested = False
        self.setWindowTitle("Colonnes affichées")
        self.setMinimumWidth(760)
        self.resize(820, 600)
        lay = QVBoxLayout(self)
        intro = QLabel(f"Coche les colonnes à afficher dans l'onglet {tab}. Pour choisir leur ordre (de haut en bas ici = de gauche "
                       "à droite dans le tableau), sélectionne une ligne puis utilise « Monter » / « Descendre », ou glisse-la : "
                       "un trait bleu indique où elle sera déposée. " + fixed)
        intro.setWordWrap(True)
        lay.addWidget(intro)
        row = QHBoxLayout()
        self.list = _DragList()
        for key, label in columns:
            it = QListWidgetItem(label)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if key in visible else Qt.Unchecked)
            it.setData(Qt.UserRole, key)
            it.setSizeHint(QSize(10, 30))
            self.list.addItem(it)
        self.list.setMinimumHeight(min(60 + 30 * len(columns), 520))
        row.addWidget(self.list, 1)
        side = QVBoxLayout()
        up, down = QPushButton("▲ Monter"), QPushButton("▼ Descendre")
        up.clicked.connect(lambda: self.move(-1))
        down.clicked.connect(lambda: self.move(1))
        side.addWidget(up)
        side.addWidget(down)
        side.addStretch()
        if can_reset:                  # enveloppe ayant son propre réglage : retour au réglage général
            rst = QPushButton("Revenir au\nréglage général")
            rst.setToolTip("Efface le réglage propre à cette enveloppe : elle reprendra les colonnes de la vue globale.")
            rst.clicked.connect(self._reset)
            side.addWidget(rst)
        row.addLayout(side)
        lay.addLayout(row)
        lay.addWidget(_buttons(self, "OK"))

    def _reset(self) -> None:
        self.reset_requested = True
        self.accept()

    def move(self, delta: int) -> None:
        r = self.list.currentRow()
        if r >= 0:
            self.list.move_row(r, r + delta)

    def visible(self) -> set[str]:
        return {self.list.item(i).data(Qt.UserRole) for i in range(self.list.count())
                if self.list.item(i).checkState() == Qt.Checked}

    def order(self) -> list[str]:
        return [self.list.item(i).data(Qt.UserRole) for i in range(self.list.count())]


# ------------------------------------------------------------------ Régularisation du solde espèces
class CashAdjustDialog(QDialog):
    """Aligne le solde espèces calculé sur le solde réel indiqué par le courtier (écart = ligne « Régularisation »)."""

    def __init__(self, parent, db: Database, env: Envelope, op: Optional[Operation] = None):
        super().__init__(parent)
        self.db, self.env, self.op = db, env, op
        self.setWindowTitle("Modifier la régularisation" if op else f"Corriger le solde espèces — {env.name}")
        self.setMinimumWidth(460)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.date = QDateEdit(QDate.fromString(op.date.isoformat(), Qt.ISODate) if op else QDate.currentDate())
        self.date.setCalendarPopup(True)
        self.date.setDisplayFormat("dd/MM/yyyy")
        form.addRow("Date", self.date)
        self.calc_lbl = QLabel("")
        self.real = QLineEdit()
        self.real.setPlaceholderText("ex. 1 234,56")
        self.gap = QLabel("")
        self.gap.setObjectName("hint")
        self._default_note = "Régularisation du solde espèces"
        self.note = QLineEdit(op.note if op else self._default_note)
        form.addRow("Solde calculé (sans cette ligne)" if op else "Solde calculé", self.calc_lbl)
        form.addRow("Solde réel (€)", self.real)
        form.addRow("Écart", self.gap)
        # nature de l'écart : le logiciel ne peut pas la deviner, l'utilisateur la précise
        self.nature = QComboBox()
        for key, label in (("regularisation", "Écart non expliqué (régularisation, sans effet sur le TRI)"),
                           ("dividende", "Dividende / coupon reçu"), ("versement", "Versement (argent apporté)"),
                           ("retrait", "Retrait (argent sorti)"), ("frais", "Frais / droits de garde")):
            self.nature.addItem(label, key)
        self.asset = QComboBox()
        self.asset.addItem("(aucun actif précis)", None)
        used = {o.asset_id for o in db.operations(env.id) if o.asset_id is not None}
        for a in db.assets():
            if a.id in used:
                self.asset.addItem(a.name, a.id)
        if not op:
            form.addRow("Nature de l'écart", self.nature)
            form.addRow("Actif concerné", self.asset)
        form.addRow("Note", self.note)
        lay.addLayout(form)
        hint = QLabel("Indique ce qui explique l'écart avec ton courtier. Dividende, coupon ou frais : le résultat et le TRI en tiennent compte. "
                      "Versement ou retrait : c'est de l'argent apporté ou sorti. « Écart non expliqué » (arrondis, intérêts…) "
                      "n'est ni un apport ni un retrait : le TRI n'est pas modifié.")
        hint.setWordWrap(True)
        hint.setObjectName("hint")
        lay.addWidget(hint)
        lay.addWidget(_buttons(self))
        if op:   # on propose le solde réel que cette ligne produit actuellement
            self.real.setText(fmt_num(round(self._calc_cash() + op.amount, 2), 2))
        self.date.dateChanged.connect(self._refresh)
        self.real.textChanged.connect(self._refresh)
        self.nature.currentIndexChanged.connect(self._on_nature)
        self._refresh()
        self._on_nature()

    _NOTES = {"regularisation": "Régularisation du solde espèces", "dividende": "Dividende / coupon (écart de solde constaté)",
              "versement": "Versement (écart de solde constaté)", "retrait": "Retrait (écart de solde constaté)",
              "frais": "Frais (écart de solde constaté)"}

    def _on_nature(self) -> None:
        key = self.nature.currentData()
        if self.note.text().strip() in ({self._default_note} | set(self._NOTES.values())):
            self.note.setText(self._NOTES[key])
            self._default_note = self._NOTES[key]
        self.asset.setEnabled(key == "dividende")

    def _calc_cash(self) -> float:
        d = self.date.date().toPython()
        ops = [o for o in self.db.operations(self.env.id) if not (self.op and o.id == self.op.id)]
        return calc.compute_state(ops, True, upto=d).cash

    def _refresh(self) -> None:
        cash = self._calc_cash()
        self.calc_lbl.setText(eur(cash))
        real = importer.parse_number(self.real.text())
        self.gap.setText("—" if real is None else eur(real - cash, sign=True))

    def accept(self) -> None:  # noqa: D102
        real = importer.parse_number(self.real.text())
        amount = None if real is None else round(real - self._calc_cash(), 2)
        if amount is None:
            QMessageBox.warning(self, "Montant", "Saisis un montant valide.")
            return
        if abs(amount) < 0.005:
            QMessageBox.information(self, "Aucun écart", "Le solde calculé est déjà égal au solde réel : rien à corriger.")
            return
        kind = "regularisation" if self.op else self.nature.currentData()
        if kind in ("dividende", "versement") and amount < 0:
            QMessageBox.warning(self, "Nature de l'écart", "Le solde réel est inférieur au solde calculé : "
                                "ce ne peut pas être un dividende ni un versement. Choisis retrait, frais ou écart non expliqué.")
            return
        if kind in ("retrait", "frais") and amount > 0:
            QMessageBox.warning(self, "Nature de l'écart", "Le solde réel est supérieur au solde calculé : "
                                "ce ne peut pas être un retrait ni des frais. Choisis dividende, versement ou écart non expliqué.")
            return
        self._amount = round(amount, 2)
        super().accept()

    def operation(self) -> Operation:
        kind = "regularisation" if self.op else self.nature.currentData()
        if kind == "regularisation":
            return Operation(self.op.id if self.op else 0, self.env.id, None, self.date.date().toPython(),
                             kind, amount=self._amount, note=self.note.text().strip())
        asset_id = self.asset.currentData() if kind == "dividende" else None
        return Operation(0, self.env.id, asset_id, self.date.date().toPython(), kind, amount=abs(self._amount),
                         note=self.note.text().strip())


# ------------------------------------------------------------------ Correction du PRU
class PruAdjustDialog(QDialog):
    """Impose à une date le PRU indiqué par le courtier (écarts de frais, arrondis…). Aucun effet sur les espèces ni sur le TRI."""

    def __init__(self, parent, db: Database, envs: list[Envelope], asset_id: int, env_id: Optional[int] = None,
                 op: Optional[Operation] = None):
        super().__init__(parent)
        self.db, self.op = db, op
        self.asset_id = op.asset_id if op else asset_id
        asset = db.asset(self.asset_id)
        self.setWindowTitle("Modifier la correction du PRU" if op else f"Corriger le PRU — {asset.name if asset else ''}")
        self.setMinimumWidth(460)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.env = QComboBox()
        today = date.today()
        for e in envs:
            if op and e.id != op.envelope_id:
                continue
            qty = calc.compute_state(db.operations(e.id), e.track_cash, today).positions.get(self.asset_id)
            if op or (qty and qty.qty > calc.EPS):
                self.env.addItem(e.name, e.id)
        if env_id is not None and self.env.findData(env_id) >= 0:
            self.env.setCurrentIndex(self.env.findData(env_id))
        self.env.setEnabled(not op)
        self.date = QDateEdit(QDate.fromString(op.date.isoformat(), Qt.ISODate) if op else QDate.currentDate())
        self.date.setCalendarPopup(True)
        self.date.setDisplayFormat("dd/MM/yyyy")
        self.calc_lbl = QLabel("")
        self.qty_lbl = QLabel("")
        self.real = QLineEdit()
        self.real.setPlaceholderText("ex. 12,34")
        self.gap = QLabel("")
        self.gap.setObjectName("hint")
        self.note = QLineEdit(op.note if op else "PRU aligné sur celui du courtier")
        form.addRow("Actif", QLabel(asset.name if asset else "?"))
        form.addRow("Enveloppe", self.env)
        form.addRow("Date", self.date)
        form.addRow("Quantité détenue", self.qty_lbl)
        form.addRow("PRU calculé (sans cette ligne)" if op else "PRU calculé", self.calc_lbl)
        form.addRow("PRU de ton courtier (€)", self.real)
        form.addRow("Écart", self.gap)
        form.addRow("Note", self.note)
        lay.addLayout(form)
        hint = QLabel("Le PRU est recalculé à partir de tes achats, frais compris, et peut différer de quelques centimes de celui de ton courtier. "
                      "Saisis ici celui de ton courtier : à cette date, le coût d'acquisition de la ligne est ramené à PRU × quantité. "
                      "Les achats suivants s'y ajoutent normalement. Cela ne modifie ni les espèces ni le TRI.")
        hint.setWordWrap(True)
        hint.setObjectName("hint")
        lay.addWidget(hint)
        lay.addWidget(_buttons(self))
        if op:
            self.real.setText(fmt_num(op.price * op.fx, 4).rstrip("0").rstrip(","))
        self.env.currentIndexChanged.connect(self._refresh)
        self.date.dateChanged.connect(self._refresh)
        self.real.textChanged.connect(self._refresh)
        self._refresh()

    def _position(self):
        eid = self.env.currentData()
        env = next((e for e in self.db.envelopes() if e.id == eid), None)
        if env is None:
            return None
        ops = [o for o in self.db.operations(env.id) if not (self.op and o.id == self.op.id)]
        st = calc.compute_state(ops, env.track_cash, upto=self.date.date().toPython())
        pos = st.positions.get(self.asset_id)
        return pos if pos and pos.qty > calc.EPS else None

    def _refresh(self) -> None:
        pos = self._position()
        self.qty_lbl.setText(fmt_num(pos.qty, 4).rstrip("0").rstrip(",") if pos else "0")
        self.calc_lbl.setText(eur(pos.pru) if pos else "—")
        real = importer.parse_number(self.real.text())
        self.gap.setText("—" if (real is None or not pos) else eur(real - pos.pru, sign=True))

    def accept(self) -> None:  # noqa: D102
        real = importer.parse_number(self.real.text())
        if real is None or real <= 0:
            QMessageBox.warning(self, "PRU", "Saisis un PRU valide (supérieur à zéro).")
            return
        pos = self._position()
        if pos is None:
            QMessageBox.warning(self, "Quantité", "Aucune quantité détenue de cet actif à cette date dans cette enveloppe : "
                                "choisis une date postérieure à l'achat.")
            return
        if abs(real - pos.pru) < 0.00005:
            QMessageBox.information(self, "Aucun écart", "Le PRU calculé est déjà égal à celui indiqué : rien à corriger.")
            return
        self._pru = round(real, 6)
        super().accept()

    def operation(self) -> Operation:
        return Operation(self.op.id if self.op else 0, self.env.currentData(), self.asset_id, self.date.date().toPython(),
                         "correction_pru", price=self._pru, note=self.note.text().strip())


# ------------------------------------------------------------------ Gestion des actifs
def _plain(t: str) -> str:
    """Minuscules sans accents, pour comparer ce qui est tapé au nom d'un actif."""
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", t.lower()) if not unicodedata.combining(c))


class TypeAheadTable(QTableWidget):
    """Tableau où l'on tape les premières lettres d'un nom pour le retrouver.

    Les lettres tapées s'accumulent tant qu'on ne marque pas de pause de plus de `PAUSE_MS` (1,5 s) : avec le
    délai de Qt (environ 0,4 s), taper lentement ne gardait que la dernière lettre."""

    PAUSE_MS = 1500
    search_col = 0                 # colonne qui contient les noms à retrouver

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._typed = ""
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(self.PAUSE_MS)
        self._timer.timeout.connect(self._forget)

    def _forget(self) -> None:
        self._typed = ""

    def keyboardSearch(self, text: str) -> None:  # noqa: N802
        self._typed += text
        self._timer.start()
        want = _plain(self._typed)
        c = self.search_col
        names = [_plain(self.item(r, c).text()) if self.item(r, c) else "" for r in range(self.rowCount())]
        hit = next((r for r, n in enumerate(names) if n.startswith(want)), None)
        if hit is None:                                     # à défaut : un mot du nom commence par ce qui est tapé
            hit = next((r for r, n in enumerate(names) if any(w.startswith(want) for w in n.split())), None)
        if hit is not None:
            self.selectRow(hit)
            self.setCurrentCell(hit, c)
            self.scrollToItem(self.item(hit, c))


class AssetsDialog(QDialog):
    def __init__(self, parent, db: Database, first_id: Optional[int] = None):
        """`first_id` : actif à placer en tête de liste et sélectionné (celui choisi dans l'onglet d'où l'on vient)."""
        super().__init__(parent)
        self.db = db
        self.first_id = first_id
        self.to_refresh: set[int] = set()
        self.setWindowTitle("Mes actifs")
        self.resize(780, 420)
        lay = QVBoxLayout(self)
        self.table = TypeAheadTable(0, 6)
        self.table.setHorizontalHeaderLabels(["Nom", "Ticker Yahoo", "Devise", "Dernier cours", "Source", "Secteur"])
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)    # Ctrl/Maj + clic : plusieurs actifs (fusion)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.verticalHeader().hide()
        self.table.doubleClicked.connect(self.edit)
        lay.addWidget(self.table)
        row = QHBoxLayout()
        for text, fn in (("Ajouter", self.add), ("Modifier", self.edit), ("Saisir un cours…", self.manual),
                         ("Actualiser le cours", self.refresh_selected), ("Fusionner des doublons…", self.merge),
                         ("Supprimer", self.delete)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            row.addWidget(b)
        row.addStretch()
        close = QPushButton("Fermer")
        close.clicked.connect(self.accept)
        row.addWidget(close)
        lay.addLayout(row)
        hint = QLabel("Un actif sans ticker (fonds d'assurance-vie, fonds euros…) se met à jour avec « Saisir un cours… ». "
                      "Doublon (même actif sous deux noms) : sélectionne les deux lignes (Ctrl + clic) puis « Fusionner des doublons… ».")
        hint.setObjectName("hint")
        lay.addWidget(hint)
        self.refresh()

    def refresh(self) -> None:
        self.assets = self.db.assets()
        if self.first_id is not None:
            self.assets.sort(key=lambda a: a.id != self.first_id)      # tri stable : l'actif choisi d'abord, le reste par ordre alphabétique
        self.table.setRowCount(len(self.assets))
        for r, a in enumerate(self.assets):
            lp = self.db.last_price(a.id)
            cells = [a.name, a.ticker or "(saisie manuelle)", a.currency,
                     f"{fmt_num(lp[1], 4)} ({lp[0].strftime('%d/%m/%Y')})" if lp else "—",
                     {"yahoo": "Yahoo", "manuel": "Manuel"}.get(lp[2], lp[2]) if lp else "",
                     alloc.short(self.db.classification(a.id).get("secteur"))]
            for c, t in enumerate(cells):
                self.table.setItem(r, c, QTableWidgetItem(t))
        if self.first_id is not None and self.assets and self.assets[0].id == self.first_id:
            self.table.selectRow(0)
            self.table.scrollToTop()

    def _current(self) -> Optional[Asset]:
        r = self.table.currentRow()
        return self.assets[r] if 0 <= r < len(self.assets) else None

    def refresh_selected(self) -> None:
        """Retélécharge sur Yahoo tout l'historique des actifs sélectionnés (depuis leur premier achat), puis ferme la fenêtre."""
        sel = [a for a in (self._selected() or ([self._current()] if self._current() else [])) if a.ticker]
        if not sel:
            QMessageBox.information(self, "Actualiser", "Sélectionne un actif qui a un ticker Yahoo.")
            return
        self.to_refresh = {a.id for a in sel}
        self.accept()

    def _selected(self) -> list[Asset]:
        rows = sorted({i.row() for i in self.table.selectionModel().selectedRows()} or {i.row() for i in self.table.selectedIndexes()})
        return [self.assets[r] for r in rows if 0 <= r < len(self.assets)]

    def _suspects(self) -> list[Asset]:
        """Premier groupe d'actifs qui ressemblent à des doublons (même ticker ou même nom à la casse/aux accents près)."""
        import unicodedata

        def norm(t: str) -> str:
            t = unicodedata.normalize("NFD", t.lower())
            return "".join(ch for ch in t if ch.isalnum() and not unicodedata.combining(ch))

        groups: dict[str, list[Asset]] = {}
        for a in self.assets:
            if a.ticker:
                groups.setdefault("t:" + a.ticker.upper(), []).append(a)
            groups.setdefault("n:" + norm(a.name), []).append(a)
        for g in groups.values():
            if len({a.id for a in g}) > 1:
                return list({a.id: a for a in g}.values())
        return []

    def merge(self) -> None:
        sel = self._selected()
        if len(sel) < 2:
            sel = self._suspects()
            if len(sel) < 2:
                QMessageBox.information(self, "Fusionner", "Sélectionne au moins deux actifs (Ctrl + clic) pour les fusionner.\n"
                                        "Aucun doublon évident n'a été trouvé automatiquement.")
                return
        dlg = MergeAssetsDialog(self, self.db, sel)
        if dlg.exec():
            keep, others = dlg.result_ids()
            try:
                self.db.merge_assets(keep, others)
            except ValueError as e:
                QMessageBox.warning(self, "Fusion impossible", str(e))
                return
            self.refresh()

    def add(self) -> None:
        dlg = AssetDialog(self, db=self.db)
        if dlg.exec():
            t, n, c = dlg.values()
            aid = self.db.add_asset(t, n, c)
            if dlg.classif:
                self.db.set_classification(aid, dlg.classif)
            self.refresh()

    def edit(self) -> None:
        a = self._current()
        if not a:
            return
        dlg = AssetDialog(self, a, db=self.db, current=self.db.classification(a.id))
        if dlg.exec():
            t, n, c = dlg.values()
            self.db.update_asset(a.id, t, n, c)
            if dlg.classif is not None:
                self.db.set_classification(a.id, dlg.classif)
            self.refresh()

    def manual(self) -> None:
        a = self._current()
        if not a:
            return
        dlg = ManualPriceDialog(self, a)
        if dlg.exec():
            d, p = dlg.values()
            self.db.save_prices(a.id, [(d, p)], "manuel")
            self.refresh()

    def delete(self) -> None:
        a = self._current()
        if not a:
            return
        if self.db.asset_in_use(a.id):
            QMessageBox.information(self, "Actif utilisé", "Cet actif est utilisé par des opérations : supprime-les d'abord.")
            return
        if QMessageBox.question(self, "Supprimer", f"Supprimer « {a.name} » ?") == QMessageBox.Yes:
            self.db.delete_asset(a.id)
            self.refresh()


class MergeAssetsDialog(QDialog):
    """Choix de l'actif à conserver quand plusieurs lignes désignent le même actif."""

    def __init__(self, parent, db: Database, assets: list[Asset]):
        super().__init__(parent)
        self.db, self.assets = db, assets
        self.setWindowTitle("Fusionner des doublons")
        self.resize(640, 360)
        lay = QVBoxLayout(self)
        intro = QLabel("Ces actifs seront regroupés en un seul. Choisis celui à conserver (le plus complet est présélectionné). "
                       "Toutes les opérations des autres sont rattachées à l'actif conservé, dans leurs enveloppes : "
                       "aucune opération n'est supprimée. Les cours, le classement et l'objectif manquants sont repris des autres.")
        intro.setWordWrap(True)
        lay.addWidget(intro)
        scores = {a.id: db.asset_info_score(a.id) for a in assets}
        best = max(assets, key=lambda a: scores[a.id])
        from PySide6.QtWidgets import QRadioButton, QButtonGroup
        self.group = QButtonGroup(self)
        self.radios: dict[int, QRadioButton] = {}
        for a in assets:
            tk, ax, npr, nop = scores[a.id]
            txt = (f"{a.name}   ·   ticker : {a.ticker or '(aucun)'}   ·   {a.currency}   ·   "
                   f"{nop} opération(s)   ·   {npr} cours   ·   {ax} critère(s) de classement")
            rb = QRadioButton(txt)
            rb.setChecked(a.id == best.id)
            self.group.addButton(rb)
            self.radios[a.id] = rb
            lay.addWidget(rb)
        lay.addStretch()
        lay.addWidget(_buttons(self, "Fusionner"))

    def result_ids(self) -> tuple[int, list[int]]:
        keep = next(i for i, rb in self.radios.items() if rb.isChecked())
        return keep, [a.id for a in self.assets if a.id != keep]


# ------------------------------------------------------------------ Opération
class OperationDialog(QDialog):
    def __init__(self, parent, db: Database, envelopes: list[Envelope], op: Optional[Operation] = None,
                 default_env: Optional[int] = None, copy: bool = False,
                 preset_kind: Optional[str] = None, preset_asset: Optional[int] = None,
                 preset_qty: Optional[float] = None, preset_price: Optional[float] = None,
                 preset_fees: Optional[float] = None, preset_note: str = ""):
        """`copy=True` : `op` sert de modèle à une nouvelle opération (mêmes valeurs, date du jour).

        `preset_kind` / `preset_asset` : type et actif préremplis (boutons Acheter / Vendre) ; le prix est le dernier cours connu."""
        super().__init__(parent)
        self.db = db
        self.envelopes = envelopes
        self.op = None if copy else op
        self.setWindowTitle("Dupliquer l'opération" if (op and copy) else "Modifier l'opération" if op else "Nouvelle opération")
        self.setMinimumWidth(480)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.env = QComboBox()
        for e in envelopes:
            self.env.addItem(f"{e.name} ({e.kind})", e.id)
        target = op.envelope_id if op else default_env
        if target is not None:
            i = self.env.findData(target)
            if i >= 0:
                self.env.setCurrentIndex(i)
        self.date = QDateEdit(QDate.fromString(op.date.isoformat(), Qt.ISODate) if (op and not copy) else QDate.currentDate())
        self.date.setCalendarPopup(True)
        self.date.setDisplayFormat("dd/MM/yyyy")
        self.kind = QComboBox()
        for k in KINDS:
            self.kind.addItem(KIND_LABELS[k], k)
        self.asset = QComboBox()
        self.new_asset = QPushButton("Nouvel actif…")
        self.new_asset.clicked.connect(self.create_asset)
        arow = QHBoxLayout()
        arow.addWidget(self.asset, 1)
        arow.addWidget(self.new_asset)
        self.qty = _spin(6)
        self.price = _spin(4, min_decimals=2)
        self.fx = _spin(6, min_decimals=4)
        self.fx.setValue(1.0)
        self.fees = _spin(2, min_decimals=2)
        self.amount = _spin(2, min_decimals=2)
        self.total = QLabel("")
        self.total.setObjectName("hint")
        self.note = QLineEdit(op.note if op else "")
        form.addRow("Enveloppe", self.env)
        form.addRow("Date", self.date)
        form.addRow("Type", self.kind)
        self.l_asset = QLabel("Actif")
        form.addRow(self.l_asset, arow)
        self.l_qty = QLabel("Quantité")
        form.addRow(self.l_qty, self.qty)
        self.l_price = QLabel("Prix unitaire")
        form.addRow(self.l_price, self.price)
        self.l_fx = QLabel("Taux de change")
        form.addRow(self.l_fx, self.fx)
        self.l_fees = QLabel("Frais (€)")
        form.addRow(self.l_fees, self.fees)
        self.l_amount = QLabel("Montant (€)")
        form.addRow(self.l_amount, self.amount)
        form.addRow("", self.total)
        form.addRow("Note", self.note)
        lay.addLayout(form)
        lay.addWidget(_buttons(self))

        self._fill_assets()
        if op:
            self.kind.setCurrentIndex(KINDS.index(op.kind))
            self.qty.setValue(op.quantity)
            self.price.setValue(op.price)
            self.fx.setValue(op.fx)
            self.fees.setValue(op.fees if op.kind in ("achat", "vente") else 0)
            self.amount.setValue(op.amount)
            if op.asset_id is not None:
                i = self.asset.findData(op.asset_id)
                if i >= 0:
                    self.asset.setCurrentIndex(i)
        self.kind.currentIndexChanged.connect(self._sync)
        self.asset.currentIndexChanged.connect(self._sync)
        self.date.dateChanged.connect(self._auto_fx)
        for w in (self.qty, self.price, self.fx, self.fees):
            w.valueChanged.connect(self._sync)
        self._sync()
        if copy and op:
            self._auto_fx()            # la date change : taux de change du jour pour un actif en devise
            self.date.setFocus()
        if preset_kind in KINDS and not op:
            self.kind.setCurrentIndex(KINDS.index(preset_kind))
        if preset_asset is not None and not op:
            i = self.asset.findData(preset_asset)
            if i >= 0:
                self.asset.setCurrentIndex(i)
                last = db.last_price(preset_asset)
                if last and last[1]:
                    self.price.setValue(last[1])
                self._auto_fx()
                self.qty.setFocus()
        if not op and (preset_qty or preset_price or preset_fees or preset_note):
            if preset_qty:
                self.qty.setValue(preset_qty)
            if preset_price:
                self.price.setValue(preset_price)
            if preset_fees:
                self.fees.setValue(preset_fees)
            if preset_note:
                self.note.setText(preset_note)

    def _fill_assets(self) -> None:
        self.assets = {a.id: a for a in self.db.assets()}
        self.asset.blockSignals(True)
        self.asset.clear()
        self.asset.addItem("— choisir —", None)
        for a in self.assets.values():
            self.asset.addItem(f"{a.name}" + (f"  [{a.ticker}]" if a.ticker else ""), a.id)
        self.asset.blockSignals(False)

    def create_asset(self) -> None:
        dlg = AssetDialog(self, db=self.db)
        if dlg.exec():
            t, n, c = dlg.values()
            existing = self.db.find_asset(t, n)
            aid = existing.id if existing else self.db.add_asset(t, n, c)
            if dlg.classif and not existing:
                self.db.set_classification(aid, dlg.classif)
            self._fill_assets()
            self.asset.setCurrentIndex(self.asset.findData(aid))
            self._auto_fx()

    def current_asset(self) -> Optional[Asset]:
        return self.assets.get(self.asset.currentData())

    def _auto_fx(self) -> None:
        a = self.current_asset()
        if not a or a.currency == "EUR" or self.kind.currentData() not in ("achat", "vente"):
            return
        d = self.date.date().toPython()
        ser = [(dd, r) for dd, r in self.db.fx_series(a.currency) if dd <= d]
        if ser:
            self.fx.setValue(ser[-1][1])

    def _sync(self) -> None:
        k = self.kind.currentData()
        trade = k in ("achat", "vente")
        a = self.current_asset()
        foreign = bool(a and a.currency != "EUR" and trade)
        for w in (self.l_asset, self.asset, self.new_asset):
            w.setVisible(trade or k == "dividende")
        for w in (self.l_qty, self.qty, self.l_price, self.price, self.l_fees, self.fees):
            w.setVisible(trade)
        for w in (self.l_fx, self.fx):
            w.setVisible(foreign)
        self.l_amount.setVisible(not trade)
        self.amount.setVisible(not trade)
        if a and trade:
            self.l_price.setText(f"Prix unitaire ({a.currency})")
            self.l_fx.setText(f"1 {a.currency} = … €")
        if trade:
            gross = self.qty.value() * self.price.value() * (self.fx.value() if foreign else 1.0)
            fees = self.fees.value()
            net = gross + fees if k == "achat" else gross - fees
            self.total.setText(f"{'Coût total' if k == 'achat' else 'Produit net'} : {eur(net)}" if gross > 0 else "")
        else:
            self.total.setText("")
        if foreign:
            self._auto_fx_if_default()

    def _auto_fx_if_default(self) -> None:
        if abs(self.fx.value() - 1.0) < 1e-9:
            self._auto_fx()

    def accept(self) -> None:  # noqa: D102
        k = self.kind.currentData()
        a = self.current_asset()
        if k in ("achat", "vente"):
            if a is None:
                QMessageBox.warning(self, "Actif manquant", "Choisis un actif (ou crée-le avec « Nouvel actif… »).")
                return
            if self.qty.value() <= 0 or self.price.value() <= 0:
                QMessageBox.warning(self, "Valeurs manquantes", "Quantité et prix doivent être supérieurs à zéro.")
                return
        elif self.amount.value() <= 0:
            QMessageBox.warning(self, "Montant manquant", "Saisis un montant supérieur à zéro.")
            return
        super().accept()

    def operation(self) -> Operation:
        k = self.kind.currentData()
        trade = k in ("achat", "vente")
        a = self.current_asset()
        foreign = bool(a and a.currency != "EUR" and trade)
        return Operation(
            id=self.op.id if self.op else 0,
            envelope_id=self.env.currentData(),
            asset_id=a.id if (a and (trade or k == "dividende")) else None,
            date=self.date.date().toPython(), kind=k,
            quantity=self.qty.value() if trade else 0.0,
            price=self.price.value() if trade else 0.0,
            fx=self.fx.value() if foreign else 1.0,
            fees=self.fees.value() if trade else 0.0,
            amount=0.0 if trade else self.amount.value(),
            note=self.note.text().strip(),
        )


# ------------------------------------------------------------------ Import CSV
class AssetResolutionDialog(QDialog):
    """Associe les libellés du CSV à des actifs (ticker Yahoo, devise)."""

    def __init__(self, parent, labels: list[str], search_provider=None, hints: Optional[dict[str, tuple[str, str]]] = None):
        """`hints` : libellé -> (ticker, devise) lus dans le CSV, pour pré-remplir le tableau."""
        super().__init__(parent)
        hints = hints or {}
        self.setWindowTitle("Identifier les actifs importés")
        self.resize(760, 420)
        self._search = search_provider or prices.search_tickers
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(
            "Ces actifs ne sont pas encore connus. Renseigne leur <b>ticker Yahoo</b> pour que les cours se "
            "mettent à jour (ex. AIR.PA, CW8.PA). Sans ticker, l'actif reste en cours manuel."))
        lay.itemAt(0).widget().setWordWrap(True)
        self.table = QTableWidget(len(labels), 3)
        self.table.setHorizontalHeaderLabels(["Libellé dans le CSV", "Ticker Yahoo", "Devise"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.verticalHeader().hide()
        for r, lab in enumerate(labels):
            it = QTableWidgetItem(lab)
            it.setFlags(it.flags() & ~Qt.ItemIsEditable)
            self.table.setItem(r, 0, it)
            self.table.setItem(r, 1, QTableWidgetItem(hints.get(lab, ("", ""))[0]))
            self.table.setItem(r, 2, QTableWidgetItem(hints.get(lab, ("", ""))[1] or "EUR"))
        lay.addWidget(self.table)
        row = QHBoxLayout()
        b = QPushButton("Chercher les tickers sur Yahoo")
        b.clicked.connect(self.auto_search)
        row.addWidget(b)
        row.addStretch()
        lay.addLayout(row)
        self.info = QLabel("")
        self.info.setObjectName("hint")
        lay.addWidget(self.info)
        lay.addWidget(_buttons(self, "Continuer"))
        self.names: dict[str, str] = {lab: lab for lab in labels}

    def auto_search(self) -> None:
        QGuiApplication.setOverrideCursor(Qt.WaitCursor)
        found = 0
        try:
            for r in range(self.table.rowCount()):
                lab = self.table.item(r, 0).text()
                if self.table.item(r, 1).text().strip():
                    continue
                try:
                    res = self._search(lab, 5)
                except Exception as e:  # noqa: BLE001
                    self.info.setText(f"Yahoo ne répond pas : {e}")
                    break
                pick = next((x for x in res if x["type"].lower() in ("equity", "etf", "mutualfund", "action", "fonds")), None) \
                    or (res[0] if res else None)
                if pick:
                    self.table.item(r, 1).setText(pick["symbol"])
                    self.names[lab] = pick["name"] or lab
                    found += 1
        finally:
            QGuiApplication.restoreOverrideCursor()
        if not self.info.text():
            self.info.setText(f"{found} ticker(s) trouvé(s). Vérifie-les avant de continuer.")

    def result(self) -> dict[str, tuple[str, str, str]]:
        out = {}
        for r in range(self.table.rowCount()):
            lab = self.table.item(r, 0).text()
            out[lab] = (self.table.item(r, 1).text().strip().upper(), self.names.get(lab, lab),
                        self.table.item(r, 2).text().strip().upper() or "EUR")
        return out


class ImportDialog(QDialog):
    def __init__(self, parent, db: Database, envelopes: list[Envelope], path: str, default_env: Optional[int],
                 search_provider=None):
        super().__init__(parent)
        self.db = db
        self.envelopes = envelopes
        self.search_provider = search_provider
        self.setWindowTitle("Importer un historique CSV")
        self.resize(820, 640)
        self.headers, self.rows = importer.read_csv(path)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(f"Fichier : <b>{path}</b> — {len(self.rows)} ligne(s)."))
        top = QFormLayout()
        self.env = QComboBox()
        for e in envelopes:
            self.env.addItem(f"{e.name} ({e.kind})", e.id)
        if default_env is not None:
            self.env.setCurrentIndex(max(0, self.env.findData(default_env)))
        top.addRow("Importer dans l'enveloppe", self.env)
        lay.addLayout(top)

        lay.addWidget(QLabel("<b>1. Associe les colonnes du fichier</b> (devinées automatiquement, corrige si besoin) :"))
        grid = QFormLayout()
        self.combos: dict[str, QComboBox] = {}
        guess = importer.guess_mapping(self.headers)
        for key, label in importer.FIELDS.items():
            cb = QComboBox()
            cb.addItem("(aucune)", None)
            for i, h in enumerate(self.headers):
                cb.addItem(h or f"colonne {i + 1}", i)
            if guess.get(key) is not None:
                cb.setCurrentIndex(cb.findData(guess[key]))
            cb.currentIndexChanged.connect(self.analyse)
            self.combos[key] = cb
            grid.addRow(label, cb)
        lay.addLayout(grid)

        lay.addWidget(QLabel("<b>2. Types d'opération non reconnus</b> :"))
        self.kind_form = QFormLayout()
        self.kind_box = QVBoxLayout()
        self.kind_box.addLayout(self.kind_form)
        lay.addLayout(self.kind_box)
        self.kind_combos: dict[str, QComboBox] = {}
        self.status = QLabel("")
        self.status.setWordWrap(True)
        lay.addWidget(self.status)
        self.preview = QTableWidget(0, 6)
        self.preview.setHorizontalHeaderLabels(["Date", "Type", "Actif", "Quantité", "Prix", "Montant"])
        self.preview.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.preview.verticalHeader().hide()
        self.preview.setEditTriggers(QAbstractItemView.NoEditTriggers)
        lay.addWidget(self.preview, 1)
        self.bb = _buttons(self, "Importer")
        lay.addWidget(self.bb)
        self.parsed = importer.ParseResult()
        self.analyse()

    def mapping(self) -> dict:
        return {k: cb.currentData() for k, cb in self.combos.items()}

    def kind_map(self) -> dict[str, str]:
        out = {}
        for raw, cb in self.kind_combos.items():
            v = cb.currentData()
            if v:
                out[raw] = v
        return out

    def analyse(self) -> None:
        self.parsed = importer.parse_rows(self.rows, self.mapping(), self.kind_map())
        unknown = self.parsed.unknown_kinds
        # reconstruit les sélecteurs de types seulement si l'ensemble change
        if set(unknown) != set(self.kind_combos) and (unknown or not self.kind_combos):
            current = {raw: cb.currentData() for raw, cb in self.kind_combos.items()}
            while self.kind_form.rowCount():
                self.kind_form.removeRow(0)
            self.kind_combos = {}
            for raw, n in unknown.items():
                cb = QComboBox()
                cb.addItem("Ignorer ces lignes", None)
                for k in KINDS:
                    cb.addItem(KIND_LABELS[k], k)
                if current.get(raw):
                    cb.setCurrentIndex(cb.findData(current[raw]))
                cb.currentIndexChanged.connect(self.analyse)
                self.kind_combos[raw] = cb
                self.kind_form.addRow(f"« {raw or '(vide)'} » ({n} ligne(s))", cb)
        remaining = {r: n for r, n in unknown.items() if not self.kind_map().get(r)}
        msg = f"{len(self.parsed.ops)} opération(s) prête(s) à importer."
        if remaining:
            msg += f" {sum(remaining.values())} ligne(s) ignorée(s) (type non reconnu)."
        if self.parsed.errors:
            msg += f" {len(self.parsed.errors)} ligne(s) en erreur : " + " ; ".join(self.parsed.errors[:3])
        self.status.setText(msg)
        self.preview.setRowCount(min(12, len(self.parsed.ops)))
        for r, o in enumerate(self.parsed.ops[:12]):
            vals = [o.date.strftime("%d/%m/%Y"), KIND_LABELS[o.kind], o.label, fmt_num(o.quantity, 4) if o.quantity else "",
                    fmt_num(o.price, 4) if o.price else "", fmt_num(o.amount, 2) if o.amount else ""]
            for c, v in enumerate(vals):
                self.preview.setItem(r, c, QTableWidgetItem(v))
        self.bb.button(QDialogButtonBox.Ok).setEnabled(bool(self.parsed.ops))

    def accept(self) -> None:  # noqa: D102
        env_id = self.env.currentData()
        labels = sorted({o.label for o in self.parsed.ops
                         if o.kind in ("achat", "vente") and o.label})
        hints: dict[str, tuple[str, str]] = {}       # ticker et devise éventuellement fournis par le CSV
        for o in self.parsed.ops:
            if o.label and o.label not in hints or (o.label and not hints[o.label][0] and o.ticker):
                hints[o.label] = (o.ticker, o.currency)
        resolved: dict[str, Asset] = {}
        unknown_labels = []
        for lab in labels:
            a = self.db.find_asset(hints.get(lab, ("", ""))[0] or lab, lab)
            if a:
                resolved[lab] = a
            else:
                unknown_labels.append(lab)
        if unknown_labels:
            dlg = AssetResolutionDialog(self, unknown_labels, self.search_provider, hints)
            if not dlg.exec():
                return
            for lab, (ticker, name, cur) in dlg.result().items():
                existing = self.db.find_asset(ticker, name) if ticker else None
                aid = existing.id if existing else self.db.add_asset(ticker, name, cur)
                resolved[lab] = self.db.asset(aid)
        added = skipped = 0
        for o in self.parsed.ops:
            a = resolved.get(o.label) if o.label else None
            if o.kind in ("achat", "vente") and a is None:
                skipped += 1
                continue
            op = Operation(0, env_id, a.id if a else None, o.date, o.kind, o.quantity, o.price,
                           o.fx if (o.fx > 0 and o.kind in ("achat", "vente")) else 1.0,
                           o.fees if o.kind in ("achat", "vente") else 0.0, o.amount if o.kind not in ("achat", "vente") else 0.0)
            if self.db.operation_exists(op):
                skipped += 1
                continue
            self.db.add_operation(op)
            added += 1
        self.result_counts = (added, skipped)
        super().accept()


# ------------------------------------------------------------------ Réglages IA
class AiSettingsDialog(QDialog):
    """Fournisseur d'IA (Gemini ou Groq), clé d'API et modèle (facultatifs : sans clé, seul Yahoo est utilisé)."""

    HELP = {"gemini": "Clé gratuite à créer sur Google AI Studio (aistudio.google.com). Modèle conseillé : laisse la valeur proposée.",
            "groq": "Clé gratuite à créer sur console.groq.com. Modèle proposé : llama-3.3-70b-versatile "
                    "(s'il est refusé, choisis un autre modèle dans la liste de ta console Groq)."}

    def __init__(self, parent, cfg: dict):
        super().__init__(parent)
        from . import autoclass
        self._p = autoclass.PROVIDERS
        self.cfg = dict(cfg)
        self.setWindowTitle("Réglages IA")
        self.setMinimumWidth(560)
        lay = QVBoxLayout(self)
        intro = QLabel("Pour classer automatiquement les actifs que Yahoo ne sait pas classer (fonds, ETF…), l'application peut "
                       "interroger une IA. Seuls le nom et le ticker des actifs sont envoyés : jamais tes montants, quantités ou "
                       "enveloppes. Les clés restent sur ton ordinateur, dans la base de l'application.")
        intro.setWordWrap(True)
        lay.addWidget(intro)
        form = QFormLayout()
        self.provider = QComboBox()
        for k, (name, _f, _m) in self._p.items():
            self.provider.addItem(name, k)
        cur = self.cfg.get("provider", "gemini")
        self.provider.setCurrentIndex(max(0, self.provider.findData(cur)))
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.Password)
        self.key.setPlaceholderText("Clé d'API (laisser vide pour ne pas utiliser l'IA)")
        self.model = QLineEdit()
        self.order = QComboBox()
        for k, lab in autoclass.ORDERS:
            self.order.addItem(lab, k)
        cur_order = self.cfg.get("order") or (self.cfg.get("provider") if self.cfg.get("provider") in self._p else "gemini")
        self.order.setCurrentIndex(max(0, self.order.findData(cur_order)))
        form.addRow("IA interrogée(s) après Yahoo", self.order)
        form.addRow("Régler la clé de", self.provider)
        form.addRow("Clé d'API", self.key)
        form.addRow("Modèle", self.model)
        lay.addLayout(form)
        self.hint = QLabel("")
        self.hint.setObjectName("hint")
        self.hint.setWordWrap(True)
        lay.addWidget(self.hint)
        lay.addWidget(_buttons(self))
        self._shown = None
        self.provider.currentIndexChanged.connect(self._switch)
        self._switch()

    def _store(self) -> None:
        if self._shown:
            self.cfg[f"{self._shown}_key"] = self.key.text().strip()
            self.cfg[f"{self._shown}_model"] = self.model.text().strip()

    def _switch(self) -> None:
        self._store()
        prov = self.provider.currentData()
        self._shown = prov
        self.key.setText(self.cfg.get(f"{prov}_key", ""))
        self.model.setText(self.cfg.get(f"{prov}_model", "") or self._p[prov][2])
        self.hint.setText(self.HELP.get(prov, ""))

    def values(self) -> dict:
        self._store()
        out = {"provider": self.provider.currentData(), "order": self.order.currentData()}
        for prov in self._p:
            out[f"{prov}_key"] = self.cfg.get(f"{prov}_key", "")
            out[f"{prov}_model"] = self.cfg.get(f"{prov}_model", "")
        return out


# ------------------------------------------------------------------ Validation du classement automatique
class AutoClassifyDialog(QDialog):
    """Propositions de classement (Yahoo / IA) : l'utilisateur coche ce qu'il accepte avant l'enregistrement."""

    def __init__(self, parent, proposals: list, notes: list[str]):
        super().__init__(parent)
        from PySide6.QtWidgets import QHeaderView, QTableWidget, QTableWidgetItem
        self.proposals = proposals
        self.setWindowTitle("Classement automatique — à valider")
        self.resize(980, 520)
        lay = QVBoxLayout(self)
        intro = QLabel("Voici les propositions. Ce sont des estimations, surtout pour les fonds : vérifie-les, décoche celles que tu refuses. "
                       "Rien n'est enregistré avant de cliquer sur « Enregistrer les lignes cochées » ; tu pourras toujours "
                       "corriger un actif ensuite (double-clic dans la liste).")
        intro.setWordWrap(True)
        lay.addWidget(intro)
        self.table = QTableWidget(len(proposals), 4)
        self.table.setHorizontalHeaderLabels(["Actif", "Classe d'actifs", "Zone géographique", "Secteur"])
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.NoSelection)
        for r, p in enumerate(proposals):
            it = QTableWidgetItem(p.name)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked)
            self.table.setItem(r, 0, it)
            for c, (key, _t, _pr) in enumerate(alloc.AXES, start=1):
                parts = p.data.get(key)
                txt = (alloc.describe(parts) + f"   [{p.source.get(key, '')}]") if parts else "—"
                ci = QTableWidgetItem(txt)
                ci.setToolTip(txt)
                self.table.setItem(r, c, ci)
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        for c in (1, 2, 3):
            h.setSectionResizeMode(c, QHeaderView.Stretch)
        lay.addWidget(self.table, 1)
        if notes:
            n = QLabel("\n".join(notes))
            n.setWordWrap(True)
            n.setObjectName("hint")
            lay.addWidget(n)
        lay.addWidget(_buttons(self, "Enregistrer les lignes cochées"))

    def accepted_proposals(self) -> list:
        return [p for r, p in enumerate(self.proposals) if self.table.item(r, 0).checkState() == Qt.Checked]


# ------------------------------------------------------------------ Mode d'emploi
class GuideDialog(QDialog):
    """Mode d'emploi du logiciel (texte mis en forme, avec recherche simple)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        from PySide6.QtWidgets import QTextBrowser
        from . import guide
        self.setWindowTitle("Mode d'emploi")
        self.resize(900, 700)
        lay = QVBoxLayout(self)
        bar = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Rechercher dans le mode d'emploi…")
        self.search.returnPressed.connect(self.find_next)
        btn = QPushButton("Suivant")
        btn.clicked.connect(self.find_next)
        bar.addWidget(self.search, 1)
        bar.addWidget(btn)
        lay.addLayout(bar)
        self.view = QTextBrowser()
        self.view.setOpenExternalLinks(True)
        self.view.setMarkdown(guide.TEXT)
        lay.addWidget(self.view, 1)
        close = QPushButton("Fermer")
        close.clicked.connect(self.accept)
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(close)
        lay.addLayout(row)

    def find_next(self) -> None:
        text = self.search.text().strip()
        if text and not self.view.find(text):
            self.view.moveCursor(self.view.textCursor().Start)   # reprend depuis le début
            self.view.find(text)


class BenchListDialog(QDialog):
    """Choix de la liste de benchmarks proposés (parmi tes actifs, les propositions standard ou un symbole libre)."""

    def __init__(self, parent, db: Database, kind: str = "bench"):
        super().__init__(parent)
        from . import bench, indices
        self.kind = kind
        if kind == "indices":
            self.setWindowTitle("Indices de la bande du haut")
            intro = "Coche les indices à afficher en haut de la fenêtre (variation du jour). Ton choix est mémorisé sur cet ordinateur."
            current, std = indices.load_list(db), indices.DEFAULTS
            extra = indices.CANDIDATES
            placeholder = "Autre symbole Yahoo (ex. ^IBEX)"
        else:
            self.setWindowTitle("Ma liste de benchmarks")
            intro = "Coche les ETF ou actifs que tu veux voir dans le choix du benchmark. Ton choix est mémorisé sur cet ordinateur."
            current, std = bench.load_list(db), bench.SUGGESTIONS
            extra = [(a.ticker.upper(), a.name) for a in db.assets() if a.ticker] + list(bench.SUGGESTIONS)
            placeholder = "Autre symbole Yahoo (ex. SPY, CW8.PA)"
        self._std = {s for s, _l in std}
        self.resize(560, 520)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(intro))
        self.list = QListWidget()
        lay.addWidget(self.list, 1)
        have = {s for s, _l in current}
        cand: dict[str, str] = {}
        for sym, lab in current:
            cand[sym] = lab
        for sym, lab in extra:
            cand.setdefault(sym, lab)
        for sym, lab in cand.items():
            self._add(sym, lab, sym in have)
        row = QHBoxLayout()
        self.new_sym = QLineEdit()
        self.new_sym.setPlaceholderText(placeholder)
        self.new_sym.returnPressed.connect(self._add_custom)
        b = QPushButton("Ajouter")
        b.clicked.connect(self._add_custom)
        row.addWidget(self.new_sym, 1)
        row.addWidget(b)
        lay.addLayout(row)
        reset = QPushButton("Revenir aux propositions standard")
        reset.clicked.connect(self._reset)
        lay.addWidget(reset)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _add(self, sym: str, label: str, checked: bool) -> None:
        it = QListWidgetItem(f"{sym} — {label}" if label else sym)
        it.setData(Qt.UserRole, (sym, label))
        it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
        it.setCheckState(Qt.Checked if checked else Qt.Unchecked)
        self.list.addItem(it)

    def _add_custom(self) -> None:
        sym = self.new_sym.text().strip().upper()
        if not sym:
            return
        for i in range(self.list.count()):
            if self.list.item(i).data(Qt.UserRole)[0] == sym:
                self.list.item(i).setCheckState(Qt.Checked)
                self.new_sym.clear()
                return
        self._add(sym, "", True)
        self.new_sym.clear()

    def _reset(self) -> None:
        for i in range(self.list.count()):
            self.list.item(i).setCheckState(Qt.Checked if self.list.item(i).data(Qt.UserRole)[0] in self._std else Qt.Unchecked)

    def values(self) -> list[tuple[str, str]]:
        return [tuple(self.list.item(i).data(Qt.UserRole)) for i in range(self.list.count())
                if self.list.item(i).checkState() == Qt.Checked]
