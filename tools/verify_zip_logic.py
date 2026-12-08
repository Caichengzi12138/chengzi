"""Mirror of ZipExtractor.swift's parsing logic, used to prove the format
assumptions against a real zip before trusting the Swift build in CI.

It walks the central directory exactly the way the Swift code does (EOCD scan,
central header fields, local-header name/extra lengths, method 0/8) and reports
anything the Swift version would choke on.
"""

from __future__ import annotations

import struct
import sys
import zipfile
import zlib
from pathlib import Path


def u16(b, i):
    return struct.unpack_from("<H", b, i)[0]


def u32(b, i):
    return struct.unpack_from("<I", b, i)[0]


def u64(b, i):
    return struct.unpack_from("<Q", b, i)[0]


def parse(path: Path):
    data = path.read_bytes()
    n = len(data)

    # 1. EOCD, scanning backwards the way the Swift code does
    eocd = -1
    i = n - 22
    lower = max(0, n - (65557 + 22))
    while i >= lower:
        if u32(data, i) == 0x06054B50:
            eocd = i
            break
        i -= 1
    if eocd < 0:
        raise SystemExit("no EOCD found")

    count = u16(data, eocd + 10)
    cen_size = u32(data, eocd + 12)
    cen_off = u32(data, eocd + 16)
    classic = (count, cen_size, cen_off)

    # ZIP64: 6.9 万条目超过经典 EOCD 的 16 位上限，真正的数字在 ZIP64 记录里
    if eocd >= 20 and u32(data, eocd - 20) == 0x07064B50:
        z64 = u64(data, eocd - 20 + 8)
        if z64 > 0 and z64 + 56 <= n and u32(data, z64) == 0x06064B50:
            count = u64(data, z64 + 32)
            cen_size = u64(data, z64 + 40)
            cen_off = u64(data, z64 + 48)

    print(f"EOCD@{eocd} entries={count} cen_size={cen_size} cen_off={cen_off}")
    if classic != (count, cen_size, cen_off):
        print(f"  (经典 EOCD 值 {classic} 已被 ZIP64 覆盖)")
    assert cen_off + cen_size <= n, "central directory runs past EOF"

    cursor = cen_off
    methods = {}
    bad = []
    total_uncompressed = 0
    names = []

    for idx in range(count):
        if u32(data, cursor) != 0x02014B50:
            bad.append(f"entry {idx}: bad central signature")
            break
        method = u16(data, cursor + 10)
        comp = u32(data, cursor + 20)
        uncomp = u32(data, cursor + 24)
        name_len = u16(data, cursor + 28)
        extra_len = u16(data, cursor + 30)
        comment_len = u16(data, cursor + 32)
        local_off = u32(data, cursor + 42)
        name = data[cursor + 46: cursor + 46 + name_len].decode("utf-8", "replace")

        methods[method] = methods.get(method, 0) + 1
        total_uncompressed += uncomp
        names.append(name)

        if len(name.encode("utf-8")) != name_len:
            bad.append(f"{name}: utf-8 byte length mismatch")

        if not name.endswith("/"):
            if u32(data, local_off) != 0x04034B50:
                bad.append(f"{name}: bad local signature at {local_off}")
            else:
                l_name = u16(data, local_off + 26)
                l_extra = u16(data, local_off + 28)
                start = local_off + 30 + l_name + l_extra
                if start + comp > n:
                    bad.append(f"{name}: data range past EOF")
                else:
                    raw = data[start:start + comp]
                    if method == 0:
                        out = raw
                    elif method == 8:
                        try:
                            out = zlib.decompress(raw, -15)  # raw deflate
                        except zlib.error as e:
                            bad.append(f"{name}: inflate {e}")
                            out = b""
                    else:
                        bad.append(f"{name}: method {method}")
                        out = b""
                    if len(out) != uncomp and method in (0, 8):
                        bad.append(f"{name}: size {len(out)} != {uncomp}")

        cursor += 46 + name_len + extra_len + comment_len

    return {
        "entries": count,
        "methods": methods,
        "bad": bad,
        "names_sample": names[:3],
        "any_www_prefix": all(x.startswith("www/") for x in names),
        "total_uncompressed": total_uncompressed,
    }


if __name__ == "__main__":
    p = Path(sys.argv[1])
    r = parse(p)
    print(f"压缩方式分布: {r['methods']}")
    print(f"解压后总量: {r['total_uncompressed']/1048576:.1f} MB")
    print(f"全部带 www/ 前缀: {r['any_www_prefix']}")
    print(f"样本: {r['names_sample']}")
    if r["bad"]:
        print(f"!! 问题 {len(r['bad'])} 条:")
        for b in r["bad"][:10]:
            print("   ", b)
        sys.exit(1)
    print("解析全部通过 —— Swift 侧同一套逻辑可用")
