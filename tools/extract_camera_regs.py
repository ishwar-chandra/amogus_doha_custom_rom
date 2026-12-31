#!/usr/bin/env python3
"""Clean-room ELF extractor for Motorola Moto G8 Plus (doha) camera register headers.

Parses Qualcomm mm-camera 32-bit ARM sensor libraries (`libmmcamera_mot_s5k2x5sp.so`
and `libmmcamera_mot_s5kgm1sp_doha.so`) and writes local-only `s5k2x5-regs.h` and
`s5kgm1-regs.h` headers matching the interface expected by `doha-mainline`'s
`drivers/media/i2c/s5k2x5.c` and `drivers/media/i2c/s5kgm1.c`.

Contains NO proprietary register data; generated headers must remain local and
uncommitted.
"""

from __future__ import annotations

import argparse
import pathlib
import struct
import sys
from typing import Iterable

STRIDE = 0x5DD0  # 3000 * 8-byte entries + 16-byte footer
MAX_ENTRIES = 3000
OTP_PAGE_REG = 0x0A02


def _read_chunk(data: bytes, start: int) -> list[tuple[int, int, int]]:
    out: list[tuple[int, int, int]] = []
    end_limit = len(data) - 8
    for k in range(MAX_ENTRIES):
        off = start + k * 8
        if off > end_limit:
            break
        addr, val, delay = struct.unpack_from("<HHI", data, off)
        if addr == 0 and val == 0 and delay == 0:
            break
        out.append((addr, val, delay))
    return out


def _find_init_start(data: bytes, chip_id: int) -> int:
    # Both Samsung S5K sensors open their init table with:
    #   (0x6028, 0x4000, 0), (0x0000, <rev>, 0), (0x0000, <chip_id>, 0), (0x6010, 0x0001, <delay>)
    for off in range(0, len(data) - 32, 4):
        a0, v0, d0 = struct.unpack_from("<HHI", data, off)
        if a0 != 0x6028 or v0 != 0x4000 or d0 != 0:
            continue
        a2, v2, _ = struct.unpack_from("<HHI", data, off + 16)
        a3, v3, _ = struct.unpack_from("<HHI", data, off + 24)
        if a2 == 0x0000 and v2 == chip_id and a3 == 0x6010 and v3 == 0x0001:
            return off
    raise ValueError(f"Could not locate init table for chip_id=0x{chip_id:04x}")


def _find_mode_table(
    data: bytes,
    width: int,
    height: int,
    *,
    prefer_lowest_vts: bool = False,
) -> list[tuple[int, int, int]]:
    candidates: list[tuple[int, list[tuple[int, int, int]]]] = []
    for off in range(0, len(data) - 16, 4):
        a0, v0, d0 = struct.unpack_from("<HHI", data, off)
        if a0 != 0x034C or v0 != width or d0 != 0:
            continue
        a1, v1, d1 = struct.unpack_from("<HHI", data, off + 8)
        if a1 != 0x034E or v1 != height or d1 != 0:
            continue
        # Walk back to the (0x6028, 0x4000, 0) start of this camera_i2c_reg_setting_array
        start = off
        while start >= 8:
            pa, pv, pd = struct.unpack_from("<HHI", data, start - 8)
            start -= 8
            if pa == 0x6028 and pv == 0x4000 and pd == 0:
                break
        if struct.unpack_from("<HHI", data, start) != (0x6028, 0x4000, 0):
            continue
        entries = _read_chunk(data, start)
        vts = next((v for a, v, _ in entries if a == 0x0340), None)
        if vts is not None:
            candidates.append((vts, entries))
    if not candidates:
        raise ValueError(f"Could not locate {width}x{height} mode table")
    candidates.sort(key=lambda item: item[0], reverse=not prefer_lowest_vts)
    return candidates[0][1]


def _format_regs(
    entries: Iterable[tuple[int, int, int]],
    delay_macro: str,
    omit_addrs: frozenset[int] = frozenset(),
) -> str:
    lines: list[str] = []
    for addr, val, delay in entries:
        if addr in omit_addrs:
            continue
        lines.append(f"\t{{ 0x{addr:04x}, 0x{val:04x} }},")
        if delay:
            lines.append(f"\t{{ {delay_macro}, {delay} }},")
    return "\n".join(lines)


def extract_s5k2x5(so_path: pathlib.Path, out_path: pathlib.Path) -> tuple[int, int]:
    data = so_path.read_bytes()
    init_start = _find_init_start(data, 0x2185)
    init_entries: list[tuple[int, int, int]] = []
    for idx in range(4):
        chunk = _read_chunk(data, init_start + idx * STRIDE)
        if not chunk:
            break
        init_entries.extend(chunk)
    mode_entries = _find_mode_table(data, 2880, 2160)
    hts = next(v for a, v, _ in mode_entries if a == 0x0342)
    vts = next(v for a, v, _ in mode_entries if a == 0x0340)

    content = f"""/* SPDX-License-Identifier: GPL-2.0-only */
/*
 * Local-only register tables extracted from {so_path.name}.
 * DO NOT COMMIT to public repositories.
 */
#ifndef _S5K2X5_REGS_H_
#define _S5K2X5_REGS_H_

#include <linux/types.h>

#define S5K2X5_DELAY_MS\t\t0xffff
#define S5K2X5_HTS\t\t{hts}
#define S5K2X5_VTS\t\t{vts}

struct s5k2x5_reg {{
\tu16 addr;
\tu16 val;
}};

static const struct s5k2x5_reg s5k2x5_init_regs[] = {{
{_format_regs(init_entries, "S5K2X5_DELAY_MS", frozenset({OTP_PAGE_REG}))}
}};

static const struct s5k2x5_reg s5k2x5_mode_2880x2160_regs[] = {{
{_format_regs(mode_entries, "S5K2X5_DELAY_MS")}
}};

#endif /* _S5K2X5_REGS_H_ */
"""
    out_path.write_text(content, encoding="utf-8")
    return len([e for e in init_entries if e[0] != OTP_PAGE_REG]), len(mode_entries)


def extract_s5kgm1(so_path: pathlib.Path, out_path: pathlib.Path) -> tuple[int, int, int]:
    data = so_path.read_bytes()
    init_start = _find_init_start(data, 0x08D1)
    init_entries = _read_chunk(data, init_start)
    mode_4k = _find_mode_table(data, 4000, 3000)
    mode_1080 = _find_mode_table(data, 1920, 1080, prefer_lowest_vts=True)
    hts_4k = next(v for a, v, _ in mode_4k if a == 0x0342)
    vts_4k = next(v for a, v, _ in mode_4k if a == 0x0340)
    hts_1080 = next(v for a, v, _ in mode_1080 if a == 0x0342)
    vts_1080 = next(v for a, v, _ in mode_1080 if a == 0x0340)

    content = f"""/* SPDX-License-Identifier: GPL-2.0-only */
/*
 * Local-only register tables extracted from {so_path.name}.
 * DO NOT COMMIT to public repositories.
 */
#ifndef _S5KGM1_REGS_H_
#define _S5KGM1_REGS_H_

#include <linux/types.h>

#define S5KGM1_DELAY_US\t\t\t0xffff
#define S5KGM1_4000X3000_HTS\t\t{hts_4k}
#define S5KGM1_4000X3000_VTS\t\t{vts_4k}
#define S5KGM1_1920X1080_HTS\t\t{hts_1080}
#define S5KGM1_1920X1080_VTS\t\t{vts_1080}

struct s5kgm1_reg {{
\tu16 addr;
\tu16 val;
}};

static const struct s5kgm1_reg s5kgm1_init_regs[] = {{
{_format_regs(init_entries, "S5KGM1_DELAY_US", frozenset({OTP_PAGE_REG}))}
}};

static const struct s5kgm1_reg s5kgm1_mode_4000x3000_regs[] = {{
{_format_regs(mode_4k, "S5KGM1_DELAY_US")}
}};

static const struct s5kgm1_reg s5kgm1_mode_1920x1080_regs[] = {{
{_format_regs(mode_1080, "S5KGM1_DELAY_US")}
}};

#endif /* _S5KGM1_REGS_H_ */
"""
    out_path.write_text(content, encoding="utf-8")
    return (
        len([e for e in init_entries if e[0] != OTP_PAGE_REG]),
        len(mode_4k),
        len(mode_1080),
    )


def _find_blob(search_dir: pathlib.Path, filename: str) -> pathlib.Path | None:
    direct = search_dir / filename
    if direct.is_file():
        return direct
    for match in search_dir.rglob(filename):
        if match.is_file():
            return match
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--blobs-dir", type=pathlib.Path, help="Directory containing vendor camera .so files")
    ap.add_argument("--s5k2x5", type=pathlib.Path, help="Explicit path to libmmcamera_mot_s5k2x5sp.so")
    ap.add_argument("--s5kgm1", type=pathlib.Path, help="Explicit path to libmmcamera_mot_s5kgm1sp_doha.so")
    ap.add_argument("--out-dir", type=pathlib.Path, required=True, help="Output directory for generated *-regs.h headers")
    args = ap.parse_args()

    s5k2x5_so = args.s5k2x5 or (args.blobs_dir and _find_blob(args.blobs_dir, "libmmcamera_mot_s5k2x5sp.so"))
    s5kgm1_so = args.s5kgm1 or (args.blobs_dir and _find_blob(args.blobs_dir, "libmmcamera_mot_s5kgm1sp_doha.so"))

    if not s5k2x5_so and not s5kgm1_so:
        print("error: provide --blobs-dir or --s5k2x5 / --s5kgm1", file=sys.stderr)
        return 2

    args.out_dir.mkdir(parents=True, exist_ok=True)
    if s5k2x5_so:
        n_init, n_mode = extract_s5k2x5(s5k2x5_so, args.out_dir / "s5k2x5-regs.h")
        print(f"ok: s5k2x5-regs.h ({n_init} init, {n_mode} mode writes)")
    if s5kgm1_so:
        n_init, n_4k, n_1080 = extract_s5kgm1(s5kgm1_so, args.out_dir / "s5kgm1-regs.h")
        print(f"ok: s5kgm1-regs.h ({n_init} init, {n_4k} 4000x3000, {n_1080} 1920x1080 writes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
