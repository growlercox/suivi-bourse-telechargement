"""1.0.39 : colonne « Perf. 1 mois/an », clôture des projets Airbag, alerte de stop liée à la quantité du projet."""
import json
import os
from datetime import date, timedelta

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox

from suivi_bourse import stats
from suivi_bourse.db import AirbagTrade, Database, Operation
from suivi_bourse.mainwindow import MainWindow


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _window(tmp_path):
    db = Database(tmp_path / "t.db")
    pea = db.add_envelope("PEA", "PEA", False)
    a = db.add_asset("AAA", "Alpha", "EUR")
    d0 = date.today() - timedelta(days=60)
    db.add_operation(Operation(0, pea, a, d0, "achat", 203, 100.0))
    w = MainWindow(db)
    w.atr_provider = lambda symbol: None
    w.low_provider = lambda symbol, since: None
    return db, w, pea, a


def _cell(w, name, header):
    col = next(c for c in range(w.pos_table.columnCount()) if w.pos_table.horizontalHeaderItem(c).text() == header)
    row = next(r for r in range(w.pos_table.rowCount()) if w.pos_table.item(r, 0).text() == name)
    return w.pos_table.item(row, col)


# ---------------------------------------------------------------- perf 1 mois
def test_perf_1m_depuis_les_cours_stockes(tmp_path):
    db = Database(tmp_path / "p.db")
    a = db.add_asset("AAA", "Alpha", "EUR")
    today = date.today()
    db.save_prices(a, [(today - timedelta(days=33), 100.0), (today - timedelta(days=10), 105.0), (today, 110.0)])
    raw, ann = stats.perf_1m(db, a)
    assert raw == pytest.approx(0.10)
    assert ann == pytest.approx(1.10 ** (365.25 / 33) - 1)
    # historique trop court (actif récent) : pas de chiffre plutôt qu'un chiffre faux
    b = db.add_asset("BBB", "Beta", "EUR")
    db.save_prices(b, [(today - timedelta(days=8), 50.0), (today, 55.0)])
    assert stats.perf_1m(db, b) == (None, None)
    # cours saisi à la main : pas de perf
    c = db.add_asset("CCC", "Gamma", "EUR")
    db.save_prices(c, [(today - timedelta(days=31), 10.0), (today, 11.0)], "manual")
    assert stats.perf_1m(db, c) == (None, None)


def test_colonne_perf_1m_dans_positions(app, tmp_path):
    db, w, pea, a = _window(tmp_path)
    today = date.today()
    db.save_prices(a, [(today - timedelta(days=31), 100.0), (today, 110.0)])
    w.reload()
    it = _cell(w, "Alpha", "Perf. 1 mois/an")
    assert it.text().startswith("+") and "1 mois" in it.toolTip()
    # sans historique : un tiret
    db.save_prices(a, [(today, 110.0)])
    db.conn.execute("DELETE FROM prices WHERE asset_id=? AND date<?", (a, today.isoformat()))
    db.conn.commit()
    w.reload()
    assert _cell(w, "Alpha", "Perf. 1 mois/an").text() == "—"
    w.close()


def test_colonne_1m_visible_chez_ceux_qui_avaient_regle_leurs_colonnes(app, tmp_path):
    db = Database(tmp_path / "m.db")
    db.set_meta("pos_cols", json.dumps(["env", "qty", "perf3"]))
    db.set_meta("pos_order", json.dumps(["perf3", "env", "qty"]))
    w = MainWindow(db)
    assert "perf1m" in w._pos_visible()
    order = w._pos_order()
    assert order.index("perf1m") == order.index("perf3") - 1       # juste avant « Perf. 3 mois/an »
    # une seule fois : si on la masque ensuite, elle reste masquée
    db.set_meta("pos_cols", json.dumps(["env", "qty"]))
    w2 = MainWindow(db)
    assert "perf1m" not in w2._pos_visible()
    w.close()
    w2.close()


# ---------------------------------------------------------------- Airbag : clôture et quantité
def _trade(db, pea, a, **kw):
    t = AirbagTrade(0, pea, a, "Alpha", buy=100, stop=90, target=120, quantity=74, capital=10_000, **kw)
    tid = db.add_airbag_trade(t)
    db.mark_airbag_executed(tid, date.today() - timedelta(days=30))
    return tid


def test_cloturer_un_projet_eteint_l_alerte_et_peut_etre_rouvert(app, tmp_path):
    db, w, pea, a = _window(tmp_path)
    tid = _trade(db, pea, a)
    db.save_prices(a, [(date.today(), 85.0)])
    w.reload()
    assert len(w.stop_alerts()) == 1
    tab = w.airbag_tab
    tab.table.selectRow(0)
    tab.toggle_closed()
    assert db.airbag_trades()[0].closed == date.today()
    assert w.stop_alerts() == [] and not w.stop_banner.isVisible()
    assert tab.table.item(0, 0).text().startswith("⊘ ")
    assert "clôturé" in tab.summary.text() and "0 projet" in tab.summary.text()      # il ne compte plus dans les totaux
    tab.table.selectRow(0)
    tab.toggle_closed()                                                              # on le rouvre
    assert db.airbag_trades()[0].closed is None and len(w.stop_alerts()) == 1
    w.close()


def test_cloturer_refuse_un_projet_non_achete(app, tmp_path, monkeypatch):
    db, w, pea, a = _window(tmp_path)
    db.add_airbag_trade(AirbagTrade(0, pea, a, "Alpha", buy=100, stop=90, target=120, quantity=5, capital=10_000))
    shown = []
    monkeypatch.setattr(QMessageBox, "information", lambda *args, **kw: shown.append(args[2]))
    w.reload()
    w.airbag_tab.table.selectRow(0)
    w.airbag_tab.toggle_closed()
    assert shown and db.airbag_trades()[0].closed is None
    w.close()


def test_supprimer_un_projet_efface_l_alerte_immediatement(app, tmp_path):
    db, w, pea, a = _window(tmp_path)
    _trade(db, pea, a)
    db.save_prices(a, [(date.today(), 85.0)])
    w.reload()
    assert len(w.stop_alerts()) == 1
    w.airbag_tab.table.selectRow(0)
    w.airbag_tab.delete_selected()
    assert not w.stop_banner.isVisible() and w.stop_alerts() == []
    w.close()


def test_alerte_liee_a_la_quantite_du_projet(app, tmp_path):
    """Projet de 74 titres sur une position de 203 : une fois les 74 vendus, les 129 restants ne déclenchent plus l'alerte."""
    db, w, pea, a = _window(tmp_path)
    _trade(db, pea, a)
    db.save_prices(a, [(date.today(), 85.0)])
    w.reload()
    assert len(w.stop_alerts()) == 1
    db.add_operation(Operation(0, pea, a, date.today() - timedelta(days=1), "vente", 24, 120.0))     # vente partielle au target
    w.reload()
    assert len(w.stop_alerts()) == 1                                                                  # il reste 50 titres du projet
    db.add_operation(Operation(0, pea, a, date.today(), "vente", 50, 85.0))
    w.reload()
    assert w.stop_alerts() == []
    assert w.db.operations(pea) and sum(1 for o in db.operations(pea) if o.kind == "vente") == 2
    # une vente antérieure à l'achat du projet ne compte pas
    (tmp_path / "x").mkdir()
    db2, w2, pea2, a2 = _window(tmp_path / "x")
    _trade(db2, pea2, a2)
    db2.add_operation(Operation(0, pea2, a2, date.today() - timedelta(days=45), "vente", 74, 100.0))
    db2.save_prices(a2, [(date.today(), 85.0)])
    w2.reload()
    assert len(w2.stop_alerts()) == 1
    w.close()
    w2.close()


def test_migration_colonne_closed(tmp_path):
    import sqlite3
    p = tmp_path / "old.db"
    c = sqlite3.connect(p)
    c.execute("CREATE TABLE airbag_trades(id INTEGER PRIMARY KEY AUTOINCREMENT, envelope_id INTEGER, asset_id INTEGER, label TEXT NOT NULL DEFAULT '', "
              "currency TEXT NOT NULL DEFAULT 'EUR', fx REAL NOT NULL DEFAULT 1, mode TEXT NOT NULL DEFAULT 'stop', buy REAL NOT NULL, stop REAL NOT NULL, "
              "target REAL NOT NULL, sold_pct REAL NOT NULL DEFAULT 50, fee_pct REAL NOT NULL DEFAULT 0, risk_pct REAL NOT NULL DEFAULT 0.5, "
              "capital REAL NOT NULL DEFAULT 0, quantity REAL NOT NULL DEFAULT 0, created TEXT NOT NULL DEFAULT (date('now')), executed TEXT)")
    c.execute("INSERT INTO airbag_trades(label, buy, stop, target) VALUES('X', 10, 9, 12)")
    c.commit()
    c.close()
    db = Database(p)
    tr = db.airbag_trades()[0]
    assert tr.closed is None
    db.set_airbag_closed(tr.id, date(2026, 12, 3))
    assert db.airbag_trades()[0].closed == date(2026, 12, 3)
    db.set_airbag_closed(tr.id, None)
    assert db.airbag_trades()[0].closed is None
