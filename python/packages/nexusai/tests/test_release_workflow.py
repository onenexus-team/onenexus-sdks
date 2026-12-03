from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[4]
WORKFLOWS = REPO_ROOT / ".github" / "workflows"


def test_unified_sdk_release_pipeline_is_fail_closed() -> None:
    assert not (WORKFLOWS / "nexusai-release.yml").exists()

    release = (WORKFLOWS / "sdk-release.yml").read_text()
    build_script = (REPO_ROOT / "scripts" / "build-sdk-artifacts.sh").read_text()
    wheel_script = (REPO_ROOT / "scripts" / "build-python-wheels.sh").read_text()

    assert "tags:\n      - 'v*'" in release
    assert "workflow_dispatch:" in release
    assert "needs: prepare" in release
    assert "needs: [prepare, build]" in release
    assert "sdk-release-ops.py preflight" in release
    assert "sdk-release-ops.py check-release-absent" in release
    assert "sdk-release-ops.py publish-npm" in release
    assert "sdk-release-ops.py publish-nuget" in release
    assert "sha256sum" in release
    assert "actions/attest-build-provenance@v4.2.2" in release

    assert "uv sync --all-extras --frozen" in build_script
    assert "ruff check ." in build_script
    assert "mypy packages" in build_script
    assert "pytest -q" in build_script
    assert "smoke_check_nexusai_wheel" in build_script
    assert "-m pip check" in build_script

    assert "SOURCE_DATE_EPOCH" in wheel_script
    assert "packages/nexusai" in wheel_script
    assert "pin-nexusai-wheel-deps.py" in wheel_script


def test_manual_dispatch_does_not_publish_a_release() -> None:
    release = (WORKFLOWS / "sdk-release.yml").read_text()

    assert 'should_publish="false"' in release
    for job in (
        "stage",
        "publish-npm",
        "publish-nuget",
        "publish-go",
        "publish-github-release",
    ):
        section = release.split(f"  {job}:\n", maxsplit=1)[1]
        assert "if: needs.prepare.outputs.should_publish == 'true'" in section
