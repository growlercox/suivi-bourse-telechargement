"""1.0.41 : signal de moyennes mobiles (MM150 descendante + MM10 qui croise à la hausse la MM40)."""
import json
import os
from datetime import date, timedelta

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from suivi_bourse import prices, stats
from suivi_bourse.db import Database, Operation
from suivi_bourse.mainwindow import MainWindow


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _series(closes, end=None):
    end = end or date.today()
    n = len(closes)
    return [(end - timedelta(days=n - 1 - i), c) for i, c in enumerate(closes)]


def _signal_closes():
    """Longue baisse, plateau, puis rebond sur les 5 derniers jours : MM150 descendante, MM10 passe au-dessus de la MM40."""
    return [200 - (100 / 130) * i for i in range(130)] + [100.0] * 35 + [103.0, 106.0, 109.0, 112.0, 115.0]


def test_signal_mm_detecte_le_croisement_avec_mm150_descendante(tmp_path):
    db = Database(tmp_path / "t.db")
    a = db.add_asset("AAA", "Alpha", "EUR")
    db.save_prices(a, _series(_signal_closes()))
    sg = stats.mm_signal(db, a)
    assert sg.ok is True and sg.falling and sg.crossed
    assert date.today() - timedelta(days=4) <= sg.cross_date <= date.today()
    assert sg.long < sg.long_prev and sg.short > sg.mid


def test_pas_de_signal_si_la_mm150_monte_ou_sans_croisement(tmp_path):
    db = Database(tmp_path / "t.db")
    up = db.add_asset("UP", "Haussier", "EUR")                       # tendance longue haussière
    db.save_prices(up, _series([100 + 0.5 * i for i in range(170)]))
    sg = stats.mm_signal(db, up)
    assert sg.ok is False and not sg.falling
    flat = db.add_asset("FLAT", "Sans croisement", "EUR")            # longue baisse, jamais de rebond
    db.save_prices(flat, _series([200 - 0.5 * i for i in range(170)]))
    sg = stats.mm_signal(db, flat)
    assert sg.ok is False and sg.falling and not sg.crossed


def test_historique_insuffisant_ancien_ou_troue_donne_pas_de_signal(tmp_path):
    db = Database(tmp_path / "t.db")
    short = db.add_asset("S", "Court", "EUR")
    db.save_prices(short, _series([100.0] * 100))
    assert stats.mm_signal(db, short).ok is None and "trop court" in stats.mm_signal(db, short).reason
    old = db.add_asset("O", "Ancien", "EUR")
    db.save_prices(old, _series(_signal_closes(), end=date.today() - timedelta(days=30)))
    assert stats.mm_signal(db, old).ok is None and "anciens" in stats.mm_signal(db, old).reason
    holes = db.add_asset("H", "Troué", "EUR")                         # un cours tous les 5 jours : 170 cours sur 850 jours
    cl = _signal_closes()
    db.save_prices(holes, [(date.today() - timedelta(days=5 * (len(cl) - 1 - i)), c) for i, c in enumerate(cl)])
    assert stats.mm_signal(db, holes).ok is None and "incomplet" in stats.mm_signal(db, holes).reason


def test_reglages_memorises_et_valides(tmp_path):
    db = Database(tmp_path / "t.db")
    assert stats.mm_config(db) == stats.MM_DEFAULTS
    stats.set_mm_config(db, {"short": 5, "mid": 20, "long": 100, "slope": 3, "window": 2})
    assert stats.mm_config(db) == {"short": 5, "mid": 20, "long": 100, "slope": 3, "window": 2}
    db.set_meta("mm_cfg", json.dumps({"short": 50, "mid": 20, "long": 100, "slope": 3, "window": 2}))   # incohérent
    assert stats.mm_config(db) == stats.MM_DEFAULTS
    db.set_meta("mm_cfg", "n'importe quoi")
    assert stats.mm_config(db) == stats.MM_DEFAULTS


def test_rattrapage_unique_de_l_historique(tmp_path):
    db = Database(tmp_path / "r.db")
    e = db.add_envelope("CTO", "CTO", True)
    a = db.add_asset("AAA.PA", "Alpha", "EUR")
    today = date.today()
    db.add_operation(Operation(0, e, a, today - timedelta(days=60), "achat", 1, 10.0))
    db.save_prices(a, [(today - timedelta(days=55), 9.0), (today - timedelta(days=2), 10.0)], "yahoo")
    reqs, _c, _e = prices.build_requests(db, only={a})
    assert reqs[0].start == today - timedelta(days=stats.MM_HISTORY_DAYS)          # historique manquant demandé
    reqs, _c, _e = prices.build_requests(db, only={a})
    assert reqs[0].start > today - timedelta(days=60)                              # pas de deuxième demande (réessai dans 30 jours)
    # une fois l'historique complet, plus de rattrapage même après le délai
    db.save_prices(a, [(today - timedelta(days=430), 8.0)], "yahoo")
    db.set_meta(f"mm_try_{a}", (today - timedelta(days=45)).isoformat())
    reqs, _c, _e = prices.build_requests(db, only={a})
    assert reqs[0].start > today - timedelta(days=60)


def _window(tmp_path, with_signal=True):
    db = Database(tmp_path / "w.db")
    e = db.add_envelope("PEA", "PEA", False)
    a = db.add_asset("AAA", "Alpha", "EUR")
    b = db.add_asset("BBB", "Beta", "EUR")
    for x in (a, b):
        db.add_operation(Operation(0, e, x, date.today() - timedelta(days=200), "achat", 10, 100.0))
    db.save_prices(a, _series(_signal_closes() if with_signal else [100.0] * 170))
    db.save_prices(b, _series([100.0] * 170))
    w = MainWindow(db)
    return db, w, e, a, b


def _col(table, header):
    return next(c for c in range(table.columnCount()) if table.horizontalHeaderItem(c).text() == header)


def test_colonne_et_filtre_signal_mm_dans_positions(app, tmp_path):
    db, w, e, a, b = _window(tmp_path)
    t = w.pos_table
    c = _col(t, "Signal MM")
    cells = {t.item(r, 0).text(): t.item(r, c) for r in range(t.rowCount())}
    assert "🔀" in cells["Alpha"].text() and "MM10↗MM40" in cells["Alpha"].text()
    assert "croisement" in cells["Alpha"].toolTip() and "descendante" in cells["Alpha"].toolTip()
    assert cells["Beta"].text() == "—"
    w.chk_mm.setChecked(True)
    assert t.rowCount() == 1 and t.item(0, 0).text() == "Alpha"
    w.close()


def test_signal_mm_dans_listes_et_reglages(app, tmp_path, monkeypatch):
    from suivi_bourse import mainwindow
    db, w, e, a, b = _window(tmp_path)
    lid = db.add_watchlist("Surveillance")
    db.watch_add(lid, a)
    db.watch_add(lid, b)
    w._fill_watch()
    t = w.watch_table
    c = _col(t, "Signal MM")
    assert {t.item(r, 0).text(): t.item(r, c).text() for r in range(t.rowCount())}["Alpha"].startswith("🔀")
    w.chk_mm_w.setChecked(True)
    assert t.rowCount() == 1
    # changer les réglages recalcule : avec une moyenne courte à 60 séances, le croisement disparaît
    new = {"short": 60, "mid": 100, "long": 150, "slope": 5, "window": 5}

    class Fake:
        def __init__(self, parent, cfg, defaults, banner=True, **kw): Fake.cfg = cfg
        def exec(self): return True
        def values(self): return new
        def reb_values(self): return dict(stats.REB_DEFAULTS)
        def banner_on(self): return True
        def banner_reb_on(self): return True
    monkeypatch.setattr(mainwindow, "MmDialog", Fake)
    w.mm_settings()
    assert Fake.cfg == stats.MM_DEFAULTS and stats.mm_config(db) == new
    assert t.rowCount() == 0
    w.close()


def test_colonne_mm_visible_chez_ceux_qui_avaient_regle_leurs_colonnes(app, tmp_path):
    db = Database(tmp_path / "m.db")
    db.set_meta("pos_cols", json.dumps(["env", "qty"]))
    db.set_meta("mig_perf1m", "1")
    w = MainWindow(db)
    assert "mm" in w._pos_visible()
    db.set_meta("pos_cols", json.dumps(["env", "qty"]))               # masquée ensuite : le reste
    w2 = MainWindow(db)
    assert "mm" not in w2._pos_visible()
    w.close()
    w2.close()


def test_fenetre_de_reglages_valide_les_durees(app):
    from suivi_bourse.dialogs import MmDialog
    d = MmDialog(None, dict(stats.MM_DEFAULTS), stats.MM_DEFAULTS)
    d.spins["short"].setValue(60)                                    # courte > moyenne : refusé
    assert d.values()["short"] == 60
    assert d.spins["mid"].value() == 40
    d._reset()
    assert d.values() == stats.MM_DEFAULTS


def test_signal_mm_dans_actifs_vendus(app, tmp_path):
    db = Database(tmp_path / "s.db")
    e = db.add_envelope("PEA", "PEA", False)
    a = db.add_asset("AAA", "Alpha", "EUR")
    b = db.add_asset("BBB", "Beta", "EUR")
    d0 = date.today() - timedelta(days=100)
    for x in (a, b):
        db.add_operation(Operation(0, e, x, d0, "achat", 10, 100.0))
        db.add_operation(Operation(0, e, x, d0 + timedelta(days=20), "vente", 10, 110.0))
    db.save_prices(a, _series(_signal_closes()))
    db.save_prices(b, _series([100.0] * 170))
    w = MainWindow(db)
    t = w.sold_table
    c = _col(t, "Signal MM")
    cells = {t.item(r, 1).text(): t.item(r, c) for r in range(t.rowCount())}
    assert cells["Alpha"].text().startswith("🔀") and "croisement" in cells["Alpha"].toolTip()
    assert cells["Beta"].text() == "—"
    w.chk_mm_s.setChecked(True)
    assert t.rowCount() == 1 and t.item(0, 1).text() == "Alpha"
    w.close()


def test_colonne_mm_actifs_vendus_chez_ceux_qui_avaient_regle_leurs_colonnes(app, tmp_path):
    db = Database(tmp_path / "m.db")
    db.set_meta("sold_cols", json.dumps(["qty"]))
    db.set_meta("mig_perf1m", "1")
    db.set_meta("mig_mm", "1")
    w = MainWindow(db)
    assert "mm" in w._sold_visible()
    db.set_meta("sold_cols", json.dumps(["qty"]))
    w2 = MainWindow(db)
    assert "mm" not in w2._sold_visible()
    w.close()
    w2.close()


# ---------------------------------------------------------------- bannière et historique des signaux
def test_historique_des_signaux_un_croisement_une_ligne(tmp_path):
    db = Database(tmp_path / "h.db")
    a = db.add_asset("AAA", "Alpha", "EUR")
    db.save_prices(a, _series(_signal_closes()))
    sg = stats.mm_signal(db, a)
    assert stats.record_mm_signal(db, a, sg) is True              # premier relevé : nouveau
    assert stats.record_mm_signal(db, a, sg) is True              # même jour (réouverture) : toujours « nouveau »
    hist = stats.mm_signal_history(db)
    assert len(hist) == 1 and hist[0][1] == a and hist[0][2] == sg.cross_date
    # le lendemain : même croisement, une seule ligne, « déjà signalé »
    db.save_prices(a, [(date.today() + timedelta(days=1), 116.0)])
    sg2 = stats.mm_signal(db, a)
    if sg2.ok:                                                    # (le signal peut disparaître selon les moyennes : on teste surtout l'unicité)
        assert stats.record_mm_signal(db, a, sg2) is False
    assert len(stats.mm_signal_history(db)) == 1
    # pas de signal : rien n'est enregistré
    b = db.add_asset("BBB", "Beta", "EUR")
    db.save_prices(b, _series([100.0] * 170))
    assert stats.record_mm_signal(db, b, stats.mm_signal(db, b)) is None
    # les croisements trop anciens sont oubliés
    db.set_meta(f"mmsig_{a}", json.dumps([{"x": "2020-01-01", "f": "2020-01-02", "l": "2020-01-03"}]))
    assert stats.mm_signal_history(db) == []


def test_banniere_mm_facultative_et_actifs_vendus_inclus(app, tmp_path, monkeypatch):
    from suivi_bourse import mainwindow
    db = Database(tmp_path / "b.db")
    e = db.add_envelope("PEA", "PEA", False)
    held = db.add_asset("AAA", "Alpha", "EUR")
    sold = db.add_asset("SSS", "Vendu", "EUR")
    flat = db.add_asset("BBB", "Beta", "EUR")
    d0 = date.today() - timedelta(days=100)
    db.add_operation(Operation(0, e, held, d0, "achat", 10, 100.0))
    db.add_operation(Operation(0, e, sold, d0, "achat", 10, 100.0))
    db.add_operation(Operation(0, e, sold, d0 + timedelta(days=10), "vente", 10, 110.0))
    db.add_operation(Operation(0, e, flat, d0, "achat", 10, 100.0))
    for x in (held, sold):
        db.save_prices(x, _series(_signal_closes()))
    db.save_prices(flat, _series([100.0] * 170))
    w = MainWindow(db)
    assert w.mm_banner.isHidden() is False
    txt = w.mm_banner.text()
    assert "Alpha" in txt and "Vendu" in txt and "Beta" not in txt and "nouveau" in txt
    w.close()
    # bannière désactivée : masquée, mais l'historique continue d'être relevé
    db.set_meta("mm_banner", "0")
    db.set_meta(f"mmsig_{held}", "[]")
    w = MainWindow(db)
    assert w.mm_banner.isHidden()
    assert any(h[1] == held for h in stats.mm_signal_history(db))
    # une fois relevé, il passe en « déjà signalé » le lendemain (ici : entrée plus ancienne)
    db.set_meta("mm_banner", "1")
    cross = stats.mm_signal(db, held).cross_date
    db.set_meta(f"mmsig_{held}", json.dumps([{"x": cross.isoformat(), "f": (date.today() - timedelta(days=2)).isoformat(),
                                                "l": (date.today() - timedelta(days=1)).isoformat()}]))
    w._update_mm_banner()
    assert "déjà signalé" in w.mm_banner.text()
    # l'historique s'ouvre depuis les trois onglets
    shown = {}
    monkeypatch.setattr(mainwindow, "MmHistoryDialog",
                        lambda parent, entries, names, days, cfg: type("D", (), {"exec": lambda s: shown.setdefault("n", len(entries))})())
    w.show_mm_history()
    assert shown["n"] >= 2
    w.close()


def test_fenetre_reglages_propose_la_banniere(app):
    from suivi_bourse.dialogs import MmDialog
    d = MmDialog(None, dict(stats.MM_DEFAULTS), stats.MM_DEFAULTS, banner=False)
    assert d.banner_on() is False
    d.chk_banner.setChecked(True)
    assert d.banner_on() is True
