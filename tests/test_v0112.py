import os
from datetime import date, timedelta

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from suivi_bourse import prices
from suivi_bourse.db import Database, Operation
from suivi_bourse.mainwindow import MainWindow


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _db(tmp_path):
    db = Database(tmp_path / "t.db")
    e1 = db.add_envelope("PEA", "PEA", False)
    e2 = db.add_envelope("CTO", "CTO", False)
    a = db.add_asset("AAA", "Alpha", "EUR")
    b = db.add_asset("BBB", "Bravo", "EUR")
    unused = db.add_asset("ZZZ", "Inutilise", "EUR")
    d0 = date.today() - timedelta(days=50)
    db.add_operation(Operation(0, e1, a, d0, "achat", 10, 100.0))
    db.add_operation(Operation(0, e2, b, d0, "achat", 5, 50.0))
    return db, e1, e2, a, b, unused


def test_actif_sans_operation_non_actualise_sauf_cible(tmp_path):
    db, e1, e2, a, b, unused = _db(tmp_path)
    ids = {r.asset_id for r in prices.build_requests(db)[0]}
    assert ids == {a, b}
    only = prices.build_requests(db, only={unused})[0]
    assert [r.asset_id for r in only] == [unused]


def test_compteur_actifs_et_dernier_cours(app, tmp_path):
    db, e1, e2, *_ = _db(tmp_path)
    w = MainWindow(db)
    w.side_list.setCurrentRow(0)
    assert w.subtitle.text() == "Total de 2 actifs répartis sur 2 enveloppes"
    w.side_list.setCurrentRow(1)
    assert "1 actif" in w.subtitle.text() and "actifs" not in w.subtitle.text()
    assert "jamais" in w.last_lbl.text()
    db.set_meta("last_refresh_at", "2026-11-07T14:32:00")
    w._show_last_refresh()
    assert w.last_lbl.text() == "Derniers cours : 07/11/2026 14:32"


def test_actualisation_cible_apres_creation(app, tmp_path):
    db, e1, e2, a, b, unused = _db(tmp_path)
    w = MainWindow(db)
    calls = []

    def fake(symbol, start, end=None):
        calls.append(symbol)
        raise RuntimeError("test")
    w.provider = fake
    before = w._assets_snapshot()
    nid = db.add_asset("NEW", "Nouveau", "EUR")
    w._refresh_changed_assets(before)
    w.worker.wait(5000)
    assert w.worker is not None and [r.asset_id for r in w.worker.reqs] == [nid]


def test_export_enveloppes(app, tmp_path, monkeypatch):
    db, e1, e2, *_ = _db(tmp_path)
    w = MainWindow(db)
    out = tmp_path / "o.csv"
    monkeypatch.setattr("suivi_bourse.mainwindow.QFileDialog.getSaveFileName", lambda *a, **k: (str(out), ""))
    monkeypatch.setattr(w, "_ask_export_envelopes", lambda envs: {e2})
    w.export_csv()
    lines = out.read_text(encoding="utf-8-sig").splitlines()
    assert len(lines) == 2 and ";CTO;" in lines[1]


def test_actifs_vendus_et_date_actualisation(app, tmp_path):
    db, e1, e2, a, b, unused = _db(tmp_path)
    today = date.today()
    db.save_prices(a, [(today - timedelta(days=50), 100.0), (today, 120.0)], "manuel")
    db.add_operation(Operation(0, e1, a, today - timedelta(days=10), "vente", 4, 110.0))
    w = MainWindow(db)
    t = w.sold_table
    assert t.rowCount() == 1
    assert t.item(0, 1).text() == "Alpha"
    assert t.item(0, 5).data(0x100) is not None or t.item(0, 5).text()
    assert "Loupé" in t.item(0, 7).text() and "40" in t.item(0, 7).text()   # 440 vendu - 480 actuel
    # actualisation ciblée : ne touche pas à la date des derniers cours
    w.provider = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x"))
    w._start_refresh(only={a})
    w.worker.wait(5000)
    assert w._refresh_partial is True


def test_maj_plan_b(monkeypatch):
    from suivi_bourse import updates

    def boom(t):
        raise OSError("timed out")
    monkeypatch.setattr(updates, "_fetch_api", boom)
    monkeypatch.setattr(updates, "_fetch_page", lambda t: ("v0.1.15", "https://x/tag/v0.1.15"))
    assert updates.fetch_latest() == ("v0.1.15", "https://x/tag/v0.1.15")
    monkeypatch.setattr(updates, "_fetch_page", boom)
    with pytest.raises(RuntimeError) as e:
        updates.fetch_latest()
    assert "API" in str(e.value) and "page web" in str(e.value)
