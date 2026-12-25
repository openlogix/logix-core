"""Reads pins.json (docs/design.md, How it works).

pins.json's `yosyshq-release` is the one YosysHQ release date that both
oss-cad-suite and openxc7 use: openXC7 publishes one build per YosysHQ suite
release, tagged with that same date (docs/design.md, openXC7). Their release
and file names say `${YOSYSHQ_RELEASE}` (yyyy-mm-dd) and `${YOSYSHQ_YYYYMMDD}`,
which load() fills in, so every reader sees plain names.
"""

import json
import re
from pathlib import Path


def _fill(value, names: dict):
    if isinstance(value, str):
        def one(m):
            if m.group(1) not in names:
                raise SystemExit(f"pins.json: unknown ${{{m.group(1)}}}")
            return names[m.group(1)]
        return re.sub(r"\$\{([A-Z0-9_]+)\}", one, value)
    if isinstance(value, dict):
        return {k: _fill(v, names) for k, v in value.items()}
    if isinstance(value, list):
        return [_fill(v, names) for v in value]
    return value


def load(repo: Path, release: str = "") -> dict:
    """The pins, with another YosysHQ release than the pinned one when
    `release` gives one (docs/design.md, Evaluating a tool release)."""
    pins = json.loads((repo / "pins.json").read_text(encoding="utf-8"))
    release = release or pins.get("yosyshq-release", "")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", release):
        raise SystemExit(f"yosyshq-release must be a yyyy-mm-dd date, not {release!r}")
    names = {"YOSYSHQ_RELEASE": release, "YOSYSHQ_YYYYMMDD": release.replace("-", "")}
    pins["components"] = _fill(pins["components"], names)
    return pins
