"""Vérification des mises à jour : lit la dernière release publique sur GitHub.

Aucune donnée personnelle n'est envoyée : une simple requête de lecture sur l'API publique.
"""
from __future__ import annotations

import json
import re
import urllib.request
from typing import Optional

from PySide6.QtCore import QThread, Signal

REPO = "growlercox/suivi-bourse-telechargement"
API_URL = f"https://api.github.com/repos/{REPO}/releases/latest"
PAGE_URL = f"https://github.com/{REPO}/releases/latest"


def parse_version(text: str) -> Optional[tuple]:
    """'v0.1.2' -> (0, 1, 2) ; None si illisible."""
    m = re.match(r"^\s*v?(\d+(?:\.\d+)*)", text or "")
    if not m:
        return None
    return tuple(int(x) for x in m.group(1).split("."))


def is_newer(latest: str, current: str) -> bool:
    a, b = parse_version(latest), parse_version(current)
    if a is None or b is None:
        return False
    n = max(len(a), len(b))
    return a + (0,) * (n - len(a)) > b + (0,) * (n - len(b))


def _fetch_api(timeout: float) -> tuple[str, str]:
    req = urllib.request.Request(API_URL, headers={"Accept": "application/vnd.github+json",
                                                   "User-Agent": "SuiviBourse-update-check"})
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 (URL fixe https)
        data = json.load(r)
    return str(data.get("tag_name", "")), str(data.get("html_url") or PAGE_URL)


def _fetch_page(timeout: float) -> tuple[str, str]:
    """Plan B : la page « latest » redirige vers …/releases/tag/vX.Y.Z (pas de limite de l'API, autre serveur)."""
    req = urllib.request.Request(PAGE_URL, headers={"User-Agent": "SuiviBourse-update-check"})
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310
        final = r.geturl()
    m = re.search(r"/releases/tag/([^/?#]+)", final)
    if not m:
        raise RuntimeError("page de release introuvable")
    return m.group(1), final


def fetch_latest(timeout: float = 15.0) -> tuple[str, str]:
    """Retourne (tag, url de la page). Essaie l'API GitHub, puis la page web ; lève une exception détaillée si les deux échouent."""
    errors = []
    for label, fn in (('API GitHub', _fetch_api), ('page web', _fetch_page)):
        try:
            tag, url = fn(timeout)
            if tag:
                return tag, url
        except Exception as e:  # noqa: BLE001
            errors.append(f"{label} : {e}")
    raise RuntimeError(" ; ".join(errors) or "réponse vide")


class UpdateWorker(QThread):
    # (tag, url, erreur) ; tag vide si erreur
    done = Signal(str, str, str)

    def __init__(self, provider=fetch_latest):
        super().__init__()
        self.provider = provider

    def run(self) -> None:  # noqa: D102
        try:
            tag, url = self.provider()
            self.done.emit(tag, url, "")
        except Exception as e:  # noqa: BLE001
            self.done.emit("", "", str(e))
