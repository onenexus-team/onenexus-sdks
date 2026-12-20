#!/usr/bin/env python3
"""Regression checks for the single SDK release gate and artifact versions."""

import base64
import csv
from email.message import EmailMessage
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def _load_script(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


artifacts = _load_script("artifacts", "verify-sdk-artifacts.py")
pin_deps = _load_script("pin_deps", "pin-nexusai-wheel-deps.py")
release_ops = _load_script("release_ops", "sdk-release-ops.py")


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
        pin_chronicle=True,
        include_py_typed=True,
        include_chronicle_py_typed=True,
        nexusai_extra_requires=None,
    ):
        for name in artifacts.EXPECTED["python"]:
            m = EmailMessage()
            m["Name"] = name.replace("_", "-")
            m["Version"] = version
            if dependency and name == "onenexus_sdk_core":
                m["Requires-Dist"] = dependency
            if name == "onenexus_chronicle_client":
                m["Requires-Dist"] = "onenexus-sdk-core"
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
            if name == "nexusai" and include_py_typed:
                entries.append(("nexusai/py.typed", b""))
            if name == "onenexus_chronicle_client" and include_chronicle_py_typed:
                entries.append(("onenexus_chronicle_client/py.typed", b""))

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
        if pin_chronicle:
            pin_deps.pin_chronicle_wheel(file_version, self.root)

    def test_expected_version_and_no_separate_dependency(self):
        self.wheels()
        self.assertEqual(artifacts.verify("python", "0.4.0", self.root), 5)

    def test_wrong_metadata_version_is_rejected(self):
        self.wheels(version="0.3.3", file_version="0.4.0")
        with self.assertRaisesRegex(ValueError, "version_or_name"):
            artifacts.verify("python", "0.4.0", self.root)

    def test_swapped_wheel_under_another_filename_is_rejected(self):
        self.wheels()
        shutil.copyfile(
            self.root / "onenexus_sdk_core-0.4.0-py3-none-any.whl",
            self.root / "nexusai-0.4.0-py3-none-any.whl",
        )
        with self.assertRaisesRegex(ValueError, "python_sdk_version_or_name_mismatch"):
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

    def test_chronicle_unpinned_core_and_missing_py_typed_are_rejected(self):
        self.wheels(pin_chronicle=False)
        with self.assertRaisesRegex(ValueError, "chronicle_core_dependency_pin_mismatch"):
            artifacts.verify("python", "0.4.0", self.root)

        self.wheels(include_chronicle_py_typed=False)
        with self.assertRaisesRegex(ValueError, "missing_chronicle_py_typed"):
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

    def test_preflight_uses_published_releases_and_legacy_nexusai_history(self):
        refs = "\n".join(
            [
                "aaa refs/tags/v0.18.0",
                "bbb refs/tags/v0.19.0",
                "ccc refs/tags/nexusai-v1.0.0",
                "ddd refs/tags/nexusai-v1.1.1",
                "eee refs/tags/v2.0.0",
            ]
        )
        published_releases = ["v0.18.0", "v0.19.0", "nexusai-v1.1.1"]

        for bad in ["0.18.0", "0.19.0", "0.20.0", "1.0.0", "1.1.0", "1.1.1"]:
            with self.subTest(version=bad):
                with self.assertRaisesRegex(ValueError, "legacy_nexusai_version_conflict"):
                    release_ops.check_version_history(bad, refs, published_releases)

        # An unpublished v2.0.0 tag must NOT block a valid v1.2.1 release.
        release_ops.check_version_history("1.2.1", refs, published_releases)

        # A published unified release newer than requested MUST still block it.
        with self.assertRaisesRegex(ValueError, "newer_sdk_release_exists:1.3.0"):
            release_ops.check_version_history(
                "1.2.1", refs, [*published_releases, "v1.3.0"]
            )

        # End-to-end preflight ignores draft releases and unpublished tags, and fails closed on API error.
        def fake_get(url, _headers):
            if "/releases?" in url:
                return 200, json.dumps(
                    [
                        {"tag_name": "v2.0.0", "draft": True},
                        {"tag_name": "v1.2.0", "draft": False},
                        {"tag_name": "nexusai-v1.1.1", "draft": False},
                    ]
                ).encode()
            return 404, b"{}"

        release_ops.preflight(
            "1.2.1",
            repo="org/repo",
            token="tok",
            remote_refs=refs,
            http_get=fake_get,
        )

        with self.assertRaisesRegex(RuntimeError, "releases_list_failed:http_500"):
            release_ops.preflight(
                "1.2.1",
                repo="org/repo",
                token="tok",
                remote_refs=refs,
                http_get=lambda _u, _h: (500, b""),
            )

    def test_release_absence_check_requires_confirmed_404(self):
        release_ops.check_release_absent(
            "v1.2.0", "org/repo", "tok", http_get=lambda _u, _h: (404, b"{}")
        )
        with self.assertRaisesRegex(ValueError, "release_already_exists:v1.2.0"):
            release_ops.check_release_absent(
                "v1.2.0", "org/repo", "tok", http_get=lambda _u, _h: (200, b"{}")
            )
        for status in (401, 403, 429, 500):
            with self.subTest(status=status):
                with self.assertRaisesRegex(RuntimeError, f"http_{status}"):
                    release_ops.check_release_absent(
                        "v1.2.0",
                        "org/repo",
                        "tok",
                        http_get=lambda _u, _h, code=status: (code, b""),
                    )

        def boom(_u, _h):
            raise OSError("network down")

        with self.assertRaisesRegex(RuntimeError, "release_lookup_failed"):
            release_ops.check_release_absent("v1.2.0", "org/repo", "tok", http_get=boom)

    def test_resumable_npm_publish_verifies_existing_and_publishes_missing(self):
        version = "1.2.0"
        payloads = {}
        for name in release_ops.NPM_PACKAGES:
            data = f"tarball-{name}-{version}".encode()
            (self.root / f"onenexus-team-{name}-{version}.tgz").write_bytes(data)
            payloads[name] = data

        sdk_core_data = payloads["sdk-core"]
        sdk_core_meta = json.dumps(
            {
                "versions": {
                    version: {
                        "dist": {
                            "shasum": hashlib.sha1(sdk_core_data).hexdigest(),
                            "integrity": "sha512-"
                            + base64.b64encode(hashlib.sha512(sdk_core_data).digest()).decode(),
                            "tarball": "https://npm.pkg.github.com/download/sdk-core.tgz",
                        }
                    }
                }
            }
        ).encode()

        seen_headers = {}

        def fake_get(url, headers):
            seen_headers[url] = dict(headers)
            if url.endswith("%2Fsdk-core"):
                return 200, sdk_core_meta
            if url == "https://npm.pkg.github.com/download/sdk-core.tgz":
                return 200, sdk_core_data
            if url.endswith("%2Fcas-client"):
                return 200, json.dumps({"versions": {"0.18.0": {}}}).encode()
            if url.endswith("%2Fchronicle-client"):
                return 404, b"{}"
            return 404, b"{}"

        published = []
        actions = release_ops.publish_npm(
            version,
            self.root,
            token="tok",
            http_get=fake_get,
            publisher=lambda p, _r, _t: published.append(p.name),
        )
        self.assertEqual(
            actions,
            [
                "verified_existing:@onenexus-team/sdk-core@1.2.0",
                "published:@onenexus-team/cas-client@1.2.0",
                "published:@onenexus-team/chronicle-client@1.2.0",
            ],
        )
        self.assertEqual(
            seen_headers["https://npm.pkg.github.com/download/sdk-core.tgz"].get(
                "Authorization"
            ),
            "Bearer tok",
        )
        self.assertEqual(
            published,
            [
                "onenexus-team-cas-client-1.2.0.tgz",
                "onenexus-team-chronicle-client-1.2.0.tgz",
            ],
        )

        # Mismatched remote tarball bytes must fail closed.
        def tampered_get(url, headers):
            if url == "https://npm.pkg.github.com/download/sdk-core.tgz":
                return 200, b"different-bytes"
            return fake_get(url, headers)

        with self.assertRaisesRegex(ValueError, "npm_artifact_mismatch"):
            release_ops.publish_npm(
                version,
                self.root,
                token="tok",
                http_get=tampered_get,
                publisher=lambda *_args: None,
            )

    def test_npm_download_credentials_scoped_to_registry_origin_and_https(self):
        version = "1.2.0"
        for name in release_ops.NPM_PACKAGES:
            (self.root / f"onenexus-team-{name}-{version}.tgz").write_bytes(
                f"tarball-{name}-{version}".encode()
            )
        sdk_core_data = (self.root / f"onenexus-team-sdk-core-{version}.tgz").read_bytes()

        def meta_for(tarball_url: str) -> bytes:
            return json.dumps(
                {
                    "versions": {
                        version: {
                            "dist": {
                                "shasum": hashlib.sha1(sdk_core_data).hexdigest(),
                                "integrity": "sha512-"
                                + base64.b64encode(
                                    hashlib.sha512(sdk_core_data).digest()
                                ).decode(),
                                "tarball": tarball_url,
                            }
                        }
                    }
                }
            ).encode()

        external_url = "https://cdn.example.net/downloads/sdk-core.tgz"
        captured = {}

        def external_get(url, headers):
            captured[url] = dict(headers)
            if url.endswith("%2Fsdk-core"):
                return 200, meta_for(external_url)
            if url == external_url:
                return 200, sdk_core_data
            return 404, b"{}"

        release_ops.publish_npm(
            version,
            self.root,
            token="secret-npm-tok",
            http_get=external_get,
            publisher=lambda *_args: None,
        )
        self.assertNotIn("Authorization", captured[external_url])

        # Plain HTTP download URLs must be rejected before any request is sent,
        # without echoing signed query strings into diagnostics.
        insecure_url = (
            "http://npm.pkg.github.com/download/sdk-core.tgz?sig=signed-query-secret"
        )
        requested_urls = []

        def insecure_get(url, headers):
            requested_urls.append(url)
            if url.endswith("%2Fsdk-core"):
                return 200, meta_for(insecure_url)
            return 404, b"{}"

        with self.assertRaises(ValueError) as ctx:
            release_ops.publish_npm(
                version,
                self.root,
                token="secret-npm-tok",
                http_get=insecure_get,
                publisher=lambda *_args: None,
            )
        self.assertEqual(str(ctx.exception), "insecure_download_url")
        self.assertNotIn("signed-query-secret", str(ctx.exception))
        self.assertNotIn(insecure_url, requested_urls)

    def test_rejected_url_diagnostics_omit_userinfo_and_query_values(self):
        cases = [
            "https://release-user:embedded-pass@npm.pkg.github.com/pkg?sig=signed-token",
            "http://nuget.pkg.github.com/download/pkg.nupkg?sig=signed-token",
            "https://release-user:embedded-pass@npm.pkg.github.com:badport/?sig=signed-token",
        ]
        for bad_url in cases:
            with self.subTest(url=bad_url):
                with self.assertRaises(ValueError) as ctx:
                    release_ops._require_https_url(bad_url)
                message = str(ctx.exception)
                self.assertEqual(message, "insecure_download_url")
                for secret in ("release-user", "embedded-pass", "signed-token", "sig="):
                    self.assertNotIn(secret, message)

    def test_resumable_nuget_publish_verifies_existing_and_publishes_missing(self):
        version = "1.2.0"
        payloads = {}
        for name in release_ops.NUGET_PACKAGES:
            data = f"nupkg-{name}-{version}".encode()
            (self.root / f"{name}.{version}.nupkg").write_bytes(data)
            payloads[name] = data

        index_body = json.dumps(
            {
                "resources": [
                    {
                        "@id": "https://nuget.pkg.github.com/onenexus-team/download/",
                        "@type": "PackageBaseAddress/3.0.0",
                    }
                ]
            }
        ).encode()

        def fake_get(url, _headers):
            if url.endswith("/index.json"):
                return 200, index_body
            if url.endswith("/onenexus.sdk.core/1.2.0/onenexus.sdk.core.1.2.0.nupkg"):
                return 200, payloads["OneNexus.Sdk.Core"]
            return 404, b""

        pushed = []
        actions = release_ops.publish_nuget(
            version,
            self.root,
            token="tok",
            http_get=fake_get,
            publisher=lambda p, _s, _t: pushed.append(p.name),
        )
        self.assertEqual(actions[0], "verified_existing:OneNexus.Sdk.Core@1.2.0")
        self.assertEqual(
            pushed,
            [
                "OneNexus.Sdk.Cas.1.2.0.nupkg",
                "OneNexus.Sdk.Chronicle.1.2.0.nupkg",
                "OneNexus.Sdk.MLOps.1.2.0.nupkg",
            ],
        )

        # Mismatched remote .nupkg bytes must fail closed.
        def tampered_get(url, _headers):
            if url.endswith("/onenexus.sdk.core/1.2.0/onenexus.sdk.core.1.2.0.nupkg"):
                return 200, b"tampered-nupkg"
            return fake_get(url, _headers)

        with self.assertRaisesRegex(ValueError, "nuget_artifact_mismatch"):
            release_ops.publish_nuget(
                version,
                self.root,
                token="tok",
                http_get=tampered_get,
                publisher=lambda *_args: None,
            )

    def test_nuget_download_credentials_scoped_to_source_origin_and_https(self):
        version = "1.2.0"
        for name in release_ops.NUGET_PACKAGES:
            (self.root / f"{name}.{version}.nupkg").write_bytes(
                f"nupkg-{name}-{version}".encode()
            )
        core_bytes = (self.root / f"OneNexus.Sdk.Core.{version}.nupkg").read_bytes()

        external_base = "https://packages-cdn.example.net/v3-flatcontainer/"
        external_index = json.dumps(
            {
                "resources": [
                    {
                        "@id": external_base,
                        "@type": "PackageBaseAddress/3.0.0",
                    }
                ]
            }
        ).encode()
        captured = {}

        def external_get(url, headers):
            captured[url] = dict(headers)
            if url.endswith("/index.json"):
                return 200, external_index
            if url.endswith("/onenexus.sdk.core/1.2.0/onenexus.sdk.core.1.2.0.nupkg"):
                return 200, core_bytes
            return 404, b""

        release_ops.publish_nuget(
            version,
            self.root,
            token="secret-nuget-tok",
            http_get=external_get,
            publisher=lambda *_args: None,
        )
        self.assertEqual(
            captured[release_ops.DEFAULT_NUGET_SOURCE].get("Authorization"),
            "Bearer secret-nuget-tok",
        )
        core_url = (
            f"{external_base}onenexus.sdk.core/1.2.0/onenexus.sdk.core.1.2.0.nupkg"
        )
        self.assertNotIn("Authorization", captured[core_url])

        # Plain HTTP PackageBaseAddress must be rejected before any GET.
        insecure_index = json.dumps(
            {
                "resources": [
                    {
                        "@id": "http://nuget.pkg.github.com/onenexus-team/download/",
                        "@type": "PackageBaseAddress/3.0.0",
                    }
                ]
            }
        ).encode()
        seen = []

        def insecure_get(url, _headers):
            seen.append(url)
            if url.endswith("/index.json"):
                return 200, insecure_index
            return 404, b""

        with self.assertRaisesRegex(ValueError, "insecure_download_url"):
            release_ops.publish_nuget(
                version,
                self.root,
                token="secret-nuget-tok",
                http_get=insecure_get,
                publisher=lambda *_args: None,
            )
        self.assertEqual(seen, [release_ops.DEFAULT_NUGET_SOURCE])

    def test_nuget_push_failure_omits_api_key_from_diagnostics(self):
        pkg = self.root / "OneNexus.Sdk.Core.1.2.0.nupkg"
        pkg.write_bytes(b"pkg")
        secret = "super-secret-nuget-api-key"
        failed = subprocess.CompletedProcess(args=["dotnet"], returncode=1)
        with patch.object(release_ops.subprocess, "run", return_value=failed):
            with self.assertRaises(RuntimeError) as ctx:
                release_ops._run_nuget_push(pkg, release_ops.DEFAULT_NUGET_SOURCE, secret)
        message = str(ctx.exception)
        self.assertIn("OneNexus.Sdk.Core.1.2.0.nupkg", message)
        self.assertIn("exit_1", message)
        self.assertNotIn(secret, message)

    def test_redirect_handler_strips_authorization_on_cross_origin_redirect(self):
        handler = release_ops._SafeAuthRedirectHandler()
        req = urllib.request.Request(
            "https://nuget.pkg.github.com/onenexus-team/download/pkg.nupkg",
            headers={"Authorization": "Bearer secret-token"},
        )
        cross = handler.redirect_request(
            req,
            None,
            302,
            "Found",
            {},
            "https://github-registry-files.githubusercontent.com/signed-blob",
        )
        self.assertNotIn("Authorization", cross.headers)
        self.assertNotIn("Authorization", cross.unredirected_hdrs)

        same = handler.redirect_request(
            req,
            None,
            302,
            "Found",
            {},
            "https://nuget.pkg.github.com/onenexus-team/download/other.nupkg",
        )
        self.assertEqual(same.headers.get("Authorization"), "Bearer secret-token")

        with self.assertRaises(urllib.error.URLError):
            handler.redirect_request(
                req,
                None,
                302,
                "Found",
                {},
                "http://nuget.pkg.github.com/onenexus-team/download/other.nupkg",
            )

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
                    if name in {"OneNexus.Sdk.Cas", "OneNexus.Sdk.Chronicle", "OneNexus.Sdk.MLOps"}:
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
                    self.assertEqual(artifacts.verify("dotnet", version, self.root), 4)

    def test_publication_requires_all_language_builds(self):
        self.assertFalse((ROOT / ".github/workflows/nexusai-release.yml").exists())
        release = (ROOT / ".github/workflows/sdk-release.yml").read_text()
        self.assertIn("tags:\n      - 'v*'", release)
        self.assertIn("workflow_dispatch:", release)
        self.assertIn("needs: [prepare, build]", release)
        self.assertIn("needs: [prepare, build, stage]", release)
        self.assertIn(
            "needs: [prepare, build, stage, publish-npm, publish-nuget, publish-go]",
            release,
        )
        self.assertIn("if: needs.prepare.outputs.should_publish == 'true'", release)
        self.assertIn("uses: ./.github/workflows/sdk-build.yml", release)
        self.assertIn("actions/attest-build-provenance@v4.2.2", release)
        self.assertIn("SHA256SUMS", release)
        self.assertIn("sdk-release-ops.py preflight", release)
        self.assertIn("sdk-release-ops.py check-release-absent", release)
        self.assertIn("sdk-release-ops.py publish-npm", release)
        self.assertIn("sdk-release-ops.py publish-nuget", release)
        self.assertIn("go-module-release.py preflight --module all", release)
        self.assertIn("--module sdkcore", release)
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
        def write_go_zips(core_path="go/packages/sdkcore", core_mod_extra=""):
            core_module = "github.com/onenexus-team/onenexus-sdks/" + core_path
            with zipfile.ZipFile(self.root / "sdkcore-go-v0.4.0.zip", "w") as z:
                prefix = core_module + "@v0.4.0/"
                z.writestr(prefix + "go.mod", "module " + core_module + "\n\ngo 1.26.0\n" + core_mod_extra)
                z.writestr(prefix + "sdk.go", "package sdkcore\n")

        write_go_zips()
        self.assertEqual(artifacts.verify("go", "0.4.0", self.root), 1)

        write_go_zips(core_path="go/sdkcore")
        with self.assertRaisesRegex(ValueError, "go_sdk_version_mismatch"):
            artifacts.verify("go", "0.4.0", self.root)

        write_go_zips(core_mod_extra="require github.com/example/dep v1.0.0\n")
        with self.assertRaisesRegex(ValueError, "unexpected_go_sdkcore_dependency"):
            artifacts.verify("go", "0.4.0", self.root)


if __name__ == "__main__":
    unittest.main()
