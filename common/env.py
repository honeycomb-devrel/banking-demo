"""Settings from the environment and the repo's .env file."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = ROOT / ".env"
DEFAULT_ENDPOINT = "https://api.honeycomb.io"


def load_env(path=None):
    """Put KEY=VALUE lines of .env into os.environ. A variable that is already set and not empty wins; an empty one counts as not set
    (the orb creates empty variables for secrets that are not set). A missing file is fine."""
    path = Path(path or ENV_FILE)
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            if not os.environ.get(k):
                os.environ[k] = v.strip("\"'")


def api_base():
    return (os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT") or DEFAULT_ENDPOINT).rstrip("/")


def otlp_url(signal):
    """OTLP/HTTP URL for 'traces' or 'logs'."""
    return f"{api_base()}/v1/{signal}"


def require_key(name):
    """Ingest key from the environment. Exits with a message that names the variable, never its value."""
    key = os.environ.get(name)
    if not key:
        raise SystemExit(f"Add {name} to .env (or the environment).")
    return key
