from datetime import date, timedelta

import pytest

from suivi_bourse import prices, stats
from suivi_bourse.db import Database, Operation


def _prov(symbol, start):
    return "EUR", [(date(2026, 11, 2), 100.0), (date(2026, 11, 3), 110.0)]


def _ref(symbol, target):
    if symbol == "NEW.PA":
        return None                      # actif de moins de 5 ans
    if target.year >= date.today().year - 1:      # cours d'il y a 1 an
        return (date(2025, 11, 4), 88.0)
    return (date(2021, 11, 3), 50.0)


def _setup(tmp_path):
    db = Database(tmp_path / "t.db")
    e = db.add_envelope("CTO", "CTO", False)
    a = db.add_asset("AIR.PA", "Airbus", "EUR")
    n = db.add_asset("NEW.PA", "Récent", "EUR")
    for x in (a, n):
        db.add_operation(Operation(0, e, x, date(2026, 10, 1), "achat", 1, 100.0))
    return db, a, n


def test_variation_veille(tmp_path):
    db, a, _ = _setup(tmp_path)
    prices.refresh(db, _prov, ref_provider=_ref)
    assert stats.day_change(db, a) == pytest.approx(0.10)
    db.save_prices(a, [(date(2026, 11, 4), 120.0)], "manuel")   # cours manuel : pas de variation fiable
    assert stats.day_change(db, a) is None


def test_perf_5_ans(tmp_path):
    db, a, n = _setup(tmp_path)
    prices.refresh(db, _prov, ref_provider=_ref)
    perf = stats.perf_5y_annualized(db, a)
    # 50 -> 110 en 5 ans (1826 j) : (2,2)^(1/5)-1 ≈ 17,1 %/an
    assert perf == pytest.approx(2.2 ** (365.25 / 1826) - 1, rel=1e-6)
    assert stats.perf_5y_annualized(db, n) is None        # pas d'historique de 5 ans
    assert db.ref(n)["5y"]["date"] is None                    # mémorisé : on ne re-télécharge pas à chaque fois


def test_ref_non_retelechargee(tmp_path):
    db, a, n = _setup(tmp_path)
    prices.refresh(db, _prov, ref_provider=_ref)
    reqs, _, _ = prices.build_requests(db)
    assert all(r.ref_target is None for r in reqs)
    reqs, _, _ = prices.build_requests(db, today=date.today() + timedelta(days=90))
    assert all(r.ref_target is not None for r in reqs)
    db.update_asset(a, "AIR2.PA", "Airbus", "EUR")        # ticker changé : référence invalide
    reqs, _, _ = prices.build_requests(db)
    assert [r.ref_target is not None for r in reqs if r.asset_id == a] == [True]


def test_objectif(tmp_path):
    db, a, _ = _setup(tmp_path)
    prices.refresh(db, _prov)
    assert stats.target_gap(db, a) == (None, None)
    db.set_target_price(a, 121.0)
    t, gap = stats.target_gap(db, a)
    assert t == 121.0 and gap == pytest.approx(0.10)
    db.set_target_price(a, None)
    assert db.target_price(a) is None


def test_years_ago_29_fevrier():
    assert prices.years_ago(date(2028, 2, 29), 5) == date(2023, 2, 28)


def test_perf_1_an_et_tendance(tmp_path):
    db, a, n = _setup(tmp_path)
    prices.refresh(db, _prov, ref_provider=_ref)
    p1, p5, diff, level = stats.trend(db, a)
    assert p1 == pytest.approx((110 / 88) ** (365.25 / 364) - 1, rel=1e-6)
    assert p5 is not None and diff == pytest.approx((p1 - p5) * 100)
    assert level == "up1"
    assert stats.trend(db, n) == (None, None, None, None)


def test_niveaux_de_tendance():
    lv = stats.trend_level
    assert [lv(x) for x in (25, 20, 19.9, 2, 1.9, 0, -1.9, -2, -19.9, -20, -35)] == \
        ["up2", "up2", "up1", "up1", "flat", "flat", "flat", "down1", "down1", "down2", "down2"]
