import os
from datetime import date, timedelta

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from suivi_bourse import alloc
from suivi_bourse.db import Database, Operation
from suivi_bourse.dialogs import AxisEditor, ClassifyDialog
from suivi_bourse.mainwindow import MainWindow


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _win(tmp_path):
    db = Database(tmp_path / "t.db")
    e = db.add_envelope("CTO", "CTO", False)
    a = db.add_asset("AAA", "Alpha", "EUR")
    b = db.add_asset("BBB", "Bravo", "EUR")
    d0 = date.today() - timedelta(days=200)
    db.add_operation(Operation(0, e, a, d0, "achat", 10, 100.0))
    db.add_operation(Operation(0, e, b, d0, "achat", 10, 50.0))
    db.save_prices(a, [(d0, 100.0), (date.today(), 120.0)], "manuel")
    db.save_prices(b, [(d0, 50.0), (date.today(), 55.0)], "manuel")
    return MainWindow(db), db, a, b, d0


def test_axis_editor_total_et_validation(app):
    ed = AxisEditor(["Actions", "Obligations"], {})
    assert ed.is_valid() and ed.values() == {}            # vide = non classé : accepté
    ed.add_row("Actions")                                # la ligne reprend le reste (100 %)
    assert ed.values() == {"Actions": 100.0} and ed.is_valid()
    ed.rows[0][1].setValue(60)
    assert not ed.is_valid()
    ed.add_row("Obligations")                            # 40 % proposé automatiquement
    assert ed.values() == {"Actions": 60.0, "Obligations": 40.0} and ed.is_valid()


def test_dialogue_classification_bouton_ok(app):
    from suivi_bourse.db import Asset
    from PySide6.QtWidgets import QDialogButtonBox
    dlg = ClassifyDialog(None, Asset(1, "X", "Mon ETF", "EUR"), {"classe": {"Actions": 60, "Obligations": 40}})
    ok = dlg.bb.button(QDialogButtonBox.Ok)
    assert ok.isEnabled() and dlg.values() == {"classe": {"Actions": 60.0, "Obligations": 40.0}}
    dlg.editors["zone"].add_row("Monde", 70)
    assert not ok.isEnabled()                            # 70 % : total incorrect
    dlg.editors["zone"].rows[0][1].setValue(100)
    assert ok.isEnabled()


def test_onglet_repartition(app, tmp_path):
    w, db, a, b, d0 = _win(tmp_path)
    # a : 1 200 €, b : 550 €
    assert dict(w.alloc_pies["classe"]._items) == {alloc.UNCLASSIFIED: 1750.0}
    db.set_classification(a, {"classe": {"Actions": 60, "Obligations": 40}, "zone": {"Monde": 100}})
    db.set_classification(b, {"classe": {"Actions": 100}})
    w.reload()
    cl = dict(w.alloc_pies["classe"]._items)
    assert abs(cl["Actions"] - (720 + 550)) < 1e-6 and abs(cl["Obligations"] - 480) < 1e-6
    zone = dict(w.alloc_pies["zone"]._items)
    assert abs(zone["Monde"] - 1200) < 1e-6 and abs(zone[alloc.UNCLASSIFIED] - 550) < 1e-6
    t = w.class_table
    txt = {t.item(r, 0).text(): t.item(r, 2).text() for r in range(t.rowCount())}
    assert txt["Alpha"] == "Actions 60 % · Obligations 40 %" and txt["Bravo"] == "Actions 100 %"


def test_onglet_benchmark(app, tmp_path):
    w, db, a, b, d0 = _win(tmp_path)

    def prov(sym, start):
        rows = []
        d = start
        while d <= date.today():
            rows.append((d, 100.0 + (d - start).days * 0.1))
            d += timedelta(days=1)
        return "EUR", rows
    w.bench_provider = prov
    w.tabs.setCurrentWidget(w.bench_tab_widget())
    assert "Choisis un benchmark" in w.bench_hint.text()
    w.bench_combo.setEditText("cw8.pa — Amundi MSCI World (CW8)")
    w.apply_benchmark()
    w.bench_worker.wait(5000)
    app.processEvents()
    assert db.get_meta("bench_sym_all") == "CW8.PA"
    assert db.bench_last_date("CW8.PA") == date.today()
    assert w.bk_port.value.text().startswith("+")                 # gain des titres : 20×10 + 5×10 = +250 €
    assert "250" in w.bk_port.value.text().replace(" ", "").replace(" ", "")
    assert w.bench_table.rowCount() == 2
    assert len(w.bench_chart._series) == 2
    # une enveloppe hérite du benchmark global
    w.side_list.setCurrentRow(1)
    app.processEvents()
    w._maybe_fill_bench()
    assert w._bench_symbol() == ("CW8.PA", True)
    assert "défini dans la vue globale" in w.bench_hint.text()
    w.side_list.setCurrentRow(0)
    w.remove_benchmark()
    assert w._bench_symbol() == ("", False)


def test_benchmark_symbole_introuvable(app, tmp_path):
    w, db, a, b, d0 = _win(tmp_path)

    def prov(sym, start):
        raise ValueError("aucun cours trouvé")
    w.bench_provider = prov
    w.tabs.setCurrentWidget(w.bench_tab_widget())
    w.bench_combo.setEditText("ZZZ")
    w.apply_benchmark()
    w.bench_worker.wait(5000)
    app.processEvents()
    assert "Impossible de récupérer" in w.bench_hint.text()


# ------------------------------------------------------------------ dupliquer une opération (v0.1.9)
def test_dupliquer_une_operation(app, tmp_path):
    w, db, a, b, d0 = _win(tmp_path)
    src = db.operations()[0]
    from suivi_bourse.dialogs import OperationDialog
    dlg = OperationDialog(None, db, db.envelopes(), src, copy=True)
    assert dlg.windowTitle() == "Dupliquer l'opération"
    assert dlg.date.date().toPython() == date.today()            # date du jour, pas celle du modèle
    new = dlg.operation()
    assert new.id == 0                                           # une NOUVELLE opération, le modèle n'est pas modifié
    assert (new.asset_id, new.kind, new.quantity, new.price) == (src.asset_id, src.kind, src.quantity, src.price)
    n = len(db.operations())
    w.tabs.setCurrentIndex(3)
    w.op_table.selectRow(0)
    from unittest import mock
    with mock.patch.object(OperationDialog, "exec", return_value=True):
        w.duplicate_operation()
    assert len(db.operations()) == n + 1


def test_dupliquer_sans_selection(app, tmp_path):
    w, db, a, b, d0 = _win(tmp_path)
    from unittest import mock
    from PySide6.QtWidgets import QMessageBox
    w.op_table.clearSelection()
    w.op_table.setCurrentCell(-1, -1)
    with mock.patch.object(QMessageBox, "information") as info:
        w.duplicate_operation()
    assert info.called and len(db.operations()) == 2
