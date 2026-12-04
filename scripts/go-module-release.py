#!/usr/bin/env python3
"""Build deterministic Go module archives; publish immutable, source-backed tags."""
from __future__ import annotations

import argparse
import io
from pathlib import Path
import re
import subprocess
import zipfile

ROOT = Path(__file__).resolve().parents[1]
PREFIX = "github.com/onenexus-team/onenexus-sdks/"
MODULE_PATH = "go/packages/observability"
MODULES = {
    "observability": "go/packages/observability",
    "sdkcore": "go/packages/sdkcore",
}
SEMVER = re.compile(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)")
GO_REQUIRE_RE = re.compile(rb"(?m)^\s*require(?:\s|\()")


def resolve_module_path(module: str = "observability") -> str:
    if module == "observability":
        return MODULE_PATH
    if module not in MODULES:
        raise ValueError("unknown_go_module")
    return MODULES[module]


def identity(version: str, module: str = "observability") -> tuple[str, str]:
    if not SEMVER.fullmatch(version) or version.split(".")[0] not in {"0", "1"}:
        raise ValueError("invalid_go_module_version")
    path = resolve_module_path(module)
    return PREFIX + path, path + "/v" + version


def files(module: str = "observability") -> dict[str, bytes]:
    module_path = resolve_module_path(module)
    root = ROOT / module_path
    selected = {}
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if any(part.startswith(".") or part in {"node_modules", "__pycache__", "bin", "obj"} for part in relative.parts):
            continue
        if path.is_file() and (path.suffix == ".go" or str(relative) in {"go.mod", "go.sum", "schema.json"}):
            if path.is_symlink():
                raise ValueError("symlink_in_go_module")
            selected[str(relative)] = path.read_bytes()
    go_mod = selected["go.mod"]
    if b"replace " in go_mod or b"\nexclude " in go_mod:
        raise ValueError("source_override_in_release")
    if not go_mod.startswith(("module " + PREFIX + module_path + "\n").encode()):
        raise ValueError("wrong_go_module_identity")
    if module == "sdkcore" and GO_REQUIRE_RE.search(go_mod):
        raise ValueError("unexpected_go_sdkcore_dependency")
    return selected


def archive(version: str, module: str = "observability") -> bytes:
    go_module, _ = identity(version, module)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as z:
        for name, data in files(module).items():
            info = zipfile.ZipInfo(f"{go_module}@v{version}/{name}", (1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            z.writestr(info, data)
    return out.getvalue()


def verify(version: str, path: Path, module: str = "observability") -> None:
    # Compare file contents too: a checksum alone can authenticate the wrong module.
    go_module, _ = identity(version, module)
    expected = {f"{go_module}@v{version}/{name}": data for name, data in files(module).items()}
    with zipfile.ZipFile(path) as z:
        if len(z.namelist()) != len(expected) or set(z.namelist()) != set(expected):
            raise ValueError("go_archive_inventory_mismatch")
        if any(z.read(name) != data for name, data in expected.items()):
            raise ValueError("go_archive_source_mismatch")


def build(version: str, directory: Path, module: str = "observability") -> Path:
    identity(version, module)
    directory.mkdir(parents=True, exist_ok=True)
    name = f"{module}-go-v{version}.zip"
    path = directory / name
    with path.open("xb") as f:
        f.write(archive(version, module))
    verify(version, path, module)
    return path


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, text=True, capture_output=True,
                          check=True, timeout=60).stdout.strip()


def preflight(version: str, *, allow_existing_sha: str | None = None, module: str = "observability") -> bool:
    module_path = resolve_module_path(module)
    _, tag = identity(version, module)
    files(module)
    if git("status", "--porcelain", "--", module_path):
        raise ValueError("uncommitted_go_module")
    git("merge-base", "--is-ancestor", "HEAD", "origin/main")
    # Authentication/network failures raise; they are never interpreted as absence.
    refs = git("ls-remote", "--tags", "origin", "refs/tags/" + module_path + "/v*")
    requested = tuple(map(int, version.split(".")))
    targets: dict[str, str] = {}
    peeled: dict[str, str] = {}
    for line in refs.splitlines():
        parts = line.split()
        if len(parts) < 2:
            continue
        obj_sha, ref = parts[0], parts[1]
        if ref.endswith("^{}"):
            peeled[ref[:-3]] = obj_sha
        else:
            targets[ref] = obj_sha

    tag_already_matches = False
    for ref, obj_sha in targets.items():
        target_sha = peeled.get(ref, obj_sha)
        published = ref.removeprefix("refs/tags/" + module_path + "/v")
        if ref == "refs/tags/" + tag:
            if allow_existing_sha is not None and target_sha == allow_existing_sha:
                tag_already_matches = True
            else:
                raise ValueError("go_module_tag_exists")
        if SEMVER.fullmatch(published) and tuple(map(int, published.split("."))) > requested:
            raise ValueError("newer_go_module_exists")
    return tag_already_matches


def publish(version: str, path: Path, module: str = "observability") -> None:
    verify(version, path, module)
    _, tag = identity(version, module)
    sha = git("rev-parse", "HEAD")
    if git("rev-parse", "refs/tags/v" + version + "^{commit}") != sha:
        raise ValueError("go_tag_must_match_sdk_release")
    if module == "observability":
        tag_matches = preflight(version, allow_existing_sha=sha)
    else:
        tag_matches = preflight(version, allow_existing_sha=sha, module=module)
    if tag_matches:
        return
    # Atomic creation at GitHub rejects a racing publisher even at the same SHA.
    # No force update, tag deletion or 'skip duplicate'. No locally-generated code.
    subprocess.run(["gh", "api", "repos/onenexus-team/onenexus-sdks/git/refs",
                    "--method", "POST", "-f", "ref=refs/tags/" + tag, "-f", "sha=" + sha],
                   cwd=ROOT, check=True, capture_output=True, text=True, timeout=60)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["build", "verify", "preflight", "publish"])
    parser.add_argument("--version", required=True)
    parser.add_argument("--module", default="observability", choices=[*MODULES.keys(), "all"])
    parser.add_argument("--directory", type=Path)
    parser.add_argument("--archive", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "preflight":
            targets = list(MODULES.keys()) if args.module == "all" else [args.module]
            for mod in targets:
                preflight(args.version, module=mod)
        else:
            if args.module == "all":
                parser.error("--module all is only valid for preflight")
            if args.command == "build":
                if args.directory is None:
                    parser.error("--directory required")
                print(build(args.version, args.directory.resolve(), module=args.module))
            else:
                if args.archive is None:
                    parser.error("--archive required")
                if args.command == "verify":
                    verify(args.version, args.archive.resolve(), module=args.module)
                else:
                    publish(args.version, args.archive.resolve(), module=args.module)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
        raise SystemExit("Go release operation failed; inspect tag before retrying") from None
