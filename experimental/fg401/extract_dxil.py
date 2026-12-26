#!/usr/bin/env python3
"""Find the pinned FG 4.0.1 DXIL set in a local AMD provider DLL.

This is an offline input inventory for a native Metal port. It does not
translate or execute shaders, and it never modifies the provider DLL.
"""

import argparse
import hashlib
import json
from pathlib import Path
import struct


def dxbc_at(data: bytes, start: int) -> bytes | None:
    if start + 36 > len(data) or data[start:start + 4] != b"DXBC":
        return None
    size, chunks = struct.unpack_from("<II", data, start + 24)
    if not 36 <= size <= len(data) - start or not 1 <= chunks <= 64:
        return None
    if 32 + 4 * chunks > size:
        return None
    for offset in struct.unpack_from(f"<{chunks}I", data, start + 32):
        if offset + 8 > size:
            return None
        length = struct.unpack_from("<I", data, start + offset + 4)[0]
        if offset + 8 + length > size:
            return None
    return data[start:start + size]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("provider", type=Path, help="local amd_fidelityfx_framegeneration_dx12.dll")
    parser.add_argument("--output-dir", type=Path,
                        help="optional ignored scratch directory for the 78 DXBC files")
    args = parser.parse_args()
    manifest = json.loads(Path(__file__).with_name("shader_manifest.json").read_text())
    provider = args.provider.read_bytes()
    provider_hash = hashlib.sha256(provider).hexdigest()
    if provider_hash != manifest["provider_sha256"]:
        parser.error(f"unrecognized provider SHA-256 {provider_hash}")

    expected = {row["sha256"]: row for row in manifest["shaders"]}
    if len(expected) != 78 or len({row["id"] for row in expected.values()}) != 78:
        parser.error("invalid pinned shader manifest")
    found: dict[str, bytes] = {}
    position = 0
    candidates = 0
    while (position := provider.find(b"DXBC", position)) >= 0:
        blob = dxbc_at(provider, position)
        position += 4
        if blob is None:
            continue
        candidates += 1
        digest = hashlib.sha256(blob).hexdigest()
        row = expected.get(digest)
        if row is None:
            continue
        if len(blob) != row["bytes"]:
            parser.error(f"size mismatch for shader {row['id']}")
        if digest in found:
            parser.error(f"duplicate shader {row['id']}")
        found[digest] = blob
    missing = sorted(row["id"] for digest, row in expected.items() if digest not in found)
    if missing:
        parser.error(f"missing pinned shaders {missing}")

    if args.output_dir is not None:
        args.output_dir.mkdir(parents=True, exist_ok=False)
        for digest, row in expected.items():
            (args.output_dir / f"shader-{row['id']:03d}.dxbc").write_bytes(found[digest])
    print(f"FG401_DXIL_INVENTORY provider={provider_hash} "
          f"containers={candidates} matched={len(found)} "
          f"shader_bytes={sum(map(len, found.values()))} "
          f"output={args.output_dir or 'verify-only'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
