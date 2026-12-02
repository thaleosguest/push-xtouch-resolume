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

3. Actions (v2) : ``ecouter_actions(id, {nom: (libellé, fonction)}, rapporteur)`` crée un événement par action
   (``Local\\superhub-<id>-act-<nom>``) ; le hub affiche les libellés (envoyés avec l'état) et signale l'événement.
4. Sans icône : ``lance_par_hub()`` est vrai quand le hub a lancé le module ; le module n'affiche alors pas sa propre
   icône près de l'horloge (une seule icône : celle du hub).

Message (JSON, une trame UDP) : {"v": 2, "id", "pid", "niveau", "texte", "details": [[l, v], …],
"actions": [[nom, libellé], …]}.
"""
import ctypes
import json
import os
import socket
import sys
import threading

VERSION_CONTRAT = 2
ENV_ADRESSE = "SUPERHUB_ETAT"          # « 127.0.0.1:9330 », posé par le hub dans l'environnement du module


def lance_par_hub():
    return bool(os.environ.get(ENV_ADRESSE))


def nom_evenement(mid):
    return "Local\\superhub-%s-quit" % mid


def nom_action(mid, nom):
    return "Local\\superhub-%s-act-%s" % (mid, nom)


def ecouter_actions(mid, actions, rapporteur=None):
    """``actions`` = {nom: (libellé, fonction)} : un fil par action attend son événement (remis à zéro à chaque
    fois) et appelle la fonction. Les libellés partent avec l'état (``rapporteur``)."""
    if rapporteur is not None:
        rapporteur.actions = [[n, l] for n, (l, _f) in actions.items()]
    if sys.platform != "win32":
        return False
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateEventW.restype = ctypes.c_void_p
    k32.CreateEventW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_bool, ctypes.c_wchar_p]
    k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    for nom, (_l, fonction) in actions.items():
        h = k32.CreateEventW(None, False, False, nom_action(mid, nom))      # auto-reset : un appel par signal
        if not h:
            continue

        def attendre(h=h, fonction=fonction):
            while k32.WaitForSingleObject(h, 0xFFFFFFFF) == 0:
                try:
                    fonction()
                except Exception:                          # noqa: BLE001 — une action ratée ne tue pas le module
                    pass
        threading.Thread(target=attendre, daemon=True, name="superhub-action-" + nom).start()
    return True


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
        self.actions = []                  # [[nom, libellé]] : boutons proposés par le hub (ecouter_actions)

    @property
    def actif(self):
        return self.cible is not None

    def envoyer(self, niveau, texte, details=()):
        if not self.sock:
            return False
        msg = {"v": VERSION_CONTRAT, "id": self.mid, "pid": os.getpid(), "niveau": niveau, "texte": texte,
               "details": [[str(l), str(v)] for l, v in details], "actions": list(self.actions)}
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
