"""1.0.44 : rebond de la MM courte sur la MM moyenne (sans croisement à la baisse)."""
import json
import os
from datetime import date, timedelta

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from suivi_bourse import stats
from suivi_bourse.db import Database, Operation
from suivi_bourse.mainwindow import MainWindow


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _series(closes, end=None):
    end = end or date.today()
    n = len(closes)
    return [(end - timedelta(days=n - 1 - i), c) for i, c in enumerate(closes)]


BASE = [100 + 0.6 * i for i in range(120)]                           # hausse régulière
DIP = [170, 167, 164, 161, 158, 158, 160, 164, 169, 175, 181, 187]   # repli jusqu'au contact avec la MM40, puis remontée


def _rebound_closes(k=12):
    return BASE + DIP[:k]


def _db(tmp_path, closes):
    db = Database(tmp_path / "r.db")
    a = db.add_asset("AAA", "Alpha", "EUR")
    db.save_prices(a, _series(closes))
    return db, a


def test_rebond_detecte(tmp_path):
    db, a = _db(tmp_path, _rebound_closes())
    rb = stats.mm_rebound(db, a)
    assert rb.ok is True and rb.approached and rb.context and rb.rising and not rb.crossed_down
    assert 0 < rb.gap_min <= 0.01 and rb.gap_now > rb.gap_min and rb.gap_peak >= 0.03
    assert rb.touch_date == date.today() - timedelta(days=2)             # le plus bas de l'écart : 2 séances avant la fin


def test_pas_encore_de_redemarrage_puis_signal(tmp_path):
    db, a = _db(tmp_path, _rebound_closes(9))           # contact atteint mais l'écart n'a pas encore remonté
    rb = stats.mm_rebound(db, a)
    assert rb.ok is False and rb.approached and not rb.rising


def test_croisement_a_la_baisse_n_est_pas_un_rebond(tmp_path):
    closes = BASE + [170, 164, 158, 152, 146, 140, 146, 152, 158, 164, 170, 176]
    db, a = _db(tmp_path, closes)
    rb = stats.mm_rebound(db, a)
    assert rb.ok is False and rb.crossed_down and rb.touch_date is None


def test_sans_repli_ou_a_plat_pas_de_signal(tmp_path):
    db, a = _db(tmp_path, BASE + [172 + i for i in range(12)])
    assert stats.mm_rebound(db, a).ok is False                       # pas de contact : l'écart reste large
    db3 = Database(tmp_path / "f.db")
    f = db3.add_asset("FLAT", "Plat", "EUR")
    db3.save_prices(f, _series([100.0] * 140))
    assert stats.mm_rebound(db3, f).ok is False                      # moyennes confondues : jamais « au-dessus »


def test_historique_insuffisant_ou_ancien(tmp_path):
    db = Database(tmp_path / "h.db")
    short = db.add_asset("S", "Court", "EUR")
    db.save_prices(short, _series(_rebound_closes()[-50:]))
    assert stats.mm_rebound(db, short).ok is None and "trop court" in stats.mm_rebound(db, short).reason
    old = db.add_asset("O", "Ancien", "EUR")
    db.save_prices(old, _series(_rebound_closes(), end=date.today() - timedelta(days=30)))
    assert stats.mm_rebound(db, old).ok is None and "anciens" in stats.mm_rebound(db, old).reason


def test_option_pente_de_la_mm_moyenne(tmp_path):
    db, a = _db(tmp_path, _rebound_closes())
    on = dict(stats.REB_DEFAULTS, slope=1)
    rb = stats.mm_rebound(db, a, reb=on)
    assert rb.ok is True and rb.mid_up is True                       # MM40 encore orientée à la hausse
    assert stats.mm_rebound(db, a).mid_up is None                    # option décochée : non examinée
    # support qui s'affaisse : la MM40 d'aujourd'hui est sous celle de la veille, le rebond est refusé quand l'option est cochée
    db2 = Database(tmp_path / "p.db")
    b = db2.add_asset("B", "Bêta", "EUR")
    db2.save_prices(b, _series([172.3, 172.9, 170.1, 166.9, 163.8, 163.9, 162.2, 165.4, 164.8, 167.1, 166.8, 167.5, 168.1, 171.0, 169.2, 168.3, 165.7, 162.0, 156.5, 159.0, 157.0, 159.9, 160.7, 159.1, 161.1, 158.6, 161.2, 161.0, 163.7, 166.5, 169.1, 172.2, 175.9, 174.7, 176.2, 178.0, 179.7, 179.6, 180.2, 178.5, 174.7, 172.7, 173.0, 173.3, 174.0, 170.7, 173.4, 173.5, 176.1, 176.1, 176.4, 174.8, 177.8, 176.5, 180.0, 177.4, 175.7, 174.1, 177.7, 179.7, 178.6, 176.2, 174.2, 172.5, 174.7, 177.7, 177.3, 178.5, 181.3, 182.0, 180.8, 183.5, 178.7, 175.8, 176.1]))
    cfg = dict(stats.MM_DEFAULTS, slope=1)
    assert stats.mm_rebound(db2, b, cfg, stats.REB_DEFAULTS).ok is True
    rb2 = stats.mm_rebound(db2, b, cfg, on)
    assert rb2.mid_up is False and rb2.ok is False


def test_pente_trop_longue_ne_plante_pas(tmp_path):
    db, a = _db(tmp_path, _rebound_closes())
    cfg = dict(stats.MM_DEFAULTS, slope=60)
    assert stats.mm_rebound(db, a, cfg, dict(stats.REB_DEFAULTS, slope=1)).ok in (True, False)    # historique suffisant
    short = Database(tmp_path / "s.db")
    x = short.add_asset("X", "Court", "EUR")
    short.save_prices(x, _series(_rebound_closes()[-80:]))
    assert stats.mm_rebound(short, x, cfg, dict(stats.REB_DEFAULTS, slope=1)).ok is None             # trop court, pas d'erreur


def test_reglages_du_rebond_memorises(tmp_path):
    db = Database(tmp_path / "c.db")
    assert stats.reb_config(db) == stats.REB_DEFAULTS
    new = {"prox": 2, "gap": 5, "window": 12, "up": 3, "slope": 1}
    stats.set_reb_config(db, new)
    assert stats.reb_config(db) == new
    db.set_meta("mm_reb_cfg", json.dumps({"prox": 9, "gap": 2, "window": 12, "up": 3, "slope": 0}))     # incohérent
    assert stats.reb_config(db) == stats.REB_DEFAULTS
    db.set_meta("mm_reb_cfg", "n'importe quoi")
    assert stats.reb_config(db) == stats.REB_DEFAULTS


def test_historique_des_rebonds(tmp_path):
    db, a = _db(tmp_path, _rebound_closes())
    rb = stats.mm_rebound(db, a)
    assert stats.record_mm_rebound(db, a, rb) is True
    assert stats.record_mm_rebound(db, a, rb) is True                  # même jour : toujours « nouveau »
    hist = stats.mm_rebound_history(db)
    assert len(hist) == 1 and hist[0][1] == a and hist[0][2] == rb.touch_date
    assert stats.mm_signal_history(db) == []                           # l'historique des croisements reste séparé
    day = date.today().isoformat()
    db.set_meta(f"mmreb_{a}", json.dumps([{"x": rb.touch_date.isoformat(), "f": (date.today() - timedelta(days=1)).isoformat(), "l": day}]))
    assert stats.record_mm_rebound(db, a, rb) is False                 # connu depuis la veille : « déjà signalé »
    flat = db.add_asset("F", "Plat", "EUR")
    db.save_prices(flat, _series([100.0] * 140))
    assert stats.record_mm_rebound(db, flat, stats.mm_rebound(db, flat)) is None


# ---------------------------------------------------------------- interface
def _window(tmp_path):
    db = Database(tmp_path / "w.db")
    e = db.add_envelope("PEA", "PEA", False)
    a = db.add_asset("AAA", "Alpha", "EUR")
    b = db.add_asset("BBB", "Beta", "EUR")
    for x in (a, b):
        db.add_operation(Operation(0, e, x, date.today() - timedelta(days=200), "achat", 10, 100.0))
    db.save_prices(a, _series(_rebound_closes()))
    db.save_prices(b, _series([100.0] * 140))
    return db, MainWindow(db), e, a, b


def _col(table, header):
    return next(c for c in range(table.columnCount()) if table.horizontalHeaderItem(c).text() == header)


def test_colonne_et_filtre_rebond_dans_positions(app, tmp_path):
    db, w, e, a, b = _window(tmp_path)
    t = w.pos_table
    c = _col(t, "Rebond MM")
    cells = {t.item(r, 0).text(): t.item(r, c) for r in range(t.rowCount())}
    assert cells["Alpha"].text() == "↩ MM40" and cells["Beta"].text() == "—"
    tip = cells["Alpha"].toolTip()
    assert "Contact" in tip and "Redémarrage" in tip and "Avant le repli" in tip
    w.chk_reb.setChecked(True)
    assert t.rowCount() == 1 and t.item(0, 0).text() == "Alpha"
    w.close()


def test_rebond_dans_listes_et_actifs_vendus(app, tmp_path):
    db, w, e, a, b = _window(tmp_path)
    lid = db.add_watchlist("Surveillance")
    db.watch_add(lid, a)
    db.watch_add(lid, b)
    w._fill_watch()
    t = w.watch_table
    c = _col(t, "Rebond MM")
    assert {t.item(r, 0).text(): t.item(r, c).text() for r in range(t.rowCount())}["Alpha"] == "↩ MM40"
    w.chk_reb_w.setChecked(True)
    assert t.rowCount() == 1
    # actif vendu
    s = db.add_asset("SSS", "Vendu", "EUR")
    d0 = date.today() - timedelta(days=100)
    db.add_operation(Operation(0, e, s, d0, "achat", 10, 100.0))
    db.add_operation(Operation(0, e, s, d0 + timedelta(days=10), "vente", 10, 110.0))
    db.save_prices(s, _series(_rebound_closes()))
    w.reload()
    ts = w.sold_table
    cs = _col(ts, "Rebond MM")
    assert any(ts.item(r, cs).text() == "↩ MM40" for r in range(ts.rowCount()))
    w.chk_reb_s.setChecked(True)
    assert ts.rowCount() == 1
    w.close()


def test_colonne_rebond_visible_chez_ceux_qui_avaient_regle_leurs_colonnes(app, tmp_path):
    db = Database(tmp_path / "m.db")
    db.set_meta("pos_cols", json.dumps(["env", "qty"]))
    db.set_meta("sold_cols", json.dumps(["env"]))
    for k in ("mig_perf1m", "mig_perf1m_sold", "mig_mm", "mig_mm_sold"):
        db.set_meta(k, "1")
    w = MainWindow(db)
    assert "reb" in w._pos_visible() and "reb" in w._sold_visible()
    db.set_meta("pos_cols", json.dumps(["env", "qty"]))                 # masquée ensuite : le reste
    w2 = MainWindow(db)
    assert "reb" not in w2._pos_visible()
    w.close()
    w2.close()


def test_banniere_et_historique_avec_rebond(app, tmp_path, monkeypatch):
    from suivi_bourse import mainwindow
    db, w, e, a, b = _window(tmp_path)
    assert w.mm_banner.isHidden() is False
    assert "Alpha" in w.mm_banner.text() and "rebond" in w.mm_banner.text() and "Beta" not in w.mm_banner.text()
    assert any(h[1] == a for h in stats.mm_rebound_history(db))
    w.close()
    # rebonds exclus de la bannière : elle disparaît, mais l'historique les garde
    db.set_meta("mm_banner_reb", "0")
    db.set_meta(f"mmreb_{a}", "[]")
    w = MainWindow(db)
    assert w.mm_banner.isHidden()
    db.set_meta("mm_banner_reb", "1")
    shown = {}
    monkeypatch.setattr(mainwindow, "MmHistoryDialog",
                        lambda parent, entries, names, days, cfg: type("D", (), {"exec": lambda s: shown.setdefault("e", entries)})())
    w.show_mm_history()
    assert any(en[4] == "reb" and en[1] == a for en in shown["e"])
    w.close()


def test_fenetre_reglages_rebond_et_historique(app):
    from suivi_bourse.dialogs import MmDialog, MmHistoryDialog
    d = MmDialog(None, dict(stats.MM_DEFAULTS), stats.MM_DEFAULTS)
    assert d.values() == stats.MM_DEFAULTS and d.reb_values() == stats.REB_DEFAULTS and d.banner_reb_on() is True
    d.reb_spins["prox"].setValue(2)
    d.chk_reb_slope.setChecked(True)
    d.chk_banner_reb.setChecked(False)
    assert d.reb_values()["prox"] == 2 and d.reb_values()["slope"] == 1 and d.banner_reb_on() is False
    d._reset()
    assert d.reb_values() == stats.REB_DEFAULTS
    today = date.today()
    h = MmHistoryDialog(None, [(today, 1, today, today, "reb"), (today, 2, today, today, "cross")], {1: "Alpha", 2: "Beta"}, 90,
                        dict(stats.MM_DEFAULTS))
    assert h.table.rowCount() == 2 and "Rebond" in h.table.item(0, 2).text() and "Croisement" in h.table.item(1, 2).text()
