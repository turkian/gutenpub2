"""Load settings from a `.env` file in the current folder, without overriding the real environment."""

from __future__ import annotations

import os
from pathlib import Path


def load_env(path: Path = Path(".env")) -> list[str]:
    """Set each `KEY=value` from `path` that is not already set; return the keys set.

    Blank lines and `#` comments are skipped, `export ` prefixes and matching quotes are removed,
    and empty values are ignored so a placeholder line never hides other credentials.
    """
    if not path.is_file():
        return []
    loaded = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.removeprefix("export ").split("=", 1)
        key, value = key.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        if key and value and key not in os.environ:
            os.environ[key] = value
            loaded.append(key)
    return loaded
