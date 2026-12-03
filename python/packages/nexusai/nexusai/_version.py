from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version
from pathlib import Path


def _resolve_version() -> str:
    try:
        return version("nexusai")
    except PackageNotFoundError:
        parents = Path(__file__).resolve().parents
        if len(parents) > 4:
            version_file = parents[4] / "VERSION"
            if version_file.is_file():
                resolved = version_file.read_text(encoding="utf-8").strip()
                if resolved:
                    return resolved
        return "0.0.0+unknown"


__version__: str = _resolve_version()
