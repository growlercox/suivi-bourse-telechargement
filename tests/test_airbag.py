"""Airbag : calculs de neutralisation et de taille de position, stockage des projets, onglet."""
import os
from datetime import date, timedelta

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from suivi_bourse import airbag
from suivi_bourse.db import AirbagTrade, Database, Operation
from suivi_bourse.mainwindow import MainWindow


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


# ---------------------------------------------------------------- calculs
def test_target_minimum_sans_frais():
    # achat 100, stop 90, moitié vendue : il faut vendre à 110 pour couvrir la perte de l'autre moitié
    p = airbag.build(airbag.MODE_STOP, 100, 90, 0.5)
    assert p.target == pytest.approx(110)
    assert p.rr == pytest.approx(1.0)
    # un tiers vendu : le gain du tiers doit couvrir la perte des deux tiers -> target 120
    assert airbag.neutral_target(100, 90, 1 / 3) == pytest.approx(120)


def test_stop_calcule_sans_frais():
    p = airbag.build(airbag.MODE_TARGET, 100, 130, 0.5)
    assert p.stop == pytest.approx(70)
    assert p.rr == pytest.approx(1.0)
    assert airbag.neutral_stop(100, 120, 0.25) == pytest.approx(100 - 0.25 * 20 / 0.75)


def test_les_deux_sens_sont_reciproques():
    for sold in (0.2, 0.5, 0.8):
        for fee in (0.0, 0.005):
            t = airbag.neutral_target(57.3, 51.0, sold, fee)
            assert airbag.neutral_stop(57.3, t, sold, fee) == pytest.approx(51.0)


@pytest.mark.parametrize("fee", [0.0, 0.001, 0.005, 0.02])
def test_neutralisation_exacte_frais_compris(fee):
    # le gain encaissé sur la part vendue égale la perte du reste : le trade ne coûte plus rien, frais compris
    for mode, known in ((airbag.MODE_STOP, 92.0), (airbag.MODE_TARGET, 125.0)):
        p = airbag.build(mode, 100, known, 0.4, fee)
        p.quantity = 37
        assert p.gain_locked == pytest.approx(p.loss_rest)
        # vérification directe des flux : achat de 37 titres, vente de 40 % au target, du reste au stop
        cash = -37 * 100 * (1 + fee) + 37 * 0.4 * p.target * (1 - fee) + 37 * 0.6 * p.stop * (1 - fee)
        assert cash == pytest.approx(0, abs=1e-9)


def test_les_frais_eloignent_le_target():
    assert airbag.neutral_target(100, 90, 0.5, 0.005) > airbag.neutral_target(100, 90, 0.5)
    assert airbag.neutral_stop(100, 130, 0.5, 0.005) > airbag.neutral_stop(100, 130, 0.5)


@pytest.mark.parametrize("args", [
    (airbag.MODE_STOP, 0, 90, 0.5), (airbag.MODE_STOP, 100, 0, 0.5), (airbag.MODE_STOP, 100, 100, 0.5),
    (airbag.MODE_STOP, 100, 105, 0.5), (airbag.MODE_TARGET, 100, 100, 0.5), (airbag.MODE_TARGET, 100, 95, 0.5),
    (airbag.MODE_STOP, 100, 90, 0.0), (airbag.MODE_STOP, 100, 90, 1.0),
    (airbag.MODE_TARGET, 100, 300, 0.9),          # la vente au target rembourse tout : pas de stop positif
])
def test_saisies_incoherentes_refusees(args):
    with pytest.raises(ValueError):
        airbag.build(*args)


def test_target_qui_ne_couvre_pas_les_frais():
    with pytest.raises(ValueError):
        airbag.neutral_stop(100, 100.5, 0.5, fee=0.005)


def test_taille_de_position():
    # 10 000 € de capital, 0,5 % risqué = 50 € ; perte de 10 € par titre -> 5 titres
    assert airbag.quantity_for(10_000, 0.005, 100, 90) == 5
    # arrondi vers le bas : 50 / 7 = 7,14 -> 7
    assert airbag.quantity_for(10_000, 0.005, 100, 93) == 7
    # frais de 0,5 % par ordre : perte par titre = 100,5 − 89,55 = 10,95 -> 4 titres
    assert airbag.quantity_for(10_000, 0.005, 100, 90, fee=0.005) == 4
    # actif en dollars (1 $ = 0,90 €) : perte de 9 € par titre -> 5 titres
    assert airbag.quantity_for(10_000, 0.005, 100, 90, fx=0.9) == 5
    assert airbag.quantity_for(10_000, 0.005, 100, 90, fx=1.2) == 4
    # crypto : fractions autorisées, 4 décimales, toujours arrondi vers le bas
    assert airbag.quantity_for(10_000, 0.005, 90_000, 80_000) == 0
    assert airbag.quantity_for(10_000, 0.005, 90_000, 80_000, fractional=True) == pytest.approx(0.005)
    assert airbag.quantity_for(10_000, 0.01, 90_000, 83_000, fractional=True) == pytest.approx(0.0142)
    for bad in ((0, 0.005, 100, 90), (10_000, 0, 100, 90), (10_000, 0.005, 100, 100)):
        assert airbag.quantity_for(*bad) == 0


def test_le_risque_reel_ne_depasse_jamais_le_risque_choisi():
    for buy, stop, fee, fx in ((100, 90, 0.0, 1.0), (37.42, 35.1, 0.004, 1.0), (512.3, 470.0, 0.001, 0.92)):
        p = airbag.build(airbag.MODE_STOP, buy, stop, 0.5, fee)
        p.fx = fx
        p.quantity = airbag.quantity_for(25_000, 0.01, buy, stop, fee, fx)
        assert 0 < p.risk <= 250 + 1e-9
        assert p.risk + p.unit_loss * fx > 250          # un titre de plus dépasserait


def test_montants_du_plan():
    p = airbag.Plan(100, 90, 110, sold=0.5, fee=0.0, fx=1.0, quantity=5)
    assert p.invested == 500
    assert p.risk == 50                    # toute la position au stop
    assert p.gain_locked == 25             # la moitié vendue à +10
    assert p.loss_rest == 25               # l'autre moitié au stop : couverte
    assert p.gain_full == 50               # et non le gain « tout vendu », qui surestimait le projet
    assert p.stop_pct == pytest.approx(-0.10) and p.target_pct == pytest.approx(0.10)
    q = airbag.Plan(100, 90, 110, sold=0.5, fee=0.01, fx=0.5, quantity=10)
    assert q.unit_loss == pytest.approx(101 - 89.1)
    assert q.unit_gain == pytest.approx(108.9 - 101)
    assert q.risk == pytest.approx(10 * 11.9 * 0.5)
    assert q.fees_total == pytest.approx(10 * 0.01 * 210 * 0.5)


def test_cygne_noir():
    assert airbag.crash_share([50, 150], 10_000) == pytest.approx(0.02)
    assert airbag.crash_share([50], 0) is None
    assert [airbag.crash_level(x) for x in (None, 0.05, 0.12, 0.151, 0.21)] == ["ok", "ok", "attention", "prudent", "excessif"]
    assert airbag.crash_message(0.05) == "" and "15 %" in airbag.crash_message(0.17) and "excessive" in airbag.crash_message(0.25)
    assert airbag.rr_label(2.0) == "favorable" and airbag.rr_label(1.5) == "acceptable" and airbag.rr_label(0.5) == "risqué"


def test_fiche_imprimable_echappe_le_texte():
    rows = [{"label": "<b>Test & Co</b>", "envelope": "PEA", "currency": "EUR", "plan": airbag.Plan(100, 90, 110, quantity=5)}]
    html = airbag.report_html(rows, 10_000, "Projets", "15/11/2026")
    assert "&lt;b&gt;Test &amp; Co&lt;/b&gt;" in html and "<b>Test" not in html
    assert "0,5 %" in html                 # 50 € de risque sur 10 000 €


# ---------------------------------------------------------------- base de données
def _trade(env=None, asset=None, label="Alpha", qty=5.0) -> AirbagTrade:
    return AirbagTrade(0, env, asset, label, buy=100, stop=90, target=110, sold_pct=50, fee_pct=0.1, risk_pct=0.5,
                       capital=10_000, quantity=qty)


def test_db_projets(tmp_path):
    db = Database(tmp_path / "t.db")
    e1, e2 = db.add_envelope("PEA", "PEA", False), db.add_envelope("CTO", "CTO", False)
    a = db.add_asset("AAA", "Alpha", "USD")
    t1 = db.add_airbag_trade(_trade(e1, a))
    t2 = db.add_airbag_trade(_trade(e2, None, "Libre"))
    t3 = db.add_airbag_trade(_trade(None, None, "Global"))
    assert [t.id for t in db.airbag_trades()] == [t1, t2, t3]
    assert [t.id for t in db.airbag_trades(e1)] == [t1]
    got = db.airbag_trades(e1)[0]
    assert (got.label, got.buy, got.stop, got.target, got.quantity, got.fee_pct, got.created) == ("Alpha", 100, 90, 110, 5, 0.1, date.today())
    got.stop, got.quantity, got.mode = 92.0, 6.0, "target"
    db.update_airbag_trade(got)
    again = db.airbag_trades(e1)[0]
    assert (again.stop, again.quantity, again.mode) == (92.0, 6.0, "target")
    db.delete_asset(a)                         # l'actif supprimé : le projet reste, avec son libellé
    assert db.airbag_trades(e1)[0].asset_id is None and db.airbag_trades(e1)[0].label == "Alpha"
    db.delete_envelope(e1)                     # l'enveloppe supprimée emporte ses projets, pas ceux des autres
    assert [t.id for t in db.airbag_trades()] == [t2, t3]
    db.delete_airbag_trade(t2)
    assert [t.id for t in db.airbag_trades()] == [t3]


def test_db_fusion_d_actifs_reporte_les_projets(tmp_path):
    db = Database(tmp_path / "t.db")
    a, b = db.add_asset("AAA", "Alpha", "EUR"), db.add_asset("", "Alpha bis", "EUR")
    db.add_airbag_trade(_trade(None, b))
    db.merge_assets(a, [b])
    assert db.airbag_trades()[0].asset_id == a


def test_base_existante_recoit_la_table(tmp_path):
    import sqlite3
    path = tmp_path / "ancienne.db"
    Database(path).close()
    con = sqlite3.connect(path)
    con.execute("DROP TABLE airbag_trades")     # base créée par une version antérieure du logiciel
    con.commit()
    con.close()
    db = Database(path)
    assert db.airbag_trades() == []


# ---------------------------------------------------------------- onglet
def _window(tmp_path):
    db = Database(tmp_path / "t.db")
    pea = db.add_envelope("PEA", "PEA", False)
    cto = db.add_envelope("CTO", "CTO", False)
    a = db.add_asset("AAA", "Alpha", "EUR")
    u = db.add_asset("UUU", "Usco", "USD")
    d0 = date.today() - timedelta(days=40)
    db.add_operation(Operation(0, pea, a, d0, "achat", 100, 80.0))        # 100 titres, cours 100 -> 10 000 €
    db.add_operation(Operation(0, cto, a, d0, "achat", 50, 80.0))         # 50 titres -> 5 000 €
    db.save_prices(a, [(d0, 80.0), (date.today(), 100.0)])
    db.save_prices(u, [(date.today(), 200.0)])
    db.save_fx("USD", [(date.today(), 0.9)])
    w = MainWindow(db)
    w.atr_provider = lambda symbol: None          # jamais de réseau dans les tests
    w.low_provider = lambda symbol, since: None
    return db, w, pea, cto, a, u


def test_onglet_calcule_et_enregistre(app, tmp_path):
    db, w, pea, cto, a, u = _window(tmp_path)
    tab = w.airbag_tab
    assert w.tabs.tabText(w.tabs.indexOf(tab)) == "Airbag"
    # vue globale : capital = valeur de toutes les enveloppes
    assert tab.env_id() is None and tab.capital.value() == pytest.approx(15_000)
    assert tab.plan is None and not tab.btn_add.isEnabled()
    # on choisit l'enveloppe PEA : son capital, puis l'actif : son dernier cours
    tab.env_combo.setCurrentIndex(tab.env_combo.findData(pea))
    assert tab.capital.value() == pytest.approx(10_000)
    tab.asset_combo.setCurrentIndex(tab.asset_combo.findData(a))
    assert tab.buy.value() == pytest.approx(100) and tab.asset_id() == a
    tab.known.setValue(90)
    assert tab.plan.target == pytest.approx(110) and tab.plan.quantity == 5      # 0,5 % de 10 000 € = 50 €
    assert tab.qty_spin.value() == 5 and "110,00" in tab.k_level.value.text()
    assert tab.k_level.title.text() == "Target à atteindre"
    assert tab.btn_add.isEnabled()
    tid = tab.save()
    tr = db.airbag_trades()[0]
    assert (tr.id, tr.envelope_id, tr.asset_id, tr.label, tr.quantity, tr.target, tr.capital) == (tid, pea, a, "Alpha", 5, 110, 10_000)
    assert tab.table.rowCount() == 1 and tab.table.item(0, 0).text() == "Alpha"
    assert "1 projet" in tab.summary.text() and "0,33" in tab.summary.text()       # 50 € sur 15 000 € en vue globale
    # l'enveloppe ouverte filtre la liste et sert de capital au cygne noir
    w.side_list.setCurrentRow(2)                                                   # CTO
    assert tab.table.rowCount() == 0 and tab.env_id() == cto and tab.capital.value() == pytest.approx(5_000)
    w.side_list.setCurrentRow(1)                                                   # PEA
    assert tab.table.rowCount() == 1 and "0,50" in tab.summary.text()
    assert tab.table.isColumnHidden(1)
    w.close()


def test_onglet_mode_target_frais_et_capital_manuel(app, tmp_path):
    db, w, pea, cto, a, u = _window(tmp_path)
    tab = w.airbag_tab
    tab.asset_combo.setEditText("Titre libre")
    tab.buy.setValue(100)
    tab.known.setValue(90)
    tab.mode_combo.setCurrentIndex(tab.mode_combo.findData(airbag.MODE_TARGET))
    assert tab.known.value() == 0 and tab.plan is None                 # le stop saisi n'est pas repris comme target
    tab.known.setValue(130)
    assert tab.plan.stop == pytest.approx(70) and tab.k_level.title.text() == "Stop à placer"
    tab.capital.setValue(20_000)                                       # saisie à la main : conservée malgré les rechargements
    tab.risk.setValue(1.0)
    tab.fee.setValue(0.5)
    w.reload()
    assert tab.capital.value() == 20_000 and "main" in tab.cap_lab.text() and tab.fee.value() == 0.5
    p = tab.plan
    assert p.quantity == airbag.quantity_for(20_000, 0.01, 100, p.stop, 0.005)
    assert p.gain_locked == pytest.approx(p.loss_rest)
    tab.save()
    tr = db.airbag_trades()[0]
    assert (tr.label, tr.asset_id, tr.mode, tr.fee_pct, tr.risk_pct) == ("Titre libre", None, "target", 0.5, 1.0)
    # réglages mémorisés : frais par enveloppe, risque et part vendue pour le prochain projet
    assert float(db.get_meta("airbag_frais_0")) == 0.5 and float(db.get_meta("airbag_risque")) == 1.0
    tab.reset_capital()
    assert tab.capital.value() == pytest.approx(15_000) and "enveloppe" in tab.cap_lab.text()
    w.close()


def test_onglet_devise_etrangere(app, tmp_path):
    db, w, pea, cto, a, u = _window(tmp_path)
    tab = w.airbag_tab
    tab.asset_combo.setCurrentIndex(tab.asset_combo.findData(u))
    assert tab.buy.value() == pytest.approx(200) and tab.currency() == "USD" and tab.fx() == pytest.approx(0.9)
    tab.known.setValue(180)
    # 0,5 % de 15 000 € = 75 € ; perte de 20 $ = 18 € par titre -> 4 titres
    assert tab.plan.quantity == 4 and tab.plan.invested == pytest.approx(4 * 200 * 0.9)
    assert "USD" in tab.buy_lab.text() and "USD" in tab.msg.text()
    tab.save()
    assert db.airbag_trades()[0].currency == "USD" and db.airbag_trades()[0].fx == pytest.approx(0.9)
    w.close()


def test_onglet_modifier_supprimer_exporter(app, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    db, w, pea, cto, a, u = _window(tmp_path)
    tab = w.airbag_tab
    t1 = db.add_airbag_trade(_trade(pea, a, "Alpha"))
    t2 = db.add_airbag_trade(AirbagTrade(0, cto, None, "Bravo", buy=50, stop=40, target=70, sold_pct=30, quantity=200,
                                         capital=5_000, mode="target"))
    w.reload()
    assert tab.table.rowCount() == 2
    # cygne noir : 50,95 € (frais de 0,1 % compris) + 2 000 € de risque sur 15 000 € = 13,67 %
    assert "13,67" in tab.summary.text() and tab.gauge.share == pytest.approx(2050.95 / 15_000)
    tab.load(t2)
    assert tab.editing_id == t2 and tab.mode() == "target" and tab.known.value() == 70 and tab.sold_slider.value() == 30
    assert tab.env_id() == cto and tab.capital.value() == 5_000 and tab.btn_add.text().startswith("Mettre à jour")
    tab.sold_slider.setValue(50)
    assert tab.save() == t2 and tab.editing_id is None
    got = next(t for t in db.airbag_trades() if t.id == t2)
    assert got.sold_pct == 50 and got.stop == pytest.approx(30) and len(db.airbag_trades()) == 2
    # exports
    path = tmp_path / "airbag.csv"
    assert tab.write_csv(str(path)) == 2
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    assert lines[0].startswith("date;enveloppe;titre") and len(lines) == 3 and ";Alpha;" in lines[1]
    html = tab.sheet_html()
    assert "Alpha" in html and "Bravo" in html and "toutes les enveloppes" in html
    assert "Bravo" not in tab.sheet_html(t1) and "Fiche trade : Alpha" in tab.sheet_html(t1)
    # suppression de la ligne sélectionnée, puis de toute la liste
    tab.table.selectRow(next(r for r in range(2) if tab.table.item(r, 0).data(Qt.UserRole) == t1))
    tab.delete_selected()
    assert [t.id for t in db.airbag_trades()] == [t2]
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.No)
    tab.clear_all()
    assert len(db.airbag_trades()) == 1
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    tab.clear_all()
    assert db.airbag_trades() == [] and tab.table.rowCount() == 0 and "Aucun projet" in tab.summary.text()
    assert len(db.operations()) == 2                                   # les enveloppes ne sont pas touchées
    w.close()


def test_position_plus_grosse_que_le_capital_signalee(app, tmp_path):
    db, w, pea, cto, a, u = _window(tmp_path)
    tab = w.airbag_tab
    tab.asset_combo.setEditText("Serré")
    tab.buy.setValue(100)
    tab.known.setValue(99.9)             # stop à 0,1 % : 750 titres = 75 000 € pour 15 000 € de capital
    assert tab.plan.invested > tab.capital.value() and "dépasse le capital" in tab.msg.text()
    tab.risk.setValue(0.0001)
    tab.known.setValue(50)
    assert tab.plan.quantity == 0 and not tab.btn_add.isEnabled() and "trop faible" in tab.msg.text()
    w.close()


# ---------------------------------------------------------------- ATR (volatilité)
def test_atr_de_wilder():
    flat = (102.0, 98.0, 100.0)
    assert airbag.compute_atr([flat] * 15) == pytest.approx(4)
    # un trou à l'ouverture compte : amplitude = max(haut − bas, |haut − clôture veille|, |bas − clôture veille|)
    bars = [flat, flat, flat, (112.0, 108.0, 110.0)]
    assert airbag.compute_atr(bars, period=3) == pytest.approx((4 + 4 + 12) / 3)
    # puis lissage de Wilder : (ATR × (n − 1) + amplitude) ÷ n
    assert airbag.compute_atr(bars + [(112.0, 108.0, 110.0)], period=3) == pytest.approx(((4 + 4 + 12) / 3 * 2 + 4) / 3)
    assert airbag.compute_atr([flat] * 14) is None and airbag.compute_atr([]) is None      # il faut période + 1 séances


def test_stop_en_atr():
    assert airbag.stop_in_atr(100, 90, 2.5) == pytest.approx(4.0)
    assert airbag.stop_in_atr(100, 90, None) is None and airbag.stop_in_atr(100, 90, 0) is None
    assert airbag.stop_in_atr(100, 105, 2) is None
    assert [airbag.atr_level(x) for x in (None, 0.4, 0.99, 1.0, 1.49, 1.5, 3.0)] == ["", "tight", "tight", "snug", "snug", "ok", "ok"]
    assert "très serré" in airbag.atr_message(0.5) and "Stop serré" in airbag.atr_message(1.2) and airbag.atr_message(2.0) == ""


def _fake_yfinance(monkeypatch, rows, currency="EUR"):
    import sys
    import types

    import pandas as pd
    df = pd.DataFrame(rows, columns=["High", "Low", "Close"], index=pd.date_range("2026-04-01", periods=len(rows), freq="B"))

    class Ticker:
        history_metadata = {"currency": currency}

        def __init__(self, symbol):
            self.symbol = symbol

        def history(self, **kw):
            assert kw.get("auto_adjust") is False
            return df

    monkeypatch.setitem(sys.modules, "yfinance", types.SimpleNamespace(Ticker=Ticker))


def test_atr_yahoo(monkeypatch):
    from suivi_bourse import prices
    _fake_yfinance(monkeypatch, [(102.0, 98.0, 100.0)] * 30)
    assert prices.yahoo_atr("AAA.PA") == pytest.approx(4)
    _fake_yfinance(monkeypatch, [(10200.0, 9800.0, 10000.0)] * 30, currency="GBp")      # Londres cote en pence
    assert prices.yahoo_atr("BBB.L") == pytest.approx(4)
    _fake_yfinance(monkeypatch, [(102.0, 98.0, 100.0)] * 5)
    assert prices.yahoo_atr("CCC") is None                                             # pas assez de séances


def _wait_atr(app, tab):
    for w in list(tab._atr_workers):
        w.wait(5000)
    app.processEvents()


def test_onglet_carte_stop_en_atr(app, tmp_path):
    db, w, pea, cto, a, u = _window(tmp_path)
    calls = []
    w.atr_provider = lambda symbol: calls.append(symbol) or 2.0
    tab = w.airbag_tab
    assert tab.k_atr.title.text() == "Stop en ATR" and "choisis" in tab.k_atr.sub.text()
    tab.asset_combo.setCurrentIndex(tab.asset_combo.findData(a))
    _wait_atr(app, tab)
    tab.known.setValue(90)                                    # achat 100, stop 90, ATR 2 : stop à 5 ATR
    assert tab.k_atr.value.text() == "5,0 ATR" and "2,00" in tab.k_atr.sub.text()
    assert "ATR" not in tab.msg.text()
    tab.known.setValue(99)                                    # 0,5 ATR : très serré
    assert tab.k_atr.value.text() == "0,5 ATR" and "très serré" in tab.msg.text()
    tab.known.setValue(97)                                    # 1,5 ATR
    assert tab.k_atr.value.text() == "1,5 ATR" and "serré" not in tab.msg.text()
    tab.known.setValue(98)                                    # 1 ATR : serré
    assert "Stop serré" in tab.msg.text()
    assert calls == ["AAA"]                                   # une seule demande à Yahoo, malgré les recalculs
    assert db.get_meta(f"atr_{a}").startswith("2.0|" + date.today().isoformat())
    # mode « target » : l'ATR s'applique au stop calculé
    tab.mode_combo.setCurrentIndex(tab.mode_combo.findData(airbag.MODE_TARGET))
    tab.known.setValue(130)                                   # stop calculé à 70 : 15 ATR
    assert tab.k_atr.value.text() == "15,0 ATR"
    w.close()


def test_atr_cache_du_jour_et_actualisation(app, tmp_path):
    db, w, pea, cto, a, u = _window(tmp_path)
    calls = []
    w.atr_provider = lambda symbol: calls.append(symbol) or 3.0
    # un ATR enregistré aujourd'hui n'est pas redemandé
    db.set_meta(f"atr_{a}", f"1.5|{date.today().isoformat()}")
    tab = w.airbag_tab
    tab.asset_combo.setCurrentIndex(tab.asset_combo.findData(a))
    tab.buy.setValue(100)
    tab.known.setValue(90)
    assert calls == [] and tab.k_atr.value.text() == "6,7 ATR"
    # un ATR de la veille est encore bon ; de 3 jours, il est redemandé
    w.close()
    (tmp_path / "b").mkdir()
    db, w, pea, cto, a, u = _window(tmp_path / "b")
    w.atr_provider = lambda symbol: calls.append(symbol) or 3.0
    db.set_meta(f"atr_{a}", f"1.5|{(date.today() - timedelta(days=3)).isoformat()}")
    tab = w.airbag_tab
    tab.asset_combo.setCurrentIndex(tab.asset_combo.findData(a))
    tab.buy.setValue(100)
    tab.known.setValue(90)
    assert tab.k_atr.value.text() == "…" and "calcul" in tab.k_atr.sub.text()
    _wait_atr(app, tab)
    assert calls == ["AAA"] and tab.k_atr.value.text() == "3,3 ATR"
    assert db.get_meta(f"atr_{a}").startswith("3.0|" + date.today().isoformat())
    w.close()


def test_atr_indisponible(app, tmp_path):
    db, w, pea, cto, a, u = _window(tmp_path)
    fonds = db.add_asset("", "Fonds sans ticker", "EUR")
    tab = w.airbag_tab
    w.reload()
    # Yahoo en panne : on garde la dernière valeur connue, sinon « indisponible »
    def boom(symbol):
        raise RuntimeError("réseau coupé")
    w.atr_provider = boom
    db.set_meta(f"atr_{a}", f"1.5|{(date.today() - timedelta(days=10)).isoformat()}")
    tab.asset_combo.setCurrentIndex(tab.asset_combo.findData(a))
    tab.buy.setValue(100)
    tab.known.setValue(90)
    _wait_atr(app, tab)
    assert tab.k_atr.value.text() == "6,7 ATR"                 # ancienne valeur conservée
    tab.asset_combo.setCurrentIndex(tab.asset_combo.findData(u))
    _wait_atr(app, tab)
    assert tab.k_atr.value.text() == "—" and "indisponible" in tab.k_atr.sub.text()
    tab.asset_combo.setCurrentIndex(tab.asset_combo.findData(fonds))
    assert tab.k_atr.value.text() == "—" and "indisponible" in tab.k_atr.sub.text()       # pas de ticker : pas d'appel
    tab.asset_combo.setEditText("Titre libre")
    assert "choisis" in tab.k_atr.sub.text()
    w.close()


# ---------------------------------------------------------------- actif sélectionné ailleurs -> champ « Titre »
def _go(w, title):
    w.tabs.setCurrentIndex(next(i for i in range(w.tabs.count()) if w.tabs.tabText(i) == title))


def test_actif_selectionne_dans_positions_passe_a_airbag(app, tmp_path):
    db, w, pea, cto, a, u = _window(tmp_path)
    tab = w.airbag_tab
    # sans sélection : rien ne change
    _go(w, "Positions")
    _go(w, "Airbag")
    assert tab.asset_id() is None and tab.buy.value() == 0
    # une ligne sélectionnée dans Positions : son actif devient le titre, au dernier cours connu
    _go(w, "Positions")
    w.pos_table.selectRow(0)
    _go(w, "Airbag")
    assert tab.asset_id() == a and tab.label() == "Alpha" and tab.buy.value() == pytest.approx(100)
    assert tab.asset_combo.currentText() == "Alpha (AAA)"
    # un stop saisi pour un autre actif est effacé ; le même actif garde le sien
    tab.known.setValue(90)
    _go(w, "Positions")
    _go(w, "Airbag")                           # la ligne est toujours sélectionnée : même actif
    assert tab.known.value() == 90
    tab.asset_combo.setCurrentIndex(tab.asset_combo.findData(u))
    tab.known.setValue(180)
    _go(w, "Positions")
    _go(w, "Airbag")
    assert tab.asset_id() == a and tab.known.value() == 0 and tab.buy.value() == pytest.approx(100)
    w.close()


def test_actif_selectionne_ignore_pendant_une_modification(app, tmp_path):
    db, w, pea, cto, a, u = _window(tmp_path)
    tab = w.airbag_tab
    tid = db.add_airbag_trade(AirbagTrade(0, pea, u, "Usco", buy=200, stop=180, target=230, quantity=4, capital=15_000))
    w.reload()
    tab.load(tid)
    _go(w, "Positions")
    w.pos_table.selectRow(0)
    _go(w, "Airbag")
    assert tab.asset_id() == u and tab.known.value() == 180            # le projet en cours de modification n'est pas touché
    w.close()


def test_actif_selectionne_dans_listes(app, tmp_path):
    db, w, pea, cto, a, u = _window(tmp_path)
    lid = db.add_watchlist("Surveillance") if hasattr(db, "add_watchlist") else None
    if lid is None:
        pytest.skip("pas de liste de suivi dans cette version")
    db.watch_add(lid, u)
    w.reload()
    _go(w, "Listes")
    w.watch_table.selectRow(0)
    _go(w, "Airbag")
    assert w.airbag_tab.asset_id() == u
    w.close()


def test_stop_en_atr_saisi_et_reciproque(app, tmp_path):
    db, w, pea, cto, a, u = _window(tmp_path)
    db.set_meta(f"atr_{a}", f"2.0|{date.today().isoformat()}")
    tab = w.airbag_tab
    assert not tab.known_atr.isEnabled()                              # pas d'actif : champ grisé
    tab.asset_combo.setCurrentIndex(tab.asset_combo.findData(a))
    tab.buy.setValue(100)
    assert tab.known_atr.isEnabled()
    # on tape le stop : l'ATR se met à jour
    tab.known.setValue(96)
    assert tab.known_atr.value() == pytest.approx(2.0)
    # on tape l'ATR : le stop suit, et tout est recalculé
    tab.known_atr.setValue(3)
    assert tab.known.value() == pytest.approx(94) and tab.plan.stop == pytest.approx(94)
    assert tab.k_atr.value.text() == "3,0 ATR"
    # on change le prix d'achat : le stop reste, l'ATR est recalculé
    tab.buy.setValue(98)
    assert tab.known.value() == pytest.approx(94) and tab.known_atr.value() == pytest.approx(2.0)
    # ATR à 0 : plus de stop ; ATR trop grand (stop négatif) : stop vide aussi
    tab.known_atr.setValue(0)
    assert tab.known.value() == 0 and tab.plan is None
    tab.known_atr.setValue(49)
    assert tab.known.value() == 0
    # mode target : le champ est masqué
    tab.mode_combo.setCurrentIndex(tab.mode_combo.findData(airbag.MODE_TARGET))
    assert not tab.known_atr.isEnabled() and not tab.known_atr.isVisibleTo(tab)
    w.close()


def test_stop_en_atr_sans_atr(app, tmp_path):
    db, w, pea, cto, a, u = _window(tmp_path)
    tab = w.airbag_tab
    tab.asset_combo.setEditText("Titre libre")
    tab.buy.setValue(50)
    tab.known.setValue(45)
    assert not tab.known_atr.isEnabled() and tab.known_atr.value() == 0
    tab.known_atr.setValue(2)                                          # sans ATR connu, rien ne se passe
    assert tab.known.value() == pytest.approx(45)
    w.close()


# ---------------------------------------------------------------- confort de saisie
def _key(widget, text, key=None):
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QKeyEvent
    for t in (QEvent.KeyPress, QEvent.KeyRelease):
        widget.keyPressEvent(QKeyEvent(t, key or Qt.Key_unknown, Qt.NoModifier, text)) if t == QEvent.KeyPress else None


def test_point_devient_virgule_et_selection(app, tmp_path):
    from PySide6.QtCore import QLocale
    from suivi_bourse.dialogs import _spin
    s = _spin(2)
    s.setLocale(QLocale(QLocale.French, QLocale.France))
    s.show()
    s.setFocus()
    for ch in "12.5":
        _key(s, ch, Qt.Key_Period if ch == "." else Qt.Key_1)
    assert s.lineEdit().text() == "12,5"
    s.editingFinished.emit()
    assert s.value() == pytest.approx(12.5)
    # un texte collé avec un point est compris
    assert s.valueFromText("3.75") == pytest.approx(3.75)
    # milliers : affichage espacé, relecture correcte
    s.setValue(226052.66)
    assert s.text() == "226 052,66" and s.valueFromText(s.text()) == pytest.approx(226052.66)
    # la molette n'agit pas sans focus
    s.clearFocus()
    s.setValue(5)
    from PySide6.QtCore import QPoint, QPointF
    from PySide6.QtGui import QWheelEvent
    ev = QWheelEvent(QPointF(5, 5), QPointF(5, 5), QPoint(0, 0), QPoint(0, 120), Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
    s.wheelEvent(ev)
    assert s.value() == 5
    s.hide()


def test_selection_a_l_entree_et_suffixe(app, tmp_path):
    from suivi_bourse.dialogs import _spin
    s = _spin(2)
    s.setSuffix(" ATR")
    s.show()
    s.setValue(2.5)
    s._select_number()
    assert s.lineEdit().selectedText() == "2.5" or s.lineEdit().selectedText() == "2,5"
    s.setValue(0)
    s._select_number()
    assert s.lineEdit().cursorPosition() == 0 and s.lineEdit().text() == " ATR"
    s.hide()


def test_entree_ajoute_le_projet_et_memoire_par_enveloppe(app, tmp_path):
    db, w, pea, cto, a, u = _window(tmp_path)
    tab = w.airbag_tab
    tab.env_combo.setCurrentIndex(tab.env_combo.findData(pea))
    tab.asset_combo.setCurrentIndex(tab.asset_combo.findData(a))
    tab.known.setValue(90)
    tab.risk.setValue(1.5)
    tab.sold_slider.setValue(40)
    tab.known.lineEdit().returnPressed.emit()                       # Entrée
    assert len(db.airbag_trades()) == 1
    # une autre enveloppe garde ses propres réglages ; la première retrouve les siens
    tab.env_combo.setCurrentIndex(tab.env_combo.findData(cto))
    tab.risk.setValue(0.8)
    tab.sold_slider.setValue(60)
    tab.asset_combo.setCurrentIndex(tab.asset_combo.findData(a))
    tab.known.setValue(90)
    tab.save()
    tab.env_combo.setCurrentIndex(tab.env_combo.findData(pea))
    assert tab.risk.value() == pytest.approx(1.5) and tab.sold_slider.value() == 40
    tab.env_combo.setCurrentIndex(tab.env_combo.findData(cto))
    assert tab.risk.value() == pytest.approx(0.8) and tab.sold_slider.value() == 60
    w.close()


def test_infobulles_montants_exacts(app, tmp_path):
    from suivi_bourse.widgets import NumItem
    tip = NumItem("1 235 €", 1234.56).toolTip()
    assert tip.startswith("Montant exact") and tip.endswith("234,56\u00a0€")
    assert NumItem("12,50\u00a0€", 12.5).toolTip() == ""
    db, w, pea, cto, a, u = _window(tmp_path)
    assert "Montant exact" in w.k_value.toolTip()
    w.close()


# ---------------------------------------------------------------- boutons Acheter / Vendre / Airbag
def _open_dialog(monkeypatch):
    """Remplace la fenêtre d'opération par un espion qui mémorise ses paramètres."""
    from suivi_bourse import mainwindow
    seen = {}

    class Spy:
        def __init__(self, parent, db, envs, op=None, default_env=None, copy=False, preset_kind=None, preset_asset=None):
            seen.update(env=default_env, kind=preset_kind, asset=preset_asset)

        def exec(self):
            return False
    monkeypatch.setattr(mainwindow, "OperationDialog", Spy)
    return seen


def test_boutons_acheter_vendre(app, tmp_path, monkeypatch):
    db, w, pea, cto, a, u = _window(tmp_path)
    seen = _open_dialog(monkeypatch)
    w.side_list.setCurrentRow(1)                                   # une enveloppe
    scope = w.scope
    _go(w, "Positions")
    w.pos_table.selectRow(0)
    w.btn_pos_sell.click()
    assert seen == {"env": scope, "kind": "vente", "asset": a}
    w.btn_pos_buy.click()
    assert seen["kind"] == "achat"
    # vue globale, une ligne par enveloppe : l'enveloppe de la ligne est proposée
    w.side_list.setCurrentRow(0)
    w.chk_merge.setChecked(False)
    _go(w, "Positions")
    w.pos_table.selectRow(0)
    w.btn_pos_buy.click()
    assert seen["env"] in (pea, cto) and seen["asset"] == a
    # liste de suivi : bouton Acheter et double-clic
    lid = db.add_watchlist("Surveillance")
    db.watch_add(lid, u)
    w.reload()
    _go(w, "Listes")
    w.watch_table.selectRow(0)
    seen.clear()
    w.btn_watch_buy.click()
    assert seen["asset"] == u and seen["kind"] == "achat" and seen["env"] is None
    seen.clear()
    w._on_watch_double_click(w.watch_table.item(0, 0))
    assert seen["asset"] == u
    # Airbag depuis la liste
    w.btn_watch_airbag.click()
    assert w.tabs.currentWidget() is w.airbag_tab and w.airbag_tab.asset_id() == u
    w.close()


def test_acheter_depuis_actifs_vendus_et_fenetre_prerenseignee(app, tmp_path, monkeypatch):
    from suivi_bourse.dialogs import OperationDialog
    db, w, pea, cto, a, u = _window(tmp_path)
    db.add_operation(Operation(0, cto, a, date.today() - timedelta(days=5), "vente", 10, 95.0))
    w.reload()
    seen = _open_dialog(monkeypatch)
    _go(w, "Actifs vendus")
    w.sold_table.selectRow(0)
    w.sold_table.itemDoubleClicked.emit(w.sold_table.item(0, 1))
    assert seen == {"env": cto, "kind": "achat", "asset": a}
    monkeypatch.undo()
    # la vraie fenêtre : type, actif, enveloppe et dernier cours préremplis
    dlg = OperationDialog(w, db, w.envelopes(), default_env=cto, preset_kind="achat", preset_asset=a)
    assert dlg.kind.currentData() == "achat" and dlg.asset.currentData() == a
    assert dlg.env.currentData() == cto and dlg.price.value() == pytest.approx(100)
    w.close()


# ---------------------------------------------------------------- Acheter depuis l'Airbag, projet « acheté », colonne Stop
def test_acheter_depuis_airbag(app, tmp_path, monkeypatch):
    from suivi_bourse import mainwindow
    from suivi_bourse.dialogs import OperationDialog
    db, w, pea, cto, a, u = _window(tmp_path)
    tab = w.airbag_tab
    assert not tab.btn_buy.isEnabled()
    tab.env_combo.setCurrentIndex(tab.env_combo.findData(pea))
    tab.asset_combo.setCurrentIndex(tab.asset_combo.findData(a))
    tab.fee.setValue(0.1)
    tab.known.setValue(90)
    assert tab.btn_buy.isEnabled() and tab.plan.quantity == 4      # frais compris : 4 titres
    seen = {}

    class Accept(OperationDialog):
        def __init__(self, *args, **kw):
            super().__init__(*args, **kw)
            seen.update(kind=self.kind.currentData(), asset=self.asset.currentData(), qty=self.qty.value(),
                        price=self.price.value(), fees=self.fees.value(), env=self.env.currentData(), note=self.note.text())

        def exec(self):
            return True
    monkeypatch.setattr(mainwindow, "OperationDialog", Accept)
    import suivi_bourse.dialogs as dialogs
    monkeypatch.setattr(dialogs, "OperationDialog", Accept)           # l'onglet l'importe depuis dialogs
    n_ops = len(db.operations(pea))
    tab.btn_buy.click()
    assert seen["kind"] == "achat" and seen["asset"] == a and seen["qty"] == 4 and seen["env"] == pea
    assert seen["price"] == pytest.approx(100) and seen["fees"] == pytest.approx(0.4)
    assert "stop 90" in seen["note"]
    assert len(db.operations(pea)) == n_ops + 1                       # l'opération est bien enregistrée
    tr = db.airbag_trades()[0]
    assert tr.executed == date.today() and tab.table.item(0, 0).text().startswith("✓ ")
    # la colonne facultative « Stop (Airbag) » des positions
    from suivi_bourse.mainwindow import POS_COLUMNS
    assert ("stop", "Stop (Airbag)", 19) in POS_COLUMNS
    w.side_list.setCurrentRow(0)
    w.reload()
    row = next(r for r in range(w.pos_table.rowCount()) if w.pos_table.item(r, 0).text() == "Alpha")
    assert "90,00" in w.pos_table.item(row, 19).text()
    w.close()


def test_acheter_annule_ne_marque_rien(app, tmp_path, monkeypatch):
    import suivi_bourse.dialogs as dialogs
    db, w, pea, cto, a, u = _window(tmp_path)
    tab = w.airbag_tab
    tab.env_combo.setCurrentIndex(tab.env_combo.findData(pea))
    tab.asset_combo.setCurrentIndex(tab.asset_combo.findData(a))
    tab.known.setValue(90)
    monkeypatch.setattr(dialogs.OperationDialog, "exec", lambda self: False)
    n = len(db.operations())
    tab.btn_buy.click()
    assert len(db.operations()) == n and db.airbag_trades() == []
    w.close()


def test_migration_colonne_executed(tmp_path):
    import sqlite3
    p = tmp_path / "old.db"
    c = sqlite3.connect(p)
    c.execute("CREATE TABLE airbag_trades(id INTEGER PRIMARY KEY AUTOINCREMENT, envelope_id INTEGER, asset_id INTEGER, label TEXT NOT NULL DEFAULT '', "
              "currency TEXT NOT NULL DEFAULT 'EUR', fx REAL NOT NULL DEFAULT 1, mode TEXT NOT NULL DEFAULT 'stop', buy REAL NOT NULL, stop REAL NOT NULL, "
              "target REAL NOT NULL, sold_pct REAL NOT NULL DEFAULT 50, fee_pct REAL NOT NULL DEFAULT 0, risk_pct REAL NOT NULL DEFAULT 0.5, "
              "capital REAL NOT NULL DEFAULT 0, quantity REAL NOT NULL DEFAULT 0, created TEXT NOT NULL DEFAULT (date('now')))")
    c.execute("INSERT INTO airbag_trades(label, buy, stop, target) VALUES('X', 10, 9, 12)")
    c.commit()
    c.close()
    db = Database(p)
    assert db.airbag_trades()[0].executed is None
    db.mark_airbag_executed(db.airbag_trades()[0].id)
    assert db.airbag_trades()[0].executed == date.today()


# ---------------------------------------------------------------- alerte « stop de l'Airbag touché »
def test_alerte_stop_touche(app, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    db, w, pea, cto, a, u = _window(tmp_path)
    shown = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args, **kw: shown.append(args[2]))
    # un projet non acheté n'alerte jamais
    tid = db.add_airbag_trade(AirbagTrade(0, pea, a, "Alpha", buy=100, stop=90, target=120, quantity=5, capital=10_000))
    db.save_prices(a, [(date.today(), 85.0)])
    w.reload()
    assert w.stop_alerts() == [] and not w.stop_banner.isVisible()
    # acheté, cours au-dessus du stop : pas d'alerte
    db.mark_airbag_executed(tid)
    db.save_prices(a, [(date.today(), 95.0)])
    w.reload()
    assert w.stop_alerts() == [] and not w.stop_banner.isVisible()
    # cours sous le stop : bandeau, cellule en alerte, fenêtre une seule fois par jour
    db.save_prices(a, [(date.today(), 88.0)])
    w.reload()
    alerts = w.stop_alerts()
    assert len(alerts) == 1 and alerts[0][2] == 88.0
    assert w.stop_banner.isVisible() or not w.isVisible()
    assert "Alpha" in w.stop_banner.text() and "stop" in w.stop_banner.text()
    w.side_list.setCurrentRow(1)
    row = next(r for r in range(w.pos_table.rowCount()) if w.pos_table.item(r, 0).text() == "Alpha")
    assert w.pos_table.item(row, 19).text().startswith("⚠ ")
    w._notify_stops()
    w._notify_stops()
    assert len(shown) == 1 and "Alpha" in shown[0]
    # la position vendue en entier n'alerte plus
    db.add_operation(Operation(0, pea, a, date.today(), "vente", 100, 88.0))
    w.reload()
    assert w.stop_alerts() == []
    w.close()


def test_alerte_stop_sur_le_plus_bas_de_seance(app, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    db, w, pea, cto, a, u = _window(tmp_path)
    shown = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args, **kw: shown.append(args[2]))
    tid = db.add_airbag_trade(AirbagTrade(0, pea, a, "Alpha", buy=100, stop=90, target=120, quantity=5, capital=10_000))
    db.mark_airbag_executed(tid, date.today() - timedelta(days=3))
    db.save_prices(a, [(date.today(), 99.0)])                     # la clôture est bien au-dessus du stop
    calls = []
    hit = date.today() - timedelta(days=2)
    w.low_provider = lambda symbol, since: calls.append((symbol, since)) or (88.5, hit)
    w.reload()
    assert w.stop_alerts() == []
    w.check_lows()
    w.low_worker.wait(5000)
    app.processEvents()
    assert calls == [("AAA", date.today() - timedelta(days=3))]
    alerts = w.stop_alerts()
    assert len(alerts) == 1 and alerts[0][3] == (88.5, hit)
    assert "plus bas" in w.stop_banner.text() and hit.strftime("%d/%m/%Y") in w.stop_banner.text()
    assert len(shown) == 1 and "plus bas" in shown[0]
    w.side_list.setCurrentRow(1)
    row = next(r for r in range(w.pos_table.rowCount()) if w.pos_table.item(r, 0).text() == "Alpha")
    assert w.pos_table.item(row, 19).text().startswith("⚠ ") and "Plus bas depuis l'achat" in w.pos_table.item(row, 19).toolTip()
    # un plus bas au-dessus du stop ne déclenche rien ; Yahoo en panne : aucune erreur
    db.set_meta(f"low_{tid}", f"95.0|{hit.isoformat()}")
    assert w.stop_alerts() == []
    w.low_provider = lambda symbol, since: 1 / 0
    w.check_lows()
    w.low_worker.wait(5000)
    app.processEvents()
    assert w.stop_alerts() == []
    w.close()


def test_plus_bas_yahoo(monkeypatch):
    import sys
    import types
    import pandas as pd
    from suivi_bourse import prices
    idx = pd.to_datetime(["2026-11-10", "2026-11-11", "2026-11-12"])
    df = pd.DataFrame({"Low": [95.0, 7400.0, 98.0], "High": [1, 1, 1]}, index=idx)

    class T:
        history_metadata = {"currency": "GBp"}
        def __init__(self, s): pass
        def history(self, **kw): return df
    monkeypatch.setitem(sys.modules, "yfinance", types.SimpleNamespace(Ticker=T))
    low, day = prices.yahoo_lowest("X.L", date(2026, 11, 10))
    assert low == pytest.approx(0.95) and day == date(2026, 11, 10)          # pences ramenés en livres


# ---------------------------------------------------------------- pastilles : perf passée au vert / de ↗ à ⇑
def test_pastilles_perf(app, tmp_path):
    import json
    from suivi_bourse import stats
    from suivi_bourse.mainwindow import DOTS
    db, w, pea, cto, a, u = _window(tmp_path)
    today = date.today()
    ref = {"5y": {"date": (today - timedelta(days=1826)).isoformat(), "close": 100.0},
           "1y": {"date": (today - timedelta(days=365)).isoformat(), "close": 100.0},
           "3m": {"date": (today - timedelta(days=91)).isoformat(), "close": 100.0}}
    db.set_meta(f"ref_{a}", json.dumps(ref))

    def prices(prev, now, src="yahoo"):
        db.save_prices(a, [(today - timedelta(days=1), prev), (today, now)], src)
        return stats.turned_green(db, a)
    # hier rouge, aujourd'hui vert : pastille verte
    g3, g1 = prices(100.0, 130.0)
    assert g3[0] == "new" and g1[0] == "new" and abs(g1[1]) < 0.01
    w.side_list.setCurrentRow(1)
    row = next(r for r in range(w.pos_table.rowCount()) if w.pos_table.item(r, 0).text() == "Alpha")
    assert w.pos_table.item(row, 13).text().startswith(DOTS["new"]) and w.pos_table.item(row, 16).text().startswith(DOTS["new"])
    assert "Vient de passer au vert" in w.pos_table.item(row, 13).toolTip()
    # hier neutre (écart < 2 points), aujourd'hui vert : pastille verte aussi
    lref = stats.long_ref(db, a)[0]
    neutral = 100 * (1 + lref + 0.005)
    assert prices(neutral, 130.0)[1][0] == "new"
    # hier ↗ (vert), aujourd'hui ⇑ (vert fort) : pastille orange ; ↗ → ↗ ou ⇑ → ⇑ : rien
    assert lref is not None and 0 < lref < 1
    up1 = 100 * (1 + lref + 0.10)
    up2 = 100 * (1 + lref + 0.30)
    g3, g1 = prices(up1, up2)
    assert g1 is not None and g1[0] == "up"
    assert prices(up1, up1 * 1.001) == (None, None) and prices(up2, up2 * 1.05) == (None, None)
    assert prices(up2, up1) == (None, None)
    row = next(r for r in range(w.pos_table.rowCount()) if w.pos_table.item(r, 0).text() == "Alpha")
    prices(up1, up2)
    w.reload()
    assert w.pos_table.item(row, 13).text().startswith(DOTS["up"]) and "vert fort" in w.pos_table.item(row, 13).toolTip()
    # rouge aujourd'hui ou cours manuel : rien
    assert prices(100.0, 90.0) == (None, None)
    assert prices(100.0, 130.0, "manuel") == (None, None)
    w.close()


# ---------------------------------------------------------------- résumé, filtre et historique des pastilles
def test_resume_filtre_historique_des_pastilles(app, tmp_path, monkeypatch):
    import json
    from suivi_bourse import mainwindow, stats
    db, w, pea, cto, a, u = _window(tmp_path)
    today = date.today()
    ref = {"5y": {"date": (today - timedelta(days=1826)).isoformat(), "close": 100.0},
           "1y": {"date": (today - timedelta(days=365)).isoformat(), "close": 100.0},
           "3m": {"date": (today - timedelta(days=91)).isoformat(), "close": 100.0}}
    db.set_meta(f"ref_{a}", json.dumps(ref))
    db.save_prices(a, [(today - timedelta(days=1), 100.0), (today, 130.0)], "yahoo")
    w.side_list.setCurrentRow(0)
    w.reload()
    # résumé du jour
    assert w.dot_banner.isVisible() or not w.isVisible()
    assert "Alpha" in w.dot_banner.text() and "3 mois" in w.dot_banner.text() and "1 an" in w.dot_banner.text()
    # historique mémorisé, une seule fois par jour même après plusieurs rechargements
    w.reload()
    h = stats.dot_history(db)
    assert len(h) == 2 and {x[2] for x in h} == {"3m", "1y"} and all(x[0] == today and x[1] == a for x in h)
    # un historique plus ancien reste visible
    old = (today - timedelta(days=5)).isoformat()
    db.set_meta(f"dots_{u}", json.dumps([{"d": old, "c": "1y", "k": "up", "v": 0.3}]))
    assert len(stats.dot_history(db)) == 3 and stats.dot_history(db)[-1][1] == u
    shown = {}

    class Spy:
        def __init__(self, parent, entries, names, days):
            shown.update(entries=entries, names=names)
        def exec(self): return 0
    monkeypatch.setattr(mainwindow, "DotHistoryDialog", Spy)
    w.show_dot_history()
    assert len(shown["entries"]) == 3 and shown["names"][a] == "Alpha" and shown["names"][u] == "Usco"
    # filtre « Pastilles seulement » : seules les lignes avec pastille
    n_all = w.pos_table.rowCount()
    w.chk_dots.setChecked(True)
    names = {w.pos_table.item(r, 0).text() for r in range(w.pos_table.rowCount())}
    assert names == {"Alpha"} and w.pos_table.rowCount() >= 1
    w.chk_dots.setChecked(False)
    assert w.pos_table.rowCount() == n_all
    # vraie boîte d'historique
    from suivi_bourse.dialogs import DotHistoryDialog
    dlg = DotHistoryDialog(w, stats.dot_history(db), {a: "Alpha", u: "Usco"}, 60)
    assert dlg.table.rowCount() == 3 and "Alpha" in dlg.table.item(0, 1).text()
    # sans pastille aujourd'hui : bandeau masqué, et le filtre ne laisse plus aucune ligne
    db.save_prices(a, [(today, 90.0)], "yahoo")
    w.chk_dots.setChecked(True)
    w.reload()
    assert not w.dot_banner.isVisible() and w.pos_table.rowCount() == 0
    w.chk_dots.setChecked(False)
    assert w.pos_table.rowCount() == n_all
    w.close()


def test_largeur_minimale_des_onglets(app, tmp_path):
    """La ligne de boutons secondaire de Positions ne doit pas élargir toute la fenêtre (régression de la 1.0.26).

    Test indépendant de la police (les largeurs diffèrent entre Linux et Windows) : la page n'est pas plus large que
    sa ligne de boutons principale, et la seconde ligne est plus étroite que la première."""
    db, w, pea, cto, a, u = _window(tmp_path)
    page = next(w.tabs.widget(i) for i in range(w.tabs.count()) if w.tabs.tabText(i) == "Positions")
    lay = page.layout()
    rows = [lay.itemAt(i) for i in range(lay.count()) if lay.itemAt(i).layout() is not None]
    assert len(rows) == 3
    widths = [r.minimumSize().width() for r in rows]
    first = widths[0]
    assert all(x <= first for x in widths[1:]), widths
    margins = lay.contentsMargins().left() + lay.contentsMargins().right()
    assert page.minimumSizeHint().width() <= first + margins + 20, (page.minimumSizeHint().width(), first)
    w.close()


# ---------------------------------------------------------------- nombre de titres saisi à la main
def test_nombre_de_titres_a_la_main(app, tmp_path):
    db, w, pea, cto, a, u = _window(tmp_path)
    tab = w.airbag_tab
    tab.env_combo.setCurrentIndex(tab.env_combo.findData(pea))
    tab.asset_combo.setCurrentIndex(tab.asset_combo.findData(a))
    tab.known.setValue(90)
    assert tab.plan.quantity == 5 and tab.qty_spin.value() == 5 and tab._qty_manual is None
    risk_auto = tab.plan.risk
    # quantité plus petite : le risque réel baisse, pas d'avertissement
    tab.qty_spin.setValue(3)
    assert tab.plan.quantity == 3 and tab._qty_manual == 3
    assert tab.plan.risk == pytest.approx(risk_auto * 3 / 5)
    assert "calcul auto : 5" in tab.k_qty.sub.text()
    assert "dépasse" not in tab.msg.text()
    assert tab.k_risk.value.text().startswith("-") and "0,30" in tab.k_risk.sub.text()          # 30 € sur 10 000 €
    # quantité plus grande : le risque réel dépasse le choix, avec un avertissement
    tab.qty_spin.setValue(20)
    assert tab.plan.quantity == 20 and tab.plan.risk == pytest.approx(risk_auto * 4)
    assert "dépasse le capital risqué choisi" in tab.msg.text() and "2,00" in tab.k_risk.sub.text()
    # fractions refusées : arrondi à l'entier ; la quantité tapée égale au calcul redevient automatique
    tab.qty_spin.setValue(7.4)
    assert tab.plan.quantity == 7
    tab.qty_spin.setValue(5)
    assert tab._qty_manual is None and "calcul auto" not in tab.k_qty.sub.text()
    # champ vidé : retour au calcul auto
    tab.qty_spin.setValue(3)
    tab.qty_spin.setValue(0)
    assert tab._qty_manual is None and tab.plan.quantity == 5
    # le nombre retenu est enregistré, rechargé, et changer de titre rend la main au calcul
    tab.qty_spin.setValue(3)
    tid = tab.save()
    assert db.airbag_trades()[0].quantity == 3 and tab._qty_manual is None
    tab.load(tid)
    assert tab.plan.quantity == 3 and tab._qty_manual == 3
    tab.cancel_edit()
    tab.qty_spin.setValue(3)
    tab.asset_combo.setCurrentIndex(tab.asset_combo.findData(u))
    assert tab._qty_manual is None
    # fractions autorisées : la quantité décimale est conservée
    tab.chk_frac.setChecked(True)
    tab.asset_combo.setCurrentIndex(tab.asset_combo.findData(a))
    tab.known.setValue(90)
    tab.qty_spin.setValue(2.5)
    assert tab.plan.quantity == pytest.approx(2.5)
    w.close()


# ---------------------------------------------------------------- nombre de titres vendus au target
def test_titres_vendus_au_target(app, tmp_path):
    db, w, pea, cto, a, u = _window(tmp_path)
    tab = w.airbag_tab
    tab.env_combo.setCurrentIndex(tab.env_combo.findData(pea))
    tab.asset_combo.setCurrentIndex(tab.asset_combo.findData(a))
    tab.known.setValue(90)
    tab.qty_spin.setValue(100)
    tab.sold_slider.setValue(30)
    assert tab.sold_qty.value() == 30 and tab._sold_n is None
    # on tape un nombre de titres : la part et le curseur suivent
    tab.sold_qty.setValue(40)
    assert tab._sold_pct == pytest.approx(40) and tab.sold_slider.value() == 40
    tab.sold_qty.setValue(33)
    assert tab._sold_pct == pytest.approx(33)
    # la quantité change : le nombre de titres vendus reste, la part s'adapte
    tab.qty_spin.setValue(200)
    assert tab.sold_qty.value() == 33 and tab._sold_pct == pytest.approx(16.5)
    assert "titres vendus" in tab.k_gain.sub.text()
    # tout vendre est impossible : limité à 99,99 %
    tab.sold_qty.setValue(500)
    assert tab._sold_pct == pytest.approx(99.99) and "99,99" in tab.msg.text()
    # champ vidé ou curseur déplacé : retour au curseur
    tab.sold_qty.setValue(0)
    assert tab._sold_n is None and tab._sold_pct == tab.sold_slider.value()
    tab.sold_qty.setValue(33)
    tab.sold_slider.setValue(50)
    assert tab._sold_n is None and tab._sold_pct == 50
    # une part non ronde est enregistrée puis retrouvée à la modification
    tab.qty_spin.setValue(100)
    tab.sold_qty.setValue(33)
    tab.qty_spin.setValue(0)
    tab.qty_spin.setValue(100)
    tab.sold_qty.setValue(34)
    tid = tab.save()
    tr = [t for t in db.airbag_trades() if t.id == tid][0]
    assert tr.sold_pct == pytest.approx(34)


# ---------------------------------------------------------------- capital : valeur de l'enveloppe ou total de toutes
def test_capital_total_de_toutes_les_enveloppes(app, tmp_path):
    db, w, pea, cto, a, u = _window(tmp_path)
    tab = w.airbag_tab
    tab.env_combo.setCurrentIndex(tab.env_combo.findData(pea))
    assert tab.capital.value() == pytest.approx(10_000) and "valeur de l'enveloppe" in tab.cap_lab.text()
    # bouton « Total » : valeur de toutes les enveloppes, l'enveloppe du projet reste la même
    tab.btn_tot.click()
    assert tab.capital.value() == pytest.approx(15_000) and tab.env_id() == pea
    assert "total de toutes les enveloppes" in tab.cap_lab.text()
    # le choix est mémorisé : changer d'enveloppe garde le total
    tab.env_combo.setCurrentIndex(tab.env_combo.findData(cto))
    assert tab.capital.value() == pytest.approx(15_000) and tab._capital_auto
    assert db.get_meta("airbag_capital_total", "") == "1"
    # une saisie à la main prend le dessus ; « Env. » revient à la valeur de l'enveloppe et efface le choix
    tab.capital.setValue(12_345)
    assert "à la main" in tab.cap_lab.text()
    tab.btn_cap.click()
    assert tab.capital.value() == pytest.approx(5_000) and "valeur de l'enveloppe" in tab.cap_lab.text()
    tab.env_combo.setCurrentIndex(tab.env_combo.findData(pea))
    assert tab.capital.value() == pytest.approx(10_000) and db.get_meta("airbag_capital_total", "") == "0"
