"""Clé de licence personnelle (format SB-XXXX-XXXX-XXXX). Contrôle de format uniquement."""
from __future__ import annotations

import re

# Bêta : pas de clé de licence. Passer à True pour réactiver le menu « Ma clé de licence… ».
ENABLED = False

KEY_RE = re.compile(r"^SB-[A-HJ-NP-Z2-9]{4}-[A-HJ-NP-Z2-9]{4}-[A-HJ-NP-Z2-9]{4}$")


def normalize(text: str) -> str:
    return re.sub(r"\s+", "", text or "").upper()


def is_valid_format(text: str) -> bool:
    return bool(KEY_RE.match(normalize(text)))
