#!/usr/bin/env python3
"""Reject mismatched SDK versions or a reintroduced contract dependency before upload."""

import argparse
import base64
import csv
from email.parser import BytesParser
import hashlib
import io
import json
import os
from pathlib import Path
import re
import tarfile
import xml.etree.ElementTree as ET
import zipfile

DEFAULT_RELEASE_BASE_URL = (
    "https://github.com/onenexus-team/onenexus-sdks/releases/download"
)

EXPECTED = {
    "python": (
        "onenexus_sdk_core",
        "onenexus_cas_client",
        "onenexus_chronicle_client",
        "onenexus_boto3",
        "nexusai",
    ),
    "typescript": ("sdk-core", "cas-client", "chronicle-client"),
    "dotnet": (
        "OneNexus.Sdk.Core",
        "OneNexus.Sdk.Cas",
        "OneNexus.Sdk.Chronicle",
        "OneNexus.Sdk.MLOps",
    ),
    "go": ("sdkcore",),
}

NEXUSAI_PINNED_DEPS = (
    ("onenexus-sdk-core", "onenexus_sdk_core"),
    ("onenexus-cas-client", "onenexus_cas_client"),
)


def _record_digest(data: bytes) -> str:
    digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=")
    return f"sha256={digest.decode('ascii')}"


def _verify_wheel_record(z: zipfile.ZipFile, version: str, package: str) -> None:
    record_name = f"{package}-{version}.dist-info/RECORD"
    if record_name not in z.namelist():
        raise ValueError("python_wheel_record_mismatch")
    rows = list(csv.reader(io.StringIO(z.read(record_name).decode("utf-8"))))
    recorded: dict[str, tuple[str, str]] = {}
    for row in rows:
        if len(row) != 3:
            raise ValueError("python_wheel_record_mismatch")
        recorded[row[0]] = (row[1], row[2])
    members = set(z.namelist())
    if set(recorded) != members:
        raise ValueError("python_wheel_record_mismatch")
    for member in members:
        digest, size = recorded[member]
        if member == record_name:
            if digest != "" or size != "":
                raise ValueError("python_wheel_record_mismatch")
            continue
        data = z.read(member)
        if digest != _record_digest(data) or size != str(len(data)):
            raise ValueError("python_wheel_record_mismatch")


def verify(language, version, directory):
    if not re.fullmatch(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)", version):
        raise ValueError("invalid_sdk_version")
    root = Path(directory)
    expected = {
        "python": {f"{n}-{version}-py3-none-any.whl" for n in EXPECTED["python"]},
        "typescript": {
            f"onenexus-team-{n}-{version}.tgz" for n in EXPECTED["typescript"]
        },
        "dotnet": {f"{n}.{version}.nupkg" for n in EXPECTED["dotnet"]},
        "go": {f"{n}-go-v{version}.zip" for n in EXPECTED["go"]},
    }[language]
    if {p.name for p in root.iterdir()} != expected:
        raise ValueError("unexpected_sdk_artifact_inventory")
    release_base_url = os.environ.get(
        "ONENEXUS_RELEASE_BASE_URL", DEFAULT_RELEASE_BASE_URL
    ).rstrip("/")
    for name in expected:
        path = root / name
        if language == "python":
            expected_package = name.removesuffix(f"-{version}-py3-none-any.whl")
            with zipfile.ZipFile(path) as z:
                (metadata,) = [
                    n for n in z.namelist() if n.endswith(".dist-info/METADATA")
                ]
                m = BytesParser().parsebytes(z.read(metadata))
                normalized_name = re.sub(r"[-_.]+", "_", m["Name"] or "").lower()
                if (
                    m["Version"] != version
                    or normalized_name != expected_package
                    or metadata != f"{expected_package}-{version}.dist-info/METADATA"
                ):
                    raise ValueError("python_sdk_version_or_name_mismatch")
                requires_dist = [x.strip() for x in m.get_all("Requires-Dist", [])]
                if any(
                    "log-contract" in x.lower() or "log_contract" in x.lower()
                    for x in requires_dist
                ):
                    raise ValueError("separate_contract_dependency")
                if expected_package == "nexusai":
                    names = set(z.namelist())
                    if "nexusai/py.typed" not in names:
                        raise ValueError("missing_nexusai_py_typed")
                    if "nexusai/rpc_training.py" in names or "nexusai/storage.py" in names:
                        raise ValueError("unexpected_legacy_nexusai_module")
                    for dep_name, wheel_prefix in NEXUSAI_PINNED_DEPS:
                        sibling = f"{wheel_prefix}-{version}-py3-none-any.whl"
                        sibling_sha = hashlib.sha256((root / sibling).read_bytes()).hexdigest()
                        expected_req = (
                            f"{dep_name} @ {release_base_url}/v{version}/{sibling}"
                            f"#sha256={sibling_sha}"
                        )
                        if expected_req not in requires_dist:
                            raise ValueError("nexusai_dependency_pin_mismatch")
                    _verify_wheel_record(z, version, "nexusai")
                elif expected_package == "onenexus_chronicle_client":
                    names = set(z.namelist())
                    if "onenexus_chronicle_client/py.typed" not in names:
                        raise ValueError("missing_chronicle_py_typed")
                    if f"onenexus-sdk-core>={version}" not in requires_dist:
                        raise ValueError("chronicle_core_dependency_pin_mismatch")
                    _verify_wheel_record(z, version, "onenexus_chronicle_client")
        elif language == "typescript":
            with tarfile.open(path) as t:
                m = json.load(t.extractfile("package/package.json"))
            if m["version"] != version or m[
                "name"
            ] != "@onenexus-team/" + name.removeprefix("onenexus-team-").removesuffix(
                f"-{version}.tgz"
            ):
                raise ValueError("npm_sdk_version_or_name_mismatch")
            if any("log-contract" in n for n in m.get("dependencies", {})):
                raise ValueError("separate_contract_dependency")
        elif language == "dotnet":
            with zipfile.ZipFile(path) as z:
                (nuspec,) = [n for n in z.namelist() if n.endswith(".nuspec")]
                m = ET.fromstring(z.read(nuspec))
            if (
                m.findtext(".//{*}version") != version
                or m.findtext(".//{*}id") != name.removesuffix(f".{version}.nupkg")
            ):
                raise ValueError("nuget_sdk_version_or_name_mismatch")
            package = m.findtext(".//{*}id")
            dependencies = {
                d.attrib["id"]: d.attrib["version"] for d in m.findall(".//{*}dependency")
            }
            if package in {"OneNexus.Sdk.Cas", "OneNexus.Sdk.Chronicle", "OneNexus.Sdk.MLOps"}:
                if dependencies.get("OneNexus.Sdk.Core") != f"[{version}]":
                    raise ValueError("client_requires_exact_core_version")
            if package == "OneNexus.Sdk.Core":
                for dep, constraint in dependencies.items():
                    if (
                        dep.startswith(("Microsoft.Kiota.", "Microsoft.IdentityModel."))
                        and constraint.startswith("[")
                        and "," not in constraint
                    ):
                        raise ValueError("external_sdk_dependency_pinned_exactly")
            if any(
                "logcontract" in n.attrib.get("id", "").lower()
                for n in m.findall(".//{*}dependency")
            ):
                raise ValueError("separate_contract_dependency")
        else:
            module_name = name.removesuffix(f"-go-v{version}.zip")
            prefix = (
                f"github.com/onenexus-team/onenexus-sdks/go/packages/{module_name}@v{version}/"
            )
            with zipfile.ZipFile(path) as z:
                if any(not n.startswith(prefix) for n in z.namelist()):
                    raise ValueError("go_sdk_version_mismatch")
                mod = z.read(prefix + "go.mod").decode()
                if "contracts/log-correlation" in mod or "\nreplace " in mod:
                    raise ValueError("separate_contract_dependency")
                if module_name == "sdkcore":
                    if re.search(r"(?m)^\s*require(?:\s|\()", mod):
                        raise ValueError("unexpected_go_sdkcore_dependency")
    return len(expected)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("language", choices=EXPECTED)
    p.add_argument("version")
    p.add_argument("directory", type=Path)
    args = p.parse_args()
    print(
        f"PASS: {verify(args.language, args.version, args.directory)} {args.language} SDK artifacts at {args.version}"
    )
