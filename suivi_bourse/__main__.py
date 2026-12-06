import os
import sys

from PySide6.QtCore import QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from . import APP_NAME, theme
from .db import Database
from .mainwindow import MainWindow


def resource(rel: str) -> str:
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, rel)


def selftest() -> int:
    """Vérifie que l'application (et ses dépendances) démarre : utilisé par la CI sur l'exécutable.

    Si la variable SELFTEST_LOG est définie, chaque étape y est notée (et la pile des threads y est écrite en cas de blocage
    de plus de 90 s), pour comprendre où ça coince. L'exécutable est quitté de force à la fin : un thread de fond d'une
    bibliothèque ne doit jamais empêcher l'autotest de se terminer.
    """
    import faulthandler
    import tempfile
    import time
    log = None
    path = os.environ.get("SELFTEST_LOG")
    if path:
        log = open(path, "a", encoding="utf-8", buffering=1)
        faulthandler.dump_traceback_later(90, file=log, exit=False)
    t0 = time.time()

    def note(msg: str) -> None:
        if log:
            log.write(f"[{time.time() - t0:6.1f}s] {msg}\n")

    note("début")
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    os.environ["SUIVI_BOURSE_DIR"] = tempfile.mkdtemp()
    import curl_cffi  # noqa: F401
    note("curl_cffi importé")
    import yfinance  # noqa: F401
    note("yfinance importé")
    app = QApplication(sys.argv)
    note("QApplication créée")
    db = Database()
    note("base ouverte")
    theme.apply(app, "sombre")
    note("thème appliqué")
    win = MainWindow(db)
    note("fenêtre créée")
    win.show()
    app.processEvents()
    note("fenêtre affichée : OK")
    if log:
        faulthandler.cancel_dump_traceback_later()
        log.close()
    from .fastexit import hard_exit
    hard_exit(0)     # sortie immédiate : ni threads de bibliothèques, ni déchargement final des DLL Qt


def main() -> int:
    if "--selftest" in sys.argv:
        return selftest()
    app = QApplication(sys.argv)
    app.setWindowIcon(QIcon(resource("assets/icon.png")))
    app.setApplicationName(APP_NAME)
    db = Database()
    theme.apply(app, db.get_meta("theme", "clair"))
    win = MainWindow(db)
    win.show()
    # actualisation silencieuse au démarrage (une fois par jour)
    from datetime import date
    if win.db.get_meta("last_refresh") != date.today().isoformat():
        QTimer.singleShot(800, win.refresh_prices)
    QTimer.singleShot(3000, win.check_updates)
    QTimer.singleShot(5000, win.refresh_benchmarks)       # benchmark de comparaison (si configuré)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
