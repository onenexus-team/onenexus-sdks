#!/usr/bin/env python3
"""Pin nexusai wheel's internal SDK dependencies to same-release wheel URLs and SHA-256 digests."""

from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import io
import os
from pathlib import Path
import re
import tempfile
import zipfile

DEFAULT_RELEASE_BASE_URL = (
    "https://github.com/onenexus-team/onenexus-sdks/releases/download"
)
SEMVER_RE = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
PINNED_DEPENDENCIES: tuple[tuple[str, str], ...] = (
    ("onenexus-sdk-core", "onenexus_sdk_core"),
    ("onenexus-cas-client", "onenexus_cas_client"),
)


def _sha256_hex(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _record_digest(data: bytes) -> str:
    digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=")
    return f"sha256={digest.decode('ascii')}"


def expected_requires_dist(
    version: str,
    dist_dir: Path,
    release_base_url: str | None = None,
) -> dict[str, str]:
    if not SEMVER_RE.fullmatch(version):
        raise ValueError("invalid_sdk_version")
    base = (
        release_base_url
        or os.environ.get("ONENEXUS_RELEASE_BASE_URL")
        or DEFAULT_RELEASE_BASE_URL
    ).rstrip("/")
    expected: dict[str, str] = {}
    for package_name, wheel_prefix in PINNED_DEPENDENCIES:
        wheel_name = f"{wheel_prefix}-{version}-py3-none-any.whl"
        wheel_path = dist_dir / wheel_name
        if not wheel_path.is_file():
            raise FileNotFoundError(f"Missing sibling wheel: {wheel_path}")
        digest = _sha256_hex(wheel_path)
        expected[package_name] = (
            f"{package_name} @ {base}/v{version}/{wheel_name}#sha256={digest}"
        )
    return expected


def _rewrite_metadata(raw_metadata: bytes, replacements: dict[str, str]) -> bytes:
    text = raw_metadata.decode("utf-8")
    crlf_idx = text.find("\r\n\r\n")
    lf_idx = text.find("\n\n")
    if crlf_idx != -1 and (lf_idx == -1 or crlf_idx < lf_idx):
        newline = "\r\n"
        header_text, body = text.split("\r\n\r\n", 1)
        has_body = True
    elif lf_idx != -1:
        newline = "\n"
        header_text, body = text.split("\n\n", 1)
        has_body = True
    else:
        newline = "\r\n" if "\r\n" in text else "\n"
        header_text, body = text, ""
        has_body = False

    matched: dict[str, int] = {name: 0 for name in replacements}
    new_lines: list[str] = []
    for line in header_text.split(newline):
        if line.startswith("Requires-Dist:"):
            value = line.split(":", 1)[1].strip()
            if value in replacements:
                matched[value] += 1
                new_lines.append(f"Requires-Dist: {replacements[value]}")
                continue
        new_lines.append(line)

    for name, count in matched.items():
        if count != 1:
            raise ValueError(
                f"Expected exactly 1 bare Requires-Dist entry for {name}, found {count}"
            )

    rebuilt = newline.join(new_lines)
    if has_body:
        rebuilt = f"{rebuilt}{newline}{newline}{body}"
    return rebuilt.encode("utf-8")


def _rewrite_record(raw_record: bytes, metadata_name: str, new_metadata: bytes) -> bytes:
    rows = list(csv.reader(io.StringIO(raw_record.decode("utf-8"))))
    updated = 0
    for row in rows:
        if row and row[0] == metadata_name:
            row[:] = [metadata_name, _record_digest(new_metadata), str(len(new_metadata))]
            updated += 1
    if updated != 1:
        raise ValueError(
            f"Expected exactly 1 RECORD entry for {metadata_name}, found {updated}"
        )
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\n").writerows(rows)
    return buf.getvalue().encode("utf-8")


def _clone_zipinfo(source: zipfile.ZipInfo) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(source.filename, date_time=source.date_time)
    info.compress_type = source.compress_type
    info.external_attr = source.external_attr
    info.create_system = source.create_system
    info.flag_bits = source.flag_bits
    return info


def _rewrite_wheel_metadata(
    wheel_path: Path,
    dist_info_prefix: str,
    replacements: dict[str, str],
    missing_error: str,
) -> Path:
    metadata_name = f"{dist_info_prefix}METADATA"
    record_name = f"{dist_info_prefix}RECORD"

    with zipfile.ZipFile(wheel_path, "r") as src:
        names = set(src.namelist())
        if metadata_name not in names or record_name not in names:
            raise ValueError(missing_error)
        new_metadata = _rewrite_metadata(src.read(metadata_name), replacements)
        new_record = _rewrite_record(src.read(record_name), metadata_name, new_metadata)

        fd, tmp_name = tempfile.mkstemp(
            dir=wheel_path.parent, prefix=f".{wheel_path.name}.", suffix=".tmp"
        )
        os.close(fd)
        tmp_path = Path(tmp_name)
        try:
            with zipfile.ZipFile(tmp_path, "w") as dst:
                for info in src.infolist():
                    if info.filename == metadata_name:
                        dst.writestr(_clone_zipinfo(info), new_metadata)
                    elif info.filename == record_name:
                        dst.writestr(_clone_zipinfo(info), new_record)
                    else:
                        dst.writestr(_clone_zipinfo(info), src.read(info.filename))
            os.replace(tmp_path, wheel_path)
        except BaseException:
            tmp_path.unlink(missing_ok=True)
            raise
    return wheel_path


def pin_wheel(
    version: str,
    dist_dir: Path,
    release_base_url: str | None = None,
) -> Path:
    replacements = expected_requires_dist(version, dist_dir, release_base_url)
    wheel_path = dist_dir / f"nexusai-{version}-py3-none-any.whl"
    if not wheel_path.is_file():
        raise FileNotFoundError(f"Missing nexusai wheel: {wheel_path}")
    return _rewrite_wheel_metadata(
        wheel_path,
        f"nexusai-{version}.dist-info/",
        replacements,
        "nexusai_wheel_missing_metadata_or_record",
    )


def pin_chronicle_wheel(version: str, dist_dir: Path) -> Path:
    """Require at least the matching SDK Core release version on the Chronicle wheel."""
    if not SEMVER_RE.fullmatch(version):
        raise ValueError("invalid_sdk_version")
    wheel_path = dist_dir / f"onenexus_chronicle_client-{version}-py3-none-any.whl"
    if not wheel_path.is_file():
        raise FileNotFoundError(f"Missing chronicle wheel: {wheel_path}")
    return _rewrite_wheel_metadata(
        wheel_path,
        f"onenexus_chronicle_client-{version}.dist-info/",
        {"onenexus-sdk-core": f"onenexus-sdk-core>={version}"},
        "chronicle_wheel_missing_metadata_or_record",
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True)
    parser.add_argument("--dist-dir", type=Path, required=True)
    parser.add_argument("--release-base-url", default=None)
    args = parser.parse_args()
    dist_dir = args.dist_dir.resolve()
    pinned = pin_wheel(args.version, dist_dir, args.release_base_url)
    pinned_chronicle = pin_chronicle_wheel(args.version, dist_dir)
    print(
        f"Pinned internal SDK dependencies in {pinned.name} and {pinned_chronicle.name} for v{args.version}"
    )


if __name__ == "__main__":
    main()
