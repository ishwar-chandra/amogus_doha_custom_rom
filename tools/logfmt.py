#!/usr/bin/env python3
"""Format the incremental tail of the remote build log for `tools/gcp-build.sh logs`.

The caller fetches bytes in chunks. This helper keeps the incomplete last line
in --pending, so a line split by a network chunk is still printed once. It
wraps long lines to the terminal width, strips upstream AOSP compiler/linter/
kbuild chatter, collapses repeated lines, and shows ninja percentages as a
progress bar. Real errors, phases, patches, and completion always pass through.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
sys.dont_write_bytecode = True
import textwrap

RESET = "\033[0m"
BOLD = "\033[1m"
DIM = "\033[2m"
RED = "\033[1;31m"
YELLOW = "\033[1;33m"
GREEN = "\033[1;32m"
CYAN = "\x1b[1;36m"
BLUE = "\033[1;34m"

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
PROGRESS_RE = re.compile(
    r"^\s*\[\s*(\d{1,3})%\s*(?:(\d+)\s*/\s*(\d+))?\s*\]\s*(.*)$"
)
EXIT_RE = re.compile(r"build\.sh exited\s+(\d+)")
SUCCESS_RE = re.compile(
    r"(?i)(build completed successfully|Build Succeeded|"
    r"#### build completed|install ok:|Successfully installed|"
    r"repo sync has finished successfully|PIPELINE SUCCEEDED)"
)
ERROR_RE = re.compile(
    r"(?i)(^\s*(error|fatal)\s*:|\berror:\s|^\s*FAILED\b|ninja:\s*error:"
    r"|ninja:\s*build stopped|kati failed|failed to build"
    r"|\*\*\*.*error|undefined reference|No rule to make target"
    r"|\bexception\b|Permission denied|avc:\s*denied|SELinux.*denied)"
)
WARN_RE = re.compile(
    r"(?i)(^\s*warning\s*:|\bwarning\b|No such file or directory"
    r"|deprecated|Trying dependencies-only)"
)
PHASE_RE = re.compile(
    r"(?i)^\s*(repo (init|sync)|applying patches|applied |patched |unchanged |"
    r"breakfast|mka |starting |building (dtbs|kernel|policy|ast)|"
    r"installing kernel modules|running |generating |target |soong|kati|bootstrap|"
    r">>> \[)"
)

# Stateful block markers (e.g. clang -v include search list)
INC_START_RE = re.compile(r'^#include (?:"\.\.\."|<\.\.\.>) search starts here:\s*$')
INC_END_RE = re.compile(r"^End of search list\.\s*$")

# Evaluated BEFORE ERROR_RE / WARN_RE so known upstream AOSP/crDroid chatter
# (shallow-clone changelog git warnings, compiler/AIDL/metalava/R8/aapt2/
# kbuild/clang -v spam) never floods the Clean log.
NOISE_RE = re.compile(
    r"(?:"
    # Ninja / Soong / env banner boilerplate
    r"^\s*(?:ninja:\s*(?:no work to do|entering directory|SISO|ignore|$)|"
    r"TARGET_BUILD_VARIANT|TARGET_ARCH|TARGET_CPU|HOST_OS|HOST_CROSS_OS|"
    r"BUILD_ID|OUT_DIR|PRODUCT_SOONG_NAMESPACES|SOONG_|PLATFORM_VERSION|"
    r"SISO_EXPERIMENTS|============================================)|"
    r"trace_sys_linux|memory stall|Adding CUSTOM_LOCALES|"
    r"out/soong/release-config/.*was modified|"
    # Shallow-clone changelog git noise (not a build failure)
    r"Could not read [0-9a-f]{40}|Failed to traverse parents of commit|"
    r"^Changelog generation is already running\.|"
    # Compiler / clang / rustc / kotlinc warnings, notes, source snippets & carets
    r":\d+:\d+:\s*(?:warning|note):|"
    r":\d+:\s*warning:.*\(ErrorWhenNew\)|"
    r"^\s*\d*\s*\||"
    r"^\s*=\s*(?:note|help):|"
    r"^\s*\^+[~^]*\s*$|"
    r"^\s*\d+\s+warnings?\s+(?:generated|emitted)\.?$|"
    r"^\s*warning:\s+\d+\s+warnings?\s+emitted|"
    r"^In file included from |"
    r"warning:\s+unknown and unstable feature specified for.*-Ctarget-feature|"
    r"Warning:\s+An API level of \d+ is not supported by this compiler|"
    r"See https://youtrack\.jetbrains\.com/issue/KT-|"
    r"-Xannotation-default-target=param-property|"
    r"use the '@param:' annotation target|"
    # AIDL / R8 / D8 / AAPT2 upstream spam
    r"^WARNING:\s+\S+\.aidl:\d+|"
    r"^Warning in \.?/?out/soong/\.intermediates/.*\.jar:|"
    r"^Type \S+ is defined by both the program:|"
    r"^(?:Warning:\s+)?Missing class \S+ \(referenced from:|"
    r"^warn:\s+removing resource .* without required default value|"
    # Clang -v verbose dump (e.g. ipacm)
    r"^Android \([^)]+\) clang version |"
    r"^(?:Target|Thread model|InstalledDir):\s+|"
    r"^\s*\(in-process\)\s*$|"
    r'^\s*"?prebuilts/clang/.*clang(?:\+\+)?-real"?\s+-cc1\b|'
    r"^clang -cc1 version |"
    r"^ignoring nonexistent directory |"
    # SEPolicy secilc parse chatter
    r"^Parsing out/soong/\.intermediates/.*\.cil|"
    r"^(?:Destroying Parse Tree|Resolving AST|Qualifying Names|Compile post process)$|"
    # Kbuild / Kconfig / depmod / kernel per-file chatter
    r"^\s*(?:stdout|stderr):\s*$|"
    r"^make(?:\[\d+\])?: (?:Entering|Leaving) directory |"
    r"^scripts/kconfig/conf\s+|^#\s*$|^# configuration written to \.config|"
    r"^\s+(?:GEN|CHK|UPD|CC|AS|AR|LD|DTC|GZIP|HOSTCC|CALL|MODPOST|KSYM|SORTEX|SYSMAP|OBJCOPY|CAT|DEPMOD|INSTALL)\s+|"
    r"^\s+Using /mnt/build/src/kernel/|"
    r":\d+:\s*warning:\s*(?:ignoring type redefinition of|override: reassigning to symbol)|"
    r"gcc-version\.sh: line \d+: aarch64-linux-gnu-gcc: command not found|"
    r"^depmod: WARNING: could not open modules\.(?:order|builtin)|"
    r"^WARNING: drivers/input/fingerprint/fpc_fps_mmi/fpc1020_mmi: 'FPS_(?:un)?register_notifier' exported twice|"
    # Misc harmless AOSP / erofs / avbtool / logtags chatter
    r"^Duplicate key '(?:BoardPlatform|ProductModel)' with identical values found\.|"
    r"^Multiple same specifications for vendor\.qti\.ims\.|"
    r"EventLogTags\.logtags:\d+: warning: tag .* duplicated|"
    r"^mkfs\.erofs |^(?:Processing / \.\.\.|Build completed\.|------+|Filesystem (?:UUID|total ))|"
    r"^Warning: 'avbtool add_hashtree_footer' executed without an explicit|"
    r"^--hash_algorithm option\. Defaulting to sha1|"
    r"^Please use '--hash_algorithm sha256'\."
    r")"
)


def paint(on: bool, code: str) -> str:
    return code if on else ""


def terminal_width() -> int:
    return max(60, min(160, shutil.get_terminal_size((110, 24)).columns))


def gutter(on: bool) -> str:
    return f"{paint(on, DIM)}│{paint(on, RESET)} "


def classify(text: str, in_inc: bool = False):
    clean = ANSI_RE.sub("", text).replace("\r", "").rstrip()
    if not clean.strip():
        return "blank", clean, in_inc

    if INC_START_RE.match(clean):
        return "noise", clean, True
    if in_inc:
        if INC_END_RE.match(clean):
            return "noise", clean, False
        return "noise", clean, True
    if INC_END_RE.match(clean):
        return "noise", clean, False

    exit_match = EXIT_RE.search(clean)
    if exit_match:
        return ("success", clean, False) if exit_match.group(1) == "0" else ("error", clean, False)
    if SUCCESS_RE.search(clean):
        return "success", clean, False
    progress = PROGRESS_RE.match(clean)
    if progress:
        if progress.group(4).lstrip().startswith("including "):
            return "noise", clean, False
        return "progress", progress, False
    if NOISE_RE.search(clean):
        return "noise", clean, False
    if ERROR_RE.search(clean):
        return "error", clean, False
    if WARN_RE.search(clean):
        return "warning", clean, False
    if PHASE_RE.search(clean):
        return "phase", clean, False
    return "info", clean, False


def write_block(out, on, width, icon, icon_color, text_color, value):
    """Wrap a line to the terminal width with a hanging indent."""
    available = max(20, width - 4)          # "│ " + icon/2 spaces
    parts = textwrap.wrap(
        value.expandtabs(4),
        width=available,
        break_long_words=True,
        break_on_hyphens=False,
    ) or [""]
    for index, part in enumerate(parts):
        if index == 0:
            lead = (f"{paint(on, DIM)}│{paint(on, RESET)} "
                    f"{paint(on, icon_color)}{icon}{paint(on, RESET)} ")
        else:
            lead = f"{paint(on, DIM)}│{paint(on, RESET)}   "
        out.write(f"{lead}{paint(on, text_color)}{part}{paint(on, RESET)}\n")


def emit(out, on, width, kind, value, last_pct, wrote):
    if kind in ("blank", "noise"):
        return last_pct, False

    if kind == "progress":
        match = value
        pct = int(match.group(1))
        done = int(match.group(2) or 0)
        total = int(match.group(3) or 0)
        target = match.group(4).strip()
        if last_pct is not None and pct == last_pct and pct < 100:
            return last_pct, False
        bar_width = min(20, max(8, width - 58))
        filled = min(bar_width, max(0, round(pct * bar_width / 100)))
        bar = "▰" * filled + "▱" * (bar_width - filled)
        counts = f"{done}/{total}" if total else ""
        counts = counts[:15]
        room = max(12, width - 50)
        if len(target) > room:
            target = target[: room - 1] + "…"
        out.write(
            f"{gutter(on)}{paint(on, BLUE)}{bar}{paint(on, RESET)} "
            f"{paint(on, BOLD)}{pct:3d}%{paint(on, RESET)} "
            f"{paint(on, DIM)}{counts}{paint(on, RESET)} {target}\n"
        )
        return pct, True

    if kind == "phase":
        if wrote:
            out.write("\n")
        write_block(out, on, width, "▸", CYAN, CYAN, value)
        return last_pct, True
    if kind == "success":
        if wrote:
            out.write("\n")
        write_block(out, on, width, "✔", GREEN, GREEN, value)
        return last_pct, True
    if kind == "error":
        write_block(out, on, width, "✖", RED, RED, value)
        return last_pct, True
    if kind == "warning":
        write_block(out, on, width, "▲", YELLOW, YELLOW, value)
        return last_pct, True
    write_block(out, on, width, "·", DIM, "", value)
    return last_pct, True


def dedupe_key(kind, value):
    if kind not in ("warning", "info", "phase"):
        return None
    key = re.sub(r"^\d{2}:\d{2}:\d{2}\s+", "", value)
    key = re.sub(r"\s+", " ", key.strip())
    return key or None


def load_state(path: str) -> tuple[int | None, bool]:
    if not path:
        return None, False
    try:
        raw = open(path, "r", encoding="utf-8").read().strip()
        if not raw:
            return None, False
        if raw.startswith("{"):
            obj = json.loads(raw)
            pct = obj.get("pct")
            return (int(pct) if pct is not None else None), bool(obj.get("in_inc", False))
        return int(raw), False
    except (FileNotFoundError, ValueError, json.JSONDecodeError):
        return None, False


def save_state(path: str, last_pct: int | None, in_inc: bool) -> None:
    if not path:
        return
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"pct": last_pct, "in_inc": in_inc}, f)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("chunk", nargs="?")
    parser.add_argument("--pending", default="")
    parser.add_argument("--state", default="")
    parser.add_argument("--seen", default="")
    parser.add_argument("--skip-first", action="store_true")
    parser.add_argument("--flush", action="store_true")
    parser.add_argument("--color", choices=("auto", "always", "never"), default="auto")
    args = parser.parse_args()

    if args.color == "always":
        on = True
    elif args.color == "never":
        on = False
    else:
        on = bool(sys.stdout.isatty()) and not os.environ.get("NO_COLOR")
    if os.environ.get("FORCE_COLOR", "").lower() in ("1", "true", "yes", "always"):
        on = True

    pending = ""
    if args.pending:
        try:
            with open(args.pending, "r", encoding="utf-8", errors="replace") as f:
                pending = f.read()
        except FileNotFoundError:
            pass

    chunk = ""
    if args.chunk:
        with open(args.chunk, "r", encoding="utf-8", errors="replace") as f:
            chunk = f.read()
    elif not args.flush:
        chunk = sys.stdin.read()

    data = pending + chunk
    if data and data.endswith("\n"):
        body, tail = data, ""
    else:
        cut = data.rfind("\n")
        body, tail = (data[: cut + 1], data[cut + 1:]) if cut >= 0 else ("", data)

    lines = body.splitlines()
    if args.skip_first and lines:
        lines = lines[1:]

    seen = set()
    if args.seen:
        try:
            with open(args.seen, "r", encoding="utf-8", errors="replace") as f:
                seen = {line.rstrip("\n") for line in f if line.strip()}
        except FileNotFoundError:
            pass

    last_pct, in_inc = load_state(args.state)

    width = terminal_width()
    wrote = False
    for line in lines:
        kind, value, in_inc = classify(line, in_inc)
        key = dedupe_key(kind, value)
        if key is not None:
            if key in seen:
                continue
            seen.add(key)
        last_pct, printed = emit(
            sys.stdout, on, width, kind, value, last_pct, not wrote
        )
        wrote = wrote or printed

    if args.flush and tail:
        kind, value, in_inc = classify(tail, in_inc)
        key = dedupe_key(kind, value)
        if key is None or key not in seen:
            if key is not None:
                seen.add(key)
            last_pct, printed = emit(
                sys.stdout, on, width, kind, value, last_pct, not wrote
            )
            wrote = wrote or printed
        tail = ""

    if args.pending:
        with open(args.pending, "w", encoding="utf-8") as f:
            f.write(tail)
    save_state(args.state, last_pct, in_inc)
    if args.seen:
        with open(args.seen, "w", encoding="utf-8") as f:
            for key in list(seen)[-400:]:
                f.write(key + "\n")

    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
