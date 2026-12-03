from importlib.metadata import Distribution, distributions
from pathlib import Path
import re

import nexusai
from nexusai._version import _resolve_version


PACKAGE_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = Path(__file__).resolve().parents[4]
PYPROJECT = PACKAGE_ROOT / "pyproject.toml"
STALE_EGG_INFO = (PACKAGE_ROOT / "nexusai.egg-info").resolve()


def _active_nexusai_distribution() -> Distribution:
    candidates: list[Distribution] = []
    for dist in distributions():
        if (dist.metadata.get("Name") or "").lower() != "nexusai":
            continue
        dist_path = getattr(dist, "_path", None)
        if dist_path is not None and Path(dist_path).resolve() == STALE_EGG_INFO:
            continue
        candidates.append(dist)
    assert candidates, "expected an active Hatch/wheel nexusai distribution"
    return candidates[0]


def test_pyproject_uses_shared_version_and_unpinned_workspace_dependencies() -> None:
    content = PYPROJECT.read_text(encoding="utf-8")

    assert 'build-backend = "hatchling.build"' in content
    assert 'path = "../../../VERSION"' in content
    assert "/releases/download/" not in content
    assert '"onenexus-sdk-core"' in content
    assert '"onenexus-cas-client"' in content


def test_source_checkout_version_matches_shared_version_file() -> None:
    shared_version = (REPO_ROOT / "VERSION").read_text(encoding="utf-8").strip()
    assert nexusai.__version__ == shared_version


def test_installed_wheel_path_reads_package_metadata(monkeypatch) -> None:
    monkeypatch.setattr("nexusai._version.version", lambda name: "9.8.7")
    wheel_path = Path("/tmp/venv/lib/python3.14/site-packages/nexusai/_version.py")
    assert _resolve_version(wheel_path) == "9.8.7"


def test_runtime_sdk_dependencies_are_declared_and_consistent_when_pinned() -> None:
    dist = _active_nexusai_distribution()
    dependencies = dist.requires or []
    core = next(item for item in dependencies if item.startswith("onenexus-sdk-core"))
    cas = next(item for item in dependencies if item.startswith("onenexus-cas-client"))

    if " @ " in core or " @ " in cas:
        pkg_version = dist.version
        assert f"/releases/download/v{pkg_version}/" in core
        assert f"onenexus_sdk_core-{pkg_version}-py3-none-any.whl" in core
        assert re.search(r"#sha256=[0-9a-f]{64}$", core) is not None
        assert f"/releases/download/v{pkg_version}/" in cas
        assert f"onenexus_cas_client-{pkg_version}-py3-none-any.whl" in cas
        assert re.search(r"#sha256=[0-9a-f]{64}$", cas) is not None
