"""1.0.40 : « Perf. 1 mois/an » aussi dans « Actifs vendus » et « Listes »."""
import json
import os
from datetime import date, timedelta

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from suivi_bourse.db import Database, Operation
from suivi_bourse.mainwindow import MainWindow


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _col(table, header):
    return next(c for c in range(table.columnCount()) if table.horizontalHeaderItem(c).text() == header)


def _db(tmp_path):
    db = Database(tmp_path / "t.db")
    e = db.add_envelope("PEA", "PEA", False)
    a = db.add_asset("AAA", "Alpha", "EUR")
    today = date.today()
    db.add_operation(Operation(0, e, a, today - timedelta(days=90), "achat", 10, 100.0))
    db.add_operation(Operation(0, e, a, today - timedelta(days=5), "vente", 10, 110.0))
    db.save_prices(a, [(today - timedelta(days=31), 100.0), (today, 110.0)])
    return db, e, a


def test_perf_1m_dans_actifs_vendus(app, tmp_path):
    db, e, a = _db(tmp_path)
    w = MainWindow(db)
    t = w.sold_table
    assert t.rowCount() == 1
    it = t.item(0, _col(t, "Perf. 1 mois/an"))
    assert it.text().startswith("+") and "1 mois" in it.toolTip()
    h = t.horizontalHeader()
    # affichée juste avant « Perf. 3 mois/an », comme dans Positions
    assert h.visualIndex(_col(t, "Perf. 1 mois/an")) == h.visualIndex(_col(t, "Perf. 3 mois/an")) - 1
    w.close()


def test_perf_1m_dans_listes(app, tmp_path):
    db, e, a = _db(tmp_path)
    lid = db.add_watchlist("Surveillance")
    db.watch_add(lid, a)
    w = MainWindow(db)
    w.tabs.setCurrentIndex(w.tabs.count() - 2)
    w._fill_watch()
    t = w.watch_table
    assert t.rowCount() >= 1
    it = t.item(0, _col(t, "Perf. 1 mois/an"))
    assert it.text().startswith("+") and "1 mois" in it.toolTip()
    h = t.horizontalHeader()
    assert h.visualIndex(_col(t, "Perf. 1 mois/an")) == h.visualIndex(_col(t, "Perf. 3 mois/an")) - 1
    w.close()


def test_colonne_1m_actifs_vendus_chez_ceux_qui_avaient_regle_leurs_colonnes(app, tmp_path):
    db = Database(tmp_path / "m.db")
    db.set_meta("sold_cols", json.dumps(["qty", "perf3"]))
    db.set_meta("sold_order", json.dumps(["perf3", "qty"]))
    db.set_meta("mig_perf1m", "1")                           # déjà migré en 1.0.39 pour Positions
    w = MainWindow(db)
    w._migrate_perf1m()
    assert "perf1m" in w._sold_visible()
    order = w._sold_order()
    assert order.index("perf1m") == order.index("perf3") - 1
    db.set_meta("sold_cols", json.dumps(["qty"]))            # une seule fois : masquée ensuite, elle le reste
    w2 = MainWindow(db)
    assert "perf1m" not in w2._sold_visible()
    w.close()
    w2.close()
