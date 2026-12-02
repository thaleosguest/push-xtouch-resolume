"""Application installée : la passerelle tourne en arrière-plan, une icône près de l'horloge montre son état.

Pastille verte = Arena et tous les contrôleurs connectés ; orange = il en manque ; rouge = Arena injoignable.
Réglages : %APPDATA%\\push-xtouch-resolume\\config.yaml et mapping.yaml (« Redémarrer » les relit).
Journal : %APPDATA%\\push-xtouch-resolume\\logs\\pxr.log
"""
from __future__ import annotations

import asyncio
import ctypes
import logging
import logging.handlers
import os
import sys
import threading
import time

from . import __version__
from .app import Status, run
from .config import Config, Mapping, load_config, load_mapping
from .icon import make_icon
from .paths import APP_ID, APP_NAME, ensure_user_config, log_dir, user_dir
from .settings_edit import LOCAL, parse_address, recent_hosts, remember_host, write_arena_address
from .superhub_client import Rapporteur, lance_par_hub

log = logging.getLogger("pxr.tray")
_mutex = None


def single_instance() -> bool:
    """Une seule passerelle à la fois : deux instances se disputeraient les ports MIDI."""
    global _mutex
    if sys.platform != "win32":
        return True
    _mutex = ctypes.windll.kernel32.CreateMutexW(None, False, f"Local\\{APP_ID}")
    return ctypes.windll.kernel32.GetLastError() != 183   # ERROR_ALREADY_EXISTS


QUIT_EVENT = f"Local\\{APP_ID}-quit"   # signalé par l'installateur pour un arrêt propre (LED éteintes, palette remise)


def wait_quit_signal(on_quit) -> None:
    """Thread : attend l'événement Windows QUIT_EVENT puis appelle on_quit()."""
    if sys.platform != "win32":
        return
    k32 = ctypes.windll.kernel32
    k32.CreateEventW.restype = ctypes.c_void_p
    k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    h = k32.CreateEventW(None, True, False, QUIT_EVENT)
    if not h:
        return

    def loop() -> None:
        if k32.WaitForSingleObject(h, 0xFFFFFFFF) == 0:
            log.info("arrêt demandé par l'installateur")
            on_quit()

    threading.Thread(target=loop, name="quit-signal", daemon=True).start()


def message_box(text: str, error: bool = False) -> None:
    if sys.platform == "win32":
        ctypes.windll.user32.MessageBoxW(0, text, APP_NAME, (0x10 if error else 0x40) | 0x40000)   # premier plan
    else:
        print(text)


def ask_yes_no(text: str) -> bool:
    if sys.platform != "win32":
        return True
    return ctypes.windll.user32.MessageBoxW(0, text, APP_NAME, 0x4 | 0x20 | 0x40000) == 6   # Oui/Non -> IDYES


def ask_address(initial: str) -> str | None:
    """Petite fenêtre de saisie (tkinter), au premier plan. None si annulé."""
    import tkinter as tk
    from tkinter import simpledialog
    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    try:
        return simpledialog.askstring(
            APP_NAME, "Adresse de la machine d'Arena :\nIP, nom ou IP:port — 127.0.0.1 = Arena sur ce PC",
            initialvalue=initial, parent=root)
    finally:
        root.destroy()


def setup_logging(level: str) -> None:
    root = logging.getLogger()
    for h in list(root.handlers):
        root.removeHandler(h)
    h = logging.handlers.RotatingFileHandler(log_dir() / "pxr.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s"))
    root.addHandler(h)
    root.setLevel(level.upper())


def load_settings() -> tuple[Config, Mapping]:
    return load_config(user_dir() / "config.yaml"), load_mapping(user_dir() / "mapping.yaml")


class Gateway:
    """La passerelle (boucle asyncio) dans un thread, démarrable / arrêtable depuis le menu."""

    def __init__(self) -> None:
        self.status = Status()
        self.error: str | None = None
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stop: asyncio.Event | None = None

    def start(self, cfg: Config, mapping: Mapping) -> None:
        self.status, self.error = Status(), None
        ready = threading.Event()

        def target() -> None:
            async def main() -> None:
                self._loop, self._stop = asyncio.get_running_loop(), asyncio.Event()
                ready.set()
                await run(cfg, mapping, stop=self._stop, status=self.status)
            try:
                asyncio.run(main())
            except Exception as e:  # la passerelle s'est arrêtée sur une erreur : visible dans le menu
                log.exception("passerelle arrêtée sur une erreur")
                self.error = f"{type(e).__name__}: {e}"
            finally:
                ready.set()

        self._thread = threading.Thread(target=target, name="gateway", daemon=True)
        self._thread.start()
        ready.wait(5)

    def stop(self, timeout: float = 8.0) -> None:
        if self._thread and self._thread.is_alive() and self._loop and self._stop:
            self._loop.call_soon_threadsafe(self._stop.set)
            self._thread.join(timeout)

    @property
    def alive(self) -> bool:
        return bool(self._thread and self._thread.is_alive())


def overall(gw: Gateway) -> str:
    s = gw.status
    if not gw.alive or not s.arena:
        return "down"
    devices = [v for v in (s.push_midi, s.push_display, *s.mcu.values()) if v is not None]
    return "ok" if all(devices) else "partial"


def hub_state(gw: Gateway) -> tuple[str, str, list[tuple[str, str]]]:
    """État envoyé à SuperHub (contrat « mode hub », superhub_client.py) : niveau, texte, détails — en anglais,
    comme les écrans du hub. Rouge = Arena injoignable ou passerelle arrêtée ; orange = un contrôleur manque."""
    s = gw.status

    def yn(v: bool | None, on: str = "connected", off: str = "not connected") -> str:
        return "disabled" if v is None else (on if v else off)

    where = f" {s.arena_where}" if s.arena_where else ""
    if gw.error:
        arena = "error (see pxr log)"
    elif s.arena:
        arena = f"connected{where}" + (f" — {s.composition}" if s.composition else "")
    else:
        arena = f"OFFLINE{where}" + (f" — {s.arena_error}" if s.arena_error else "")
    details = [("Arena", arena)]
    if s.push_midi is not None:
        details.append(("Push 2", f"{yn(s.push_midi)}, display {yn(s.push_display, 'OK', 'absent')}"))
    details += [(name, yn(ok)) for name, ok in s.mcu.items()]
    state = overall(gw)
    if gw.error or state == "down":
        return "rouge", "Gateway stopped on an error" if gw.error else "Arena offline", details
    if state == "partial":
        return "orange", "Arena connected, a controller is missing", details
    return "vert", "Arena connected" + (f" — {s.composition}" if s.composition else ""), details


def _yn(v: bool | None, on: str = "connecté", off: str = "absent") -> str:
    return "désactivé" if v is None else (on if v else off)


def main() -> int:
    if not single_instance():
        message_box(f"{APP_NAME} est déjà lancé (icône près de l'horloge).")
        return 1
    ensure_user_config()
    try:
        cfg, mapping = load_settings()
    except Exception as e:
        message_box(f"Erreur dans les réglages ({user_dir()}):\n\n{e}", error=True)
        return 1
    setup_logging(cfg.log_level)
    log.info("%s %s — réglages %s", APP_NAME, __version__, user_dir())
    gw = Gateway()
    gw.start(cfg, mapping)
    hub = Rapporteur("pxr").demarrer(lambda: hub_state(gw))      # lancé par SuperHub : état envoyé chaque seconde
    if hub.actif:
        log.info("lancé par SuperHub : état envoyé à %s:%d", *hub.cible)
    if lance_par_hub():                     # une seule icône près de l'horloge : celle du hub (0.2.3)
        log.info("lancé par SuperHub : pas d'icône, arrêt par le hub")
        stop = threading.Event()
        wait_quit_signal(stop.set)
        try:
            while not stop.wait(1):
                pass
        except KeyboardInterrupt:
            pass
        hub.arreter()
        gw.stop()
        log.info("fin")
        return 0

    import pystray  # importé ici : le module n'est utile qu'à l'application installée
    icons = {k: make_icon(k) for k in ("ok", "partial", "down")}
    running = threading.Event()
    running.set()

    def line_arena(_item) -> str:
        if gw.error:
            return "Erreur : voir le journal"
        s = gw.status
        where = f" ({s.arena_where})" if s.arena_where else ""
        if s.arena:
            return f"Arena{where} : connectée — {s.composition}"
        return f"Arena{where} : OFFLINE" + (f" — {s.arena_error}" if s.arena_error else "")

    def diagnose(icon, _item) -> None:
        def work() -> None:
            from .diag import check
            try:
                c = load_settings()[0]
            except Exception as e:
                message_box(f"Réglages invalides :\n{e}", error=True)
                return
            ok, report = check(c.arena.host, c.arena.port)
            log.info("diagnostic :\n%s", report)
            message_box(report, error=not ok)
        threading.Thread(target=work, name="diagnostic", daemon=True).start()

    def line_push(_item) -> str:
        s = gw.status
        if s.push_midi is None:
            return "Push 2 : désactivé"
        return f"Push 2 : {_yn(s.push_midi)}, écran {_yn(s.push_display, 'OK', 'absent')}"

    def line_mcu(_item) -> str:
        s = gw.status
        return "  ·  ".join(f"{name} : {_yn(ok)}" for name, ok in s.mcu.items()) or "X-Touch : désactivée"

    def open_log(_icon, _item) -> None:
        os.startfile(log_dir() / "pxr.log")

    def open_settings(_icon, _item) -> None:
        os.startfile(user_dir())

    current = {"cfg": cfg}

    def restart(icon, _item) -> None:
        try:
            new_cfg, new_map = load_settings()
        except Exception as e:
            log.error("réglages invalides, redémarrage annulé : %s", e)
            icon.notify(f"Réglages invalides, rien n'a changé :\n{e}"[:250], APP_NAME)
            return
        setup_logging(new_cfg.log_level)
        log.info("redémarrage demandé")
        gw.stop()
        gw.start(new_cfg, new_map)
        current["cfg"] = new_cfg

    # ─── adresse d'Arena (sous-menu) ────────────────────────────────────
    def address_of(c: Config) -> str:
        return c.arena.host if c.arena.port == 8080 else f"{c.arena.host}:{c.arena.port}"

    def apply_address(icon, address: str) -> None:
        """Thread : vérifie l'adresse (diagnostic), l'enregistre dans config.yaml, redémarre la passerelle."""
        from .diag import check
        try:
            host, port = parse_address(address)
        except ValueError as e:
            message_box(f"Adresse invalide : {e}", error=True)
            return
        ok, report = check(host, port or current["cfg"].arena.port)
        if not ok and not ask_yes_no(f"Arena ne répond pas à {address}.\n\n{report}\n\n"
                                     "Enregistrer cette adresse quand même ? (la passerelle attendra Arena)"):
            return
        try:
            write_arena_address(user_dir() / "config.yaml", host, port)
            remember_host(user_dir(), address)
        except OSError as e:
            message_box(f"Impossible d'écrire les réglages :\n{e}", error=True)
            return
        log.info("adresse d'Arena changée : %s", address)
        restart(icon, None)
        icon.update_menu()

    def choose(address: str):
        def action(icon, _item) -> None:
            threading.Thread(target=apply_address, args=(icon, address), name="adresse", daemon=True).start()
        return action

    def is_current(address: str):
        def checked(_item) -> bool:
            return address == address_of(current["cfg"])
        return checked

    def other_address(icon, _item) -> None:
        def work() -> None:
            address = ask_address(address_of(current["cfg"]))
            if address:
                apply_address(icon, address)
        threading.Thread(target=work, name="adresse", daemon=True).start()

    def address_items():
        cur = address_of(current["cfg"])
        addresses = [cur] + [a for a in recent_hosts(user_dir()) if a != cur]
        if LOCAL not in addresses:
            addresses.append(LOCAL)
        items = [pystray.MenuItem("Ce PC (127.0.0.1)" if a == LOCAL else a, choose(a), checked=is_current(a),
                                  radio=True) for a in addresses]
        return items + [pystray.Menu.SEPARATOR, pystray.MenuItem("Autre adresse…", other_address)]

    def quit_(icon, _item) -> None:
        running.clear()
        hub.arreter()
        gw.stop()
        icon.stop()

    menu = pystray.Menu(
        pystray.MenuItem(f"{APP_NAME} {__version__}", None, enabled=False),
        pystray.MenuItem(line_arena, None, enabled=False),
        pystray.MenuItem(line_push, None, enabled=False),
        pystray.MenuItem(line_mcu, None, enabled=False),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Adresse d'Arena", pystray.Menu(address_items)),
        pystray.MenuItem("Diagnostic Arena", diagnose),
        pystray.MenuItem("Ouvrir le journal", open_log),
        pystray.MenuItem("Ouvrir les réglages", open_settings),
        pystray.MenuItem("Redémarrer (relit les réglages)", restart),
        pystray.MenuItem("Quitter", quit_),
    )
    icon = pystray.Icon(APP_ID, icons["down"], APP_NAME, menu)
    wait_quit_signal(lambda: quit_(icon, None))

    def watcher(ic) -> None:
        ic.visible = True
        last = None
        while running.is_set():
            state = overall(gw)
            snapshot = (state, line_arena(None), line_push(None), line_mcu(None))
            if snapshot != last:
                ic.icon = icons[state]
                ic.title = f"{APP_NAME} — {snapshot[1]}"[:127]
                ic.update_menu()
                last = snapshot
            time.sleep(1)

    icon.run(setup=watcher)
    log.info("fin")
    return 0


if __name__ == "__main__":
    sys.exit(main())
