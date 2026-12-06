"""Réglages communs des tests.

Les tests créent de vraies fenêtres Qt et des threads de fond. Sur certaines machines (notamment le serveur Windows
de GitHub), la destruction de ces objets à la toute fin de l'interpréteur Python peut faire planter le processus
APRÈS que tous les tests ont réussi (code de sortie 1 alors que « 80 passed »). Une fois le rapport affiché, on quitte donc
immédiatement avec le bon code de sortie, en terminant le processus directement (sans le déchargement final des DLL Qt).
"""
from suivi_bourse.fastexit import hard_exit
from suivi_bourse.mainwindow import MainWindow

MainWindow.INDEX_AUTOSTART = False        # pas de requêtes réseau au démarrage des fenêtres de test

_status = {"code": 0}


def pytest_sessionfinish(session, exitstatus):
    _status["code"] = int(exitstatus)


def pytest_unconfigure(config):          # appelé tout à la fin, après l'affichage du résumé
    hard_exit(_status["code"])
