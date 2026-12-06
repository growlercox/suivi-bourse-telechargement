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
    db = Database(tmp_path / "t.db")
    e = db.add_envelope("AV", "Assurance-vie", True)
    a = db.add_asset("", "Fonds", "EUR")
    db.add_operation(Operation(0, e, None, date(2026, 1, 5), "versement", amount=1000.0))
    db.add_operation(Operation(0, e, a, date(2026, 1, 6), "achat", 100, 9.0))
    return db, e, a


def test_regularisation_modifie_les_especes_pas_le_tri(tmp_path):
    db, e, _ = _env(tmp_path)
    ops = db.operations(e)
    avant = calc.compute_state(ops, True)
    ops.append(Operation(9, e, None, date(2026, 2, 1), "regularisation", amount=-3.21))
    apres = calc.compute_state(ops, True)
    assert avant.cash == pytest.approx(100.0)
    assert apres.cash == pytest.approx(100.0 - 3.21)
    assert apres.flows == avant.flows                     # aucun flux TRI ajouté
    ops[-1].amount = 5.0
    assert calc.compute_state(ops, True).cash == pytest.approx(105.0)


def test_dialogue_ecart_automatique(app, tmp_path):
    db, e, _ = _env(tmp_path)
    env = db.envelopes()[0]
    dlg = dialogs.CashAdjustDialog(None, db, env)
    dlg.real.setText("96,79")
    assert dlg._calc_cash() == pytest.approx(100.0)
    dlg.accept()
    op = dlg.operation()
    assert op.kind == "regularisation" and op.amount == pytest.approx(-3.21) and op.asset_id is None


def test_fenetre_bouton_et_edition(app, tmp_path):
    db, e, _ = _env(tmp_path)
    db.add_operation(Operation(0, e, None, date(2026, 2, 1), "regularisation", amount=2.5, note="test"))
    w = MainWindow(db)
    w.side_list.setCurrentRow(1)                          # l'enveloppe (suivi des espèces)
    assert not w.btn_cash.isHidden()
    w.side_list.setCurrentRow(0)
    assert w.btn_cash.isHidden()                          # pas en vue globale
    w.side_list.setCurrentRow(1)
    w.tabs.setCurrentIndex(3)
    labels = [w.op_table.item(r, 2).text() for r in range(w.op_table.rowCount())]
    assert "Régularisation des espèces" in labels
    env = db.envelopes()[0]
    op = [o for o in db.operations() if o.kind == "regularisation"][0]
    dlg = dialogs.CashAdjustDialog(None, db, env, op)
    calc_cash = dlg._calc_cash()
    dlg.real.setText(str(round(calc_cash - 1.5, 2)).replace(".", ","))     # on saisit le solde RÉEL, pas l'écart
    dlg.accept()
    assert dlg.operation().amount == pytest.approx(-1.5) and dlg.operation().id == op.id
