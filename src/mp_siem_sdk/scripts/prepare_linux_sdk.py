"""Package the official Windows MP SIEM SDK for the proven Linux compatibility runtime.

The compiler remains the official managed rcc payload. Its Windows ReadyToRun code is disabled at
execution so .NET 10 uses the embedded IL. The native official normalizer-cli.exe runs under Wine.
This script performs packaging only; it does not parse or interpret XP formulas.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import shutil
import struct
import tarfile
import zlib

CLI_PREFIX = "packages/evt-sdk/release-siem-28-0/1.1.3007/cli/"
TAXONOMY_PREFIX = "packages/taxonomy/release-28.0/28.0.904/"
RCC_MEMBER = f"{CLI_PREFIX}rcc.exe"
NORMALIZER_MEMBER = f"{CLI_PREFIX}normalizer-cli.exe"
TAXONOMY_MEMBER = f"{TAXONOMY_PREFIX}taxonomy.json"
BUNDLE_SIGNATURE = bytes.fromhex("8b1202b96a612038727b930214d7a03213f5b9e6efae3318ee3b2dce24b36aae")
MAX_RCC_BYTES = 32 * 1024 * 1024


def _sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _safe_relative(name: str, prefix: str) -> PurePosixPath:
    relative = PurePosixPath(name[len(prefix):])
    if not relative.parts or relative.is_absolute() or ".." in relative.parts:
        raise ValueError(f"unsafe_sdk_archive_path:{name}")
    return relative


def _copy_member(archive: tarfile.TarFile, member: tarfile.TarInfo, destination: Path) -> None:
    source = archive.extractfile(member)
    if source is None:
        raise ValueError(f"unreadable_sdk_archive_member:{member.name}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with source, destination.open("xb") as target:
        shutil.copyfileobj(source, target, length=1024 * 1024)


def _read_string(data: bytes, cursor: int) -> tuple[str, int]:
    length = 0
    shift = 0
    while True:
        if cursor >= len(data) or shift > 35:
            raise ValueError("invalid_rcc_bundle_string")
        value = data[cursor]
        cursor += 1
        length |= (value & 0x7F) << shift
        if not value & 0x80:
            break
        shift += 7
    end = cursor + length
    if end > len(data):
        raise ValueError("invalid_rcc_bundle_string_length")
    return data[cursor:end].decode("utf-8"), end


def _bounded_chunk(data: bytes, offset: int, size: int) -> bytes:
    if offset < 0 or size < 0 or offset + size > len(data):
        raise ValueError("invalid_rcc_bundle_bounds")
    return data[offset:offset + size]


def _extract_rcc_bundle(data: bytes, output: Path) -> int:
    marker = data.find(BUNDLE_SIGNATURE)
    if marker < 8:
        raise ValueError("rcc_bundle_marker_not_found")
    header_offset = struct.unpack_from("<Q", data, marker - 8)[0]
    _bounded_chunk(data, header_offset, 12)
    major, minor, count = struct.unpack_from("<IIi", data, header_offset)
    if (major, minor) != (6, 0) or not 0 < count < 10000:
        raise ValueError(f"unsupported_rcc_bundle:{major}.{minor}:{count}")
    cursor = header_offset + 12
    _, cursor = _read_string(data, cursor)
    _bounded_chunk(data, cursor, 40)
    cursor += 40
    for _ in range(count):
        _bounded_chunk(data, cursor, 25)
        offset, size, compressed_size = struct.unpack_from("<QQQ", data, cursor)
        cursor += 24
        file_type = data[cursor]
        cursor += 1
        relative_name, cursor = _read_string(data, cursor)
        relative = PurePosixPath(relative_name)
        if relative.is_absolute() or ".." in relative.parts or not relative.parts:
            raise ValueError(f"unsafe_rcc_bundle_path:{relative_name}")
        if file_type == 2:
            raise ValueError(f"unsupported_rcc_native_binary:{relative_name}")
        stored_size = compressed_size or size
        payload = _bounded_chunk(data, offset, stored_size)
        if compressed_size:
            try:
                payload = zlib.decompress(payload, -zlib.MAX_WBITS)
            except zlib.error:
                payload = zlib.decompress(payload)
        if len(payload) != size:
            raise ValueError(f"invalid_rcc_bundle_file_size:{relative_name}")
        destination = output.joinpath(*relative.parts)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(payload)
    if not (output / "rcc.dll").is_file():
        raise ValueError("rcc_managed_entrypoint_not_found")
    return count


def _wrappers(archive_hash: str) -> dict[str, str]:
    identity = f"# Official SDK archive SHA-256: {archive_hash}\n"
    rcc = """#!/usr/bin/env bash
set -euo pipefail
export DOTNET_ROOT=/opt/dotnet
export DOTNET_ReadyToRun=0
export COMPlus_ReadyToRun=0
exec /opt/dotnet/dotnet /opt/mp-siem/sdk-baked/rcc/rcc.dll "$@"
"""
    normalizer = r"""#!/usr/bin/env bash
set -euo pipefail

windows_path() {
    local path="$1"
    printf 'Z:%s' "${path//\//\\}"
}

args=()
for arg in "$@"; do
    case "$arg" in
        --not-norm=/*)
            path="${arg#--not-norm=}"
            args+=("--not-norm=$(windows_path "$path")")
            ;;
        /*)
            args+=("$(windows_path "$arg")")
            ;;
        *)
            args+=("$arg")
            ;;
    esac
done

exec /usr/lib/wine/wine64 /opt/mp-siem/sdk-baked/cli/normalizer-cli.exe "${args[@]}"
"""
    return {
        "rcc": rcc.replace("#!/usr/bin/env bash\n", f"#!/usr/bin/env bash\n{identity}", 1),
        "normalizer-cli": normalizer.replace("#!/usr/bin/env bash\n", f"#!/usr/bin/env bash\n{identity}", 1),
    }


def prepare(archive_path: Path, output: Path) -> dict[str, object]:
    archive_hash = _sha256(archive_path)
    output.mkdir(parents=True, exist_ok=False)
    found: set[str] = set()
    rcc_count = 0
    with tarfile.open(archive_path, mode="r:gz") as archive:
        members = {member.name: member for member in archive.getmembers() if member.isfile()}
        for required in (RCC_MEMBER, NORMALIZER_MEMBER, TAXONOMY_MEMBER):
            if required not in members:
                raise ValueError(f"required_sdk_member_not_found:{required}")
        for name, member in members.items():
            if name.startswith(CLI_PREFIX) and name != RCC_MEMBER:
                relative = _safe_relative(name, CLI_PREFIX)
                _copy_member(archive, member, output / "cli" / Path(*relative.parts))
                found.add(name)
            elif name.startswith(TAXONOMY_PREFIX):
                relative = _safe_relative(name, TAXONOMY_PREFIX)
                _copy_member(archive, member, output / "taxonomy" / Path(*relative.parts))
                found.add(name)
        rcc_source = archive.extractfile(members[RCC_MEMBER])
        if rcc_source is None:
            raise ValueError("unreadable_sdk_archive_member:rcc.exe")
        with rcc_source:
            rcc_data = rcc_source.read(MAX_RCC_BYTES + 1)
        if len(rcc_data) > MAX_RCC_BYTES:
            raise ValueError("rcc_bundle_too_large")
        rcc_count = _extract_rcc_bundle(rcc_data, output / "rcc")

    for name, content in _wrappers(archive_hash).items():
        wrapper = output / "bin" / name
        wrapper.parent.mkdir(parents=True, exist_ok=True)
        wrapper.write_text(content, encoding="utf-8", newline="\n")
        wrapper.chmod(0o755)
    manifest: dict[str, object] = {
        "archive": archive_path.name,
        "archive_sha256": archive_hash,
        "syntax_version": "28.0",
        "taxonomy_version": "28.0.904",
        "evt_sdk_version": "1.1.3007",
        "rcc_bundle_files": rcc_count,
        "cli_files": len(found),
        "rcc_sha256": _sha256(output / "rcc" / "rcc.dll"),
        "normalizer_cli_sha256": _sha256(output / "cli" / "normalizer-cli.exe"),
        "taxonomy_sha256": _sha256(output / "taxonomy" / "taxonomy.json"),
        "runtime": {
            "rcc": "official managed payload on .NET 10 Linux with ReadyToRun disabled",
            "normalizer": "official native Windows x64 payload on Wine",
            "external_acceptance": "not_run",
        },
    }
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("output", type=Path)
    arguments = parser.parse_args()
    manifest = prepare(arguments.archive, arguments.output)
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
