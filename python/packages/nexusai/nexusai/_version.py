from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version
from pathlib import Path


def _source_checkout_version(module_path: Path | None = None) -> str | None:
    resolved_path = (module_path or Path(__file__)).resolve()
    parents = resolved_path.parents
    if (
        len(parents) > 4
        and parents[1].name == "nexusai"
        and parents[2].name == "packages"
        and parents[3].name == "python"
        and (parents[1] / "pyproject.toml").is_file()
    ):
        version_file = parents[4] / "VERSION"
        if version_file.is_file():
            resolved = version_file.read_text(encoding="utf-8").strip()
            if resolved:
                return resolved
    return None


def _resolve_version(module_path: Path | None = None) -> str:
    # Prefer the repository VERSION file when importing directly from a source
    # checkout so stale setuptools nexusai.egg-info directories cannot shadow it.
    source_version = _source_checkout_version(module_path)
    if source_version is not None:
        return source_version
    try:
        return version("nexusai")
    except PackageNotFoundError:
        return "0.0.0+unknown"


__version__: str = _resolve_version()
