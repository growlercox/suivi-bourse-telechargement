from datetime import date

import pytest

from suivi_bourse.calc import PriceBook, compute_state, history, summarize, xirr
from suivi_bourse.db import Asset, Database, Envelope, Operation


def op(i, d, kind, asset=1, qty=0, price=0, fees=0, amount=0, fx=1.0, env=1):
    return Operation(i, env, asset, d, kind, qty, price, fx, fees, amount)


def test_xirr_simple_un_an():
    r = xirr([(date(2025, 1, 1), -1000), (date(2026, 1, 1), 1100)])
    assert r == pytest.approx(0.10, abs=1e-6)


def test_xirr_plusieurs_flux():
    # référence Excel : =XIRR sur ces flux
    flows = [(date(2024, 1, 1), -1000), (date(2024, 7, 1), -500), (date(2025, 1, 1), 1700)]
    r = xirr(flows)
    t = [(d - flows[0][0]).days / 365 for d, _ in flows]
    assert sum(a / (1 + r) ** ti for ti, (_, a) in zip(t, flows)) == pytest.approx(0, abs=1e-6)


def test_xirr_non_calculable():
    assert xirr([(date(2025, 1, 1), -100)]) is None
    assert xirr([(date(2025, 1, 1), -100), (date(2025, 1, 1), 120)]) is None
    assert xirr([(date(2025, 1, 1), 100), (date(2025, 6, 1), 120)]) is None


def test_xirr_perte():
    r = xirr([(date(2025, 1, 1), -1000), (date(2026, 1, 1), 900)])
    assert r == pytest.approx(-0.10, abs=1e-6)


def test_pru_et_plus_value_realisee():
    ops = [
        op(1, date(2025, 1, 2), "achat", qty=10, price=100, fees=5),   # coût 1005
        op(2, date(2025, 2, 2), "achat", qty=10, price=120, fees=5),   # coût 1205 -> total 2210 / 20
        op(3, date(2025, 3, 2), "vente", qty=5, price=130, fees=5),    # produit 645
    ]
    st = compute_state(ops, track_cash=False)
    pos = st.positions[1]
    assert pos.qty == 15
    assert pos.pru == pytest.approx(110.5)
    assert st.realized == pytest.approx(645 - 5 * 110.5)
    assert pos.cost == pytest.approx(110.5 * 15)


def test_devise_etrangere():
    ops = [op(1, date(2025, 1, 2), "achat", qty=10, price=100, fx=0.9)]
    st = compute_state(ops, False)
    assert st.positions[1].cost == pytest.approx(900)


def test_cash_suivi():
    ops = [
        op(1, date(2025, 1, 1), "versement", asset=None, amount=5000),
        op(2, date(2025, 1, 2), "achat", qty=10, price=100, fees=10),
        op(3, date(2025, 6, 1), "dividende", amount=50),
        op(4, date(2025, 7, 1), "retrait", asset=None, amount=500),
    ]
    st = compute_state(ops, True)
    assert st.cash == pytest.approx(5000 - 1010 + 50 - 500)
    assert st.net_invested == pytest.approx(4500)


def _book(price):
    assets = {1: Asset(1, "AAA", "Actif A", "EUR")}
    return PriceBook(assets, {1: [(date(2025, 1, 1), price)]}, {}, [])


def test_summary_tri_sans_suivi_cash():
    env = Envelope(1, "CTO", "CTO", False)
    ops = [op(1, date(2025, 1, 1), "achat", qty=10, price=100)]
    s = summarize([(env, ops)], _book(110), on=date(2026, 1, 1))
    assert s.value == pytest.approx(1100)
    assert s.net_invested == pytest.approx(1000)
    assert s.gain == pytest.approx(100)
    assert s.latent == pytest.approx(100)
    assert s.irr == pytest.approx(0.10, abs=1e-6)


def test_summary_global_multi_enveloppes():
    e1 = Envelope(1, "PEA", "PEA", False)
    e2 = Envelope(2, "AV", "Assurance-vie", True)
    o1 = [op(1, date(2025, 1, 1), "achat", qty=10, price=100, env=1)]
    o2 = [op(2, date(2025, 1, 1), "versement", asset=None, amount=1000, env=2)]
    s = summarize([(e1, o1), (e2, o2)], _book(110), on=date(2026, 1, 1))
    assert s.value == pytest.approx(1100 + 1000)
    assert s.net_invested == pytest.approx(2000)


def test_historique():
    env = Envelope(1, "CTO", "CTO", False)
    ops = [op(1, date(2025, 1, 1), "achat", qty=10, price=100)]
    h = history([(env, ops)], _book(110), end=date(2025, 1, 31))
    assert h[0][0] == date(2025, 1, 1) and h[-1][0] == date(2025, 1, 31)
    assert h[-1][1] == pytest.approx(1100) and h[-1][2] == pytest.approx(1000)


def test_base_de_donnees(tmp_path):
    db = Database(tmp_path / "t.db")
    e = db.add_envelope("PEA Bourse", "PEA", False)
    a = db.add_asset("air.pa", "Airbus", "EUR")
    o = Operation(0, e, a, date(2025, 1, 2), "achat", 3, 150.0, 1.0, 1.0, 0, "")
    oid = db.add_operation(o)
    assert db.operation_exists(o)
    assert db.operations(e)[0].id == oid
    assert db.find_asset("AIR.PA").name == "Airbus"
    db.save_prices(a, [(date(2025, 1, 2), 150.0)])
    assert db.last_price(a)[1] == 150.0
    db.delete_envelope(e)
    assert db.operations() == []


def test_cours_devise_origine():
    assets = {1: Asset(1, "AAPL", "Apple", "USD")}
    book = PriceBook(assets, {1: [(date(2025, 1, 1), 100.0)]}, {"USD": [(date(2025, 1, 1), 0.9)]}, [])
    env = Envelope(1, "CTO", "CTO", False)
    ops = [op(1, date(2025, 1, 1), "achat", qty=10, price=100, fx=0.9)]
    s = summarize([(env, ops)], book, on=date(2025, 6, 1))
    p = s.positions[0]
    assert p.native_price == pytest.approx(100.0) and p.currency == "USD"
    assert p.price == pytest.approx(90.0)


def test_changement_ticker_purge_les_cours(tmp_path):
    db = Database(tmp_path / "t.db")
    a = db.add_asset("COCO.L", "Cocoa", "USD")
    db.save_prices(a, [(date(2026, 1, 2), 8.67)], "yahoo")
    db.save_prices(a, [(date(2026, 1, 3), 9.0)], "manuel")
    db.update_asset(a, "COCO.MI", "Cocoa", "EUR")
    assert db.price_series(a) == [(date(2026, 1, 3), 9.0)]
    db.update_asset(a, "COCO.MI", "Cocoa renommé", "EUR")   # simple renommage : rien n'est purgé
    assert len(db.price_series(a)) == 1


def test_format_cle_licence():
    from suivi_bourse import licence
    assert licence.is_valid_format("sb-7k2m-9qxa-4tld")
    assert licence.is_valid_format(" SB-7K2M-9QXA-4TLD \n")
    assert not licence.is_valid_format("SB-7K2M-9QXA")
    assert not licence.is_valid_format("SB-0K2M-9QXA-4TLD")     # 0 et O exclus
    assert not licence.is_valid_format("XX-7K2M-9QXA-4TLD")


def test_position_envelope_names():
    e1 = Envelope(1, "PEA", "PEA", False)
    e2 = Envelope(2, "CTO", "CTO", False)
    o1 = [op(1, date(2025, 1, 1), "achat", qty=10, price=100, env=1)]
    o2 = [op(2, date(2025, 1, 1), "achat", qty=5, price=100, env=2)]
    s = summarize([(e1, o1)], _book(110), on=date(2026, 1, 1))
    assert s.positions[0].envelope == "PEA"
    s = summarize([(e1, o1), (e2, o2)], _book(110), on=date(2026, 1, 1))
    assert len(s.positions) == 1 and s.positions[0].qty == 15
    assert s.positions[0].envelope == "PEA, CTO"
    assert len(s.positions_by_env) == 2
    assert {v.envelope for v in s.positions_by_env} == {"PEA", "CTO"}
    assert sum(v.qty for v in s.positions_by_env) == 15
