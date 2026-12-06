import json
import os
from datetime import date, timedelta

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox

from suivi_bourse import autoclass
from suivi_bourse.db import Database, Operation
from suivi_bourse.mainwindow import MainWindow


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_from_yahoo_action_et_etf():
    r = autoclass.from_yahoo({"quoteType": "EQUITY", "sector": "Industrials", "country": "France"})
    assert r == {"classe": {"Actions": 100.0}, "secteur": {"Industrie": 100.0}, "zone": {"France": 100.0}}
    r = autoclass.from_yahoo({"quoteType": "ETF", "asset_classes": {"stockPosition": 0.6, "bondPosition": 0.4},
                              "sector_weights": {"technology": 0.3, "financial_services": 0.2, "healthcare": 0.1}})
    assert r["classe"] == {"Actions": 60.0, "Obligations": 40.0}
    assert r["secteur"] == {"Technologie": 30.0, "Finance": 20.0, "Santé": 10.0}
    assert "zone" not in r


def test_clean_parts_normalise_et_casse():
    assert autoclass.clean_parts({"actions": 150, "obligations": 50}, "classe") == {"Actions": 75.0, "Obligations": 25.0}
    assert autoclass.clean_parts({"x": -3, "y": "abc"}, "zone") == {}


def test_gemini_classify_requete_et_reponse():
    seen = {}

    def post(url, headers, body):
        seen.update(url=url, headers=headers, body=body)
        txt = json.dumps([{"id": 7, "classe": {"Actions": 100}, "zone": {"Europe": 100}, "secteur": {"Technologie": 40, "Santé": 60}}])
        return {"candidates": [{"content": {"parts": [{"text": txt}]}}]}

    r = autoclass.gemini_classify([{"id": 7, "name": "Fonds X", "ticker": ""}], "CLE", "gemini-test", post)
    assert r[7]["secteur"] == {"Technologie": 40.0, "Santé": 60.0}
    assert "gemini-test:generateContent" in seen["url"] and seen["headers"]["x-goog-api-key"] == "CLE"
    assert "Fonds X" in json.dumps(seen["body"])
    assert "key=" not in seen["url"]            # la clé ne voyage pas dans l'URL
    with pytest.raises(autoclass.AutoClassError):
        autoclass.gemini_classify([{"id": 1, "name": "a", "ticker": ""}], "k", "m", lambda *a: {"candidates": []})


def _db(tmp_path):
    db = Database(tmp_path / "t.db")
    e = db.add_envelope("PEA", "PEA", True)
    a = db.add_asset("AIR.PA", "Airbus", "EUR")
    f = db.add_asset("", "Fonds mystère", "EUR")
    d0 = date.today() - timedelta(days=100)
    db.add_operation(Operation(0, e, None, d0, "versement", amount=10000.0))
    db.add_operation(Operation(0, e, a, d0, "achat", 10, 100.0))
    db.add_operation(Operation(0, e, f, d0, "achat", 10, 200.0))
    db.save_prices(a, [(d0, 100.0), (date.today(), 100.0)], "manuel")
    db.save_prices(f, [(d0, 200.0), (date.today(), 200.0)], "manuel")
    return db, e, a, f


def test_propose_yahoo_puis_ia(tmp_path):
    db, e, a, f = _db(tmp_path)
    yahoo = lambda t: {"quoteType": "EQUITY", "sector": "Industrials", "country": "France"}   # noqa: E731
    ai = lambda items, key, model: {i["id"]: {"classe": {"Actions": 100.0}, "zone": {"Europe": 100.0}, "secteur": {"Diversifié": 100.0}}
                                    for i in items}                                           # noqa: E731
    props, notes = autoclass.propose(db, db.assets(), "k", "m", yahoo, ai)
    by = {p.name: p for p in props}
    assert by["Airbus"].source == {"classe": "Yahoo", "secteur": "Yahoo", "zone": "Yahoo"}
    assert set(by["Fonds mystère"].source.values()) == {"IA"}
    props, notes = autoclass.propose(db, db.assets(), "", "m", yahoo, ai)       # sans clé : seul Yahoo
    assert [p.name for p in props] == ["Airbus"] and notes


def test_poids_avec_liquidites_et_camembert(app, tmp_path):
    db, e, a, f = _db(tmp_path)
    w = MainWindow(db)
    w.side_list.setCurrentRow(1)
    # titres 3000, espèces 10000-3000 = 7000, total 10000 -> Airbus pèse 10 %
    row = [r for r in range(w.pos_table.rowCount()) if w.pos_table.item(r, 0).text() == "Airbus"][0]
    assert w.pos_table.item(row, 9).text().replace(" ", "").startswith("10")
    assert "Liquidités" in w.pos_hint.text()
    w.alloc_pies["classe"].resize(400, 300)
    w.alloc_pies["classe"].grab()


def test_flux_classement_automatique(app, tmp_path, monkeypatch):
    db, e, a, f = _db(tmp_path)
    db.set_meta("gemini_key", "k")
    w = MainWindow(db)
    w.side_list.setCurrentRow(1)
    w.yahoo_class_provider = lambda t: {"quoteType": "EQUITY", "sector": "Industrials", "country": "France"}
    w.ai_class_provider = lambda items, key, model: {i["id"]: {"classe": {"Actions": 100.0}} for i in items}
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    shown = {}

    class Fake:
        def __init__(self, parent, props, notes):
            shown["props"] = props

        def exec(self):
            return 1

        def accepted_proposals(self):
            return shown["props"]

    monkeypatch.setattr("suivi_bourse.mainwindow.AutoClassifyDialog", Fake)
    w.auto_classify()
    w.classify_worker.wait(10000)
    app.processEvents()
    assert db.classification(a)["secteur"] == {"Industrie": 100.0}
    assert db.classification(f) == {"classe": {"Actions": 100.0}}


def test_groq_classify_et_reglages(app, tmp_path):
    seen = {}

    def post(url, headers, body):
        seen.update(url=url, headers=headers, body=body)
        txt = json.dumps({"actifs": [{"id": 3, "classe": {"Actions": 100}, "zone": {"Europe": 100}, "secteur": {"Santé": 100}}]})
        return {"choices": [{"message": {"content": txt}}]}

    r = autoclass.groq_classify([{"id": 3, "name": "Fonds Y", "ticker": ""}], "GK", "m-test", post)
    assert r[3]["secteur"] == {"Santé": 100.0}
    assert seen["headers"]["Authorization"] == "Bearer GK" and "groq.com" in seen["url"] and seen["body"]["model"] == "m-test"
    from suivi_bourse.dialogs import AiSettingsDialog
    d = AiSettingsDialog(None, {"provider": "gemini", "gemini_key": "g1", "groq_key": "q1"})
    assert d.key.text() == "g1" and d.model.text() == autoclass.DEFAULT_MODEL
    d.provider.setCurrentIndex(d.provider.findData("groq"))
    assert d.key.text() == "q1" and d.model.text() == autoclass.GROQ_MODEL
    d.key.setText("q2")
    v = d.values()
    assert v["provider"] == "groq" and v["groq_key"] == "q2" and v["gemini_key"] == "g1"


def test_lots_ia(tmp_path):
    db = Database(tmp_path / "t.db")
    for i in range(40):
        db.add_asset("", f"Fonds {i}", "EUR")
    calls = []

    def ai(items, key, model):
        calls.append(len(items))
        return {i["id"]: {"classe": {"Actions": 100.0}} for i in items}
    props, _ = autoclass.propose(db, db.assets(), "k", "m", lambda t: {}, ai)
    assert calls == [15, 15, 10] and len(props) == 40


def test_fiche_actif_proposer_classement(app, tmp_path, monkeypatch):
    from suivi_bourse.dialogs import AssetDialog, AssetsDialog
    monkeypatch.setattr("suivi_bourse.dialogs.QMessageBox.information", lambda *a, **k: None)
    db = Database(tmp_path / "t.db")
    yahoo = lambda t: {"quoteType": "EQUITY", "sector": "Technology", "country": "France"}   # noqa: E731
    d = AssetDialog(None, db=db, class_providers={"yahoo": yahoo, "ai": lambda *a: {}})
    d.ticker.setText("CAP.PA")
    d.name.setText("Capgemini")
    # la fenêtre de validation s'ouvre : on l'accepte telle quelle
    monkeypatch.setattr("suivi_bourse.dialogs.ClassifyDialog.exec", lambda self: (setattr(d, "classif", self.values()), 1)[1])
    d.propose_class()
    assert d.classif["secteur"] == {"Technologie": 100.0} and "Technologie" in d.class_lbl.text()
    # création via « Mes actifs » : le classement est enregistré avec l'actif
    monkeypatch.setattr("suivi_bourse.dialogs.AssetDialog.exec", lambda self: (setattr(self, "classif", {"secteur": {"Technologie": 100.0}}), 1)[1])
    monkeypatch.setattr("suivi_bourse.dialogs.AssetDialog.values", lambda self: ("CAP.PA", "Capgemini", "EUR"))
    ad = AssetsDialog(None, db)
    ad.add()
    a = db.assets()[0]
    assert db.classification(a.id)["secteur"] == {"Technologie": 100.0}
    assert ad.table.item(0, 5).text() == "Technologie"


def test_colonne_secteur_positions(app, tmp_path):
    from suivi_bourse.mainwindow import MainWindow
    db, e, a, f = _db(tmp_path)
    db.set_classification(a, {"secteur": {"Industrie": 100.0}})
    w = MainWindow(db)
    w.side_list.setCurrentRow(1)
    assert w.pos_table.isColumnHidden(15)            # masquée par défaut
    db.set_meta("pos_cols", json.dumps(["sector"]))
    w._apply_pos_columns()
    assert not w.pos_table.isColumnHidden(15)
    row = [r for r in range(w.pos_table.rowCount()) if w.pos_table.item(r, 0).text() == "Airbus"][0]
    assert w.pos_table.item(row, 15).text() == "Industrie"


def test_ordre_des_colonnes(app, tmp_path):
    from suivi_bourse.mainwindow import MainWindow, POS_COLUMNS
    from suivi_bourse.dialogs import ColumnsDialog
    from PySide6.QtCore import Qt
    db, e, a, f = _db(tmp_path)
    w = MainWindow(db)
    col_of = {k: c for k, _t, c in POS_COLUMNS}
    db.set_meta("pos_order", json.dumps(["value", "qty", "price"]))
    w._apply_pos_columns()
    h = w.pos_table.horizontalHeader()
    assert h.visualIndex(0) == 0
    assert h.visualIndex(col_of["value"]) < h.visualIndex(col_of["qty"]) < h.visualIndex(col_of["price"])
    # la boîte de dialogue restitue l'ordre
    d = ColumnsDialog(w, [(k, k) for k in w._pos_order()], {"value"})
    assert d.order()[:3] == ["value", "qty", "price"] and d.visible() == {"value"}
    it = d.list.takeItem(0)
    d.list.insertItem(2, it)
    assert d.order()[:3] == ["qty", "price", "value"]


def test_perf_3_mois_annualisee(app, tmp_path):
    from suivi_bourse import stats
    from suivi_bourse.mainwindow import MainWindow
    db, e, a, f = _db(tmp_path)
    today = date.today()
    db.save_prices(a, [(today, 110.0)], "yahoo")
    db.set_ref(a, "AIR.PA", "3m", today, today - timedelta(days=91), 100.0)
    raw, ann = stats.perf_3m(db, a)
    assert raw == pytest.approx(0.10, abs=1e-9)
    assert ann == pytest.approx(1.1 ** (365.25 / 91) - 1, abs=1e-9)
    w = MainWindow(db)
    w.side_list.setCurrentRow(1)
    db.set_meta("pos_cols", json.dumps(["perf3"]))
    w._apply_pos_columns()
    assert not w.pos_table.isColumnHidden(16)
    row = [r for r in range(w.pos_table.rowCount()) if w.pos_table.item(r, 0).text() == "Airbus"][0]
    assert "%" in w.pos_table.item(row, 16).text()
    assert stats.perf_3m(db, f) == (None, None)


def test_perf_3m_couleur_comme_1_an(app, tmp_path):
    from suivi_bourse.mainwindow import MainWindow
    db, e, a, f = _db(tmp_path)
    today = date.today()
    db.save_prices(a, [(today, 110.0)], "yahoo")
    db.set_ref(a, "AIR.PA", "3m", today, today - timedelta(days=91), 100.0)       # +10 % en 3 mois = ~+46 %/an
    db.set_ref(a, "AIR.PA", "5y", today, today - timedelta(days=1826), 100.0)     # ~+1,9 %/an sur 5 ans
    w = MainWindow(db)
    w.side_list.setCurrentRow(1)
    row = [r for r in range(w.pos_table.rowCount()) if w.pos_table.item(r, 0).text() == "Airbus"][0]
    it = w.pos_table.item(row, 16)
    assert "⇑" in it.text() and "écart" in it.toolTip()          # écart > 20 points : même flèche que la colonne 1 an


def test_deplacement_colonnes_boutons_et_depot(app):
    from PySide6.QtCore import QMimeData, QPointF, Qt
    from PySide6.QtGui import QDropEvent
    from suivi_bourse.dialogs import ColumnsDialog
    mime = QMimeData()                         # doit rester en vie aussi longtemps que les évènements de dépôt
    d = ColumnsDialog(None, [(k, k) for k in "abcde"], {"a"})
    d.show()
    d.list.setCurrentRow(0)
    d.move(1)
    assert d.order() == list("bacde")
    d.move(-1)
    d.move(-1)                                    # déjà en tête : rien ne casse
    assert d.order() == list("abcde")
    # dépôt simulé : la ligne « a » lâchée dans la moitié basse de « c » -> après « c »
    d.list.setCurrentRow(0)
    rect = d.list.visualRect(d.list.model().index(2, 0))
    pos = QPointF(20, rect.bottom() - 3)
    ev = QDropEvent(pos, Qt.MoveAction, mime, Qt.LeftButton, Qt.NoModifier)
    d.list._slot = d.list._slot_at(int(pos.y()))
    assert d.list._slot == 3
    d.list.dropEvent(ev)
    assert d.order() == list("bcade") and d.visible() == {"a"}
    # dépôt dans le vide sous la liste -> en dernier
    d.list.setCurrentRow(0)
    pos = QPointF(20, d.list.viewport().height() - 2)
    ev = QDropEvent(pos, Qt.MoveAction, mime, Qt.LeftButton, Qt.NoModifier)
    d.list._slot = None
    d.list.dropEvent(ev)
    assert d.order() == list("cadeb")
    d.close()
    d.deleteLater()
    del ev


def test_ordre_des_ia_et_repli(tmp_path):
    db, e, a, f = _db(tmp_path)
    calls = []

    def groq(items, key, model):
        calls.append("groq")
        raise autoclass.AutoClassError("Groq a répondu 403.")

    def gemini(items, key, model):
        calls.append("gemini")
        return {i["id"]: {"classe": {"Actions": 100.0}, "zone": {"Europe": 100.0}, "secteur": {"Diversifié": 100.0}} for i in items}

    chain = [("Groq", groq, "k1", "m"), ("Gemini", gemini, "k2", "m")]
    props, notes = autoclass.propose(db, db.assets(), yahoo=lambda t: {}, chain=chain)
    assert calls == ["groq", "gemini"]
    assert all(src == "IA Gemini" for p in props for src in p.source.values())
    assert any("Groq" in n for n in notes)
    # une seule IA répond : la suivante n'est pas appelée
    calls.clear()
    chain = [("Gemini", gemini, "k2", "m"), ("Groq", groq, "k1", "m")]
    autoclass.propose(db, db.assets(), yahoo=lambda t: {}, chain=chain)
    assert calls == ["gemini"]


def test_ai_chain_depuis_les_reglages(tmp_path):
    db, *_ = _db(tmp_path)
    assert autoclass.ai_chain(db) == []
    db.set_meta("gemini_key", "g")
    db.set_meta("groq_key", "r")
    db.set_meta("ai_order", "groq,gemini")
    assert [c[0] for c in autoclass.ai_chain(db)] == ["Groq", "Gemini"]
    db.set_meta("ai_order", "gemini")
    assert [c[0] for c in autoclass.ai_chain(db)] == ["Gemini"]
    db.set_meta("ai_order", "none")
    assert autoclass.ai_chain(db) == []


def test_colonnes_memorisees_par_enveloppe(app, tmp_path, monkeypatch):
    from suivi_bourse import mainwindow
    from suivi_bourse.mainwindow import MainWindow, POS_COLUMNS
    db, e1, a, f = _db(tmp_path)
    e2 = db.add_envelope("CTO", "CTO", True)
    col = {k: c for k, _t, c in POS_COLUMNS}
    w = MainWindow(db)

    def pick(vis):
        class Fake:
            def __init__(self, parent, items, visible, can_reset=False): self.items = [k for k, _l in items]
            def exec(self): return True
            def visible(self): return set(vis)
            def order(self): return self.items
        monkeypatch.setattr(mainwindow, "ColumnsDialog", Fake)

    def show(env_id):
        w.scope = env_id
        w._apply_pos_columns()

    show(e1)
    assert not w.pos_table.isColumnHidden(col["value"]) and w.pos_table.isColumnHidden(col["sector"])   # réglage par défaut
    pick({"sector"})
    w.scope = e1
    w.choose_columns()                                      # réglage propre à la première enveloppe
    assert not w.pos_table.isColumnHidden(col["sector"]) and w.pos_table.isColumnHidden(col["value"])
    show(e2)                                                # la seconde garde le réglage général
    assert w.pos_table.isColumnHidden(col["sector"]) and not w.pos_table.isColumnHidden(col["value"])
    show(None)                                              # la vue globale aussi
    assert w.pos_table.isColumnHidden(col["sector"]) and not w.pos_table.isColumnHidden(col["value"])
    pick({"qty", "pru"})
    w.scope = e2
    w.choose_columns()
    show(e1)
    assert not w.pos_table.isColumnHidden(col["sector"]) and w.pos_table.isColumnHidden(col["qty"])
    show(e2)
    assert not w.pos_table.isColumnHidden(col["qty"]) and w.pos_table.isColumnHidden(col["sector"])
    # retour au réglage général pour l'enveloppe 1
    class Reset:
        reset_requested = True
        def __init__(self, parent, items, visible, can_reset=False): Reset.can = can_reset
        def exec(self): return True
    monkeypatch.setattr(mainwindow, "ColumnsDialog", Reset)
    w.scope = e1
    w.choose_columns()
    assert Reset.can is True
    assert w.pos_table.isColumnHidden(col["sector"]) and not w.pos_table.isColumnHidden(col["value"])
    assert db.get_meta(f"pos_cols_{e1}", "") == ""
    w.choose_columns()
    assert Reset.can is False                               # plus de réglage propre : pas de bouton
    db.delete_envelope(e2)
    assert db.get_meta(f"pos_cols_{e2}", "") == ""
    w.close()


def test_colonnes_actifs_vendus(app, tmp_path, monkeypatch):
    from suivi_bourse import mainwindow
    from suivi_bourse.mainwindow import MainWindow, SOLD_COLUMNS
    db, e1, a, f = _db(tmp_path)
    col = {k: c for k, _t, c in SOLD_COLUMNS}
    w = MainWindow(db)
    w.scope = None
    w._apply_sold_columns()
    assert not w.sold_table.isColumnHidden(col["perf3"]) and not w.sold_table.isColumnHidden(col["value"])   # tout affiché par défaut

    class Fake:
        def __init__(self, parent, items, visible, can_reset=False, **kw):
            Fake.items, Fake.kw = [k for k, _l in items], kw
        def exec(self): return True
        def visible(self): return {"qty", "diff"}
        def order(self): return ["diff"] + [k for k in Fake.items if k != "diff"]
    monkeypatch.setattr(mainwindow, "ColumnsDialog", Fake)
    w.scope = e1
    w.choose_sold_columns()
    assert "env" not in Fake.items and Fake.kw["tab"] == "Actifs vendus"            # « Enveloppe » : sans objet dans une enveloppe
    assert not w.sold_table.isColumnHidden(col["diff"]) and w.sold_table.isColumnHidden(col["perf3"])
    h = w.sold_table.horizontalHeader()
    assert 2 <= h.visualIndex(col["diff"]) < h.visualIndex(col["qty"]) and h.visualIndex(0) == 0 and h.visualIndex(1) == 1    # Date et Actif restent en tête
    w.scope = None                                          # la vue globale garde le réglage général (tout affiché)
    w._apply_sold_columns()
    assert not w.sold_table.isColumnHidden(col["perf3"])

    class Reset:
        reset_requested = True
        def __init__(self, parent, items, visible, can_reset=False, **kw): Reset.can = can_reset
        def exec(self): return True
    monkeypatch.setattr(mainwindow, "ColumnsDialog", Reset)
    w.scope = e1
    w.choose_sold_columns()
    assert Reset.can is True and db.get_meta(f"sold_cols_{e1}", "") == ""
    assert not w.sold_table.isColumnHidden(col["perf3"])
    e2 = db.add_envelope("CTO", "CTO", True)
    db.set_meta(f"sold_cols_{e2}", "[]")
    db.delete_envelope(e2)
    assert db.get_meta(f"sold_cols_{e2}", "") == ""


def test_recherche_au_clavier_dans_mes_actifs(app, tmp_path):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from suivi_bourse.dialogs import AssetsDialog
    db, e1, a, f = _db(tmp_path)
    for n, t in (("Alpha Corp", "ALP.PA"), ("Séché environnement", "SCHP.PA"), ("Sanofi", "SAN.PA"), ("Total", "TTE.PA")):
        db.add_asset(t, n, "EUR")
    d = AssetsDialog(None, db)
    names = [d.table.item(r, 0).text() for r in range(d.table.rowCount())]
    # les lettres s'accumulent même si on tape lentement (plus de 0,4 s entre deux touches)
    d.table.setFocus()
    d.table.keyboardSearch("s")
    d.table.keyboardSearch("a")
    assert names[d.table.currentRow()].startswith("San")
    d.table._forget()
    d.table.keyboardSearch("sé")                            # sans tenir compte des accents ni des majuscules
    assert names[d.table.currentRow()].startswith("Séché")
    d.table._forget()
    d.table.keyboardSearch("env")                           # un mot du nom suffit à défaut
    assert names[d.table.currentRow()].startswith("Séché")
    assert d.table.PAUSE_MS >= 1000


def test_recherche_au_clavier_dans_les_tableaux(app, tmp_path):
    from suivi_bourse.mainwindow import MainWindow, NumItem, _item
    db, e1, a, f = _db(tmp_path)
    w = MainWindow(db)
    for t, col in ((w.pos_table, 0), (w.watch_table, 0), (w.sold_table, 1), (w.op_table, 3)):
        assert t.search_col == col and t.PAUSE_MS >= 1000
        t.setSortingEnabled(False)
        t.setRowCount(3)
        for r, n in enumerate(("Alpha", "Séché environnement", "Sanofi")):
            t.setItem(r, col, _item(n))
        t.keyboardSearch("s")
        t.keyboardSearch("a")                               # lettres accumulées : « sa » → Sanofi
        assert t.currentRow() == 2
        t._forget()
        t.keyboardSearch("sec")
        assert t.currentRow() == 1


def test_colonne_liquidites_des_enveloppes(app, tmp_path):
    from suivi_bourse.mainwindow import MainWindow
    db, e, a, f = _db(tmp_path)           # espèces 10000 - 1000 - 2000 = 7000 ; Airbus 1000 ; fonds mystère 2000
    db.set_classification(f, {"classe": {"Fonds en euros": 100.0}})
    w = MainWindow(db)
    t = w.env_table
    assert [t.horizontalHeaderItem(c).text() for c in (7, 8)] == ["Liquidités", "Liquidités %"]
    assert t.item(0, 7).sort_value == pytest.approx(9000) if hasattr(t.item(0, 7), "sort_value") else True
    tip = t.item(0, 7).toolTip()
    assert "Espèces" in tip and "Fonds en euros" in tip and "1 actif(s) sans classe" in tip     # Airbus n'est pas classé
    assert "90" in t.item(0, 8).text()
    assert "total" in w.env_hint.text()
    # Airbus à moitié en fonds euros : sa part compte
    db.set_classification(a, {"classe": {"Fonds en euros": 50.0, "Actions": 50.0}})
    w.reload()
    assert "sans classe" not in t.item(0, 7).toolTip()
    assert "95" in t.item(0, 8).text()


def test_colonnes_de_l_onglet_enveloppes(app, tmp_path, monkeypatch):
    from suivi_bourse import mainwindow
    from suivi_bourse.mainwindow import MainWindow, ENV_COLUMNS
    db, e, a, f = _db(tmp_path)
    col = {k: c for k, _t, c in ENV_COLUMNS}
    w = MainWindow(db)
    assert not any(w.env_table.isColumnHidden(c) for c in col.values())            # tout affiché par défaut

    class Fake:
        def __init__(self, parent, items, visible, can_reset=False, **kw):
            Fake.items, Fake.kw = [k for k, _l in items], kw
        def exec(self): return True
        def visible(self): return {"value", "liq", "liqpct"}
        def order(self): return ["liq", "liqpct", "value"] + [k for k in Fake.items if k not in ("liq", "liqpct", "value")]
    monkeypatch.setattr(mainwindow, "ColumnsDialog", Fake)
    w.choose_env_columns()
    assert Fake.kw["tab"] == "Enveloppes"
    t, h = w.env_table, w.env_table.horizontalHeader()
    assert t.isColumnHidden(col["gain"]) and not t.isColumnHidden(col["liq"])
    assert (h.visualIndex(0), h.visualIndex(col["liq"]), h.visualIndex(col["liqpct"]), h.visualIndex(col["value"])) == (0, 1, 2, 3)
    w2 = MainWindow(db)                                  # le réglage est mémorisé
    assert w2.env_table.isColumnHidden(col["gain"])
    assert w2.env_table.horizontalHeader().visualIndex(col["liq"]) == 1


def test_portefeuille_virtuel_hors_vue_globale(app, tmp_path, monkeypatch):
    from suivi_bourse.mainwindow import MainWindow
    db, e, a, f = _db(tmp_path)
    w = MainWindow(db)
    ref = (w.summary.value, w.summary.net_invested)
    assert w.real_envelopes() == w.envelopes() and not any(x.virtual for x in w.envelopes())
    # un portefeuille virtuel avec ses propres opérations, sur les mêmes actifs
    v = db.add_envelope("Entraînement", "CTO", True, True)
    d0 = date.today() - timedelta(days=50)
    db.add_operation(Operation(0, v, None, d0, "versement", amount=50000.0))
    db.add_operation(Operation(0, v, a, d0, "achat", 100, 100.0))
    db.add_operation(Operation(0, v, a, d0 + timedelta(days=10), "vente", 40, 100.0))
    w.reload_sidebar()
    w.reload()
    assert [x.virtual for x in w.envelopes()] == [False, True]
    # la vue globale ne bouge pas : valeur, net investi, tableau des enveloppes, opérations, ventes, liquidités
    assert (w.summary.value, w.summary.net_invested) == (ref[0], ref[1])
    assert w.env_table.rowCount() == 1
    assert w.op_table.rowCount() == len(db.operations(e))
    assert w.sold_table.rowCount() == 0
    assert w.airbag_tab._env_value(None) == pytest.approx(w.summary.value)
    assert "Entraînement" not in w.env_hint.text()
    assert all(x.name != "Entraînement" for x in w.real_envelopes())
    # la liste de gauche : vraies enveloppes, intitulé, puis portefeuilles virtuels
    texts = [w.side_list.item(i).text() for i in range(w.side_list.count())]
    assert texts[0].startswith("◎") and "virtuels" in texts[2] and "virtuel" in texts[3]
    # l'intitulé n'est pas sélectionnable
    w.side_list.setCurrentRow(2)
    assert w.scope is None or w.scope != v
    # en ouvrant le portefeuille virtuel, on voit ses chiffres, ses ventes et ses opérations
    w.scope = v
    w.reload()
    assert w.summary.net_invested == pytest.approx(50000.0)
    assert w.sold_table.rowCount() == 1 and w.op_table.rowCount() == 3
    assert "virtuel" in w.subtitle.text()
    # Airbag : le capital de cette enveloppe est celui du portefeuille virtuel ; « Total » ne l'inclut pas
    assert w.airbag_tab._env_value(v) > 0 and w.airbag_tab._env_value(None) == pytest.approx(ref[0])
    # l'export ne propose pas les portefeuilles virtuels
    seen = {}
    monkeypatch.setattr(MainWindow, "_ask_export_envelopes", lambda self, envs: seen.setdefault("envs", [x.name for x in envs]) and None)
    w.export_csv()
    assert seen["envs"] == ["PEA"]
    # une base ancienne (sans la colonne) est migrée
    import sqlite3
    try:
        db.conn.execute("ALTER TABLE envelopes DROP COLUMN virtual")
    except sqlite3.OperationalError:
        return                                           # SQLite trop ancien pour DROP COLUMN : on s'arrête là
    db.conn.commit()
    db2 = Database(tmp_path / "t.db")
    assert all(not x.virtual for x in db2.envelopes())
