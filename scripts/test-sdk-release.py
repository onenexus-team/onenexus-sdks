#!/usr/bin/env python3
"""Regression checks for the single SDK release gate and artifact versions."""

import base64
import csv
from email.message import EmailMessage
import hashlib
import importlib.util
import io
from pathlib import Path
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def _load_script(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


artifacts = _load_script("artifacts", "verify-sdk-artifacts.py")
pin_deps = _load_script("pin_deps", "pin-nexusai-wheel-deps.py")


def _record_row(path: str, data: bytes) -> list[str]:
    digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=")
    return [path, f"sha256={digest.decode('ascii')}", str(len(data))]


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def wheels(
        self,
        version="0.4.0",
        file_version="0.4.0",
        dependency=None,
        pin_nexusai=True,
        include_py_typed=True,
        nexusai_extra_requires=None,
    ):
        for name in artifacts.EXPECTED["python"]:
            m = EmailMessage()
            m["Name"] = name.replace("_", "-")
            m["Version"] = version
            if dependency and name == "onenexus_observability_python":
                m["Requires-Dist"] = dependency
            if name == "nexusai":
                if nexusai_extra_requires is not None:
                    for req in nexusai_extra_requires:
                        m["Requires-Dist"] = req
                else:
                    m["Requires-Dist"] = "boto3>=1.34"
                    m["Requires-Dist"] = "PyJWT[crypto]>=2.8"
                    m["Requires-Dist"] = "onenexus-sdk-core"
                    m["Requires-Dist"] = "onenexus-cas-client"

            metadata_path = f"{name}-{file_version}.dist-info/METADATA"
            record_path = f"{name}-{file_version}.dist-info/RECORD"
            metadata_bytes = m.as_bytes()
            entries: list[tuple[str, bytes]] = [(metadata_path, metadata_bytes)]
            if name == "onenexus_observability_python":
                entries.append(("onenexus_observability/schema.json", b"{}"))
            if name == "nexusai" and include_py_typed:
                entries.append(("nexusai/py.typed", b""))

            rows = [_record_row(path, data) for path, data in entries]
            rows.append([record_path, "", ""])
            buf = io.StringIO()
            csv.writer(buf, lineterminator="\n").writerows(rows)
            record_bytes = buf.getvalue().encode("utf-8")

            with zipfile.ZipFile(
                self.root / f"{name}-{file_version}-py3-none-any.whl", "w"
            ) as z:
                for path, data in entries:
                    z.writestr(path, data)
                z.writestr(record_path, record_bytes)

        if pin_nexusai:
            pin_deps.pin_wheel(file_version, self.root)

    def test_expected_version_and_no_separate_dependency(self):
        self.wheels()
        self.assertEqual(artifacts.verify("python", "0.4.0", self.root), 5)

    def test_wrong_metadata_version_is_rejected(self):
        self.wheels(version="0.3.3", file_version="0.4.0")
        with self.assertRaisesRegex(ValueError, "version_or_name"):
            artifacts.verify("python", "0.4.0", self.root)

    def test_contract_dependency_is_rejected(self):
        self.wheels(dependency="onenexus-log-contract==0.3.2")
        with self.assertRaisesRegex(ValueError, "contract_dependency"):
            artifacts.verify("python", "0.4.0", self.root)

    def test_missing_extra_or_old_artifacts_are_rejected(self):
        self.wheels()
        (self.root / "stale.whl").write_bytes(b"bad")
        with self.assertRaisesRegex(ValueError, "inventory"):
            artifacts.verify("python", "0.4.0", self.root)

    def test_nexusai_stale_or_tampered_dependency_pin_is_rejected(self):
        self.wheels(
            pin_nexusai=False,
            nexusai_extra_requires=[
                "onenexus-sdk-core @ https://github.com/onenexus-team/onenexus-sdks/releases/download/v0.0.15/onenexus_sdk_core-0.0.15-py3-none-any.whl#sha256=" + "0" * 64,
                "onenexus-cas-client @ https://github.com/onenexus-team/onenexus-sdks/releases/download/v0.0.15/onenexus_cas_client-0.0.15-py3-none-any.whl#sha256=" + "0" * 64,
            ],
        )
        with self.assertRaisesRegex(ValueError, "nexusai_dependency_pin_mismatch"):
            artifacts.verify("python", "0.4.0", self.root)

    def test_nexusai_sibling_wheel_hash_mismatch_is_rejected(self):
        self.wheels()
        core_wheel = self.root / "onenexus_sdk_core-0.4.0-py3-none-any.whl"
        with zipfile.ZipFile(core_wheel, "a") as z:
            z.writestr("onenexus_sdk_core/extra.txt", b"tampered")
        with self.assertRaisesRegex(ValueError, "nexusai_dependency_pin_mismatch"):
            artifacts.verify("python", "0.4.0", self.root)

    def test_nexusai_missing_py_typed_is_rejected(self):
        self.wheels(include_py_typed=False)
        with self.assertRaisesRegex(ValueError, "missing_nexusai_py_typed"):
            artifacts.verify("python", "0.4.0", self.root)

    def test_nexusai_corrupted_record_is_rejected(self):
        self.wheels()
        nexusai_wheel = self.root / "nexusai-0.4.0-py3-none-any.whl"
        with zipfile.ZipFile(nexusai_wheel, "r") as src:
            items = [(info, src.read(info.filename)) for info in src.infolist()]
        with zipfile.ZipFile(nexusai_wheel, "w") as dst:
            for info, data in items:
                if info.filename.endswith("/RECORD"):
                    data = data.replace(b"sha256=", b"sha256=BAD", 1)
                dst.writestr(info.filename, data)
        with self.assertRaisesRegex(ValueError, "python_wheel_record_mismatch"):
            artifacts.verify("python", "0.4.0", self.root)

    def test_nuget_dependencies_distinguish_core_from_external_libraries(self):
        version = "9.9.9"
        for core_range, runtime_range, error in [
            ("[9.9.9]", "2.1.2", None),
            ("9.9.9", "2.1.2", "exact_core_version"),
            ("[9.9.9]", "[2.1.2]", "pinned_exactly"),
        ]:
            with self.subTest(core=core_range, runtime=runtime_range):
                for name in artifacts.EXPECTED["dotnet"]:
                    dependency = ""
                    if name in {"OneNexus.Sdk.Cas", "OneNexus.Sdk.Cas.Support", "OneNexus.Sdk.MLOps"}:
                        dependency = f'<dependency id="OneNexus.Sdk.Core" version="{core_range}" />'
                    elif name == "OneNexus.Sdk.Core":
                        dependency = f'<dependency id="Microsoft.Kiota.Abstractions" version="{runtime_range}" />'
                    with zipfile.ZipFile(self.root / f"{name}.{version}.nupkg", "w") as z:
                        z.writestr(
                            f"{name}.nuspec",
                            f"<package><metadata><id>{name}</id><version>{version}</version>"
                            f"<dependencies>{dependency}</dependencies></metadata></package>",
                        )
                if error:
                    with self.assertRaisesRegex(ValueError, error):
                        artifacts.verify("dotnet", version, self.root)
                else:
                    self.assertEqual(artifacts.verify("dotnet", version, self.root), 5)

    def test_publication_requires_all_language_builds(self):
        self.assertFalse((ROOT / ".github/workflows/nexusai-release.yml").exists())
        release = (ROOT / ".github/workflows/sdk-release.yml").read_text()
        self.assertIn("tags:\n      - 'v*'", release)
        self.assertIn("workflow_dispatch:", release)
        self.assertIn("needs: [prepare, build]", release)
        self.assertIn("if: needs.prepare.outputs.should_publish == 'true'", release)
        self.assertIn("uses: ./.github/workflows/sdk-build.yml", release)
        self.assertIn("actions/attest-build-provenance@v4.2.2", release)
        self.assertIn("SHA256SUMS", release)
        self.assertIn("refusing to overwrite it", release)
        self.assertNotIn("skip-duplicate", release)
        self.assertNotIn("log-correlation-v", release)
        self.assertNotIn("REQUIRE_PUBLISHED_LOG_CONTRACT", release)
        build = (ROOT / ".github/workflows/sdk-build.yml").read_text()
        self.assertIn("language: [python, typescript, dotnet, go]", build)
        self.assertIn("bash scripts/build-sdk-artifacts.sh", build)
        self.assertNotIn("npm publish", build)
        self.assertNotIn("packages: write", build)
        check = (ROOT / ".github/workflows/sdk-checks.yml").read_text()
        self.assertIn("uses: ./.github/workflows/sdk-build.yml", check)

    def test_invalid_version_cannot_be_used_as_path(self):
        for version in ["../0.4.0", "v0.4.0", "01.0.0", "0.4.0-rc.1"]:
            with self.assertRaisesRegex(ValueError, "invalid_sdk_version"):
                artifacts.verify("go", version, self.root)

    def test_go_artifact_requires_relocated_module_path(self):
        for module_path in ["go/packages/observability", "go/observability"]:
            module = "github.com/onenexus-team/onenexus-sdks/" + module_path
            with zipfile.ZipFile(self.root / "observability-go-v0.4.0.zip", "w") as z:
                prefix = module + "@v0.4.0/"
                z.writestr(prefix + "go.mod", "module " + module + "\n")
                z.writestr(prefix + "schema.json", "{}")
            if module_path == "go/packages/observability":
                self.assertEqual(artifacts.verify("go", "0.4.0", self.root), 1)
            else:
                with self.assertRaisesRegex(ValueError, "go_sdk_version_mismatch"):
                    artifacts.verify("go", "0.4.0", self.root)


if __name__ == "__main__":
    unittest.main()
