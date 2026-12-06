import os
from datetime import date

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from suivi_bourse import calc, dialogs
from suivi_bourse.db import Database, Operation
from suivi_bourse.mainwindow import MainWindow


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _env(tmp_path):
    db = Database(tmp_path / "p.db")
    e = db.add_envelope("CTO", "CTO", True)
    a = db.add_asset("AAA", "Alpha", "EUR")
    db.add_operation(Operation(0, e, None, date(2026, 1, 5), "versement", amount=2000.0))
    db.add_operation(Operation(0, e, a, date(2026, 1, 6), "achat", 100, 9.0, fees=1.0))   # PRU calculé : 9,01
    return db, e, a


def test_correction_impose_le_pru_sans_toucher_espèces_ni_tri(tmp_path):
    db, e, a = _env(tmp_path)
    ops = db.operations(e)
    avant = calc.compute_state(ops, True)
    assert avant.positions[a].pru == pytest.approx(9.01)
    ops.append(Operation(9, e, a, date(2026, 2, 1), "correction_pru", price=9.05))
    apres = calc.compute_state(ops, True)
    assert apres.positions[a].pru == pytest.approx(9.05)
    assert apres.positions[a].qty == pytest.approx(100)
    assert apres.cash == avant.cash                       # espèces inchangées
    assert apres.flows == avant.flows                     # aucun flux TRI ajouté
    # avant la date de la correction, le PRU calculé reste celui des achats
    assert calc.compute_state(ops, True, upto=date(2026, 1, 20)).positions[a].pru == pytest.approx(9.01)


def test_achats_et_ventes_suivants_partent_du_pru_corrige(tmp_path):
    db, e, a = _env(tmp_path)
    ops = db.operations(e)
    ops.append(Operation(9, e, a, date(2026, 2, 1), "correction_pru", price=9.05))
    ops.append(Operation(10, e, a, date(2026, 3, 1), "achat", 100, 11.0))
    st = calc.compute_state(ops, True)
    assert st.positions[a].pru == pytest.approx((905.0 + 1100.0) / 200)
    ops.append(Operation(11, e, a, date(2026, 4, 1), "vente", 50, 12.0))
    st = calc.compute_state(ops, True)
    assert st.realized == pytest.approx(50 * 12.0 - 50 * (905.0 + 1100.0) / 200)


def test_correction_sans_quantite_ou_prix_nul_est_ignoree(tmp_path):
    db, e, a = _env(tmp_path)
    ops = db.operations(e)
    ops.append(Operation(9, e, a, date(2026, 1, 1), "correction_pru", price=5.0))       # avant tout achat
    ops.append(Operation(10, e, a, date(2026, 2, 1), "correction_pru", price=0.0))      # prix invalide
    st = calc.compute_state(ops, True)
    assert st.positions[a].pru == pytest.approx(9.01)


def test_correction_sans_effet_sur_le_benchmark_ni_les_cours_deduits(tmp_path):
    from suivi_bourse import bench
    db, e, a = _env(tmp_path)
    ops = db.operations(e) + [Operation(9, e, a, date(2026, 2, 1), "correction_pru", price=1.0)]
    assert all(o.kind != "correction_pru" for o in bench._trade_ops(ops, None))
    book = calc.PriceBook({a: db.asset(a)}, {}, {}, ops)
    assert book.native_price(a, date(2026, 3, 1)) == pytest.approx(9.0)    # le PRU imposé n'est jamais pris pour un cours


def test_dialogue_pru(app, tmp_path, monkeypatch):
    db, e, a = _env(tmp_path)
    envs = db.envelopes()
    dlg = dialogs.PruAdjustDialog(None, db, envs, a, e)
    assert dlg.env.count() == 1 and dlg.env.currentData() == e
    assert dlg.calc_lbl.text().replace(" ", " ").replace("\xa0", " ").startswith("9,01")
    dlg.real.setText("9,06")
    dlg.accept()
    op = dlg.operation()
    assert (op.kind, op.asset_id, op.envelope_id) == ("correction_pru", a, e)
    assert op.price == pytest.approx(9.06) and op.fx == 1.0 and op.amount == 0.0
    # un PRU absurde est refusé (le dialogue reste ouvert : _pru n'est pas fixé)
    d2 = dialogs.PruAdjustDialog(None, db, envs, a, e)
    d2.real.setText("0")
    d2._pru = None
    from PySide6.QtWidgets import QMessageBox
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: None))
    d2.accept()
    assert d2._pru is None


def test_fenetre_menu_tableau_et_edition(app, tmp_path):
    db, e, a = _env(tmp_path)
    db.add_operation(Operation(0, e, a, date(2026, 2, 1), "correction_pru", price=9.05, note="x"))
    w = MainWindow(db)
    w.side_list.setCurrentRow(1)
    w.tabs.setCurrentIndex(3)
    labels = [w.op_table.item(r, 2).text() for r in range(w.op_table.rowCount())]
    assert "Correction du PRU" in labels
    r = labels.index("Correction du PRU")
    assert w.op_table.item(r, 7).text() == ""                                   # aucun montant affiché
    assert "9,05" in w.op_table.item(r, 5).text().replace("\xa0", " ")
    # le PRU affiché dans Positions est le PRU corrigé
    w.tabs.setCurrentIndex(2)
    assert "9,05" in w.pos_table.item(0, 4).text().replace("\xa0", " ").replace(" ", " ")
    # édition : on rouvre la ligne avec le PRU saisi
    op = [o for o in db.operations() if o.kind == "correction_pru"][0]
    dlg = dialogs.PruAdjustDialog(None, db, db.envelopes(), a, e, op)
    assert dlg.real.text() == "9,05"
    dlg.real.setText("9,07")
    dlg.accept()
    assert dlg.operation().id == op.id and dlg.operation().price == pytest.approx(9.07)
