import pytest

from pxr.config import Config
from pxr.settings_edit import parse_address, recent_hosts, remember_host, set_arena_address
import yaml
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_parse_address():
    assert parse_address(" 192.168.1.50 ") == ("192.168.1.50", None)
    assert parse_address("desktop-mf:8081") == ("desktop-mf", 8081)
    assert parse_address("http://100.103.1.2:8080/api/v1") == ("100.103.1.2", 8080)
    for bad in ("", "a b", "host:99999", "host:abc"):
        with pytest.raises(ValueError):
            parse_address(bad)


def test_set_host_keeps_comments_and_other_sections():
    src = (ROOT / "config.yaml").read_text(encoding="utf-8")
    out = set_arena_address(src, "100.103.19.32")
    cfg = Config.model_validate(yaml.safe_load(out))
    assert cfg.arena.host == "100.103.19.32" and cfg.arena.port == 8080
    assert cfg.push2.midi.input == Config.model_validate(yaml.safe_load(src)).push2.midi.input
    changed = [(a, b) for a, b in zip(src.splitlines(), out.splitlines()) if a != b]
    assert len(changed) == 1 and "# machine d'Arena" in changed[0][1]          # une ligne, commentaire gardé
    assert len(src.splitlines()) == len(out.splitlines())


def test_set_host_and_port_and_missing_lines():
    out = set_arena_address("arena:\n  host: 127.0.0.1\nlog_level: INFO\n", "10.0.0.2", 8081)
    cfg = yaml.safe_load(out)
    assert cfg == {"arena": {"host": "10.0.0.2", "port": 8081}, "log_level": "INFO"}
    out = set_arena_address("refresh_hz: 40\n", "10.0.0.3")                  # pas de section arena
    assert yaml.safe_load(out) == {"arena": {"host": "10.0.0.3"}, "refresh_hz": 40}
    out = set_arena_address("arena:\r\n  port: 8080\r\npush2: {}\r\n", "pc")   # fins de ligne Windows, pas de host
    assert yaml.safe_load(out)["arena"] == {"host": "pc", "port": 8080}


def test_recent_hosts(tmp_path):
    assert recent_hosts(tmp_path) == []
    for h in ("127.0.0.1", "100.103.19.32", "10.0.0.2", "100.103.19.32"):
        remember_host(tmp_path, h)
    assert recent_hosts(tmp_path) == ["100.103.19.32", "10.0.0.2", "127.0.0.1"]
    for k in range(10):
        remember_host(tmp_path, f"10.0.0.{k + 10}")
    assert len(recent_hosts(tmp_path)) == 6
