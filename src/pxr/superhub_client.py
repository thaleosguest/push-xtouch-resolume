"""Contrat « mode hub » de SuperHub for Live Show, côté module — un seul fichier, bibliothèque standard seulement.

À COPIER tel quel dans chaque module (super bridge, XTouch-LV1, Gain Recall, pxr) ; la référence est dans le dépôt
superhub (`superhub_client.py`). Ne rien y mettre de propre à un module.

1. Arrêt propre : ``ecouter_arret(id, fonction)`` crée l'événement Windows ``Local\\superhub-<id>-quit`` et appelle
   ``fonction()`` (depuis un fil à part) quand le hub le signale. Le module s'arrête alors comme par son « Quit ».
2. État : ``Rapporteur(id).demarrer(fonction_etat)`` envoie chaque seconde au hub, en UDP local, le résultat de
   ``fonction_etat()`` = ``(niveau, texte, details)`` :
   - niveau : "vert" (tout va bien), "orange" (il manque quelque chose), "rouge" (ne marche pas) ;
   - texte : une ligne courte, en anglais (écrans de Joseph) ;
   - details : liste de ``(libellé, valeur)``, affichée sous le module.
   Rien n'est envoyé si le module n'a pas été lancé par le hub (variable ``SUPERHUB_ETAT`` absente).

Message (JSON, une trame UDP) : {"v": 1, "id", "pid", "niveau", "texte", "details": [[l, v], …]}.
"""
import ctypes
import json
import os
import socket
import sys
import threading

VERSION_CONTRAT = 1
ENV_ADRESSE = "SUPERHUB_ETAT"          # « 127.0.0.1:9330 », posé par le hub dans l'environnement du module


def nom_evenement(mid):
    return "Local\\superhub-%s-quit" % mid


def ecouter_arret(mid, fonction, nom=None):
    """Fil qui attend l'ordre d'arrêt du hub. Renvoie False hors Windows ou si l'événement n'a pu être créé."""
    if sys.platform != "win32":
        return False
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateEventW.restype = ctypes.c_void_p
    k32.CreateEventW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_bool, ctypes.c_wchar_p]
    k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    h = k32.CreateEventW(None, True, False, nom or nom_evenement(mid))
    if not h:
        return False

    def attendre():
        if k32.WaitForSingleObject(h, 0xFFFFFFFF) == 0:
            fonction()
    threading.Thread(target=attendre, daemon=True, name="superhub-arret").start()
    return True


class Rapporteur:
    def __init__(self, mid, adresse=None):
        self.mid = mid
        a = adresse if adresse is not None else os.environ.get(ENV_ADRESSE, "")
        self.cible = None
        if a and ":" in a:
            host, port = a.rsplit(":", 1)
            try:
                self.cible = (host, int(port))
            except ValueError:
                self.cible = None
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM) if self.cible else None
        self._stop = threading.Event()

    @property
    def actif(self):
        return self.cible is not None

    def envoyer(self, niveau, texte, details=()):
        if not self.sock:
            return False
        msg = {"v": VERSION_CONTRAT, "id": self.mid, "pid": os.getpid(), "niveau": niveau, "texte": texte,
               "details": [[str(l), str(v)] for l, v in details]}
        try:
            self.sock.sendto(json.dumps(msg, ensure_ascii=False).encode("utf-8")[:8000], self.cible)
            return True
        except OSError:
            return False

    def demarrer(self, fonction_etat, periode=1.0):
        """Fil qui envoie ``fonction_etat()`` toutes les ``periode`` s. Sans hub : ne fait rien."""
        if not self.actif:
            return self

        def boucle():
            while not self._stop.is_set():
                try:
                    niveau, texte, details = fonction_etat()
                except Exception as e:                     # noqa: BLE001 — l'état ne doit jamais tuer le module
                    niveau, texte, details = "rouge", "status error: %r" % e, ()
                self.envoyer(niveau, texte, details)
                self._stop.wait(periode)
        threading.Thread(target=boucle, daemon=True, name="superhub-etat").start()
        return self

    def arreter(self, texte="stopping"):
        self._stop.set()
        self.envoyer("orange", texte)
