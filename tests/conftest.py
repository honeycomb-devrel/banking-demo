"""Test setup. No test may reach the network, read the real .env or runs.log, or see real API keys."""
import socket

import pytest

from common import env, guards, runlog
from concierge import beats

KEYS = ("HONEYCOMB_API_KEY", "TRADING_HONEYCOMB_API_KEY", "SIM_HONEYCOMB_API_KEY", "OTEL_EXPORTER_OTLP_ENDPOINT")


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    def blocked(*a, **k):
        raise AssertionError("a test tried to use the network")
    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket, "getaddrinfo", blocked)
    for k in KEYS:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(env, "ENV_FILE", tmp_path / "no.env")
    monkeypatch.setattr(runlog, "RUNS_LOG", tmp_path / "runs.log")


@pytest.fixture(autouse=True)
def honeycomb_auth(monkeypatch):
    """Stands in for Honeycomb's answer to "which environment does this key belong to". A test key "ENV:secret" belongs to environment ENV
    (any capitalisation); any other key is unknown to Honeycomb and refused, as a bad key would be."""
    def env_name_of(key):
        if ":" not in key:
            raise SystemExit("Could not ask Honeycomb which environment the key belongs to (unknown test key).")
        return key.split(":", 1)[0].lower()
    monkeypatch.setattr(guards, "env_name_of", env_name_of)


@pytest.fixture(autouse=True)
def no_stories_left_behind():
    """A run sets the stories in force (beats.ACTIVE); no test may leave them to the next one."""
    beats.ACTIVE[:] = []
    yield
    beats.ACTIVE[:] = []
