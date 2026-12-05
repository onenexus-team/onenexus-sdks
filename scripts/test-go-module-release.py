#!/usr/bin/env python3
"""Go publication safety: source identity, immutable tags and fail-closed probes."""
import importlib.util
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zipfile

spec = importlib.util.spec_from_file_location("release", Path(__file__).with_name("go-module-release.py"))
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)


class GoReleaseTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.patch = patch.object(release, "ROOT", self.root)
        self.patch.start(); self.addCleanup(self.patch.stop)
        for mod_path in release.MODULES.values():
            folder = self.root / mod_path
            folder.mkdir(parents=True)
            (folder / "go.mod").write_text("module " + release.PREFIX + mod_path + "\n\ngo 1.26.0\n")
            (folder / "package.go").write_text("package example\n")
        self.out = self.root / "out"

    def test_deterministic_archive_and_source_identity(self):
        a = release.archive("0.3.4")
        self.assertEqual(a, release.archive("0.3.4"))
        path = release.build("0.3.4", self.out)
        release.verify("0.3.4", path)
        (self.root / "go/packages/observability/package.go").write_text("changed")
        with self.assertRaisesRegex(ValueError, "source_mismatch"):
            release.verify("0.3.4", path)

    def test_duplicate_archive_paths_rejected(self):
        path = release.build("0.3.4", self.out)
        with zipfile.ZipFile(path, "a") as z:
            z.writestr("unlisted-file", "bad")
        with self.assertRaisesRegex(ValueError, "inventory_mismatch"):
            release.verify("0.3.4", path)

    def test_local_replace_or_wrong_module_not_publishable(self):
        p = self.root / "go/packages/observability/go.mod"
        for value in ["module bad\n", p.read_text()+"\nreplace x => ../x\n"]:
            p.write_text(value)
            with self.assertRaises(ValueError): release.archive("0.3.4")

    def test_bad_versions_rejected_before_paths(self):
        for value in ["../0.3.4", "00.3.4", "0.3.4-rc.1", "v0.3.4", "2.0.0"]:
            with self.assertRaises(ValueError): release.identity(value)

    def test_preflight_rejects_dirty_wrong_version_existing_or_newer(self):
        with patch.object(release, "git", return_value="dirty"):
            with self.assertRaisesRegex(ValueError,"uncommitted"): release.preflight("0.3.4")
        for suffix, error in [("0.3.4","tag_exists"),("0.3.5","newer_go_module")]:
            with patch.object(release,"git",side_effect=["","","a"*40+"\trefs/tags/go/packages/observability/v"+suffix]):
                with self.assertRaisesRegex(ValueError,error): release.preflight("0.3.4")

    def test_missing_tag_is_not_auth_failure(self):
        with patch.object(release,"git",side_effect=["","",subprocess.CalledProcessError(1,["git"])]):
            with self.assertRaises(subprocess.CalledProcessError): release.preflight("0.3.4")

    def test_publish_only_atomic_create_of_verified_source(self):
        path=release.build("0.3.4",self.out)
        with patch.object(release,"preflight",return_value=False) as gate, patch.object(release,"git",return_value="c"*40), patch.object(release.subprocess,"run") as command:
            release.publish("0.3.4",path)
            gate.assert_called_once_with("0.3.4", allow_existing_sha="c"*40, module="observability")
            args=command.call_args.args[0]
            self.assertIn("POST",args)
            self.assertIn("ref=refs/tags/go/packages/observability/v0.3.4",args)
            self.assertIn("sha="+"c"*40,args)
            self.assertNotIn("--force",args)

    def test_publish_accepts_existing_tag_at_exact_release_commit_on_retry(self):
        path = release.build("0.3.4", self.out)
        release_sha = "c" * 40
        for ls_remote_output in [
            f"{release_sha}\trefs/tags/go/packages/observability/v0.3.4",
            "\n".join(
                [
                    f"{'d' * 40}\trefs/tags/go/packages/observability/v0.3.4",
                    f"{release_sha}\trefs/tags/go/packages/observability/v0.3.4^{{}}",
                ]
            ),
        ]:
            with self.subTest(ls_remote_output=ls_remote_output):
                with patch.object(
                    release,
                    "git",
                    side_effect=[release_sha, release_sha, "", "", ls_remote_output],
                ), patch.object(release.subprocess, "run") as command:
                    release.publish("0.3.4", path)
                    command.assert_not_called()

    def test_publish_rejects_existing_tag_pointing_to_different_commit(self):
        path = release.build("0.3.4", self.out)
        release_sha = "c" * 40
        other_sha = "e" * 40
        with patch.object(
            release,
            "git",
            side_effect=[
                release_sha,
                release_sha,
                "",
                "",
                f"{other_sha}\trefs/tags/go/packages/observability/v0.3.4",
            ],
        ), patch.object(release.subprocess, "run") as command:
            with self.assertRaisesRegex(ValueError, "go_module_tag_exists"):
                release.publish("0.3.4", path)
            command.assert_not_called()

    def test_publish_verifies_archive_even_when_tag_matches_release_commit(self):
        path = release.build("0.3.4", self.out)
        (self.root / "go/packages/observability/package.go").write_text("tampered\n")
        with patch.object(release, "git") as git_mock, patch.object(release.subprocess, "run") as command:
            with self.assertRaisesRegex(ValueError, "source_mismatch"):
                release.publish("0.3.4", path)
            git_mock.assert_not_called()
            command.assert_not_called()

    def test_go_tag_must_point_to_sdk_release_commit(self):
        path=release.build("0.3.4",self.out)
        with patch.object(release,"preflight",return_value=False), patch.object(release,"git",side_effect=["a"*40,"b"*40]), patch.object(release.subprocess,"run") as command:
            with self.assertRaisesRegex(ValueError,"match_sdk_release"): release.publish("0.3.4",path)
            command.assert_not_called()

    def test_failed_gate_or_racing_create_never_retries_or_deletes(self):
        path=release.build("0.3.4",self.out)
        with patch.object(release,"preflight",side_effect=ValueError("occupied")), patch.object(release,"git",return_value="c"*40), patch.object(release.subprocess,"run") as command:
            with self.assertRaises(ValueError): release.publish("0.3.4",path)
            command.assert_not_called()
        with patch.object(release,"preflight",return_value=False), patch.object(release,"git",return_value="c"*40), patch.object(release.subprocess,"run",side_effect=subprocess.CalledProcessError(1,["gh"])) as command:
            with self.assertRaises(subprocess.CalledProcessError): release.publish("0.3.4",path)
            self.assertEqual(command.call_count,1)

    def test_sdkcore_module_build_verify_publish_and_stdlib_only_guard(self):
        with self.assertRaisesRegex(ValueError, "unknown_go_module"):
            release.identity("1.3.0", module="nonexistent")

        path = release.build("1.3.0", self.out, module="sdkcore")
        self.assertEqual(path.name, "sdkcore-go-v1.3.0.zip")
        release.verify("1.3.0", path, module="sdkcore")

        release_sha = "f" * 40
        with patch.object(release, "preflight", return_value=False) as gate, patch.object(
            release, "git", return_value=release_sha
        ), patch.object(release.subprocess, "run") as command:
            release.publish("1.3.0", path, module="sdkcore")
            gate.assert_called_once_with("1.3.0", allow_existing_sha=release_sha, module="sdkcore")
            args = command.call_args.args[0]
            self.assertIn("ref=refs/tags/go/packages/sdkcore/v1.3.0", args)

        go_mod = self.root / "go/packages/sdkcore/go.mod"
        go_mod.write_text(go_mod.read_text() + "\nrequire github.com/example/dep v1.0.0\n")
        with self.assertRaisesRegex(ValueError, "unexpected_go_sdkcore_dependency"):
            release.archive("1.3.0", module="sdkcore")


if __name__ == "__main__": unittest.main()
