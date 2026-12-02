"""Modifications de config.yaml depuis l'application (menu « Adresse d'Arena »), sans perdre les commentaires.

On ne réécrit que la ligne `host:` (et `port:` si demandé) de la section `arena:` ; tout le reste du fichier,
commentaires compris, est conservé tel quel. Adresses récentes : recent_hosts.json à côté de config.yaml.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

MAX_RECENT = 6
LOCAL = "127.0.0.1"


def parse_address(text: str) -> tuple[str, int | None]:
    """« 192.168.1.50 », « 192.168.1.50:8081 », « desktop-mf » -> (host, port ou None). ValueError si invalide."""
    t = text.strip()
    if not t:
        raise ValueError("adresse vide")
    if t.lower().startswith(("http://", "https://", "ws://")):
        t = t.split("://", 1)[1].split("/", 1)[0]
    port = None
    if t.count(":") == 1:                                   # host:port (IPv6 non géré ici)
        t, p = t.split(":")
        if not p.isdigit() or not 0 < int(p) < 65536:
            raise ValueError(f"port invalide : {p!r}")
        port = int(p)
    if not re.fullmatch(r"[A-Za-z0-9.\-_]+", t):
        raise ValueError(f"adresse invalide : {t!r}")
    return t, port


def set_arena_address(text: str, host: str, port: int | None = None) -> str:
    """Contenu de config.yaml -> même contenu avec arena.host (et arena.port) remplacés."""
    lines = text.splitlines(keepends=True)
    start = next((i for i, l in enumerate(lines) if re.match(r"^arena:\s*(#.*)?$", l.rstrip("\r\n"))), None)
    if start is None:                                       # pas de section arena : on l'ajoute en tête
        block = f"arena:\n  host: {host}\n" + (f"  port: {port}\n" if port else "")
        return block + ("\n" if text and not text.startswith("\n") else "") + text
    end = next((i for i in range(start + 1, len(lines))
                if lines[i].strip() and not lines[i].startswith((" ", "\t", "#"))), len(lines))

    def replace(key: str, value) -> None:
        nonlocal end
        rx = re.compile(rf"^(\s+){key}:\s*([^#\r\n]*?)(\s*#.*)?(\r?\n)?$")
        for i in range(start + 1, end):
            m = rx.match(lines[i])
            if m and len(m.group(1)) == _indent(lines, start, end):
                comment = m.group(3) or ""
                newline = m.group(4) or ""
                pad = max(1, len(f"{key}: {m.group(2)}") - len(f"{key}: {value}")) if comment else 0
                lines[i] = f"{m.group(1)}{key}: {value}{' ' * pad}{comment}{newline}"
                return
        lines.insert(start + 1, f"{' ' * _indent(lines, start, end)}{key}: {value}\n")
        end += 1

    replace("host", host)
    if port is not None:
        replace("port", port)
    return "".join(lines)


def _indent(lines: list[str], start: int, end: int) -> int:
    """Indentation des clés directes de la section (2 par défaut)."""
    for i in range(start + 1, end):
        m = re.match(r"^(\s+)\S", lines[i])
        if m and not lines[i].lstrip().startswith("#"):
            return len(m.group(1))
    return 2


def write_arena_address(config_path: Path, host: str, port: int | None = None) -> None:
    text = config_path.read_text(encoding="utf-8") if config_path.exists() else ""
    config_path.write_text(set_arena_address(text, host, port), encoding="utf-8")


def recent_hosts(user_dir: Path) -> list[str]:
    try:
        data = json.loads((user_dir / "recent_hosts.json").read_text(encoding="utf-8"))
        return [h for h in data if isinstance(h, str)][:MAX_RECENT]
    except (OSError, ValueError):
        return []


def remember_host(user_dir: Path, address: str) -> list[str]:
    """Met `address` (« host » ou « host:port ») en tête des adresses récentes."""
    hosts = [address] + [h for h in recent_hosts(user_dir) if h != address]
    hosts = hosts[:MAX_RECENT]
    (user_dir / "recent_hosts.json").write_text(json.dumps(hosts, indent=1), encoding="utf-8")
    return hosts
