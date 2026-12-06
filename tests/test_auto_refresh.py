import os
from datetime import date, datetime, timedelta, timezone

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from suivi_bourse import prices
from suivi_bourse.db import Database, Operation
from suivi_bourse.mainwindow import MainWindow


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _win(tmp_path, minutes="60"):
    db = Database(tmp_path / "t.db")
    e = db.add_envelope("CTO", "CTO", False)
    a = db.add_asset("AIR.PA", "Airbus", "EUR")
    db.add_operation(Operation(0, e, a, date(2026, 10, 1), "achat", 1, 100.0))
    db.set_meta("auto_refresh_min", minutes)
    w = MainWindow(db)
    calls = []
    w._start_refresh = lambda auto=False: calls.append(auto)    # on ne télécharge rien
    w._last_refresh_at = datetime(2026, 11, 4, 8, 0, tzinfo=timezone.utc)
    return w, calls


def _at(w, y, m, d, h, mi=0):
    w._now = lambda: datetime(y, m, d, h, mi, tzinfo=timezone.utc)


def test_declenche_apres_l_intervalle(app, tmp_path):
    w, calls = _win(tmp_path)
    _at(w, 2026, 11, 4, 8, 30)           # mercredi, 30 min après : trop tôt
    w._auto_tick()
    assert calls == []
    _at(w, 2026, 11, 4, 9, 1)            # 61 min après
    w._auto_tick()
    assert calls == [True]


def test_desactive_week_end_et_nuit(app, tmp_path):
    w, calls = _win(tmp_path, "0")
    _at(w, 2026, 11, 4, 12)
    w._auto_tick()
    assert calls == []                    # désactivée
    w.db.set_meta("auto_refresh_min", "30")
    _at(w, 2026, 11, 7, 12)               # samedi
    w._auto_tick()
    _at(w, 2026, 11, 4, 23)               # mercredi, 23h UTC : hors horaires
    w._auto_tick()
    assert calls == []


def test_pause_si_yahoo_refuse(app, tmp_path):
    w, calls = _win(tmp_path)
    _at(w, 2026, 11, 4, 12)
    w._pause_until = w._now() + timedelta(hours=1)
    w._auto_tick()
    assert calls == []
    _at(w, 2026, 11, 4, 13, 1)           # pause terminée
    w._auto_tick()
    assert calls == [True]


def test_arret_sur_limite_yahoo(tmp_path):
    db = Database(tmp_path / "t.db")
    e = db.add_envelope("CTO", "CTO", False)
    ids = [db.add_asset(f"T{i}.PA", f"A{i}", "EUR") for i in range(5)]
    for a in ids:
        db.add_operation(Operation(0, e, a, date(2026, 10, 1), "achat", 1, 100.0))
    appelés = []

    def prov(symbol, start):
        appelés.append(symbol)
        if len(appelés) == 2:
            raise RuntimeError("429 Too Many Requests")
        return "EUR", [(date(2026, 11, 3), 100.0)]

    reqs, cur, earliest = prices.build_requests(db)
    res, _ = prices.fetch_all(reqs, cur, earliest, prov)
    assert len(appelés) == 2 and prices.rate_limited(res)     # on n'insiste pas après le refus
    assert not prices.is_rate_limited("Aucun cours pour le ticker 14290")
