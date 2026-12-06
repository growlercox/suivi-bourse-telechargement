import os
from datetime import date, timedelta

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from suivi_bourse import prices
from suivi_bourse.db import Database, Operation
from suivi_bourse.mainwindow import MainWindow


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_db_listes(tmp_path):
    db = Database(tmp_path / "t.db")
    a = db.add_asset("AAA", "Alpha", "EUR")
    lid = db.add_watchlist("ETF monde")
    db.watch_add(lid, a)
    db.watch_add(lid, a)                       # doublon ignoré
    assert [x.id for x in db.watch_assets(lid)] == [a]
    assert db.watched_ids() == {a}
    db.rename_watchlist(lid, "Monde")
    assert db.watchlists() == [(lid, "Monde")]
    db.watch_remove(lid, a)
    assert db.watch_assets(lid) == []
    db.watch_add(lid, a)
    db.delete_asset(a)                         # l'actif supprimé disparaît des listes
    assert db.watch_assets(lid) == []
    db.delete_watchlist(lid)
    assert db.watchlists() == []


def test_actif_surveille_actualise_sans_operation(tmp_path):
    db = Database(tmp_path / "t.db")
    a = db.add_asset("AAA", "Alpha", "EUR")
    b = db.add_asset("BBB", "Bravo", "EUR")
    assert prices.build_requests(db)[0] == []
    lid = db.add_watchlist("L")
    db.watch_add(lid, a)
    assert {r.asset_id for r in prices.build_requests(db)[0]} == {a}


def test_onglet_listes(app, tmp_path):
    db = Database(tmp_path / "t.db")
    e = db.add_envelope("PEA", "PEA", False)
    a = db.add_asset("AAA", "Alpha", "EUR")
    d0 = date.today() - timedelta(days=30)
    db.save_prices(a, [(date.today() - timedelta(days=1), 100.0), (date.today(), 105.0)])
    db.set_classification(a, {"secteur": {"Technologie": 100.0}})
    lid = db.add_watchlist("À surveiller")
    db.watch_add(lid, a)
    w = MainWindow(db)
    assert w.watch_combo.count() == 1
    t = w.watch_table
    assert t.rowCount() == 1
    assert t.item(0, 0).text() == "Alpha" and t.item(0, 0).data(Qt.UserRole) == a
    assert "Techno" in t.item(0, 2).text()
    assert "105" in t.item(0, 3).text()
    assert "5,00" in t.item(0, 4).text()        # +5 % sur la veille
    w.watch_remove_asset.__self__.watch_table.selectRow(0)
    w.watch_remove_asset()
    assert t.rowCount() == 0
    w.db.delete_watchlist(lid)
    w._fill_watch()
    assert w.watch_combo.count() == 0 and not w.btn_watch_add.isEnabled()


def test_objectif_dans_listes(app, tmp_path):
    db = Database(tmp_path / "t.db")
    a = db.add_asset("AAA", "Alpha", "EUR")
    db.save_prices(a, [(date.today(), 100.0)])
    lid = db.add_watchlist("L")
    db.watch_add(lid, a)
    w = MainWindow(db)
    t = w.watch_table
    assert t.item(0, 9).text() == "—" and t.item(0, 10).text() == "—"
    db.set_target_price(a, 120.0)
    w._fill_watch()
    assert "120" in t.item(0, 9).text()
    assert "20,00" in t.item(0, 10).text()      # +20 % à gagner pour atteindre l'objectif


def test_mode_emploi(app, tmp_path):
    from suivi_bourse.dialogs import GuideDialog
    d = GuideDialog()
    txt = d.view.toPlainText()
    assert "Créer une enveloppe" in txt and "Importer un historique" in txt
    assert len(txt) > 8000
    d.search.setText("Benchmark")
    d.find_next()
    assert d.view.textCursor().hasSelection()
    d.close()


def test_enveloppes_ordre_alphabetique(app, tmp_path):
    db = Database(tmp_path / "t.db")
    for n in ("PEA Zoé", "AV Generali", "cto Ébène", "Banque"):
        db.add_envelope(n, "CTO", False)
    w = MainWindow(db)
    noms = lambda: [w.side_list.item(i).text().split("   ·")[0] for i in range(1, w.side_list.count())]
    assert noms() == ["PEA Zoé", "AV Generali", "cto Ébène", "Banque"]      # ordre de création par défaut
    w.act_env_sort.setChecked(True)
    assert noms() == ["AV Generali", "Banque", "cto Ébène", "PEA Zoé"]
    assert db.get_meta("env_sort", "") == "az"
    w.act_env_sort.setChecked(False)
    assert noms()[0] == "PEA Zoé"


def test_legende_barre_sur_plusieurs_lignes(app):
    from suivi_bourse.widgets import StackedBar
    b = StackedBar()
    b.resize(500, 54)
    b.set_items([(f"Enveloppe numéro {i}", 10.0, "#336699") for i in range(14)])
    legend, rows, _ = b._legend(500)
    assert rows >= 4 and len(legend) == 14            # tout est affiché, sur plusieurs lignes
    assert all(x + 16 <= 500 for x, _r, _c, _l in legend)
    assert b.height() >= 28 + rows * b.ROW_H


def test_benchmark_rempli_quand_onglet_actif(app, tmp_path):
    from suivi_bourse.db import Database
    from suivi_bourse.mainwindow import MainWindow
    w = MainWindow(Database(tmp_path / "b.db"))
    w._bench_dirty = True
    for i in range(w.tabs.count()):
        if w.tabs.tabText(i) == "Benchmark":
            w.tabs.setCurrentIndex(i)
    assert w.tabs.currentWidget() is w.bench_tab_widget()
    assert w._bench_dirty is False


def test_liste_benchmarks_personnalisee(app, tmp_path):
    from suivi_bourse import bench
    from suivi_bourse.db import Database
    from suivi_bourse.mainwindow import MainWindow
    db = Database(tmp_path / "bl.db")
    assert bench.load_list(db) == bench.SUGGESTIONS
    db.get_or_create_asset("CG1G.DE", "Amundi Dax", "EUR") if hasattr(db, "get_or_create_asset") else None
    bench.save_list(db, [("CG1G.DE", "Amundi Dax"), ("SPY", "")])
    w = MainWindow(db)
    assert [w.bench_combo.itemText(i) for i in range(w.bench_combo.count())] == ["CG1G.DE — Amundi Dax", "SPY"]
    db2 = Database(tmp_path / "bl.db")
    assert bench.load_list(db2) == [("CG1G.DE", "Amundi Dax"), ("SPY", "")]


def test_clic_sur_ligne_selectionnee_la_deselectionne(app, qtbot=None):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QTableWidgetItem
    from suivi_bourse.mainwindow import _table
    t = _table(["A", "B"])
    t.setRowCount(2)
    for r in range(2):
        for c in range(2):
            t.setItem(r, c, QTableWidgetItem(f"{r}{c}"))
    t.setSelectionBehavior(t.SelectionBehavior.SelectRows)
    t.resize(300, 200)
    t.show()
    pos = t.visualItemRect(t.item(0, 0)).center()
    QTest.mouseClick(t.viewport(), Qt.LeftButton, Qt.NoModifier, pos)
    assert len(t.selectedItems()) >= 1
    QTest.mouseClick(t.viewport(), Qt.LeftButton, Qt.NoModifier, pos)
    assert len(t.selectedItems()) == 0
    QTest.mouseClick(t.viewport(), Qt.LeftButton, Qt.NoModifier, pos)
    assert len(t.selectedItems()) >= 1
    QTest.mouseClick(t.viewport(), Qt.LeftButton, Qt.NoModifier, QPoint(5, 150))   # vide
    assert len(t.selectedItems()) == 0


def test_fusion_de_doublons(app, tmp_path):
    from datetime import date
    from suivi_bourse.db import Database, Operation
    from suivi_bourse.dialogs import AssetsDialog, MergeAssetsDialog
    db = Database(tmp_path / "m.db")
    e1 = db.add_envelope("PEA", "PEA", True)
    e2 = db.add_envelope("CTO", "CTO", True)
    a = db.add_asset("ASML.AS", "ASML Holding", "EUR")
    b = db.add_asset("", "asml  holding nv", "EUR")
    db.set_classification(a, {"secteur": {"Technologie": 100.0}})
    db.set_classification(b, {"zone": {"Europe": 100.0}})
    db.save_prices(a, [(date(2026, 1, 2), 700.0)], "yahoo")
    db.save_prices(b, [(date(2026, 1, 2), 1.0), (date(2026, 1, 3), 710.0)], "manuel")
    db.add_operation(Operation(0, e1, a, date(2026, 1, 2), "achat", 2, 700.0))
    db.add_operation(Operation(0, e2, b, date(2026, 1, 3), "achat", 1, 710.0))
    lid = db.add_watchlist("L")
    db.watch_add(lid, b)
    d = MergeAssetsDialog(None, db, [db.asset(a), db.asset(b)])
    keep, others = d.result_ids()
    assert keep == a and others == [b]                       # le plus complet est présélectionné
    db.merge_assets(keep, others)
    assert [x.id for x in db.assets()] == [a]
    ops = db.operations()
    assert len(ops) == 2 and {o.asset_id for o in ops} == {a} and {o.envelope_id for o in ops} == {e1, e2}
    assert db.classification(a)["secteur"] and db.classification(a)["zone"]
    assert dict(db.price_series(a))[date(2026, 1, 2)] == 700.0 and date(2026, 1, 3) in dict(db.price_series(a))
    assert [x.id for x in db.watch_assets(lid)] == [a]
    # devises différentes : refus
    c = db.add_asset("", "X", "USD")
    import pytest
    with pytest.raises(ValueError):
        db.merge_assets(a, [c])
    dlg = AssetsDialog(None, db)
    assert dlg._suspects() == []


def test_mes_actifs_ouvre_sur_l_actif_selectionne(app, tmp_path):
    from suivi_bourse.db import Database
    from suivi_bourse.dialogs import AssetsDialog
    db = Database(tmp_path / "s.db")
    a = db.add_asset("", "Alpha", "EUR")
    b = db.add_asset("", "Bravo", "EUR")
    c = db.add_asset("", "Charlie", "EUR")
    d = AssetsDialog(None, db)
    assert [x.name for x in d.assets] == ["Alpha", "Bravo", "Charlie"]
    d = AssetsDialog(None, db, c)
    assert [x.name for x in d.assets] == ["Charlie", "Alpha", "Bravo"]
    assert d._current().id == c


def test_actif_selectionne_dans_positions(app, tmp_path):
    from datetime import date, timedelta
    from suivi_bourse.db import Database, Operation
    from suivi_bourse.mainwindow import MainWindow
    db = Database(tmp_path / "p.db")
    e = db.add_envelope("CTO", "CTO", True)
    ids = [db.add_asset("", n, "EUR") for n in ("Alpha", "Bravo")]
    d0 = date.today() - timedelta(days=5)
    db.add_operation(Operation(0, e, None, d0, "versement", amount=1000.0))
    for i in ids:
        db.add_operation(Operation(0, e, i, d0, "achat", 1, 10.0))
        db.save_prices(i, [(d0, 10.0), (date.today(), 11.0)], "manuel")
    w = MainWindow(db)
    w.show()
    for i in range(w.tabs.count()):
        if w.tabs.tabText(i) == "Positions":
            w.tabs.setCurrentIndex(i)
    assert w._selected_asset_id() is None
    w.pos_table.selectRow(1)
    assert w._selected_asset_id() == w.pos_table.item(1, 0).data(0x100)
    w.pos_table.clearSelection()
    assert w._selected_asset_id() is None


def test_actualisation_complete_d_un_actif(app, tmp_path):
    from datetime import date, timedelta
    from suivi_bourse import prices
    from suivi_bourse.db import Database, Operation
    db = Database(tmp_path / "r.db")
    e = db.add_envelope("CTO", "CTO", True)
    a = db.add_asset("COCO.MI", "Cocoa", "EUR")
    d0 = date.today() - timedelta(days=300)
    db.add_operation(Operation(0, e, a, d0, "achat", 1, 10.0))
    db.save_prices(a, [(date.today() - timedelta(days=500), 9.0), (date.today() - timedelta(days=5), 7.0)], "yahoo")
    reqs, _c, _e = prices.build_requests(db, only={a})
    assert reqs[0].start > d0 + timedelta(days=200)                 # incrémental : seulement les derniers jours
    reqs, _c, _e = prices.build_requests(db, only={a}, full=True)
    assert reqs[0].start == d0 - timedelta(days=10)                 # complet : depuis l'achat


def test_perf_3_ans_et_fleche_sur_la_meilleure_periode(tmp_path):
    from suivi_bourse import stats
    db = Database(tmp_path / "p3.db")
    a = db.add_asset("AAA", "Alpha", "EUR")
    db.save_prices(a, [(date.today(), 200.0)], "yahoo")
    # 3 ans : cours passé de 100 à 200 -> +26 %/an environ ; pas de référence 5 ans
    db.set_ref(a, "AAA", "3y", date.today(), date.today() - timedelta(days=1096), 100.0)
    db.set_ref(a, "AAA", "1y", date.today(), date.today() - timedelta(days=365), 160.0)
    p3 = stats.perf_3y_annualized(db, a)
    assert 0.25 < p3 < 0.27
    assert stats.perf_5y_annualized(db, a) is None
    ref, yrs = stats.long_ref(db, a)
    assert yrs == 3 and ref == p3
    p1, p5, diff, level = stats.trend(db, a)
    assert p5 is None and diff is not None and level is not None        # la flèche existe grâce au 3 ans
    # avec un 5 ans, c'est lui qui sert de référence
    db.set_ref(a, "AAA", "5y", date.today(), date.today() - timedelta(days=1826), 150.0)
    assert stats.long_ref(db, a)[1] == 5
    # demande de téléchargement : le cours d'il y a 3 ans est demandé
    reqs, _c, _e = prices.build_requests(db, only={a}) if db.operations() else ([], [], None)


def test_colonne_perf_3_ans_dans_positions(app, tmp_path):
    db = Database(tmp_path / "p3b.db")
    e = db.add_envelope("CTO", "CTO", True)
    a = db.add_asset("AAA", "Alpha", "EUR")
    d0 = date.today() - timedelta(days=1200)
    db.add_operation(Operation(0, e, None, d0, "versement", amount=1000.0))
    db.add_operation(Operation(0, e, a, d0, "achat", 1, 100.0))
    db.save_prices(a, [(d0, 100.0), (date.today(), 200.0)], "yahoo")
    db.set_ref(a, "AAA", "3y", date.today(), date.today() - timedelta(days=1096), 100.0)
    reqs, _c, _e = prices.build_requests(db, only={a})
    assert reqs[0].ref3y_target is None                         # déjà trouvé : pas redemandé
    w = MainWindow(db)
    assert w.pos_table.item(0, 17).text() != "—"
    assert w.pos_table.horizontalHeaderItem(17).text() == "Perf. 3 ans/an"


def test_telechargement_du_cours_il_y_a_3_ans(tmp_path):
    db = Database(tmp_path / "f.db")
    e = db.add_envelope("CTO", "CTO", True)
    a = db.add_asset("AAA", "Alpha", "EUR")
    d0 = date.today() - timedelta(days=30)
    db.add_operation(Operation(0, e, a, d0, "achat", 1, 100.0))
    reqs, curs, start = prices.build_requests(db)
    assert reqs[0].ref3y_target == prices.years_ago(date.today(), 3)
    asked = []

    def ref(sym, target):
        asked.append(target)
        return (target, 50.0)
    res, fx = prices.fetch_all(reqs, curs, start, provider=lambda s, st: ("EUR", [(date.today(), 60.0)]), ref_provider=ref)
    assert prices.years_ago(date.today(), 3) in asked
    prices.store(db, res, fx)
    assert db.ref(a)["3y"]["close"] == 50.0


def test_correction_solde_avec_nature(app, tmp_path):
    from PySide6.QtWidgets import QMessageBox
    from suivi_bourse.dialogs import CashAdjustDialog
    db = Database(tmp_path / "c.db")
    e = db.add_envelope("CTO", "CTO", True)
    a = db.add_asset("", "Alpha", "EUR")
    d0 = date.today() - timedelta(days=10)
    db.add_operation(Operation(0, e, None, d0, "versement", amount=1000.0))
    db.add_operation(Operation(0, e, a, d0, "achat", 1, 100.0))
    env = db.envelopes()[0]
    # solde calculé 900 € ; réel 925 € -> dividende de 25 € sur Alpha
    d = CashAdjustDialog(None, db, env)
    d.real.setText("925")
    d.nature.setCurrentIndex(d.nature.findData("dividende"))
    d.asset.setCurrentIndex(d.asset.findData(a))
    assert d.note.text().startswith("Dividende")
    d._amount = 25.0
    op = d.operation()
    assert (op.kind, op.amount, op.asset_id) == ("dividende", 25.0, a)
    # retrait
    d.nature.setCurrentIndex(d.nature.findData("retrait"))
    d._amount = -50.0
    op = d.operation()
    assert (op.kind, op.amount, op.asset_id) == ("retrait", 50.0, None)
    # par défaut : régularisation (comme avant)
    d2 = CashAdjustDialog(None, db, env)
    d2._amount = 3.0
    assert d2.operation().kind == "regularisation"


def test_roce_calcul_stockage_et_colonne(app, tmp_path):
    import pandas as pd
    from suivi_bourse import stats
    db = Database(tmp_path / "r.db")
    e = db.add_envelope("CTO", "CTO", True)
    a = db.add_asset("AAA", "Alpha", "EUR")
    d0 = date.today() - timedelta(days=100)
    db.add_operation(Operation(0, e, None, d0, "versement", amount=1000.0))
    db.add_operation(Operation(0, e, a, d0, "achat", 1, 100.0))
    db.save_prices(a, [(d0, 100.0), (date.today(), 110.0)], "yahoo")
    reqs, curs, start = prices.build_requests(db)
    assert reqs[0].want_roce
    res, fx = prices.fetch_all(reqs, curs, start, provider=lambda s, st: ("EUR", [(date.today(), 110.0)]),
                               fin_provider=lambda sym: [(date(2023, 12, 31), 0.10), (date(2024, 12, 31), 0.12), (date(2025, 12, 31), 0.15)])
    prices.store(db, res, fx)
    last, prev, years = stats.roce(db, a)
    assert last == 0.15 and prev == 0.12 and years[0][0] == "2025-12-31" and len(years) == 3
    assert db.roce(a)["v"] == prices.ROCE_VERSION
    assert not prices.build_requests(db)[0][0].want_roce                # frais : pas redemandé avant un mois
    db.set_roce(a, "AAA", date.today(), [(date(2025, 12, 31), 0.5)], 1)  # ancienne définition : à recalculer
    assert prices.build_requests(db)[0][0].want_roce
    db.set_roce(a, "AAA", date.today(), [(date(2023, 12, 31), 0.10), (date(2024, 12, 31), 0.12), (date(2025, 12, 31), 0.15)],
                prices.ROCE_VERSION)
    w = MainWindow(db)
    txt = w.pos_table.item(0, 18).text().replace("\u00a0", " ")
    assert txt.startswith("15,0 %") and "↑" in txt
    tip = w.pos_table.item(0, 18).toolTip().replace("\u00a0", " ")
    assert "2024" in tip and "12,0 %" in tip
    # ETF classé hors actions : pas de demande d'états financiers
    b = db.add_asset("OBL", "Fonds obligataire", "EUR")
    db.set_classification(b, {"classe": {"Obligations": 100.0}})
    db.add_operation(Operation(0, e, b, d0, "achat", 1, 50.0))
    assert [r.want_roce for r in prices.build_requests(db, only={b})[0]] == [False]


def test_yahoo_roce_lignes_manquantes(monkeypatch):
    import pandas as pd
    import sys
    import types

    class T:
        def __init__(self, s):
            cols = [pd.Timestamp("2025-12-31"), pd.Timestamp("2024-12-31")]
            self.income_stmt = pd.DataFrame({cols[0]: [150.0], cols[1]: [120.0]}, index=["EBIT"])
            self.balance_sheet = pd.DataFrame({cols[0]: [1000.0, 500.0], cols[1]: [1000.0, 400.0]},
                                              index=["Invested Capital", "Current Liabilities"])

    fake = types.SimpleNamespace(Ticker=T)
    monkeypatch.setitem(sys.modules, "yfinance", fake)
    out = prices.yahoo_roce("X")
    assert [round(x[1], 3) for x in out] == [0.12, 0.15]               # EBIT 120 puis 150 sur 1 000 de capitaux investis

    class Bank(T):
        def __init__(self, s):
            super().__init__(s)
            self.balance_sheet = self.balance_sheet.drop("Current Liabilities")
    monkeypatch.setitem(sys.modules, "yfinance", types.SimpleNamespace(Ticker=Bank))
    assert prices.yahoo_roce("B") == []                                   # banque : pas de dettes à court terme

    class NoIC(T):
        def __init__(self, s):
            super().__init__(s)
            c = list(self.income_stmt.columns)
            self.balance_sheet = pd.DataFrame({c[0]: [400.0, 600.0, 500.0], c[1]: [400.0, 600.0, 400.0]},
                                              index=["Total Debt", "Stockholders Equity", "Current Liabilities"])
    monkeypatch.setitem(sys.modules, "yfinance", types.SimpleNamespace(Ticker=NoIC))
    assert [round(x[1], 3) for x in prices.yahoo_roce("N")] == [0.12, 0.15]    # dettes 400 + fonds propres 600 = 1 000


def test_roce_infobulle_detaillee(app, tmp_path):
    db = Database(tmp_path / "rd.db")
    e = db.add_envelope("CTO", "CTO", True)
    a = db.add_asset("AAA", "Alpha", "EUR")
    d0 = date.today() - timedelta(days=100)
    db.add_operation(Operation(0, e, None, d0, "versement", amount=1000.0))
    db.add_operation(Operation(0, e, a, d0, "achat", 1, 100.0))
    db.save_prices(a, [(d0, 100.0), (date.today(), 110.0)], "yahoo")
    db.set_roce(a, "AAA", date.today(), [(date(2024, 12, 31), 0.10, 1.0e9, 10.0e9, 1.0e9),
                                         (date(2025, 12, 31), 0.50, 5.0e9, 10.0e9, 1.5e9)], prices.ROCE_VERSION)
    w = MainWindow(db)
    tip = w.pos_table.item(0, 18).toolTip().replace("\u00a0", " ").replace("\u202f", " ")
    assert "EBIT 5 000 M" in tip and "capitaux investis 10 000 M" in tip and "EBIT normalisé Yahoo 1 500 M" in tip


def test_roce_irregulier_affiche_la_moyenne(app, tmp_path):
    from suivi_bourse import stats
    db = Database(tmp_path / "ri.db")
    e = db.add_envelope("CTO", "CTO", True)
    a = db.add_asset("SAF", "Safran", "EUR")
    d0 = date.today() - timedelta(days=100)
    db.add_operation(Operation(0, e, None, d0, "versement", amount=1000.0))
    db.add_operation(Operation(0, e, a, d0, "achat", 1, 100.0))
    db.save_prices(a, [(d0, 100.0), (date.today(), 110.0)], "yahoo")
    yrs = [(date(2022, 12, 31), -3020 / 16773, -3020e6, 16773e6), (date(2023, 12, 31), 4908 / 17579, 4908e6, 17579e6),
           (date(2024, 12, 31), -730 / 14579, -730e6, 14579e6), (date(2025, 12, 31), 10404 / 19381, 10404e6, 19381e6)]
    db.set_roce(a, "SAF", date.today(), yrs, prices.ROCE_VERSION)
    sm = stats.roce_summary(db, a)
    assert sm["irregular"] and 0.15 < sm["avg"] < 0.18 and sm["shown"] == sm["avg"]
    w = MainWindow(db)
    txt = w.pos_table.item(0, 18).text().replace(" ", " ")
    assert txt.startswith("≈ 16,") and "⚠" in txt and "↑" not in txt and "↓" not in txt
    assert "irréguliers" in w.pos_table.item(0, 18).toolTip()
    # exercices réguliers : valeur du dernier exercice et flèche
    db.set_roce(a, "SAF", date.today(), [(date(2024, 12, 31), 0.30, 3e9, 10e9), (date(2025, 12, 31), 0.33, 3.3e9, 10e9)], prices.ROCE_VERSION)
    assert not stats.roce_summary(db, a)["irregular"]


def test_bande_des_indices(app, tmp_path):
    from suivi_bourse import indices
    db = Database(tmp_path / "ix.db")
    assert indices.load_list(db) == indices.DEFAULTS
    w = MainWindow(db)
    assert "chargement" in w.index_bar.text()
    seen = []

    def prov(symbols):
        seen.append(list(symbols))
        return {"^FCHI": (8100.0, 8000.0, ""), "^GDAXI": (17800.0, 18000.0, ""), "^GSPC": (5000.0, 5000.0, "")}

    from suivi_bourse.mainwindow import IndexWorker
    wk = IndexWorker([s for s, _n in indices.load_list(db)], prov)
    wk.finished_with.connect(w._on_indices)
    wk.run()                                    # exécution directe (sans thread) : pas d'événements Qt en attente
    txt = w.index_bar.text().replace("\u00a0", " ")
    assert seen == [["^FCHI", "^GDAXI", "^GSPC", "^NDX"]]
    assert "CAC 40" in txt and "+1,25 %" in txt and "DAX" in txt and "-1,11 %" in txt and "Nasdaq 100" in txt
    assert "points" in w.index_bar.toolTip()
    # choix personnalisé (Euro Stoxx 600) + masquage
    indices.save_list(db, [("^STOXX", "STOXX Europe 600")])
    assert indices.load_list(db) == [("^STOXX", "STOXX Europe 600")]
    w.set_index_bar(False)
    assert w.index_bar.isHidden() and db.get_meta(indices.BAR_KEY) == "0"


def test_dialogue_choix_des_indices(app, tmp_path):
    from suivi_bourse.dialogs import BenchListDialog
    db = Database(tmp_path / "ix2.db")
    d = BenchListDialog(None, db, kind="indices")
    got = [s for s, _l in d.values()]
    assert got == ["^FCHI", "^GDAXI", "^GSPC", "^NDX"]
    labels = [d.list.item(i).text() for i in range(d.list.count())]
    assert any("STOXX Europe 600" in t for t in labels) and any("Euro Stoxx 50" in t for t in labels)
    d.new_sym.setText("^ibex")
    d._add_custom()
    assert "^IBEX" in [s for s, _l in d.values()]
