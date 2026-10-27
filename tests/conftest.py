"""Test setup. No test may reach the network, read the real .env or runs.log, or see real API keys."""
import socket

import pytest

from common import env, runlog

KEYS = ("HONEYCOMB_API_KEY", "TRADING_HONEYCOMB_API_KEY", "SIM_HONEYCOMB_API_KEY", "OTEL_EXPORTER_OTLP_ENDPOINT",
        "HONEYCOMB_ENV_NAME", "TRADING_HONEYCOMB_ENV_NAME", "SIM_HONEYCOMB_ENV_NAME")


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
