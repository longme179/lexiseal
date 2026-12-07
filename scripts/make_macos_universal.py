#!/usr/bin/env python3
"""Pack darwin/amd64 and darwin/arm64 Mach-O binaries into an Apple Universal Fat Binary."""

from __future__ import annotations

import struct
import sys
from pathlib import Path

FAT_MAGIC = 0xCAFEBABE
CPU_TYPE_X86_64 = 0x01000007
CPU_SUBTYPE_X86_64_ALL = 3
CPU_TYPE_ARM64 = 0x0100000C
CPU_SUBTYPE_ARM64_ALL = 0
ALIGN_POW = 14  # 2^14 = 16384 bytes (Apple Silicon page size)
PAGE_SIZE = 1 << ALIGN_POW


def align_up(value: int, alignment: int = PAGE_SIZE) -> int:
    return (value + alignment - 1) & ~(alignment - 1)


def build_universal(amd64_path: Path, arm64_path: Path, out_path: Path) -> None:
    amd64_bytes = amd64_path.read_bytes()
    arm64_bytes = arm64_path.read_bytes()

    header_size = 8 + 2 * 20  # fat_header (8) + 2 * fat_arch (20 each)
    offset_amd64 = align_up(header_size)
    offset_arm64 = align_up(offset_amd64 + len(amd64_bytes))

    with out_path.open("wb") as fh:
        # fat_header: magic (uint32 BE), nfat_arch (uint32 BE)
        fh.write(struct.pack(">II", FAT_MAGIC, 2))
        # fat_arch 1: x86_64
        fh.write(
            struct.pack(
                ">IIIII",
                CPU_TYPE_X86_64,
                CPU_SUBTYPE_X86_64_ALL,
                offset_amd64,
                len(amd64_bytes),
                ALIGN_POW,
            )
        )
        # fat_arch 2: arm64
        fh.write(
            struct.pack(
                ">IIIII",
                CPU_TYPE_ARM64,
                CPU_SUBTYPE_ARM64_ALL,
                offset_arm64,
                len(arm64_bytes),
                ALIGN_POW,
            )
        )

        # Pad to offset_amd64 and write amd64 slice
        fh.write(b"\x00" * (offset_amd64 - fh.tell()))
        fh.write(amd64_bytes)

        # Pad to offset_arm64 and write arm64 slice
        fh.write(b"\x00" * (offset_arm64 - fh.tell()))
        fh.write(arm64_bytes)

    out_path.chmod(0o755)
    print(f"Created Universal Mach-O binary: {out_path} ({out_path.stat().st_size} bytes)")


def main() -> None:
    root = Path(__file__).resolve().parent.parent
    dist = root / "dist"
    amd64 = Path(sys.argv[1]) if len(sys.argv) > 1 else dist / "lexiseal-darwin-amd64"
    arm64 = Path(sys.argv[2]) if len(sys.argv) > 2 else dist / "lexiseal-darwin-arm64"
    out = Path(sys.argv[3]) if len(sys.argv) > 3 else dist / "lexiseal-darwin-universal"
    build_universal(amd64, arm64, out)


if __name__ == "__main__":
    main()
