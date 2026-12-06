"""Test de fumée de l'interface (hors écran) + captures. Lancer : python tests/smoke_ui.py <dossier_sortie>"""
import os
import sys
import tempfile
from datetime import date, timedelta

os.environ["QT_QPA_PLATFORM"] = "offscreen"
tmp = tempfile.mkdtemp()
os.environ["SUIVI_BOURSE_DIR"] = tmp
out = sys.argv[1] if len(sys.argv) > 1 else tmp

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from PySide6.QtWidgets import QApplication  # noqa: E402

from suivi_bourse import prices  # noqa: E402
from suivi_bourse import theme  # noqa: E402
from suivi_bourse.db import Database, Operation  # noqa: E402
from suivi_bourse.mainwindow import MainWindow  # noqa: E402

app = QApplication([])

theme.apply(app, sys.argv[2] if len(sys.argv) > 2 else "clair")
db = Database()
today = date.today()
pea = db.add_envelope("PEA Boursorama", "PEA", False)
cto = db.add_envelope("CTO Trade Republic", "CTO", False)
av = db.add_envelope("AV Linxea", "Assurance-vie", True)
a1 = db.add_asset("CW8.PA", "Amundi MSCI World", "EUR")
a2 = db.add_asset("AIR.PA", "Airbus", "EUR")
a3 = db.add_asset("AAPL", "Apple", "USD")
a4 = db.add_asset("", "Fonds euros Suravenir", "EUR")
d0 = today - timedelta(days=700)
for env, aid, q, p, dd in [(pea, a1, 20, 420.0, 700), (pea, a2, 15, 130.0, 500), (cto, a3, 10, 170.0, 400), (cto, a1, 5, 450.0, 200)]:
    fx = 0.92 if aid == a3 else 1.0
    db.add_operation(Operation(0, env, aid, today - timedelta(days=dd), "achat", q, p, fx, 1.0))
db.add_operation(Operation(0, pea, a2, today - timedelta(days=100), "vente", 5, 160.0, 1.0, 1.0))
db.add_operation(Operation(0, pea, a2, today - timedelta(days=60), "dividende", 0, 0, 1.0, 0, 18.5))
db.add_operation(Operation(0, av, None, today - timedelta(days=650), "versement", 0, 0, 1.0, 0, 8000))
db.add_operation(Operation(0, av, a4, today - timedelta(days=649), "achat", 8000, 1.0, 1.0, 0))
db.save_prices(a4, [(today - timedelta(days=649), 1.0), (today - timedelta(days=200), 1.02), (today, 1.035)], "manuel")


def fake(symbol, start):
    import math
    n = (today - start).days
    base = {"CW8.PA": 400, "AIR.PA": 125, "AAPL": 160, "EURUSD=X": 1.08}[symbol]
    rows = []
    for i in range(n + 1):
        d = start + timedelta(days=i)
        if d.weekday() < 5:
            drift = 1 + 0.0004 * i + 0.04 * math.sin(i / 25.0)
            rows.append((d, base * (drift if symbol != "EURUSD=X" else 1 + 0.02 * math.sin(i / 90))))
    return ("USD" if symbol == "AAPL" else "EUR"), rows


win = MainWindow(db)
win.provider = fake
win.resize(1240, 800)
win.show()
msgs = prices.refresh(db, fake)
assert not msgs, msgs
win.reload()
app.processEvents()
win.grab().save(os.path.join(out, "global.png"))
win.tabs.setCurrentIndex(1)
app.processEvents()
win.grab().save(os.path.join(out, "global_enveloppes.png"))
win.side_list.setCurrentRow(1)
win.tabs.setCurrentIndex(2)
app.processEvents()
win.grab().save(os.path.join(out, "enveloppe_positions.png"))
win.tabs.setCurrentIndex(3)
app.processEvents()
win.grab().save(os.path.join(out, "enveloppe_operations.png"))
win.tabs.setCurrentIndex(0)
win.chart._hover = len(win.chart._series[0]["points"]) // 2
win.chart.update()
app.processEvents()
win.grab().save(os.path.join(out, "enveloppe_evolution.png"))
s = win.summary
print("OK valeur=%.0f investi=%.0f irr=%s" % (s.value, s.net_invested, s.irr))
win.side_list.setCurrentRow(2)
win.tabs.setCurrentIndex(2)
app.processEvents()
win.grab().save(os.path.join(out, "cto_positions.png"))

# ---- répartition et benchmark (v0.1.8)
win.side_list.setCurrentRow(0)
db.set_classification(a1, {"classe": {"Actions": 100}, "zone": {"Monde": 100}, "secteur": {"Diversifié": 100}})
db.set_classification(a2, {"classe": {"Actions": 100}, "zone": {"Europe": 100}, "secteur": {"Industrie": 100}})
db.set_classification(a3, {"classe": {"Actions": 100}, "zone": {"États-Unis": 100}, "secteur": {"Technologie": 100}})
db.set_classification(a4, {"classe": {"Fonds en euros": 100}})
win.reload()
win.tabs.setCurrentIndex(4)
app.processEvents()
win.grab().save(os.path.join(out, "repartition.png"))
win.bench_provider = fake_bench = lambda sym, start: ("EUR", [(start + timedelta(days=i), 100.0 * (1 + 0.0003 * i)) for i in range((today - start).days + 1)])
win.tabs.setCurrentIndex(5)
win.bench_combo.setEditText("CW8.PA")
win.apply_benchmark()
win.bench_worker.wait(5000)
app.processEvents()
win.resize(1240, 900)
app.processEvents()
win.grab().save(os.path.join(out, "benchmark.png"))
from suivi_bourse.dialogs import ClassifyDialog
dlg = ClassifyDialog(win, db.asset(a1), {"classe": {"Actions": 60, "Obligations": 40}, "zone": {"Monde": 100}})
dlg.show()
app.processEvents()
dlg.grab().save(os.path.join(out, "classer.png"))
