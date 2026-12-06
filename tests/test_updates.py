import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from suivi_bourse import updates


def test_parse_and_compare():
    assert updates.parse_version("v0.1.2") == (0, 1, 2)
    assert updates.parse_version("n'importe quoi") is None
    assert updates.is_newer("v0.1.3", "0.1.2")
    assert updates.is_newer("v0.2", "0.1.9")
    assert updates.is_newer("v1.0.0", "0.9.9")
    assert not updates.is_newer("v0.1.2", "0.1.2")
    assert not updates.is_newer("v0.1.1", "0.1.2")
    assert not updates.is_newer("", "0.1.2")


def test_worker_error_is_silent(qtbot=None):
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    got = []

    def boom():
        raise OSError("hors ligne")
    w = updates.UpdateWorker(boom)
    w.done.connect(lambda t, u, e: got.append((t, u, e)))
    w.start()
    w.wait(3000)
    app.processEvents()
    assert got and got[0][0] == "" and "hors ligne" in got[0][2]
