"""État envoyé à SuperHub (contrat « mode hub ») : niveaux et textes selon Arena et les contrôleurs."""
import json
import socket

from pxr.app import Status
from pxr.superhub_client import Rapporteur
from pxr.tray import hub_state


class FakeGateway:
    def __init__(self, status, alive=True, error=None):
        self.status, self.alive, self.error = status, alive, error


def test_arena_offline_rouge():
    niveau, texte, details = hub_state(FakeGateway(Status(arena=False, arena_where="100.65.72.91:8080",
                                                          arena_error="refused", push_midi=True, push_display=True)))
    assert niveau == "rouge" and texte == "Arena offline"
    assert details[0] == ("Arena", "OFFLINE 100.65.72.91:8080 — refused")


def test_tout_connecte_vert():
    s = Status(arena=True, composition="pavjs_SyncTest", push_midi=True, push_display=True)
    niveau, texte, details = hub_state(FakeGateway(s))
    assert niveau == "vert" and texte == "Arena connected — pavjs_SyncTest"
    assert ("Push 2", "connected, display OK") in details


def test_push_absent_orange():
    s = Status(arena=True, push_midi=False, push_display=True)
    assert hub_state(FakeGateway(s))[0] == "orange"


def test_passerelle_en_erreur_rouge():
    niveau, texte, details = hub_state(FakeGateway(Status(arena=True), alive=False, error="OSError: x"))
    assert niveau == "rouge" and "error" in texte and details[0] == ("Arena", "error (see pxr log)")


def test_x_touch_desactivee_absente_des_details():
    s = Status(arena=True, push_midi=True, push_display=True, mcu={})
    assert [l for l, _ in hub_state(FakeGateway(s))[2]] == ["Arena", "Push 2"]


def test_envoi_au_hub():
    r = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    r.bind(("127.0.0.1", 0))
    r.settimeout(2)
    rp = Rapporteur("pxr", adresse="127.0.0.1:%d" % r.getsockname()[1])
    assert rp.envoyer(*hub_state(FakeGateway(Status(arena=True, push_midi=True, push_display=True))))
    msg = json.loads(r.recv(65535))
    assert msg["id"] == "pxr" and msg["niveau"] == "vert" and msg["details"][0][0] == "Arena"


def test_sans_hub_rien():
    assert not Rapporteur("pxr", adresse="").actif
