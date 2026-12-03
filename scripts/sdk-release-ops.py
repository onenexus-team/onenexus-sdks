#!/usr/bin/env python3
"""Release preflight checks and resumable npm/NuGet registry publishers."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import urllib.error
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_REPO = "onenexus-team/onenexus-sdks"
DEFAULT_NPM_REGISTRY = "https://npm.pkg.github.com"
DEFAULT_NPM_SCOPE = "@onenexus-team"
DEFAULT_NUGET_SOURCE = "https://nuget.pkg.github.com/onenexus-team/index.json"
NPM_PACKAGES = ("sdk-core", "cas-client", "cas-support-client", "observability")
NUGET_PACKAGES = (
    "OneNexus.Sdk.Core",
    "OneNexus.Sdk.Cas",
    "OneNexus.Sdk.Cas.Support",
    "OneNexus.Sdk.MLOps",
    "OneNexus.Observability",
)
SEMVER_RE = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")


def _origin(url: str) -> tuple[str, str | None, int | None]:
    parsed = urllib.parse.urlsplit(url)
    return parsed.scheme.lower(), parsed.hostname, parsed.port


class _SafeAuthRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Strip Authorization headers when following redirects to a different origin."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirected is None:
            return None
        if _origin(req.full_url) != _origin(redirected.full_url):
            for key in list(redirected.headers):
                if key.lower() == "authorization":
                    del redirected.headers[key]
            for key in list(redirected.unredirected_hdrs):
                if key.lower() == "authorization":
                    del redirected.unredirected_hdrs[key]
        return redirected


def _default_http_get(
    url: str, headers: dict[str, str], timeout: int = 60
) -> tuple[int, bytes]:
    opener = urllib.request.build_opener(_SafeAuthRedirectHandler())
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with opener.open(req, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        body = exc.read()
        return exc.code, body


def _parse_semver(version: str) -> tuple[int, int, int]:
    if not SEMVER_RE.fullmatch(version):
        raise ValueError("invalid_sdk_version")
    major, minor, patch = version.split(".")
    return int(major), int(minor), int(patch)


def _git(*args: str) -> str:
    return subprocess.run(
        ["git", *args],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=True,
        timeout=60,
    ).stdout.strip()


def check_version_history(version: str, remote_refs: str) -> None:
    requested = _parse_semver(version)
    self_ref = f"refs/tags/v{version}"
    for line in remote_refs.splitlines():
        parts = line.split()
        if len(parts) < 2:
            continue
        ref = parts[1]
        if ref.startswith("refs/tags/nexusai-v"):
            published = ref.removeprefix("refs/tags/nexusai-v")
            if published == version:
                raise ValueError(f"legacy_nexusai_version_conflict:{published}")
            if SEMVER_RE.fullmatch(published) and _parse_semver(published) >= requested:
                raise ValueError(f"legacy_nexusai_version_conflict:{published}")
        elif ref.startswith("refs/tags/v") and ref != self_ref:
            published = ref.removeprefix("refs/tags/v")
            if SEMVER_RE.fullmatch(published) and _parse_semver(published) > requested:
                raise ValueError(f"newer_sdk_tag_exists:{published}")


def check_release_absent(
    tag: str,
    repo: str,
    token: str,
    http_get=_default_http_get,
) -> None:
    if not token:
        raise RuntimeError("missing_github_token")
    encoded_tag = urllib.parse.quote(tag, safe="")
    url = f"https://api.github.com/repos/{repo}/releases/tags/{encoded_tag}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "onenexus-sdk-release",
    }
    try:
        status, _ = http_get(url, headers)
    except Exception as exc:
        raise RuntimeError(f"release_lookup_failed:{tag}:{exc}") from exc
    if status == 404:
        return
    if status == 200:
        raise ValueError(f"release_already_exists:{tag}")
    raise RuntimeError(f"release_lookup_failed:{tag}:http_{status}")


def preflight(
    version: str,
    repo: str = DEFAULT_REPO,
    token: str | None = None,
    remote_refs: str | None = None,
    http_get=_default_http_get,
) -> None:
    _parse_semver(version)
    if remote_refs is None:
        remote_refs = _git(
            "ls-remote", "--refs", "origin", "refs/tags/v*", "refs/tags/nexusai-v*"
        )
    check_version_history(version, remote_refs)
    resolved_token = token if token is not None else os.environ.get("GH_TOKEN", "")
    check_release_absent(f"v{version}", repo, resolved_token, http_get=http_get)
    check_release_absent(f"nexusai-v{version}", repo, resolved_token, http_get=http_get)


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha1_hex(data: bytes) -> str:
    return hashlib.sha1(data).hexdigest()


def _sha512_sri(data: bytes) -> str:
    return "sha512-" + base64.b64encode(hashlib.sha512(data).digest()).decode("ascii")


def _run_npm_publish(tarball: Path, registry: str, token: str) -> None:
    with tempfile.NamedTemporaryFile("w", prefix="sdk-", suffix=".npmrc", delete=False) as f:
        npmrc = Path(f.name)
        host_path = registry.removeprefix("https://").removeprefix("http://").rstrip("/")
        f.write(
            f"{DEFAULT_NPM_SCOPE}:registry={registry}\n"
            f"//{host_path}/:_authToken=${{NODE_AUTH_TOKEN}}\n"
        )
    try:
        os.chmod(npmrc, 0o600)
        env = dict(
            os.environ,
            NPM_CONFIG_USERCONFIG=str(npmrc),
            NODE_AUTH_TOKEN=token,
        )
        subprocess.run(
            ["npm", "publish", str(tarball), f"--registry={registry}"],
            check=True,
            env=env,
        )
    finally:
        npmrc.unlink(missing_ok=True)


def publish_npm(
    version: str,
    directory: Path,
    token: str,
    registry: str = DEFAULT_NPM_REGISTRY,
    http_get=_default_http_get,
    publisher=_run_npm_publish,
) -> list[str]:
    _parse_semver(version)
    if not token:
        raise RuntimeError("missing_npm_token")
    registry = registry.rstrip("/")
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
        "User-Agent": "onenexus-sdk-release",
    }
    actions: list[str] = []
    for name in NPM_PACKAGES:
        tarball = directory / f"onenexus-team-{name}-{version}.tgz"
        if not tarball.is_file():
            raise FileNotFoundError(f"Missing npm tarball: {tarball}")
        local_bytes = tarball.read_bytes()
        pkg_name = f"{DEFAULT_NPM_SCOPE}/{name}"
        meta_url = f"{registry}/{urllib.parse.quote(pkg_name, safe='')}"
        try:
            status, body = http_get(meta_url, headers)
        except Exception as exc:
            raise RuntimeError(f"npm_lookup_failed:{pkg_name}:{exc}") from exc

        if status == 404:
            version_meta = None
        elif status == 200:
            doc = json.loads(body.decode("utf-8"))
            version_meta = doc.get("versions", {}).get(version)
        else:
            raise RuntimeError(f"npm_lookup_failed:{pkg_name}:http_{status}")

        if version_meta is None:
            publisher(tarball, registry, token)
            actions.append(f"published:{pkg_name}@{version}")
            continue

        dist = version_meta.get("dist", {})
        expected_sha1 = _sha1_hex(local_bytes)
        expected_sri = _sha512_sri(local_bytes)
        expected_sha256 = _sha256_hex(local_bytes)

        if "shasum" in dist and dist["shasum"] != expected_sha1:
            raise ValueError(f"npm_artifact_mismatch:{pkg_name}@{version}:shasum")
        if "integrity" in dist and expected_sri not in str(dist["integrity"]).split():
            raise ValueError(f"npm_artifact_mismatch:{pkg_name}@{version}:integrity")

        tarball_url = dist.get("tarball")
        if not tarball_url:
            raise ValueError(f"npm_missing_tarball_url:{pkg_name}@{version}")
        try:
            dl_status, remote_bytes = http_get(tarball_url, headers)
        except Exception as exc:
            raise RuntimeError(
                f"npm_tarball_fetch_failed:{pkg_name}@{version}:{exc}"
            ) from exc
        if dl_status != 200:
            raise RuntimeError(
                f"npm_tarball_fetch_failed:{pkg_name}@{version}:http_{dl_status}"
            )
        if _sha256_hex(remote_bytes) != expected_sha256:
            raise ValueError(f"npm_artifact_mismatch:{pkg_name}@{version}:sha256")
        actions.append(f"verified_existing:{pkg_name}@{version}")
    return actions


def _run_nuget_push(package: Path, source: str, token: str) -> None:
    subprocess.run(
        [
            "dotnet",
            "nuget",
            "push",
            str(package),
            "--api-key",
            token,
            "--source",
            source,
        ],
        check=True,
    )


def _discover_nuget_base_url(
    source: str, headers: dict[str, str], http_get=_default_http_get
) -> str:
    try:
        status, body = http_get(source, headers)
    except Exception as exc:
        raise RuntimeError(f"nuget_index_lookup_failed:{exc}") from exc
    if status != 200:
        raise RuntimeError(f"nuget_index_lookup_failed:http_{status}")
    index = json.loads(body.decode("utf-8"))
    for resource in index.get("resources", []):
        if resource.get("@type") == "PackageBaseAddress/3.0.0" and resource.get("@id"):
            return str(resource["@id"]).rstrip("/")
    raise RuntimeError("nuget_missing_package_base_address")


def publish_nuget(
    version: str,
    directory: Path,
    token: str,
    source: str = DEFAULT_NUGET_SOURCE,
    http_get=_default_http_get,
    publisher=_run_nuget_push,
) -> list[str]:
    _parse_semver(version)
    if not token:
        raise RuntimeError("missing_nuget_token")
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
        "User-Agent": "onenexus-sdk-release",
    }
    base_url = _discover_nuget_base_url(source, headers, http_get=http_get)
    version_lower = version.lower()
    actions: list[str] = []
    for name in NUGET_PACKAGES:
        nupkg = directory / f"{name}.{version}.nupkg"
        if not nupkg.is_file():
            raise FileNotFoundError(f"Missing NuGet package: {nupkg}")
        local_bytes = nupkg.read_bytes()
        id_lower = name.lower()
        pkg_url = (
            f"{base_url}/{id_lower}/{version_lower}/{id_lower}.{version_lower}.nupkg"
        )
        try:
            status, remote_bytes = http_get(pkg_url, headers)
        except Exception as exc:
            raise RuntimeError(f"nuget_lookup_failed:{name}@{version}:{exc}") from exc

        if status == 404:
            publisher(nupkg, source, token)
            actions.append(f"published:{name}@{version}")
            continue
        if status != 200:
            raise RuntimeError(f"nuget_lookup_failed:{name}@{version}:http_{status}")
        if _sha256_hex(remote_bytes) != _sha256_hex(local_bytes):
            raise ValueError(f"nuget_artifact_mismatch:{name}@{version}:sha256")
        actions.append(f"verified_existing:{name}@{version}")
    return actions


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_pre = sub.add_parser("preflight")
    p_pre.add_argument("--version", required=True)
    p_pre.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", DEFAULT_REPO))

    p_absent = sub.add_parser("check-release-absent")
    p_absent.add_argument("--tag", required=True)
    p_absent.add_argument(
        "--repo", default=os.environ.get("GITHUB_REPOSITORY", DEFAULT_REPO)
    )

    p_npm = sub.add_parser("publish-npm")
    p_npm.add_argument("--version", required=True)
    p_npm.add_argument("--dir", type=Path, required=True)
    p_npm.add_argument("--registry", default=DEFAULT_NPM_REGISTRY)

    p_nuget = sub.add_parser("publish-nuget")
    p_nuget.add_argument("--version", required=True)
    p_nuget.add_argument("--dir", type=Path, required=True)
    p_nuget.add_argument("--source", default=DEFAULT_NUGET_SOURCE)

    args = parser.parse_args()
    if args.command == "preflight":
        preflight(args.version, repo=args.repo)
        print(f"PASS: release preflight OK for v{args.version}")
    elif args.command == "check-release-absent":
        check_release_absent(
            args.tag, args.repo, os.environ.get("GH_TOKEN", "")
        )
        print(f"PASS: release {args.tag} is confirmed absent (404)")
    elif args.command == "publish-npm":
        actions = publish_npm(
            args.version,
            args.dir.resolve(),
            token=os.environ.get("NODE_AUTH_TOKEN", ""),
            registry=args.registry,
        )
        for line in actions:
            print(line)
    else:
        actions = publish_nuget(
            args.version,
            args.dir.resolve(),
            token=os.environ.get("NUGET_AUTH_TOKEN", ""),
            source=args.source,
        )
        for line in actions:
            print(line)


if __name__ == "__main__":
    main()
