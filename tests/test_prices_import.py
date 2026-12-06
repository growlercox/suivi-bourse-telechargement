from datetime import date

import pytest

from suivi_bourse import importer, prices
from suivi_bourse.db import Database, Operation


def fake_provider(symbol, start):
    if symbol == "BAD.PA":
        raise ValueError("aucun cours trouvé")
    if symbol == "EURUSD=X":
        return "", [(date(2026, 1, 2), 1.25), (date(2026, 11, 3), 1.25)]
    return ("USD" if symbol == "AAPL" else "EUR"), [(date(2026, 1, 2), 100.0), (date(2026, 11, 3), 120.0)]


def test_refresh_avec_faux_fournisseur(tmp_path):
    db = Database(tmp_path / "t.db")
    e = db.add_envelope("CTO", "CTO", False)
    a1 = db.add_asset("AIR.PA", "Airbus", "EUR")
    a2 = db.add_asset("AAPL", "Apple", "USD")
    a3 = db.add_asset("BAD.PA", "Mauvais", "EUR")
    for a in (a1, a2, a3):
        db.add_operation(Operation(0, e, a, date(2026, 1, 5), "achat", 1, 100.0))
    msgs = prices.refresh(db, fake_provider)
    assert any("BAD.PA" in m for m in msgs)
    assert db.last_price(a1)[1] == 120.0
    assert db.fx_series("USD")[0][1] == pytest.approx(0.8)


def test_gbp_pence_et_devise_differente(tmp_path):
    db = Database(tmp_path / "t.db")
    e = db.add_envelope("CTO", "CTO", False)
    a = db.add_asset("AAPL", "Apple", "EUR")   # devise erronée volontairement
    db.add_operation(Operation(0, e, a, date(2026, 1, 5), "achat", 1, 100.0))
    msgs = prices.refresh(db, fake_provider)
    assert any("devise" in m for m in msgs)


def test_parse_number_et_date():
    assert importer.parse_number("1 234,56 €") == pytest.approx(1234.56)
    assert importer.parse_number("1,234.56") == pytest.approx(1234.56)
    assert importer.parse_number("-12,5") == -12.5
    assert importer.parse_number("") is None
    assert importer.parse_date("31/12/2025") == date(2025, 12, 31)
    assert importer.parse_date("2025-12-31 10:30") == date(2025, 12, 31)


def test_import_csv_generique(tmp_path):
    p = tmp_path / "h.csv"
    p.write_text(
        "Date;Opération;Produit;Quantité;Cours;Frais;Montant\n"
        "02/01/2026;Achat comptant;AIRBUS;5;150,50;1,99;-754,49\n"
        "03/02/2026;Vente;AIRBUS;2;160;1,99;318\n"
        "10/03/2026;Dividende;AIRBUS;;;;12,40\n"
        "11/03/2026;Mystère;AIRBUS;;;;1\n"
        "xx/03/2026;Achat;AIRBUS;1;1;0;1\n", encoding="utf-8")
    headers, rows = importer.read_csv(p)
    m = importer.guess_mapping(headers)
    assert [headers[m[k]] for k in ("date", "kind", "label", "quantity", "price", "fees", "amount")] == \
           ["Date", "Opération", "Produit", "Quantité", "Cours", "Frais", "Montant"]
    res = importer.parse_rows(rows, m)
    assert [o.kind for o in res.ops] == ["achat", "vente", "dividende"]
    assert res.ops[0].price == pytest.approx(150.5) and res.ops[0].fees == pytest.approx(1.99)
    assert res.unknown_kinds == {"Mystère": 1}
    assert len(res.errors) == 1
    res2 = importer.parse_rows(rows, m, {"Mystère": "frais"})
    assert res2.ops[-1].kind == "frais" or any(o.kind == "frais" for o in res2.ops)


# ------------------------------------------------------------------ colonne « Ticker » facultative (v0.1.10)
def test_colonne_ticker_dans_le_csv(tmp_path):
    f = tmp_path / "pea.csv"
    f.write_text("Date;Type;Actif;Ticker;Quantité;Prix unitaire;Frais;Montant;Devise\n"
                 "06/11/2026;Versement;;;;;;1000,50;EUR\n"
                 "06/11/2026;Achat;Airbus;AIR.PA;10;120,5;;;EUR\n", encoding="utf-8-sig")
    headers, rows = importer.read_csv(f)
    m = importer.guess_mapping(headers)
    assert headers[m["label"]] == "Actif" and headers[m["ticker"]] == "Ticker"
    res = importer.parse_rows(rows, m)
    assert not res.errors and len(res.ops) == 2
    assert res.ops[0].kind == "versement" and res.ops[0].amount == 1000.5
    assert (res.ops[1].label, res.ops[1].ticker, res.ops[1].quantity, res.ops[1].price) == ("Airbus", "AIR.PA", 10, 120.5)


def test_fichier_avec_seulement_une_colonne_ticker():
    m = importer.guess_mapping(["Date", "Type", "Ticker", "Quantité", "Prix"])
    assert m["label"] == 2 and m["ticker"] == 2


def test_import_prerempli_par_le_ticker_du_csv(tmp_path):
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from suivi_bourse.dialogs import AssetResolutionDialog
    QApplication.instance() or QApplication([])
    dlg = AssetResolutionDialog(None, ["Airbus", "Fonds X"], hints={"Airbus": ("AIR.PA", "EUR")})
    assert dlg.result()["Airbus"][0] == "AIR.PA"
    assert dlg.result()["Fonds X"][0] == ""


# ------------------------------------------------------------------ colonne « Taux de change » facultative (v0.1.11)
def test_colonne_taux_de_change(tmp_path):
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from unittest import mock
    from PySide6.QtWidgets import QApplication
    from suivi_bourse.dialogs import AssetResolutionDialog, ImportDialog
    QApplication.instance() or QApplication([])
    f = tmp_path / "cto.csv"
    f.write_text("Date;Type;Actif;Ticker;Quantité;Prix unitaire;Frais;Montant;Devise;Taux de change\n"
                 "06/11/2026;Versement;;;;;;5000;EUR;\n"
                 "06/11/2026;Achat;Alphabet;GOOGL;10;300;;;USD;0,85\n"
                 "06/11/2026;Achat;Fonds;;2;50;;;EUR;\n", encoding="utf-8-sig")
    headers, rows = importer.read_csv(f)
    m = importer.guess_mapping(headers)
    assert headers[m["fx"]] == "Taux de change" and headers[m["price"]] == "Prix unitaire" and headers[m["amount"]] == "Montant"
    res = importer.parse_rows(rows, m)
    assert [o.fx for o in res.ops] == [0.0, 0.85, 0.0]
    db = Database(tmp_path / "t.db")
    env = db.add_envelope("CTO", "CTO", True)
    dlg = ImportDialog(None, db, db.envelopes(), str(f), env, None)
    with mock.patch.object(AssetResolutionDialog, "exec", return_value=True):
        dlg.accept()
    ops = {o.kind + str(o.quantity): o for o in db.operations()}
    assert ops["achat10.0"].fx == 0.85 and abs(ops["achat10.0"].gross_eur - 2550.0) < 1e-9     # 10 × 300 $ × 0,85
    assert ops["achat2.0"].fx == 1.0
    assert db.asset(ops["achat10.0"].asset_id).currency == "USD" and db.asset(ops["achat10.0"].asset_id).ticker == "GOOGL"
