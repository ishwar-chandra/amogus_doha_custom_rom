#!/usr/bin/env python3
"""Download, verify, and convert official crDroid NikGapps (Android 17) into
a Soong + Make vendor tree (vendor/nikgapps/) for baking into EROFS builds.

Usage:
    tools/extract-nikgapps.py <output_vendor_dir> [--cache-dir <dir>] [--zip <path>]
"""
from __future__ import annotations

import argparse
import hashlib
import html
import io
import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

NIKGAPPS_FILENAME = "NikGapps-crdroid-official-arm64-17-20261126.zip"
NIKGAPPS_SF_URL = (
    f"https://sourceforge.net/projects/crdroid/files/gapps/{NIKGAPPS_FILENAME}/download"
)
NIKGAPPS_SHA256 = "51e0bc594f8c1b59ca6f721fb92471d7726d9eda33e60e5e501eb17558c90b67"
USER_AGENT = (
    "Mozilla/5.0 (compatible; Google-Agent; "
    "+https://developers.google.com/crawling/docs/crawlers-fetchers/google-agent)"
)

# Map AOSP partition names to Make TARGET_COPY_OUT_* macros and Soong props.
PARTITION_COPY_OUT = {
    "system": "$(TARGET_COPY_OUT_SYSTEM)",
    "product": "$(TARGET_COPY_OUT_PRODUCT)",
    "system_ext": "$(TARGET_COPY_OUT_SYSTEM_EXT)",
    "vendor": "$(TARGET_COPY_OUT_VENDOR)",
}

PARTITION_SOONG_PROP = {
    "product": "product_specific: true,",
    "system_ext": "system_ext_specific: true,",
    "vendor": "soc_specific: true,",
    "system": "",
}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def download_nikgapps(dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file():
        got = sha256_file(dest)
        if got == NIKGAPPS_SHA256:
            print(f"extract-nikgapps: using cached {dest} (sha256 OK)")
            return
        print(f"extract-nikgapps: cached {dest} sha256 mismatch ({got}), re-downloading")
        dest.unlink()

    tmp = dest.with_suffix(".zip.part")
    # First try direct curl -fL; if SourceForge serves an HTML interstitial,
    # extract the signed ts= mirror URL and fetch the zip from that.
    print(f"extract-nikgapps: fetching {NIKGAPPS_FILENAME} from SourceForge...")
    subprocess.run(
        ["curl", "-fL", "-sS", "-A", USER_AGENT, "-o", str(tmp), NIKGAPPS_SF_URL],
        check=True,
    )
    if tmp.stat().st_size < 1_000_000:
        page = tmp.read_text(errors="ignore")
        m = re.search(
            r'(https://downloads\.sourceforge\.net/project/crdroid/gapps/'
            + re.escape(NIKGAPPS_FILENAME)
            + r'\?ts=[^"\'\s<>]+)',
            page,
        )
        if not m:
            raise RuntimeError(
                "SourceForge returned HTML without a direct download mirror URL"
            )
        dl_url = html.unescape(m.group(1))
        subprocess.run(
            ["curl", "-fL", "-sS", "-A", USER_AGENT, "-o", str(tmp), dl_url],
            check=True,
        )

    got = sha256_file(tmp)
    if got != NIKGAPPS_SHA256:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(
            f"SHA-256 mismatch for {NIKGAPPS_FILENAME}: expected {NIKGAPPS_SHA256}, got {got}"
        )
    tmp.replace(dest)
    print(f"extract-nikgapps: downloaded & verified {dest} ({dest.stat().st_size // 1048576} MB)")


def sanitize_mod_name(raw: str) -> str:
    return re.sub(r"[^A-Za-z0-9_]", "_", raw)


def resolve_target_path(entry: str, default_partition: str) -> tuple[str, str]:
    """Decode NikGapps '___' path encoding into (partition, rel_path_inside_partition)."""
    rel = entry[3:].replace("___", "/")
    first, _, rest = rel.partition("/")

    if first in ("system", "product", "system_ext", "vendor"):
        return first, rest
    if first == "overlay":
        return "product", rel

    # Privapp-permissions XMLs must live in the partition matching their suffix
    # so Android 17's strict SystemConfig privapp-permission check passes.
    base = os.path.basename(rel)
    if rel.startswith("etc/permissions/NikGapps-privapp-permissions-google"):
        if base == "NikGapps-privapp-permissions-google.xml":
            return "system", rel
        if base == "NikGapps-privapp-permissions-google-p.xml":
            return "product", rel
        if base == "NikGapps-privapp-permissions-google-se.xml":
            return "system_ext", rel

    return default_partition, rel


def extract_and_generate(zip_path: Path, out_dir: Path) -> None:
    stamp = out_dir / ".nikgapps_sha256"
    expected_stamp = f"{NIKGAPPS_SHA256}:{sha256_file(Path(__file__))[:12]}"
    if (
        stamp.is_file()
        and stamp.read_text().strip() == expected_stamp
        and (out_dir / "Android.bp").is_file()
        and (out_dir / "nikgapps.mk").is_file()
    ):
        print(f"extract-nikgapps: {out_dir} already up to date ({NIKGAPPS_SHA256[:12]})")
        return

    if out_dir.exists():
        shutil.rmtree(out_dir)
    prop_dir = out_dir / "proprietary"
    prop_dir.mkdir(parents=True, exist_ok=True)

    bp_blocks: list[str] = [
        "// Auto-generated by tools/extract-nikgapps.py from",
        f"// {NIKGAPPS_FILENAME} (sha256: {NIKGAPPS_SHA256})",
        "// Do not edit manually.",
        "",
        "soong_namespace {}",
        "",
    ]
    packages: list[str] = []
    copy_files: list[str] = []
    # Track shared libs by (partition, stem) so 32-bit + 64-bit merge cleanly.
    shared_libs: dict[tuple[str, str], dict[str, str]] = {}
    used_mod_names: set[str] = set()

    def unique_name(base: str) -> str:
        name = sanitize_mod_name(base)
        if name not in used_mod_names:
            used_mod_names.add(name)
            return name
        i = 2
        while f"{name}_{i}" in used_mod_names:
            i += 1
        final = f"{name}_{i}"
        used_mod_names.add(final)
        return final

    with zipfile.ZipFile(zip_path) as zf:
        appsets = sorted(
            n for n in zf.namelist() if n.startswith("AppSet/") and n.endswith(".zip")
        )
        for appset in appsets:
            with zipfile.ZipFile(io.BytesIO(zf.read(appset))) as iz:
                default_part = "product"
                overrides: list[str] = []
                for name in iz.namelist():
                    if name.endswith("installer.sh"):
                        txt = iz.read(name).decode("utf-8", errors="ignore")
                        pm = re.search(r'default_partition="([^"]+)"', txt)
                        if pm:
                            default_part = pm.group(1)
                        rm = re.search(r'remove_aosp_apps_from_rom="([^"]*)"', txt, re.S)
                        if rm:
                            overrides = [
                                x.strip()
                                for x in rm.group(1).splitlines()
                                if x.strip()
                            ]

                # Attach overrides only to the primary APK of this AppSet.
                overrides_attached = False
                for entry in sorted(iz.namelist()):
                    if not entry.startswith("___") or entry.endswith("/"):
                        continue
                    part, rel = resolve_target_path(entry, default_part)
                    dest_rel = Path("proprietary") / part / rel
                    dest_abs = out_dir / dest_rel
                    dest_abs.parent.mkdir(parents=True, exist_ok=True)
                    dest_abs.write_bytes(iz.read(entry))

                    part_prop = PARTITION_SOONG_PROP[part]

                    if rel.endswith(".apk") and (
                        rel.startswith("priv-app/") or rel.startswith("app/")
                    ):
                        is_priv = rel.startswith("priv-app/")
                        apk_file = os.path.basename(rel)
                        stem = os.path.splitext(apk_file)[0]
                        mod_name = unique_name(f"NikGapps_{stem}")
                        lines = [
                            "android_app_import {",
                            f'    name: "{mod_name}",',
                            f'    apk: "{dest_rel.as_posix()}",',
                            f'    filename: "{apk_file}",',
                            "    presigned: true,",
                            "    preprocessed: true,",
                            "    skip_preprocessed_apk_checks: true,",
                            "    dex_preopt: {",
                            "        enabled: false,",
                            "    },",
                        ]
                        if is_priv:
                            lines.append("    privileged: true,")
                        if part_prop:
                            lines.append(f"    {part_prop}")
                        if overrides and not overrides_attached:
                            overrides_attached = True
                            ov_str = ", ".join(f'"{o}"' for o in overrides)
                            lines.append(f"    overrides: [{ov_str}],")
                        lines.append("}")
                        lines.append("")
                        bp_blocks.extend(lines)
                        packages.append(mod_name)

                    elif rel.endswith(".apk") and rel.startswith("overlay/"):
                        apk_file = os.path.basename(rel)
                        stem = os.path.splitext(apk_file)[0]
                        mod_name = unique_name(f"NikGapps_overlay_{stem}")
                        lines = [
                            "prebuilt_overlay {",
                            f'    name: "{mod_name}",',
                            f'    src: "{dest_rel.as_posix()}",',
                            f'    filename: "{apk_file}",',
                        ]
                        if part_prop:
                            lines.append(f"    {part_prop}")
                        lines.append("}")
                        lines.append("")
                        bp_blocks.extend(lines)
                        packages.append(mod_name)

                    elif rel.endswith(".jar") and rel.startswith("framework/"):
                        jar_file = os.path.basename(rel)
                        stem = os.path.splitext(jar_file)[0]
                        # Use stem directly (safe inside soong_namespace {}) so dex_import
                        # installs <partition>/framework/<stem>.jar matching etc/permissions/*.xml.
                        mod_name = stem if stem not in used_names else unique_name(f"NikGapps_fw_{stem}")
                        used_names.add(mod_name)
                        lines = [
                            "dex_import {",
                            f'    name: "{mod_name}",',
                            f'    jars: ["{dest_rel.as_posix()}"],',
                        ]
                        if part_prop:
                            lines.append(f"    {part_prop}")
                        lines.extend([
                            "    dex_preopt: {",
                            "        enabled: false,",
                            "    },",
                            "}",
                            "",
                        ])
                        bp_blocks.extend(lines)
                        packages.append(mod_name)

                    elif rel.endswith(".so"):
                        so_file = os.path.basename(rel)
                        stem = os.path.splitext(so_file)[0]
                        is_64 = (
                            rel.startswith("lib64/")
                            or rel.startswith("lib/arm64/")
                        )
                        arch_key = "lib64" if is_64 else "lib32"
                        shared_libs.setdefault((part, stem), {})[arch_key] = (
                            dest_rel.as_posix()
                        )

                    else:
                        copy_out = PARTITION_COPY_OUT[part]
                        copy_files.append(
                            f"vendor/nikgapps/{dest_rel.as_posix()}:{copy_out}/{rel}"
                        )

    # Emit cc_prebuilt_library_shared modules for .so files.
    for (part, stem), arch_map in sorted(shared_libs.items()):
        mod_name = unique_name(f"NikGapps_lib_{stem}")
        part_prop = PARTITION_SOONG_PROP[part]
        has_32 = "lib32" in arch_map
        has_64 = "lib64" in arch_map
        multilib_mode = "both" if (has_32 and has_64) else ("64" if has_64 else "32")
        lines = [
            "cc_prebuilt_library_shared {",
            f'    name: "{mod_name}",',
            f'    stem: "{stem}",',
            f'    compile_multilib: "{multilib_mode}",',
            "    check_elf_files: false,",
            "    strip: {",
            "        none: true,",
            "    },",
            "    multilib: {",
        ]
        if has_32:
            lines.extend(
                [
                    "        lib32: {",
                    f'            srcs: ["{arch_map["lib32"]}"],',
                    "        },",
                ]
            )
        if has_64:
            lines.extend(
                [
                    "        lib64: {",
                    f'            srcs: ["{arch_map["lib64"]}"],',
                    "        },",
                ]
            )
        lines.append("    },")
        if part_prop:
            lines.append(f"    {part_prop}")
        lines.append("}")
        lines.append("")
        bp_blocks.extend(lines)
        packages.append(mod_name)

    (out_dir / "Android.bp").write_text("\n".join(bp_blocks) + "\n")

    mk_lines = [
        f"# Auto-generated by tools/extract-nikgapps.py from {NIKGAPPS_FILENAME}",
        "",
        "PRODUCT_GMS_CLIENTID_BASE := android-google",
        "",
        "PRODUCT_PACKAGES += \\",
    ]
    for i, pkg in enumerate(packages):
        suffix = " \\" if i < len(packages) - 1 else ""
        mk_lines.append(f"    {pkg}{suffix}")
    mk_lines.append("")
    mk_lines.append("PRODUCT_COPY_FILES += \\")
    for i, cf in enumerate(sorted(copy_files)):
        suffix = " \\" if i < len(copy_files) - 1 else ""
        mk_lines.append(f"    {cf}{suffix}")
    mk_lines.append("")
    (out_dir / "nikgapps.mk").write_text("\n".join(mk_lines))

    stamp.write_text(expected_stamp + "\n")
    print(
        f"extract-nikgapps: generated {out_dir} "
        f"({len(packages)} Soong modules, {len(copy_files)} PRODUCT_COPY_FILES)"
    )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("out_dir", type=Path, help="Output directory (e.g. <src>/vendor/nikgapps)")
    ap.add_argument(
        "--cache-dir",
        type=Path,
        default=Path(os.environ.get("NIKGAPPS_CACHE_DIR", "/tmp/nikgapps-cache")),
    )
    ap.add_argument("--zip", type=Path, default=None, help="Use an existing local NikGapps zip")
    args = ap.parse_args()

    if args.zip:
        zip_path = args.zip
        got = sha256_file(zip_path)
        if got != NIKGAPPS_SHA256:
            raise RuntimeError(f"Local zip SHA-256 mismatch: {got} != {NIKGAPPS_SHA256}")
    else:
        zip_path = args.cache_dir / NIKGAPPS_FILENAME
        download_nikgapps(zip_path)

    extract_and_generate(zip_path, args.out_dir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
