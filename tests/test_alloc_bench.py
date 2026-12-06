from datetime import date, timedelta

from suivi_bourse import alloc, bench, calc, prices
from suivi_bourse.db import Database, Operation


def _db(tmp_path):
    db = Database(tmp_path / "t.db")
    e = db.add_envelope("CTO", "CTO", False)
    a = db.add_asset("AAA", "Alpha", "EUR")
    b = db.add_asset("BBB", "Bravo", "EUR")
    return db, e, a, b


# ------------------------------------------------------------------ classification / répartition
def test_classification_aller_retour(tmp_path):
    db, e, a, b = _db(tmp_path)
    assert db.classification(a) == {}
    db.set_classification(a, {"classe": {"Actions": 60, "Obligations": 40}, "zone": {}, "secteur": {"Santé": 0}})
    assert db.classification(a) == {"classe": {"Actions": 60.0, "Obligations": 40.0}}
    db.set_classification(a, {})
    assert db.classification(a) == {}
    db.set_classification(a, {"zone": {"Monde": 100}})
    db.delete_asset(a)
    assert db.classification(a) == {}


def test_breakdown_pondere_par_la_valeur():
    cl = {1: {"classe": {"Actions": 60, "Obligations": 40}}, 2: {"classe": {"Actions": 100}}}
    out = dict(alloc.breakdown([(1, 1000.0), (2, 500.0), (3, 100.0)], cl, "classe", cash=200.0))
    assert out["Actions"] == 600 + 500
    assert out["Obligations"] == 400
    assert out[alloc.CASH] == 200
    assert out[alloc.UNCLASSIFIED] == 100          # l'actif 3 n'est pas classé
    assert sum(out.values()) == 1000 + 500 + 100 + 200


def test_breakdown_reste_non_classe_et_depassement():
    cl = {1: {"zone": {"Europe": 50}}, 2: {"zone": {"USA": 80, "Europe": 80}}}
    out = dict(alloc.breakdown([(1, 100.0), (2, 100.0)], cl, "zone", cash=999.0))
    assert out["Europe"] == 50 + 50                # 80/160 de 100
    assert out[alloc.UNCLASSIFIED] == 50           # la moitié non renseignée de l'actif 1
    assert alloc.CASH not in out                   # les espèces ne comptent que dans la classe d'actifs
    assert abs(out["USA"] - 50) < 1e-9


def test_non_classe_toujours_en_dernier():
    cl = {1: {"classe": {"Actions": 100}}}
    out = alloc.breakdown([(1, 10.0), (2, 1000.0)], cl, "classe")
    assert out[-1][0] == alloc.UNCLASSIFIED and out[0][0] == "Actions"


# ------------------------------------------------------------------ benchmark
def _rows(start, n, f):
    return [(start + timedelta(days=i), f(i)) for i in range(n)]


def _setup(tmp_path):
    db, e, a, b = _db(tmp_path)
    d0 = date(2025, 1, 1)
    db.add_operation(Operation(0, e, a, d0, "achat", 10, 100.0, 1.0, 0.0))
    db.save_prices(a, [(d0, 100.0), (d0 + timedelta(days=364), 130.0)], "manuel")
    env = db.envelopes()[0]
    book = calc.PriceBook({x.id: x for x in db.assets()}, {x.id: db.price_series(x.id) for x in db.assets()}, {}, db.operations())
    return db, env, book, d0


def test_meme_performance_que_le_benchmark(tmp_path):
    db, env, book, d0 = _setup(tmp_path)
    on = d0 + timedelta(days=364)
    rows = _rows(d0, 400, lambda i: 50.0 * (1 + 0.3 * min(i, 364) / 364))     # +30 % comme l'actif
    r = bench.compare([(env, db.operations(env.id))], book, rows, "X", on=on)
    assert abs(r.port_gain - 300) < 1e-6 and abs(r.bench_gain - 300) < 1e-6
    assert abs(r.diff_gain) < 1e-6 and abs(r.diff_irr) < 1e-9
    assert r.points and r.points[0][0] == d0 and abs(r.points[-1][1] - r.points[-1][2]) < 1e-6


def test_benchmark_meilleur_ou_moins_bon(tmp_path):
    db, env, book, d0 = _setup(tmp_path)
    on = d0 + timedelta(days=364)
    up = _rows(d0, 400, lambda i: 100.0 * (1 + 0.6 * min(i, 364) / 364))       # +60 % : meilleur que l'actif
    r = bench.compare([(env, db.operations(env.id))], book, up, "X", on=on)
    assert abs(r.bench_gain - 600) < 1e-6 and abs(r.diff_gain + 300) < 1e-6
    assert r.diff_irr < 0
    flat = _rows(d0, 400, lambda i: 100.0)
    r2 = bench.compare([(env, db.operations(env.id))], book, flat, "X", on=on)
    assert abs(r2.bench_gain) < 1e-6 and r2.diff_gain > 0


def test_vente_dividende_et_historique_trop_court(tmp_path):
    db, env, book, d0 = _setup(tmp_path)
    mid = d0 + timedelta(days=180)
    db.add_operation(Operation(0, env.id, 1, mid, "vente", 4, 115.0, 1.0, 0.0))
    db.add_operation(Operation(0, env.id, 1, mid, "dividende", 0, 0, 1.0, 0.0, 20.0))
    on = d0 + timedelta(days=364)
    rows = _rows(d0 + timedelta(days=30), 400, lambda i: 100.0 + i * 0.1)    # commence après le premier achat
    r = bench.compare([(env, db.operations(env.id))], book, rows, "X", on=on)
    assert r.before_history and r.first_date == d0
    # côté portefeuille : -1000 +460 +20 + 6×130
    assert abs(r.port_gain - (780 + 460 + 20 - 1000)) < 1e-6
    assert r.bench_value > 0 and r.bench_irr is not None


def test_sans_cours_et_asset_unique(tmp_path):
    db, env, book, d0 = _setup(tmp_path)
    assert bench.compare([(env, db.operations(env.id))], book, [], "X").no_data
    rows = _rows(d0, 400, lambda i: 100.0)
    r = bench.compare([(env, db.operations(env.id))], book, rows, "X", on=d0 + timedelta(days=364), asset_id=2)
    assert r.first_date is None and r.net_invested == 0          # l'actif 2 n'a aucune opération


# ------------------------------------------------------------------ téléchargement du benchmark
def test_fetch_benchmark_conversion_devise():
    def prov(sym, start):
        if sym == "EURUSD=X":
            return "", [(date(2025, 1, 1), 2.0), (date(2025, 1, 3), 4.0)]
        return "USD", [(date(2025, 1, 1), 100.0), (date(2025, 1, 2), 100.0), (date(2025, 1, 3), 100.0)]
    f = prices.fetch_benchmark("SPY", date(2025, 1, 1), prov)
    assert f.error == "" and [round(c, 6) for _, c in f.rows] == [50.0, 50.0, 25.0]


def test_fetch_benchmark_erreur():
    def prov(sym, start):
        raise ValueError("aucun cours trouvé")
    f = prices.fetch_benchmark("ZZZ", date(2025, 1, 1), prov)
    assert "aucun cours" in f.error and not f.rows


def test_bench_prices_en_base_et_depart_incremental(tmp_path):
    db, e, a, b = _db(tmp_path)
    db.add_operation(Operation(0, e, a, date(2025, 3, 1), "achat", 1, 100.0))
    assert prices.bench_start(db, "X") == date(2025, 2, 19)
    db.save_bench_prices("X", [(date(2025, 6, 1), 10.0), (date(2025, 6, 2), 11.0)])
    assert db.bench_last_date("X") == date(2025, 6, 2)
    assert prices.bench_start(db, "X") == date(2025, 5, 26)
    assert [c for _, c in db.bench_series("X")] == [10.0, 11.0]
