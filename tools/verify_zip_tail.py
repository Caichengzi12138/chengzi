"""Mirror of the FileHandle-based ZipExtractor: searches only a tail window for
the EOCD, then seeks absolute offsets, exactly like the Swift version.

The earlier verify_zip_logic.py worked on the whole file in memory, so it could
not catch an off-by-one in the tail-window arithmetic. This one can.
"""

from __future__ import annotations

import struct
import sys
import zlib
from pathlib import Path

TAIL_WINDOW = 22 + 65535 + 56 + 20


def u16(b, i):
    return struct.unpack_from("<H", b, i)[0]


def u32(b, i):
    return struct.unpack_from("<I", b, i)[0]


def u64(b, i):
    return struct.unpack_from("<Q", b, i)[0]


def run(path: Path, extract_to: Path | None = None):
    fh = open(path, "rb")
    fh.seek(0, 2)
    file_size = fh.tell()
    assert file_size > 22, "too small"

    tail_start = max(0, file_size - TAIL_WINDOW)
    fh.seek(tail_start)
    tail = fh.read(file_size - tail_start)

    eocd = -1
    i = len(tail) - 22
    while i >= 0:
        if u32(tail, i) == 0x06054B50:
            eocd = i
            break
        i -= 1
    assert eocd >= 0, "no EOCD in tail window"

    entry_count = u16(tail, eocd + 10)
    cen_size = u32(tail, eocd + 12)
    cen_offset = u32(tail, eocd + 16)

    if eocd >= 20 and u32(tail, eocd - 20) == 0x07064B50:
        z64 = u64(tail, eocd - 20 + 8)          # absolute file offset
        if 0 < z64 and z64 + 56 <= file_size:
            fh.seek(z64)
            rec = fh.read(56)
            if len(rec) >= 56 and u32(rec, 0) == 0x06064B50:
                entry_count = u64(rec, 32)
                cen_size = u64(rec, 40)
                cen_offset = u64(rec, 48)

    assert entry_count > 0
    assert cen_offset > 0 and cen_offset + cen_size <= file_size, "cen out of range"

    fh.seek(cen_offset)
    cen = fh.read(cen_size)
    assert len(cen) == cen_size, "short central directory"

    methods = {}
    wrote = 0
    total_bytes = 0
    cursor = 0
    non_ascii = 0

    for idx in range(entry_count):
        assert cursor + 46 <= len(cen), f"entry {idx} header out of range"
        assert u32(cen, cursor) == 0x02014B50, f"entry {idx} bad sig"

        method = u16(cen, cursor + 10)
        comp = u32(cen, cursor + 20)
        uncomp = u32(cen, cursor + 24)
        name_len = u16(cen, cursor + 28)
        extra_len = u16(cen, cursor + 30)
        comment_len = u16(cen, cursor + 32)
        local_off = u32(cen, cursor + 42)
        name = cen[cursor + 46: cursor + 46 + name_len].decode("utf-8")
        assert len(name.encode()) == name_len, f"{name}: byte length mismatch"
        if any(ord(c) > 127 for c in name):
            non_ascii += 1

        methods[method] = methods.get(method, 0) + 1
        cursor += 46 + name_len + extra_len + comment_len

        if name.endswith("/"):
            continue

        assert u32_from(fh, local_off) == 0x04034B50, f"{name}: bad local sig"
        fh.seek(local_off)
        loc = fh.read(30)
        data_start = local_off + 30 + u16(loc, 26) + u16(loc, 28)
        assert data_start + comp <= file_size, f"{name}: data past EOF"

        fh.seek(data_start)
        raw = fh.read(comp)
        assert len(raw) == comp, f"{name}: short read"

        if method == 0:
            out = raw
        elif method == 8:
            out = zlib.decompress(raw, -15)
        else:
            raise AssertionError(f"{name}: method {method}")
        assert len(out) == uncomp, f"{name}: {len(out)} != {uncomp}"

        total_bytes += uncomp
        wrote += 1

        if extract_to is not None:
            dest = extract_to / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(out)

    fh.close()
    return {
        "entries": entry_count,
        "files": wrote,
        "methods": methods,
        "bytes": total_bytes,
        "non_ascii": non_ascii,
    }


def u32_from(fh, off):
    fh.seek(off)
    b = fh.read(4)
    return u32(b, 0)


if __name__ == "__main__":
    p = Path(sys.argv[1])
    out = Path(sys.argv[2]) if len(sys.argv) > 2 else None
    r = run(p, out)
    print(f"条目 {r['entries']} / 实际文件 {r['files']}")
    print(f"压缩方式 {r['methods']}")
    print(f"解压总量 {r['bytes']/1048576:.1f} MB，非 ASCII 文件名 {r['non_ascii']} 个")
    print("尾部窗口 + FileHandle 偏移计算全部正确")
