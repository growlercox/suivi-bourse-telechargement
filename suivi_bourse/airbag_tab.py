"""Onglet « Airbag » : projets de trade (neutralisation, taille de position, scénario cygne noir).

Les projets sont une liste à part : ce sont des simulations, sans effet sur les enveloppes ni sur leurs opérations.
"""
from __future__ import annotations

import csv
from datetime import date, datetime
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QRectF, QThread, QUrl, Qt, Signal
from PySide6.QtGui import QColor, QDesktopServices, QPainter, QPen
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QGridLayout, QHBoxLayout, QLabel, QMessageBox,
                               QPushButton, QSlider, QTableWidgetItem, QVBoxLayout, QWidget)

from . import airbag, calc, theme
from .db import AirbagTrade
from .dialogs import _spin
from .widgets import KpiCard, NumItem, eur, fmt_num, native, pct, qty_fmt

META_RISK = "airbag_risque"          # % du capital risqué par trade (dernier utilisé)
META_SOLD = "airbag_part"            # % de la position vendue au target (dernier utilisé)
DEFAULT_RISK = 0.5
DEFAULT_SOLD = 50


def _risk_key(env_id: Optional[int]) -> str:
    return f"{META_RISK}_{env_id or 0}"


META_CAP_GLOBAL = "airbag_capital_total"      # « 1 » : le capital automatique est la valeur de toutes les enveloppes


def _sold_key(env_id: Optional[int]) -> str:
    return f"{META_SOLD}_{env_id or 0}"


def _fee_key(env_id: Optional[int]) -> str:
    return f"airbag_frais_{env_id or 0}"


ATR_MAX_AGE_DAYS = 1                     # un ATR enregistré plus vieux que ça est redemandé à Yahoo


def _atr_key(asset_id: int) -> str:
    return f"atr_{asset_id}"               # valeur enregistrée : "2.95|2026-11-16"


class AtrWorker(QThread):
    """Demande l'ATR d'un actif à Yahoo hors du thread de l'interface."""
    done = Signal(int, object, str)          # identifiant de l'actif, ATR (ou None), message d'erreur

    def __init__(self, asset_id: int, symbol: str, provider):
        super().__init__()
        self.asset_id, self.symbol, self.provider = asset_id, symbol, provider

    def run(self) -> None:  # noqa: D102
        try:
            self.done.emit(self.asset_id, self.provider(self.symbol), "")
        except Exception as e:  # noqa: BLE001
            self.done.emit(self.asset_id, None, str(e))


class RiskGauge(QWidget):
    """Jauge du scénario cygne noir : perte en % du capital si tous les stops sautent, sur une échelle de 0 à 30 %."""

    def __init__(self):
        super().__init__()
        self.share: Optional[float] = None
        self.setMinimumHeight(40)
        self.setMaximumHeight(40)

    def set_share(self, share: Optional[float]) -> None:
        self.share = share
        self.update()

    def paintEvent(self, ev):  # noqa: D102, N802
        t = theme.T
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        bar = QRectF(1, 4, self.width() - 2, 14)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(t.table_grid))
        p.drawRoundedRect(bar, 4, 4)
        if self.share:
            lv = airbag.crash_level(self.share)
            col = {"ok": t.good, "attention": t.neutral, "prudent": t.neutral, "excessif": t.bad}[lv]
            w = bar.width() * min(self.share / airbag.CRASH_SCALE, 1.0)
            p.setBrush(QColor(col))
            p.drawRoundedRect(QRectF(bar.x(), bar.y(), max(w, 4), bar.height()), 4, 4)
        x15 = bar.x() + bar.width() * airbag.CRASH_PRUDENT / airbag.CRASH_SCALE
        p.setPen(QPen(QColor(t.ink2), 1.5))
        p.drawLine(int(x15), 1, int(x15), 21)
        f = p.font()
        f.setPointSizeF(8.5)
        p.setFont(f)
        p.setPen(QColor(t.ink2))
        y = 24
        p.drawText(QRectF(0, y, 80, 14), Qt.AlignLeft, "0 %")
        p.drawText(QRectF(x15 - 90, y, 180, 14), Qt.AlignHCenter, "seuil prudent 15 %")
        p.drawText(QRectF(self.width() - 80, y, 80, 14), Qt.AlignRight, "30 %")
        p.end()


class AirbagTab(QWidget):
    def __init__(self, mw, table_factory):
        super().__init__()
        self.mw = mw                          # fenêtre principale : base, cours, enveloppe affichée
        self.editing_id: Optional[int] = None
        self._capital_auto = True
        self._setting = False                 # vrai pendant que le programme remplit lui-même les champs
        self._last_scope = object()           # dernière enveloppe affichée par la fenêtre (pour suivre ses changements)
        self.plan: Optional[airbag.Plan] = None
        self._atr_cache: dict[int, Optional[float]] = {}      # ATR connus pendant cette session (None = indisponible)
        self._atr_pending: set[int] = set()                   # actifs dont l'ATR est en cours de téléchargement
        self._atr_workers: list[AtrWorker] = []
        self._atr_editing = False             # vrai pendant que l'utilisateur tape dans « Stop en ATR »
        self._build(table_factory)

    @property
    def db(self):
        return self.mw.db

    # ------------------------------------------------------------ construction
    def _build(self, table_factory) -> None:
        vl = QVBoxLayout(self)
        vl.setSpacing(8)
        g = QGridLayout()
        g.setHorizontalSpacing(10)
        g.setVerticalSpacing(4)

        def cell(row: int, col: int, title: str, widget, span: int = 1) -> QLabel:
            lab = QLabel(title)
            lab.setObjectName("hint")
            g.addWidget(lab, row * 2, col, 1, span)
            if isinstance(widget, QWidget):
                g.addWidget(widget, row * 2 + 1, col, 1, span)
            else:
                g.addLayout(widget, row * 2 + 1, col, 1, span)
            return lab

        # ligne 1 : quel trade
        self.env_combo = QComboBox()
        self.env_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)   # largeur indépendante des noms
        self.env_combo.setMinimumContentsLength(14)
        self.env_combo.setToolTip("Le capital de référence est la valeur actuelle de cette enveloppe.")
        cell(0, 0, "Enveloppe", self.env_combo)
        self.asset_combo = QComboBox()
        self.asset_combo.setEditable(True)
        self.asset_combo.setInsertPolicy(QComboBox.NoInsert)
        self.asset_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.asset_combo.setMinimumContentsLength(18)
        self.asset_combo.lineEdit().setPlaceholderText("Choisis un actif ou tape un nom")
        self.asset_combo.setToolTip("Choisis un de tes actifs (le dernier cours connu est proposé comme prix d'achat) "
                                    "ou tape librement le nom d'un titre.")
        cell(0, 1, "Titre", self.asset_combo, 2)
        self.buy = _spin(4, min_decimals=2)
        self.buy_lab = cell(0, 3, "Prix d'achat", self.buy)
        self.mode_combo = QComboBox()
        self.mode_combo.addItem("Mon stop (support)", airbag.MODE_STOP)
        self.mode_combo.addItem("Mon target (objectif)", airbag.MODE_TARGET)
        self.mode_combo.setToolTip("Stop connu : le logiciel calcule le target minimum à atteindre.\n"
                                   "Target connu : le logiciel calcule le stop à placer.")
        cell(0, 4, "Je connais", self.mode_combo)
        self.known = _spin(4, min_decimals=2)
        self.known_lab = cell(0, 5, "Stop", self.known)
        self.known_atr = _spin(2, maximum=50)
        self.known_atr.setSuffix(" ATR")
        self.known_atr.setMaximumWidth(96)
        self.known_atr.setSingleStep(0.1)              # flèches ↑ ↓ du clavier : 0,1 ATR par pas
        self.atr_lab = cell(0, 6, "Stop en ATR", self.known_atr)

        # ligne 2 : réglages de money management
        sold_row = QHBoxLayout()
        self.sold_slider = QSlider(Qt.Horizontal)
        self.sold_slider.setRange(1, 99)
        self.sold_lab = QLabel("")
        self.sold_lab.setMinimumWidth(52)
        # la part vendue s'exprime aussi en nombre de titres : les deux champs sont liés dans les deux sens
        self.sold_qty = _spin(3, maximum=1e9)
        self.sold_qty.setSuffix(" titres")
        self.sold_qty.setMaximumWidth(120)
        self.sold_qty.setToolTip("Nombre de titres vendus au target. Tape un nombre : le curseur se place sur la part correspondante. "
                                 "Vide le champ pour revenir au curseur.")
        sold_row.addWidget(self.sold_slider, 1)
        sold_row.addWidget(self.sold_lab)
        sold_row.addWidget(self.sold_qty)
        cell(1, 0, "Part de la position vendue au target", sold_row, 2)
        cap_row = QHBoxLayout()
        self.capital = _spin(2)
        self.capital.setSuffix(" €")
        self.btn_cap = QPushButton("Env.")
        self.btn_cap.setToolTip("Reprendre la valeur actuelle de l'enveloppe choisie")
        self.btn_cap.setFixedWidth(44)
        self.btn_tot = QPushButton("Total")
        self.btn_tot.setToolTip("Prendre la valeur de toutes tes enveloppes additionnées comme capital de référence "
                                "(choix mémorisé ; le projet reste rattaché à l'enveloppe choisie)")
        self.btn_tot.setFixedWidth(48)
        cap_row.addWidget(self.capital, 1)
        cap_row.addWidget(self.btn_cap)
        cap_row.addWidget(self.btn_tot)
        self.cap_lab = cell(1, 2, "Capital", cap_row)
        self.risk = _spin(2, maximum=100)
        self.risk.setSuffix(" %")
        self.risk.setToolTip("Part du capital que tu acceptes de perdre si le stop est touché.")
        cell(1, 3, "Capital risqué", self.risk)
        self.fee = _spin(3, maximum=49)
        self.fee.setSuffix(" %")
        self.fee.setToolTip("Frais de courtage par ordre, en % du montant (comptés à l'achat et à la vente). Mémorisés par enveloppe.")
        cell(1, 4, "Frais par ordre", self.fee)
        self.chk_frac = QCheckBox("Fractions de titres")
        self.chk_frac.setToolTip("Autoriser un nombre de titres à virgule (crypto, fractions d'actions). "
                                 "Sinon, le nombre est arrondi à l'unité inférieure.")
        cell(1, 5, "", self.chk_frac)
        g.setColumnStretch(1, 1)
        g.setColumnStretch(2, 1)
        vl.addLayout(g)

        # résultats
        cards = QHBoxLayout()
        cards.setSpacing(10)
        self.k_level = KpiCard("Target à atteindre")
        self.k_rr = KpiCard("Gain / risque")
        self.k_atr = KpiCard("Stop en ATR")
        self.k_qty = KpiCard("Nombre de titres")
        # le nombre de titres est modifiable à la main : un champ remplace le chiffre de la carte
        self.qty_spin = _spin(3, maximum=1e9)
        self.qty_spin.setToolTip("Calculé d'après ton capital risqué. Tape un nombre pour fixer toi-même la quantité "
                                 "(le risque réel est alors recalculé) ; vide le champ pour revenir au calcul automatique.")
        self.qty_spin.setFrame(False)
        self.qty_spin.lineEdit().setStyleSheet("font-size: 16pt; font-weight: 600; background: transparent; border: none; "
                                               "border-bottom: 1px dashed " + theme.T.ink2 + "; padding: 0;")
        self.qty_spin.setMinimumHeight(self.k_qty.value.sizeHint().height() + 6)   # même hauteur que les autres chiffres des cartes
        self.k_qty.value.hide()
        self.k_qty.layout().insertWidget(1, self.qty_spin)
        self._qty_manual: Optional[float] = None      # quantité fixée à la main ; None = calcul automatique
        self._qty_prog = False                        # vrai pendant que le programme écrit dans le champ
        self._sold_n: Optional[float] = None          # nombre de titres vendus tapé à la main ; None = part donnée par le curseur
        self._sold_prog = False                       # vrai pendant que le programme écrit dans le curseur ou le champ
        self._sold_pct = float(DEFAULT_SOLD)          # part vendue réellement utilisée par le calcul (en %)
        self.k_inv = KpiCard("Montant investi")
        self.k_risk = KpiCard("Risque maximum")
        self.k_gain = KpiCard("Gain encaissé au target")
        for k in (self.k_level, self.k_rr, self.k_atr, self.k_qty, self.k_inv, self.k_risk, self.k_gain):
            cards.addWidget(k, 1)
        vl.addLayout(cards)

        row = QHBoxLayout()
        self.msg = QLabel("")
        self.msg.setObjectName("hint")
        self.msg.setWordWrap(True)
        row.addWidget(self.msg, 1)
        self.btn_cancel = QPushButton("Annuler la modification")
        self.btn_cancel.clicked.connect(self.cancel_edit)
        self.btn_cancel.hide()
        row.addWidget(self.btn_cancel)
        self.btn_buy = QPushButton("Acheter…")
        self.btn_buy.setToolTip("Ouvre la saisie d'un achat déjà remplie (actif, quantité et prix de ce projet) : "
                                "à valider une fois ton ordre passé chez ton courtier. Le projet est alors marqué « acheté ».")
        self.btn_buy.clicked.connect(self.buy_now)
        row.addWidget(self.btn_buy)
        self.btn_add = QPushButton("+  Ajouter à la liste")
        self.btn_add.setObjectName("primary")
        self.btn_add.clicked.connect(self.save)
        row.addWidget(self.btn_add)
        vl.addLayout(row)

        # liste des projets
        self.table = table_factory(["Titre", "Enveloppe", "Qté", "Achat", "Stop", "Target", "Vendu",
                                    "Investi", "Risque", "Gain", "G/R"], left_cols=(0, 1))
        for c, tip in ((6, "Part de la position vendue au target"), (7, "Montant investi, en euros"),
                       (8, "Perte si toute la position sort au stop, frais compris"),
                       (9, "Gain encaissé par la vente partielle au target, frais compris"),
                       (10, "Ratio gain / risque : distance au target ÷ distance au stop")):
            self.table.horizontalHeaderItem(c).setToolTip(tip)
        self.table.itemDoubleClicked.connect(lambda _it: self.edit_selected())
        self.table.setMinimumHeight(90)
        vl.addWidget(self.table, 1)
        self.summary = QLabel("")
        self.summary.setWordWrap(True)
        vl.addWidget(self.summary)
        self.gauge = RiskGauge()
        vl.addWidget(self.gauge)
        brow = QHBoxLayout()
        for text, fn in (("Modifier", self.edit_selected), ("Clôturer / rouvrir", self.toggle_closed), ("Supprimer", self.delete_selected),
                         ("Tout effacer…", self.clear_all), ("Exporter (CSV)…", self.export_csv),
                         ("Fiche imprimable…", self.export_sheet)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            brow.addWidget(b)
        brow.addStretch()
        h = QLabel("Simulations, sans effet sur tes enveloppes.")
        h.setObjectName("hint")
        h.setToolTip("Les projets de trade sont une liste à part : ils ne créent aucune opération.\n"
                     "Double-clique sur une ligne pour la modifier.")
        brow.addWidget(h)
        vl.addLayout(brow)

        # valeurs de départ et branchements
        self._setting = True
        self.risk.setValue(self._meta_float(META_RISK, DEFAULT_RISK))
        self.sold_slider.setValue(int(self._meta_float(META_SOLD, DEFAULT_SOLD)))
        self._setting = False
        self.env_combo.currentIndexChanged.connect(self._on_env_changed)
        self.asset_combo.currentIndexChanged.connect(self._on_asset_picked)
        self.asset_combo.editTextChanged.connect(lambda _t: self.recalc())
        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        self.sold_slider.valueChanged.connect(self._on_slider_moved)
        self.sold_qty.valueChanged.connect(self._on_sold_typed)
        self.sold_qty.editingFinished.connect(self._sync_sold_field)
        self.capital.valueChanged.connect(self._on_capital_edited)
        self.btn_cap.clicked.connect(self.reset_capital)
        self.btn_tot.clicked.connect(self.total_capital)
        for w in (self.buy, self.known, self.risk, self.fee):
            w.valueChanged.connect(lambda _v: self.recalc())
        self.known_atr.valueChanged.connect(self._on_atr_typed)
        self.qty_spin.valueChanged.connect(self._on_qty_typed)
        self.qty_spin.editingFinished.connect(self._sync_qty_field)
        for w in (self.buy, self.known, self.known_atr, self.capital, self.risk, self.fee, self.qty_spin, self.sold_qty):
            w.lineEdit().returnPressed.connect(self._enter_pressed)       # Entrée : ajoute le projet s'il est valide
        order = [self.env_combo, self.asset_combo, self.buy, self.mode_combo, self.known, self.known_atr, self.sold_slider,
                 self.sold_qty, self.capital, self.btn_cap, self.btn_tot, self.risk, self.fee, self.chk_frac, self.btn_add]
        for a, b in zip(order, order[1:]):
            self.setTabOrder(a, b)
        self.chk_frac.toggled.connect(lambda _on: self.recalc())

    def _load_env_settings(self) -> None:
        """Capital risqué et part vendue : derniers réglages de l'enveloppe, à défaut les derniers réglages généraux."""
        env = self.env_id()
        self.risk.setValue(self._meta_float(_risk_key(env), self._meta_float(META_RISK, DEFAULT_RISK)))
        self.sold_slider.setValue(int(self._meta_float(_sold_key(env), self._meta_float(META_SOLD, DEFAULT_SOLD))))

    def _meta_float(self, key: str, default: float) -> float:
        try:
            return float(self.db.get_meta(key, "") or default)
        except ValueError:
            return default

    # ------------------------------------------------------------ lecture du formulaire
    def env_id(self) -> Optional[int]:
        return self.env_combo.currentData()

    def asset_id(self) -> Optional[int]:
        i = self.asset_combo.findText(self.asset_combo.currentText().strip(), Qt.MatchFixedString)
        return self.asset_combo.itemData(i) if i >= 0 else None

    def currency(self) -> str:
        a = self.db.asset(self.asset_id()) if self.asset_id() else None
        return a.currency if a else "EUR"

    def fx(self) -> float:
        cur = self.currency()
        return 1.0 if cur == "EUR" else self.mw.book.fx(cur, date.today())

    def label(self) -> str:
        a = self.db.asset(self.asset_id()) if self.asset_id() else None
        return a.name if a else self.asset_combo.currentText().strip()

    def mode(self) -> str:
        return self.mode_combo.currentData()

    # ------------------------------------------------------------ capital de référence
    def _env_value(self, env_id: Optional[int]) -> float:
        """Valeur actuelle (euros) d'une enveloppe, ou de toutes les enveloppes si env_id est None."""
        envs = [e for e in self.mw.envelopes() if (not e.virtual if env_id is None else e.id == env_id)]
        if not envs:
            return 0.0
        return calc.summarize([(e, self.mw.ops_by_env.get(e.id, [])) for e in envs], self.mw.book).value

    def _capital_global(self) -> bool:
        """Vrai si le capital automatique est la valeur de toutes les enveloppes (choix mémorisé)."""
        return self.db.get_meta(META_CAP_GLOBAL, "0") == "1"

    def reset_capital(self) -> None:
        self.db.set_meta(META_CAP_GLOBAL, "0")
        self._capital_auto = True
        self._apply_auto_capital()
        self.recalc()

    def total_capital(self) -> None:
        self.db.set_meta(META_CAP_GLOBAL, "1")
        self._capital_auto = True
        self._apply_auto_capital()
        self.recalc()

    def _apply_auto_capital(self) -> None:
        if not self._capital_auto:
            return
        self._setting = True
        self.capital.setValue(round(max(self._env_value(None if self._capital_global() else self.env_id()), 0.0), 2))
        self._setting = False
        self._show_capital_source()

    def _show_capital_source(self) -> None:
        if not self._capital_auto:
            self.cap_lab.setText("Capital (saisi à la main)")
        elif self._capital_global():
            self.cap_lab.setText("Capital (total de toutes les enveloppes)")
        else:
            self.cap_lab.setText("Capital (valeur de l'enveloppe)")

    def _on_capital_edited(self, _v: float) -> None:
        if self._setting:
            return
        self._capital_auto = False
        self._show_capital_source()
        self.recalc()

    # ------------------------------------------------------------ réactions
    def _on_env_changed(self, _i: int) -> None:
        if self._setting:
            return
        self._setting = True
        self.fee.setValue(self._meta_float(_fee_key(self.env_id()), 0.0))
        self._load_env_settings()
        self._setting = False
        self._apply_auto_capital()
        self.recalc()

    def set_asset(self, asset_id: int) -> None:
        """Met l'actif dans le champ « Titre » (appelé quand on arrive sur l'onglet avec un actif sélectionné ailleurs).

        Sans effet pendant la modification d'un projet de la liste. Le prix d'achat devient le dernier cours connu ;
        le stop ou le target déjà saisi est effacé s'il concernait un autre actif."""
        i = self.asset_combo.findData(asset_id)
        if i < 0 or self.editing_id is not None:
            return
        if self.asset_id() != asset_id:
            self._reset_qty()
            self._setting = True
            self.known.setValue(0)
            self._setting = False
        self.asset_combo.setCurrentIndex(i)
        self.recalc()

    def _on_asset_picked(self, i: int) -> None:
        if self._setting or i < 0:
            return
        self._reset_qty()                  # une quantité fixée à la main ne vaut que pour le titre en cours
        aid = self.asset_combo.itemData(i)
        lp = self.db.last_price(aid) if aid else None
        if lp:
            self._setting = True
            self.buy.setValue(lp[1])
            self._setting = False
        self.recalc()

    def _on_mode_changed(self, _i: int) -> None:
        if not self._setting:
            self._reset_qty()
            self._setting = True
            self.known.setValue(0)         # l'ancien niveau n'a plus de sens : un stop n'est pas un target
            self._setting = False
        self.recalc()

    def _on_qty_typed(self, v: float) -> None:
        """Nombre de titres saisi à la main ; vide ou 0 = retour au calcul automatique."""
        if self._setting or self._qty_prog:
            return
        self._qty_manual = v if v > 0 else None
        self.recalc()

    def _sync_qty_field(self) -> None:
        """Affiche dans le champ la quantité réellement retenue (calculée, ou arrondie si les fractions sont refusées)."""
        self._qty_prog = True
        self.qty_spin.setValue(self.plan.quantity if self.plan else 0)
        self._qty_prog = False

    def _reset_qty(self) -> None:
        self._qty_manual = None
        self._sold_n = None

    def _on_slider_moved(self, _v: int) -> None:
        if self._sold_prog:
            return
        self._sold_n = None                # le curseur reprend la main
        self.recalc()

    def _on_sold_typed(self, v: float) -> None:
        """Nombre de titres vendus tapé à la main ; vide ou 0 = retour au curseur."""
        if self._setting or self._sold_prog:
            return
        self._sold_n = v if v > 0 else None
        self.recalc()

    def _sold_count(self, quantity: float) -> float:
        n = quantity * self._sold_pct / 100
        return n if self.chk_frac.isChecked() else float(round(n))

    def _sync_sold_field(self) -> None:
        """Affiche dans le champ le nombre de titres vendus qui correspond à la part retenue."""
        self._sold_prog = True
        q = self.plan.quantity if self.plan else 0
        self.sold_qty.setValue(0 if q <= 0 else self._sold_count(q))
        self._sold_prog = False

    def _quantity(self, p) -> tuple:
        """(calcul automatique, quantité tapée ou None, quantité retenue) pour le plan p."""
        auto_qty = airbag.quantity_for(self.capital.value(), self.risk.value() / 100, p.buy, p.stop, p.fee, p.fx,
                                       self.chk_frac.isChecked())
        manual = self._qty_manual
        if manual is not None:
            manual = manual if self.chk_frac.isChecked() else float(round(manual))
            if manual <= 0 or abs(manual - auto_qty) < 1e-9:
                manual = None                       # la quantité tapée est celle du calcul : on reste en automatique
        return auto_qty, manual, (auto_qty if manual is None else manual)

    def _enter_pressed(self) -> None:
        if self.btn_add.isEnabled():
            self.btn_add.click()

    def _on_atr_typed(self, mult: float) -> None:
        """Le stop devient prix d'achat − ATR saisi × ATR(14) du titre (stop = source de vérité, l'ATR en est déduit)."""
        if self._setting or self.mode() != airbag.MODE_STOP:
            return
        atr, _state = self._atr(self.asset_id())
        if not atr or self.buy.value() <= 0:
            return
        stop = self.buy.value() - mult * atr
        self._atr_editing = True
        try:
            self._setting = True
            self.known.setValue(round(stop, 4) if mult > 0 and stop > 0 else 0)
            self._setting = False
            self.recalc()
        finally:
            self._setting = False
            self._atr_editing = False

    def _sync_atr_field(self, stop_mode: bool) -> None:
        """Champ « Stop en ATR » : visible en mode stop, actif quand l'ATR du titre est connu, et à jour avec le stop saisi."""
        atr, state = self._atr(self.asset_id())
        self.atr_lab.setVisible(stop_mode)
        self.known_atr.setVisible(stop_mode)
        usable = bool(atr) and stop_mode
        self.known_atr.setEnabled(usable)
        if not usable:
            self.known_atr.setToolTip("Disponible pour un de tes actifs avec ticker, une fois son ATR chargé depuis Yahoo."
                                      if state != "loading" else "Chargement de l'ATR en cours…")
        else:
            self.known_atr.setToolTip(f"Distance du stop au prix d'achat en ATR (1 ATR = {fmt_num(atr, 2)}). "
                                      "Tape une valeur : le stop est calculé pour toi. Modifier le stop met ce champ à jour.")
        if self._atr_editing:
            return
        mult = airbag.stop_in_atr(self.buy.value(), self.known.value(), atr) if usable and self.buy.value() > 0 and self.known.value() > 0 else None
        self.known_atr.blockSignals(True)
        self.known_atr.setValue(round(mult, 2) if mult and mult > 0 else 0)
        self.known_atr.blockSignals(False)

    # ------------------------------------------------------------ calcul
    def recalc(self) -> None:
        if self._setting:
            return
        cur = self.currency()
        unit = "" if cur == "EUR" else f" ({cur})"

        def price(x: float) -> str:
            return eur(x) if cur == "EUR" else native(x, cur)

        stop_mode = self.mode() == airbag.MODE_STOP
        self.buy_lab.setText("Prix d'achat" + unit)
        self.known_lab.setText(("Stop" if stop_mode else "Target") + unit)
        self._sync_atr_field(stop_mode)
        self.k_level.title.setText("Target à atteindre" if stop_mode else "Stop à placer")
        self.plan = None
        err = ""
        sold_note = ""
        pct_sold = float(self.sold_slider.value())
        auto_qty, manual, qty = 0.0, None, 0.0
        if self.buy.value() > 0 and self.known.value() > 0:
            try:
                # avec un nombre de titres vendus tapé à la main, la part se déduit de la quantité (qui peut elle-même
                # dépendre de la part en mode « je connais mon target ») : on itère jusqu'à stabilisation
                for _ in range(60):
                    self.plan = airbag.build(self.mode(), self.buy.value(), self.known.value(),
                                             pct_sold / 100, self.fee.value() / 100)
                    self.plan.fx = self.fx()
                    auto_qty, manual, qty = self._quantity(self.plan)
                    if self._sold_n is None or qty <= 0:
                        break
                    n = self._sold_n if self.chk_frac.isChecked() else float(round(self._sold_n))
                    new = n / qty * 100
                    if new >= 99.99:
                        new = 99.99
                        sold_note = "⚠ Tu ne peux pas vendre tous les titres au target : la part vendue est limitée à 99,99 %."
                    if new < 0.01:
                        new = 0.01
                    if abs(new - pct_sold) < 1e-9:
                        break
                    pct_sold = new
            except ValueError as e:
                err = "⚠ " + str(e)
                self.plan = None
        elif self.buy.value() <= 0:
            err = "Entre un prix d'achat, puis ton stop ou ton target."
        else:
            err = "Entre ton stop (support graphique)." if stop_mode else "Entre ton target (objectif graphique)."
        p = self.plan
        self._sold_pct = pct_sold
        self.sold_lab.setText(f"{fmt_num(pct_sold, 0 if abs(pct_sold - round(pct_sold)) < 0.05 else 1)} %")
        if abs(self.sold_slider.value() - pct_sold) >= 0.5 and 1 <= round(pct_sold) <= 99:
            self._sold_prog = True                 # le curseur suit le nombre de titres tapé
            self.sold_slider.setValue(int(round(pct_sold)))
            self._sold_prog = False
        if p is None:
            if not self.sold_qty.hasFocus():
                self._sync_sold_field()
            for k in (self.k_level, self.k_rr, self.k_qty, self.k_inv, self.k_risk, self.k_gain):
                k.set("—")
            if not self.qty_spin.hasFocus():
                self._sync_qty_field()
            self._show_atr(None, None)
            self.msg.setText(err)
            self.btn_add.setEnabled(False)
            self.btn_buy.setEnabled(False)
            return
        p.fx = self.fx()
        capital, risk = self.capital.value(), self.risk.value() / 100
        p.quantity = qty
        if manual is None:
            self._qty_manual = None
        if not self.qty_spin.hasFocus():
            self._sync_qty_field()
        if not self.sold_qty.hasFocus():
            self._sync_sold_field()
        t = theme.T
        if stop_mode:
            self.k_level.set(native(p.target, cur) if cur != "EUR" else eur(p.target), pct(p.target_pct), t.good,
                             "Prix minimum auquel vendre la part choisie pour que le reste de la position ne puisse plus coûter d'argent.")
        else:
            self.k_level.set(native(p.stop, cur) if cur != "EUR" else eur(p.stop), pct(p.stop_pct), t.bad,
                             "Stop à placer sur le reste de la position une fois la vente partielle faite au target.")
        rr = p.rr
        self.k_rr.set(f"1 : {fmt_num(rr, 2)}", airbag.rr_label(rr), t.good if rr >= 2 else t.neutral if rr >= 1 else t.bad,
                      "Distance au target ÷ distance au stop. Au-dessus de 2, le gain visé vaut au moins deux fois le risque.")
        self.k_qty.set("", (f"calcul auto : {qty_fmt(auto_qty)}" if manual is not None
                            else f"× {fmt_num(p.buy, 2)} {'€' if cur == 'EUR' else cur}"), None,
                       "Nombre de titres à acheter pour que la perte au stop, frais compris, ne dépasse pas le risque choisi.\n"
                       "Tu peux taper ton propre nombre dans le champ ; vide-le pour revenir au calcul automatique.")
        self.k_inv.set(eur(p.invested, 0), f"{pct(p.invested / capital, 1, sign=False)} du capital" if capital > 0 else "")
        self.k_risk.set(eur(-p.risk, 0), f"{pct(p.risk / capital, 2, sign=False)} du capital" if capital > 0 else "", t.bad,
                        "Perte si le stop est touché avant toute vente, frais d'achat et de vente compris.")
        self.k_gain.set(eur(p.gain_locked, 0, sign=True), f"sur {qty_fmt(self._sold_count(p.quantity))} titres vendus ({self.sold_lab.text()})"
                        if p.quantity > 0 else f"sur {self.sold_lab.text()} vendus", t.good,
                        f"Gain de la vente partielle au target, frais compris : il couvre la perte du reste si le stop est touché "
                        f"ensuite ({eur(p.loss_rest, 0)}).\nSi toute la position était vendue au target : {eur(p.gain_full, 0, sign=True)}.")
        mult = self._show_atr(p, price)
        notes = []
        if airbag.atr_message(mult):
            notes.append(airbag.atr_message(mult))
        if sold_note:
            notes.append(sold_note)
        if capital <= 0:
            notes.append("Indique un capital pour calculer le nombre de titres.")
        elif p.quantity <= 0:
            notes.append("⚠ Le risque choisi est trop faible pour acheter un seul titre : augmente le capital risqué"
                         + ("." if self.chk_frac.isChecked() else " ou coche « Fractions de titres »."))
        elif manual is not None and capital > 0 and p.risk > capital * risk * 1.0001:
            notes.append(f"⚠ Avec {qty_fmt(p.quantity)} titres, le risque ({eur(p.risk, 0)}, {pct(p.risk / capital, 2, sign=False)} du capital) "
                         f"dépasse le capital risqué choisi ({pct(risk, 2, sign=False)}).")
        elif p.invested > capital * 1.0001:
            notes.append(f"⚠ La position ({eur(p.invested, 0)}) dépasse le capital : le stop est très proche du prix d'achat. "
                         "Éloigne le stop ou réduis le capital risqué.")
        if cur != "EUR":
            notes.append(f"Prix en {cur}, montants convertis en euros (1 {cur} = {fmt_num(p.fx, 4)} €).")
        self.msg.setText("  ".join(notes))
        self.btn_add.setEnabled(p.quantity > 0 and bool(self.label()))
        self.btn_buy.setEnabled(p.quantity > 0 and bool(self.label()))
        if p.quantity > 0 and not self.label():
            self.msg.setText("Indique le titre concerné pour pouvoir ajouter ce projet à la liste.")

    # ------------------------------------------------------------ ATR (volatilité du titre)
    def _atr(self, asset_id: Optional[int]) -> tuple[Optional[float], str]:
        """(ATR, état) pour un actif : état "ok", "loading" (téléchargement en cours) ou "none" (indisponible).

        L'ATR vient de Yahoo (plus hauts et plus bas) ; il est gardé en base pour la journée afin de ne pas
        interroger le réseau à chaque frappe."""
        if asset_id is None:
            return None, "none"
        if asset_id in self._atr_cache:
            v = self._atr_cache[asset_id]
            return v, "ok" if v else "none"
        if asset_id in self._atr_pending:
            return None, "loading"
        saved = self._saved_atr(asset_id)
        if saved and (date.today() - saved[1]).days <= ATR_MAX_AGE_DAYS:
            self._atr_cache[asset_id] = saved[0]
            return saved[0], "ok"
        asset = self.db.asset(asset_id)
        if asset is None or not asset.ticker:
            self._atr_cache[asset_id] = saved[0] if saved else None      # fonds sans ticker : pas d'ATR
            return self._atr_cache[asset_id], "ok" if saved else "none"
        self._atr_pending.add(asset_id)
        w = AtrWorker(asset_id, asset.ticker, self.mw.atr_provider)
        w.done.connect(self._on_atr)
        w.finished.connect(lambda w=w: self._atr_workers.remove(w) if w in self._atr_workers else None)
        self._atr_workers.append(w)
        w.start()
        return None, "loading"

    def _saved_atr(self, asset_id: int) -> Optional[tuple[float, date]]:
        try:
            v, d = self.db.get_meta(_atr_key(asset_id), "").split("|")
            return float(v), date.fromisoformat(d)
        except ValueError:
            return None

    def _on_atr(self, asset_id: int, value, error: str) -> None:
        self._atr_pending.discard(asset_id)
        if value:
            self._atr_cache[asset_id] = float(value)
            self.db.set_meta(_atr_key(asset_id), f"{float(value)!r}|{date.today().isoformat()}")
        else:
            saved = self._saved_atr(asset_id)                  # échec : on garde l'ancienne valeur si elle existe
            self._atr_cache[asset_id] = saved[0] if saved else None
        self.recalc()

    def wait_workers(self, ms: int = 5000) -> None:
        """Attend la fin des téléchargements en cours (fermeture de la fenêtre)."""
        for w in list(self._atr_workers):
            if w.isRunning():
                w.wait(ms)

    def _show_atr(self, plan: Optional[airbag.Plan], price) -> Optional[float]:
        """Remplit la carte « Stop en ATR » ; renvoie la distance du stop en ATR si elle est connue."""
        aid = self.asset_id()
        atr, state = self._atr(aid)
        tip = ("ATR(14) : amplitude moyenne d'une séance du titre (moyenne de Wilder sur 14 séances, données Yahoo, "
               "écarts d'ouverture compris).\nUn stop à moins de 1,5 ATR du prix d'achat reste dans le bruit habituel du titre "
               "et peut être touché sans que ton idée soit invalidée.")
        if aid is None:
            self.k_atr.set("—", "choisis un de tes actifs", None, tip)
            return None
        if state == "loading":
            self.k_atr.set("…", "calcul de l'ATR", None, tip)
            return None
        if not atr:
            self.k_atr.set("—", "ATR indisponible", None, "Yahoo n'a pas fourni assez de séances pour calculer l'ATR de cet actif.")
            return None
        mult = airbag.stop_in_atr(plan.buy, plan.stop, atr) if plan is not None else None
        if mult is None:
            self.k_atr.set("—", f"ATR(14) : {price(atr) if price else fmt_num(atr, 2)}", None, tip)
            return None
        col = {"tight": theme.T.bad, "snug": theme.T.neutral, "ok": theme.T.good}[airbag.atr_level(mult)]
        self.k_atr.set(f"{fmt_num(mult, 1)} ATR", f"ATR(14) : {price(atr)}", col, tip)
        return mult

    # ------------------------------------------------------------ liste
    def trades(self) -> list[AirbagTrade]:
        """Projets affichés : tous en vue globale, sinon ceux de l'enveloppe ouverte."""
        return self.db.airbag_trades(self.mw.scope)

    @staticmethod
    def plan_of(t: AirbagTrade) -> airbag.Plan:
        return airbag.Plan(t.buy, t.stop, t.target, t.sold_pct / 100, t.fee_pct / 100, t.fx, t.quantity)

    def scope_capital(self, trades: list[AirbagTrade]) -> float:
        """Capital de référence du scénario cygne noir : valeur de ce qui est affiché, sinon le capital saisi dans les projets."""
        v = self._env_value(self.mw.scope)
        return v if v > 0 else max((t.capital for t in trades), default=0.0)

    def refresh(self) -> None:
        """Appelé à chaque rechargement de la fenêtre (changement d'enveloppe, nouveaux cours, opération saisie…)."""
        self._setting = True
        first = self.env_combo.count() == 0
        keep_env = shown_env = self.env_id()
        if self.mw.scope != self._last_scope and self.editing_id is None:
            keep_env = self.mw.scope                  # l'utilisateur vient d'ouvrir une autre enveloppe : on la suit
        self._last_scope = self.mw.scope
        self.env_combo.clear()
        self.env_combo.addItem("Toutes (vue globale)", None)
        for e in self.mw.envelopes():
            self.env_combo.addItem(e.name, e.id)
        i = self.env_combo.findData(keep_env)
        self.env_combo.setCurrentIndex(i if i >= 0 else 0)
        text = self.asset_combo.currentText()
        self.asset_combo.clear()
        for a in self.db.assets():
            self.asset_combo.addItem(f"{a.name} ({a.ticker})" if a.ticker else a.name, a.id)
        self.asset_combo.setCurrentIndex(-1)
        self.asset_combo.setEditText(text)
        if self.editing_id is None and (first or self.env_id() != shown_env):
            self.fee.setValue(self._meta_float(_fee_key(self.env_id()), 0.0))     # frais mémorisés pour cette enveloppe
            self._load_env_settings()
        self._setting = False
        self._apply_auto_capital()
        self._show_capital_source()
        self.recalc()
        self.fill_table()

    def fill_table(self) -> None:
        trades = self.trades()
        names = {e.id: e.name for e in self.mw.envelopes()}
        t = self.table
        t.setSortingEnabled(False)
        t.begin_fill()
        t.setRowCount(len(trades))
        t.setColumnHidden(1, self.mw.scope is not None)
        th = theme.T
        for r, tr in enumerate(trades):
            p = self.plan_of(tr)
            cur = tr.currency

            def price(x: float) -> str:
                return eur(x) if cur == "EUR" else native(x, cur)

            it = QTableWidgetItem(("⊘ " if tr.closed else "✓ " if tr.executed else "") + tr.label)
            it.setData(Qt.UserRole, tr.id)
            if tr.closed:
                it.setForeground(QColor(th.ink3))
            d = tr.created or date.today()
            it.setToolTip(f"Projet créé le {d.strftime('%d/%m/%Y')} · capital de référence {eur(tr.capital, 0)} · "
                          f"risque {fmt_num(tr.risk_pct, 2)} % · frais {fmt_num(tr.fee_pct, 3)} % par ordre"
                          + (f"\n✓ Acheté le {tr.executed.strftime('%d/%m/%Y')} : ce projet est devenu une vraie position." if tr.executed else "")
                          + (f"\n⊘ Clôturé le {tr.closed.strftime('%d/%m/%Y')} : son stop n'est plus surveillé et il ne compte plus dans les totaux."
                             if tr.closed else ""))
            t.setItem(r, 0, it)
            t.setItem(r, 1, QTableWidgetItem(names.get(tr.envelope_id, "Vue globale")))
            t.setItem(r, 2, NumItem(qty_fmt(p.quantity), p.quantity))
            t.setItem(r, 3, NumItem(price(p.buy), p.buy))
            t.setItem(r, 4, NumItem(f"{price(p.stop)} ({pct(p.stop_pct, 1)})", p.stop_pct, th.bad))
            t.setItem(r, 5, NumItem(f"{price(p.target)} ({pct(p.target_pct, 1)})", p.target_pct, th.good))
            t.setItem(r, 6, NumItem(f"{fmt_num(tr.sold_pct, 0)} %", tr.sold_pct))
            t.setItem(r, 7, NumItem(eur(p.invested, 0), p.invested))
            t.setItem(r, 8, NumItem(eur(-p.risk, 0), p.risk, th.bad, bold=True))
            gi = NumItem(eur(p.gain_locked, 0, sign=True), p.gain_locked, th.good)
            gi.setToolTip(f"Si toute la position était vendue au target : {eur(p.gain_full, 0, sign=True)}")
            t.setItem(r, 9, gi)
            rr = p.rr
            t.setItem(r, 10, NumItem("—" if rr is None else f"1 : {fmt_num(rr, 2)}", rr or 0.0,
                                     None if rr is None else th.good if rr >= 2 else th.neutral if rr >= 1 else th.bad))
        t.setSortingEnabled(True)
        t.end_fill()
        self.gauge.setVisible(bool(trades))
        if not trades:
            self.summary.setText("Aucun projet de trade pour le moment : remplis le formulaire puis clique sur « Ajouter à la liste ».")
            self.summary.setStyleSheet(f"color:{th.ink2};")
            return
        live = [x for x in trades if not x.closed]          # les projets clôturés ne comptent plus dans les totaux
        plans = [self.plan_of(x) for x in live]
        capital = self.scope_capital(trades)
        inv, risk, gain = sum(p.invested for p in plans), sum(p.risk for p in plans), sum(p.gain_locked for p in plans)
        share = airbag.crash_share([p.risk for p in plans], capital)
        n = len(live)
        txt = (f"{n} projet{'s' if n > 1 else ''}" + (f" (+ {len(trades) - n} clôturé{'s' if len(trades) - n > 1 else ''})" if len(trades) > n else "")
               + f" · investi {eur(inv, 0)}"
               + (f" ({pct(inv / capital, 1, sign=False)} du capital)" if capital > 0 else "")
               + f" · cygne noir, si tous les stops sautent en même temps : {eur(-risk, 0)}"
               + (f", soit {pct(share, 2, sign=False)} du capital" if share is not None else "")
               + f" · gain encaissé si tous les targets sont atteints : {eur(gain, 0, sign=True)}.")
        warn = airbag.crash_message(share)
        lv = airbag.crash_level(share)
        self.summary.setText(txt + ("\n" + warn if warn else ""))
        self.summary.setStyleSheet(f"color:{th.bad if lv == 'excessif' else th.neutral if lv == 'prudent' else th.ink};")
        self.gauge.set_share(share)

    def _selected_id(self) -> Optional[int]:
        r = self.table.currentRow()
        it = self.table.item(r, 0) if r >= 0 else None
        return it.data(Qt.UserRole) if it else None

    def _need_selection(self) -> Optional[int]:
        tid = self._selected_id()
        if tid is None:
            QMessageBox.information(self, "Sélection", "Sélectionne d'abord un projet dans le tableau.")
        return tid

    # ------------------------------------------------------------ actions
    def save(self) -> Optional[int]:
        """Ajoute le projet affiché à la liste (ou met à jour celui en cours de modification). Renvoie son identifiant."""
        p = self.plan
        if p is None or p.quantity <= 0 or not self.label():
            return None
        tr = AirbagTrade(id=self.editing_id or 0, envelope_id=self.env_id(), asset_id=self.asset_id(), label=self.label(),
                         buy=p.buy, stop=p.stop, target=p.target, sold_pct=float(self._sold_pct),
                         fee_pct=self.fee.value(), risk_pct=self.risk.value(), capital=self.capital.value(),
                         quantity=p.quantity, currency=self.currency(), fx=p.fx, mode=self.mode())
        if self.editing_id is not None:
            self.db.update_airbag_trade(tr)
            tid = self.editing_id
            self.mw.statusBar().showMessage(f"Projet « {tr.label} » mis à jour.", 5000)
        else:
            tid = self.db.add_airbag_trade(tr)
            self.mw.statusBar().showMessage(f"Projet « {tr.label} » ajouté à la liste.", 5000)
        self.db.set_meta(_fee_key(tr.envelope_id), repr(tr.fee_pct))
        self.db.set_meta(META_RISK, repr(tr.risk_pct))
        self.db.set_meta(META_SOLD, repr(tr.sold_pct))
        self.db.set_meta(_risk_key(tr.envelope_id), repr(tr.risk_pct))
        self.db.set_meta(_sold_key(tr.envelope_id), repr(tr.sold_pct))
        self.cancel_edit()
        self.fill_table()
        return tid

    def buy_now(self) -> None:
        """Ouvre la saisie d'achat préremplie ; une fois validée, enregistre le projet et le marque « acheté »."""
        p = self.plan
        if p is None or p.quantity <= 0 or not self.label():
            return
        from .dialogs import OperationDialog
        envs = self.mw.envelopes()
        if not envs:
            QMessageBox.information(self, "Aucune enveloppe", "Crée d'abord une enveloppe.")
            return
        fees = p.quantity * p.buy * p.fx * self.fee.value() / 100
        note = f"Airbag : stop {fmt_num(p.stop, 2)}, target {fmt_num(p.target, 2)}"
        before = self.mw._assets_snapshot()
        dlg = OperationDialog(self.mw, self.db, envs, default_env=self.env_id(), preset_kind="achat", preset_asset=self.asset_id(),
                              preset_qty=p.quantity, preset_price=p.buy, preset_fees=fees, preset_note=note)
        if not dlg.exec():
            return
        op = dlg.operation()
        self.db.add_operation(op)
        tid = self.save()
        if tid is not None:
            self.db.mark_airbag_executed(tid, op.date)
            self.fill_table()
        self.mw.after_data_change()
        self.mw._refresh_changed_assets(before)
        self.mw.statusBar().showMessage("Achat enregistré ; le projet est marqué « acheté ».", 6000)

    def edit_selected(self) -> None:
        tid = self._need_selection()
        if tid is not None:
            self.load(tid)

    def load(self, trade_id: int) -> None:
        """Recharge un projet dans le formulaire pour le modifier."""
        tr = next((x for x in self.db.airbag_trades() if x.id == trade_id), None)
        if tr is None:
            return
        self._setting = True
        self.editing_id = tr.id
        self._qty_manual = tr.quantity          # la quantité enregistrée est conservée ; égale au calcul, elle redevient automatique
        i = self.env_combo.findData(tr.envelope_id)
        self.env_combo.setCurrentIndex(i if i >= 0 else 0)
        i = self.asset_combo.findData(tr.asset_id) if tr.asset_id else -1
        self.asset_combo.setCurrentIndex(i)
        if i < 0:
            self.asset_combo.setEditText(tr.label)
        self.mode_combo.setCurrentIndex(self.mode_combo.findData(tr.mode))
        self.buy.setValue(tr.buy)
        self.known.setValue(tr.target if tr.mode == airbag.MODE_TARGET else tr.stop)
        self._sold_prog = True
        self.sold_slider.setValue(max(1, min(99, int(round(tr.sold_pct)))))
        self._sold_prog = False
        # une part qui n'est pas ronde (33,9 %) vient d'un nombre de titres tapé : on le retrouve pour la reproduire
        self._sold_n = None if abs(tr.sold_pct - round(tr.sold_pct)) < 1e-6 else tr.sold_pct / 100 * tr.quantity
        self.fee.setValue(tr.fee_pct)
        self.risk.setValue(tr.risk_pct)
        self.capital.setValue(tr.capital)
        self._capital_auto = False
        self.chk_frac.setChecked(abs(tr.quantity - round(tr.quantity)) > 1e-9)
        self._setting = False
        self._show_capital_source()
        self.btn_add.setText("Mettre à jour ce projet")
        self.btn_cancel.show()
        self.recalc()

    def cancel_edit(self) -> None:
        self.editing_id = None
        self._reset_qty()
        self.btn_add.setText("+  Ajouter à la liste")
        self.btn_cancel.hide()

    def delete_selected(self) -> None:
        tid = self._need_selection()
        if tid is None:
            return
        self.db.delete_airbag_trade(tid)
        if self.editing_id == tid:
            self.cancel_edit()
        self.mw.reload()                 # l'alerte de stop (bandeau, colonne Positions) tient compte du projet supprimé

    def toggle_closed(self) -> None:
        """Clôture le projet sélectionné (stop exécuté, vendu, abandonné) : plus d'alerte ni de colonne « Stop » ; le rouvre s'il l'était."""
        tid = self._need_selection()
        if tid is None:
            return
        tr = next((x for x in self.db.airbag_trades() if x.id == tid), None)
        if tr is None:
            return
        if tr.closed:
            self.db.set_airbag_closed(tid, None)
        elif not tr.executed:
            QMessageBox.information(self, "Clôturer", "Seuls les projets achetés (✓) sont suivis par l'alerte de stop : "
                                    "celui-ci n'a rien à clôturer. Tu peux simplement le supprimer.")
            return
        else:
            self.db.set_airbag_closed(tid, date.today())
        self.mw.reload()

    def clear_all(self) -> None:
        trades = self.trades()
        if not trades:
            return
        where = "de cette enveloppe" if self.mw.scope is not None else "de toutes les enveloppes"
        if QMessageBox.question(self, "Tout effacer", f"Supprimer les {len(trades)} projet(s) de trade {where} ? "
                                "Tes enveloppes et leurs opérations ne sont pas touchées.") != QMessageBox.Yes:
            return
        for tr in trades:
            self.db.delete_airbag_trade(tr.id)
        self.cancel_edit()
        self.mw.reload()

    # ------------------------------------------------------------ exports
    def _rows(self, only_id: Optional[int] = None) -> list[dict]:
        names = {e.id: e.name for e in self.mw.envelopes()}
        return [{"label": t.label, "envelope": names.get(t.envelope_id, "Vue globale"), "currency": t.currency,
                 "plan": self.plan_of(t), "trade": t} for t in self.trades() if only_id is None or t.id == only_id]

    def sheet_html(self, only_id: Optional[int] = None) -> str:
        rows = self._rows(only_id)
        trades = [r["trade"] for r in rows]
        if only_id is not None and trades:
            title, capital = f"Fiche trade : {trades[0].label}", trades[0].capital
        else:
            title = "Projets de trade : " + (self.mw.title.text() if self.mw.scope is not None else "toutes les enveloppes")
            capital = self.scope_capital(trades)
        return airbag.report_html(rows, capital, title, datetime.now().strftime("%d/%m/%Y %H:%M"))

    def export_sheet(self) -> None:
        if not self.trades():
            QMessageBox.information(self, "Rien à exporter", "Ajoute d'abord un projet de trade à la liste.")
            return
        only = self._selected_id()
        default = Path.home() / f"airbag_{date.today().isoformat()}.html"
        path, _ = QFileDialog.getSaveFileName(self, "Fiche imprimable" + (" (projet sélectionné)" if only else " (toute la liste)"),
                                              str(default), "Page web (*.html)")
        if not path:
            return
        Path(path).write_text(self.sheet_html(only), encoding="utf-8")
        QDesktopServices.openUrl(QUrl.fromLocalFile(path))
        self.mw.statusBar().showMessage(f"Fiche créée : {path} (imprime-la ou enregistre-la en PDF depuis le navigateur)", 8000)

    def write_csv(self, path: str) -> int:
        rows = self._rows()

        def n(x: float) -> str:
            return str(round(x, 6)).replace(".", ",")

        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(["date", "enveloppe", "titre", "devise", "quantite", "achat", "stop", "target", "part_vendue_pct",
                        "frais_pct", "capital_eur", "risque_pct", "investi_eur", "risque_eur", "gain_encaisse_eur",
                        "gain_si_tout_vendu_eur", "gain_sur_risque"])
            for r in rows:
                t, p = r["trade"], r["plan"]
                w.writerow([(t.created or date.today()).isoformat(), r["envelope"], t.label, t.currency, n(p.quantity), n(p.buy),
                            n(p.stop), n(p.target), n(t.sold_pct), n(t.fee_pct), n(t.capital), n(t.risk_pct), n(p.invested),
                            n(p.risk), n(p.gain_locked), n(p.gain_full), n(p.rr or 0)])
        return len(rows)

    def export_csv(self) -> None:
        if not self.trades():
            QMessageBox.information(self, "Rien à exporter", "Ajoute d'abord un projet de trade à la liste.")
            return
        path, _ = QFileDialog.getSaveFileName(self, "Exporter les projets de trade", str(Path.home() / "airbag.csv"), "CSV (*.csv)")
        if path:
            self.write_csv(path)
            self.mw.statusBar().showMessage(f"Exporté : {path}", 6000)
