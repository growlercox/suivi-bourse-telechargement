"""Sortie immédiate du processus, sans le nettoyage final de Python et des DLL Qt.

Sur Windows, la fermeture normale d'un processus qui a créé des fenêtres Qt peut provoquer un « access violation »
pendant le déchargement des bibliothèques, même quand tout s'est bien passé. Pour les contrôles automatiques (tests et
autotest de l'exécutable), on termine donc le processus directement avec le bon code de sortie.
"""
import os
import sys


def hard_exit(code: int) -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream:
                stream.flush()
        except Exception:  # noqa: BLE001
            pass
    if sys.platform == "win32":
        import ctypes
        k32 = ctypes.windll.kernel32
        k32.GetCurrentProcess.restype = ctypes.c_void_p
        k32.TerminateProcess.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        k32.TerminateProcess(k32.GetCurrentProcess(), int(code) & 0xFFFFFFFF)
    os._exit(int(code))
