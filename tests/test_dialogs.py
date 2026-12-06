import os
from datetime import date

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from suivi_bourse import dialogs
from suivi_bourse.db import Database


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def fake_search(q, limit=8):
    return [{"symbol": "AIR.PA", "name": "Airbus SE", "exchange": "Paris", "type": "Equity"}]


def test_import_csv_complet(app, tmp_path, monkeypatch):
    db = Database(tmp_path / "t.db")
    env = db.add_envelope("CTO", "CTO", False)
    p = tmp_path / "h.csv"
    p.write_text("Date;Opération;Produit;Quantité;Cours;Frais;Montant\n"
                 "02/01/2026;Achat;AIRBUS;5;150,50;1,99;-754,49\n"
                 "03/02/2026;Dividende;AIRBUS;;;;12,40\n"
                 "04/02/2026;Dépôt;;;;;1000\n", encoding="utf-8")
    dlg = dialogs.ImportDialog(None, db, db.envelopes(), str(p), env, fake_search)
    assert len(dlg.parsed.ops) == 3
    monkeypatch.setattr(dialogs.AssetResolutionDialog, "exec", lambda self: (self.auto_search(), True)[1])
    dlg.accept()
    assert dlg.result_counts == (3, 0)
    assert db.find_asset("AIR.PA").name == "Airbus SE"
    # ré-import : tout est doublon
    dlg2 = dialogs.ImportDialog(None, db, db.envelopes(), str(p), env, fake_search)
    dlg2.accept()
    assert dlg2.result_counts == (0, 3)


def test_operation_dialog_valide(app, tmp_path):
    db = Database(tmp_path / "t.db")
    env = db.add_envelope("PEA", "PEA", False)
    a = db.add_asset("AIR.PA", "Airbus", "EUR")
    dlg = dialogs.OperationDialog(None, db, db.envelopes())
    dlg.kind.setCurrentIndex(0)
    dlg.asset.setCurrentIndex(dlg.asset.findData(a))
    dlg.qty.setValue(3)
    dlg.price.setValue(100)
    dlg.fees.setValue(2)
    op = dlg.operation()
    assert (op.kind, op.quantity, op.price, op.asset_id, op.envelope_id) == ("achat", 3, 100, a, env)
    assert "302" in dlg.total.text().replace(" ", "").replace(" ", "").replace("\xa0", "")


def test_champs_numeriques_vides(app, tmp_path):
    db = Database(tmp_path / "t.db")
    db.add_envelope("PEA", "PEA", False)
    dlg = dialogs.OperationDialog(None, db, db.envelopes())
    assert dlg.qty.text() == "" and dlg.price.text() == "" and dlg.fees.text() == ""
    assert dlg.fx.value() == 1.0
    dlg.price.setValue(12.5)
    assert dlg.price.text().replace(",", ".") == "12.50"
    dlg.qty.setValue(3)
    assert dlg.qty.text() == "3"
    dlg.qty.lineEdit().setText("")
    dlg.qty.interpretText()
    assert dlg.qty.value() == 0
    dlg.qty.lineEdit().setText("7,5" if dlg.qty.locale().decimalPoint() == "," else "7.5")
    dlg.qty.interpretText()
    assert dlg.qty.value() == 7.5
