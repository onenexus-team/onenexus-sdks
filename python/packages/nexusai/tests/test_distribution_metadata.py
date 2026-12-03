from importlib.metadata import requires, version
from pathlib import Path
import re


PYPROJECT = Path(__file__).resolve().parents[1] / "pyproject.toml"


def test_pyproject_uses_shared_version_and_unpinned_workspace_dependencies() -> None:
    content = PYPROJECT.read_text(encoding="utf-8")

    assert 'build-backend = "hatchling.build"' in content
    assert 'path = "../../../VERSION"' in content
    assert "/releases/download/" not in content
    assert '"onenexus-sdk-core"' in content
    assert '"onenexus-cas-client"' in content


def test_runtime_sdk_dependencies_are_declared_and_consistent_when_pinned() -> None:
    dependencies = requires("nexusai") or []
    core = next(item for item in dependencies if item.startswith("onenexus-sdk-core"))
    cas = next(item for item in dependencies if item.startswith("onenexus-cas-client"))

    if " @ " in core or " @ " in cas:
        pkg_version = version("nexusai")
        assert f"/releases/download/v{pkg_version}/" in core
        assert f"onenexus_sdk_core-{pkg_version}-py3-none-any.whl" in core
        assert re.search(r"#sha256=[0-9a-f]{64}$", core) is not None
        assert f"/releases/download/v{pkg_version}/" in cas
        assert f"onenexus_cas_client-{pkg_version}-py3-none-any.whl" in cas
        assert re.search(r"#sha256=[0-9a-f]{64}$", cas) is not None
