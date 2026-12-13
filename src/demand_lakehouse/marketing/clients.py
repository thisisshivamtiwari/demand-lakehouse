"""One weekly report per client. The client always comes from the API key, never from anything else in a request.

The keys are demo values for the three made-up businesses (synthetic data, nothing secret); only their SHA-256 is
kept in the lookup. A client's exports and forwarded screenshots live in its own folder, data/marketing/<client>/.
"""

import hashlib
import json
from pathlib import Path

from . import report, screenshots, synth

CLIENTS = tuple(b.key for b in synth.BUSINESSES)


def _hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def demo_key(client: str) -> str:
    return f"dl-demo-{client}"


KEYS = {_hash(demo_key(c)): c for c in CLIENTS}


def resolve(key: str) -> str | None:
    return KEYS.get(_hash(key)) if key else None


def screenshot_path(data: Path, client: str, week: str) -> Path:
    return data / client / "screenshots" / f"{week}.json"


def store_screenshot(data: Path, client: str, week: str, text: str, model: str = "") -> dict:
    reading = {"model": model, "text": text, **screenshots.check(text, week)}
    path = screenshot_path(data, client, week)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(reading, indent=1) + "\n")
    tmp.replace(path)
    return reading


def client_report(data: Path, client: str, week: str) -> dict:
    """The honest export report for the client's week, plus the checked figures of a forwarded screenshot if any."""
    rep = report.build(data / client, week, client)
    path = screenshot_path(data, client, week)
    rep["screenshot"] = json.loads(path.read_text()) if path.exists() else None
    return rep
