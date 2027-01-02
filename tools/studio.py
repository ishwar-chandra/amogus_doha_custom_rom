#!/usr/bin/env python3
"""amogus_doha Studio — unified interactive TUI & Python CLI utilities.

Usage:
  python3 tools/studio.py                         Launch interactive TUI
  python3 tools/studio.py --check-patches         Audit patches/**/*.patch hunk headers
  python3 tools/studio.py --logfmt [args...]      Format Android build logs
  python3 tools/studio.py --bugreport [args...]   Scan Android bugreports
  python3 tools/studio.py --extract-nikgapps ...  Extract & generate vendor/nikgapps
  python3 tools/studio.py --gh-fetch [args...]    Browse/download GitHub Releases (+ --flash)
  python3 tools/studio.py --stock-fw [args...]    Auto-detect & flash Lolinet stock firmware
"""
import sys as _sys

_EMBEDDED_UTILS = {
    '--check-patches': '#!/usr/bin/env python3\n"""Audit unified-diff hunk header line counts across patches/**/*.patch.\n\nCatches off-by-one @@ -old,N +new,M @@ headers before commit so `git apply`\nnever silently truncates trailing lines.\n"""\nimport re\nimport sys\nfrom pathlib import Path\n\nHUNK_RE = re.compile(r"^@@ -(\\d+)(?:,(\\d+))? \\+(\\d+)(?:,(\\d+))? @@")\n\n\ndef audit_patch(path: Path) -> list[str]:\n    errors: list[str] = []\n    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()\n    i = 0\n    n = len(lines)\n    while i < n:\n        m = HUNK_RE.match(lines[i])\n        if not m:\n            i += 1\n            continue\n        hdr_line = i + 1\n        exp_old = int(m.group(2)) if m.group(2) is not None else 1\n        exp_new = int(m.group(4)) if m.group(4) is not None else 1\n        got_old = 0\n        got_new = 0\n        i += 1\n        while i < n:\n            ln = lines[i]\n            if (\n                ln.startswith("diff --git ")\n                or ln.startswith("@@ ")\n                or ln.startswith("--- ")\n                or ln.startswith("+++ ")\n                or ln.startswith("index ")\n                or ln.startswith("new file mode ")\n                or ln.startswith("deleted file mode ")\n                or ln.startswith("old mode ")\n                or ln.startswith("new mode ")\n                or ln.startswith("rename from ")\n                or ln.startswith("rename to ")\n                or ln.startswith("GIT binary patch")\n                or ln.startswith("Binary files ")\n                or ln == "-- "\n            ):\n                break\n            if ln.startswith("\\\\ No newline at end of file"):\n                i += 1\n                continue\n            if ln.startswith("-"):\n                got_old += 1\n            elif ln.startswith("+"):\n                got_new += 1\n            elif ln.startswith(" ") or ln == "":\n                got_old += 1\n                got_new += 1\n            else:\n                break\n            i += 1\n        if got_old != exp_old or got_new != exp_new:\n            errors.append(\n                f"{path}:{hdr_line}: hunk header expects (-{exp_old},+{exp_new}) "\n                f"but body has (-{got_old},+{got_new})"\n            )\n    return errors\n\n\ndef main() -> int:\n    root = Path(__file__).resolve().parent.parent / "patches"\n    if not root.is_dir():\n        print("check-patches: patches/ directory not found", file=sys.stderr)\n        return 1\n    patches = sorted(root.rglob("*.patch"))\n    all_errors: list[str] = []\n    for p in patches:\n        all_errors.extend(audit_patch(p))\n    if all_errors:\n        print(f"FAIL: {len(all_errors)} malformed hunk header(s) found:", file=sys.stderr)\n        for e in all_errors:\n            print(f"  {e}", file=sys.stderr)\n        return 1\n    print(f"OK: {len(patches)} patches audited, 0 hunk header errors.")\n    return 0\n\n\nif __name__ == "__main__":\n    sys.exit(main())\n',
    '--logfmt': '#!/usr/bin/env python3\n"""Format the incremental tail of the remote build log for `tools/cloud.sh logs`.\n\nThe caller fetches bytes in chunks. This helper keeps the incomplete last line\nin --pending, so a line split by a network chunk is still printed once. It\norganizes output into clean phase sections, collapses repetitive bursts (obsolete\ntree cleanups, kernel `git am` patch floods, Cargo crate builds), strips upstream\nAOSP/Kbuild/git-advice chatter, caps repetitive compiler error floods, and renders\nninja progress bars while keeping `tools/cloud.sh logs --full` completely raw.\n"""\nfrom __future__ import annotations\n\nimport argparse\nimport json\nimport os\nimport re\nimport shutil\nimport sys\nsys.dont_write_bytecode = True\nimport textwrap\n\nRESET = "\\033[0m"\nBOLD = "\\033[1m"\nDIM = "\\033[2m"\nRED = "\\033[1;31m"\nYELLOW = "\\033[1;33m"\nGREEN = "\\033[1;32m"\nCYAN = "\\033[1;36m"\nBLUE = "\\033[1;34m"\nMAGENTA = "\\033[1;35m"\n\nANSI_RE = re.compile(r"\\x1b\\[[0-9;?]*[A-Za-z]")\nPROGRESS_RE = re.compile(\n    r"^\\s*\\[\\s*(\\d{1,3})%\\s*(?:(\\d+)\\s*/\\s*(\\d+))?\\s*\\]\\s*(.*)$"\n)\nEXIT_RE = re.compile(r"build\\.sh exited\\s+(\\d+)")\nCOMMIT_RE = re.compile(\n    r"(?i)(?:\\[(?:COMMIT|MANIFEST)\\]|\\bdoha-mainline HEAD:\\s*[0-9a-f]{6,}|\\bdoha-mainline \\([^)]*@\\s*[0-9a-f]{6,}\\)|\\brepo-manifests \\([^)]*@\\s*[0-9a-f]{6,}\\)|\\bamogus_doha_custom_rom \\([^)]*@\\s*[0-9a-f]{6,}\\))"\n)\nSUCCESS_RE = re.compile(\n    r"(?i)(build completed successfully|Build Succeeded|"\n    r"#### build completed|install ok:|Successfully installed|"\n    r"repo sync has finished successfully|PIPELINE SUCCEEDED|"\n    r"^\\s*ok:\\s+|^\\s*Installed package\\s+)"\n)\nERROR_RE = re.compile(\n    r"(?i)(^\\s*(?:error|fatal)(?:\\[E\\d+\\])?\\s*:|\\berror(?:\\[E\\d+\\])?:\\s|"\n    r"^\\s*FAILED\\b|ninja:\\s*error:|ninja:\\s*build stopped|"\n    r"kati failed|failed to build|\\*\\*\\*.*(?:error|Error)|"\n    r"undefined reference|No rule to make target|\\bexception\\b|"\n    r"Permission denied|avc:\\s*denied|SELinux.*denied)"\n)\nCRITICAL_ERR_RE = re.compile(\n    r"(?i)(^\\s*FAILED\\b|ninja:\\s*(?:error:|build stopped)|"\n    r"make(?:\\[\\d+\\])?:\\s*\\*\\*\\*|build\\.sh exited|fatal:|kati failed)"\n)\nWARN_RE = re.compile(\n    r"(?i)(^\\s*(?:warning|warn)\\s*:|\\bwarning:\\s|No such file or directory|"\n    r"deprecated|Trying dependencies-only|did not apply cleanly)"\n)\nPHASE_RE = re.compile(\n    r"(?i)^\\s*(repo (?:init|sync)|applying patches|applied |already applied |"\n    r"patched |unchanged |breakfast|mka |starting |building (?:dtbs|kernel|policy|ast|mesa)|"\n    r"installing kernel modules|running |generating |target |soong|kati|bootstrap|"\n    r">>> \\[|toolchain:|build\\.sh:|Cloning into |note:|dynamic partitions total:)"\n)\n\nCLEANUP_414_RE = re.compile(r"^\\s*cleanup:\\s+removed obsolete 4\\.14 tree\\s+(.+)$")\nAPPLYING_PATCH_RE = re.compile(r"^\\s*Applying:\\s+(.+)$")\nCARGO_CRATE_RE = re.compile(\n    r"^\\s*(?:Downloading crates|Downloaded\\s+\\S+\\s+v\\d|Compiling\\s+\\S+\\s+v\\d|"\n    r"Updating crates\\.io|Locking \\d+ packages|Adding \\S+ v\\d|Fresh \\S+ v\\d|Checking \\S+ v\\d)"\n)\nKBUILD_STEP_RE = re.compile(\n    r"^\\s+(?:CC|AS|AR|LD|DTC|GZIP|HOSTCC|HOSTLD|HOSTCXX|MODPOST|OBJCOPY|RUSTC|BINDGEN)\\s+\\S+"\n)\n\nINC_START_RE = re.compile(r\'^#include (?:"\\.\\.\\."|<\\.\\.\\.>) search starts here:\\s*$\')\nINC_END_RE = re.compile(r"^End of search list\\.\\s*$")\nDETACHED_START_RE = re.compile(r"^You are in \'detached HEAD\' state\\.")\nDETACHED_END_RE = re.compile(r"^Turn off this advice by setting config variable advice\\.detachedHead")\n\nNOISE_RE = re.compile(\n    r"(?:"\n    r"^\\s*(?:ninja:\\s*(?:no work to do|entering directory|SISO|ignore|$)|"\n    r"TARGET_BUILD_VARIANT|TARGET_ARCH|TARGET_CPU|HOST_OS|HOST_CROSS_OS|"\n    r"BUILD_ID|OUT_DIR|PRODUCT_SOONG_NAMESPACES|SOONG_|PLATFORM_VERSION|"\n    r"SISO_EXPERIMENTS|============================================)|"\n    r"trace_sys_linux|memory stall|Adding CUSTOM_LOCALES|"\n    r"out/soong/release-config/.*was modified|"\n    r"^warning:\\s+Changing --git-lfs settings will only affect|"\n    r"^\\s*Existing projects will require manual updates\\.|"\n    r"^repo:\\s+reusing existing repo client checkout|"\n    r"^repo has been initialized in |"\n    r"^Finalizing sync state\\.\\.\\.|"\n    r"^Note:\\s+switching to \'[0-9a-f]+\'|"\n    r"^Updating files:\\s+\\d+%|"\n    r"^HEAD is now at |"\n    r"Could not read [0-9a-f]{40}|Failed to traverse parents of commit|"\n    r"^Changelog generation is already running\\.|"\n    r":\\d+:\\d+:\\s*(?:warning|note):|"\n    r":\\d+:\\s*warning:.*\\(ErrorWhenNew\\)|"\n    r"^\\s*\\d*\\s*\\||"\n    r"^\\s*-->\\s+\\S+:\\d+:\\d+|"\n    r"^\\s*=\\s*(?:note|help):|"\n    r"^\\s*\\^+[~^]*\\s*$|"\n    r"^\\s*\\d+\\s+warnings?\\s+(?:generated|emitted)\\.?$|"\n    r"^\\s*warning:\\s+\\d+\\s+warnings?\\s+emitted|"\n    r"^For more information about (?:this|an) error, try `rustc --explain|"\n    r"^Some errors have detailed explanations:|"\n    r"^error:\\s+aborting due to \\d+ previous errors|"\n    r"^In file included from |"\n    r"warning:\\s+unknown and unstable feature specified for.*-Ctarget-feature|"\n    r"Warning:\\s+An API level of \\d+ is not supported by this compiler|"\n    r"See https://youtrack\\.jetbrains\\.com/issue/KT-|"\n    r"-Xannotation-default-target=param-property|"\n    r"use the \'@param:\' annotation target|"\n    r"^WARNING:\\s+\\S+\\.aidl:\\d+|"\n    r"^Warning in \\.?/?out/soong/\\.intermediates/.*\\.jar:|"\n    r"^Type \\S+ is defined by both the program:|"\n    r"^(?:Warning:\\s+)?Missing class \\S+ \\(referenced from:|"\n    r"^warn:\\s+removing resource .* without required default value|"\n    r"^Android \\([^)]+\\) clang version |"\n    r"^(?:Target|Thread model|InstalledDir):\\s+|"\n    r"^\\s*\\(in-process\\)\\s*$|"\n    r\'^\\s*"?prebuilts/clang/.*clang(?:\\+\\+)?-real"?\\s+-cc1\\b|\'\n    r"^clang -cc1 version |"\n    r"^ignoring nonexistent directory |"\n    r"^Parsing out/soong/\\.intermediates/.*\\.cil|"\n    r"^(?:Destroying Parse Tree|Resolving AST|Qualifying Names|Compile post process)$|"\n    r"^\\s*(?:stdout|stderr):\\s*$|"\n    r"^make(?:\\[\\d+\\])?: (?:Entering|Leaving) directory |"\n    r"^scripts/kconfig/conf\\s+|^#\\s*$|^# configuration written to \\.config|"\n    r"^\\s+(?:GEN|CHK|UPD|CC|AS|AR|LD|DTC|GZIP|HOSTCC|HOSTLD|HOSTCXX|CALL|MODPOST|"\n    r"KSYM|SORTEX|SYSMAP|OBJCOPY|CAT|DEPMOD|INSTALL|RUSTC|BINDGEN|WRAP|SHIPPED)\\s+|"\n    r"^\\s+Using /mnt/build/(?:src/kernel|mainline-work)/|"\n    r":\\d+:\\s*warning:\\s*(?:ignoring type redefinition of|override: reassigning to symbol)|"\n    r"^config:\\s+warning:\\s+CONFIG_\\S+ is not known|"\n    r"gcc-version\\.sh: line \\d+: aarch64-linux-gnu-gcc: command not found|"\n    r"^depmod: WARNING: could not open modules\\.(?:order|builtin)|"\n    r"^WARNING: drivers/input/fingerprint/fpc_fps_mmi/fpc1020_mmi: \'FPS_(?:un)?register_notifier\' exported twice|"\n    r"^Duplicate key \'(?:BoardPlatform|ProductModel)\' with identical values found\\.|"\n    r"^Multiple same specifications for vendor\\.qti\\.ims\\.|"\n    r"EventLogTags\\.logtags:\\d+: warning: tag .* duplicated|"\n    r"^mkfs\\.erofs |^(?:Processing / \\.\\.\\.|Build completed\\.|------+|Filesystem (?:UUID|total ))|"\n    r"^Warning: \'avbtool add_hashtree_footer\' executed without an explicit|"\n    r"^--hash_algorithm option\\. Defaulting to sha1|"\n    r"^Please use \'--hash_algorithm sha256\'\\."\n    r")"\n)\n\nSECTION_RULES: list[tuple[str, re.Pattern]] = [\n    ("RESULT", EXIT_RE),\n    ("SOURCES & MANIFEST", COMMIT_RE),\n    ("SYNC & CLEANUP", re.compile(r"(?i)(?:cleanup:|repo (?:init|sync)|SYNC_ONLY)")),\n    ("CRDROID PATCHES", re.compile(r"(?i)(?:crDroid patch|applying patches)")),\n    ("KERNEL SOURCES & PATCHES", re.compile(r"(?i)(?:doha-mainline|linux-7\\.4|Applying:)")),\n    ("KERNEL TOOLCHAIN & CONFIG", re.compile(r"(?i)(?:toolchain:|kernel toolchain|bindgen|defconfig|olddefconfig|merge_config|camera sensor headers)")),\n    ("KERNEL BUILD", re.compile(r"(?i)(?:building (?:kernel|dtbs)|installing kernel modules|mainline kernel \\+|local-only sensor modules|camera modules skipped|rust/kernel\\.o|bindings::|arch/arm64/boot|__kbuild__)")),\n    ("MESA & DAEMONS", re.compile(r"(?i)(?:qcom-open-daemons|\\bmesa\\b|freedreno|meson\\s+(?:setup|compile)|radio-hal)")),\n    ("STAGING & PACKAGING", re.compile(r"(?i)(?:staged |wired NikGapps|vendor/doha-mainline|dynamic partitions total:|target files:|mainline images ready)")),\n    ("ANDROID BUILD", re.compile(r"(?i)(?:breakfast|mka\\s|soong|kati|^\\s*\\[\\s*\\d{1,3}%)")),\n]\n\nERR_FLOOD_LIMIT = 15\n\n\ndef paint(on: bool, code: str) -> str:\n    return code if on else ""\n\n\ndef terminal_width() -> int:\n    return max(60, min(160, shutil.get_terminal_size((110, 24)).columns))\n\n\ndef gutter(on: bool) -> str:\n    return f"{paint(on, DIM)}│{paint(on, RESET)} "\n\n\ndef detect_section(clean: str, current: str) -> str:\n    for name, rx in SECTION_RULES:\n        if rx.search(clean):\n            return name\n    return current\n\n\ndef write_section_header(out, on: bool, width: int, title: str, first: bool) -> None:\n    if not first:\n        out.write("\\n")\n    label = f" {title} "\n    fill = max(6, width - len(label) - 3)\n    bar = "─" * fill\n    out.write(\n        f"{paint(on, DIM)}╭─{paint(on, RESET)}"\n        f"{paint(on, BOLD + MAGENTA)}{label}{paint(on, RESET)}"\n        f"{paint(on, DIM)}{bar}{paint(on, RESET)}\\n"\n    )\n\n\ndef write_block(out, on: bool, width: int, icon: str, icon_color: str, text_color: str, value: str) -> None:\n    available = max(20, width - 4)\n    parts = textwrap.wrap(\n        value.strip().expandtabs(4),\n        width=available,\n        break_long_words=True,\n        break_on_hyphens=False,\n    ) or [""]\n    for index, part in enumerate(parts):\n        if index == 0:\n            lead = (\n                f"{paint(on, DIM)}│{paint(on, RESET)} "\n                f"{paint(on, icon_color)}{icon}{paint(on, RESET)} "\n            )\n        else:\n            lead = f"{paint(on, DIM)}│{paint(on, RESET)}   "\n        out.write(f"{lead}{paint(on, text_color)}{part}{paint(on, RESET)}\\n")\n\n\ndef default_state() -> dict:\n    return {\n        "pct": None,\n        "in_inc": False,\n        "in_detached": False,\n        "section": "",\n        "batch_kind": "",\n        "batch_count": 0,\n        "batch_last": "",\n        "err_shown": 0,\n        "err_suppressed": 0,\n        "wrote": False,\n    }\n\n\ndef load_state(path: str) -> dict:\n    st = default_state()\n    if not path:\n        return st\n    try:\n        raw = open(path, "r", encoding="utf-8").read().strip()\n        if not raw:\n            return st\n        if raw.startswith("{"):\n            obj = json.loads(raw)\n            if isinstance(obj, dict):\n                st.update({k: obj[k] for k in st if k in obj})\n                if st["pct"] is not None:\n                    st["pct"] = int(st["pct"])\n                return st\n        st["pct"] = int(raw)\n    except (FileNotFoundError, ValueError, json.JSONDecodeError):\n        pass\n    return st\n\n\ndef save_state(path: str, st: dict) -> None:\n    if not path:\n        return\n    with open(path, "w", encoding="utf-8") as f:\n        json.dump(st, f)\n\n\ndef flush_batch(out, on: bool, width: int, st: dict) -> bool:\n    kind = st.get("batch_kind", "")\n    count = int(st.get("batch_count", 0))\n    last = st.get("batch_last", "")\n    if not kind or count <= 0:\n        st["batch_kind"] = ""\n        st["batch_count"] = 0\n        st["batch_last"] = ""\n        return False\n\n    if kind == "cleanup":\n        noun = "tree" if count == 1 else "trees"\n        write_block(out, on, width, "✔", GREEN, GREEN, f"Removed {count} obsolete 4.14 {noun}")\n    elif kind == "apply":\n        noun = "patch" if count == 1 else "patches"\n        tail = f" (last: {last[:68]}{\'…\' if len(last) > 68 else \'\'})" if last else ""\n        write_block(out, on, width, "✔", GREEN, GREEN, f"Applied {count} kernel {noun}{tail}")\n    elif kind == "cargo":\n        noun = "step" if count == 1 else "steps"\n        write_block(out, on, width, "·", DIM, DIM, f"Cargo build: {count} crate {noun} completed")\n    elif kind == "kbuild":\n        if count >= 2:\n            write_block(out, on, width, "·", DIM, DIM, f"Compiled {count} kernel objects")\n\n    st["batch_kind"] = ""\n    st["batch_count"] = 0\n    st["batch_last"] = ""\n    st["wrote"] = True\n    return True\n\n\ndef flush_err_suppressed(out, on: bool, width: int, st: dict) -> bool:\n    sup = int(st.get("err_suppressed", 0))\n    if sup <= 0:\n        return False\n    write_block(\n        out, on, width, "▲", YELLOW, YELLOW,\n        f"(+{sup} more error line(s) collapsed in Clean view — switch to Full Raw for every line)",\n    )\n    st["err_suppressed"] = 0\n    st["wrote"] = True\n    return True\n\n\ndef ensure_section(out, on: bool, width: int, st: dict, clean: str) -> None:\n    target = detect_section(clean, st["section"])\n    if target and target != st["section"]:\n        flush_batch(out, on, width, st)\n        if target == "RESULT":\n            flush_err_suppressed(out, on, width, st)\n        write_section_header(out, on, width, target, first=not st["wrote"])\n        st["section"] = target\n        st["wrote"] = True\n\n\ndef classify(text: str, st: dict):\n    if "\\r" in text:\n        parts = [seg for seg in text.split("\\r") if seg.strip()]\n        text = parts[-1] if parts else ""\n    clean = ANSI_RE.sub("", text).rstrip()\n    if not clean.strip():\n        return "blank", clean\n\n    if INC_START_RE.match(clean):\n        st["in_inc"] = True\n        return "noise", clean\n    if st["in_inc"]:\n        if INC_END_RE.match(clean):\n            st["in_inc"] = False\n        return "noise", clean\n    if INC_END_RE.match(clean):\n        return "noise", clean\n\n    if DETACHED_START_RE.match(clean):\n        st["in_detached"] = True\n        return "noise", clean\n    if st["in_detached"]:\n        if DETACHED_END_RE.match(clean):\n            st["in_detached"] = False\n        return "noise", clean\n\n    m_clean = CLEANUP_414_RE.match(clean)\n    if m_clean:\n        return "batch_cleanup", m_clean.group(1).strip()\n\n    m_apply = APPLYING_PATCH_RE.match(clean)\n    if m_apply:\n        return "batch_apply", m_apply.group(1).strip()\n\n    if CARGO_CRATE_RE.match(clean):\n        return "batch_cargo", clean.strip()\n\n    if KBUILD_STEP_RE.match(clean):\n        return "batch_kbuild", clean.strip()\n\n    exit_match = EXIT_RE.search(clean)\n    if exit_match:\n        return ("exit_ok", clean) if exit_match.group(1) == "0" else ("exit_fail", clean)\n\n    if COMMIT_RE.search(clean):\n        return "commit", clean\n\n    if SUCCESS_RE.search(clean):\n        return "success", clean\n\n    progress = PROGRESS_RE.match(clean)\n    if progress:\n        if progress.group(4).lstrip().startswith("including "):\n            return "noise", clean\n        return "progress", progress\n\n    if NOISE_RE.search(clean):\n        return "noise", clean\n\n    if ERROR_RE.search(clean):\n        return "error", clean\n\n    if WARN_RE.search(clean):\n        return "warning", clean\n\n    if PHASE_RE.search(clean):\n        return "phase", clean\n\n    return "info", clean\n\n\ndef dedupe_key(kind: str, value) -> str | None:\n    if kind not in ("warning", "info", "phase", "success", "commit"):\n        return None\n    key = re.sub(r"^\\d{2}:\\d{2}:\\d{2}\\s+", "", str(value))\n    key = re.sub(r"\\s+", " ", key.strip())\n    return key or None\n\n\ndef emit(out, on: bool, width: int, kind: str, value, st: dict) -> bool:\n    if kind in ("blank", "noise"):\n        return False\n\n    if kind.startswith("batch_"):\n        bkind = kind[6:]\n        probe_map = {\n            "cleanup": "cleanup:",\n            "apply": "Applying:",\n            "cargo": "bindgen",\n            "kbuild": "__kbuild__",\n        }\n        ensure_section(out, on, width, st, probe_map.get(bkind, ""))\n        if st["batch_kind"] and st["batch_kind"] != bkind:\n            flush_batch(out, on, width, st)\n        st["batch_kind"] = bkind\n        st["batch_count"] += 1\n        st["batch_last"] = str(value)\n        if bkind == "apply" and st["batch_count"] in (1, 50, 100, 150, 200, 250, 300):\n            if st["batch_count"] == 1:\n                write_block(out, on, width, "·", DIM, DIM, "Applying Linux 7.4 patch series…")\n            else:\n                write_block(out, on, width, "·", DIM, DIM, f"… {st[\'batch_count\']} kernel patches applied")\n            st["wrote"] = True\n            return True\n        if bkind == "cargo" and st["batch_count"] == 1:\n            write_block(out, on, width, "·", DIM, DIM, "Building Rust host tool crates (bindgen-cli)…")\n            st["wrote"] = True\n            return True\n        if bkind == "kbuild" and st["batch_count"] in (1, 250, 500, 1000, 1500, 2000, 3000):\n            if st["batch_count"] == 1:\n                write_block(out, on, width, "·", DIM, DIM, "Compiling Linux 7.4 kernel & modules…")\n            else:\n                write_block(out, on, width, "·", DIM, DIM, f"… {st[\'batch_count\']} kernel objects compiled")\n            st["wrote"] = True\n            return True\n        return False\n\n    flushed = flush_batch(out, on, width, st)\n\n    if kind == "progress":\n        ensure_section(out, on, width, st, "[ 0% 0/1]")\n        match = value\n        pct = int(match.group(1))\n        done = int(match.group(2) or 0)\n        total = int(match.group(3) or 0)\n        target = match.group(4).strip()\n        if st["pct"] is not None and pct == st["pct"] and pct < 100:\n            return flushed\n        st["pct"] = pct\n        bar_width = min(18, max(8, width - 62))\n        filled = min(bar_width, max(0, round(pct * bar_width / 100)))\n        bar = "▰" * filled + "▱" * (bar_width - filled)\n        bracket = f"[{pct:3d}% {done}/{total}]" if total else f"[{pct:3d}%]"\n        room = max(12, width - bar_width - len(bracket) - 8)\n        if len(target) > room:\n            target = target[: room - 1] + "…"\n        out.write(\n            f"{gutter(on)}{paint(on, BLUE)}{bar}{paint(on, RESET)} "\n            f"{paint(on, BOLD)}{bracket}{paint(on, RESET)} {target}\\n"\n        )\n        st["wrote"] = True\n        return True\n\n    clean_str = str(value).strip()\n    ensure_section(out, on, width, st, clean_str)\n\n    if kind == "exit_ok":\n        flush_err_suppressed(out, on, width, st)\n        write_block(out, on, width, "✔", GREEN, GREEN, clean_str)\n        st["wrote"] = True\n        return True\n\n    if kind == "exit_fail":\n        flush_err_suppressed(out, on, width, st)\n        write_block(out, on, width, "✖", RED, RED, clean_str)\n        st["wrote"] = True\n        return True\n\n    if kind == "error":\n        is_crit = bool(CRITICAL_ERR_RE.search(clean_str))\n        if not is_crit and st["err_shown"] >= ERR_FLOOD_LIMIT:\n            st["err_suppressed"] += 1\n            return flushed\n        if is_crit:\n            flush_err_suppressed(out, on, width, st)\n        else:\n            st["err_shown"] += 1\n        write_block(out, on, width, "✖", RED, RED, clean_str)\n        st["wrote"] = True\n        return True\n\n    if kind in ("success", "phase"):\n        flush_err_suppressed(out, on, width, st)\n        st["err_shown"] = 0\n\n    if kind == "commit":\n        write_block(out, on, width, "★", BOLD + CYAN, BOLD + CYAN, clean_str)\n        st["wrote"] = True\n        return True\n    if kind == "phase":\n        write_block(out, on, width, "▸", CYAN, CYAN, clean_str)\n        st["wrote"] = True\n        return True\n    if kind == "success":\n        write_block(out, on, width, "✔", GREEN, GREEN, clean_str)\n        st["wrote"] = True\n        return True\n    if kind == "warning":\n        write_block(out, on, width, "▲", YELLOW, YELLOW, clean_str)\n        st["wrote"] = True\n        return True\n\n    write_block(out, on, width, "·", DIM, "", clean_str)\n    st["wrote"] = True\n    return True\n\n\ndef main() -> int:\n    parser = argparse.ArgumentParser()\n    parser.add_argument("chunk", nargs="?")\n    parser.add_argument("--pending", default="")\n    parser.add_argument("--state", default="")\n    parser.add_argument("--seen", default="")\n    parser.add_argument("--skip-first", action="store_true")\n    parser.add_argument("--flush", action="store_true")\n    parser.add_argument("--color", choices=("auto", "always", "never"), default="auto")\n    args = parser.parse_args()\n\n    if args.color == "always":\n        on = True\n    elif args.color == "never":\n        on = False\n    else:\n        on = bool(sys.stdout.isatty()) and not os.environ.get("NO_COLOR")\n    if os.environ.get("FORCE_COLOR", "").lower() in ("1", "true", "yes", "always"):\n        on = True\n\n    pending = ""\n    if args.pending:\n        try:\n            with open(args.pending, "r", encoding="utf-8", errors="replace") as f:\n                pending = f.read()\n        except FileNotFoundError:\n            pass\n\n    seen = set()\n    if args.seen:\n        try:\n            with open(args.seen, "r", encoding="utf-8", errors="replace") as f:\n                seen = {line.rstrip("\\n") for line in f if line.strip()}\n        except FileNotFoundError:\n            pass\n\n    st = load_state(args.state)\n    width = terminal_width()\n    tail = pending\n\n    def _process_line(line: str) -> None:\n        kind, value = classify(line, st)\n        key = dedupe_key(kind, value)\n        if key is not None:\n            if key in seen:\n                return\n            seen.add(key)\n        if emit(sys.stdout, on, width, kind, value, st):\n            sys.stdout.flush()\n\n    if args.chunk and args.chunk != "-":\n        with open(args.chunk, "r", encoding="utf-8", errors="replace") as f:\n            data = pending + f.read()\n        if data and data.endswith("\\n"):\n            body, tail = data, ""\n        else:\n            cut = data.rfind("\\n")\n            body, tail = (data[: cut + 1], data[cut + 1:]) if cut >= 0 else ("", data)\n        lines = body.splitlines()\n        if args.skip_first and lines:\n            lines = lines[1:]\n        for line in lines:\n            _process_line(line)\n    elif not args.flush:\n        if hasattr(sys.stdin, "reconfigure"):\n            sys.stdin.reconfigure(encoding="utf-8", errors="replace")\n        skipped = False\n        for raw in sys.stdin:\n            line = tail + raw\n            tail = ""\n            if not line.endswith("\\n"):\n                tail = line\n                continue\n            line = line.rstrip("\\r\\n")\n            if args.skip_first and not skipped:\n                skipped = True\n                continue\n            _process_line(line)\n\n    if args.flush:\n        if tail:\n            _process_line(tail)\n            tail = ""\n        flushed = flush_batch(sys.stdout, on, width, st)\n        flushed = flush_err_suppressed(sys.stdout, on, width, st) or flushed\n        if flushed:\n            sys.stdout.flush()\n\n    if args.pending:\n        with open(args.pending, "w", encoding="utf-8") as f:\n            f.write(tail)\n    save_state(args.state, st)\n    if args.seen:\n        with open(args.seen, "w", encoding="utf-8") as f:\n            for key in list(seen)[-400:]:\n                f.write(key + "\\n")\n\n    sys.stdout.flush()\n    return 0\n\n\nif __name__ == "__main__":\n    raise SystemExit(main())\n',
    '--bugreport': '#!/usr/bin/env python3\n"""Deep, section-aware Android 17 / doha bugreport scanner.\n\nUsage:\n    python3 tools/studio.py --bugreport <bugreport.zip | bugreport.txt>\n    python3 tools/studio.py --bugreport --area selinux <bugreport.zip>\n    python3 tools/studio.py --bugreport --max 10 <bugreport.zip>\n\nScans both the main bugreport text and (when given a .zip) embedded\nFS/data/tombstones/* and FS/data/anr/* files. Uses dumpstate section headers\nto skip 500k+ lines of non-bug checkin/flags dumps while catching:\n  - CRITICAL: kernel panics/BUG/WARNING/OOM/SSR (KERNEL LOG + LAST KMSG),\n    Java crashes (with exception + frame), native tombstones (signal + abort +\n    backtrace), ANRs, watchdogs, LAST LOGCAT pre-reboot crashes, Dropbox crashes\n  - HIGH: SELinux avc: denied (aggregated by rule + allow hint), dead HALs,\n    Binder failed transactions (with PID->process resolution), init service\n    crash-loops, LMKD/am_kill/PSI memory pressure, storage/EROFS/ext4/f2fs errors\n  - MEDIUM: telephony/IMS/modem, connectivity/Wi-Fi/BT/NFC/IPA, audio/video/\n    camera/Dolby, DRM L1/L3, thermal/power/suspend, permissions/resources\n  - INFO: device/build/RAM/ZRAM/PSI/storage snapshot + dumpstate diagnostics\n"""\nfrom __future__ import annotations\n\nimport argparse\nimport collections\nimport io\nimport os\nimport re\nimport sys\nimport zipfile\n\nsys.dont_write_bytecode = True\n\n# Color helpers (auto-enabled on TTY or FORCE_COLOR=1, e.g. TUI inline streamer)\n_COLOR = (\n    os.environ.get("FORCE_COLOR", "").lower() in ("1", "true", "yes", "always")\n    or (sys.stdout.isatty() and not os.environ.get("NO_COLOR"))\n)\nRST = "\\033[0m" if _COLOR else ""\nBLD = "\\033[1m" if _COLOR else ""\nDIM = "\\033[2m" if _COLOR else ""\nRED = "\\033[1;31m" if _COLOR else ""\nYEL = "\\033[1;33m" if _COLOR else ""\nGRN = "\\033[1;32m" if _COLOR else ""\nCYN = "\\033[1;36m" if _COLOR else ""\nMAG = "\\033[1;35m" if _COLOR else ""\n\n# Section header: ------ SECTION NAME (cmd) ------\nSEC_HDR = re.compile(r"^------\\s+(.+?)\\s+------$")\nSEC_DUR = re.compile(r"^([0-9.]+)s was the duration of \'([^\']+)\'$")\n\n# Sections whose bulk payload is huge non-error data (CSV/JSON/stack dumps)\nSKIP_SECTIONS = (\n    "CHECKIN BATTERYSTATS",\n    "CHECKIN PROCSTATS",\n    "CHECKIN USAGESTATS",\n    "CHECKIN PACKAGE",\n    "CHECKIN NETSTATS",\n    "SYSTEM BUILD-TIME RELEASE FLAGS",\n    "SYSTEM_EXT BUILD-TIME RELEASE FLAGS",\n    "PRODUCT BUILD-TIME RELEASE FLAGS",\n    "VENDOR BUILD-TIME RELEASE FLAGS",\n    "VM TRACES JUST NOW",\n    "VMALLOC INFO",\n    "BINDER TRANSACTIONS",\n    "BINDER STATE",\n    "BINDER STATS",\n    "BINDER TRANSACTION LOG",\n    "APP SERVICES PLATFORM",\n    "APP SERVICES NON-PLATFORM",\n    "APP PROVIDERS PLATFORM",\n    "APP PROVIDERS NON-PLATFORM",\n    "STATSDSTATS",\n)\n\n# Android 17 threadtime+uid logcat: uid can be numeric OR name (root/system/radio/u0_a123)\nLOGCAT_RE = re.compile(\n    r"^(\\d\\d-\\d\\d \\d\\d:\\d\\d:\\d\\d\\.\\d+)\\s+(\\S+)\\s+(\\d+)\\s+(\\d+)\\s+([FEWI])\\s+([^:]*):\\s?(.*)$"\n)\nNOISE_TAGS = re.compile(\n    r"dumpstate|lshal|^binder$|ProcStatsManager|TraceableOnGlobalLayout|"\n    r"SELinux$|^audit|WindowManagerShell|StatsCompanionService|^statsd$|"\n    r"^perfetto|core-|^CORE|DebugLogger|^knrq$|^keystore2$"\n)\n\n# Kernel / Panic / SSR / Service crash-loop patterns\nKERNEL_CRIT_RE = re.compile(\n    r"Kernel panic|(?-i:\\bBUG:)|(?-i:\\bOops:)|Unable to handle kernel|Internal error:|"\n    r"SError Interrupt|WARNING:\\s*CPU:|Out of memory:\\s*Killed process|"\n    r"Fatal error on \\w+|subsystem_restart_dev\\(\\)|Watchdog bark|Watchdog bite|"\n    r"EXT4-fs error|F2FS-fs error|erofs:.*(?:error|corrupt|failed)|"\n    r"blk_update_request:\\s*I/O error|mmc\\d+:.*error",\n    re.I,\n)\nINIT_CRASH_RE = re.compile(\n    r"init:\\s*(?:Service \'([^\']+)\' .*exited with status ([1-9]\\d*)|"\n    r"Critical process \'([^\']+)\' exited|"\n    r"Service \'([^\']+)\' .*restarting)",\n    re.I,\n)\n\n# SELinux AVC parser\nAVC_RE = re.compile(\n    r"avc:\\s*denied\\s*\\{\\s*([^}]+?)\\s*\\}.*?"\n    r"scontext=u:r:([^:]+):.*?"\n    r"tcontext=u:[^:]+:([^:]+):.*?"\n    r"tclass=(\\S+)"\n)\n\n# Crash & ANR signatures\nJAVA_CRASH_RE = re.compile(r"FATAL EXCEPTION(?:\\s+IN SYSTEM PROCESS)?")\nNATIVE_FATAL_RE = re.compile(r"Fatal signal (\\d+)\\s*\\(([^)]+)\\).*?\\bin tid (\\d+) \\(([^)]*)\\)")\nNATIVE_PID_RE = re.compile(r"\\bpid (\\d+) \\(([^)]*)\\)")\nANR_RE = re.compile(r"\\bANR in\\s+([^\\s(]+)(?:\\s*\\(([^)]+)\\))?")\nWATCHDOG_RE = re.compile(r"WATCHDOG KILLING SYSTEM PROCESS")\nPROC_RE = re.compile(r"\\bProcess:\\s*([A-Za-z0-9_.]+(?::[A-Za-z0-9_.]+)*)")\nEXC_RE = re.compile(r"([A-Za-z0-9_.$]+(?:Exception|Error))(?::\\s*(.*))?")\n\n# Binder failed transaction log\nBINDER_FAIL_RE = re.compile(\n    r"from\\s+(\\d+):\\d+\\s+to\\s+(\\d+):\\d+\\s+context\\s+(\\S+).*?ret\\s+\\d+/(-?\\d+)"\n)\nBINDER_ERR_NAMES = {\n    "-28": "ENOSPC (binder buffer full)",\n    "-1": "EPERM / failed reply",\n    "-29189": "DEAD_OBJECT",\n    "-29201": "BR_FAILED_REPLY",\n    "-12": "ENOMEM",\n    "-11": "EAGAIN",\n}\n\n# Event log am_kill / am_anr / am_crash\nAM_KILL_RE = re.compile(r"am_kill\\s*:\\s*\\[(\\d+),(\\d+),([^,]+),(-?\\d+),([^\\]]+)\\]")\nAM_ANR_RE = re.compile(r"am_anr\\s*:\\s*\\[(\\d+),(\\d+),([^,]+),[^,]+,([^\\]]+)\\]")\nAM_CRASH_RE = re.compile(r"am_crash\\s*:\\s*\\[(\\d+),(\\d+),([^,]+),[^,]+,([^,]+),([^,\\]]*)")\n\n# ps -A line: USER PID PPID ... NAME\nPS_LINE_RE = re.compile(r"^\\S+\\s+\\S+\\s+(\\d+)\\s+\\d+\\s+\\d+\\s+.*?\\s(\\S+)$")\n\n# Area regex groups (logcat + targeted dumpsys lines)\nLOG_AREAS: dict[str, list[tuple[str, re.Pattern]]] = {\n    "telephony": [\n        ("IMS / VoLTE / Modem / RIL", re.compile(\n            r"\\b(ImsRegistration|ImsPhoneCallTracker|VoLTE|modem|no sim|"\n            r"SIM.*(error|absent)|data call|RILJ.*error|RilRequest.*fail|QtiTelephony)\\b", re.I)),\n    ],\n    "connectivity": [\n        ("Wi-Fi / Tethering / IPA / BT / NFC", re.compile(\n            r"wifirtt|WifiService.*fail|wpa_supplicant.*fail|hostapd|OffloadHal|"\n            r"ipacm|bluetooth.*fail|bt_btif.*err|NxpNfc|nfc.*ENOTCONN", re.I)),\n    ],\n    "audio-video": [\n        ("Audio / Dolby / Camera / Codec", re.compile(\n            r"audio_hw.*(?:err|fail)|AudioFlinger.*(?:err|fail|underrun)|"\n            r"dms@2\\.0|DaxUI|QC2V4l2|OMX-VDEC|CameraService.*(?:err|fail)|CamX.*ERR", re.I)),\n    ],\n    "drm": [\n        ("Widevine / OEMCrypto / L1-L3", re.compile(\n            r"WVCdm|IsSecurityLevelSupported|security_level|liboemcrypto|"\n            r"oemcrypto_adapter|Falling back to L3|L3 Initialized|"\n            r"(?:CANNOT LINK EXECUTABLE|linker).*(?:drm|widevine|oemcrypto)", re.I)),\n    ],\n    "storage": [\n        ("Storage / FS / SQLite errors", re.compile(\n            r"ENOSPC|No space left|EXT4-fs error|F2FS-fs error|erofs:.*err|"\n            r"SQLite(?:DiskIO|Full|CantOpen|Corrupt)?Exception|I/O error", re.I)),\n    ],\n    "thermal-power": [\n        ("Thermal throttling", re.compile(\n            r"Thermal Status:\\s*[2-6]|mName=skin,\\s*mStatus=[2-6]|"\n            r"thermal.*(?:throttl|trip)|overheat|shutdown.*temp", re.I)),\n        ("Suspend / Wakelock / ICNSS", re.compile(\n            r"pm_suspend_noirq|dpm_run_callback|failed to suspend|"\n            r"Some devices failed to suspend|icnss.*(?:err|fail|Invalid HDD)|"\n            r"FW[- ]down|critical event\\(s\\) in flight", re.I)),\n    ],\n    "permissions": [\n        ("Privapp / Permissions / Security", re.compile(\n            r"privapp|not whitelisted|Missing permission|Permission Denial|"\n            r"SecurityException|Do not have permissions to set \'", re.I)),\n        ("Missing Resources (0x7f real vs dump)", re.compile(\n            r"NotFoundException|No package ID|Invalid resource ID")),\n    ],\n    "binder-hal": [\n        ("Service / HAL / Binder errors", re.compile(\n            r"ServiceNotFoundException|Unable to start service|"\n            r"Failed to get .*service|DeadObjectException|Binder died|"\n            r"Waiting for service .*timed out|HwBinder.*fail", re.I)),\n    ],\n}\n\nALL_AREAS = [\n    "panics", "crashes", "selinux", "binder-hal", "memory-lmkd",\n    "storage", "telephony", "connectivity", "audio-video",\n    "drm", "thermal-power", "permissions", "diagnostics",\n]\n\n\ndef _scan_zip_extras(zf: zipfile.ZipFile) -> tuple[list[dict], list[dict]]:\n    """Parse FS/data/tombstones/* and FS/data/anr/* inside a bugreport .zip."""\n    tombstones: list[dict] = []\n    anr_files: list[dict] = []\n    for name in sorted(zf.namelist()):\n        if "/tombstones/tombstone_" in name and not name.endswith(".pb"):\n            try:\n                txt = zf.read(name).decode("utf-8", errors="replace")\n            except Exception:\n                continue\n            info = {"file": os.path.basename(name), "cmd": "?", "sig": "?", "abort": "", "frames": []}\n            in_bt = False\n            for ln in txt.splitlines()[:200]:\n                if ln.startswith("Cmdline:"):\n                    info["cmd"] = ln.split(":", 1)[1].strip()\n                elif ln.startswith("signal "):\n                    info["sig"] = ln.strip()\n                elif ln.startswith("Abort message:"):\n                    info["abort"] = ln.split(":", 1)[1].strip()[:140]\n                elif ln.strip() == "backtrace:":\n                    in_bt = True\n                elif in_bt:\n                    s = ln.strip()\n                    if s.startswith("#0"):\n                        info["frames"].append(s[:120])\n                        if len(info["frames"]) >= 3:\n                            in_bt = False\n                    elif not s:\n                        in_bt = False\n            tombstones.append(info)\n        elif "/anr/anr_" in name:\n            try:\n                head = zf.read(name)[:4096].decode("utf-8", errors="replace")\n            except Exception:\n                continue\n            cmd = subj = ""\n            for ln in head.splitlines()[:30]:\n                if ln.startswith("Cmd line:"):\n                    cmd = ln.split(":", 1)[1].strip()\n                elif ln.startswith("Subject:"):\n                    subj = ln.split(":", 1)[1].strip()[:140]\n            anr_files.append({"file": os.path.basename(name), "cmd": cmd or "?", "subject": subj})\n    return tombstones, anr_files\n\n\ndef open_bugreport(path: str):\n    if path.endswith(".zip"):\n        zf = zipfile.ZipFile(path)\n        tombstones, anr_files = _scan_zip_extras(zf)\n        candidates = [n for n in zf.namelist() if n.endswith(".txt") and "bugreport" in n.lower()]\n        if not candidates:\n            candidates = [n for n in zf.namelist() if n.endswith(".txt")]\n        if not candidates:\n            raise FileNotFoundError(f"No bugreport .txt found inside {path}")\n        # Pick largest .txt (main dumpstate output)\n        main_txt = max(candidates, key=lambda n: zf.getinfo(n).file_size)\n        return io.TextIOWrapper(zf.open(main_txt), encoding="utf-8", errors="replace"), zf, tombstones, anr_files\n    return open(path, encoding="utf-8", errors="replace"), None, [], []\n\n\ndef main() -> int:\n    ap = argparse.ArgumentParser(description="Deep Android 17 / doha bugreport scanner")\n    ap.add_argument("path", help="Path to bugreport .zip or .txt")\n    ap.add_argument("--area", choices=ALL_AREAS, help="Show only one specific area")\n    ap.add_argument("--max", type=int, default=8, help="Max sample lines per group (default: 8)")\n    a = ap.parse_args()\n\n    try:\n        fh, zf, zip_tombstones, zip_anrs = open_bugreport(a.path)\n    except Exception as exc:\n        print(f"{RED}ERROR: Cannot open bugreport: {exc}{RST}", file=sys.stderr)\n        return 1\n\n    # Collected telemetry\n    meta: dict[str, str] = {}\n    meminfo: dict[str, int] = {}\n    psi_mem: list[str] = []\n    df_alerts: list[str] = []\n    erofs_mounts: list[str] = []\n    pid_map: dict[str, str] = {}\n\n    # Critical findings\n    panics: list[tuple[str, str]] = []          # (source_section, line)\n    panic_seen: set[str] = set()\n    init_restarts: collections.Counter = collections.Counter()\n    java_crashes: collections.Counter = collections.Counter()\n    native_crashes: collections.Counter = collections.Counter()\n    anrs: collections.Counter = collections.Counter()\n    watchdogs: collections.Counter = collections.Counter()\n    last_logcat_crits: list[str] = []\n    dropbox_counts: collections.Counter = collections.Counter()\n\n    # High findings\n    avc_sys: collections.Counter = collections.Counter()\n    avc_app: collections.Counter = collections.Counter()\n    avc_sample: dict[tuple, str] = {}\n    binder_fails: collections.Counter = collections.Counter()\n    dead_hals: list[str] = []\n    am_kills: collections.Counter = collections.Counter()\n    am_low_mem: int = 0\n    lmkd_kills: collections.Counter = collections.Counter()\n\n    # Medium / Area findings\n    area_counts: dict[str, collections.Counter] = {k: collections.Counter() for k in LOG_AREAS}\n    area_samples: dict[str, dict[str, list[str]]] = {\n        k: collections.defaultdict(list) for k in LOG_AREAS\n    }\n    area_seen: set[tuple[str, str, str]] = set()\n    real_res_bugs: list[str] = []\n    dump_res_noise: int = 0\n\n    # Diagnostics & Error tags\n    error_tags: collections.Counter = collections.Counter()\n    error_tag_sample: dict[str, str] = {}\n    slow_sections: list[tuple[float, str]] = []\n    dumpstate_errs: collections.Counter = collections.Counter()\n    power_summary: list[str] = []\n\n    # Streaming state\n    section = "HEADER"\n    skip_section = False\n    in_dropbox_svc = False\n    in_bstats_summary = False\n    java_ctx: dict | None = None    # active Java crash capture window\n    native_ctx: dict | None = None  # active F DEBUG tombstone capture window\n    calltrace_left = 0\n\n    with fh:\n        for raw in fh:\n            line = raw.rstrip("\\r\\n")\n\n            # 1. Track dumpstate section boundaries\n            if line.startswith("------ "):\n                java_ctx = None\n                native_ctx = None\n                calltrace_left = 0\n                in_dropbox_svc = False\n                in_bstats_summary = False\n                m_sec = SEC_HDR.match(line)\n                if m_sec:\n                    title = m_sec.group(1)\n                    m_dur = SEC_DUR.match(title)\n                    if m_dur:\n                        dur_s = float(m_dur.group(1))\n                        if dur_s >= 10.0:\n                            slow_sections.append((dur_s, m_dur.group(2)))\n                        continue\n                    section = title\n                    skip_section = any(title.startswith(sk) for sk in SKIP_SECTIONS)\n                continue\n\n            if skip_section:\n                continue\n\n            # 2. Header metadata (before first ------ section)\n            if section == "HEADER":\n                for k in ("Build:", "Build fingerprint:", "Bootloader:", "Radio:",\n                          "Android SDK version:", "Kernel:", "Uptime:"):\n                    if line.startswith(k):\n                        meta[k[:-1]] = line.split(":", 1)[1].strip()[:120]\n                if "androidboot.bootreason=" in line:\n                    mb = re.search(r"androidboot\\.bootreason=(\\S+)", line)\n                    if mb:\n                        meta["Bootreason"] = mb.group(1)\n                if "could not kill command" in line:\n                    dumpstate_errs["pidfd/SIGKILL kill failure"] += 1\n                continue\n\n            # 3. Structured non-logcat sections\n            if section.startswith("PSI memory"):\n                if line.startswith(("some ", "full ")):\n                    psi_mem.append(line.strip())\n                continue\n\n            if section.startswith("MEMORY INFO"):\n                parts = line.split()\n                if len(parts) >= 2 and parts[0].endswith(":"):\n                    try:\n                        meminfo[parts[0][:-1]] = int(parts[1])\n                    except ValueError:\n                        pass\n                continue\n\n            if section.startswith("FILESYSTEMS & FREE SPACE"):\n                parts = line.split()\n                if len(parts) >= 6 and parts[4].endswith("%"):\n                    try:\n                        pct = int(parts[4][:-1])\n                    except ValueError:\n                        pct = 0\n                    mnt = parts[5]\n                    if pct >= 85 and mnt != "/" and not mnt.startswith(("/apex", "/system", "/vendor", "/product", "/odm")):\n                        df_alerts.append(f"{mnt}: {parts[4]} used ({parts[2]}/{parts[1]} 1K-blocks)")\n                continue\n\n            if section.startswith("SYSTEM PROPERTIES"):\n                if "[ro.boot.selinux]" in line or "[ro.build.type]" in line or "[ro.crdroid.version]" in line:\n                    mp = re.match(r"^\\[([^\\]]+)\\]:\\s*\\[([^\\]]*)\\]", line)\n                    if mp:\n                        meta[mp.group(1)] = mp.group(2)\n                continue\n\n            if section.startswith("PROCESSES AND THREADS"):\n                mps = PS_LINE_RE.match(line)\n                if mps and mps.group(1) not in pid_map:\n                    pid_map[mps.group(1)] = mps.group(2)\n                continue\n\n            if section.startswith("HARDWARE HALS"):\n                if any(k in line.lower() for k in ("dead", "unreachable", "exited", "crashed")):\n                    if not line.startswith(("VINTF", "Interface", "---", "DM")):\n                        dead_hals.append(line.strip()[:140])\n                continue\n\n            if section.startswith("BINDER FAILED TRANSACTION LOG"):\n                mbf = BINDER_FAIL_RE.search(line)\n                if mbf:\n                    fpid, tpid, ctx, ret = mbf.groups()\n                    binder_fails[(fpid, tpid, ctx, ret)] += 1\n                continue\n\n            if section.startswith("ANR FILES"):\n                if "anr_" in line and not line.startswith("total"):\n                    anrs[f"ANR file: {line.strip()[:100]}"] += 1\n                continue\n\n            if section.startswith("VM TRACES AT LAST ANR"):\n                if line.startswith(("Cmd line:", "Subject:")):\n                    meta.setdefault("Last ANR", "")\n                    meta["Last ANR"] = (meta["Last ANR"] + " | " + line.strip()).strip(" | ")[:140]\n                continue\n\n            # 4. DUMPSYS targeted sub-services (dropbox + batterystats summary)\n            if section.startswith("DUMPSYS"):\n                if line.startswith("DUMP OF SERVICE "):\n                    svc = line[16:].strip()\n                    in_dropbox_svc = (svc == "dropbox")\n                    in_bstats_summary = (svc == "batterystats")\n                    continue\n                if in_dropbox_svc:\n                    # Lines like: 2026-12-11 22:14:01 system_app_crash (text, 1234 bytes)\n                    md = re.match(r"^\\d{4}-\\d\\d-\\d\\d \\d\\d:\\d\\d:\\d\\d\\s+(\\S+)\\s+\\(", line)\n                    if md:\n                        tag = md.group(1)\n                        if any(k in tag for k in ("crash", "anr", "tombstone", "wtf", "kmsg", "watchdog", "restart", "lowmem")):\n                            dropbox_counts[tag] += 1\n                    continue\n                if in_bstats_summary:\n                    if re.match(r"^\\s*(?:Time on battery:|Screen on:|Discharge:|Estimated battery capacity:|Total partial wakelock time:)", line):\n                        if len(power_summary) < 8:\n                            power_summary.append(line.strip()[:130])\n                    continue\n                # Also catch thermal status inside dumpsys thermalservice\n                if "Thermal Status:" in line or "mName=skin," in line:\n                    for lbl, rx in LOG_AREAS["thermal-power"]:\n                        if rx.search(line):\n                            key = ("thermal-power", lbl, line.strip()[:120])\n                            if key not in area_seen:\n                                area_seen.add(key)\n                                area_counts["thermal-power"][lbl] += 1\n                                if len(area_samples["thermal-power"][lbl]) < a.max:\n                                    area_samples["thermal-power"][lbl].append(line.strip()[:160])\n                continue\n\n            # 5. Dumpstate self-errors anywhere in log sections\n            if "could not kill command" in line:\n                dumpstate_errs["pidfd/SIGKILL kill failure"] += 1\n            elif "*** command \'" in line and "Error after" in line:\n                dumpstate_errs["dumpstate subcommand error"] += 1\n\n            # 6. SELinux AVC check across KERNEL LOG, LAST KMSG, SYSTEM LOG, LAST LOGCAT\n            if "avc:" in line and "denied" in line:\n                ma = AVC_RE.search(line)\n                if ma:\n                    perms, scon, tcon, tcls = ma.group(1).strip(), ma.group(2), ma.group(3), ma.group(4)\n                    rule = (scon, tcon, tcls, perms)\n                    if scon.startswith(("untrusted_app", "isolated_app", "dumpstate")):\n                        avc_app[rule] += 1\n                    else:\n                        avc_sys[rule] += 1\n                    avc_sample.setdefault(rule, line.strip()[:160])\n\n            # 7. KERNEL LOG & LAST KMSG deep panic / warning / OOM / SSR / init-restart check\n            is_ksec = section.startswith(("KERNEL LOG", "LAST KMSG"))\n            if is_ksec:\n                if calltrace_left > 0:\n                    s = line.strip()\n                    if s and len(panics) < 80:\n                        panics.append((section.split("(")[0].strip(), "  " + s[:150]))\n                    calltrace_left -= 1\n                if KERNEL_CRIT_RE.search(line) and "ramoops: attached" not in line:\n                    norm = re.sub(r"^\\[\\s*[0-9.]+\\]\\s*|^\\d\\d-\\d\\d \\d\\d:\\d\\d:\\d\\d\\.\\d+\\s+\\S+\\s+\\d+\\s+\\d+\\s+\\w\\s+[^:]*:\\s*", "", line).strip()\n                    if norm not in panic_seen:\n                        panic_seen.add(norm)\n                        panics.append((section.split("(")[0].strip(), line.strip()[:170]))\n                        if "WARNING: CPU:" in line or "Call trace:" in line or "Kernel panic" in line or "BUG:" in line:\n                            calltrace_left = 4\n                mi = INIT_CRASH_RE.search(line)\n                if mi:\n                    svc_name = mi.group(1) or mi.group(3) or mi.group(4) or "?"\n                    st_code = mi.group(2)\n                    lbl = f"{svc_name} (exit {st_code})" if st_code else f"{svc_name} (restarting)"\n                    init_restarts[lbl] += 1\n                # Also check kernel suspend/thermal/storage hits\n                if any(k in line.lower() for k in ("suspend", "icnss", "fw-down", "thermal", "ext4-fs", "f2fs-fs", "erofs")):\n                    for area_name in ("thermal-power", "storage"):\n                        for lbl, rx in LOG_AREAS[area_name]:\n                            if rx.search(line):\n                                key = (area_name, lbl, line.strip()[:140])\n                                if key not in area_seen:\n                                    area_seen.add(key)\n                                    area_counts[area_name][lbl] += 1\n                                    if len(area_samples[area_name][lbl]) < a.max:\n                                        area_samples[area_name][lbl].append(line.strip()[:170])\n                continue\n\n            # 8. EVENT LOG (am_kill, am_anr, am_crash, am_low_memory)\n            if section.startswith("EVENT LOG"):\n                if "am_kill" in line:\n                    mk = AM_KILL_RE.search(line)\n                    if mk:\n                        am_kills[(mk.group(3), mk.group(5).strip())] += 1\n                elif "am_low_memory" in line:\n                    am_low_mem += 1\n                elif "am_anr" in line:\n                    ma = AM_ANR_RE.search(line)\n                    if ma:\n                        anrs[f"{ma.group(3)} ({ma.group(4)[:80]})"] += 1\n                elif "am_crash" in line:\n                    mc = AM_CRASH_RE.search(line)\n                    if mc:\n                        java_crashes[f"{mc.group(3)} :: {mc.group(4)}: {mc.group(5)[:70]}"] += 1\n                continue\n\n            # 9. SYSTEM LOG / RADIO LOG / LAST LOGCAT\n            is_last_log = section.startswith("LAST LOGCAT")\n            m = LOGCAT_RE.match(line)\n            if not m:\n                continue\n            ts, _uid, _pid, _tid, lvl, tag, msg = m.groups()\n            tag = tag.strip()\n\n            # Capture Java crash context (Process + Exception + top frame)\n            if JAVA_CRASH_RE.search(msg):\n                java_ctx = {"hdr": msg[:60], "proc": "?", "exc": "", "left": 8}\n                continue\n            if java_ctx is not None:\n                if tag == "AndroidRuntime" and lvl in ("E", "F"):\n                    mp = PROC_RE.search(msg)\n                    if mp and java_ctx["proc"] == "?":\n                        java_ctx["proc"] = mp.group(1)\n                    elif not java_ctx["exc"] and ("Exception" in msg or "Error" in msg):\n                        me = EXC_RE.search(msg)\n                        if me:\n                            java_ctx["exc"] = f"{me.group(1)}: {(me.group(2) or \'\')[:70]}".rstrip(": ")\n                    java_ctx["left"] -= 1\n                    if java_ctx["left"] <= 0 or (java_ctx["proc"] != "?" and java_ctx["exc"]):\n                        sig = f"{java_ctx[\'proc\']} :: {java_ctx[\'exc\'] or java_ctx[\'hdr\']}"\n                        java_crashes[sig] += 1\n                        if is_last_log and len(last_logcat_crits) < 10:\n                            last_logcat_crits.append(f"{ts} [JAVA] {sig}")\n                        java_ctx = None\n                else:\n                    sig = f"{java_ctx[\'proc\']} :: {java_ctx[\'exc\'] or java_ctx[\'hdr\']}"\n                    java_crashes[sig] += 1\n                    java_ctx = None\n\n            # Capture Native crash + F DEBUG tombstone block\n            mnf = NATIVE_FATAL_RE.search(msg)\n            if mnf:\n                sig_num, sig_name, _t, thr = mnf.groups()\n                mpid = NATIVE_PID_RE.search(msg)\n                proc_s = mpid.group(2) if mpid else thr\n                native_crashes[f"SIG{sig_num} ({sig_name}) in {proc_s} [{thr}]"] += 1\n                if is_last_log and len(last_logcat_crits) < 10:\n                    last_logcat_crits.append(f"{ts} [NATIVE] {msg[:130]}")\n            elif tag == "DEBUG" and lvl == "F":\n                if "Cmdline:" in msg:\n                    native_ctx = {"cmd": msg.split("Cmdline:", 1)[1].strip(), "abort": "", "frame": ""}\n                elif native_ctx is not None:\n                    if "Abort message:" in msg:\n                        native_ctx["abort"] = msg.split("Abort message:", 1)[1].strip()[:90]\n                    elif "#00 pc " in msg and not native_ctx["frame"]:\n                        native_ctx["frame"] = msg.strip()[:100]\n                        lbl = f"Tombstone {native_ctx[\'cmd\']}"\n                        if native_ctx["abort"]:\n                            lbl += f" — {native_ctx[\'abort\']}"\n                        elif native_ctx["frame"]:\n                            lbl += f" @ {native_ctx[\'frame\']}"\n                        native_crashes[lbl] += 1\n                        native_ctx = None\n\n            # ANR / Watchdog in logcat\n            manr = ANR_RE.search(msg)\n            if manr:\n                anrs[f"{manr.group(1)} ({manr.group(2) or \'ANR\'})"] += 1\n            if WATCHDOG_RE.search(msg):\n                watchdogs[msg[:120]] += 1\n\n            # LMKD kills in logcat\n            if tag == "lowmemorykiller" and "Kill \'" in msg:\n                ml = re.search(r"Kill \'([^\']+)\'", msg)\n                if ml:\n                    lmkd_kills[ml.group(1)] += 1\n\n            # Only scan E/F/W for area patterns & error tags\n            if lvl not in ("E", "F", "W"):\n                continue\n\n            if lvl in ("E", "F") and not NOISE_TAGS.search(tag):\n                error_tags[tag] += 1\n                error_tag_sample.setdefault(tag, msg[:140])\n\n            # Resource NotFound separation (real 0x7f... vs dumpstate 0x00000003)\n            if "Invalid resource ID 0x00000003" in msg:\n                dump_res_noise += 1\n                continue\n            if "NotFoundException" in msg and "0x7f" in msg:\n                if len(real_res_bugs) < a.max:\n                    real_res_bugs.append(f"{ts} {tag}: {msg[:150]}")\n\n            # Area matchers\n            shown = f"{ts} {lvl}/{tag}: {msg[:160]}"\n            for area_name, groups in LOG_AREAS.items():\n                for lbl, rx in groups:\n                    if rx.search(line):\n                        key = (area_name, lbl, f"{tag}:{msg[:90]}")\n                        if key not in area_seen:\n                            area_seen.add(key)\n                            area_counts[area_name][lbl] += 1\n                            if len(area_samples[area_name][lbl]) < a.max:\n                                area_samples[area_name][lbl].append(shown)\n\n    if zf is not None:\n        zf.close()\n\n    # ── SEVERITY COUNTS ───────────────────────────────────────────────────\n    n_crit = (\n        len(panics) + len(java_crashes) + len(native_crashes)\n        + len(zip_tombstones) + len(anrs) + len(zip_anrs) + len(watchdogs)\n    )\n    n_high = (\n        len(avc_sys) + len(dead_hals) + len(binder_fails) + len(init_restarts)\n        + len(df_alerts) + sum(area_counts["storage"].values()) + len(real_res_bugs)\n    )\n    n_med = sum(\n        sum(area_counts[k].values())\n        for k in ("telephony", "connectivity", "audio-video", "drm", "thermal-power", "permissions", "binder-hal")\n    )\n\n    def show_area(name: str) -> bool:\n        return a.area is None or a.area == name\n\n    # ── 1. HEADER & DEVICE HEALTH SNAPSHOT ────────────────────────────────\n    print(f"{BLD}{CYN}══ DOHA BUGREPORT DEEP SCAN ══{RST}")\n    print(f"  File       : {os.path.basename(a.path)}")\n    if meta:\n        b_str = meta.get("Build", "?")\n        sdk = meta.get("Android SDK version", "?")\n        btype = meta.get("ro.build.type", "")\n        print(f"  Build      : {b_str} (SDK {sdk}{\', \' + btype if btype else \'\'})")\n        if "Kernel" in meta:\n            print(f"  Kernel     : {meta[\'Kernel\'][:95]}")\n        if "Uptime" in meta or "Bootreason" in meta:\n            print(f"  Uptime     : {meta.get(\'Uptime\', \'?\')}  |  Bootreason: {meta.get(\'Bootreason\', \'?\')}")\n    if meminfo:\n        mt = meminfo.get("MemTotal", 0) // 1024\n        ma = meminfo.get("MemAvailable", 0) // 1024\n        st = meminfo.get("SwapTotal", 0) // 1024\n        sf = meminfo.get("SwapFree", 0) // 1024\n        su = max(0, st - sf)\n        print(f"  RAM / ZRAM : {ma} MB avail / {mt} MB total  |  ZRAM used: {su}/{st} MB")\n    if psi_mem:\n        print(f"  PSI Memory : {\'  |  \'.join(psi_mem)}")\n    print(\n        f"  Triage     : {RED if n_crit else GRN}CRITICAL {n_crit}{RST}  ·  "\n        f"{YEL if n_high else GRN}HIGH {n_high}{RST}  ·  "\n        f"{CYN}MEDIUM {n_med}{RST}"\n    )\n\n    # ── 2. CRITICAL: PANICS / KERNEL / SSR / INIT CRASH-LOOPS ─────────────\n    if show_area("panics"):\n        print(f"\\n{RED}== [CRITICAL] Kernel Panics / Warnings / SSR / Init Restarts =={RST}")\n        if not panics and not init_restarts:\n            print(f"  {GRN}none{RST}")\n        for sec, ln in panics[: a.max * 2]:\n            print(f"  [{sec}] {ln}")\n        if init_restarts:\n            print("  Init service restarts:")\n            for svc, n in init_restarts.most_common(a.max):\n                print(f"    {n:3d}x {svc}")\n\n    # ── 3. CRITICAL: CRASHES / TOMBSTONES / ANRS / DROPBOX ────────────────\n    if show_area("crashes"):\n        print(f"\\n{RED}== [CRITICAL] Crashes / Tombstones / ANRs / Watchdogs =={RST}")\n        any_c = False\n        if watchdogs:\n            any_c = True\n            print("  [Watchdogs]")\n            for k, n in watchdogs.most_common(a.max):\n                print(f"    {n:3d}x {k}")\n        if java_crashes:\n            any_c = True\n            print("  [Java Crashes]")\n            for k, n in java_crashes.most_common(a.max):\n                print(f"    {n:3d}x {k}")\n        if native_crashes:\n            any_c = True\n            print("  [Native Crashes / Logcat Tombstones]")\n            for k, n in native_crashes.most_common(a.max):\n                print(f"    {n:3d}x {k}")\n        if zip_tombstones:\n            any_c = True\n            print(f"  [Embedded ZIP Tombstones ({len(zip_tombstones)})]")\n            for t in zip_tombstones[: a.max]:\n                print(f"    {t[\'file\']}: {t[\'cmd\']} — {t[\'sig\']}")\n                if t["abort"]:\n                    print(f"      Abort: {t[\'abort\']}")\n                for fr in t["frames"][:2]:\n                    print(f"      {fr}")\n        if anrs or zip_anrs or meta.get("Last ANR"):\n            any_c = True\n            print("  [ANRs]")\n            if meta.get("Last ANR"):\n                print(f"    Last ANR trace: {meta[\'Last ANR\']}")\n            for k, n in anrs.most_common(a.max):\n                print(f"    {n:3d}x {k}")\n            for za in zip_anrs[: a.max]:\n                print(f"    {za[\'file\']}: {za[\'cmd\']} — {za[\'subject\']}")\n        if last_logcat_crits:\n            any_c = True\n            print("  [Previous Boot (LAST LOGCAT)]")\n            for ln in last_logcat_crits[: a.max]:\n                print(f"    {ln}")\n        if dropbox_counts:\n            any_c = True\n            print("  [Dropbox Crash/ANR/WTF Entries]")\n            for k, n in dropbox_counts.most_common(a.max):\n                print(f"    {n:3d}x {k}")\n        if not any_c:\n            print(f"  {GRN}none{RST}")\n\n    # ── 4. HIGH: SELINUX AVC DENIALS ──────────────────────────────────────\n    if show_area("selinux"):\n        tot_sys = sum(avc_sys.values())\n        tot_app = sum(avc_app.values())\n        print(f"\\n{YEL}== [HIGH] SELinux AVC Denials ({len(avc_sys)} system/vendor rules [{tot_sys} hits], {len(avc_app)} app/dumpstate [{tot_app} hits]) =={RST}")\n        if not avc_sys and not avc_app:\n            print(f"  {GRN}none{RST}")\n        if avc_sys:\n            print("  [Actionable system/vendor/init denials]")\n            for (scon, tcon, tcls, perms), n in avc_sys.most_common(a.max):\n                print(f"    {n:4d}x allow {scon} {tcon}:{tcls} {{ {perms} }};")\n        if avc_app:\n            print("  [Untrusted app / dumpstate denials (usually benign)]")\n            for (scon, tcon, tcls, perms), n in avc_app.most_common(min(5, a.max)):\n                print(f"    {n:4d}x {scon} -> {tcon}:{tcls} {{{perms}}}")\n\n    # ── 5. HIGH: BINDER & HAL HEALTH ──────────────────────────────────────\n    if show_area("binder-hal"):\n        print(f"\\n{YEL}== [HIGH] Binder & HAL Health =={RST}")\n        any_bh = False\n        if dead_hals:\n            any_bh = True\n            print(f"  [Dead / N/A HALs ({len(dead_hals)})]")\n            for h in dead_hals[: a.max]:\n                print(f"    {h}")\n        if binder_fails:\n            any_bh = True\n            print("  [Binder Failed Transactions]")\n            for (fpid, tpid, ctx, ret), n in binder_fails.most_common(a.max):\n                fn = pid_map.get(fpid, "?")\n                tn = pid_map.get(tpid, "?")\n                rtxt = BINDER_ERR_NAMES.get(ret, f"err {ret}")\n                print(f"    {n:4d}x {fpid}({fn}) -> {tpid}({tn}) [{ctx}] {rtxt}")\n        if sum(area_counts["binder-hal"].values()):\n            any_bh = True\n            for lbl, _rx in LOG_AREAS["binder-hal"]:\n                cnt = area_counts["binder-hal"][lbl]\n                if cnt:\n                    print(f"  [{lbl}] {cnt} unique")\n                    for s in area_samples["binder-hal"][lbl][: a.max]:\n                        print(f"    {s}")\n        if not any_bh:\n            print(f"  {GRN}none{RST}")\n\n    # ── 6. HIGH: MEMORY / LMKD / AM_KILL ──────────────────────────────────\n    if show_area("memory-lmkd"):\n        print(f"\\n{YEL}== [HIGH] Memory Pressure / LMKD / am_kill =={RST}")\n        if not am_kills and not lmkd_kills and not am_low_mem:\n            print(f"  {GRN}none{RST}")\n        else:\n            if am_low_mem:\n                print(f"  am_low_memory events: {am_low_mem}")\n            if lmkd_kills:\n                print("  [LMKD Kills]")\n                for proc, n in lmkd_kills.most_common(a.max):\n                    print(f"    {n:3d}x {proc}")\n            if am_kills:\n                print(f"  [EventLog am_kill ({sum(am_kills.values())} total)]")\n                for (proc, reason), n in am_kills.most_common(a.max):\n                    print(f"    {n:3d}x {proc} — {reason[:70]}")\n\n    # ── 7. SUBSYSTEM AREAS ────────────────────────────────────────────────\n    for area_name in ("storage", "telephony", "connectivity", "audio-video", "drm", "thermal-power", "permissions"):\n        if not show_area(area_name):\n            continue\n        tot = sum(area_counts[area_name].values())\n        extra = (area_name == "storage" and bool(df_alerts)) or (area_name == "permissions" and bool(real_res_bugs)) or (area_name == "thermal-power" and bool(power_summary))\n        if not tot and not extra and a.area is None:\n            continue\n        col = YEL if area_name == "storage" else CYN\n        print(f"\\n{col}== {area_name.upper()} ({tot} unique matches) =={RST}")\n        if area_name == "storage" and df_alerts:\n            print("  [Partitions >= 85% full]")\n            for d in df_alerts:\n                print(f"    {d}")\n        if area_name == "permissions" and real_res_bugs:\n            print(f"  [Real 0x7f Resource NotFound ({len(real_res_bugs)})]")\n            for r in real_res_bugs:\n                print(f"    {r}")\n        if area_name == "thermal-power" and power_summary:\n            print("  [BatteryStats Summary]")\n            for ps in power_summary:\n                print(f"    {ps}")\n        for lbl, _rx in LOG_AREAS[area_name]:\n            cnt = area_counts[area_name][lbl]\n            if cnt:\n                print(f"  [{lbl}] {cnt} unique")\n                for s in area_samples[area_name][lbl][: a.max]:\n                    print(f"    {s}")\n\n    # ── 8. DIAGNOSTICS & TOP ERROR TAGS ───────────────────────────────────\n    if show_area("diagnostics"):\n        print(f"\\n{MAG}== [INFO] Diagnostics & Top Real Error Tags =={RST}")\n        if dumpstate_errs:\n            for k, n in dumpstate_errs.most_common():\n                print(f"  {n:3d}x {k}")\n        if dump_res_noise:\n            print(f"  Filtered dumpstate artifact: {dump_res_noise}x Invalid resource ID 0x00000003")\n        if slow_sections:\n            slow_sections.sort(reverse=True)\n            print("  [Slow dumpstate sections (>= 10s)]")\n            for dur, name in slow_sections[:6]:\n                print(f"    {dur:6.1f}s  {name}")\n        if error_tags:\n            print("  [Top Logcat E/F Tags (noise filtered)]")\n            for tag, n in error_tags.most_common(15):\n                print(f"    {n:5d}  {tag:30s} {error_tag_sample[tag][:90]}")\n\n    return 0\n\n\nif __name__ == "__main__":\n    raise SystemExit(main())\n',
    '--extract-nikgapps': '#!/usr/bin/env python3\n"""Download, verify, and convert the latest official crDroid NikGapps (Android 17)\ninto a Soong + Make vendor tree (vendor/nikgapps/) for baking into EROFS builds.\n\nUsage:\n    python3 tools/studio.py --extract-nikgapps <output_vendor_dir> [--cache-dir <dir>] [--zip <path>]\n"""\nfrom __future__ import annotations\n\nimport argparse\nimport hashlib\nimport html\nimport io\nimport os\nimport re\nimport shutil\nimport struct\nimport subprocess\nimport sys\nimport xml.etree.ElementTree as ET\nimport zipfile\nfrom pathlib import Path\n\nNIKGAPPS_RSS_URL = "https://sourceforge.net/projects/crdroid/rss?path=/gapps"\nNIKGAPPS_PREFIX = os.environ.get("NIKGAPPS_PREFIX", "NikGapps-crdroid-official-arm64-17-")\nNIKGAPPS_RE = re.compile(rf"({re.escape(NIKGAPPS_PREFIX)}\\d{{8}}\\.zip)$")\nUSER_AGENT = (\n    "Mozilla/5.0 (compatible; Google-Agent; "\n    "+https://developers.google.com/crawling/docs/crawlers-fetchers/google-agent)"\n)\n\nPARTITION_COPY_OUT = {\n    "system": "$(TARGET_COPY_OUT_SYSTEM)",\n    "product": "$(TARGET_COPY_OUT_PRODUCT)",\n    "system_ext": "$(TARGET_COPY_OUT_SYSTEM_EXT)",\n    "vendor": "$(TARGET_COPY_OUT_VENDOR)",\n}\n\nPARTITION_SOONG_PROP = {\n    "product": "product_specific: true,",\n    "system_ext": "system_ext_specific: true,",\n    "vendor": "soc_specific: true,",\n    "system": "",\n}\n\nPARTITION_MAKE_OUT = {\n    "system": "$(TARGET_OUT)",\n    "product": "$(TARGET_OUT_PRODUCT)",\n    "system_ext": "$(TARGET_OUT_SYSTEM_EXT)",\n    "vendor": "$(TARGET_OUT_VENDOR)",\n}\n\nPARTITION_MAKE_FLAG = {\n    "product": "LOCAL_PRODUCT_MODULE := true",\n    "system_ext": "LOCAL_SYSTEM_EXT_MODULE := true",\n    "vendor": "LOCAL_VENDOR_MODULE := true",\n    "system": "",\n}\n\n\ndef hash_file(path: Path, algo: str = "sha256") -> str:\n    h = hashlib.new(algo)\n    with path.open("rb") as f:\n        for chunk in iter(lambda: f.read(1024 * 1024), b""):\n            h.update(chunk)\n    return h.hexdigest()\n\n\ndef resolve_latest_nikgapps(cache_dir: Path) -> tuple[str, str, str | None]:\n    """Return (filename, download_url, expected_md5) for the newest Android 17 NikGapps."""\n    try:\n        res = subprocess.run(\n            ["curl", "-fL", "-sS", "--max-time", "20", "-A", USER_AGENT, NIKGAPPS_RSS_URL],\n            capture_output=True,\n            text=True,\n            check=True,\n        )\n        root = ET.fromstring(res.stdout)\n        matches: list[tuple[str, str, str | None]] = []\n        for item in root.findall("./channel/item"):\n            title = (item.findtext("title") or "").strip()\n            m = NIKGAPPS_RE.search(os.path.basename(title))\n            if not m:\n                continue\n            fname = m.group(1)\n            link = (item.findtext("link") or "").strip() or (\n                f"https://sourceforge.net/projects/crdroid/files/gapps/{fname}/download"\n            )\n            md5_val: str | None = None\n            for elem in item.iter():\n                if elem.tag.endswith("}hash") and elem.attrib.get("algo", "").lower() == "md5":\n                    md5_val = (elem.text or "").strip().lower() or None\n            matches.append((fname, link, md5_val))\n        if matches:\n            matches.sort(key=lambda x: x[0])\n            return matches[-1]\n    except Exception as exc:\n        print(f"extract-nikgapps: RSS lookup failed ({exc}), checking local cache...", file=sys.stderr)\n\n    if cache_dir.is_dir():\n        cached = sorted(p for p in cache_dir.iterdir() if p.is_file() and NIKGAPPS_RE.match(p.name))\n        if cached:\n            latest = cached[-1]\n            print(f"extract-nikgapps: using cached fallback {latest.name}")\n            return latest.name, "", None\n    raise RuntimeError(f"Could not resolve latest {NIKGAPPS_PREFIX}*.zip from SourceForge or cache")\n\n\ndef download_nikgapps(dest: Path, url: str, expected_md5: str | None) -> None:\n    dest.parent.mkdir(parents=True, exist_ok=True)\n    if dest.is_file() and zipfile.is_zipfile(dest):\n        if not expected_md5 or hash_file(dest, "md5") == expected_md5:\n            print(f"extract-nikgapps: using cached {dest} (integrity OK)")\n            return\n        print(f"extract-nikgapps: cached {dest} md5 mismatch, re-downloading")\n        dest.unlink()\n\n    if not url:\n        raise RuntimeError(f"Missing download URL for {dest.name}")\n\n    tmp = dest.with_suffix(".zip.part")\n    print(f"extract-nikgapps: fetching {dest.name} from SourceForge...")\n    subprocess.run(\n        ["curl", "-fL", "-sS", "-A", USER_AGENT, "-o", str(tmp), url],\n        check=True,\n    )\n    if tmp.stat().st_size < 1_000_000:\n        page = tmp.read_text(errors="ignore")\n        m = re.search(\n            r\'(https://downloads\\.sourceforge\\.net/project/crdroid/gapps/\'\n            + re.escape(dest.name)\n            + r\'\\?ts=[^"\\\'\\s<>]+)\',\n            page,\n        )\n        if not m:\n            raise RuntimeError("SourceForge returned HTML without a direct download mirror URL")\n        dl_url = html.unescape(m.group(1))\n        subprocess.run(\n            ["curl", "-fL", "-sS", "-A", USER_AGENT, "-o", str(tmp), dl_url],\n            check=True,\n        )\n\n    if not zipfile.is_zipfile(tmp):\n        tmp.unlink(missing_ok=True)\n        raise RuntimeError(f"Downloaded {dest.name} is not a valid zip archive")\n    if expected_md5:\n        got_md5 = hash_file(tmp, "md5")\n        if got_md5 != expected_md5:\n            tmp.unlink(missing_ok=True)\n            raise RuntimeError(f"MD5 mismatch for {dest.name}: expected {expected_md5}, got {got_md5}")\n    tmp.replace(dest)\n    print(f"extract-nikgapps: downloaded & verified {dest} ({dest.stat().st_size // 1048576} MB)")\n\n\ndef sanitize_mod_name(raw: str) -> str:\n    return re.sub(r"[^A-Za-z0-9_]", "_", raw)\n\n\ndef resolve_target_path(entry: str, default_partition: str) -> tuple[str, str]:\n    rel = entry[3:].replace("___", "/")\n    first, _, rest = rel.partition("/")\n    if first in ("system", "product", "system_ext", "vendor"):\n        return first, rest\n    if first == "overlay":\n        return "product", rel\n    base = os.path.basename(rel)\n    if rel.startswith("etc/permissions/NikGapps-privapp-permissions-google"):\n        if base == "NikGapps-privapp-permissions-google.xml":\n            return "system", rel\n        if base == "NikGapps-privapp-permissions-google-p.xml":\n            return "product", rel\n        if base == "NikGapps-privapp-permissions-google-se.xml":\n            return "system_ext", rel\n    return default_partition, rel\n\n\ndef apk_needs_skip_preprocessed_checks(\n    apk_path: Path, is_priv: bool, zipalign_bin: str | None = None\n) -> bool:\n    if zipalign_bin:\n        if subprocess.run([zipalign_bin, "-c", "-p", "4", str(apk_path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode != 0:\n            return True\n    with zipfile.ZipFile(apk_path) as azf:\n        if not zipalign_bin:\n            with apk_path.open("rb") as raw_f:\n                for info in azf.infolist():\n                    if info.compress_type != zipfile.ZIP_STORED:\n                        continue\n                    raw_f.seek(info.header_offset + 26)\n                    fn_len, ex_len = struct.unpack("<HH", raw_f.read(4))\n                    data_off = info.header_offset + 30 + fn_len + ex_len\n                    if data_off % (4096 if info.filename.endswith(".so") else 4) != 0:\n                        return True\n        for info in azf.infolist():\n            if info.filename.startswith("lib/") and info.filename.endswith(".so") and info.compress_type != zipfile.ZIP_STORED:\n                return True\n            if is_priv and info.filename.endswith(".dex") and info.compress_type != zipfile.ZIP_STORED:\n                return True\n    return False\n\n\ndef extract_and_generate(zip_path: Path, out_dir: Path) -> None:\n    zip_sha = hash_file(zip_path, "sha256")\n    stamp = out_dir / ".nikgapps_sha256"\n    core_mode = "core" if os.environ.get("NIKGAPPS_CORE_ONLY", "1") != "0" else "full"\n    gen_src = globals().get("_EMBEDDED_CODE")\n    gen_hash = (\n        hashlib.sha256(gen_src.encode("utf-8")).hexdigest()[:12]\n        if isinstance(gen_src, str)\n        else hash_file(Path(__file__), "sha256")[:12]\n    )\n    expected_stamp = f"{zip_sha}:{gen_hash}:{core_mode}"\n    if (\n        stamp.is_file()\n        and stamp.read_text().strip() == expected_stamp\n        and (out_dir / "Android.bp").is_file()\n        and (out_dir / "nikgapps.mk").is_file()\n    ):\n        print(f"extract-nikgapps: {out_dir} already up to date ({zip_path.name} / {zip_sha[:12]})")\n        return\n\n    if out_dir.exists():\n        shutil.rmtree(out_dir)\n    prop_dir = out_dir / "proprietary"\n    prop_dir.mkdir(parents=True, exist_ok=True)\n    host_za = out_dir.parent.parent / "out/host/linux-x86/bin/zipalign"\n    zipalign_bin = str(host_za) if host_za.is_file() else shutil.which("zipalign")\n\n    bp_blocks: list[str] = [\n        "// Auto-generated by tools/studio.py --extract-nikgapps from",\n        f"// {zip_path.name} (sha256: {zip_sha})",\n        "// Do not edit manually.",\n        "",\n        "soong_namespace {}",\n        "",\n    ]\n    packages: list[str] = []\n    copy_files: list[str] = []\n    mk_prebuilt_blocks: list[str] = ["LOCAL_PATH := $(call my-dir)", ""]\n    shared_libs: dict[tuple[str, str], dict[str, str]] = {}\n    used_mod_names: set[str] = set()\n\n    def unique_name(base: str) -> str:\n        name = sanitize_mod_name(base)\n        if name not in used_mod_names:\n            used_mod_names.add(name)\n            return name\n        i = 2\n        while f"{name}_{i}" in used_mod_names:\n            i += 1\n        final = f"{name}_{i}"\n        used_mod_names.add(final)\n        return final\n\n    with zipfile.ZipFile(zip_path) as zf:\n        core_only = os.environ.get("NIKGAPPS_CORE_ONLY", "1") != "0"\n        appset_prefix = "AppSet/Core/" if core_only else "AppSet/"\n        appsets = sorted(\n            n for n in zf.namelist() if n.startswith(appset_prefix) and n.endswith(".zip")\n        )\n        mode_lbl = "core-only" if core_only else "full"\n        print(f"extract-nikgapps: mode={mode_lbl} ({len(appsets)} AppSet zips)")\n        for appset in appsets:\n            with zipfile.ZipFile(io.BytesIO(zf.read(appset))) as iz:\n                default_part = "product"\n                overrides: list[str] = []\n                for name in iz.namelist():\n                    if name.endswith("installer.sh"):\n                        txt = iz.read(name).decode("utf-8", errors="ignore")\n                        pm = re.search(r\'default_partition="([^"]+)"\', txt)\n                        if pm:\n                            default_part = pm.group(1)\n                        rm = re.search(r\'remove_aosp_apps_from_rom="([^"]*)"\', txt, re.S)\n                        if rm:\n                            overrides = [x.strip() for x in rm.group(1).splitlines() if x.strip()]\n\n                overrides_attached = False\n                for entry in sorted(iz.namelist()):\n                    if not entry.startswith("___") or entry.endswith("/"):\n                        continue\n                    part, rel = resolve_target_path(entry, default_part)\n                    dest_rel = Path("proprietary") / part / rel\n                    dest_abs = out_dir / dest_rel\n                    dest_abs.parent.mkdir(parents=True, exist_ok=True)\n                    dest_abs.write_bytes(iz.read(entry))\n                    part_prop = PARTITION_SOONG_PROP[part]\n\n                    if rel.endswith(".apk") and (rel.startswith("priv-app/") or rel.startswith("app/")):\n                        is_priv = rel.startswith("priv-app/")\n                        apk_file = os.path.basename(rel)\n                        stem = os.path.splitext(apk_file)[0]\n                        mod_name = unique_name(stem)\n                        lines = [\n                            "android_app_import {",\n                            f\'    name: "{mod_name}",\',\n                            f\'    apk: "{dest_rel.as_posix()}",\',\n                            f\'    filename: "{apk_file}",\',\n                            "    presigned: true,",\n                            "    preprocessed: true,",\n                            "    dex_preopt: {",\n                            "        enabled: false,",\n                            "    },",\n                        ]\n                        if apk_needs_skip_preprocessed_checks(dest_abs, is_priv, zipalign_bin):\n                            lines.append("    skip_preprocessed_apk_checks: true,")\n                        if is_priv:\n                            lines.append("    privileged: true,")\n                        if part_prop:\n                            lines.append(f"    {part_prop}")\n                        if overrides and not overrides_attached:\n                            overrides_attached = True\n                            ov_str = ", ".join(f\'"{o}"\' for o in overrides)\n                            lines.append(f"    overrides: [{ov_str}],")\n                        lines.extend(["}", ""])\n                        bp_blocks.extend(lines)\n                        packages.append(mod_name)\n\n                    elif rel.endswith(".apk"):\n                        apk_file = os.path.basename(rel)\n                        stem = os.path.splitext(apk_file)[0]\n                        rel_dir = os.path.dirname(rel)\n                        mod_name = unique_name(f"NikGapps_prebuilt_{stem}")\n                        mk_out = PARTITION_MAKE_OUT[part]\n                        mk_flag = PARTITION_MAKE_FLAG[part]\n                        mk_prebuilt_blocks.extend([\n                            "include $(CLEAR_VARS)",\n                            f"LOCAL_MODULE := {mod_name}",\n                            "LOCAL_MODULE_CLASS := ETC",\n                            f"LOCAL_MODULE_PATH := {mk_out}/{rel_dir}",\n                            f"LOCAL_SRC_FILES := {dest_rel.as_posix()}",\n                            f"LOCAL_MODULE_STEM := {apk_file}",\n                        ])\n                        if mk_flag:\n                            mk_prebuilt_blocks.append(mk_flag)\n                        mk_prebuilt_blocks.extend(["include $(BUILD_PREBUILT)", ""])\n                        packages.append(mod_name)\n\n                    elif rel.endswith(".jar") and rel.startswith("framework/"):\n                        jar_file = os.path.basename(rel)\n                        stem = os.path.splitext(jar_file)[0]\n                        mod_name = stem if stem not in used_mod_names else unique_name(f"NikGapps_fw_{stem}")\n                        used_mod_names.add(mod_name)\n                        lines = [\n                            "dex_import {",\n                            f\'    name: "{mod_name}",\',\n                            f\'    jars: ["{dest_rel.as_posix()}"],\',\n                        ]\n                        if part_prop:\n                            lines.append(f"    {part_prop}")\n                        lines.extend(["}", ""])\n                        bp_blocks.extend(lines)\n                        packages.append(mod_name)\n\n                    elif rel.endswith(".so"):\n                        so_file = os.path.basename(rel)\n                        stem = os.path.splitext(so_file)[0]\n                        if stem in ("libjni_latinimegoogle",):\n                            continue\n                        is_64 = rel.startswith("lib64/") or rel.startswith("lib/arm64/")\n                        arch_key = "lib64" if is_64 else "lib32"\n                        shared_libs.setdefault((part, stem), {})[arch_key] = dest_rel.as_posix()\n\n                    else:\n                        copy_out = PARTITION_COPY_OUT[part]\n                        copy_files.append(f"vendor/nikgapps/{dest_rel.as_posix()}:{copy_out}/{rel}")\n\n    for (part, stem), arch_map in sorted(shared_libs.items()):\n        mod_name = unique_name(f"NikGapps_lib_{stem}")\n        part_prop = PARTITION_SOONG_PROP[part]\n        has_32 = "lib32" in arch_map\n        has_64 = "lib64" in arch_map\n        multilib_mode = "both" if (has_32 and has_64) else ("64" if has_64 else "32")\n        lines = [\n            "cc_prebuilt_library_shared {",\n            f\'    name: "{mod_name}",\',\n            f\'    stem: "{stem}",\',\n            f\'    compile_multilib: "{multilib_mode}",\',\n            "    check_elf_files: false,",\n            "    strip: {",\n            "        none: true,",\n            "    },",\n            "    multilib: {",\n        ]\n        if has_32:\n            lines.extend(["        lib32: {", f\'            srcs: ["{arch_map["lib32"]}"],\', "        },"])\n        if has_64:\n            lines.extend(["        lib64: {", f\'            srcs: ["{arch_map["lib64"]}"],\', "        },"])\n        lines.append("    },")\n        if part_prop:\n            lines.append(f"    {part_prop}")\n        lines.extend(["}", ""])\n        bp_blocks.extend(lines)\n        packages.append(mod_name)\n\n    (out_dir / "Android.bp").write_text("\\n".join(bp_blocks) + "\\n")\n    if len(mk_prebuilt_blocks) > 2:\n        (out_dir / "Android.mk").write_text("\\n".join(mk_prebuilt_blocks) + "\\n")\n\n    mk_lines = [\n        f"# Auto-generated by tools/studio.py --extract-nikgapps from {zip_path.name}",\n        "",\n        "PRODUCT_GMS_CLIENTID_BASE := android-google",\n        "",\n        "PRODUCT_PACKAGES += \\\\",\n    ]\n    for i, pkg in enumerate(packages):\n        suffix = " \\\\" if i < len(packages) - 1 else ""\n        mk_lines.append(f"    {pkg}{suffix}")\n    mk_lines.append("")\n    mk_lines.append("PRODUCT_COPY_FILES += \\\\")\n    for i, cf in enumerate(sorted(copy_files)):\n        suffix = " \\\\" if i < len(copy_files) - 1 else ""\n        mk_lines.append(f"    {cf}{suffix}")\n    mk_lines.append("")\n    (out_dir / "nikgapps.mk").write_text("\\n".join(mk_lines))\n\n    stamp.write_text(expected_stamp + "\\n")\n    print(\n        f"extract-nikgapps: generated {out_dir} from {zip_path.name} "\n        f"({len(packages)} Soong modules, {len(copy_files)} PRODUCT_COPY_FILES)"\n    )\n\n\ndef main() -> int:\n    ap = argparse.ArgumentParser()\n    ap.add_argument("out_dir", type=Path, help="Output directory (e.g. <src>/vendor/nikgapps)")\n    ap.add_argument(\n        "--cache-dir",\n        type=Path,\n        default=Path(os.environ.get("NIKGAPPS_CACHE_DIR", "/tmp/nikgapps-cache")),\n    )\n    ap.add_argument("--zip", type=Path, default=None, help="Use an existing local NikGapps zip")\n    args = ap.parse_args()\n\n    if args.zip:\n        zip_path = args.zip\n        if not zipfile.is_zipfile(zip_path):\n            raise RuntimeError(f"Not a valid zip archive: {zip_path}")\n    else:\n        fname, url, md5_val = resolve_latest_nikgapps(args.cache_dir)\n        zip_path = args.cache_dir / fname\n        download_nikgapps(zip_path, url, md5_val)\n\n    extract_and_generate(zip_path, args.out_dir)\n    return 0\n\n\nif __name__ == "__main__":\n    sys.exit(main())\n',
    '--gh-fetch': '#!/usr/bin/env python3\n"""Fetch amogus_doha ROM releases from GitHub Releases and optionally one-click flash.\n\nUsage:\n  python3 tools/studio.py --gh-fetch [options]\n\nOptions:\n  --list              List all GitHub releases (tags, dates, variants, sizes) and exit\n  --tag TAG           Select a specific release tag (or \'latest\') without prompting\n  --variant V         Variant to download: debloat, vanilla, or all (default: prompt if multiple)\n  --out DIR           Base output directory (default: ./gcp-out)\n  --repo OWNER/REPO   GitHub repository (default: GH_REPO or ishwar-chandra/amogus_doha_custom_rom)\n  --flash             One-click flow: pick release -> download & verify -> tools/device.sh flash\n  --dry-run           Pass --dry-run to tools/device.sh flash\n  --sideload-only     Pass --sideload-only to tools/device.sh flash\n  --current-slot      Pass --current-slot to tools/device.sh flash\n  --yes               Pass --yes to tools/device.sh flash\n"""\nfrom __future__ import annotations\n\nimport argparse\nimport gzip\nimport hashlib\nimport http.client\nimport json\nimport os\nimport re\nimport shutil\nimport subprocess\nimport sys\nimport time\nimport urllib.error\nimport urllib.request\nfrom pathlib import Path\n\nsys.dont_write_bytecode = True\n\nROOT = Path(__file__).resolve().parent.parent\nDEFAULT_REPO = "ishwar-chandra/amogus_doha_custom_rom"\nUA = "Mozilla/5.0 (compatible; Google-Agent; +https://developers.google.com/crawling/docs/crawlers-fetchers/google-agent)"\n\nIS_TERMUX = bool(\n    os.environ.get("TERMUX_VERSION")\n    or os.environ.get("PREFIX", "").startswith("/data/data/com.termux")\n)\n\n_COLOR = (\n    os.environ.get("FORCE_COLOR", "").lower() in ("1", "true", "yes", "always")\n    or (sys.stdout.isatty() and not os.environ.get("NO_COLOR"))\n)\nRST = "\\033[0m" if _COLOR else ""\nBLD = "\\033[1m" if _COLOR else ""\nDIM = "\\033[2m" if _COLOR else ""\nRED = "\\033[1;31m" if _COLOR else ""\nYEL = "\\033[1;33m" if _COLOR else ""\nGRN = "\\033[1;32m" if _COLOR else ""\nCYN = "\\033[1;36m" if _COLOR else ""\nMAG = "\\033[1;35m" if _COLOR else ""\n\n\ndef fmt_bytes(n: int) -> str:\n    if n >= 1024 ** 3:\n        return f"{n / (1024 ** 3):.2f} GiB"\n    if n >= 1024 ** 2:\n        return f"{n / (1024 ** 2):.1f} MiB"\n    if n >= 1024:\n        return f"{n / 1024:.1f} KiB"\n    return f"{n} B"\n\n\ndef detect_repo(explicit: str | None) -> str:\n    if explicit:\n        return explicit\n    env_repo = os.environ.get("GH_REPO", "").strip()\n    if env_repo:\n        return env_repo\n    try:\n        url = subprocess.check_output(\n            ["git", "-C", str(ROOT), "remote", "get-url", "origin"],\n            stderr=subprocess.DEVNULL,\n            text=True,\n        ).strip()\n        m = re.search(r"github\\.com[:/]([^/]+/[^/.]+?)(?:\\.git)?$", url)\n        if m:\n            return m.group(1)\n    except Exception:\n        pass\n    return DEFAULT_REPO\n\n\ndef read_gh_token() -> str:\n    tok = os.environ.get("GH_TOKEN", "").strip()\n    if tok:\n        return tok\n    for cand in (os.environ.get("TOKEN_FILE", ""), str(Path.home() / ".config/crdroid-gh-token"), str(Path.home() / ".doha-gh-token")):\n        if not cand:\n            continue\n        tf = Path(cand)\n        if tf.is_file():\n            try:\n                return tf.read_text(encoding="utf-8").strip()\n            except OSError:\n                pass\n    return ""\n\n\ndef api_get_json(url: str, token: str = "") -> list | dict:\n    # Prefer curl (native Happy Eyeballs IPv4/IPv6 + HTTP/2 + gzip) to avoid Python urllib IPv6 blackhole hangs.\n    curl_bin = shutil.which("curl")\n    if curl_bin:\n        for extra_flags, use_auth in (((), False), (("-4",), False), (("-4",), True)):\n            if use_auth and not token:\n                continue\n            cmd = [\n                curl_bin, "-sS", "--compressed", "--connect-timeout", "8", "--max-time", "15",\n                "-w", "\\n%{http_code}",\n                "-H", "Accept: application/vnd.github+json",\n                "-H", f"User-Agent: {UA}",\n                "-H", "X-GitHub-Api-Version: 2022-11-28",\n                *extra_flags,\n            ]\n            if use_auth:\n                cmd.extend(["-H", f"Authorization: Bearer {token}"])\n            cmd.append(url)\n            try:\n                p = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=18)\n            except Exception:\n                continue\n            if p.returncode != 0 or "\\n" not in p.stdout:\n                continue\n            body, code_s = p.stdout.rsplit("\\n", 1)\n            code = int(code_s.strip()) if code_s.strip().isdigit() else 0\n            if 200 <= code < 300:\n                return json.loads(body)\n            if code in (403, 404) and token and not use_auth:\n                continue\n            if code == 401 and use_auth:\n                continue\n            if code >= 400:\n                raise RuntimeError(f"GitHub API HTTP {code}: {body[:200]}")\n\n    headers = {\n        "Accept": "application/vnd.github+json",\n        "Accept-Encoding": "gzip",\n        "User-Agent": UA,\n        "X-GitHub-Api-Version": "2022-11-28",\n    }\n    tried_auth = False\n    last_exc: Exception | None = None\n    for attempt in range(2):\n        req = urllib.request.Request(url, headers=headers)\n        try:\n            with urllib.request.urlopen(req, timeout=12) as resp:\n                raw = resp.read()\n                if resp.headers.get("Content-Encoding", "").lower() == "gzip":\n                    raw = gzip.decompress(raw)\n                return json.loads(raw.decode("utf-8"))\n        except urllib.error.HTTPError as exc:\n            if exc.code in (403, 404) and token and not tried_auth:\n                headers["Authorization"] = f"Bearer {token}"\n                tried_auth = True\n                continue\n            if exc.code == 401 and "Authorization" in headers:\n                headers.pop("Authorization", None)\n                continue\n            body = exc.read().decode("utf-8", errors="replace")[:200]\n            raise RuntimeError(f"GitHub API HTTP {exc.code}: {body}") from exc\n        except (urllib.error.URLError, http.client.IncompleteRead, TimeoutError, OSError) as exc:\n            last_exc = exc\n            if attempt < 1:\n                time.sleep(0.5)\n                continue\n            raise RuntimeError(f"Network error contacting GitHub: {exc}") from exc\n    raise RuntimeError(f"Network error contacting GitHub: {last_exc}")\n\n\ndef fetch_releases(repo: str, token: str = "") -> list[dict]:\n    releases: list[dict] = []\n    page = 1\n    while page <= 5:\n        url = f"https://api.github.com/repos/{repo}/releases?per_page=30&page={page}"\n        batch = api_get_json(url, token)\n        if not isinstance(batch, list) or not batch:\n            break\n        releases.extend(r for r in batch if not r.get("draft"))\n        if len(batch) < 30:\n            break\n        page += 1\n    return releases\n\n\ndef classify_zip(name: str) -> str:\n    low = name.lower()\n    if "vanilla" in low:\n        return "vanilla"\n    if "debloat" in low or "gapps" in low:\n        return "debloat"\n    return "standard"\n\n\ndef release_variants(rel: dict) -> list[str]:\n    zips = [a["name"] for a in rel.get("assets", []) if a["name"].endswith(".zip")]\n    seen: list[str] = []\n    for z in zips:\n        v = classify_zip(z)\n        if v not in seen:\n            seen.append(v)\n    return seen\n\n\ndef filter_assets_for_variant(assets: list[dict], variant: str) -> list[dict]:\n    if variant == "all":\n        return assets\n    zips = [a for a in assets if a["name"].endswith(".zip")]\n    matching_zips = [a for a in zips if classify_zip(a["name"]) == variant]\n    if not matching_zips:\n        return assets\n    stems = [a["name"][:-4] for a in matching_zips]\n    picked: list[dict] = []\n    for a in assets:\n        n = a["name"]\n        if any(n.startswith(st) for st in stems):\n            picked.append(a)\n        elif n in ("boot.img", "dtbo.img", "vbmeta.img", "recovery.img", "SHA256SUMS", "sha256sum.txt"):\n            picked.append(a)\n    return picked or assets\n\n\ndef local_release_ready(out_dir: Path) -> bool:\n    if not out_dir.is_dir():\n        return False\n    zips = list(out_dir.glob("*.zip"))\n    imgs = list(out_dir.glob("*.img"))\n    sums = list(out_dir.glob("*.sha256sum")) + ([out_dir / "SHA256SUMS"] if (out_dir / "SHA256SUMS").is_file() else [])\n    return bool((zips or imgs) and sums)\n\n\ndef local_variant_ready(out_dir: Path, variant: str) -> bool:\n    if not out_dir.is_dir():\n        return False\n    sums = sorted(out_dir.glob("*.sha256sum"))\n    if not sums:\n        return False\n    matched = []\n    for sf in sums:\n        if not variant or variant == "all":\n            matched.append(sf)\n        elif classify_zip(sf.name) == variant:\n            matched.append(sf)\n    if not matched and len(sums) == 1:\n        matched = sums\n    if not matched:\n        return False\n    for sf in matched:\n        entries = 0\n        for raw in sf.read_text(encoding="utf-8", errors="replace").splitlines():\n            parts = raw.strip().split()\n            if len(parts) < 2:\n                continue\n            fname = parts[-1].lstrip("*")\n            target = out_dir / fname\n            if not target.is_file() or target.stat().st_size == 0:\n                return False\n            entries += 1\n        if entries == 0:\n            return False\n    return True\n\n\ndef discover_local_releases(base_out: Path) -> list[dict]:\n    """Scan base_out for complete local builds so flashing works 100% offline."""\n    found: list[tuple[float, dict]] = []\n    if not base_out.is_dir():\n        return []\n    candidates: list[tuple[str, Path]] = []\n    if local_release_ready(base_out):\n        candidates.append((base_out.name, base_out))\n    for sub in sorted(base_out.iterdir()):\n        if sub.is_dir() and local_release_ready(sub):\n            candidates.append((sub.name, sub))\n    for tag, d in candidates:\n        files = [f for f in sorted(d.iterdir()) if f.is_file() and not f.name.endswith(".part")]\n        zips = [f for f in files if f.name.endswith(".zip")]\n        if not zips:\n            continue\n        newest_mtime = max(f.stat().st_mtime for f in zips)\n        date_str = time.strftime("%Y-%m-%d", time.localtime(newest_mtime))\n        assets = [{"name": f.name, "size": f.stat().st_size, "browser_download_url": ""} for f in files]\n        found.append((newest_mtime, {\n            "tag_name": tag,\n            "published_at": date_str,\n            "assets": assets,\n            "_local_only": True,\n            "_local_dir": str(d),\n        }))\n    found.sort(key=lambda x: x[0], reverse=True)\n    return [r for _, r in found]\n\n\ndef download_file(url: str, dest: Path, expected_size: int, token: str = "") -> None:\n    dest.parent.mkdir(parents=True, exist_ok=True)\n    if dest.is_file() and expected_size > 0 and dest.stat().st_size == expected_size:\n        print(f"  {GRN}✔{RST} {dest.name} {DIM}(already downloaded, {fmt_bytes(expected_size)}){RST}")\n        return\n\n    part = dest.with_name(dest.name + ".part")\n    resume_from = part.stat().st_size if part.is_file() else 0\n    if expected_size > 0 and resume_from > expected_size:\n        part.unlink(missing_ok=True)\n        resume_from = 0\n\n    headers = {"User-Agent": UA}\n    if resume_from > 0:\n        headers["Range"] = f"bytes={resume_from}-"\n\n    req = urllib.request.Request(url, headers=headers)\n    try:\n        resp_cm = urllib.request.urlopen(req, timeout=60)\n    except urllib.error.HTTPError as exc:\n        if exc.code in (403, 404) and token:\n            headers["Authorization"] = f"Bearer {token}"\n            resp_cm = urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=60)\n        else:\n            raise\n    with resp_cm as resp:\n        status = getattr(resp, "status", 200)\n        if resume_from > 0 and status != 206:\n            resume_from = 0\n        cl = resp.headers.get("Content-Length")\n        total = (resume_from + int(cl)) if cl and cl.isdigit() else expected_size\n        mode = "ab" if resume_from > 0 else "wb"\n        done = resume_from\n        t0 = time.monotonic()\n        last_draw = 0.0\n        with open(part, mode) as fh:\n            while True:\n                chunk = resp.read(256 * 1024)\n                if not chunk:\n                    break\n                fh.write(chunk)\n                done += len(chunk)\n                now = time.monotonic()\n                if now - last_draw >= 0.12 or (total and done >= total):\n                    last_draw = now\n                    elapsed = max(0.05, now - t0)\n                    speed = (done - resume_from) / elapsed\n                    if total and total > 0:\n                        pct = min(100.0, done * 100.0 / total)\n                        bar_w = 22\n                        filled = int(bar_w * pct / 100.0)\n                        bar = "▰" * filled + "▱" * (bar_w - filled)\n                        line = (\n                            f"\\r  {CYN}{bar}{RST} {BLD}{pct:5.1f}%{RST}  "\n                            f"{fmt_bytes(done)} / {fmt_bytes(total)}  "\n                            f"{DIM}({fmt_bytes(int(speed))}/s){RST}  {dest.name[:32]}"\n                        )\n                    else:\n                        line = f"\\r  {fmt_bytes(done)}  {DIM}({fmt_bytes(int(speed))}/s){RST}  {dest.name[:36]}"\n                    sys.stdout.write(line + "   ")\n                    sys.stdout.flush()\n        sys.stdout.write("\\r" + " " * 96 + "\\r")\n        sys.stdout.flush()\n\n    if expected_size > 0 and part.stat().st_size != expected_size:\n        raise RuntimeError(\n            f"Incomplete download for {dest.name}: got {part.stat().st_size} bytes, expected {expected_size}"\n        )\n    part.replace(dest)\n    print(f"  {GRN}✔{RST} {dest.name} {DIM}({fmt_bytes(dest.stat().st_size)}){RST}")\n\n\ndef sha256_file(path: Path) -> str:\n    h = hashlib.sha256()\n    with open(path, "rb") as fh:\n        while True:\n            buf = fh.read(1024 * 1024)\n            if not buf:\n                break\n            h.update(buf)\n    return h.hexdigest()\n\n\ndef verify_checksums(out_dir: Path) -> bool:\n    sum_files = sorted(out_dir.glob("*.sha256sum"))\n    if (out_dir / "SHA256SUMS").is_file():\n        sum_files.append(out_dir / "SHA256SUMS")\n    if not sum_files:\n        print(f"  {YEL}▲{RST} No .sha256sum / SHA256SUMS file in {out_dir}; skipped hash verification.")\n        return True\n    ok = True\n    checked = 0\n    for sf in sum_files:\n        for raw in sf.read_text(encoding="utf-8", errors="replace").splitlines():\n            line = raw.strip()\n            if not line:\n                continue\n            parts = line.split()\n            if len(parts) < 2:\n                continue\n            expected = parts[0].lower()\n            fname = parts[-1].lstrip("*")\n            target = out_dir / fname\n            if not target.is_file():\n                continue\n            actual = sha256_file(target)\n            checked += 1\n            if actual == expected:\n                print(f"  {GRN}✔{RST} SHA-256 OK: {fname}")\n            else:\n                print(f"  {RED}✖{RST} SHA-256 MISMATCH: {fname}")\n                print(f"      expected: {expected}")\n                print(f"      actual:   {actual}")\n                target.unlink(missing_ok=True)\n                ok = False\n    if checked == 0:\n        print(f"  {YEL}▲{RST} No downloaded files matched entries in .sha256sum.")\n    return ok\n\n\ndef print_releases_table(releases: list[dict], base_out: Path) -> None:\n    print(f"\\n{BLD}{CYN}GitHub Releases{RST}  {DIM}({len(releases)} available){RST}")\n    print(f"{DIM}{\'─\' * 78}{RST}")\n    print(f"  {BLD}{\'#\':>2}  {\'TAG\':<26} {\'DATE\':<12} {\'VARIANTS\':<18} {\'SIZE\':>10}  STATUS{RST}")\n    print(f"{DIM}{\'─\' * 78}{RST}")\n    for idx, rel in enumerate(releases, 1):\n        tag = rel.get("tag_name", "?")\n        pub = (rel.get("published_at") or rel.get("created_at") or "")[:10]\n        assets = rel.get("assets", [])\n        total_sz = sum(int(a.get("size", 0)) for a in assets)\n        vlist = release_variants(rel)\n        vstr = "/".join(vlist) if vlist else f"{len(assets)} files"\n        badge = f"{GRN}[LOCAL]{RST}" if local_release_ready(base_out / tag) else f"{DIM}remote{RST}"\n        latest = f" {MAG}★{RST}" if idx == 1 else ""\n        print(\n            f"  {BLD}{idx:>2}{RST}  {tag:<26} {pub:<12} {vstr:<18} {fmt_bytes(total_sz):>10}  {badge}{latest}"\n        )\n    print(f"{DIM}{\'─\' * 78}{RST}")\n\n\ndef main() -> int:\n    ap = argparse.ArgumentParser(description="Fetch amogus_doha releases from GitHub Releases")\n    ap.add_argument("--list", action="store_true", help="List all GitHub releases and exit")\n    ap.add_argument("--json", action="store_true", help="Output JSON (with --list)")\n    ap.add_argument("--tag", default="", help="Release tag to download (or \'latest\')")\n    ap.add_argument("--variant", choices=("debloat", "vanilla", "all"), default="", help="ROM variant to download")\n    ap.add_argument("--out", default=str(ROOT / "gcp-out"), help="Base output directory (default: ./gcp-out)")\n    ap.add_argument("--repo", default="", help="GitHub repo owner/name")\n    ap.add_argument("--flash", action="store_true", help="One-click download, verify, and flash via tools/device.sh")\n    ap.add_argument("--dry-run", action="store_true", help="Pass --dry-run to tools/device.sh flash")\n    ap.add_argument("--sideload-only", action="store_true", help="Pass --sideload-only to tools/device.sh flash")\n    ap.add_argument("--current-slot", action="store_true", help="Pass --current-slot to tools/device.sh flash")\n    ap.add_argument("--yes", action="store_true", help="Pass --yes to tools/device.sh flash")\n    ap.add_argument("--refresh", action="store_true", help="Always query GitHub even if local release files exist")\n    args = ap.parse_args()\n\n    if args.flash and IS_TERMUX:\n        print(f"{RED}✖ USB flashing is not supported in Termux.{RST}", file=sys.stderr)\n        print(\n            "  Android fastboot/ADB USB flashing requires a desktop OS (Linux, macOS, or Windows).\\n"\n            "  On Termux you can still browse or download releases without --flash:\\n"\n            "    python3 tools/studio.py --gh-fetch",\n            file=sys.stderr,\n        )\n        return 2\n\n    repo = detect_repo(args.repo or None)\n    token = read_gh_token()\n    base_out = Path(args.out).resolve()\n\n    # Fast-path: if a concrete --tag already exists locally with all files intact,\n    # skip querying GitHub Releases and skip re-downloading (unless --refresh).\n    if args.tag and args.tag.lower() != "latest" and not args.list and not args.refresh:\n        local_dir = base_out / args.tag\n        if local_variant_ready(local_dir, args.variant):\n            disp_local = ("./" + os.path.relpath(local_dir, ROOT)) if str(local_dir).startswith(str(ROOT)) else str(local_dir)\n            print(f"{GRN}✔{RST} Local build already present in {BLD}{disp_local}{RST} — skipping download.")\n            if args.flash:\n                device_sh = ROOT / "tools" / "device.sh"\n                if not device_sh.is_file():\n                    print(f"{RED}✖ Missing {device_sh}{RST}", file=sys.stderr)\n                    return 1\n                cmd = [str(device_sh), "flash", str(local_dir)]\n                if args.variant and args.variant != "all":\n                    cmd.extend(["--variant", args.variant])\n                if args.dry_run:\n                    cmd.append("--dry-run")\n                if args.sideload_only:\n                    cmd.append("--sideload-only")\n                if args.current_slot:\n                    cmd.append("--current-slot")\n                if args.yes:\n                    cmd.append("--yes")\n                print(f"\\n{CYN}▸{RST} Handing off to one-click flasher: {BLD}{\' \'.join(cmd)}{RST}\\n", flush=True)\n                return subprocess.call(cmd, cwd=str(ROOT))\n            print(f"\\n{CYN}▸{RST} Verifying local SHA-256 checksums...", flush=True)\n            if verify_checksums(local_dir):\n                print(f"\\n{GRN}✔ Local release {args.tag} verified in:{RST} {local_dir}")\n                return 0\n            print(f"{YEL}▲ Local checksum mismatch; falling back to GitHub download...{RST}", flush=True)\n\n    offline_mode = False\n    if not args.json:\n        print(f"{CYN}▸{RST} Querying GitHub Releases for {BLD}{repo}{RST}...", flush=True)\n    try:\n        releases = fetch_releases(repo, token)\n    except Exception as exc:\n        local_rels = discover_local_releases(base_out)\n        if local_rels:\n            offline_mode = True\n            releases = local_rels\n            if not args.json:\n                print(f"{YEL}▲ Offline / GitHub unreachable — using {len(local_rels)} local build(s) in {base_out}.{RST}", flush=True)\n        else:\n            print(f"{RED}✖ {exc}{RST}", file=sys.stderr)\n            return 1\n\n    # Merge any local-only build folders not listed on GitHub (e.g. VM-fetched or custom local builds)\n    if not offline_mode:\n        known_tags = {r.get("tag_name") for r in releases}\n        for lr in discover_local_releases(base_out):\n            if lr["tag_name"] not in known_tags:\n                releases.insert(0, lr)\n                known_tags.add(lr["tag_name"])\n\n    if not releases:\n        print(f"{YEL}▲ No published or local releases found for {repo}.{RST}", file=sys.stderr)\n        return 1\n\n    if args.list and args.json:\n        payload = []\n        for rel in releases:\n            tag = rel.get("tag_name", "?")\n            pub = (rel.get("published_at") or rel.get("created_at") or "")[:10]\n            assets = rel.get("assets", [])\n            loc_dir = Path(rel["_local_dir"]) if rel.get("_local_dir") else (base_out / tag)\n            payload.append({\n                "tag": tag,\n                "date": pub,\n                "variants": release_variants(rel),\n                "total_size": sum(int(a.get("size", 0)) for a in assets),\n                "size_str": fmt_bytes(sum(int(a.get("size", 0)) for a in assets)),\n                "local": bool(rel.get("_local_only")) or local_release_ready(loc_dir),\n                "offline": offline_mode,\n                "assets_count": len(assets),\n                "prerelease": bool(rel.get("prerelease")),\n            })\n        print(json.dumps(payload))\n        return 0\n    print_releases_table(releases, base_out)\n    if args.list:\n        return 0\n\n    chosen: dict | None = None\n    if args.tag:\n        if args.tag.lower() == "latest":\n            chosen = releases[0]\n        else:\n            for r in releases:\n                if r.get("tag_name") == args.tag:\n                    chosen = r\n                    break\n            if chosen is None:\n                print(f"{RED}✖ Release tag not found: {args.tag}{RST}", file=sys.stderr)\n                return 1\n    else:\n        if not sys.stdin.isatty():\n            chosen = releases[0]\n            print(f"{DIM}Non-interactive stdin: defaulting to latest release {chosen[\'tag_name\']}{RST}")\n        else:\n            while chosen is None:\n                try:\n                    raw = input(f"\\n{BLD}Select release [1-{len(releases)}, default 1, q to quit]:{RST} ").strip()\n                except (KeyboardInterrupt, EOFError):\n                    print("\\nCancelled.")\n                    return 0\n                if raw.lower() in ("q", "quit", "exit"):\n                    return 0\n                if raw == "":\n                    chosen = releases[0]\n                elif raw.isdigit() and 1 <= int(raw) <= len(releases):\n                    chosen = releases[int(raw) - 1]\n                else:\n                    # Allow typing a tag name directly\n                    for r in releases:\n                        if r.get("tag_name") == raw:\n                            chosen = r\n                            break\n                    if chosen is None:\n                        print(f"{YEL}Invalid selection: {raw}{RST}")\n\n    tag = chosen["tag_name"]\n    assets = chosen.get("assets", [])\n    if not assets:\n        print(f"{RED}✖ Release {tag} has no downloadable assets.{RST}", file=sys.stderr)\n        return 1\n\n    variants = release_variants(chosen)\n    variant = args.variant\n    if not variant:\n        if len(variants) > 1 and sys.stdin.isatty():\n            print(f"\\n{BLD}Available variants in {tag}:{RST}")\n            opts = variants + ["all"]\n            for i, v in enumerate(opts, 1):\n                print(f"  [{i}] {v}")\n            try:\n                vraw = input(f"{BLD}Choose variant [1-{len(opts)}, default 1 ({opts[0]})]:{RST} ").strip()\n            except (KeyboardInterrupt, EOFError):\n                print("\\nCancelled.")\n                return 0\n            if vraw == "":\n                variant = opts[0]\n            elif vraw.isdigit() and 1 <= int(vraw) <= len(opts):\n                variant = opts[int(vraw) - 1]\n            elif vraw in opts:\n                variant = vraw\n            else:\n                variant = opts[0]\n        else:\n            variant = "all" if len(variants) <= 1 else variants[0]\n\n    to_fetch = filter_assets_for_variant(assets, variant)\n    out_dir = Path(chosen["_local_dir"]) if chosen.get("_local_dir") else (base_out / tag)\n    out_dir.mkdir(parents=True, exist_ok=True)\n\n    if (offline_mode or chosen.get("_local_only")) and local_variant_ready(out_dir, variant):\n        disp_out = ("./" + os.path.relpath(out_dir, ROOT)) if str(out_dir).startswith(str(ROOT)) else str(out_dir)\n        print(f"\\n{GRN}✔{RST} Using local build in {BLD}{disp_out}{RST} (offline — skipping download).", flush=True)\n        if not args.flash:\n            print(f"\\n{CYN}▸{RST} Verifying SHA-256 checksums...", flush=True)\n            if not verify_checksums(out_dir):\n                print(f"{RED}✖ Checksum verification failed.{RST}", file=sys.stderr)\n                return 1\n            print(f"\\n{GRN}✔ Local release {tag} verified in:{RST} {out_dir}")\n    else:\n        disp_out = ("./" + os.path.relpath(out_dir, ROOT)) if str(out_dir).startswith(str(ROOT)) else str(out_dir)\n        print(f"\\n{CYN}▸{RST} Downloading {BLD}{tag}{RST} ({variant}, {len(to_fetch)} file(s)) → {disp_out}", flush=True)\n        for a in to_fetch:\n            url = a.get("browser_download_url", "")\n            if not url:\n                continue\n            dest = out_dir / a["name"]\n            try:\n                download_file(url, dest, int(a.get("size", 0)), token)\n            except Exception as exc:\n                print(f"\\n{RED}✖ Download failed for {a[\'name\']}: {exc}{RST}", file=sys.stderr)\n                return 1\n\n        print(f"\\n{CYN}▸{RST} Verifying SHA-256 checksums...", flush=True)\n        if not verify_checksums(out_dir):\n            print(f"{RED}✖ Checksum verification failed; corrupted file(s) removed. Re-run to retry.{RST}", file=sys.stderr)\n            return 1\n\n        print(f"\\n{GRN}✔ Release {tag} ready in:{RST} {out_dir}")\n\n    if args.flash:\n        device_sh = ROOT / "tools" / "device.sh"\n        if not device_sh.is_file():\n            print(f"{RED}✖ Missing {device_sh}{RST}", file=sys.stderr)\n            return 1\n        is_mainline = ("mainline" in tag.lower()) or (not list(out_dir.glob("*.zip")) and bool(list(out_dir.glob("super*.img")) or list(out_dir.glob("boot*.img"))))\n        cmd = [str(device_sh), "mainline-flash" if is_mainline else "flash", str(out_dir)]\n        if variant and variant != "all":\n            cmd.extend(["--variant", variant])\n        if args.dry_run:\n            cmd.append("--dry-run")\n        if args.sideload_only:\n            cmd.append("--sideload-only")\n        if args.current_slot:\n            cmd.append("--current-slot")\n        if args.yes:\n            cmd.append("--yes")\n        print(f"\\n{CYN}▸{RST} Handing off to one-click flasher: {BLD}{\' \'.join(cmd)}{RST}\\n", flush=True)\n        return subprocess.call(cmd, cwd=str(ROOT))\n\n    return 0\n\n\nif __name__ == "__main__":\n    raise SystemExit(main())\n',
    '--stock-fw': '#!/usr/bin/env python3\n"""Auto-detect Motorola Moto G8 Plus (doha) country/carrier, fetch stock firmware from Lolinet,\nand optionally perform a full fresh fastboot flash (flashfile.xml) + chain into crDroid EROFS.\n\nUsage:\n  python3 tools/studio.py --stock-fw [options]\n\nOptions:\n  --list-channels     List all official Lolinet carrier channels for doha and exit\n  --channel CH        Override auto-detected carrier channel (e.g. RETIN, RETBR, RETEU)\n  --list              List available stock firmware zips in the selected channel and exit\n  --download-only     Download the stock firmware zip without flashing\n  --dry-run           Parse flashfile.xml and print fastboot commands without flashing\n  --out DIR           Base download directory (default: ./stock-firmware)\n  --no-chain          Do not prompt to flash crDroid EROFS after stock flash completes\n"""\nfrom __future__ import annotations\n\nimport argparse\nimport hashlib\nimport html\nimport os\nimport re\nimport shutil\nimport subprocess\nimport sys\nimport time\nimport urllib.error\nimport urllib.parse\nimport urllib.request\nimport xml.etree.ElementTree as ET\nimport zipfile\nfrom pathlib import Path\n\nsys.dont_write_bytecode = True\n\nROOT = Path(__file__).resolve().parent.parent\nLOLINET_BASE = "https://mirrors-obs-2.lolinet.com/firmware/lenomola/2019/doha/official/"\nUA = "Mozilla/5.0 (compatible; Google-Agent; +https://developers.google.com/crawling/docs/crawlers-fetchers/google-agent)"\n\nIS_TERMUX = bool(\n    os.environ.get("TERMUX_VERSION")\n    or os.environ.get("PREFIX", "").startswith("/data/data/com.termux")\n)\n\n_COLOR = (\n    os.environ.get("FORCE_COLOR", "").lower() in ("1", "true", "yes", "always")\n    or (sys.stdout.isatty() and not os.environ.get("NO_COLOR"))\n)\nRST = "\\033[0m" if _COLOR else ""\nBLD = "\\033[1m" if _COLOR else ""\nDIM = "\\033[2m" if _COLOR else ""\nRED = "\\033[1;31m" if _COLOR else ""\nYEL = "\\033[1;33m" if _COLOR else ""\nGRN = "\\033[1;32m" if _COLOR else ""\nCYN = "\\033[1;36m" if _COLOR else ""\nMAG = "\\033[1;35m" if _COLOR else ""\n\nCARRIER_REGIONS = {\n    "RETIN": "India (Retail)",\n    "RETBR": "Brazil (Retail)",\n    "RETEU": "Europe (Retail)",\n    "RETEU_RS": "Europe / Serbia (Retail)",\n    "RETGB": "United Kingdom (Retail)",\n    "RETLA": "Latin America (Retail)",\n    "RETAR": "Argentina (Retail)",\n    "RETAPAC": "Asia-Pacific (Retail)",\n    "RETMEA": "Middle East & Africa (Retail)",\n    "RETRU": "Russia (Retail)",\n    "RETAIL": "Global (Retail)",\n    "AMXBR": "Brazil (Claro / AMX)",\n    "AMXCL": "Chile (Claro / AMX)",\n    "AMXLA": "Latin America (Claro / AMX)",\n    "AMXMX": "Mexico (Telcel / AMX)",\n    "AMXPE": "Peru (Claro / AMX)",\n    "ATTMX": "Mexico (AT&T)",\n    "EEGB": "United Kingdom (EE)",\n    "OPENCL": "Chile (Open)",\n    "OPENLA": "Latin America (Open)",\n    "OPENMX": "Mexico (Open)",\n    "ORAEU": "Europe (Orange)",\n    "PLUSPL": "Poland (Plus)",\n    "TEFBR": "Brazil (Vivo / Telefónica)",\n    "TEFMX": "Mexico (Movistar / Telefónica)",\n    "TIGCA": "Central America (Tigo)",\n    "TIMBR": "Brazil (TIM)",\n    "WINDIT": "Italy (WindTre)",\n}\n\n\ndef fmt_bytes(n: int) -> str:\n    if n >= 1024 ** 3:\n        return f"{n / (1024 ** 3):.2f} GiB"\n    if n >= 1024 ** 2:\n        return f"{n / (1024 ** 2):.1f} MiB"\n    if n >= 1024:\n        return f"{n / 1024:.1f} KiB"\n    return f"{n} B"\n\n\ndef run_capture(cmd: list[str], timeout: int = 8) -> tuple[int, str, str]:\n    try:\n        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)\n        return p.returncode, p.stdout.strip(), p.stderr.strip()\n    except Exception as exc:\n        return 1, "", str(exc)\n\n\ndef detect_connected_device() -> dict[str, str]:\n    """Probe ADB or Fastboot for device codename, SKU, and carrier channel."""\n    info: dict[str, str] = {"mode": "", "product": "", "sku": "", "carrier": "", "model": ""}\n\n    if shutil.which("adb"):\n        rc, out, _ = run_capture(["adb", "devices"])\n        if rc == 0:\n            lines = [ln for ln in out.splitlines()[1:] if ln.strip() and "\\tdevice" in ln or "\\trecovery" in ln]\n            if lines:\n                info["mode"] = "adb"\n                props = {\n                    "product": ["ro.product.device", "ro.boot.device", "ro.build.product"],\n                    "sku": ["ro.boot.hardware.sku"],\n                    "carrier": ["ro.carrier", "ro.boot.carrier"],\n                    "model": ["ro.product.model"],\n                }\n                for key, names in props.items():\n                    for prop in names:\n                        r2, val, _ = run_capture(["adb", "shell", "getprop", prop], timeout=5)\n                        if r2 == 0 and val:\n                            info[key] = val.strip()\n                            break\n                return info\n\n    if shutil.which("fastboot"):\n        rc, out, _ = run_capture(["fastboot", "devices"])\n        if rc == 0 and out.strip():\n            info["mode"] = "fastboot"\n            for key, var in (("product", "product"), ("sku", "sku"), ("carrier", "ro.carrier")):\n                r2, o2, e2 = run_capture(["fastboot", "getvar", var], timeout=6)\n                combined = o2 + "\\n" + e2\n                m = re.search(rf"{re.escape(var)}:\\s*(\\S+)", combined, re.I)\n                if m:\n                    info[key] = m.group(1).strip()\n            return info\n\n    return info\n\n\ndef fetch_html_links(url: str) -> list[str]:\n    req = urllib.request.Request(url, headers={"User-Agent": UA})\n    try:\n        with urllib.request.urlopen(req, timeout=25) as resp:\n            body = resp.read().decode("utf-8", errors="replace")\n    except urllib.error.HTTPError as exc:\n        raise RuntimeError(f"Lolinet HTTP {exc.code} for {url}") from exc\n    except urllib.error.URLError as exc:\n        raise RuntimeError(f"Network error contacting Lolinet: {exc.reason}") from exc\n\n    base_path = urllib.parse.urlparse(url).path\n    if not base_path.endswith("/"):\n        base_path += "/"\n    hrefs = re.findall(r\'href="([^"]+)"\', body, re.I)\n    cleaned: list[str] = []\n    for h in hrefs:\n        h = html.unescape(h)\n        if h.startswith(("?", "#", "http://", "https://", "//")) or h in ("..", "../", ".", "./"):\n            continue\n        if h.startswith("/"):\n            if h.startswith(base_path) and len(h) > len(base_path):\n                rel = h[len(base_path):]\n                if "/" not in rel.rstrip("/"):\n                    cleaned.append(rel)\n            continue\n        cleaned.append(h)\n    return cleaned\n\n\ndef fetch_channels() -> list[str]:\n    links = fetch_html_links(LOLINET_BASE)\n    chans = sorted({h.rstrip("/") for h in links if h.endswith("/")})\n    return chans\n\n\ndef fetch_channel_zips(channel: str) -> list[str]:\n    url = urllib.parse.urljoin(LOLINET_BASE, f"{channel}/")\n    links = fetch_html_links(url)\n    zips = [urllib.parse.unquote(h) for h in links if h.lower().endswith(".zip")]\n\n    # Sort Android 10 (QPIS30 / _10_) ahead of Android 9 (PPIS29 / _9.0_), newest revision first\n    def _sort_key(name: str):\n        ver = 10 if ("_10_" in name or "QPIS" in name.upper()) else (9 if ("_9.0_" in name or "PPIS" in name.upper()) else 0)\n        nums = [int(x) for x in re.findall(r"\\d+", name)]\n        return (ver, nums, name)\n\n    return sorted(set(zips), key=_sort_key, reverse=True)\n\n\ndef parse_zip_meta(name: str) -> tuple[str, str]:\n    android = "Android 10" if ("_10_" in name or "QPIS" in name.upper()) else ("Android 9" if ("_9.0_" in name or "PPIS" in name.upper()) else "Stock")\n    m = re.search(r"((?:Q|P)[A-Z0-9]+\\.\\d+-[A-Z0-9-]+)", name)\n    build_id = m.group(1) if m else name[:32]\n    return android, build_id\n\n\ndef download_file(url: str, dest: Path) -> None:\n    dest.parent.mkdir(parents=True, exist_ok=True)\n    # Probe remote size via HEAD first so we can skip already-complete files\n    remote_size = 0\n    try:\n        hreq = urllib.request.Request(url, method="HEAD", headers={"User-Agent": UA})\n        with urllib.request.urlopen(hreq, timeout=20) as hresp:\n            cl = hresp.headers.get("Content-Length")\n            if cl and cl.isdigit():\n                remote_size = int(cl)\n    except Exception:\n        pass\n\n    if dest.is_file() and remote_size > 0 and dest.stat().st_size == remote_size:\n        print(f"  {GRN}✔{RST} {dest.name} {DIM}(already downloaded, {fmt_bytes(remote_size)}){RST}")\n        return\n\n    part = dest.with_name(dest.name + ".part")\n    resume_from = part.stat().st_size if part.is_file() else 0\n    if remote_size > 0 and resume_from > remote_size:\n        part.unlink(missing_ok=True)\n        resume_from = 0\n\n    headers = {"User-Agent": UA}\n    if resume_from > 0:\n        headers["Range"] = f"bytes={resume_from}-"\n\n    req = urllib.request.Request(url, headers=headers)\n    with urllib.request.urlopen(req, timeout=60) as resp:\n        status = getattr(resp, "status", 200)\n        if resume_from > 0 and status != 206:\n            resume_from = 0\n        cl = resp.headers.get("Content-Length")\n        total = (resume_from + int(cl)) if cl and cl.isdigit() else remote_size\n        mode = "ab" if resume_from > 0 else "wb"\n        done = resume_from\n        t0 = time.monotonic()\n        last_draw = 0.0\n        with open(part, mode) as fh:\n            while True:\n                chunk = resp.read(256 * 1024)\n                if not chunk:\n                    break\n                fh.write(chunk)\n                done += len(chunk)\n                now = time.monotonic()\n                if now - last_draw >= 0.12 or (total and done >= total):\n                    last_draw = now\n                    elapsed = max(0.05, now - t0)\n                    speed = (done - resume_from) / elapsed\n                    if total and total > 0:\n                        pct = min(100.0, done * 100.0 / total)\n                        bar_w = 22\n                        filled = int(bar_w * pct / 100.0)\n                        bar = "▰" * filled + "▱" * (bar_w - filled)\n                        line = (\n                            f"\\r  {CYN}{bar}{RST} {BLD}{pct:5.1f}%{RST}  "\n                            f"{fmt_bytes(done)} / {fmt_bytes(total)}  "\n                            f"{DIM}({fmt_bytes(int(speed))}/s){RST}"\n                        )\n                    else:\n                        line = f"\\r  {fmt_bytes(done)}  {DIM}({fmt_bytes(int(speed))}/s){RST}"\n                    sys.stdout.write(line + "   ")\n                    sys.stdout.flush()\n        sys.stdout.write("\\r" + " " * 90 + "\\r")\n        sys.stdout.flush()\n\n    if remote_size > 0 and part.stat().st_size != remote_size:\n        raise RuntimeError(f"Incomplete download: got {part.stat().st_size}, expected {remote_size}")\n    part.replace(dest)\n    print(f"  {GRN}✔{RST} Downloaded {dest.name} {DIM}({fmt_bytes(dest.stat().st_size)}){RST}")\n\n\ndef md5_file(path: Path) -> str:\n    h = hashlib.md5()\n    with open(path, "rb") as fh:\n        while True:\n            buf = fh.read(1024 * 1024)\n            if not buf:\n                break\n            h.update(buf)\n    return h.hexdigest()\n\n\ndef parse_flashfile_xml(xml_path: Path) -> list[dict[str, str]]:\n    tree = ET.parse(xml_path)\n    root = tree.getroot()\n    steps: list[dict[str, str]] = []\n    for elem in root.findall(".//step"):\n        op = (elem.attrib.get("operation") or "").strip().lower()\n        if not op:\n            continue\n        # Never relock bootloader during a fresh custom-ROM prep flash!\n        var = (elem.attrib.get("var") or "").strip()\n        if op == "oem" and "lock" in var.lower():\n            continue\n        steps.append({\n            "operation": op,\n            "partition": (elem.attrib.get("partition") or "").strip(),\n            "filename": (elem.attrib.get("filename") or "").strip(),\n            "var": var,\n            "md5": (elem.attrib.get("MD5") or elem.attrib.get("md5") or "").strip().lower(),\n        })\n    return steps\n\n\ndef build_fastboot_cmd(step: dict[str, str], work_dir: Path) -> list[str] | None:\n    op = step["operation"]\n    if op == "getvar":\n        return ["fastboot", "getvar", step["var"]] if step["var"] else None\n    if op == "oem":\n        return ["fastboot", "oem"] + step["var"].split() if step["var"] else None\n    if op == "flash":\n        if not step["partition"] or not step["filename"]:\n            return None\n        return ["fastboot", "flash", step["partition"], str(work_dir / step["filename"])]\n    if op == "erase":\n        return ["fastboot", "erase", step["partition"]] if step["partition"] else None\n    return None\n\n\ndef flash_stock_zip(zip_path: Path, dry_run: bool = False, auto_yes: bool = False) -> bool:\n    if not dry_run and not shutil.which("fastboot"):\n        print(f"{RED}✖ \'fastboot\' not found in PATH. Install android-tools first.{RST}", file=sys.stderr)\n        return False\n\n    extract_dir = zip_path.parent / "_extracted" / zip_path.stem\n    xml_candidates = list(extract_dir.rglob("flashfile.xml")) if extract_dir.is_dir() else []\n    if not xml_candidates:\n        print(f"\\n{CYN}▸{RST} Extracting {zip_path.name} → {extract_dir} ...")\n        extract_dir.mkdir(parents=True, exist_ok=True)\n        with zipfile.ZipFile(zip_path, "r") as zf:\n            zf.extractall(extract_dir)\n        xml_candidates = list(extract_dir.rglob("flashfile.xml"))\n\n    if not xml_candidates:\n        print(f"{RED}✖ flashfile.xml not found inside {zip_path.name}{RST}", file=sys.stderr)\n        return False\n\n    xml_path = xml_candidates[0]\n    work_dir = xml_path.parent\n    steps = parse_flashfile_xml(xml_path)\n    if not steps:\n        print(f"{RED}✖ No flash steps parsed from {xml_path}{RST}", file=sys.stderr)\n        return False\n\n    print(f"{CYN}▸{RST} Verifying stock image MD5 checksums ({len(steps)} steps in {xml_path.name})...")\n    for s in steps:\n        if s["operation"] == "flash" and s["filename"]:\n            fp = work_dir / s["filename"]\n            if not fp.is_file():\n                print(f"{RED}✖ Missing image referenced by flashfile.xml: {s[\'filename\']}{RST}", file=sys.stderr)\n                return False\n            if s["md5"]:\n                got = md5_file(fp)\n                if got != s["md5"]:\n                    print(f"{RED}✖ MD5 mismatch on {s[\'filename\']} (expected {s[\'md5\']}, got {got}){RST}", file=sys.stderr)\n                    return False\n    print(f"  {GRN}✔{RST} All stock firmware images verified.")\n\n    cmds: list[list[str]] = []\n    for s in steps:\n        c = build_fastboot_cmd(s, work_dir)\n        if c:\n            cmds.append(c)\n\n    if dry_run:\n        print(f"\\n{BLD}{YEL}Dry-run — {len(cmds)} fastboot command(s) would execute:{RST}")\n        for i, c in enumerate(cmds, 1):\n            print(f"  [{i:02d}/{len(cmds):02d}] {\' \'.join(c)}")\n        return True\n\n    # Ensure device is in fastboot mode\n    rc, fb_out, _ = run_capture(["fastboot", "devices"])\n    if rc != 0 or not fb_out.strip():\n        if shutil.which("adb"):\n            r_adb, adb_out, _ = run_capture(["adb", "devices"])\n            if r_adb == 0 and any("\\tdevice" in ln or "\\trecovery" in ln for ln in adb_out.splitlines()[1:]):\n                print(f"\\n{CYN}▸{RST} Rebooting connected ADB device into bootloader...")\n                subprocess.run(["adb", "reboot", "bootloader"], check=False)\n                for _ in range(30):\n                    time.sleep(1)\n                    r_fb, f_out, _ = run_capture(["fastboot", "devices"])\n                    if r_fb == 0 and f_out.strip():\n                        fb_out = f_out\n                        break\n\n    if not fb_out.strip():\n        print(f"\\n{YEL}▲ Put Moto G8 Plus into Fastboot mode (Power + Vol Down) and connect USB.{RST}")\n        print("  Waiting up to 60s for fastboot device...")\n        for _ in range(60):\n            time.sleep(1)\n            r_fb, f_out, _ = run_capture(["fastboot", "devices"])\n            if r_fb == 0 and f_out.strip():\n                fb_out = f_out\n                break\n        if not fb_out.strip():\n            print(f"{RED}✖ Timed out waiting for fastboot device.{RST}", file=sys.stderr)\n            return False\n\n    print(f"\\n{RED}{BLD}⚠ WARNING: FULL FRESH STOCK FIRMWARE FLASH{RST}")\n    print("  This will WIPE ALL USER DATA and reflash stock partitions (gpt, bootloader, modem, system, vendor).")\n    print(f"  Firmware: {BLD}{zip_path.name}{RST}")\n    print(f"  Steps:    {len(cmds)} fastboot commands (bootloader stays UNLOCKED)")\n    if not auto_yes:\n        try:\n            confirm = input(f"\\n{BLD}Type YES to flash stock firmware now:{RST} ").strip()\n        except (KeyboardInterrupt, EOFError):\n            print("\\nCancelled.")\n            return False\n        if confirm != "YES":\n            print("Cancelled.")\n            return False\n\n    for i, cmd in enumerate(cmds, 1):\n        shown = " ".join(Path(x).name if idx == 3 else x for idx, x in enumerate(cmd))\n        print(f"\\n{CYN}[{i:02d}/{len(cmds):02d}]{RST} {BLD}{shown}{RST}")\n        rc = subprocess.call(cmd)\n        if rc != 0:\n            # getvar max-sparse-size can occasionally return non-zero on older fastboot builds; keep strict for flash/erase\n            if cmd[1] == "getvar":\n                print(f"  {YEL}▲ getvar returned {rc}; continuing...{RST}")\n                continue\n            print(f"{RED}✖ Fastboot step failed (exit {rc}). Stopping to protect device.{RST}", file=sys.stderr)\n            return False\n\n    print(f"\\n{GRN}{BLD}✔ Stock firmware flash complete!{RST}")\n    return True\n\n\ndef main() -> int:\n    ap = argparse.ArgumentParser(description="Auto-detect & fetch Motorola doha stock firmware from Lolinet")\n    ap.add_argument("--list-channels", action="store_true", help="List Lolinet carrier channels for doha and exit")\n    ap.add_argument("--channel", default="", help="Override carrier channel (e.g. RETIN, RETBR, RETEU)")\n    ap.add_argument("--list", action="store_true", help="List available stock zips in the selected channel and exit")\n    ap.add_argument("--download-only", action="store_true", help="Download stock zip only (skip fastboot flash)")\n    ap.add_argument("--dry-run", action="store_true", help="Print flashfile.xml fastboot steps without flashing")\n    ap.add_argument("--out", default=str(ROOT / "stock-firmware"), help="Download directory (default: ./stock-firmware)")\n    ap.add_argument("--no-chain", action="store_true", help="Skip prompt to flash crDroid EROFS after stock flash")\n    ap.add_argument("--detect-json", action="store_true", help="Output JSON with detected device + Lolinet channels")\n    ap.add_argument("--list-json", action="store_true", help="Output JSON with builds for --channel")\n    ap.add_argument("--zip", default="", help="Select a specific stock zip filename")\n    ap.add_argument("--yes", action="store_true", help="Skip interactive YES confirmation (already confirmed in TUI)")\n    args = ap.parse_args()\n\n    if IS_TERMUX and not (args.list_channels or args.list or args.detect_json or args.list_json or args.download_only or args.dry_run):\n        print(f"{YEL}▲ Termux detected: USB fastboot flashing is not supported on Termux.{RST}")\n        print("  Switching to download/browse mode only (use a desktop Linux/macOS/Windows PC to flash).\\n")\n        args.download_only = True\n\n    if not (args.detect_json or args.list_json):\n        print(f"{CYN}▸{RST} Fetching official doha carrier channels from Lolinet...")\n    try:\n        channels = fetch_channels()\n    except Exception as exc:\n        print(f"{RED}✖ {exc}{RST}", file=sys.stderr)\n        return 1\n\n    if args.detect_json:\n        import json as _json\n        dev = detect_connected_device() if not IS_TERMUX else {"mode": "", "product": "", "sku": "", "carrier": "", "model": ""}\n        det_ch = dev.get("carrier", "").upper()\n        if det_ch not in channels:\n            det_ch = ""\n        ch_rows = [{"id": ch, "region": CARRIER_REGIONS.get(ch, "Official"), "detected": (ch == det_ch)} for ch in channels]\n        ch_rows.sort(key=lambda r: (0 if r["detected"] else 1, r["id"]))\n        print(_json.dumps({"device": dev, "detected_channel": det_ch, "channels": ch_rows}))\n        return 0\n\n    if args.list_channels:\n        print(f"\\n{BLD}{CYN}Official Lolinet Channels for doha{RST}  {DIM}({len(channels)} channels){RST}")\n        print(f"{DIM}{\'─\' * 58}{RST}")\n        for ch in channels:\n            region = CARRIER_REGIONS.get(ch, "Carrier / Regional")\n            print(f"  {BLD}{ch:<12}{RST} {region}")\n        print(f"{DIM}{\'─\' * 58}{RST}")\n        print(f"Source: {LOLINET_BASE}")\n        return 0\n\n    channel = args.channel.strip().upper()\n    if not channel:\n        print(f"{CYN}▸{RST} Detecting connected Moto G8 Plus (ADB / Fastboot)...")\n        dev = detect_connected_device()\n        if dev["mode"]:\n            print(\n                f"  {GRN}✔{RST} Connected via {BLD}{dev[\'mode\'].upper()}{RST}: "\n                f"device={BLD}{dev[\'product\'] or \'?\'}{RST}, "\n                f"sku={dev[\'sku\'] or \'?\'}, carrier={BLD}{dev[\'carrier\'] or \'?\'}{RST}"\n            )\n            if dev["product"] and dev["product"].lower() not in ("doha", "doha_n", "amogus_doha"):\n                print(\n                    f"  {YEL}▲ Warning: connected device reports \'{dev[\'product\']}\' (expected \'doha\').{RST}"\n                )\n            cand = dev["carrier"].upper()\n            if cand in channels:\n                channel = cand\n                print(f"  {GRN}✔{RST} Matched Lolinet channel: {BLD}{channel}{RST} — {CARRIER_REGIONS.get(channel, \'Official\')}")\n        else:\n            print(f"  {YEL}▲ No ADB or Fastboot device detected.{RST}")\n\n    if not channel:\n        if not sys.stdin.isatty():\n            print(f"{RED}✖ No device detected and --channel not specified.{RST}", file=sys.stderr)\n            return 1\n        print(f"\\n{BLD}Select your Motorola carrier/country channel:{RST}")\n        for idx, ch in enumerate(channels, 1):\n            region = CARRIER_REGIONS.get(ch, "")\n            print(f"  {idx:>2}. {BLD}{ch:<10}{RST} {DIM}{region}{RST}")\n        while not channel:\n            try:\n                raw = input(f"\\n{BLD}Channel [1-{len(channels)} or name, e.g. RETIN, q to quit]:{RST} ").strip()\n            except (KeyboardInterrupt, EOFError):\n                print("\\nCancelled.")\n                return 0\n            if raw.lower() in ("q", "quit"):\n                return 0\n            if raw.isdigit() and 1 <= int(raw) <= len(channels):\n                channel = channels[int(raw) - 1]\n            elif raw.upper() in channels:\n                channel = raw.upper()\n            else:\n                print(f"{YEL}Unknown channel: {raw}{RST}")\n    elif channel not in channels:\n        print(f"{RED}✖ Channel \'{channel}\' not found on Lolinet. Available: {\', \'.join(channels)}{RST}", file=sys.stderr)\n        return 1\n\n    if not args.list_json:\n        print(f"\\n{CYN}▸{RST} Listing stock builds for {BLD}{channel}{RST} ({CARRIER_REGIONS.get(channel, \'Official\')})...")\n    try:\n        zips = fetch_channel_zips(channel)\n    except Exception as exc:\n        print(f"{RED}✖ {exc}{RST}", file=sys.stderr)\n        return 1\n\n    if not zips:\n        print(f"{RED}✖ No firmware zips found in {channel}.{RST}", file=sys.stderr)\n        return 1\n\n    out_dir = Path(args.out).resolve() / channel\n    if args.list_json:\n        import json as _json\n        rows = []\n        for idx, z in enumerate(zips, 1):\n            aver, bid = parse_zip_meta(z)\n            rows.append({\n                "zip": z,\n                "android": aver,\n                "build_id": bid,\n                "local": (out_dir / z).is_file(),\n                "latest": (idx == 1),\n            })\n        print(_json.dumps({"channel": channel, "region": CARRIER_REGIONS.get(channel, "Official"), "builds": rows}))\n        return 0\n    print(f"\\n{BLD}{CYN}Stock Firmware — {channel}{RST}  {DIM}({len(zips)} build(s)){RST}")\n    print(f"{DIM}{\'─\' * 82}{RST}")\n    for idx, z in enumerate(zips, 1):\n        aver, bid = parse_zip_meta(z)\n        badge = f"{GRN}[LOCAL]{RST}" if (out_dir / z).is_file() else f"{DIM}remote{RST}"\n        star = f" {MAG}★ latest{RST}" if idx == 1 else ""\n        print(f"  {BLD}{idx:>2}{RST}  {aver:<11} {bid:<30} {badge}{star}")\n        print(f"      {DIM}{z}{RST}")\n    print(f"{DIM}{\'─\' * 82}{RST}")\n\n    if args.list:\n        return 0\n\n    chosen_zip = ""\n    if args.zip:\n        if args.zip in zips:\n            chosen_zip = args.zip\n        else:\n            print(f"{RED}✖ Stock zip not found in {channel}: {args.zip}{RST}", file=sys.stderr)\n            return 1\n    elif not sys.stdin.isatty():\n        chosen_zip = zips[0]\n    else:\n        while not chosen_zip:\n            try:\n                raw = input(f"\\n{BLD}Select stock build [1-{len(zips)}, default 1 (latest), q to quit]:{RST} ").strip()\n            except (KeyboardInterrupt, EOFError):\n                print("\\nCancelled.")\n                return 0\n            if raw.lower() in ("q", "quit"):\n                return 0\n            if raw == "":\n                chosen_zip = zips[0]\n            elif raw.isdigit() and 1 <= int(raw) <= len(zips):\n                chosen_zip = zips[int(raw) - 1]\n            else:\n                print(f"{YEL}Invalid selection: {raw}{RST}")\n\n    dl_url = urllib.parse.urljoin(LOLINET_BASE, f"{channel}/{urllib.parse.quote(chosen_zip)}")\n    dest = out_dir / chosen_zip\n    print(f"\\n{CYN}▸{RST} Downloading {BLD}{chosen_zip}{RST} → {dest}")\n    try:\n        download_file(dl_url, dest)\n    except Exception as exc:\n        print(f"\\n{RED}✖ Download failed: {exc}{RST}", file=sys.stderr)\n        return 1\n\n    print(f"\\n{GRN}✔ Stock firmware ready:{RST} {dest}")\n\n    if args.download_only:\n        return 0\n\n    if not flash_stock_zip(dest, dry_run=args.dry_run, auto_yes=args.yes):\n        return 1\n\n    if not args.dry_run and not args.no_chain and sys.stdin.isatty():\n        try:\n            ans = input(f"\\n{BLD}Stock flash done! Flash crDroid EROFS from GitHub Releases now? [Y/n]:{RST} ").strip().lower()\n        except (KeyboardInterrupt, EOFError):\n            ans = "n"\n        if ans in ("", "y", "yes"):\n            return subprocess.call([sys.executable, str(ROOT / "tools" / "studio.py"), "--gh-fetch", "--flash"], cwd=str(ROOT))\n\n    return 0\n\n\nif __name__ == "__main__":\n    raise SystemExit(main())\n',
}

if len(_sys.argv) > 1 and _sys.argv[1] in _EMBEDDED_UTILS:
    _flag = _sys.argv[1]
    _code = _EMBEDDED_UTILS[_flag]
    _sys.argv = [f"studio.py {_flag}"] + _sys.argv[2:]
    _ns = {"__name__": "__main__", "__file__": __file__, "_EMBEDDED_CODE": _code}
    exec(compile(_code, f"tools/studio.py({_flag})", "exec"), _ns)
    _sys.exit(0)
elif len(_sys.argv) > 1 and _sys.argv[1] in ("-h", "--help"):
    print(__doc__.strip())
    _sys.exit(0)

"""Minimalist Interactive Terminal UI for the amogus_doha custom ROM build kit.

Clean, Claude Code-inspired 20/80 split-pane layout with zero external
dependencies (Python 3 stdlib + curses): semantic color psychology, live `/`
filtering, Tab section jumping, unattended VM tmux pipeline, clean vs. full
raw log streaming directly in the right 80% pane, right-pane-only mouse drag
selection, clickable controls, and comprehensive error handling.
"""

import base64
import collections
import curses
import functools
import datetime
import json
import os
import re
import select
import shlex
import shutil
import signal
import subprocess
import sys
import textwrap
import threading
import time
import unicodedata
from pathlib import Path

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parent.parent
ANSI_RE = re.compile(
    r"\x1b(?:\[[0-9;?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[()][A-Za-z0-9]|[=>])|\r"
)
_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
CLIP_TERMUX_MAX_BYTES = 256 * 1024  # Safe under Android Binder ~1 MiB clipboard IPC limit
CLIP_OSC52_TERMUX_BYTES = 5800      # Termux v0.118.3 MAX_OSC_STRING_LENGTH=8192 b64 chars (~6 KiB raw)
CLIP_OSC52_MAX_BYTES = 48 * 1024    # Safe under desktop xterm/tmux OSC 52 buffer limits


def _sanitize_log_line(raw: str) -> str:
    if "\x1b" in raw or "\r" in raw:
        raw = ANSI_RE.sub("", raw)
    raw = _CTRL_RE.sub("", raw)
    if "\t" in raw:
        raw = raw.expandtabs(4)
    return raw

PROFILES = [
    {
        "name": "Release Debloat",
        "detail": "user · ota/debloat · DEBLOAT=1 · NikGapps",
        "flag": "--release",
        "env": {"OTA_CHANNEL": "debloat", "DEBLOAT": "1"},
    },
    {
        "name": "Release Vanilla",
        "detail": "user · ota/vanilla · No GApps",
        "flag": "--release",
        "env": {"OTA_CHANNEL": "vanilla", "VANILLA": "1", "DEBLOAT": "0"},
    },
]

# Semantic Color Psychology Palette (each hue carries ONE clear meaning)
C_CORAL = 1     # Focus / "You are here" (active pointer, focused divider, brand)
C_TEXT = 2      # Pure white (primary titles & key values)
C_SUB = 3       # Crisp off-white (readable body text & unselected items)
C_MUTED = 4     # Readable silver (secondary metadata & footer hints)
C_LINE = 5      # Visible hairline divider
C_GREEN = 6     # Go / Build / Live / Success / Inline-stream indicator
C_BLUE = 7      # Infrastructure / VM / Calm control / Script commands
C_PURPLE = 8    # Shipping / Pipeline / Release & OTA / Flags / Branch
C_AMBER = 9     # Storage / Backup / Tips / Caution / ENV overrides
C_TEAL = 10     # Analysis / Diagnostics & Git
C_RED = 11      # Stop / Danger / Irreversible / Errors ONLY
C_SEL_BG = 12   # Selected normal row (subtle slate + pure white)
C_SEL_BAR = 13  # Selected coral pointer on slate
C_SEL_RED = 14  # Selected danger row (deep crimson + pure white)
C_BTN = 15      # Clickable action button pill
C_BTN_ALT = 16  # Active toggle button pill (purple/amber)
C_LOG_SEL = 17  # Mouse-selected log text highlight

IS_TERMUX = bool(
    os.environ.get("TERMUX_VERSION")
    or os.environ.get("PREFIX", "").startswith("/data/data/com.termux")
)

# Default to crisp universal 1-cell Unicode icons everywhere (Arch & Termux without Nerd Fonts).
# Opt in to Nerd Font PUA glyphs via NERD_FONTS=1 when using a Nerd Font terminal font.
_nf_env = os.environ.get("NERD_FONTS", "0")
_NF = _nf_env.lower() in ("1", "true", "yes", "on")

ICONS = {
    "brand":    "" if _NF else "✦",   # nf-fa-android
    "folder":   "" if _NF else "◫",   # nf-fa-folder_open
    "branch":   "" if _NF else "⎇",   # nf-dev-git_branch
    "theme":    "" if _NF else "◐",   # nf-fae-palette_color
    "layout":   "" if _NF else "⊞",   # nf-fa-columns
    "cloud":    "" if _NF else "◈",   # nf-fa-cloud
    "github":   "" if _NF else "◎",   # nf-oct-mark_github
    "vm":       "" if _NF else "⬡",   # nf-fa-server
    "build":    "" if _NF else "❖",   # nf-fa-cogs
    "pipeline": "" if _NF else "▸",   # nf-fa-rocket
    "device":   "" if _NF else "▣",   # nf-fa-mobile
    "shell":    "" if _NF else "❯",   # nf-fa-terminal
    "cpu":      "" if _NF else "⬢",   # nf-fa-microchip
    "cube":     "" if _NF else "◇",   # nf-fa-cube
    "done":     "" if _NF else "✔",   # nf-fa-check_circle
    "next":     "" if _NF else "▶",   # nf-fa-play_circle
    "pending":  "" if _NF else "○",   # nf-fa-circle_o
    "warn":     "" if _NF else "▲",   # nf-fa-warning
    "err":      "" if _NF else "✖",   # nf-fa-times_circle
    "live":     "" if _NF else "●",   # nf-fa-circle
    "tty":      "" if _NF else "❯",   # nf-fa-terminal
    "config":   "" if _NF else "⌘",   # nf-fa-cog
    "ssh":      "" if _NF else "⇄",   # nf-fa-link
    "stage":    "" if _NF else "◆",   # nf-oct-chevron_right
    "follow":   "" if _NF else "↓",   # nf-fa-arrow_down
    "pause":    "" if _NF else "‖",   # nf-fa-pause
}

CAT_META = {
    "VM":       {"icon": ICONS["vm"],       "color": C_BLUE},
    "BUILD":    {"icon": ICONS["build"],    "color": C_GREEN},
    "PIPELINE": {"icon": ICONS["pipeline"], "color": C_PURPLE},
    "BACKUP":   {"icon": ICONS["cloud"],    "color": C_AMBER},
    "DEVICE":   {"icon": ICONS["device"],   "color": C_TEAL},
    "GIT":      {"icon": ICONS["branch"],   "color": C_TEAL},
    "E2B":      {"icon": ICONS["cpu"],      "color": C_CORAL},
    "TEST":     {"icon": ICONS["warn"],     "color": C_AMBER},
}

E2B_PRESETS = [
    {"id": "light",    "label": "Light (4 vCPU · 4 GB · 12 GB disk)"},
    {"id": "balanced", "label": "Balanced (6 vCPU · 6 GB · 16 GB disk)"},
    {"id": "max",      "label": "Max (8 vCPU · 8 GB · 22 GB disk)"},
]

SPRINT_TABS = [
    {"id": "prep",   "num": "1", "label": "Prep & VM",      "mid": "Prep",   "short": "Prep", "icon": ICONS["vm"],       "color": C_BLUE,   "steps": ("push", "gh", "create", "setup", "restore")},
    {"id": "ship",   "num": "2", "label": "Ship Release",   "mid": "Ship",   "short": "Ship", "icon": ICONS["pipeline"], "color": C_PURPLE, "steps": ("pipeline",)},
    {"id": "test",   "num": "3", "label": "Test Build",     "mid": "Test",   "short": "Test", "icon": ICONS["warn"],     "color": C_AMBER,  "steps": ("test_pipeline",)},
    {"id": "build",  "num": "4", "label": "Manual Build",   "mid": "Build",  "short": "Bld",  "icon": ICONS["build"],    "color": C_GREEN,  "steps": ()},
    {"id": "device", "num": "5", "label": "Device & Flash", "mid": "Device", "short": "Dev",  "icon": ICONS["device"],   "color": C_TEAL,   "steps": ()},
]


THEMES = [
    {
        "name": "Command",
        "256": {
            C_CORAL: (117, -1), C_TEXT: (255, -1), C_SUB: (250, -1), C_MUTED: (243, -1), C_LINE: (238, -1),
            C_GREEN: (114, -1), C_BLUE: (110, -1), C_PURPLE: (146, -1), C_AMBER: (222, -1), C_TEAL: (109, -1),
            C_RED: (203, -1), C_SEL_BG: (255, 236), C_SEL_BAR: (117, 236), C_SEL_RED: (255, 52),
            C_BTN: (252, 236), C_BTN_ALT: (117, 236), C_LOG_SEL: (16, 117),
        },
    },
    {
        "name": "Claude",
        "256": {
            C_CORAL: (209, -1), C_TEXT: (255, -1), C_SUB: (250, -1), C_MUTED: (244, -1), C_LINE: (238, -1),
            C_GREEN: (114, -1), C_BLUE: (110, -1), C_PURPLE: (141, -1), C_AMBER: (221, -1), C_TEAL: (109, -1),
            C_RED: (203, -1), C_SEL_BG: (255, 236), C_SEL_BAR: (209, 236), C_SEL_RED: (255, 52),
            C_BTN: (252, 236), C_BTN_ALT: (209, 236), C_LOG_SEL: (16, 209),
        },
    },
    {
        "name": "Catppuccin",
        "256": {
            C_CORAL: (183, -1), C_TEXT: (255, -1), C_SUB: (189, -1), C_MUTED: (146, -1), C_LINE: (238, -1),
            C_GREEN: (151, -1), C_BLUE: (117, -1), C_PURPLE: (183, -1), C_AMBER: (223, -1), C_TEAL: (116, -1),
            C_RED: (211, -1), C_SEL_BG: (255, 236), C_SEL_BAR: (183, 236), C_SEL_RED: (255, 52),
            C_BTN: (189, 236), C_BTN_ALT: (183, 236), C_LOG_SEL: (16, 183),
        },
    },
    {
        "name": "Tokyo Night",
        "256": {
            C_CORAL: (75, -1), C_TEXT: (255, -1), C_SUB: (195, -1), C_MUTED: (103, -1), C_LINE: (237, -1),
            C_GREEN: (114, -1), C_BLUE: (75, -1), C_PURPLE: (141, -1), C_AMBER: (215, -1), C_TEAL: (80, -1),
            C_RED: (204, -1), C_SEL_BG: (255, 236), C_SEL_BAR: (75, 236), C_SEL_RED: (255, 52),
            C_BTN: (195, 236), C_BTN_ALT: (75, 236), C_LOG_SEL: (16, 75),
        },
    },
    {
        "name": "Gruvbox",
        "256": {
            C_CORAL: (214, -1), C_TEXT: (223, -1), C_SUB: (250, -1), C_MUTED: (144, -1), C_LINE: (238, -1),
            C_GREEN: (142, -1), C_BLUE: (109, -1), C_PURPLE: (175, -1), C_AMBER: (214, -1), C_TEAL: (108, -1),
            C_RED: (167, -1), C_SEL_BG: (223, 236), C_SEL_BAR: (214, 236), C_SEL_RED: (255, 52),
            C_BTN: (223, 236), C_BTN_ALT: (214, 236), C_LOG_SEL: (16, 214),
        },
    },
    {
        "name": "Mono Pro",
        "table": "sharp",
        "256": {
            C_CORAL: (255, -1), C_TEXT: (255, -1), C_SUB: (250, -1), C_MUTED: (242, -1), C_LINE: (237, -1),
            C_GREEN: (114, -1), C_BLUE: (252, -1), C_PURPLE: (248, -1), C_AMBER: (222, -1), C_TEAL: (250, -1),
            C_RED: (203, -1), C_SEL_BG: (255, 236), C_SEL_BAR: (255, 236), C_SEL_RED: (255, 52),
            C_BTN: (252, 236), C_BTN_ALT: (255, 238), C_LOG_SEL: (16, 255),
        },
    },
    {
        "name": "Nord",
        "table": "rounded",
        "256": {
            C_CORAL: (110, -1), C_TEXT: (255, -1), C_SUB: (195, -1), C_MUTED: (103, -1), C_LINE: (60, -1),
            C_GREEN: (150, -1), C_BLUE: (110, -1), C_PURPLE: (139, -1), C_AMBER: (222, -1), C_TEAL: (109, -1),
            C_RED: (167, -1), C_SEL_BG: (255, 237), C_SEL_BAR: (110, 237), C_SEL_RED: (255, 52),
            C_BTN: (195, 237), C_BTN_ALT: (110, 237), C_LOG_SEL: (16, 110),
        },
    },
    {
        "name": "Dracula",
        "table": "rounded",
        "256": {
            C_CORAL: (212, -1), C_TEXT: (255, -1), C_SUB: (253, -1), C_MUTED: (103, -1), C_LINE: (60, -1),
            C_GREEN: (84, -1), C_BLUE: (117, -1), C_PURPLE: (141, -1), C_AMBER: (228, -1), C_TEAL: (123, -1),
            C_RED: (203, -1), C_SEL_BG: (255, 237), C_SEL_BAR: (212, 237), C_SEL_RED: (255, 52),
            C_BTN: (253, 237), C_BTN_ALT: (141, 237), C_LOG_SEL: (16, 212),
        },
    },
    {
        "name": "Solarized",
        "table": "sharp",
        "256": {
            C_CORAL: (37, -1), C_TEXT: (254, -1), C_SUB: (248, -1), C_MUTED: (242, -1), C_LINE: (238, -1),
            C_GREEN: (106, -1), C_BLUE: (33, -1), C_PURPLE: (61, -1), C_AMBER: (136, -1), C_TEAL: (37, -1),
            C_RED: (160, -1), C_SEL_BG: (254, 236), C_SEL_BAR: (37, 236), C_SEL_RED: (255, 52),
            C_BTN: (248, 236), C_BTN_ALT: (37, 236), C_LOG_SEL: (16, 37),
        },
    },
    {
        "name": "Matrix",
        "table": "heavy",
        "256": {
            C_CORAL: (46, -1), C_TEXT: (157, -1), C_SUB: (114, -1), C_MUTED: (65, -1), C_LINE: (22, -1),
            C_GREEN: (46, -1), C_BLUE: (42, -1), C_PURPLE: (48, -1), C_AMBER: (190, -1), C_TEAL: (43, -1),
            C_RED: (196, -1), C_SEL_BG: (157, 22), C_SEL_BAR: (46, 22), C_SEL_RED: (255, 52),
            C_BTN: (114, 22), C_BTN_ALT: (46, 22), C_LOG_SEL: (16, 46),
        },
    },
    {
        "name": "Prism A11y",
        "table": "rounded",
        "256": {
            C_CORAL: (214, -1), C_TEXT: (231, -1), C_SUB: (253, -1), C_MUTED: (248, -1), C_LINE: (242, -1),
            C_GREEN: (49, -1), C_BLUE: (75, -1), C_PURPLE: (177, -1), C_AMBER: (220, -1), C_TEAL: (87, -1),
            C_RED: (203, -1), C_SEL_BG: (231, 24), C_SEL_BAR: (220, 24), C_SEL_RED: (231, 124),
            C_BTN: (231, 238), C_BTN_ALT: (16, 220), C_LOG_SEL: (16, 87),
        },
    },
]

SPINNER_FRAMES = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")
TABLE_BORDERS = {
    "rounded": ("╭", "┬", "╮", "│", "├", "┼", "┤", "╰", "┴", "╯", "─"),
    "sharp":   ("┌", "┬", "┐", "│", "├", "┼", "┤", "└", "┴", "┘", "─"),
    "heavy":   ("┏", "┳", "┓", "┃", "┣", "╋", "┫", "┗", "┻", "┛", "━"),
}
_RE_COMMIT_LINE = re.compile(
    r"(?i)(?:\[(?:COMMIT|MANIFEST)\]|│\s*★|^\s*★\s|"
    r"\bdoha-mainline HEAD:\s*[0-9a-f]{6,}|"
    r"\bdoha-mainline \([^)]*@\s*[0-9a-f]{6,}\)|"
    r"\brepo-manifests \([^)]*@\s*[0-9a-f]{6,}\)|"
    r"\bamogus_doha_custom_rom \([^)]*@\s*[0-9a-f]{6,}\)|"
    r"\bkernel/motorola/msm-4\.14 \([^)]*@\s*[0-9a-f]{6,}\))"
)
_RE_COMMIT_PAIR = re.compile(
    r"(?i)(?:\[(?:COMMIT|MANIFEST)\]\s*)?([A-Za-z0-9_./-]+)\s*\([^@)]*@\s*([0-9a-f]{6,12})\)"
)
_RE_DOHA_HEAD = re.compile(r"(?i)doha-mainline HEAD:\s*([0-9a-f]{6,12})")
_RE_NINJA_PCT = re.compile(r"\[\s*(\d{1,3})%\s+(\d+/\d+)(?:\s+[^\]]*)?\]")
_RE_RESTIC_PCT = re.compile(r"\[\s*(backup|restore)\s+(\d{1,3}(?:\.\d+)?)%\s*\]\s*(.*)", re.I)
_RE_STAGE     = re.compile(r">>>\s*\[(\d+/\d+)\]\s*(.+)")
_RE_GEN_PCT   = re.compile(r"(?:Fetching|Checking out|Receiving objects|Resolving deltas|Compressing|Transferred|files|MiB|GiB|ETA).*?(\d{1,3}(?:\.\d+)?)%", re.I)


def fmt_elapsed(sec: float) -> str:
    sec = max(0, int(sec))
    if sec < 60:
        return f"00:{sec:02d}"
    m, s_rem = divmod(sec, 60)
    if m < 60:
        return f"{m:02d}:{s_rem:02d}"
    h, m = divmod(m, 60)
    return f"{h}h{m:02d}m"


def build_table_rows(
    title: str,
    headers: list[str],
    rows: list[list[str]],
    max_w: int,
    style: str = "rounded",
) -> list[tuple[str, object]]:
    """Build aligned Unicode box-drawn table rows for the right guide pane."""
    tl, tm, tr, v, ml, mm, mr, bl, bm, br, h = TABLE_BORDERS.get(style, TABLE_BORDERS["rounded"])
    ncols = len(headers)
    if ncols == 0 or max_w < 16:
        return []
    # Compute natural column widths then fit within max_w
    widths = [disp_width(hd) for hd in headers]
    for r in rows:
        for i in range(min(ncols, len(r))):
            widths[i] = max(widths[i], disp_width(r[i]))
    overhead = 3 * ncols + 1  # borders + 1-space padding each side
    avail = max(ncols * 4, max_w - overhead)
    total = sum(widths)
    if total > avail:
        # Shrink widest columns proportionally while preserving at least 6 chars
        for _ in range(total - avail):
            widest = max(range(ncols), key=lambda i: widths[i])
            if widths[widest] <= 6:
                break
            widths[widest] -= 1
    elif total < avail and ncols >= 2:
        extra = avail - total
        if ncols >= 3:
            add_mid = extra * 2 // 5
            widths[-2] += add_mid
            widths[-1] += extra - add_mid
        else:
            widths[-1] += extra

    def hline(left: str, mid: str, right: str) -> str:
        return left + mid.join(h * (cw + 2) for cw in widths) + right

    out: list[tuple[str, object]] = []
    top = hline(tl, tm, tr)
    if title and len(top) > len(title) + 6:
        out.append(("__TTITLE__", (tl + h, f" {title} ", top[len(title) + 4:])))
    else:
        out.append((top, curses.color_pair(C_LINE)))
    out.append(("__TROW__", (headers, widths, v, True)))
    out.append((hline(ml, mm, mr), curses.color_pair(C_LINE)))
    for r in rows:
        out.append(("__TROW__", (r, widths, v, False)))
    out.append((hline(bl, bm, br), curses.color_pair(C_LINE)))
    return out
LAYOUTS = [
    {"id": "20/80",   "label": "20/80"},
    {"id": "30/70",   "label": "30/70"},
    {"id": "stacked", "label": "Stacked"},
    {"id": "zen",     "label": "Zen"},
]

PREFS_PATH = Path.home() / ".config" / "doha-tui.json"


STEP_ORDER = ("push", "gh", "create", "setup", "restore", "pipeline", "resume")
CORE_STEPS = ("push", "gh", "create", "setup", "restore", "pipeline")
STEP_LABELS = {
    "push": "1. Commit & Push",
    "gh": "2. GH Token Check",
    "create": "3. Create VM",
    "setup": "4. Setup VM",
    "restore": "5. Restore Drive",
    "pipeline": "6. Full Pipeline",
    "resume": "7. Resume Pipeline",
}


def load_prefs() -> tuple[int, int, set[str]]:
    try:
        data = json.loads(PREFS_PATH.read_text(encoding="utf-8"))
        t_name = data.get("theme", "")
        l_id = data.get("layout", "")
        t_idx = next((i for i, t in enumerate(THEMES) if t["name"] == t_name), 0)
        l_idx = next((i for i, l in enumerate(LAYOUTS) if l["id"] == l_id), 0)
        raw_steps = data.get("done_steps", [])
        done = {s for s in raw_steps if isinstance(s, str) and s in STEP_ORDER} if isinstance(raw_steps, list) else set()
        return t_idx, l_idx, done
    except Exception:
        return 0, 0, set()


def save_prefs(theme_idx: int, layout_idx: int, done_steps: set[str] | None = None) -> None:
    try:
        PREFS_PATH.parent.mkdir(parents=True, exist_ok=True)
        ordered_done = [s for s in STEP_ORDER if done_steps and s in done_steps]
        PREFS_PATH.write_text(
            json.dumps({
                "theme": THEMES[theme_idx]["name"],
                "layout": LAYOUTS[layout_idx]["id"],
                "done_steps": ordered_done,
            }),
            encoding="utf-8",
        )
    except Exception:
        pass


def init_theme(theme_idx: int = 0) -> None:
    try:
        curses.use_default_colors()
    except curses.error:
        pass
    if curses.COLORS >= 256:
        pal = THEMES[theme_idx % len(THEMES)]["256"]
        for pair_id, (fg, bg) in pal.items():
            curses.init_pair(pair_id, fg, bg)
    else:
        curses.init_pair(C_CORAL,   curses.COLOR_YELLOW,  -1)
        curses.init_pair(C_TEXT,    curses.COLOR_WHITE,   -1)
        curses.init_pair(C_SUB,     curses.COLOR_WHITE,   -1)
        curses.init_pair(C_MUTED,   curses.COLOR_WHITE,   -1)
        curses.init_pair(C_LINE,    curses.COLOR_WHITE,   -1)
        curses.init_pair(C_GREEN,   curses.COLOR_GREEN,   -1)
        curses.init_pair(C_BLUE,    curses.COLOR_CYAN,    -1)
        curses.init_pair(C_PURPLE,  curses.COLOR_MAGENTA, -1)
        curses.init_pair(C_AMBER,   curses.COLOR_YELLOW,  -1)
        curses.init_pair(C_TEAL,    curses.COLOR_CYAN,    -1)
        curses.init_pair(C_RED,     curses.COLOR_RED,     -1)
        curses.init_pair(C_SEL_BG,  curses.COLOR_WHITE,   -1)
        curses.init_pair(C_SEL_BAR, curses.COLOR_YELLOW,  -1)
        curses.init_pair(C_SEL_RED, curses.COLOR_WHITE,   curses.COLOR_RED)
        curses.init_pair(C_BTN,     curses.COLOR_BLACK,   curses.COLOR_CYAN)
        curses.init_pair(C_BTN_ALT, curses.COLOR_BLACK,   curses.COLOR_MAGENTA)
        curses.init_pair(C_LOG_SEL, curses.COLOR_BLACK,   curses.COLOR_CYAN)


@functools.lru_cache(maxsize=4096)
def disp_width(s: str) -> int:
    if s.isascii():
        return len(s)
    w = 0
    for ch in s:
        if unicodedata.combining(ch):
            continue
        w += 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
    return w


def truncate_w(s: str, max_w: int) -> str:
    if max_w <= 0:
        return ""
    if s.isascii():
        if len(s) <= max_w:
            return s
        return (s[: max_w - 1] + "…") if max_w >= 1 else ""
    if disp_width(s) <= max_w:
        return s
    out = []
    cur = 0
    limit = max(0, max_w - 1)
    for ch in s:
        cw = 0 if unicodedata.combining(ch) else (2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1)
        if cur + cw > limit:
            break
        out.append(ch)
        cur += cw
    return "".join(out) + ("…" if max_w >= 1 else "")


def _fast_wrap(raw: str, width: int) -> list[str]:
    if not raw:
        return [""]
    if width <= 1:
        return [raw]
    if raw.isascii():
        n = len(raw)
        if n <= width:
            return [raw]
        out: list[str] = []
        i = 0
        lookback = min(16, width // 4)
        while i < n:
            end = i + width
            if end >= n:
                out.append(raw[i:])
                break
            sp = raw.rfind(" ", end - lookback, end + 1)
            if sp > i:
                out.append(raw[i:sp])
                i = sp + 1
            else:
                out.append(raw[i:end])
                i = end
        return out or [""]
    if disp_width(raw) <= width:
        return [raw]
    return textwrap.wrap(raw, width=width, replace_whitespace=False, drop_whitespace=False) or [""]


def pad_w(s: str, target_w: int) -> str:
    t = truncate_w(s, target_w)
    return t + (" " * max(0, target_w - disp_width(t)))


def safe_put(win, y: int, x: int, text: str, max_w: int, attr: int = 0) -> int:
    if max_w <= 0 or y < 0 or x < 0:
        return 0
    clipped = truncate_w(text, max_w)
    try:
        win.addstr(y, x, clipped, attr)
    except curses.error:
        pass
    return disp_width(clipped)


def set_drag_tracking(enabled: bool) -> None:
    """Toggle xterm button-event tracking (?1002h) for live drag selection."""
    try:
        sys.stdout.write("\x1b[?1002h" if enabled else "\x1b[?1002l")
        sys.stdout.flush()
    except Exception:
        pass


def git_branch() -> str:
    try:
        head_p = ROOT / ".git" / "HEAD"
        if head_p.is_file():
            raw = head_p.read_text(encoding="utf-8", errors="ignore").strip()
            if raw.startswith("ref: refs/heads/"):
                return raw[len("ref: refs/heads/"):] or "detached"
            if raw:
                return raw[:8]
    except Exception:
        pass
    try:
        out = subprocess.check_output(
            ["git", "-C", str(ROOT), "rev-parse", "--abbrev-ref", "HEAD"],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=2,
        ).strip()
        return out or "detached"
    except Exception:
        return "unknown"


def _tail_utf8(text: str, max_bytes: int) -> tuple[str, bool]:
    """Keep the most recent lines fitting within max_bytes (UTF-8); return (text, truncated)."""
    raw = text.encode("utf-8", errors="replace")
    if len(raw) <= max_bytes:
        return text, False
    sliced = raw[-max_bytes:].decode("utf-8", errors="ignore")
    nl = sliced.find("\n")
    if 0 <= nl < len(sliced) - 1:
        sliced = sliced[nl + 1:]
    return sliced, True


def _save_last_copied_log(text: str) -> str:
    """Persist the full un-truncated log to logs/last-copied.log; return relative path or ''."""
    try:
        out_dir = ROOT / "logs"
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "last-copied.log").write_text(text, encoding="utf-8", errors="replace")
        return "logs/last-copied.log"
    except OSError:
        return ""


def copy_to_clipboard(text: str) -> tuple[str, bool, bool]:
    """Copy text cleanly to clipboard without overflowing Termux/OSC 52.

    Returns (method, truncated, needs_redraw).
    """
    clean = "\n".join(_sanitize_log_line(ln) for ln in text.splitlines())
    if IS_TERMUX:
        cmds = (
            (["termux-clipboard-set"], "termux", CLIP_TERMUX_MAX_BYTES, 6),
            (["wl-copy"], "wl-copy", 0, 4),
            (["xclip", "-selection", "clipboard"], "xclip", 0, 4),
            (["xsel", "--clipboard", "--input"], "xsel", 0, 4),
        )
    else:
        cmds = (
            (["wl-copy"], "wl-copy", 0, 4),
            (["xclip", "-selection", "clipboard"], "xclip", 0, 4),
            (["xsel", "--clipboard", "--input"], "xsel", 0, 4),
            (["termux-clipboard-set"], "termux", CLIP_TERMUX_MAX_BYTES, 6),
        )
    for cmd, label, limit, timeout_s in cmds:
        if shutil.which(cmd[0]):
            payload, truncated = _tail_utf8(clean, limit) if limit > 0 else (clean, False)
            try:
                p = subprocess.run(
                    cmd,
                    input=payload,
                    text=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=timeout_s,
                )
                if p.returncode == 0:
                    return label, truncated, False
            except Exception:
                pass
    try:
        osc_limit = CLIP_OSC52_TERMUX_BYTES if IS_TERMUX else CLIP_OSC52_MAX_BYTES
        payload, truncated = _tail_utf8(clean, osc_limit)
        b64 = base64.b64encode(payload.encode("utf-8")).decode("ascii")
        seq = f"\x1b]52;c;{b64}\x07"
        if os.environ.get("TMUX"):
            seq = f"\x1bPtmux;\x1b{seq}\x1b\\"
        try:
            os.write(sys.stdout.fileno(), seq.encode("ascii"))
        except Exception:
            sys.stdout.write(seq)
            sys.stdout.flush()
        return "osc52", truncated, True
    except Exception:
        return "", False, False


def validate_command(argv: list) -> str | None:
    """Preflight-check local script or binary before running; return error message or None."""
    if not argv:
        return "Empty command."
    exe = argv[0]
    local_p = ROOT / exe
    if "/" in exe and not exe.startswith("/"):
        if not local_p.exists():
            return f"Script not found: {exe} (expected at {local_p})"
        if not os.access(local_p, os.X_OK):
            try:
                local_p.chmod(local_p.stat().st_mode | 0o111)
            except OSError as exc:
                return f"Script not executable: {exe} ({exc}). Run: chmod +x {exe}"
    elif exe.startswith("/"):
        abs_p = Path(exe)
        if not abs_p.exists():
            return f"Executable not found: {exe}"
        if not os.access(abs_p, os.X_OK):
            return f"Executable not runnable (missing +x): {exe}"
    elif shutil.which(exe) is None:
        return f"Required command not found in PATH: {exe}"
    return None


class LogStreamer:
    """Streams command stdout/stderr into a thread-safe buffer with an O(1) incremental wrap cache."""

    def __init__(self, max_lines: int = 8000) -> None:
        self._lock = threading.Lock()
        self._max_lines = max_lines
        self.lines: collections.deque[str] = collections.deque(maxlen=max_lines)
        self.active = False
        self.running = False
        self.stopped = False
        self.title = ""
        self.active_action = ""
        self.cmd_str = ""
        self.rc: int | None = None
        self.follow = True
        self.scroll_back = 0
        self.copy_notice = ""
        self.raw_mode = False     # True = print full raw log as-is (no tinting/filtering)
        self.is_build_log = False # Enables [ Clean / Full Raw ] quick toggle button
        self.started_at: float = 0.0
        self.last_output_at: float = 0.0
        self.ended_at: float = 0.0
        self.progress_pct: float | None = None
        self.progress_label: str = ""
        self.stage_label: str = ""
        self.source_badges: dict[str, str] = {}
        self.err_count: int = 0
        self.warn_count: int = 0
        self._proc: subprocess.Popen | None = None
        self._thread: threading.Thread | None = None
        self._stop_event: threading.Event | None = None
        # Incremental wrap-cache state (protected by _lock)
        self._gen = 0
        self._seq = 0
        self._evicted = 0
        self._ver = 0
        self._v_w = 0
        self._v_gen = -1
        self._v_seq = 0
        self._v_evicted = 0
        self._v_lines: list[str] = []
        self._v_head = 0
        self._v_counts: collections.deque[int] = collections.deque()
        self._last_max_sb = 0
        self._queued_input: dict | None = None
        self._queued_picker: dict | None = None
        self._queued_confirm: dict | None = None

    def queue_input(self, prompt: dict) -> None:
        with self._lock:
            self._queued_input = prompt
            self._ver += 1

    def pop_input(self) -> dict | None:
        with self._lock:
            p = self._queued_input
            self._queued_input = None
            return p

    def queue_picker(self, picker: dict) -> None:
        with self._lock:
            self._queued_picker = picker
            self._ver += 1

    def pop_picker(self) -> dict | None:
        with self._lock:
            p = self._queued_picker
            self._queued_picker = None
            return p

    def queue_confirm(self, confirm: dict) -> None:
        with self._lock:
            self._queued_confirm = confirm
            self._ver += 1

    def pop_confirm(self) -> dict | None:
        with self._lock:
            p = self._queued_confirm
            self._queued_confirm = None
            return p

    def notify_ui(self) -> None:
        with self._lock:
            self._ver += 1

    def source_badge_text(self) -> str:
        with self._lock:
            if not self.source_badges:
                return ""
            return " · ".join(f"{k}@{v}" for k, v in list(self.source_badges.items())[:3])

    def _parse_progress_locked(self, line: str) -> None:
        m_cp = _RE_COMMIT_PAIR.search(line)
        if m_cp:
            repo_k = m_cp.group(1).strip()
            short_map = {
                "amogus_doha_custom_rom": "rom",
                "repo-manifests": "manifest",
                "kernel/motorola/msm-4.14": "kernel-4.14",
            }
            self.source_badges[short_map.get(repo_k, repo_k)] = m_cp.group(2)
        else:
            m_dh = _RE_DOHA_HEAD.search(line)
            if m_dh:
                self.source_badges["doha-mainline"] = m_dh.group(1)
        m_ninja = _RE_NINJA_PCT.search(line)
        if m_ninja:
            self.progress_pct = min(100.0, float(m_ninja.group(1)))
            self.progress_label = m_ninja.group(2)
            return
        m_restic = _RE_RESTIC_PCT.search(line)
        if m_restic:
            self.progress_pct = min(100.0, float(m_restic.group(2)))
            self.stage_label = f"Drive {m_restic.group(1).capitalize()}"
            self.progress_label = m_restic.group(3).strip()[:44]
            return
        m_stage = _RE_STAGE.search(line)
        if m_stage:
            self.stage_label = f"Stage {m_stage.group(1)}: {m_stage.group(2).strip()[:36]}"
            self.progress_pct = None
            self.progress_label = ""
            return
        m_pct = _RE_GEN_PCT.search(line)
        if m_pct:
            self.progress_pct = min(100.0, float(m_pct.group(1)))
            self.progress_label = ""

    def _count_severity_locked(self, line: str) -> None:
        if not line or line.startswith("─── "):
            return
        low = line.lower()
        if (
            "error:" in low or "fatal:" in low or "failed" in low
            or "traceback" in low or line.startswith("│ ✖") or line.startswith("✖ ")
        ):
            self.err_count += 1
        elif "warn:" in low or "warning:" in low or line.startswith("│ ▲") or line.startswith("▲ "):
            self.warn_count += 1

    def _append_locked(self, line: str, bump_ver: bool = True) -> None:
        if len(self.lines) == self._max_lines:
            self._evicted += 1
        self.lines.append(line)
        self.last_output_at = time.monotonic()
        self._parse_progress_locked(line)
        self._count_severity_locked(line)
        self._seq += 1
        if bump_ver:
            self._ver += 1

    def _replace_last_locked(self, line: str, bump_ver: bool = True) -> None:
        """Update the last line in-place in O(1) for carriage-return (\r) progress streams."""
        if not self.lines:
            self._append_locked(line, bump_ver=bump_ver)
            return
        self.lines[-1] = line
        self.last_output_at = time.monotonic()
        self._parse_progress_locked(line)
        # O(1) tail-only wrap cache update instead of re-wrapping all 8,000 lines
        if self._v_gen == self._gen and self._v_w > 0 and self._v_counts and self._v_seq == self._seq:
            last_cnt = self._v_counts.pop()
            if last_cnt > 0:
                del self._v_lines[-last_cnt:]
            chunks = _fast_wrap(line, self._v_w)
            self._v_lines.extend(chunks)
            self._v_counts.append(len(chunks))
        else:
            self._v_gen = -1
        if bump_ver:
            self._ver += 1

    def counts(self) -> tuple[int, int]:
        with self._lock:
            return self.err_count, self.warn_count

    def show_error(self, title: str, message: str) -> None:
        """Display a non-fatal error cleanly inside the right log pane."""
        self.stop()
        now = time.monotonic()
        with self._lock:
            self.lines.clear()
            self._gen += 1
            self._seq = 0
            self._evicted = 0
            self._reset_cache_locked()
            self.active = True
            self.running = False
            self.stopped = False
            self.active_action = ""
            self.title = title
            self.cmd_str = "(internal error)"
            self.rc = 1
            self.follow = True
            self.scroll_back = 0
            self.copy_notice = ""
            self.raw_mode = False
            self.is_build_log = False
            self.started_at = now
            self.last_output_at = now
            self.ended_at = now
            self.progress_pct = None
            self.progress_label = ""
            self.stage_label = ""
            self.source_badges = {}
            self.err_count = 0
            self.warn_count = 0
            for ln in str(message).splitlines() or ["Unknown error"]:
                self._append_locked(f"ERROR: {ln}")
            self._append_locked("")
            self._append_locked(f"─── ✖ FAILED: {title} ───")
            self._ver += 1

    def progress_info(self) -> tuple[float, float, float, float | None, str, str]:
        with self._lock:
            return (
                self.started_at,
                self.last_output_at,
                self.ended_at,
                self.progress_pct,
                self.progress_label,
                self.stage_label,
            )

    def _reset_cache_locked(self) -> None:
        self._v_w = 0
        self._v_gen = -1
        self._v_seq = 0
        self._v_evicted = 0
        self._v_lines = []
        self._v_head = 0
        self._v_counts.clear()
        self._last_max_sb = 0

    def version_token(self) -> int:
        with self._lock:
            return self._ver

    def start(
        self,
        title: str,
        argv: list,
        extra_env: dict | None = None,
        raw_mode: bool = False,
        is_build_log: bool = False,
        on_success=None,
        on_failure=None,
    ) -> None:
        self.stop()
        stop_ev = threading.Event()
        with self._lock:
            self.lines.clear()
            self._gen += 1
            my_gen = self._gen
            self._stop_event = stop_ev
            self._seq = 0
            self._evicted = 0
            self._reset_cache_locked()
            self.active = True
            self.running = True
            self.stopped = False
            self.title = title
            self.cmd_str = fmt_cmd(argv, extra_env)
            self.rc = None
            self.follow = True
            self.scroll_back = 0
            self.copy_notice = ""
            self.raw_mode = raw_mode
            self.is_build_log = is_build_log
            self.started_at = time.monotonic()
            self.last_output_at = 0.0
            self.ended_at = 0.0
            self.progress_pct = None
            self.progress_label = ""
            self.stage_label = ""
            self.source_badges = {}
            self.err_count = 0
            self.warn_count = 0
            self._ver += 1

        def _fail_early(err_msg: str, code: int) -> None:
            with self._lock:
                if self._gen != my_gen:
                    return
                self._append_locked(f"ERROR: {err_msg}")
                self.running = False
                self.rc = code
                self.ended_at = time.monotonic()
                self.active_action = ""
                self._append_locked("")
                self._append_locked(f"─── ✖ FAILED: {title} exited with code {code} ───")
                self._ver += 1
            if on_failure is not None:
                try:
                    on_failure()
                except Exception as cb_exc:
                    with self._lock:
                        if self._gen == my_gen:
                            self._append_locked(f"ERROR: Failure handler raised: {cb_exc}")
                            self._ver += 1

        err = validate_command(argv)
        if err:
            _fail_early(err, 127)
            return

        env = os.environ.copy()
        env.setdefault("PYTHONUNBUFFERED", "1")
        if extra_env:
            env.update({k: str(v) for k, v in extra_env.items()})

        try:
            proc = subprocess.Popen(
                argv,
                cwd=str(ROOT),
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                start_new_session=True,
                text=True,
                bufsize=1,
                errors="replace",
            )
            with self._lock:
                if self._gen != my_gen:
                    try:
                        os.killpg(proc.pid, signal.SIGTERM)
                    except Exception:
                        pass
                    return
                self._proc = proc
        except Exception as exc:
            _fail_early(f"Failed to launch command: {exc}", 1)
            return

        def _reader(p: subprocess.Popen, gen: int, ev: threading.Event) -> None:
            cr_pending = False
            eat_leading_nl = False
            remote_exit_rc: int | None = None
            _re_build_exit = re.compile(r"---\s*build\.sh exited\s+(\d+)\s*---")
            try:
                assert p.stdout is not None
                fd = p.stdout.fileno()
                buf = ""
                post_exit_deadline: float | None = None
                while True:
                    # Short 50ms poll detects child exit 4x faster even when a
                    # persistent ssh ControlMaster grandchild inherits the pipe.
                    rlist, _, _ = select.select([fd], [], [], 0.05)
                    if rlist:
                        chunks = []
                        total_bytes = 0
                        eof = False
                        while total_bytes < 262144:
                            data = os.read(fd, 65536)
                            if not data:
                                eof = True
                                break
                            chunks.append(data)
                            total_bytes += len(data)
                            if not select.select([fd], [], [], 0.0)[0]:
                                break
                        if chunks:
                            dec = b"".join(chunks).decode("utf-8", errors="replace")
                            if eat_leading_nl:
                                eat_leading_nl = False
                                if dec.startswith("\n"):
                                    dec = dec[1:]
                                    cr_pending = False
                            buf += dec
                            batch: list[tuple[bool, str]] = []
                            # Handle both \n and standalone \r progress updates (restic/rclone/repo/curl)
                            while True:
                                nl_i = buf.find("\n")
                                cr_i = buf.find("\r")
                                if nl_i == -1 and cr_i == -1:
                                    break
                                if cr_i != -1 and (nl_i == -1 or cr_i < nl_i):
                                    if cr_i + 1 < len(buf) and buf[cr_i + 1] == "\n":
                                        raw = buf[:cr_i]
                                        buf = buf[cr_i + 2:]
                                        is_cr_only = False
                                    else:
                                        if cr_i == len(buf) - 1:
                                            eat_leading_nl = True
                                        raw = buf[:cr_i]
                                        buf = buf[cr_i + 1:]
                                        is_cr_only = True
                                else:
                                    raw = buf[:nl_i]
                                    buf = buf[nl_i + 1:]
                                    is_cr_only = False
                                clean = _sanitize_log_line(raw)
                                if cr_pending:
                                    if clean:
                                        batch.append((True, clean))
                                    cr_pending = is_cr_only
                                elif is_cr_only:
                                    if clean:
                                        batch.append((False, clean))
                                        cr_pending = True
                                else:
                                    batch.append((False, clean))
                            if batch:
                                with self._lock:
                                    if self._gen != gen:
                                        return
                                    for is_rep, clean in batch:
                                        if is_rep:
                                            self._replace_last_locked(clean, bump_ver=False)
                                        else:
                                            self._append_locked(clean, bump_ver=False)
                                        if self.is_build_log or "Logs" in self.title:
                                            m_ex = _re_build_exit.search(clean)
                                            if m_ex:
                                                remote_exit_rc = int(m_ex.group(1))
                                            elif "Pipeline and build tmux sessions are NOT running" in clean:
                                                remote_exit_rc = 1
                                    self._ver += 1
                                if remote_exit_rc is not None:
                                    try:
                                        os.killpg(p.pid, signal.SIGTERM)
                                    except Exception:
                                        pass
                                    break
                        if eof:
                            break
                    else:
                        if ev.is_set():
                            break
                        if p.poll() is not None:
                            if post_exit_deadline is None:
                                post_exit_deadline = time.monotonic() + 0.25
                            elif time.monotonic() >= post_exit_deadline:
                                break
                if buf:
                    clean = _sanitize_log_line(buf.rstrip("\r\n"))
                    if clean:
                        with self._lock:
                            if self._gen == gen:
                                if cr_pending:
                                    self._replace_last_locked(clean)
                                else:
                                    self._append_locked(clean)
            except Exception as exc:
                if not ev.is_set():
                    with self._lock:
                        if self._gen == gen:
                            self._append_locked(f"ERROR: Stream interrupted ({exc})")
            finally:
                try:
                    if p.stdout is not None:
                        p.stdout.close()
                except Exception:
                    pass
                try:
                    rc = p.wait(timeout=2)
                except Exception:
                    rc = -1
                if remote_exit_rc is not None:
                    rc = remote_exit_rc
                    was_stopped = False
                else:
                    was_stopped = ev.is_set()
                should_cb_ok = False
                should_cb_fail = False
                with self._lock:
                    if self._gen == gen:
                        if self._proc is p:
                            self._proc = None
                        self.rc = rc
                        self.running = False
                        self.stopped = was_stopped
                        self.ended_at = time.monotonic()
                        self.active_action = ""
                        if rc == 0 and not was_stopped and self.progress_pct is not None:
                            self.progress_pct = 100.0
                        elif was_stopped or rc != 0:
                            self.progress_pct = None
                            self.progress_label = ""
                        _dur = max(0.0, self.ended_at - self.started_at) if self.started_at else 0.0
                        self._append_locked("")
                        if was_stopped:
                            self._append_locked(f"─── ■ STOPPED: {self.title} cancelled after {fmt_elapsed(_dur)} ───")
                        elif rc == 0:
                            self._append_locked(f"─── ✔ DONE: {self.title} completed (exit 0) in {fmt_elapsed(_dur)} ───")
                            should_cb_ok = on_success is not None
                        else:
                            self._append_locked(f"─── ✖ FAILED: {self.title} exited with code {rc} after {fmt_elapsed(_dur)} ───")
                            should_cb_fail = on_failure is not None
                        self._ver += 1

                # Invoke callbacks AFTER finalizing this generation so chained streamer.start()
                # (e.g. Full Pipeline -> Pipeline Logs) starts a fresh generation cleanly.
                if should_cb_ok and on_success is not None:
                    try:
                        on_success()
                    except Exception as cb_exc:
                        with self._lock:
                            if self._gen == gen:
                                self._append_locked(f"ERROR: Post-success callback failed: {cb_exc}")
                                self._ver += 1
                elif should_cb_fail and on_failure is not None:
                    try:
                        on_failure()
                    except Exception as cb_exc:
                        with self._lock:
                            if self._gen == gen:
                                self._append_locked(f"ERROR: Post-failure callback failed: {cb_exc}")
                                self._ver += 1

        t = threading.Thread(target=_reader, args=(proc, my_gen, stop_ev), daemon=True)
        self._thread = t
        t.start()

    def stop(self) -> None:
        with self._lock:
            p = self._proc
            self._proc = None
            ev = self._stop_event
            if ev is not None:
                ev.set()
            if p is not None and p.poll() is None:
                self.stopped = True
                self._ver += 1
        if p is not None and p.poll() is None:
            try:
                os.killpg(p.pid, signal.SIGTERM)
                p.wait(timeout=1.5)
            except Exception:
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                    p.wait(timeout=1.0)
                except Exception:
                    try:
                        p.kill()
                    except Exception:
                        pass
        with self._lock:
            self.running = False
            self.active_action = ""
            if self.started_at and not self.ended_at:
                self.ended_at = time.monotonic()
            self._ver += 1

    def close(self) -> None:
        self.stop()
        with self._lock:
            self.active = False
            self.active_action = ""
            self._ver += 1

    def _sync_wrap_cache_locked(self, text_w: int) -> None:
        if self._v_w != text_w or self._v_gen != self._gen:
            v_lines: list[str] = []
            v_counts: collections.deque[int] = collections.deque()
            for raw in self.lines:
                chunks = _fast_wrap(raw, text_w)
                v_lines.extend(chunks)
                v_counts.append(len(chunks))
            self._v_lines = v_lines
            self._v_head = 0
            self._v_counts = v_counts
            self._v_w = text_w
            self._v_gen = self._gen
            self._v_seq = self._seq
            self._v_evicted = self._evicted
            return

        # Incremental update: pop evicted visual lines, wrap only newly arrived raw lines
        evict_delta = self._evicted - self._v_evicted
        if evict_delta > 0:
            if evict_delta >= len(self._v_counts):
                self._v_lines = []
                self._v_head = 0
                self._v_counts.clear()
            else:
                drop = 0
                for _ in range(evict_delta):
                    drop += self._v_counts.popleft()
                self._v_head += drop
            self._v_evicted = self._evicted

        new_delta = self._seq - self._v_seq
        if new_delta > 0:
            n_buf = len(self.lines)
            take = min(new_delta, n_buf)
            start = n_buf - take
            for idx in range(start, n_buf):
                chunks = _fast_wrap(self.lines[idx], text_w)
                self._v_lines.extend(chunks)
                self._v_counts.append(len(chunks))
            self._v_seq = self._seq

        if self._v_head > 4096:
            self._v_lines = self._v_lines[self._v_head:]
            self._v_head = 0

    def get_view(self, text_w: int, log_h: int) -> tuple:
        """Return O(log_h) visible slice + metadata without re-wrapping unchanged lines."""
        with self._lock:
            n_raw = len(self.lines)
            if n_raw == 0:
                self._last_max_sb = 0
                return (
                    [], 0, 0, 0,
                    self.running, self.stopped, self.rc, self.title, self.cmd_str,
                    self.follow, 0, self.copy_notice, self.raw_mode, self.is_build_log,
                )
            self._sync_wrap_cache_locked(text_w)
            total_v = len(self._v_lines) - self._v_head
            max_sb = max(0, total_v - log_h)
            self._last_max_sb = max_sb
            eff_sb = 0 if self.follow else min(self.scroll_back, max_sb)
            if not self.follow:
                self.scroll_back = eff_sb
            end_idx = max(0, total_v - eff_sb)
            start_idx = max(0, end_idx - log_h)
            base = self._v_head
            slice_lines = self._v_lines[base + start_idx : base + end_idx]
            return (
                slice_lines, n_raw, total_v, max_sb,
                self.running, self.stopped, self.rc, self.title, self.cmd_str,
                self.follow, eff_sb, self.copy_notice, self.raw_mode, self.is_build_log,
            )

    def snapshot(self) -> tuple:
        with self._lock:
            return (
                list(self.lines),
                self.running,
                self.stopped,
                self.rc,
                self.title,
                self.cmd_str,
                self.follow,
                self.scroll_back,
                self.copy_notice,
                self.raw_mode,
                self.is_build_log,
            )

    def scroll(self, delta: int) -> None:
        with self._lock:
            cap = max(self._last_max_sb, max(0, len(self._v_lines) - self._v_head - 1), max(0, len(self.lines) - 1))
            if delta > 0:
                self.follow = False
                self.scroll_back = min(cap, self.scroll_back + delta)
            else:
                self.scroll_back = max(0, self.scroll_back + delta)
                if self.scroll_back == 0:
                    self.follow = True
            self._ver += 1

    def scroll_to_top(self) -> None:
        with self._lock:
            self.follow = False
            cap = max(self._last_max_sb, max(0, len(self._v_lines) - self._v_head - 1), max(0, len(self.lines) - 1))
            self.scroll_back = cap
            self._ver += 1

    def scroll_to_bottom(self) -> None:
        with self._lock:
            self.follow = True
            self.scroll_back = 0
            self._ver += 1

    def toggle_follow(self) -> None:
        with self._lock:
            self.follow = not self.follow
            if self.follow:
                self.scroll_back = 0
            self._ver += 1

    def copy_all(self) -> bool:
        with self._lock:
            text = "\n".join(self.lines)
            n = len(self.lines)
        if not text:
            with self._lock:
                self.copy_notice = "nothing to copy"
                self._ver += 1
            return False
        via, truncated, needs_redraw = copy_to_clipboard(text)
        saved = _save_last_copied_log(text) if (truncated or not via) else ""
        if via and truncated:
            osc_lim = CLIP_OSC52_TERMUX_BYTES if IS_TERMUX else CLIP_OSC52_MAX_BYTES
            cap_kb = max(1, (osc_lim if via == "osc52" else CLIP_TERMUX_MAX_BYTES) // 1024)
            suffix = f" · full → {saved}" if saved else ""
            notice = f"✓ copied tail {cap_kb} KiB ({via}){suffix}"
        elif via:
            notice = f"✓ copied all {n} lines ({via})"
        elif saved:
            notice = f"clipboard unavailable · saved → {saved}"
        else:
            notice = "clipboard unavailable"
        with self._lock:
            self.copy_notice = notice
            self._ver += 1
        return needs_redraw

    def copy_selection(self, text: str) -> bool:
        if not text:
            return False
        via, truncated, needs_redraw = copy_to_clipboard(text)
        n = text.count("\n") + 1
        label = f"{len(text)} chars" if n == 1 else f"{n} lines"
        if via and truncated:
            notice = f"✓ copied tail ({via})"
        elif via:
            notice = f"✓ copied {label} ({via})"
        else:
            notice = "clipboard unavailable"
        with self._lock:
            self.copy_notice = notice
            self._ver += 1
        return needs_redraw



class SSHMasterManager:
    """Maintains one persistent SSH ControlMaster for the entire TUI session."""

    def __init__(self, st: "State", streamer: LogStreamer) -> None:
        self._st = st
        self._streamer = streamer
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._lock = threading.Lock()
        self._warming = False
        # Share one persistent master across every tools/cloud.sh child process
        # and close it cleanly when the user exits the TUI.
        os.environ.setdefault("DOHA_SSH_PERSIST", "yes")
        os.environ.setdefault("DOHA_SSH_CLOSE_ON_EXIT", "1")
        self._thread = threading.Thread(target=self._loop, name="doha-ssh-mux", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if os.environ.get("DOHA_SSH_CLOSE_ON_EXIT", "0") == "1":
            try:
                subprocess.run(
                    ["tools/cloud.sh", "ssh-close"],
                    cwd=str(ROOT),
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    stdin=subprocess.DEVNULL,
                    timeout=3,
                )
            except Exception:
                pass

    def reconnect_async(self) -> None:
        self._set_state("connecting", self._st.ssh_host)
        self._wake.set()

    def _set_state(self, state: str, host: str = "") -> None:
        changed = (self._st.ssh_state != state) or (host and self._st.ssh_host != host)
        self._st.ssh_state = state
        if host:
            self._st.ssh_host = host
        if changed:
            self._streamer.notify_ui()

    def _check_local(self) -> tuple[bool, str]:
        try:
            p = subprocess.run(
                ["tools/cloud.sh", "ssh-status"],
                cwd=str(ROOT),
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
                text=True,
                timeout=3,
            )
            if p.returncode == 0 and p.stdout.startswith("CONNECTED"):
                parts = p.stdout.strip().split()
                return True, (parts[1] if len(parts) > 1 else "vm")
        except Exception:
            pass
        return False, ""

    def _warm_once(self) -> None:
        with self._lock:
            if self._warming:
                return
            self._warming = True
        try:
            ok, host = self._check_local()
            if ok:
                self._set_state("connected", host)
                return
            self._set_state("connecting", self._st.ssh_host)
            p = subprocess.run(
                ["tools/cloud.sh", "ssh-warm"],
                cwd=str(ROOT),
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
                text=True,
                timeout=25,
            )
            if p.returncode == 0 and p.stdout.startswith("CONNECTED"):
                parts = p.stdout.strip().split()
                self._set_state("connected", parts[1] if len(parts) > 1 else "vm")
            else:
                self._set_state("offline", self._st.ssh_host)
        except Exception:
            self._set_state("offline", self._st.ssh_host)
        finally:
            with self._lock:
                self._warming = False

    def _loop(self) -> None:
        self._warm_once()
        while not self._stop.is_set():
            woke = self._wake.wait(timeout=30.0)
            self._wake.clear()
            if self._stop.is_set():
                break
            if woke:
                self._warm_once()
            else:
                ok, host = self._check_local()
                if ok:
                    self._set_state("connected", host)
                else:
                    # Keep one persistent SSH master alive for the entire TUI session
                    self._warm_once()


class State:
    def __init__(self) -> None:
        self.profile_idx = 0
        self.sync_jobs = "8"
        self.skip_sync = False
        self.branch = git_branch()
        self.tag = "auto"  # resolved on VM from build completion date unless overridden
        self.no_release = False
        self.no_ota = False
        self.no_delete = True  # opt-in auto-delete only (toggle [d] in pipeline launch menu)
        self.with_vanilla = False
        self.nvme_fallback = False
        self.auto_restore = True
        self.backup_mode = "full"  # full | minimal | off
        self.query = ""
        self.filtering = False
        self.theme_idx, self.layout_idx, self.done_steps = load_prefs()
        self.tab_idx = self._default_tab_idx()
        self.e2b_preset_idx = 1          # 0=light, 1=balanced, 2=max
        self.e2b_mode = "test-boot"      # test-boot | android
        self.e2b_fresh = False           # False = auto-resume paused sandbox
        self.e2b_rebuild_tmpl = False    # False = auto-build template only if missing/stale
        self.rclone_state = "checking"   # ok | unconfigured | missing | checking
        self.gh_state = "checking"       # ok | missing | checking
        self.e2b_state = "checking"      # ok | missing | checking
        self.ssh_state = "connecting"    # connected | connecting | offline
        self.ssh_host = ""
        self.refresh_health()

    def _default_tab_idx(self) -> int:
        nxt = self.next_step()
        if nxt is None:
            return 4
        for idx, t in enumerate(SPRINT_TABS):
            if nxt in t["steps"]:
                return idx
        return 0

    def refresh_health(self) -> None:
        """Fast local-only check (<5 ms) for rclone/gdrive config & GitHub token."""
        if shutil.which("rclone") is None:
            self.rclone_state = "missing"
        else:
            rc_conf = Path(os.environ.get("RCLONE_CONF", str(Path.home() / ".config/rclone/rclone.conf")))
            try:
                raw = rc_conf.read_text(encoding="utf-8", errors="ignore") if rc_conf.is_file() else ""
                self.rclone_state = "ok" if ("[gdrive]" in raw or "[" in raw) else "unconfigured"
            except OSError:
                self.rclone_state = "unconfigured"
        gh_tok = Path(os.environ.get("TOKEN_FILE", str(Path.home() / ".config/crdroid-gh-token")))
        self.gh_state = "ok" if (os.environ.get("GH_TOKEN") or (gh_tok.is_file() and gh_tok.stat().st_size > 0)) else "missing"
        e2b_key = Path(os.environ.get("E2B_KEY_FILE", str(Path.home() / ".config/e2b-api-key")))
        self.e2b_state = "ok" if (os.environ.get("E2B_API_KEY") or (e2b_key.is_file() and e2b_key.stat().st_size > 0)) else "missing"

    def menu_sig(self) -> tuple:
        return (
            self.profile_idx, self.sync_jobs, self.skip_sync, self.branch,
            self.tag, self.no_release, self.no_ota, self.no_delete,
            self.with_vanilla, self.nvme_fallback, self.auto_restore, self.backup_mode, self.e2b_preset_idx, self.e2b_mode, self.e2b_fresh, self.e2b_rebuild_tmpl, self.query, self.tab_idx, frozenset(self.done_steps),
        )

    def mark_done(self, step_id: str) -> None:
        if step_id in STEP_ORDER and step_id not in self.done_steps:
            self.done_steps.add(step_id)
            save_prefs(self.theme_idx, self.layout_idx, self.done_steps)

    def toggle_step(self, step_id: str) -> None:
        if step_id not in STEP_ORDER:
            return
        if step_id in self.done_steps:
            self.done_steps.remove(step_id)
        else:
            self.done_steps.add(step_id)
        save_prefs(self.theme_idx, self.layout_idx, self.done_steps)

    def reset_steps(self) -> None:
        self.done_steps.clear()
        save_prefs(self.theme_idx, self.layout_idx, self.done_steps)

    def next_step(self) -> str | None:
        ship_done = ("pipeline" in self.done_steps) or ("resume" in self.done_steps)
        for s in CORE_STEPS:
            if s == "pipeline" and ship_done:
                continue
            if s not in self.done_steps:
                return s
        return None

    def core_done_count(self) -> int:
        ship_done = ("pipeline" in self.done_steps) or ("resume" in self.done_steps)
        return sum(1 for s in CORE_STEPS if (s in self.done_steps) or (s == "pipeline" and ship_done))

    @property
    def theme_name(self) -> str:
        return THEMES[self.theme_idx]["name"]

    @property
    def layout_id(self) -> str:
        return LAYOUTS[self.layout_idx]["id"]

    @property
    def layout_label(self) -> str:
        return LAYOUTS[self.layout_idx]["label"]

    @property
    def profile(self) -> dict:
        return PROFILES[self.profile_idx]

    def build_env(self) -> dict:
        env = dict(self.profile["env"])
        env["SYNC_JOBS"] = self.sync_jobs
        if self.tag and self.tag != "auto":
            env["TAG"] = self.tag
        if self.branch and self.branch != "unknown":
            env["BRANCH"] = self.branch
            env["OTA_BRANCH"] = "ota"
        if self.skip_sync:
            env["SKIP_SYNC"] = "1"
        if self.branch == "mainline":
            env["MAINLINE"] = "1"
            for k in ("MODEM_IMG", "BT_IMG", "PRIVATE_CAMERA_REGS_DIR", "SELINUX", "SELINUX_NO_RETURN", "CMDLINE_EXTRA"):
                v = os.environ.get(k, "").strip()
                if v:
                    env[k] = v
            img_dir = ROOT / "img"
            if "MODEM_IMG" not in env:
                for cand in ("modem_b.img", "modem_a.img", "modem.img", "NON-HLOS.bin", "NON-HLOS.bin.zst"):
                    p = img_dir / cand
                    if p.is_file():
                        env["MODEM_IMG"] = str(p)
                        break
            if "BT_IMG" not in env:
                for cand in ("bluetooth_b.img", "bluetooth_a.img", "bluetooth.img", "BTFM.bin", "BTFM.bin.zst"):
                    p = img_dir / cand
                    if p.is_file():
                        env["BT_IMG"] = str(p)
                        break
            if "PRIVATE_CAMERA_REGS_DIR" not in env:
                for cdir in (img_dir, ROOT / "private-camera-regs", Path.home() / "Documents" / "Moto_doha" / "private-camera-regs"):
                    if cdir.is_dir() and any((cdir / h).is_file() for h in ("s5k2x5-regs.h", "s5kgm1-regs.h")):
                        env["PRIVATE_CAMERA_REGS_DIR"] = str(cdir)
                        break
        return env

    def pipeline_env(self) -> dict:
        env = {
            "SYNC_JOBS": self.sync_jobs,
        }
        if self.tag and self.tag != "auto":
            env["TAG"] = self.tag
        if self.branch and self.branch != "unknown":
            env["BRANCH"] = self.branch
            env["OTA_BRANCH"] = "ota"
        if self.skip_sync:
            env["SKIP_SYNC"] = "1"
        if self.no_delete:
            env["NO_DELETE"] = "1"
        else:
            env["AUTO_DELETE"] = "1"
            env["NO_DELETE"] = "0"
        if self.with_vanilla:
            env["WITH_VANILLA"] = "1"
        if not self.auto_restore:
            env["AUTO_RESTORE"] = "0"
        if self.backup_mode == "off":
            env["BACKUP"] = "0"
        elif self.backup_mode == "minimal":
            env["FULL_TREE"] = "0"
        env.update(self.vm_env())
        return env

    def test_pipeline_env(self, skip_sync: bool | None = None) -> dict:
        env = self.pipeline_env()
        env["TEST_BUILD"] = "1"
        env["PRERELEASE"] = "1"
        env["NO_OTA"] = "1"
        if skip_sync is not None:
            if skip_sync:
                env["SKIP_SYNC"] = "1"
            else:
                env.pop("SKIP_SYNC", None)
        return env

    def vm_env(self) -> dict:
        if self.nvme_fallback:
            return {
                "SPOT": "0",
                "MACHINE": "n2-custom-12-65536",
                "DISK_MODE": "local",
                "SSD_COUNT": "2",
            }
        return {
            "SPOT": "0",
            "MACHINE": "n2-custom-10-49152",
            "DISK_MODE": "local",
            "SSD_COUNT": "1",
        }

    def finish_env(self) -> dict:
        env = self.build_env()
        if self.no_release:
            env["NO_RELEASE"] = "1"
        if self.no_ota:
            env["NO_OTA"] = "1"
        if self.no_delete:
            env["NO_DELETE"] = "1"
        else:
            env["AUTO_DELETE"] = "1"
            env["NO_DELETE"] = "0"
        return env


def fmt_cmd(argv: list, extra_env: dict | None = None) -> str:
    parts = []
    if extra_env:
        for k, v in extra_env.items():
            parts.append(f"{k}={shlex.quote(str(v))}")
    parts.extend(shlex.quote(a) for a in argv)
    return " ".join(parts)


def run_cmd(
    argv: list,
    extra_env: dict | None = None,
    confirm: str | None = None,
    pause: bool = True,
    on_success=None,
) -> bool:
    cmd_str = fmt_cmd(argv, extra_env)
    print(f"\n\033[38;5;209m❯\033[0m \033[38;5;255;1m{cmd_str}\033[0m")
    print(f"\033[38;5;244m{'─' * min(72, max(28, len(cmd_str) + 2))}\033[0m\n")

    err = validate_command(argv)
    if err:
        print(f"\033[38;5;203;1m✕ Error:\033[0m {err}")
        if pause:
            try:
                input("\n\033[38;5;250mPress Enter to return…\033[0m")
            except (KeyboardInterrupt, EOFError):
                pass
        return False

    if confirm:
        try:
            ans = input(f"\033[38;5;203;1m▲ {confirm}\033[0m \033[38;5;250m[y/N]\033[0m ").strip().lower()
        except (KeyboardInterrupt, EOFError):
            ans = ""
        if ans not in ("y", "yes"):
            print("\033[38;5;250mCancelled.\033[0m")
            try:
                input("\n\033[38;5;250mPress Enter to return…\033[0m")
            except (KeyboardInterrupt, EOFError):
                pass
            return False

    env = os.environ.copy()
    if extra_env:
        env.update({k: str(v) for k, v in extra_env.items()})
    ok = False
    try:
        rc = subprocess.call(argv, cwd=str(ROOT), env=env)
        if rc == 0:
            ok = True
            if on_success is not None:
                try:
                    on_success()
                except Exception:
                    pass
            print("\n\033[38;5;114;1m✓ Completed (exit 0)\033[0m")
        else:
            print(f"\n\033[38;5;203;1m✕ Exited with code {rc}\033[0m")
    except KeyboardInterrupt:
        print("\n\033[38;5;221m■ Interrupted by user.\033[0m")
    except Exception as exc:
        print(f"\n\033[38;5;203;1m✕ Error:\033[0m {exc}")

    if pause:
        try:
            input("\n\033[38;5;250mPress Enter to return…\033[0m")
        except (KeyboardInterrupt, EOFError):
            pass
    return ok

def prompt_ota(st: State) -> None:
    try:
        tag = input(f"\n\033[38;5;209m❯\033[0m Release tag \033[38;5;250m[{st.tag}]\033[0m: ").strip() or st.tag
        repo = (
            input("\033[38;5;209m❯\033[0m GitHub repo \033[38;5;250m[ishwar-chandra/amogus_doha_custom_rom]\033[0m: ").strip()
            or "ishwar-chandra/amogus_doha_custom_rom"
        )
        dry = input("\033[38;5;209m❯\033[0m Dry run first? \033[38;5;250m[Y/n]\033[0m: ").strip().lower()
    except (KeyboardInterrupt, EOFError):
        return
    argv = ["tools/cloud.sh", "ota", tag, repo]
    if dry in ("", "y", "yes"):
        argv.append("--dry-run")
    run_cmd(argv, extra_env=st.build_env())


def prompt_promote(st: State) -> None:
    try:
        tag = input(f"\n\033[38;5;209m❯\033[0m Tag to promote (ota/test → ota/debloat) \033[38;5;250m[{st.tag}]\033[0m: ").strip() or st.tag
        dry = input("\033[38;5;209m❯\033[0m Dry run first? \033[38;5;250m[Y/n]\033[0m: ").strip().lower()
    except (KeyboardInterrupt, EOFError):
        return
    argv = ["tools/cloud.sh", "promote", tag]
    if dry in ("", "y", "yes"):
        argv.append("--dry-run")
    run_cmd(argv)


def prompt_bugreport() -> None:
    try:
        path = input("\n\033[38;5;209m❯\033[0m Bugreport path (.zip or .txt): ").strip()
    except (KeyboardInterrupt, EOFError):
        return
    if not path:
        print("\033[38;5;250mCancelled.\033[0m")
        try:
            input("\n\033[38;5;250mPress Enter to return…\033[0m")
        except (KeyboardInterrupt, EOFError):
            pass
        return
    expanded = os.path.expanduser(path)
    if not os.path.exists(expanded):
        print(f"\033[38;5;203;1m✕ File not found:\033[0m {expanded}")
        try:
            input("\n\033[38;5;250mPress Enter to return…\033[0m")
        except (KeyboardInterrupt, EOFError):
            pass
        return
    try:
        area = input("\033[38;5;209m❯\033[0m Area filter \033[38;5;250m(blank=all, or panics/crashes/selinux/binder-hal/memory-lmkd/storage/telephony/connectivity/audio-video/drm/thermal-power/permissions/diagnostics)\033[0m: ").strip()
    except (KeyboardInterrupt, EOFError):
        return
    argv = ["python3", "tools/studio.py", "--bugreport"]
    if area:
        argv.extend(["--area", area])
    argv.append(expanded)
    run_cmd(argv)


def quick_commit(st: State) -> None:
    print("\n\033[38;5;250mgit status -s\033[0m")
    try:
        subprocess.call(["git", "-C", str(ROOT), "status", "-s"])
        msg = input("\n\033[38;5;209m❯\033[0m Commit message \033[38;5;250m(blank to cancel)\033[0m: ").strip()
    except (KeyboardInterrupt, EOFError):
        msg = ""
    if not msg:
        print("\033[38;5;250mCancelled.\033[0m")
        try:
            input("\n\033[38;5;250mPress Enter to return…\033[0m")
        except (KeyboardInterrupt, EOFError):
            pass
        return
    run_cmd(
        ["bash", "-c", f"git add -A && git commit -m {shlex.quote(msg)} && git push"],
        on_success=lambda: st.mark_done("push"),
    )
    st.branch = git_branch()


def build_menu(st: State, streamer: LogStreamer) -> list:
    b_env = st.build_env()
    v_env = st.vm_env()
    p_env = st.pipeline_env()
    r_env = {**p_env, "RESUME": "1"}

    def _run_commit(msg: str) -> None:
        m = msg.strip()
        if not m:
            return
        def _done():
            st.mark_done("push")
            st.branch = git_branch()
        streamer.start(
            "Commit & Push",
            ["bash", "-c", f"python3 tools/studio.py --check-patches && git add -A && git commit -m {shlex.quote(m)} && git push"],
            on_success=_done,
        )

    def _run_ota(raw: str) -> None:
        parts = raw.strip().split()
        if not parts:
            return
        tag = parts[0]
        dry = "--dry-run" in parts
        repo_arg = next((x for x in parts[1:] if x != "--dry-run"), "ishwar-chandra/amogus_doha_custom_rom")
        argv = ["tools/cloud.sh", "ota", tag, repo_arg]
        if dry:
            argv.append("--dry-run")
        streamer.start(f"Update OTA ({tag})", argv, extra_env=b_env)

    def _run_bugreport(raw: str) -> None:
        try:
            parts = shlex.split(raw.strip()) if raw.strip() else []
        except ValueError as exc:
            streamer.show_error("Scan Bugreport", f"Invalid input quoting: {exc}")
            return
        if not parts:
            return
        path = os.path.expanduser(parts[0])
        if not os.path.exists(path):
            streamer.show_error("Scan Bugreport", f"Bugreport file not found: {path}")
            return
        argv = ["python3", "tools/studio.py", "--bugreport"]
        if len(parts) > 1:
            argv.extend(["--area", parts[1]])
        argv.append(path)
        streamer.start("Scan Bugreport", argv)

    def _save_and_recheck_gh_token(raw_val: str) -> None:
        tok = raw_val.strip()
        if not tok:
            return
        tok_path = Path(os.environ.get("TOKEN_FILE", str(Path.home() / ".config" / "crdroid-gh-token")))
        try:
            tok_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            tok_path.write_text(tok, encoding="utf-8")
            os.chmod(tok_path, 0o600)
        except OSError as exc:
            streamer.show_error("Save GitHub PAT", f"Failed to write {tok_path}: {exc}")
            return
        st.refresh_health()
        _run_gh_check()

    def _run_gh_check() -> None:
        def _ask_new_token() -> None:
            st.refresh_health()
            streamer.queue_input({
                "label": "New GitHub PAT (saved 0600)",
                "value": "",
                "secret": True,
                "on_submit": _save_and_recheck_gh_token,
                "focus_right": True,
            })

        streamer.start(
            "GH Token Check",
            ["tools/cloud.sh", "gh-check"],
            on_success=lambda: (st.mark_done("gh"), st.refresh_health()),
            on_failure=_ask_new_token,
        )

    def _open_gh_release_picker(for_flash: bool = False) -> None:
        if for_flash and IS_TERMUX:
            streamer.start(
                "Flash ROM (Desktop Only)",
                [sys.executable, "tools/studio.py", "--gh-fetch", "--flash"],
            )
            return

        picker = {
            "title": "Flash ROM — Select GitHub Release" if for_flash else "Fetch Releases (GitHub)",
            "subtitle": "↑↓ select · ⏎ choose · esc cancel",
            "loading": True,
            "loading_msg": "Fetching all GitHub Releases…",
            "items": [],
            "sel": 0,
            "scroll": 0,
            "error": "",
            "on_select": lambda _it: None,
        }

        def _launch(tag: str, variant: str, prerelease: bool = False) -> None:
            argv = [sys.executable, "tools/studio.py", "--gh-fetch", "--tag", tag, "--variant", variant]
            if for_flash:
                argv.extend(["--flash", "--yes"])
                local_dir = ROOT / "gcp-out" / tag
                has_local = local_dir.is_dir() and bool(list(local_dir.glob("*.zip"))) and bool(list(local_dir.glob("*.sha256sum")))
                src_note = " (local copy, no download)" if has_local else ""
                risk_note = " [⚠ EXPERIMENTAL PRE-RELEASE — flash at your own risk!]" if prerelease else ""
                streamer.queue_confirm({
                    "prompt": f"Flash {tag} ({variant}){src_note}{risk_note} to connected Moto G8 Plus via fastboot/ADB?",
                    "fn": lambda: streamer.start(f"Flash {tag} ({variant})", argv),
                })
            else:
                streamer.start(f"Fetch {tag} ({variant})", argv)

        def _on_pick_release(item: dict) -> None:
            rel = item["value"]
            tag = rel["tag"]
            is_pre = bool(rel.get("prerelease")) or tag.endswith("-test")
            variants = rel.get("variants") or []
            if len(variants) > 1:
                v_items = [
                    {"label": v.capitalize(), "meta": f"Download {v} zip + boot/dtbo/vbmeta", "badge": "recommended" if i == 0 else "", "badge_tone": "green", "value": v}
                    for i, v in enumerate(variants)
                ]
                if not for_flash:
                    v_items.append({"label": "All variants", "meta": "Download every asset in this release", "badge": rel.get("size_str", ""), "badge_tone": "muted", "value": "all"})
                streamer.queue_picker({
                    "title": f"Select Variant — {tag}",
                    "subtitle": "↑↓ select · ⏎ choose · esc cancel",
                    "loading": False,
                    "items": v_items,
                    "sel": 0,
                    "scroll": 0,
                    "error": "",
                    "on_select": lambda vi: _launch(tag, vi["value"], prerelease=is_pre),
                })
            else:
                _launch(tag, variants[0] if variants else "all", prerelease=is_pre)

        picker["on_select"] = _on_pick_release
        streamer.queue_picker(picker)

        def _load() -> None:
            try:
                p = subprocess.run(
                    [sys.executable, "tools/studio.py", "--gh-fetch", "--list", "--json"],
                    cwd=str(ROOT), stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=45,
                )
                if p.returncode != 0:
                    picker["error"] = (p.stderr or p.stdout or "Failed to query GitHub Releases").strip()[:240]
                else:
                    rels = json.loads(p.stdout)
                    items = []
                    for i, r in enumerate(rels):
                        vstr = "/".join(r.get("variants") or []) or f"{r.get('assets_count', 0)} files"
                        is_pre = bool(r.get("prerelease")) or str(r.get("tag", "")).endswith("-test")
                        if is_pre:
                            badge = "[LOCAL · PRE]" if r.get("local") else "⚠ PRE-RELEASE"
                            btone = "amber"
                        elif r.get("local"):
                            badge = "[LOCAL]"
                            btone = "green"
                        elif i == 0:
                            badge = "★ latest"
                            btone = "purple"
                        else:
                            badge = "remote"
                            btone = "muted"
                        items.append({
                            "label": r["tag"],
                            "meta": f"{r['date']} · {vstr} · {r['size_str']}",
                            "badge": badge,
                            "badge_tone": btone,
                            "value": r,
                        })
                    if any(r.get("offline") for r in rels):
                        picker["subtitle"] = "Offline mode (local builds) · ↑↓ select · ⏎ choose · esc cancel"
                    if not items:
                        picker["error"] = "No GitHub releases or local builds found."
                    else:
                        picker["items"] = items
            except Exception as exc:
                picker["error"] = str(exc)[:240]
            finally:
                picker["loading"] = False
                streamer.notify_ui()

        threading.Thread(target=_load, daemon=True).start()

    def _open_stock_fw_picker() -> None:
        ch_picker = {
            "title": "Stock Firmware (Lolinet) — Carrier / Country",
            "subtitle": "↑↓ select · ⏎ choose · esc cancel",
            "loading": True,
            "loading_msg": "Detecting connected Moto G8 Plus & fetching Lolinet channels…",
            "items": [],
            "sel": 0,
            "scroll": 0,
            "error": "",
            "on_select": lambda _it: None,
        }

        def _on_pick_build(ch: str, build_item: dict) -> None:
            b = build_item["value"]
            zname = b["zip"]
            if IS_TERMUX:
                streamer.start(
                    f"Download Stock ({ch})",
                    [sys.executable, "tools/studio.py", "--stock-fw", "--channel", ch, "--zip", zname, "--download-only"],
                )
                return
            mode_items = [
                {
                    "label": "Full Fresh Flash (Stock via flashfile.xml)",
                    "meta": "Downloads zip, verifies MD5, wipes data & flashes stock (keeps bootloader unlocked)",
                    "badge": "WIPE+FLASH",
                    "badge_tone": "red",
                    "value": "flash",
                },
                {
                    "label": "Download Stock Zip Only",
                    "meta": f"Saves to ./stock-firmware/{ch}/ without touching phone",
                    "badge": "SAFE",
                    "badge_tone": "green",
                    "value": "download",
                },
            ]

            def _on_pick_mode(mi: dict) -> None:
                if mi["value"] == "download":
                    streamer.start(
                        f"Download Stock ({ch})",
                        [sys.executable, "tools/studio.py", "--stock-fw", "--channel", ch, "--zip", zname, "--download-only"],
                    )
                else:
                    streamer.queue_confirm({
                        "prompt": f"WIPE USERDATA & flash stock {b['build_id']} ({ch})? Bootloader stays unlocked.",
                        "fn": lambda: streamer.start(
                            f"Flash Stock ({ch})",
                            [sys.executable, "tools/studio.py", "--stock-fw", "--channel", ch, "--zip", zname, "--yes", "--no-chain"],
                        ),
                    })

            streamer.queue_picker({
                "title": f"Stock Action — {ch} · {b['build_id']}",
                "subtitle": "↑↓ select · ⏎ choose · esc cancel",
                "loading": False,
                "items": mode_items,
                "sel": 0,
                "scroll": 0,
                "error": "",
                "on_select": _on_pick_mode,
            })

        def _on_pick_channel(ch_item: dict) -> None:
            ch = ch_item["value"]["id"]
            b_picker = {
                "title": f"Stock Builds — {ch} ({ch_item['value']['region']})",
                "subtitle": "↑↓ select · ⏎ choose · esc cancel",
                "loading": True,
                "loading_msg": f"Listing official Lolinet builds for {ch}…",
                "items": [],
                "sel": 0,
                "scroll": 0,
                "error": "",
                "on_select": lambda bi: _on_pick_build(ch, bi),
            }
            streamer.queue_picker(b_picker)

            def _load_builds() -> None:
                try:
                    p = subprocess.run(
                        [sys.executable, "tools/studio.py", "--stock-fw", "--channel", ch, "--list-json"],
                        cwd=str(ROOT), capture_output=True, text=True, timeout=30,
                    )
                    if p.returncode != 0:
                        b_picker["error"] = (p.stderr or p.stdout or "Failed to list builds").strip()[:240]
                    else:
                        data = json.loads(p.stdout)
                        b_items = [
                            {
                                "label": f"{b['android']} · {b['build_id']}",
                                "meta": b["zip"],
                                "badge": "[LOCAL]" if b.get("local") else ("★ latest" if b.get("latest") else "remote"),
                                "badge_tone": "green" if b.get("local") else ("purple" if b.get("latest") else "muted"),
                                "value": b,
                            }
                            for b in data.get("builds", [])
                        ]
                        if not b_items:
                            b_picker["error"] = f"No stock builds found for channel '{ch}'."
                        else:
                            b_picker["items"] = b_items
                except Exception as exc:
                    b_picker["error"] = str(exc)[:240]
                finally:
                    b_picker["loading"] = False
                    streamer.notify_ui()

            threading.Thread(target=_load_builds, daemon=True).start()

        ch_picker["on_select"] = _on_pick_channel
        streamer.queue_picker(ch_picker)

        def _load_channels() -> None:
            try:
                p = subprocess.run(
                    [sys.executable, "tools/studio.py", "--stock-fw", "--detect-json"],
                    cwd=str(ROOT), capture_output=True, text=True, timeout=30,
                )
                if p.returncode != 0:
                    ch_picker["error"] = (p.stderr or p.stdout or "Failed to contact Lolinet").strip()[:240]
                else:
                    data = json.loads(p.stdout)
                    det = data.get("detected_channel", "")
                    dev = data.get("device") or {}
                    if det:
                        ch_picker["title"] = f"Stock Firmware — Detected {det} ({dev.get('mode', '').upper()})"
                    elif IS_TERMUX:
                        ch_picker["title"] = "Stock Firmware (Termux Download-Only) — Pick Channel"
                    else:
                        ch_picker["title"] = "Stock Firmware — No Device Detected (Pick Channel)"
                    ch_picker["items"] = [
                        {
                            "label": c["id"],
                            "meta": c["region"],
                            "badge": "★ DETECTED" if c.get("detected") else "",
                            "badge_tone": "green" if c.get("detected") else "muted",
                            "value": c,
                        }
                        for c in data.get("channels", [])
                    ]
            except Exception as exc:
                ch_picker["error"] = str(exc)[:240]
            finally:
                ch_picker["loading"] = False
                streamer.notify_ui()

        threading.Thread(target=_load_channels, daemon=True).start()

    def _e2b_build_argv() -> list[str]:
        preset_id = E2B_PRESETS[st.e2b_preset_idx]["id"]
        argv = [
            sys.executable, "tools/e2b_kernel.py", "build",
            "--bg", "--preset", preset_id, "--mode", st.e2b_mode,
        ]
        if st.e2b_fresh:
            argv.append("--fresh")
        if st.e2b_rebuild_tmpl:
            argv.append("--rebuild-template")
        return argv

    def _launch_e2b_build() -> None:
        st.refresh_health()
        if st.e2b_state != "ok":
            def _save_key_and_go(raw_val: str) -> None:
                key = raw_val.strip()
                if not key:
                    return
                key_path = Path(os.environ.get("E2B_KEY_FILE", str(Path.home() / ".config" / "e2b-api-key")))
                try:
                    key_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                    key_path.write_text(key, encoding="utf-8")
                    os.chmod(key_path, 0o600)
                except OSError as exc:
                    streamer.show_error("Save E2B API Key", f"Failed to write {key_path}: {exc}")
                    return
                st.refresh_health()
                _launch_e2b_build()

            streamer.queue_input({
                "label": "E2B API Key (saved 0600, then launches build)",
                "value": "",
                "secret": True,
                "on_submit": _save_key_and_go,
                "focus_right": True,
            })
            return

        preset_id = E2B_PRESETS[st.e2b_preset_idx]["id"]
        streamer.start(
            f"Launch Mainline E2B ({preset_id} · {st.e2b_mode})",
            _e2b_build_argv(),
            on_success=lambda: streamer.start(
                f"Mainline E2B Logs ({preset_id} · {st.e2b_mode})",
                [sys.executable, "tools/e2b_kernel.py", "logs"],
                raw_mode=True,
                is_build_log=False,
            ),
        )

    def _stop_or_cleanup_e2b() -> None:
        out_dir = ROOT / "out-mainline"
        pid_file = out_dir / "e2b.pid"
        if pid_file.is_file():
            streamer.start("Stop Mainline E2B (Pause Sandbox)", [sys.executable, "tools/e2b_kernel.py", "stop"])
        else:
            streamer.start("Delete Paused E2B Sandbox", [sys.executable, "tools/e2b_kernel.py", "kill-paused"])

    tp_env = st.test_pipeline_env()
    tp_quick_env = st.test_pipeline_env(skip_sync=True)
    pre_rel_env = {"TEST_BUILD": "1", "PRERELEASE": "1", **({"TAG": st.tag} if st.tag != "auto" else {})}
    val_env = {**({"TAG": st.tag} if st.tag != "auto" else {}), **({"WITH_VANILLA": "1"} if st.with_vanilla else {})}

    def _hdr(tab: str, cat: str, label: str) -> dict:
        return {"type": "HEADER", "tab": tab, "cat": cat, "label": label}

    def _act(
        cat: str,
        label: str,
        desc: str,
        tip: str,
        cmd: str,
        fn,
        *,
        step: str = "",
        danger: bool = False,
        inline: bool = True,
        confirm: str = "",
        warn: str = "",
        warn_level: str = "",
        modal: str = "",
        test_mode: bool = False,
        inp: dict | None = None,
    ) -> dict:
        item = {
            "type": "ACTION",
            "cat": cat,
            "label": label,
            "desc": desc,
            "tip": tip,
            "cmd": cmd,
            "danger": danger,
            "inline": inline,
            "fn": fn,
        }
        if step:
            item["step"] = step
        if confirm:
            item["confirm"] = confirm
        if warn:
            item["warn"] = warn
        if warn_level:
            item["warn_level"] = warn_level
        if modal:
            item["modal"] = modal
        if test_mode:
            item["test_mode"] = True
        if inp is not None:
            item["input"] = inp
        return item

    def _desktop_fn(title: str, argv: list[str], termux_msg: str):
        if IS_TERMUX:
            return lambda: streamer.start(
                f"{title} (Desktop Only)",
                [sys.executable, "-c", f"print({termux_msg!r}); raise SystemExit(2)"],
            )
        return lambda: streamer.start(title, argv)

    def _open_drive_tools_picker() -> None:
        def _on_pick(it: dict) -> None:
            val = it["value"]
            if val == "backup-status":
                streamer.start("Drive Backup Status", ["tools/cloud.sh", "backup-status"])
            elif val == "rclone-status":
                st.refresh_health()
                streamer.start("Rclone & Drive Status", ["tools/cloud.sh", "rclone-status"])
            elif val == "backup-auth":
                run_cmd(["tools/cloud.sh", "backup-auth"])
                st.refresh_health()
            elif val == "backup-reset":
                streamer.queue_confirm({
                    "prompt": "Purge the entire Drive restic repo and generate a new passphrase?",
                    "fn": lambda: streamer.start("Reset Drive Repo", ["tools/cloud.sh", "backup-reset"]),
                })

        streamer.queue_picker({
            "title": "Drive & Rclone Utilities",
            "subtitle": "↑↓ select · ⏎ run · esc cancel",
            "loading": False,
            "items": [
                {"label": "Backup Status (VM)", "meta": "Active tmux jobs, restic snapshots (--no-lock), NVMe usage", "badge": "vm", "badge_tone": "green", "value": "backup-status"},
                {"label": "Rclone & Drive Status", "meta": "Local rclone/restic auth, gdrive: free space, latest snapshot", "badge": "local", "badge_tone": "teal", "value": "rclone-status"},
                {"label": "Setup Rclone (Drive Auth)", "meta": "Interactive OAuth setup for ~/.config/rclone/rclone.conf", "badge": "setup", "badge_tone": "purple", "value": "backup-auth"},
                {"label": "Reset Drive Repo", "meta": "Purge restic repo on Drive & create a fresh passphrase", "badge": "danger", "badge_tone": "amber", "value": "backup-reset"},
            ],
            "sel": 0,
            "scroll": 0,
            "error": "",
            "on_select": _on_pick,
        })

    def _start_pipeline(title: str, env_fn, step_name: str = "pipeline") -> None:
        streamer.start(
            title,
            ["tools/cloud.sh", "pipeline"],
            extra_env=env_fn(),
            on_success=lambda: (
                st.mark_done(step_name),
                streamer.start("Pipeline Logs", ["tools/cloud.sh", "pipeline-logs"]),
            ),
        )

    full = [
        # ── SPRINT 1 · PREP & VM (Git, Auth, VM Lifecycle, Drive Cache) ──
        _hdr("prep", "VM", "SPRINT 1 · PREP, VM & DRIVE"),
        _act(
            "GIT", "1. Commit & Push",
            "Stages all changes (git add -A), commits with your message, and pushes directly from inside the TUI.",
            "Run first whenever you updated scripts or patches so the GCP VM pulls your latest commits.",
            "git add -A && git commit -m '<message>' && git push",
            lambda: None,
            step="push",
            inp={"label": "Commit message", "default": "", "on_submit": _run_commit},
        ),
        _act(
            "VM", "2. GH Token Check",
            "Checks ~/.config/crdroid-gh-token permissions against GitHub. Prompts to save a new PAT (0600) if missing/expired.",
            "Run before shipping or publishing a test pre-release. Streams inline.",
            fmt_cmd(["tools/cloud.sh", "gh-check"]),
            _run_gh_check,
            step="gh",
        ),
        _act(
            "VM", "3. Create VM",
            "Provisions an on-demand GCP VM (default n2-custom-10-49152 + 1x 375 GB NVMe; press [u] for 12c/64G + 2x NVMe).",
            "Run once at the start of a session, then run 4. Setup VM. Streams inline.",
            fmt_cmd(["tools/cloud.sh", "create"], v_env),
            lambda: streamer.start(
                "Create GCP VM (2x NVMe)" if st.nvme_fallback else "Create GCP VM (1x NVMe)",
                ["tools/cloud.sh", "create"],
                extra_env=v_env or None,
                on_success=lambda: st.mark_done("create"),
            ),
            step="create",
        ),
        _act(
            "VM", "4. Setup VM",
            "Installs Android build packages, formats/mounts NVMe SSDs + swap, clones your repo branch, and saves VM metadata.",
            "Run right after 3. Create VM. Safe to re-run if interrupted.",
            fmt_cmd(["tools/cloud.sh", "setup"]),
            lambda: streamer.start("Setup GCP VM", ["tools/cloud.sh", "setup"], on_success=lambda: st.mark_done("setup")),
            step="setup",
        ),
        _act(
            "BACKUP", "5. Restore Drive",
            "Auto-recovers ~/.restic-pass from Drive if missing, restores src/ + pruned out/ + ccache in tmux 'restore', and streams live % progress.",
            "Run right after 4. Setup VM. Safe to close TUI — restore keeps running on the VM.",
            fmt_cmd(["env", "WATCH=1", "tools/cloud.sh", "restore"]),
            lambda: streamer.start("Restore from Drive", ["env", "WATCH=1", "tools/cloud.sh", "restore"], on_success=lambda: st.mark_done("restore")),
            step="restore",
        ),
        _act(
            "BACKUP", "Backup to Drive",
            "Creates a deduplicated incremental restic snapshot of src/ + pruned out/ + ccache in tmux 'backup' and streams live % progress.",
            "Incremental after first backup. Safe to close TUI/PC — keeps running in tmux.",
            fmt_cmd(["env", "WATCH=1", "tools/cloud.sh", "backup"]),
            lambda: streamer.start("Backup to Drive", ["env", "WATCH=1", "tools/cloud.sh", "backup"]),
        ),
        _act(
            "BACKUP", "Watch Backup/Restore",
            "Re-attaches to an active VM backup or restore job and streams live percentage, bytes, files, and ETA.",
            "Works even if you closed the TUI mid-transfer.",
            fmt_cmd(["tools/cloud.sh", "backup-watch"]),
            lambda: streamer.start("Watch Drive Transfer", ["tools/cloud.sh", "backup-watch"]),
        ),
        _act(
            "BACKUP", "Drive Tools…",
            "Opens a compact picker for Backup Status, Rclone & Drive Status, Setup Rclone (Drive Auth), and Reset Drive Repo.",
            "Keeps occasional Drive maintenance utilities out of the main menu.",
            "tools/cloud.sh backup-status | rclone-status | backup-auth | backup-reset",
            _open_drive_tools_picker,
        ),
        _act(
            "VM", "SSH into VM",
            "Opens an interactive SSH terminal on the GCP build VM.",
            "Switches to terminal until you exit SSH.",
            fmt_cmd(["tools/cloud.sh", "ssh"]),
            lambda: run_cmd(["tools/cloud.sh", "ssh"], pause=False),
            inline=False,
        ),
        _act(
            "VM", "Pause VM (Keep NVMe)",
            "Stops the GCP VM with --discard-local-ssd=false ($0/hr compute, ~$0.04/hr NVMe) to keep /mnt/build intact while testing.",
            "Auto-pause runs after 15m idle and auto-delete after 10h idle/paused (any interaction resets timers).",
            fmt_cmd(["tools/cloud.sh", "pause"]),
            lambda: streamer.start("Pause VM (Keep NVMe)", ["tools/cloud.sh", "pause"], on_success=st.refresh_health, on_failure=st.refresh_health),
            warn="NVMe storage stays billed (~$0.04/hr) while paused. Delete VM once testing is done.",
            warn_level="caution",
            confirm="Pause VM and keep Local NVMe (~$0.04/hr, $0 compute)?",
        ),
        _act(
            "VM", "Resume VM",
            "Starts a paused GCP VM, remounts your preserved Local NVMe (/mnt/build) and swap, and re-arms the idle watchdog.",
            "Use after Pause VM to continue incremental builds or run Drive Backup.",
            fmt_cmd(["tools/cloud.sh", "resume"]),
            lambda: streamer.start("Resume GCP VM", ["tools/cloud.sh", "resume"], on_success=st.refresh_health, on_failure=st.refresh_health),
        ),
        _act(
            "VM", "Delete VM",
            "Permanently deletes the GCP instance and its ephemeral local NVMe disks to stop cloud billing immediately.",
            "Ensure Release/Pre-Release and Drive Backup finished first.",
            fmt_cmd(["tools/cloud.sh", "delete"]),
            lambda: streamer.start("Delete GCP VM", ["tools/cloud.sh", "delete"]),
            danger=True,
            confirm="Delete the GCP VM now? (Ensure release & backup finished!)",
        ),

        {"type": "SPACER"},
        # ── SPRINT 2 · SHIP RELEASE (Stable Production Releases + OTA) ──
        _hdr("ship", "PIPELINE", "SPRINT 2 · SHIP STABLE RELEASE"),
        _act(
            "PIPELINE", "6. Full Release Pipeline",
            "Unattended stable pipeline: auto-creates/sets up VM, restores Drive cache, syncs, builds, publishes stable GitHub Release + OTA feeds in parallel with Drive backup, and self-deletes VM.",
            "Opens launch options modal before starting. For experimental builds, use Sprint 3 · Test Build instead.",
            fmt_cmd(["tools/cloud.sh", "pipeline"], p_env),
            lambda: _start_pipeline("Full Release Pipeline (VM)", st.pipeline_env, "pipeline"),
            step="pipeline",
            danger=True,
            modal="pipeline_launch",
            warn="FRESH RUN WIPES /mnt/build/zips/* AND PUBLISHES A STABLE RELEASE + OTA! Use 'Resume Pipeline' if Stage 1 already finished.",
        ),
        _act(
            "PIPELINE", "7. Resume Pipeline",
            "Resumes the VM pipeline from the last completed checkpoint (RESUME=1), skipping already-verified builds.",
            "Run 1. Commit & Push first if you fixed scripts.",
            fmt_cmd(["tools/cloud.sh", "pipeline"], r_env),
            lambda: _start_pipeline("Resume Pipeline (VM)", lambda: r_env, "resume"),
            step="resume",
            danger=True,
            confirm=f"Resume Pipeline (RESUME=1, from last checkpoint) for '{st.tag}' ({'keep VM' if st.no_delete else 'auto-delete VM'})?",
        ),
        _act(
            "PIPELINE", "Pipeline Logs",
            "Streams ~/doha-pipeline.log live from the VM directly inside the right pane.",
            "Safe to close anytime; tmux 'pipeline' keeps running on the VM.",
            fmt_cmd(["tools/cloud.sh", "pipeline-logs"]),
            lambda: streamer.start("VM Pipeline Logs", ["tools/cloud.sh", "pipeline-logs"], raw_mode=False),
        ),
        _act(
            "PIPELINE", "Validate Pipeline",
            "End-to-end verification scorecard: checks VM/tmux, GitHub Release assets & sizes, OTA JSON feeds, and latest Drive restic snapshot.",
            "Works even after the VM auto-deletes.",
            fmt_cmd(["tools/cloud.sh", "validate"], val_env),
            lambda: streamer.start("Validate Pipeline", ["tools/cloud.sh", "validate"], extra_env=val_env or None),
        ),
        _act(
            "PIPELINE", "Stop Pipeline",
            "Stops tmux 'pipeline', 'doha', and 'backup' sessions cleanly on the VM.",
            "Use to abort an active unattended pipeline.",
            fmt_cmd(["tools/cloud.sh", "pipeline-stop"]),
            lambda: streamer.start("Stop Pipeline", ["tools/cloud.sh", "pipeline-stop"]),
            danger=True,
            confirm="Stop tmux 'pipeline', 'doha', and 'backup' on the VM?",
        ),
        _act(
            "PIPELINE", "Publish Stable Release",
            "Uploads all built artifacts in /mnt/build/zips to a stable GitHub Release under the active TAG.",
            "Press [t] first to set TAG (default auto completion date). For experimental builds, use Sprint 3.",
            fmt_cmd(["tools/cloud.sh", "release"], {"TAG": st.tag} if st.tag != "auto" else {}),
            lambda: streamer.start("Publish Release", ["tools/cloud.sh", "release"], extra_env=({"TAG": st.tag} if st.tag != "auto" else None)),
            danger=True,
            confirm=f"Publish /mnt/build/zips as a STABLE GitHub Release ({'auto completion-date tag' if st.tag == 'auto' else st.tag})?",
        ),
        _act(
            "PIPELINE", "Update OTA Feed",
            "Writes ota/<channel>/doha.json and ota/<channel>/doha_changelog.txt in your repo (supports --dry-run preview).",
            "Remove --dry-run to write & push.",
            f"tools/cloud.sh ota {shlex.quote(st.tag)} <owner/repo> [--dry-run]",
            lambda: None,
            inp={"label": "OTA tag [--dry-run]", "default": f"{st.tag} --dry-run", "on_submit": _run_ota},
        ),

        {"type": "SPACER"},
        # ── SPRINT 3 · TEST BUILD (Pre-Release Pipeline + Risk Warning + E2B) ──
        _hdr("test", "TEST", "SPRINT 3 · TEST BUILD (PRE-RELEASE)"),
        _act(
            "TEST", "T1. Full Test Pipeline (Pre-Release)",
            "Unattended end-to-end test pipeline: auto-creates/sets up VM, restores Drive cache, builds, verifies, publishes a GitHub PRE-RELEASE (*-test tag + [!WARNING] risk banner), skips stable OTA feeds (NO_OTA=1), backs up to Drive, and keeps VM for 15m auto-pause / 10h delete (auto-delete is opt-in in launch menu).",
            "Opens launch options modal in Pre-Release mode. Never overwrites stable OTA channels.",
            fmt_cmd(["tools/cloud.sh", "pipeline"], tp_env),
            lambda: _start_pipeline("Test Pipeline (Pre-Release)", st.test_pipeline_env, "test_pipeline"),
            step="test_pipeline",
            danger=True,
            modal="pipeline_launch",
            test_mode=True,
            warn="PRE-RELEASE TEST BUILD: publishes under *-test tag with --prerelease & user risk warning. Stable OTA feeds are skipped (NO_OTA=1).",
            warn_level="caution",
        ),
        _act(
            "TEST", "T2. Quick Test Pipeline (Skip Sync)",
            "Fast incremental unattended test pipeline with SKIP_SYNC=1 + TEST_BUILD=1 + PRERELEASE=1 + NO_OTA=1 for rapid kernel, HAL, or ROM patch iterations.",
            "Reuses existing VM tree/ccache and publishes a GitHub Pre-Release (*-test) with risk warning.",
            fmt_cmd(["tools/cloud.sh", "pipeline"], tp_quick_env),
            lambda: _start_pipeline("Quick Test Pipeline (Skip Sync)", lambda: st.test_pipeline_env(skip_sync=True), "test_pipeline"),
            danger=True,
            confirm="Launch Quick Test Pipeline (SKIP_SYNC=1, PRE-RELEASE *-test tag, NO stable OTA)?",
            warn="Skips repo sync for fast iteration. Publishes as GitHub Pre-Release with experimental risk warning.",
            warn_level="caution",
        ),
        _act(
            "TEST", "T3. Publish Pre-Release (GH)",
            "Uploads /mnt/build/zips to GitHub with --prerelease under a *-test tag and prepends the [!WARNING] experimental risk banner. Does NOT touch stable OTA.",
            "Use after a manual build when you want testers to try an experimental build safely.",
            fmt_cmd(["tools/cloud.sh", "release"], pre_rel_env),
            lambda: streamer.start("Publish Pre-Release (GH)", ["tools/cloud.sh", "release"], extra_env=pre_rel_env),
            danger=True,
            confirm=f"Publish /mnt/build/zips as GitHub PRE-RELEASE ({'auto *-test tag' if st.tag == 'auto' else st.tag}) with user risk warning?",
        ),
        _act(
            "TEST", "T4. Test Pipeline Logs",
            "Streams live ~/doha-pipeline.log from the active VM test pipeline directly in the right pane.",
            "Safe to close anytime; tmux 'pipeline' keeps running on the VM.",
            fmt_cmd(["tools/cloud.sh", "pipeline-logs"]),
            lambda: streamer.start("Test Pipeline Logs", ["tools/cloud.sh", "pipeline-logs"], raw_mode=False),
        ),
        _act(
            "TEST", "T5. Stop Test Pipeline",
            "Stops tmux 'pipeline', 'doha', and 'backup' sessions cleanly on the VM.",
            "Use to abort an active test pipeline.",
            fmt_cmd(["tools/cloud.sh", "pipeline-stop"]),
            lambda: streamer.start("Stop Test Pipeline", ["tools/cloud.sh", "pipeline-stop"]),
            danger=True,
            confirm="Stop active test pipeline on the VM?",
        ),
        _act(
            "E2B", "T6. Mainline Kernel (E2B)",
            "Fast Linux 7.4 mainline kernel test build in E2B sandbox (no GCP VM needed). Auto-resumes paused sandboxes, builds boot-mainline-7.img, and downloads locally.",
            "Opens E2B options modal (Size, Mode, Resume/Fresh, Template). Runs detached in background.",
            fmt_cmd(_e2b_build_argv()),
            _launch_e2b_build,
            modal="e2b_launch",
        ),
        _act(
            "E2B", "Mainline E2B Logs",
            "Re-attaches to the live persistent E2B kernel build log (./out-mainline/e2b-live.log).",
            "Safe to close anytime — never stops the background E2B build.",
            "python3 tools/e2b_kernel.py logs",
            lambda: streamer.start("Mainline E2B Logs", [sys.executable, "tools/e2b_kernel.py", "logs"], raw_mode=True, is_build_log=False),
        ),
        _act(
            "E2B", "Stop / Cleanup E2B",
            "Pauses a running E2B build sandbox (preserving tree/logs), or deletes any saved paused sandbox when idle.",
            "Pauses active builds safely; deletes idle paused sandboxes.",
            "python3 tools/e2b_kernel.py stop | kill-paused",
            _stop_or_cleanup_e2b,
            danger=True,
            confirm="Stop running E2B build (pausing sandbox) or delete saved paused sandbox?",
        ),

        {"type": "SPACER"},
        # ── SPRINT 4 · MANUAL BUILD & LOGS ──
        _hdr("build", "BUILD", "SPRINT 4 · MANUAL BUILD & LOGS"),
        _act(
            "BUILD", "Sync Repo (Manual)",
            "Pulls latest pushed manifest on the VM and runs manual 'repo sync' (with 429 fallback & clang/siso self-heal) without compiling.",
            "Streams live ~/build.log in the right pane. Use 'Stop Build' to abort.",
            fmt_cmd(["tools/cloud.sh", "sync"], {k: v for k, v in b_env.items() if k in ("SYNC_JOBS", "REPO_DEPTH")}),
            lambda: streamer.start(
                "Manual Repo Sync",
                ["tools/cloud.sh", "sync"],
                extra_env={k: v for k, v in b_env.items() if k in ("SYNC_JOBS", "REPO_DEPTH")},
                on_success=lambda: streamer.start("Repo Sync Logs", ["tools/cloud.sh", "logs", "--full"], raw_mode=True, is_build_log=False),
            ),
        ),
        _act(
            "BUILD",
            "Start Mainline Build (Linux 7.4)" if st.branch == "mainline" else "Start Build",
            (
                "Runs build-mainline.sh on the GCP VM (Linux 7.4 + crDroid 13.2 + open HALs), uploads MODEM_IMG/BT_IMG and optional private camera headers, and copies boot.img + super*.img to zips/."
                if st.branch == "mainline"
                else "Pulls latest pushed commits on the VM, syncs sources, applies all patches, and launches crDroid build in tmux 'doha'."
            ),
            "Streams launch output and auto-attaches to clean build logs.",
            fmt_cmd(["tools/cloud.sh", st.profile["flag"], "build"], b_env),
            lambda: streamer.start(
                f"Start Build ({st.profile['name']})",
                ["tools/cloud.sh", st.profile["flag"], "build"],
                extra_env=b_env,
                on_success=lambda: streamer.start("Build Logs (Clean)", ["tools/cloud.sh", "logs"], raw_mode=False, is_build_log=True),
            ),
            warn="REUSE TIP: Saves ~/build.prop.<variant>. When done, use 'Resume Pipeline' or 'T3. Publish Pre-Release (GH)' instead of wiping zips.",
            warn_level="caution",
        ),
        _act(
            "BUILD", "Logs (Clean)",
            "Streams formatted, noise-filtered build logs via tools/studio.py --logfmt directly in the right pane.",
            "Click [ Full Raw ] or press w anytime to switch to raw unfiltered ~/build.log.",
            fmt_cmd(["tools/cloud.sh", "logs"]),
            lambda: streamer.start("Build Logs (Clean)", ["tools/cloud.sh", "logs"], raw_mode=False, is_build_log=True),
        ),
        _act(
            "BUILD", "Logs (Full Raw)",
            "Streams the entire raw ~/build.log from byte 0 completely as-is with zero filtering.",
            "Best for inspecting full compiler errors or exact ninja lines.",
            fmt_cmd(["tools/cloud.sh", "logs", "--full"]),
            lambda: streamer.start("Build Logs (Full Raw)", ["tools/cloud.sh", "logs", "--full"], raw_mode=True, is_build_log=True),
        ),
        _act(
            "BUILD", "Build State",
            "Shows whether build.exit exists (0 = success), active tmux sessions, and the last 3 lines of ~/build.log.",
            "Quick one-shot status check in the right pane.",
            fmt_cmd(["tools/cloud.sh", "state"]),
            lambda: streamer.start("Build State", ["tools/cloud.sh", "state"]),
        ),
        _act(
            "BUILD", "Verify Artifacts",
            "Checks /mnt/build/zips on the VM for verified release zips + boot/dtbo/vbmeta (or mainline boot*.img + SHA256SUMS).",
            "Streams checksum verification directly in the right pane.",
            fmt_cmd(["tools/cloud.sh", "verify"]),
            lambda: streamer.start("Verify Artifacts", ["tools/cloud.sh", "verify"]),
        ),
        _act(
            "BUILD", "Stop Build",
            "Kills tmux 'doha' plus any lingering repo/git sync processes cleanly on the VM.",
            "Use before restarting a sync or changing build flags.",
            fmt_cmd(["tools/cloud.sh", "stop"]),
            lambda: streamer.start("Stop Build", ["tools/cloud.sh", "stop"]),
            danger=True,
            confirm="Stop tmux 'doha' and any running repo/git sync on the VM?",
        ),

        {"type": "SPACER"},
        # ── SPRINT 5 · DEVICE & FLASH ──
        _hdr("device", "DEVICE", "SPRINT 5 · DEVICE & FLASH"),
        _act(
            "PIPELINE", "Fetch Releases (GH)",
            "Opens an in-TUI picker for all GitHub Releases & Pre-Releases (tagged ⚠ PRE-RELEASE) and streams download + SHA-256 verification into ./gcp-out/<tag>/.",
            "Stays 100% inside the TUI (no GCP VM needed).",
            fmt_cmd(["tools/cloud.sh", "fetch"]),
            lambda: _open_gh_release_picker(for_flash=False),
        ),
        _act(
            "DEVICE", "Flash ROM (1-Click)",
            "[Desktop Only] Pick any GitHub Release or Pre-Release, auto-download & verify SHA-256, then flash via fastboot/ADB."
            if IS_TERMUX else
            "One-click GitHub Release/Pre-Release flasher: pick tag & variant, confirm, and stream download + SHA-256 verify + fastboot/ADB flash inline.",
            "USB flashing requires a desktop PC." if IS_TERMUX else "Pre-releases show an explicit risk confirmation before flashing.",
            "python3 tools/studio.py --gh-fetch --flash",
            lambda: _open_gh_release_picker(for_flash=True),
            danger=True,
        ),
        _act(
            "DEVICE", "Mainline Flash (Slot _a)",
            "[Desktop Only] Flashes mainline Linux 7.4 images to the inactive slot via tools/device.sh mainline-flash."
            if IS_TERMUX else
            "Flashes mainline Linux 7.4 images to the inactive A/B slot (keeping your daily-driver slot intact for instant rollback).",
            "Put Moto G8 Plus into fastboot mode first. Keeps your other slot untouched.",
            "tools/device.sh mainline-flash",
            _desktop_fn("Mainline Flash (Slot _a)", ["tools/device.sh", "mainline-flash"], "✖ USB fastboot is not supported in Termux."),
            danger=True,
            confirm="Flash mainline Linux 7.4 test images to the inactive slot on connected Moto G8 Plus?",
        ),
        _act(
            "DEVICE", "Fastboot Boot Mainline (RAM)",
            "[Desktop Only] Non-destructive RAM-only 'fastboot boot' of ./out-mainline/latest-e2b/boot-mainline-7.img."
            if IS_TERMUX else
            "Non-destructive RAM-only 'fastboot boot' of ./out-mainline/latest-e2b/boot-mainline-7.img. Never touches flash; reboot returns to crDroid.",
            "Put Moto G8 Plus into fastboot mode first. 100% non-destructive.",
            "python3 tools/e2b_kernel.py boot-latest",
            _desktop_fn("Fastboot Boot Mainline (RAM)", [sys.executable, "tools/e2b_kernel.py", "boot-latest"], "✖ USB fastboot is not supported in Termux."),
            confirm="RAM-only fastboot boot latest mainline image on connected Moto G8 Plus? (Does NOT flash.)",
        ),
        _act(
            "DEVICE", "Device Check (ADB)",
            "[Desktop Only] Runs tools/device.sh check over USB ADB (Wi-Fi, tethering, Dolby, SELinux, EROFS)."
            if IS_TERMUX else
            "Runs tools/device.sh check over ADB to verify Wi-Fi, tethering, Dolby, SELinux, and EROFS mounts after flashing.",
            "Connect Moto G8 Plus via USB with ADB enabled.",
            "tools/device.sh check",
            _desktop_fn("Device Check (ADB)", ["tools/device.sh", "check"], "✖ USB ADB is not supported in Termux."),
        ),
        _act(
            "DEVICE", "Mainline Verify (ADB)",
            "[Desktop Only] Runs tools/device.sh mainline-verify over ADB to check Linux 7.4 kernel, HALs, modem, Wi-Fi, and GPU."
            if IS_TERMUX else
            "Runs tools/device.sh mainline-verify over ADB to verify Linux 7.4 kernel, open HALs, modem, Wi-Fi, and GPU bringup.",
            "Use right after booting a mainline test build.",
            "tools/device.sh mainline-verify",
            _desktop_fn("Mainline Verify (ADB)", ["tools/device.sh", "mainline-verify"], "✖ USB ADB is not supported in Termux."),
        ),
        _act(
            "DEVICE", "Mainline Tune (Charger/ISP)",
            "[Desktop Only] Runs tools/device.sh mainline-tune over ADB for post-boot charger/GPU/ISP diagnostics."
            if IS_TERMUX else
            "Runs tools/device.sh mainline-tune over ADB to inspect/tune charger, GPU/ISP, and camera sensor bringup.",
            "Connect Moto G8 Plus booted on mainline via USB ADB.",
            "tools/device.sh mainline-tune",
            _desktop_fn("Mainline Tune (ADB)", ["tools/device.sh", "mainline-tune"], "✖ USB ADB is not supported in Termux."),
        ),
        _act(
            "DEVICE", "ADB Perf Audit",
            "[Desktop Only] Checks live thermal ceiling (45°C), schedutil, lmkd PSI, zram, and hardened sysctls over USB ADB."
            if IS_TERMUX else
            "Checks live thermal ceiling (45°C), schedutil rate limits, lmkd PSI, app freezer, zram, and hardened sysctls over ADB.",
            "Connect Moto G8 Plus via USB with ADB enabled.",
            fmt_cmd(["tools/device.sh", "perf"]),
            _desktop_fn("ADB Perf & Hardening Audit", ["tools/device.sh", "perf"], "✖ USB ADB is not supported in Termux."),
        ),
        _act(
            "DEVICE", "Scan Bugreport",
            "Runs tools/studio.py --bugreport against a captured Android bugreport to surface panics, SELinux denials, and errors.",
            "Enter '<path>' or '<path> <area>' (panics/crashes/selinux/binder-hal/memory-lmkd/storage/telephony/connectivity/audio-video/drm/thermal-power/permissions/diagnostics).",
            "tools/studio.py --bugreport [--area <area>] <bugreport.zip>",
            lambda: None,
            inp={"label": "Bugreport path [area]", "default": "", "on_submit": _run_bugreport},
        ),
        _act(
            "DEVICE", "Stock Firmware (Fresh)",
            "[Download-only in Termux; USB flash requires Desktop] Opens Lolinet channel & build picker for official Moto G8 Plus stock firmware."
            if IS_TERMUX else
            "Full fresh install inside the TUI: auto-detects Moto G8 Plus carrier (ADB/Fastboot), picks Lolinet stock build, verifies MD5, and flashes flashfile.xml inline.",
            "Downloads stock zip inline in Termux." if IS_TERMUX else "Wipes userdata & reflashes stock partitions (bootloader stays unlocked).",
            "python3 tools/studio.py --stock-fw" + (" --download-only" if IS_TERMUX else ""),
            _open_stock_fw_picker,
            danger=True,
        ),
    ]
    # Attach sprint tab id to every item based on its preceding section HEADER
    cur_tab = "prep"
    for item in full:
        if item["type"] == "HEADER" and "tab" in item:
            cur_tab = item["tab"]
        item["tab"] = cur_tab

    if st.query:
        q = st.query.lower()
        return [
            item for item in full
            if item["type"] == "ACTION" and q in f"{item['label']} {item['cat']} {item['desc']} {item['cmd']}".lower()
        ]

    return full

def _live_blink() -> bool:
    """Smooth ~2.5 Hz pulse for live-process dots (works on every terminal & Termux)."""
    return (int(time.monotonic() * 2.5) % 2) == 0


def _item_is_live(item: dict, streamer: LogStreamer) -> bool:
    """Return True if this menu ACTION corresponds to the currently running inline process."""
    if not streamer.running:
        return False
    lbl = item.get("label", "")
    if not lbl:
        return False
    if streamer.active_action and streamer.active_action == lbl:
        return True
    tl = (streamer.title or "").lower()
    ll = lbl.lower()
    if tl and (ll == tl or ll in tl or tl in ll):
        return True
    return False


def draw_welcome_box(win, y: int, x: int, w: int, st: State, total_actions: int, streamer: LogStreamer | None = None) -> tuple[int, dict[str, tuple[int, int, int]]]:
    """Multi-color header with blinking live-process dot, progress & status indicators."""
    hdr_btns: dict[str, tuple[int, int, int]] = {}
    compact = (w < 68)
    nxt = st.next_step()
    done_n = st.core_done_count()

    # Row 0: Brand · branch · 6-dot progress (left) | status dots + theme/layout (right)
    blink = _live_blink()
    cx = x
    cx += safe_put(win, y, cx, f"{ICONS['brand']} ", w, curses.color_pair(C_CORAL) | curses.A_BOLD)
    cx += safe_put(win, y, cx, "doha", max(0, w - (cx - x)), curses.color_pair(C_TEXT) | curses.A_BOLD)
    cx += safe_put(win, y, cx, " · ", max(0, w - (cx - x)), curses.color_pair(C_LINE))
    cx += safe_put(win, y, cx, st.branch, max(0, w - (cx - x)), curses.color_pair(C_PURPLE) | curses.A_BOLD)

    if streamer is not None and streamer.running and w >= 52:
        live_dot = "●" if blink else "○"
        dot_attr = curses.color_pair(C_GREEN if blink else C_TEAL) | curses.A_BOLD
        cx += safe_put(win, y, cx, "  ", max(0, w - (cx - x)), 0)
        cx += safe_put(win, y, cx, live_dot, max(0, w - (cx - x)), dot_attr)
        live_lbl = truncate_w(f" LIVE: {streamer.title}", max(10, min(28, w - (cx - x) - 24)))
        cx += safe_put(win, y, cx, live_lbl, max(0, w - (cx - x)), curses.color_pair(C_GREEN) | curses.A_BOLD)
    elif st.query and w >= 52:
        cx += safe_put(win, y, cx, f"  / {st.query}", max(0, w - (cx - x)), curses.color_pair(C_CORAL) | curses.A_BOLD)
    elif w >= 78:
        cx += safe_put(win, y, cx, "  ", max(0, w - (cx - x)), 0)
        step_ids = ("push", "gh", "create", "setup", "restore", "pipeline")
        for sid in step_ids:
            is_d = (sid in st.done_steps) or (sid == "pipeline" and "resume" in st.done_steps)
            is_n = (sid == nxt)
            dc = C_GREEN if is_d else (C_CORAL if is_n else C_LINE)
            cx += safe_put(win, y, cx, "●" if is_d else ("◉" if is_n else "○"), max(0, w - (cx - x)), curses.color_pair(dc))
        cx += safe_put(win, y, cx, f" {done_n}/6", max(0, w - (cx - x)), curses.color_pair(C_TEAL) | curses.A_BOLD)
        if nxt and w >= 106:
            cx += safe_put(win, y, cx, f" · {STEP_LABELS[nxt]}", max(0, w - (cx - x)), curses.color_pair(C_AMBER))

    right_edge = x + w
    if not compact:
        l_lbl = f"{ICONS['layout']} {st.layout_label}"
        lx = right_edge - disp_width(l_lbl)
        if lx > cx + 3:
            safe_put(win, y, lx, l_lbl, disp_width(l_lbl), curses.color_pair(C_BLUE))
            hdr_btns["layout"] = (y, lx, lx + disp_width(l_lbl) - 1)
            right_edge = lx - 2

    t_lbl = f"{ICONS['theme']} {st.theme_name}" if not compact else ICONS["theme"]
    tx = right_edge - disp_width(t_lbl)
    if tx > cx + 2:
        safe_put(win, y, tx, t_lbl, disp_width(t_lbl), curses.color_pair(C_CORAL) | curses.A_BOLD)
        hdr_btns["theme"] = (y, tx, tx + disp_width(t_lbl) - 1)
        right_edge = tx - 2

    gh_col = C_GREEN if st.gh_state == "ok" else C_AMBER
    gh_lbl = "● gh"
    gh_x = right_edge - disp_width(gh_lbl)
    if gh_x > cx + 2:
        safe_put(win, y, gh_x, "●", 1, curses.color_pair(gh_col))
        safe_put(win, y, gh_x + 1, " gh", 3, curses.color_pair(C_MUTED))
        hdr_btns["gh"] = (y, gh_x, gh_x + disp_width(gh_lbl) - 1)
        right_edge = gh_x - 2

    rc_col = C_GREEN if st.rclone_state == "ok" else (C_AMBER if st.rclone_state == "unconfigured" else C_RED)
    rc_lbl = "● rc" if compact else "● rclone"
    rc_x = right_edge - disp_width(rc_lbl)
    if rc_x > cx + 2:
        safe_put(win, y, rc_x, "●", 1, curses.color_pair(rc_col))
        safe_put(win, y, rc_x + 1, rc_lbl[1:], disp_width(rc_lbl) - 1, curses.color_pair(C_MUTED))
        hdr_btns["rclone"] = (y, rc_x, rc_x + disp_width(rc_lbl) - 1)
        right_edge = rc_x - 2

    ssh_col = C_GREEN if st.ssh_state == "connected" else (C_AMBER if st.ssh_state == "connecting" else C_MUTED)
    ssh_ico = ICONS["ssh"] if st.ssh_state == "connected" else ("◌" if st.ssh_state == "connecting" else "○")
    ssh_lbl = f"{ssh_ico} ssh"
    ssh_x = right_edge - disp_width(ssh_lbl)
    if ssh_x > cx + 2:
        safe_put(win, y, ssh_x, ssh_ico, 1, curses.color_pair(ssh_col) | (curses.A_BOLD if st.ssh_state == "connected" else 0))
        safe_put(win, y, ssh_x + 1, " ssh", 4, curses.color_pair(C_GREEN if st.ssh_state == "connected" else C_MUTED))
        hdr_btns["ssh"] = (y, ssh_x, ssh_x + disp_width(ssh_lbl) - 1)
        right_edge = ssh_x - 2

    if st.layout_id == "zen":
        return 1, hdr_btns

    safe_put(win, y + 1, x, "─" * w, w, curses.color_pair(C_LINE))
    return 2, hdr_btns

def _draw_modal_frame(win, h: int, w: int, mw: int, mh: int, title: str, subtitle: str = "") -> tuple[int, int, int, int]:
    """Draw a clean centered Claude-Code-style rounded modal overlay."""
    mw = min(mw, max(32, w - 4))
    mh = min(mh, max(10, h - 4))
    my = max(1, (h - mh) // 2)
    mx = max(1, (w - mw) // 2)
    blank = " " * (mw - 2)
    safe_put(win, my, mx, "╭" + "─" * (mw - 2) + "╮", mw, curses.color_pair(C_CORAL))
    for r in range(1, mh - 1):
        safe_put(win, my + r, mx, "│", 1, curses.color_pair(C_LINE))
        safe_put(win, my + r, mx + 1, blank, mw - 2, curses.color_pair(C_TEXT))
        safe_put(win, my + r, mx + mw - 1, "│", 1, curses.color_pair(C_LINE))
    safe_put(win, my + mh - 1, mx, "╰" + "─" * (mw - 2) + "╯", mw, curses.color_pair(C_LINE))
    safe_put(win, my + 1, mx + 2, title, mw - 4, curses.color_pair(C_TEXT) | curses.A_BOLD)
    if subtitle:
        sw = disp_width(subtitle)
        if sw + disp_width(title) + 4 < mw:
            safe_put(win, my + 1, mx + mw - 2 - sw, subtitle, sw, curses.color_pair(C_MUTED))
    safe_put(win, my + 2, mx + 1, "─" * (mw - 2), mw - 2, curses.color_pair(C_LINE))
    return my, mx, mh, mw


def _config_modal_items(st: State) -> list[tuple[str, str, str, str]]:
    """Return (key_hint, label, value, tone) rows for the [c] Config Drawer."""
    variants = "debloat + vanilla" if st.with_vanilla else "debloat only"
    return [
        ("p", "Build Profile", st.profile["name"], "text"),
        ("t", "Release Tag", "auto (build date)" if st.tag == "auto" else st.tag, "text"),
        ("s", "Skip Repo Sync", "ON (SKIP_SYNC=1)" if st.skip_sync else "OFF (full sync)", "amber" if st.skip_sync else "muted"),
        ("n", "Sync Parallel Jobs", st.sync_jobs, "text"),
        ("a", "Build Variants", variants, "teal" if st.with_vanilla else "text"),
        ("d", "VM Auto-Delete", "OFF (NO_DELETE=1)" if st.no_delete else "ON (delete after ship)", "amber" if st.no_delete else "green"),
        ("r", "GitHub Release", "SKIP (NO_RELEASE=1)" if st.no_release else "ON", "amber" if st.no_release else "green"),
        ("o", "OTA Feed Publish", "SKIP (NO_OTA=1)" if st.no_ota else "ON", "amber" if st.no_ota else "green"),
        ("g", "Color Theme", st.theme_name, "coral"),
        ("v", "Workspace Layout", st.layout_label, "text"),
        ("0", "Pipeline Progress", f"{st.core_done_count()}/6 done (Enter resets)", "muted"),
        ("u", "GCP VM Profile", "Fallback (on-demand n2-64G + 2x NVMe)" if st.nvme_fallback else "Default (on-demand n2-48G + 1x 375G NVMe)", "amber" if st.nvme_fallback else "green"),
    ]


def draw_config_modal(win, h: int, w: int, st: State, sel: int) -> None:
    rows = _config_modal_items(st)
    my, mx, mh, mw = _draw_modal_frame(win, h, w, 66, len(rows) + 6, "Build Configuration", "⏎ toggle · esc close")
    tone_map = {"text": C_TEXT, "amber": C_AMBER, "green": C_GREEN, "teal": C_TEAL, "coral": C_CORAL, "muted": C_MUTED}
    inner_w = mw - 4
    for idx, (k_hint, lbl, val, tone) in enumerate(rows):
        ry = my + 3 + idx
        if ry >= my + mh - 2:
            break
        is_s = (idx == sel)
        if is_s:
            safe_put(win, ry, mx + 2, "▎", 1, curses.color_pair(C_SEL_BAR) | curses.A_BOLD)
            safe_put(win, ry, mx + 3, pad_w(f"[{k_hint}] {lbl}", 24), 24, curses.color_pair(C_SEL_BG) | curses.A_BOLD)
            safe_put(win, ry, mx + 27, pad_w(val, max(6, inner_w - 25)), max(6, inner_w - 25), curses.color_pair(C_SEL_BG) | curses.A_BOLD)
        else:
            safe_put(win, ry, mx + 2, f" [{k_hint}] ", 6, curses.color_pair(C_MUTED))
            safe_put(win, ry, mx + 8, lbl, 19, curses.color_pair(C_SUB))
            safe_put(win, ry, mx + 27, val, max(6, inner_w - 25), curses.color_pair(tone_map[tone]))
    safe_put(win, my + mh - 2, mx + 2, "↑↓ select  ·  Enter/Space toggle or edit  ·  Esc close", inner_w, curses.color_pair(C_MUTED))


def _pipeline_modal_items(st: State, test_mode: bool = False) -> list[tuple[str, str, str, str]]:
    """Return (key_hint, label, value, tone) rows for the Pipeline pre-launch selector (stable or test pre-release)."""
    b_map = {
        "full": ("Full tree (src + out + ccache)", "green"),
        "minimal": ("Minimal (.repo + ccache only, FULL_TREE=0)", "teal"),
        "off": ("OFF (skip Drive backup, BACKUP=0)", "amber"),
    }
    b_val, b_tone = b_map.get(st.backup_mode, b_map["full"])
    tag_preview = f"{st.tag}-test" if (test_mode and st.tag != "auto" and not st.tag.endswith("-test")) else (f"auto (*-test)" if test_mode else st.tag)
    launch_lbl = "Launch Test Build" if test_mode else "Launch Pipeline"
    launch_val = (
        f"PRE-RELEASE ({tag_preview}) · ⚠ Risk Warning · NO stable OTA"
        if test_mode
        else f"Start Full Release Pipeline now (TAG={tag_preview})"
    )
    return [
        ("s", "Repo Sync", "OFF — Keep sync off (SKIP_SYNC=1, fast)" if st.skip_sync else "ON — Sync upstream changes (repo sync)", "amber" if st.skip_sync else "green"),
        ("r", "Drive Restore", "ON — Auto-restore snapshot" if st.auto_restore else "OFF — Skip restore (AUTO_RESTORE=0)", "green" if st.auto_restore else "amber"),
        ("a", "Build Variants", "Mainline (Linux 7.4)" if st.branch == "mainline" else ("Debloat + Vanilla (WITH_VANILLA=1)" if st.with_vanilla else "Debloat only (NikGapps)"), "teal" if (st.with_vanilla or st.branch == "mainline") else "text"),
        ("b", "Drive Backup", b_val, b_tone),
        ("d", "VM After Ship", "Keep VM (15m auto-pause / 10h delete)" if st.no_delete else "OPT-IN: Auto-delete VM after ship", "green" if st.no_delete else "amber"),
        ("u", "GCP VM Profile", "12 vCPU / 64G + 2x NVMe (Fallback)" if st.nvme_fallback else "10 vCPU / 48G + 1x NVMe (Default)", "amber" if st.nvme_fallback else "green"),
        ("⏎", launch_lbl, launch_val, "amber" if test_mode else "coral"),
    ]


def draw_pipeline_modal(win, h: int, w: int, st: State, sel: int, test_mode: bool = False) -> None:
    rows = _pipeline_modal_items(st, test_mode=test_mode)
    title = "Test Build Pipeline (PRE-RELEASE · ⚠ RISK WARNING)" if test_mode else "Full Release Pipeline Options"
    my, mx, mh, mw = _draw_modal_frame(win, h, w, 78, len(rows) + 7, title, "⏎ toggle/launch · y go · esc cancel")
    tone_map = {"text": C_TEXT, "amber": C_AMBER, "green": C_GREEN, "teal": C_TEAL, "coral": C_CORAL, "muted": C_MUTED}
    inner_w = mw - 4
    for idx, (k_hint, lbl, val, tone) in enumerate(rows):
        ry = my + 3 + idx
        if ry >= my + mh - 2:
            break
        is_s = (idx == sel)
        is_launch = (idx == len(rows) - 1)
        if is_s:
            safe_put(win, ry, mx + 2, "▎", 1, curses.color_pair(C_CORAL if is_launch else C_SEL_BAR) | curses.A_BOLD)
            safe_put(win, ry, mx + 3, pad_w(f"[{k_hint}] {lbl}", 24), 24, curses.color_pair(C_SEL_BG) | curses.A_BOLD)
            safe_put(win, ry, mx + 27, pad_w(val, max(6, inner_w - 25)), max(6, inner_w - 25), curses.color_pair(C_SEL_BG) | curses.A_BOLD)
        else:
            safe_put(win, ry, mx + 2, f" [{k_hint}] ", 6, curses.color_pair(C_CORAL if is_launch else C_MUTED))
            safe_put(win, ry, mx + 8, pad_w(lbl, 19), 19, curses.color_pair(C_CORAL if is_launch else C_TEXT) | (curses.A_BOLD if is_launch else 0))
            safe_put(win, ry, mx + 27, pad_w(val, max(6, inner_w - 25)), max(6, inner_w - 25), curses.color_pair(tone_map.get(tone, C_TEXT)))
    foot_y = my + mh - 2
    safe_put(win, foot_y, mx + 2, "↑↓ move · ⏎/Space toggle · s/r/a/b/d/u quick-toggle · y launch · esc cancel", inner_w, curses.color_pair(C_MUTED))


def _e2b_modal_items(st: State) -> list[tuple[str, str, str, str]]:
    """Return (key_hint, label, value, tone) rows for the Mainline Kernel (E2B) launch modal."""
    preset = E2B_PRESETS[st.e2b_preset_idx]
    paused_f = ROOT / "out-mainline" / ".last-e2b-sandbox"
    paused_id = paused_f.read_text(encoding="utf-8").strip() if paused_f.is_file() else ""
    resume_val = (
        f"OFF — Start fresh sandbox (--fresh)"
        if st.e2b_fresh
        else (f"ON — Auto-resume paused ({paused_id[:12]}…)" if paused_id else "ON — Auto-resume if paused (none saved)")
    )
    return [
        ("p", "Sandbox Size", preset["label"], "green" if preset["id"] == "balanced" else ("teal" if preset["id"] == "light" else "amber")),
        ("m", "Kernel Mode", "Android 17 (ANDROID=1, Rust Binder + kCFI)" if st.e2b_mode == "android" else "Test Boot (RAM fastboot, boot-mainline-7.img)", "teal" if st.e2b_mode == "android" else "green"),
        ("r", "Paused Sandbox", resume_val, "amber" if st.e2b_fresh else "green"),
        ("t", "E2B Template", "Force rebuild (--skip-cache, debian:trixie)" if st.e2b_rebuild_tmpl else "Auto (build only if missing/outdated)", "amber" if st.e2b_rebuild_tmpl else "green"),
        ("⏎", "Launch Build", f"Start detached E2B build ({preset['id']} · {st.e2b_mode}) + live logs", "coral"),
    ]


def draw_e2b_modal(win, h: int, w: int, st: State, sel: int) -> None:
    rows = _e2b_modal_items(st)
    my, mx, mh, mw = _draw_modal_frame(win, h, w, 76, len(rows) + 7, "Mainline Kernel (E2B) Options", "⏎ toggle/launch · y go · esc cancel")
    tone_map = {"text": C_TEXT, "amber": C_AMBER, "green": C_GREEN, "teal": C_TEAL, "coral": C_CORAL, "muted": C_MUTED}
    inner_w = mw - 4
    for idx, (k_hint, lbl, val, tone) in enumerate(rows):
        ry = my + 3 + idx
        if ry >= my + mh - 2:
            break
        is_s = (idx == sel)
        is_launch = (idx == len(rows) - 1)
        if is_s:
            safe_put(win, ry, mx + 2, "▎", 1, curses.color_pair(C_CORAL if is_launch else C_SEL_BAR) | curses.A_BOLD)
            safe_put(win, ry, mx + 3, pad_w(f"[{k_hint}] {lbl}", 24), 24, curses.color_pair(C_SEL_BG) | curses.A_BOLD)
            safe_put(win, ry, mx + 27, pad_w(val, max(6, inner_w - 25)), max(6, inner_w - 25), curses.color_pair(C_SEL_BG) | curses.A_BOLD)
        else:
            safe_put(win, ry, mx + 2, f" [{k_hint}] ", 6, curses.color_pair(C_CORAL if is_launch else C_MUTED))
            safe_put(win, ry, mx + 8, pad_w(lbl, 19), 19, curses.color_pair(C_CORAL if is_launch else C_TEXT) | (curses.A_BOLD if is_launch else 0))
            safe_put(win, ry, mx + 27, pad_w(val, max(6, inner_w - 25)), max(6, inner_w - 25), curses.color_pair(tone_map.get(tone, C_TEXT)))
    foot_y = my + mh - 2
    safe_put(win, foot_y, mx + 2, "↑↓ move · ⏎/Space toggle · p/m/r/t quick-toggle · y launch · esc cancel", inner_w, curses.color_pair(C_MUTED))


def draw_help_modal(win, h: int, w: int) -> None:
    entries = [
        ("Navigation", [
            ("↑↓ / j k", "Move selection / scroll"),
            ("1-5 / Tab", "Switch sprint tabs"),
            ("← / →", "Focus left / right pane"),
            ("/", "Search all actions"),
            ("Enter", "Run selected action"),
            ("Space", "Toggle step done mark"),
        ]),
        ("Logs & Config", [
            ("c", "Config drawer / close log"),
            ("z / f", "Zoom log / toggle follow"),
            ("w / y", "Raw/Clean log · copy all"),
            ("x", "Stop running log stream"),
            ("g / v", "Cycle theme / layout"),
            ("? / q", "This help · quit"),
        ]),
    ]
    my, mx, mh, mw = _draw_modal_frame(win, h, w, 72, 13, "Keyboard Shortcuts", "esc / ? close")
    col_w = (mw - 6) // 2
    for ci, (sec_title, pairs) in enumerate(entries):
        cx = mx + 2 + ci * (col_w + 2)
        safe_put(win, my + 3, cx, sec_title.upper(), col_w, curses.color_pair(C_CORAL) | curses.A_BOLD)
        for ri, (k_txt, desc) in enumerate(pairs):
            ry = my + 4 + ri
            if ry >= my + mh - 2:
                break
            safe_put(win, ry, cx, pad_w(k_txt, 11), 11, curses.color_pair(C_TEXT) | curses.A_BOLD)
            safe_put(win, ry, cx + 12, desc, max(6, col_w - 12), curses.color_pair(C_SUB))
    safe_put(win, my + mh - 2, mx + 2, "Direct config hotkeys also work anywhere: p t s n a d r o", mw - 4, curses.color_pair(C_MUTED))


def draw_picker_pane(win, y: int, x: int, h: int, w: int, picker: dict) -> None:
    """Render an interactive, scrollable picker directly inside the right-side pane (no popup)."""
    if h < 5 or w < 20:
        return
    items = picker.get("items") or []
    loading = bool(picker.get("loading"))
    err = picker.get("error") or ""
    title = picker.get("title", "Select")
    subtitle = picker.get("subtitle", "↑↓ select · ⏎ choose · esc cancel")
    tone_map = {
        "text": C_TEXT, "amber": C_AMBER, "green": C_GREEN, "teal": C_TEAL,
        "coral": C_CORAL, "muted": C_MUTED, "red": C_RED, "purple": C_PURPLE,
    }
    gw = max(16, w - 1)

    # Row 0: Header (pulsing dot when loading, title on left, status pill on right)
    if loading:
        dot = "●" if _live_blink() else "○"
        dot_attr = curses.color_pair(C_GREEN if _live_blink() else C_TEAL) | curses.A_BOLD
        right_tag = f"{dot} loading"
        right_attr = dot_attr
        safe_put(win, y, x, f"{dot} ", 2, dot_attr)
        tx = x + 2
    elif err:
        right_tag = "✖ error"
        right_attr = curses.color_pair(C_RED) | curses.A_BOLD
        safe_put(win, y, x, "✖ ", 2, right_attr)
        tx = x + 2
    else:
        right_tag = f"● {len(items)} item{'s' if len(items) != 1 else ''}"
        right_attr = curses.color_pair(C_TEAL) | curses.A_BOLD
        safe_put(win, y, x, "▸ ", 2, curses.color_pair(C_CORAL) | curses.A_BOLD)
        tx = x + 2

    rt_w = disp_width(right_tag)
    title_max = max(8, gw - 2 - rt_w - 2)
    safe_put(win, y, tx, truncate_w(title, title_max), title_max, curses.color_pair(C_TEXT) | curses.A_BOLD)
    if gw > rt_w + 10:
        safe_put(win, y, x + gw - rt_w, right_tag, rt_w, right_attr)

    # Row 1: Subtitle & Row 2: Divider
    safe_put(win, y + 1, x, truncate_w(subtitle, gw), gw, curses.color_pair(C_MUTED))
    safe_put(win, y + 2, x, "─" * gw, gw, curses.color_pair(C_LINE))

    body_y = y + 3
    max_vis = max(1, h - 5)
    picker["_geom"] = (body_y, x, max_vis, gw)

    if loading:
        spin = SPINNER_FRAMES[int(time.monotonic() * 8) % len(SPINNER_FRAMES)]
        msg = picker.get("loading_msg", "Loading…")
        safe_put(win, body_y + 1, x + 1, f"{spin} {msg}", max(8, gw - 2), curses.color_pair(C_CORAL) | curses.A_BOLD)
        safe_put(win, y + h - 1, x, "Please wait…  ·  Esc cancel", gw, curses.color_pair(C_MUTED))
        return

    if err:
        for ri, line in enumerate(textwrap.wrap(f"✖ {err}", width=max(16, gw - 2))[: max(1, max_vis)]):
            safe_put(win, body_y + ri, x + 1, line, max(8, gw - 2), curses.color_pair(C_RED) | curses.A_BOLD)
        safe_put(win, y + h - 1, x, "Press Esc or Enter to close", gw, curses.color_pair(C_MUTED))
        return

    if not items:
        safe_put(win, body_y + 1, x + 1, "No items available.", max(8, gw - 2), curses.color_pair(C_MUTED))
        safe_put(win, y + h - 1, x, "Press Esc to close", gw, curses.color_pair(C_MUTED))
        return

    sel = max(0, min(int(picker.get("sel", 0)), len(items) - 1))
    scroll = int(picker.get("scroll", 0))
    if sel < scroll:
        scroll = sel
    elif sel >= scroll + max_vis:
        scroll = sel - max_vis + 1
    scroll = max(0, min(scroll, max(0, len(items) - max_vis)))
    picker["sel"] = sel
    picker["scroll"] = scroll

    inner_w = max(12, gw - (2 if len(items) > max_vis else 0))
    for ri in range(max_vis):
        idx = scroll + ri
        if idx >= len(items):
            break
        it = items[idx]
        ry = body_y + ri
        is_s = (idx == sel)
        lbl = str(it.get("label", ""))
        meta = str(it.get("meta", ""))
        badge = str(it.get("badge", ""))
        btone = tone_map.get(it.get("badge_tone", "muted"), C_MUTED)
        badge_w = disp_width(badge) + 2 if badge else 0
        main_w = max(10, inner_w - 2 - badge_w)
        if is_s:
            safe_put(win, ry, x, "▎", 1, curses.color_pair(C_SEL_BAR) | curses.A_BOLD)
            row_txt = f" {lbl}" + (f"  ·  {meta}" if meta else "")
            safe_put(win, ry, x + 1, pad_w(truncate_w(row_txt, main_w), main_w), main_w, curses.color_pair(C_SEL_BG) | curses.A_BOLD)
            if badge:
                safe_put(win, ry, x + 1 + main_w, pad_w(" " + badge + " ", badge_w), badge_w, curses.color_pair(C_SEL_BG) | curses.A_BOLD)
        else:
            safe_put(win, ry, x, "  ", 2, curses.color_pair(C_TEXT))
            lbl_w = min(disp_width(lbl), main_w)
            safe_put(win, ry, x + 2, truncate_w(lbl, main_w - 1), main_w - 1, curses.color_pair(C_TEXT))
            rem = main_w - 1 - lbl_w
            if meta and rem > 4:
                safe_put(win, ry, x + 2 + lbl_w, truncate_w("  " + meta, rem), rem, curses.color_pair(C_MUTED))
            if badge:
                safe_put(win, ry, x + 1 + main_w, " " + badge, badge_w, curses.color_pair(btone))

    if len(items) > max_vis:
        sb_x = x + gw - 1
        thumb_h = max(1, int(max_vis * max_vis / len(items)))
        thumb_y = int((max_vis - thumb_h) * (scroll / max(1, len(items) - max_vis)))
        for i in range(max_vis):
            if thumb_y <= i < thumb_y + thumb_h:
                safe_put(win, body_y + i, sb_x, "┃", 1, curses.color_pair(C_CORAL))
            else:
                safe_put(win, body_y + i, sb_x, "│", 1, curses.color_pair(C_LINE))

    foot = f"{sel + 1}/{len(items)}  ·  ↑↓ / j k move  ·  Enter select  ·  Click row  ·  Esc back"
    safe_put(win, y + h - 1, x, truncate_w(foot, gw), gw, curses.color_pair(C_MUTED))


def extract_selection(visible_lines: list[str], p1: tuple[int, int], p2: tuple[int, int]) -> str:
    """Extract selected text strictly from the right-pane visible log lines."""
    if not visible_lines:
        return ""
    (r1, c1), (r2, c2) = sorted((p1, p2))
    r1 = max(0, min(r1, len(visible_lines) - 1))
    r2 = max(0, min(r2, len(visible_lines) - 1))
    if r1 == r2:
        ln = visible_lines[r1]
        a, b = max(0, min(c1, len(ln))), max(0, min(c2 + 1, len(ln)))
        return ln[a:b] if b > a else ln
    out = [visible_lines[r1][max(0, c1):]]
    for r in range(r1 + 1, r2):
        out.append(visible_lines[r])
    out.append(visible_lines[r2][: max(0, c2 + 1)])
    return "\n".join(out)


def draw_log_pane(
    win,
    y: int,
    x: int,
    h: int,
    w: int,
    streamer: LogStreamer,
    zoomed: bool = False,
    sel_range: tuple[tuple[int, int], tuple[int, int]] | None = None,
) -> dict:
    """Render live inline log output (Clean or Full Raw) with clickable header controls."""
    log_y = y + 4
    footer_y = y + h - 1
    log_h = max(1, h - 5) if h >= 6 else max(1, h - 4)
    has_footer = h >= 6
    text_w = max(12, w - 1)
    (
        slice_lines, n_raw, total_v, max_sb,
        running, stopped, rc, title, cmd_str,
        follow, eff_sb, notice, raw_mode, is_build_log,
    ) = streamer.get_view(text_w, log_h)
    started_at, last_out_at, ended_at, prog_pct, prog_lbl, stage_lbl = streamer.progress_info()
    now = time.monotonic()
    elapsed = (now - started_at) if (running and started_at) else ((ended_at - started_at) if (ended_at and started_at) else 0.0)
    spin = SPINNER_FRAMES[int(now * 8) % len(SPINNER_FRAMES)]
    buttons: dict[str, tuple[int, int, int]] = {}

    is_remote = "cloud.sh" in cmd_str
    if running and n_raw == 0:
        lbl_wait = "CONNECTING" if is_remote else "STARTING"
        badge, b_col = f"{spin} {lbl_wait} {fmt_elapsed(elapsed)}", C_AMBER
    elif running:
        badge, b_col = f"{spin} RUNNING {fmt_elapsed(elapsed)}", C_GREEN
    elif stopped:
        badge, b_col = f"■ STOPPED · {fmt_elapsed(elapsed)}", C_AMBER
    elif rc == 0:
        badge, b_col = f"✔ DONE · {fmt_elapsed(elapsed)}", C_GREEN
    else:
        badge, b_col = f"✖ FAILED ({rc}) · {fmt_elapsed(elapsed)}", C_RED

    btn_specs = []
    if is_build_log:
        btn_specs.append(("raw_toggle", " Clean " if raw_mode else " Full Raw ", C_BTN_ALT))
    btn_specs.append(("copy", " Copy All ", C_BTN))
    btn_specs.append(("zoom", " Unzoom " if zoomed else " Zoom ", C_BTN))
    btn_specs.append(("close", " ✕ ", C_BTN))

    btn_total = sum(disp_width(lbl) + 1 for _, lbl, _ in btn_specs)
    right_reserve = btn_total + disp_width(badge) + 3

    blink = _live_blink()
    if running:
        ldot = "●" if blink else "○"
        ldot_attr = curses.color_pair(C_GREEN if blink else C_TEAL) | curses.A_BOLD
        title_attr = curses.color_pair(C_GREEN if blink else C_TEXT) | curses.A_BOLD
    elif stopped:
        ldot, ldot_attr, title_attr = "■", curses.color_pair(C_AMBER) | curses.A_BOLD, curses.color_pair(C_AMBER) | curses.A_BOLD
    elif rc == 0:
        ldot, ldot_attr, title_attr = "●", curses.color_pair(C_GREEN) | curses.A_BOLD, curses.color_pair(C_TEXT) | curses.A_BOLD
    else:
        ldot, ldot_attr, title_attr = "●", curses.color_pair(C_RED) | curses.A_BOLD, curses.color_pair(C_RED) | curses.A_BOLD
    safe_put(win, y, x, f"{ldot} ", 2, ldot_attr)
    safe_put(win, y, x + 2, title, max(6, w - right_reserve - 2), title_attr)

    bx = x + w - btn_total + 1
    badge_x = bx - disp_width(badge) - 2
    if badge_x > x + 6:
        safe_put(win, y, badge_x, badge, disp_width(badge), curses.color_pair(b_col) | curses.A_BOLD)
    for b_name, b_lbl, b_pair in btn_specs:
        bw = disp_width(b_lbl)
        if bx + bw <= x + w:
            safe_put(win, y, bx, b_lbl, bw, curses.color_pair(b_pair) | curses.A_BOLD)
            buttons[b_name] = (y, bx, bx + bw - 1)
            bx += bw + 1

    # Row 1: Command subtitle + live error/warn counters + follow status
    err_n, warn_n = streamer.counts()
    sev_bits = []
    if err_n:
        sev_bits.append(f"{ICONS['err']} {err_n}")
    if warn_n:
        sev_bits.append(f"{ICONS['warn']} {warn_n}")
    sev_str = (" · ".join(sev_bits) + " · ") if sev_bits else ""
    sub = f"└ {ICONS['shell']} {cmd_str}"
    if notice:
        sub_r = f"  {notice}"
        sub_col = C_GREEN if notice.startswith(("✓", "✔")) else C_AMBER
    elif running and not follow:
        sub_r = f"  [{sev_str}{ICONS['pause']} paused +{eff_sb}]"
        sub_col = C_CORAL
    elif running and n_raw == 0:
        sub_r = f"  [{ICONS['ssh']} connecting…]" if is_remote else "  [starting…]"
        sub_col = C_AMBER
    elif running:
        idle_s = (now - last_out_at) if last_out_at else elapsed
        if idle_s >= 5.0:
            sub_r = f"  [{sev_str}{n_raw} lines · idle {int(idle_s)}s]"
            sub_col = C_AMBER
        else:
            sub_r = f"  [{sev_str}{n_raw} lines · {ICONS['follow']} live]"
            sub_col = C_RED if err_n else C_GREEN
    else:
        sub_r = f"  [{sev_str}{n_raw} lines]"
        sub_col = C_RED if err_n else (C_AMBER if warn_n else C_MUTED)
    safe_put(win, y + 1, x, sub, max(6, w - disp_width(sub_r) - 1), curses.color_pair(C_BLUE))
    safe_put(win, y + 1, x + w - disp_width(sub_r), sub_r, disp_width(sub_r), curses.color_pair(sub_col))

    # Row 2: Live progress bar (determinate % or animated pulse while running)
    bar_w = max(12, min(40, w // 3))
    if prog_pct is not None:
        filled = max(0, min(bar_w, int(round(bar_w * prog_pct / 100.0))))
        bar_str = "━" * filled + "─" * (bar_w - filled)
        pct_txt = f" {prog_pct:5.1f}%" if (prog_pct % 1) else f" {int(prog_pct):3d}%"
        detail = " · ".join(x for x in (prog_lbl, stage_lbl) if x)
        info_txt = f"{pct_txt}" + (f" · {detail}" if detail else "")
        bar_col = C_AMBER if (not running and stopped) else (C_GREEN if (not running and rc == 0) else (C_RED if (not running and rc) else C_CORAL))
    elif running:
        pos = int(now * 10) % max(1, bar_w)
        chars = ["─"] * bar_w
        for k in range(5):
            chars[(pos + k) % bar_w] = "━"
        bar_str = "".join(chars)
        status_msg = stage_lbl if stage_lbl else ("Connecting / SSH handshake in background…" if n_raw == 0 else "Streaming live output…")
        info_txt = f" {spin} {status_msg}"
        bar_col = C_AMBER if n_raw == 0 else C_GREEN
    else:
        bar_str = ("━" * bar_w) if rc == 0 else ("─" * bar_w)
        info_txt = f" Completed in {fmt_elapsed(elapsed)}" if rc == 0 else (f" Stopped after {fmt_elapsed(elapsed)}" if stopped else f" Failed (exit {rc}) after {fmt_elapsed(elapsed)}")
        bar_col = C_GREEN if rc == 0 else (C_AMBER if stopped else C_RED)
    safe_put(win, y + 2, x, bar_str, bar_w, curses.color_pair(bar_col) | curses.A_BOLD)
    src_badge = streamer.source_badge_text()
    rem_w = max(0, w - bar_w)
    if src_badge and rem_w > 18:
        b_txt = f" ★ {src_badge}"
        b_w = min(disp_width(b_txt), max(14, rem_w // 2))
        info_w = max(0, rem_w - b_w)
        safe_put(win, y + 2, x + bar_w, info_txt, info_w, curses.color_pair(C_SUB))
        safe_put(win, y + 2, x + bar_w + info_w, b_txt, b_w, curses.color_pair(C_CORAL) | curses.A_BOLD)
    else:
        safe_put(win, y + 2, x + bar_w, info_txt, rem_w, curses.color_pair(C_SUB))

    # Row 3: Hairline rule
    safe_put(win, y + 3, x, "─" * w, w, curses.color_pair(C_LINE))

    meta = {"buttons": buttons, "log_y": log_y, "log_x": x, "log_h": log_h, "text_w": text_w, "visible": slice_lines}

    def _draw_task_footer() -> None:
        if not has_footer:
            return
        idle_s = (now - last_out_at) if last_out_at else elapsed
        if running:
            if n_raw == 0:
                wait_txt = "connecting…" if is_remote else "starting…"
                f_left = f" {spin} RUNNING · {title} · {fmt_elapsed(elapsed)} · {wait_txt}"
                f_right = "[x] stop "
                f_attr = curses.color_pair(C_AMBER) | curses.A_BOLD
            elif idle_s >= 4.0:
                f_left = f" {spin} STILL RUNNING · {title} · {fmt_elapsed(elapsed)} · waiting ({int(idle_s)}s)…"
                f_right = "[x] stop "
                f_attr = curses.color_pair(C_AMBER) | curses.A_BOLD
            else:
                f_left = f" {spin} RUNNING · {title} · {fmt_elapsed(elapsed)} · live output"
                f_right = "[x] stop "
                f_attr = curses.color_pair(C_TEAL) | curses.A_BOLD
        elif stopped:
            f_left = f" ■ TASK STOPPED · {title} · after {fmt_elapsed(elapsed)}"
            f_right = "[Esc] close "
            f_attr = curses.color_pair(C_AMBER) | curses.A_REVERSE | curses.A_BOLD
        elif rc == 0:
            f_left = f" ✔ TASK COMPLETED · {title} · exit 0 · {fmt_elapsed(elapsed)}"
            f_right = "[Esc] close "
            f_attr = curses.color_pair(C_GREEN) | curses.A_REVERSE | curses.A_BOLD
        else:
            f_left = f" ✖ TASK FAILED (exit {rc}) · {title} · {fmt_elapsed(elapsed)}"
            f_right = "[Esc] close "
            f_attr = curses.color_pair(C_RED) | curses.A_REVERSE | curses.A_BOLD
        rw = disp_width(f_right)
        lw_max = max(4, w - rw - 1)
        left_fit = truncate_w(f_left, lw_max)
        pad = max(1, w - disp_width(left_fit) - rw)
        line = left_fit + (" " * pad) + f_right
        safe_put(win, footer_y, x, line, w, f_attr)


    if n_raw == 0:
        if running:
            safe_put(win, log_y + 1, x, f"{spin} Working in background ({fmt_elapsed(elapsed)} elapsed)…", w, curses.color_pair(C_AMBER) | curses.A_BOLD)
            safe_put(win, log_y + 2, x, "  Connecting via SSH / gcloud or waiting for first log line.", w, curses.color_pair(C_MUTED))
            safe_put(win, log_y + 3, x, "  Press [x] or click [ ✕ ] anytime to cancel.", w, curses.color_pair(C_MUTED))
        else:
            safe_put(win, log_y, x, "(no output)", w, curses.color_pair(C_MUTED))
        _draw_task_footer()
        return meta

    norm_sel = sorted(sel_range) if sel_range else None

    for i, ln in enumerate(slice_lines):
        bold = 0
        if ln.startswith("─── ✔ DONE:"):
            col, bold = C_GREEN, curses.A_BOLD
        elif ln.startswith("─── ✖ FAILED:"):
            col, bold = C_RED, curses.A_BOLD
        elif ln.startswith("─── ■ STOPPED:"):
            col, bold = C_AMBER, curses.A_BOLD
        elif _RE_COMMIT_LINE.search(ln):
            # Highlight commit/manifest lines in BOTH Clean and Full Raw modes
            col, bold = C_CORAL, curses.A_BOLD
        elif raw_mode:
            # Full raw mode: print completely as-is in crisp uniform text
            col = C_TEXT
        else:
            low = ln.lower()
            s_ln = ln.lstrip()
            if (
                "error:" in low or "fatal:" in low or "failed" in low
                or "traceback" in low or "permission denied" in low
                or "missing" in low or s_ln.startswith(("│ ✖", "✖ ", "ERROR"))
            ):
                col, bold = C_RED, curses.A_BOLD
            elif "warn:" in low or "warning:" in low or s_ln.startswith(("│ ▲", "▲ ", "WARN")):
                col = C_AMBER
            elif (
                "completed successfully" in low or "pipeline succeeded" in low
                or "all checks passed" in low or s_ln.startswith(("│ ✔", "✔ ", "✓ ", "OK:"))
            ):
                col, bold = C_GREEN, curses.A_BOLD
            elif s_ln.startswith(("Stage ", "=== ", ">>> ", "│ ▸")):
                col, bold = C_PURPLE if s_ln.startswith("Stage ") else C_BLUE, curses.A_BOLD
            elif s_ln.startswith(("===", "---")):
                col = C_BLUE
            elif s_ln.startswith("│ ▰") or "MiB/s" in ln or "GiB/s" in ln or "ETA " in ln:
                col = C_TEAL
            elif s_ln.startswith(("+ ", "DEBUG", "[debug]")):
                col = C_MUTED
            else:
                col = C_SUB

        line_attr = curses.color_pair(col) | bold
        if norm_sel and norm_sel[0][0] <= i <= norm_sel[1][0]:
            (r1, c1), (r2, c2) = norm_sel
            s_col = max(0, c1) if i == r1 else 0
            e_col = min(len(ln), c2 + 1) if i == r2 else len(ln)
            if s_col > 0:
                safe_put(win, log_y + i, x, ln[:s_col], s_col, line_attr)
            if e_col > s_col:
                safe_put(win, log_y + i, x + s_col, ln[s_col:e_col], text_w - s_col, curses.color_pair(C_LOG_SEL))
            if e_col < len(ln):
                safe_put(win, log_y + i, x + e_col, ln[e_col:], text_w - e_col, line_attr)
        else:
            safe_put(win, log_y + i, x, ln, text_w, line_attr)

    if total_v > log_h:
        sb_x = x + w - 1
        thumb_h = max(1, int(log_h * log_h / total_v))
        frac = 1.0 - (eff_sb / max(1, max_sb))
        thumb_y = int((log_h - thumb_h) * frac)
        for i in range(log_h):
            if thumb_y <= i < thumb_y + thumb_h:
                safe_put(win, log_y + i, sb_x, "┃", 1, curses.color_pair(C_CORAL))
            else:
                safe_put(win, log_y + i, sb_x, "│", 1, curses.color_pair(C_LINE))

    _draw_task_footer()
    return meta


def edit_setting(stdscr, prompt: str, current: str, mouse_on: bool) -> str:
    set_drag_tracking(False)
    curses.endwin()
    try:
        val = input(f"\n\033[38;5;209m❯\033[0m {prompt} \033[38;5;250m[{current}]\033[0m: ").strip()
        return val or current
    except (KeyboardInterrupt, EOFError):
        return current
    finally:
        stdscr.clear()
        stdscr.refresh()
        if mouse_on:
            set_drag_tracking(True)


def jump_category(menu: list, selectable: list, sel_pos: int, direction: int) -> int:
    headers = [i for i, item in enumerate(menu) if item["type"] == "HEADER"]
    if not headers or not selectable:
        return sel_pos
    cur_idx = selectable[sel_pos]
    cur_h = 0
    for hi, h_idx in enumerate(headers):
        if h_idx < cur_idx:
            cur_h = hi
    target_h_idx = headers[(cur_h + direction) % len(headers)]
    for pos, m_idx in enumerate(selectable):
        if m_idx > target_h_idx:
            return pos
    return 0


def tui_main(stdscr) -> None:
    try:
        curses.curs_set(0)
    except curses.error:
        pass
    st = State()
    init_theme(st.theme_idx)

    mouse_on = True
    try:
        curses.mouseinterval(0)
        curses.mousemask(curses.ALL_MOUSE_EVENTS | getattr(curses, "REPORT_MOUSE_POSITION", 0))
        if not IS_TERMUX:
            set_drag_tracking(True)
    except Exception:
        mouse_on = False

    streamer = LogStreamer()
    ssh_mgr = SSHMasterManager(st, streamer)
    ssh_mgr.start()
    sel_pos = 0
    focus = "left"
    guide_scroll = 0
    last_sel_idx = -1
    zoomed = False
    dragging = False
    drag_start: tuple[int, int] | None = None
    drag_end: tuple[int, int] | None = None
    pending_confirm: dict | None = None
    pending_input: dict | None = None
    pending_picker: dict | None = None
    active_modal: str | None = None  # None | 'config' | 'help' | 'pipeline_launch'
    cfg_sel = 0
    pl_sel = 0
    pending_modal_action: dict | None = None
    log_meta: dict = {"buttons": {}, "log_y": 0, "log_x": 0, "log_h": 0, "text_w": 0, "visible": []}

    def toggle_build_log_mode() -> None:
        if streamer.raw_mode:
            streamer.start("Build Logs (Clean)", ["tools/cloud.sh", "logs"], raw_mode=False, is_build_log=True)
        else:
            streamer.start("Build Logs (Full Raw)", ["tools/cloud.sh", "logs", "--full"], raw_mode=True, is_build_log=True)

    def _safe_invoke(label: str, fn, *args) -> bool:
        try:
            fn(*args)
            return True
        except Exception as exc:
            streamer.show_error(label or "Action Error", f"{type(exc).__name__}: {exc}")
            return False

    if hasattr(curses, "set_escdelay"):
        try:
            curses.set_escdelay(25)
        except Exception:
            pass
    last_stream_ver = -1
    last_spin_ts = 0.0
    need_redraw = True

    def _drain_repeat(target_keys: tuple[int, ...], limit: int = 48) -> int:
        extra = 0
        stdscr.nodelay(True)
        try:
            while extra < limit:
                nk = stdscr.getch()
                if nk == -1:
                    break
                if nk in target_keys:
                    extra += 1
                else:
                    curses.ungetch(nk)
                    break
        finally:
            stdscr.nodelay(False)
            stdscr.timeout(80 if streamer.running else -1)
        return extra

    def _drain_mouse_wheel(want_up: bool, limit: int = 48) -> int:
        extra = 0
        stdscr.nodelay(True)
        try:
            while extra < limit:
                nk = stdscr.getch()
                if nk == -1:
                    break
                if nk != curses.KEY_MOUSE:
                    curses.ungetch(nk)
                    break
                try:
                    _, _, _, _, nb = curses.getmouse()
                except curses.error:
                    break
                is_up = bool(nb & getattr(curses, "BUTTON4_PRESSED", 0))
                is_dn = bool(nb & getattr(curses, "BUTTON5_PRESSED", 0))
                if (want_up and is_up) or ((not want_up) and is_dn):
                    extra += 1
                else:
                    break
        finally:
            stdscr.nodelay(False)
            stdscr.timeout(80 if streamer.running else -1)
        return extra

    _cached_sig = None
    _was_running = False
    _last_draw_ts = 0.0
    _guide_cache_key = None
    _guide_cache_rows: list = []
    menu: list = []
    selectable: list[int] = []
    sel_pos_by_midx: dict[int, int] = {}
    try:
        while True:
            if _was_running and not streamer.running and streamer.active:
                _s0, _, _e0, _, _, _ = streamer.progress_info()
                if st.ssh_state != "connected" and "cloud.sh" in (streamer.cmd_str or ""):
                    ssh_mgr.reconnect_async()
                if _s0 and _e0 and (_e0 - _s0) >= 2.0:
                    try:
                        curses.beep()
                    except curses.error:
                        pass
            _was_running = streamer.running
            _anim_on = streamer.running or (pending_picker is not None and bool(pending_picker.get("loading")))
            stdscr.timeout(80 if _anim_on else -1)
            cur_ver = streamer.version_token()
            last_stream_ver = cur_ver
            last_spin_ts = time.monotonic()
            need_redraw = False
            _q_in = streamer.pop_input()
            if _q_in is not None and pending_input is None:
                pending_input = _q_in
            _q_pk = streamer.pop_picker()
            if _q_pk is not None:
                pending_picker = _q_pk
            _q_cf = streamer.pop_confirm()
            if _q_cf is not None and pending_confirm is None:
                pending_confirm = _q_cf

            sig = st.menu_sig()
            if sig != _cached_sig:
                menu = build_menu(st, streamer)
                selectable = [i for i, item in enumerate(menu) if item["type"] == "ACTION"]
                sel_pos_by_midx = {mi: sp for sp, mi in enumerate(selectable)}
                _cached_sig = sig
            if selectable:
                sel_pos = max(0, min(sel_pos, len(selectable) - 1))
                cur_idx = selectable[sel_pos]
                cur_item = menu[cur_idx]
                if cur_idx != last_sel_idx:
                    guide_scroll = 0
                    last_sel_idx = cur_idx
            else:
                sel_pos = 0
                cur_idx = -1
                cur_item = None

            stdscr.erase()
            h, w = stdscr.getmaxyx()

            if h < 12 or w < 38:
                msg = "Resize to >= 38×12 (q quit)"
                safe_put(stdscr, max(0, h // 2), max(0, (w - len(msg)) // 2), msg, w - 1, curses.color_pair(C_CORAL))
                stdscr.noutrefresh()
                curses.doupdate()
                k = stdscr.getch()
                if k in (ord("q"), ord("Q"), 27):
                    break
                continue

            mx = 0 if (w < 68 or (IS_TERMUX and w < 90)) else (2 if w >= 104 else 1)
            uw = w - (mx * 2)

            # ── 1. SPRINT TABBED DASHBOARD HEADER ─────────────────────────
            top_y = 0 if (st.layout_id == "zen" or IS_TERMUX or h < 24) else 1
            hdr_h, hdr_btns = draw_welcome_box(stdscr, top_y, mx, uw, st, len(selectable), streamer)
            body_y = top_y + hdr_h

            # ── 2. DYNAMIC LAYOUT WORKSPACE (20/80, 30/70, Stacked, Zen) ──
            status_y = h - 1
            comp_bot_y = h - 2
            prompt_y = h - 3
            comp_top_y = h - 4
            body_h = max(4, comp_top_y - body_y)
            wide = (uw >= 82) and (st.layout_id != "stacked")

            if zoomed and streamer.active:
                left_w = 0
                left_h = 0
                right_x = mx + 1
                right_y = body_y
                right_w = uw - 2
                right_h = body_h
            elif wide:
                ratio = 0.30 if st.layout_id == "30/70" else 0.20
                left_w = max(21, int(uw * ratio))
                div_x = mx + left_w + 1
                right_x = div_x + 3
                right_w = max(30, (mx + uw) - right_x - 1)
                left_h = body_h
                right_y = body_y
                right_h = body_h

                div_col = C_CORAL if focus == "right" else C_LINE
                for row in range(body_y, body_y + body_h):
                    safe_put(stdscr, row, div_x, "│", 1, curses.color_pair(div_col))
            else:
                # Fit top menu tightly to the current sprint tab's items (ideal for Termux!)
                want_left = max(3, min(len(menu), max(4, body_h // 2)))
                left_h = min(want_left, max(3, body_h - 5))
                right_h = max(4, body_h - left_h - 1)
                left_w = uw
                right_x = mx
                right_y = body_y + left_h + 1
                right_w = uw
                safe_put(stdscr, body_y + left_h, mx, "─" * uw, uw, curses.color_pair(C_LINE))

            # ── 2A. LEFT (20%): SEMANTIC ACTION MENU ──────────────────────
            menu_row_map: dict[int, int] = {}
            list_x = mx + 1
            list_w = max(14, left_w - 1)

            if zoomed and streamer.active:
                pass
            elif not selectable:
                safe_put(stdscr, body_y + 1, list_x, "No matches. Esc clears.", list_w, curses.color_pair(C_MUTED))
            else:
                scroll = 0
                if len(menu) > left_h:
                    scroll = max(0, min(len(menu) - left_h, cur_idx - left_h // 2))

                for offset in range(left_h):
                    m_idx = scroll + offset
                    if m_idx >= len(menu):
                        break
                    item = menu[m_idx]
                    ry = body_y + offset

                    if item["type"] == "SPACER":
                        continue
                    elif item["type"] == "HEADER":
                        h_meta = CAT_META.get(item.get("cat", ""), {"icon": "▸", "color": C_CORAL})
                        h_txt = f"{h_meta['icon']} {item['label'].upper()}"
                        safe_put(stdscr, ry, list_x, h_txt, list_w, curses.color_pair(h_meta["color"]) | curses.A_BOLD)
                    else:
                        menu_row_map[ry] = sel_pos_by_midx[m_idx]
                        is_sel = (m_idx == cur_idx)
                        is_live = _item_is_live(item, streamer)
                        blink = _live_blink()
                        cat_col = CAT_META.get(item.get("cat", ""), {"color": C_TEAL})["color"]
                        step_id = item.get("step")
                        is_done = bool(step_id and step_id in st.done_steps)
                        is_next = bool(step_id and step_id == st.next_step())
                        if is_sel:
                            pfx = ("● " if blink else "○ ") if is_live else "▎ "
                            pfx_attr = (
                                curses.color_pair(C_GREEN if blink else C_TEAL) | curses.A_BOLD
                                if is_live else
                                (curses.color_pair(C_SEL_RED if (item["danger"] and not is_done) else C_SEL_BAR) | curses.A_BOLD)
                            )
                            row_attr = curses.color_pair(C_SEL_RED if (item["danger"] and not is_done) else C_SEL_BG) | curses.A_BOLD
                            safe_put(stdscr, ry, list_x, pfx, 2, pfx_attr)
                            if is_live and list_w >= 16:
                                lbl_w = list_w - 7
                                safe_put(stdscr, ry, list_x + 2, pad_w(truncate_w(item["label"], lbl_w), lbl_w), lbl_w, row_attr)
                                safe_put(stdscr, ry, list_x + 2 + lbl_w, " LIVE", 5, curses.color_pair(C_GREEN if blink else C_TEAL) | curses.A_BOLD)
                            else:
                                safe_put(stdscr, ry, list_x + 2, pad_w(item["label"], list_w - 2), list_w - 2, row_attr)
                        else:
                            if is_live:
                                ldot = "●" if blink else "○"
                                lcol = C_GREEN if blink else C_TEAL
                                safe_put(stdscr, ry, list_x, ldot, 1, curses.color_pair(lcol) | curses.A_BOLD)
                                if list_w >= 16:
                                    lbl_w = list_w - 7
                                    safe_put(stdscr, ry, list_x + 2, truncate_w(item["label"], lbl_w), lbl_w, curses.color_pair(C_GREEN) | curses.A_BOLD)
                                    safe_put(stdscr, ry, list_x + 2 + lbl_w, " LIVE", 5, curses.color_pair(lcol) | curses.A_BOLD)
                                else:
                                    safe_put(stdscr, ry, list_x + 2, item["label"], list_w - 3, curses.color_pair(C_GREEN) | curses.A_BOLD)
                            elif is_done:
                                safe_put(stdscr, ry, list_x, ICONS["done"], 1, curses.color_pair(C_GREEN) | curses.A_BOLD)
                                safe_put(stdscr, ry, list_x + 2, item["label"], list_w - 3, curses.color_pair(C_GREEN))
                            elif is_next:
                                safe_put(stdscr, ry, list_x, ICONS["next"], 1, curses.color_pair(C_CORAL) | curses.A_BOLD)
                                safe_put(stdscr, ry, list_x + 2, item["label"], list_w - 3, curses.color_pair(C_TEXT) | curses.A_BOLD)
                            elif step_id:
                                safe_put(stdscr, ry, list_x, ICONS["pending"], 1, curses.color_pair(C_RED if item["danger"] else cat_col))
                                safe_put(stdscr, ry, list_x + 2, item["label"], list_w - 3, curses.color_pair(C_RED if item["danger"] else C_SUB))
                            elif item["danger"]:
                                safe_put(stdscr, ry, list_x, "◆", 1, curses.color_pair(C_RED))
                                safe_put(stdscr, ry, list_x + 2, item["label"], list_w - 3, curses.color_pair(C_AMBER))
                            else:
                                safe_put(stdscr, ry, list_x, "•", 1, curses.color_pair(cat_col))
                                safe_put(stdscr, ry, list_x + 2, item["label"], list_w - 3, curses.color_pair(C_SUB))

                if len(menu) > left_h:
                    sb_x = mx + left_w
                    thumb_h = max(1, int(left_h * left_h / len(menu)))
                    thumb_y = int((left_h - thumb_h) * (scroll / max(1, len(menu) - left_h)))
                    for i in range(left_h):
                        if thumb_y <= i < thumb_y + thumb_h:
                            safe_put(stdscr, body_y + i, sb_x, "┃", 1, curses.color_pair(C_CORAL))

            # ── 2B. RIGHT (80%): INLINE PICKER, LOGS, OR TYPOGRAPHIC GUIDE ─
            if pending_picker is not None:
                draw_picker_pane(stdscr, right_y, right_x, right_h, right_w, pending_picker)
            elif streamer.active:
                sel_r = (drag_start, drag_end) if (drag_start is not None and drag_end is not None) else None
                log_meta = draw_log_pane(stdscr, right_y, right_x, right_h, right_w, streamer, zoomed=zoomed, sel_range=sel_r)
            elif cur_item is not None:
                gw = max(16, right_w - 1)
                _gk = (cur_idx, gw, sig, st.rclone_state, st.gh_state, st.ssh_state, st.theme_idx)
                if _gk == _guide_cache_key:
                    g_rows = _guide_cache_rows
                else:
                    cur_step = cur_item.get("step")
                    cat_key = cur_item.get("cat", "BUILD")

                    if cur_step and cur_step in st.done_steps:
                        tag_right, tag_attr = f"{ICONS['done']} done", curses.color_pair(C_GREEN) | curses.A_BOLD
                    elif cur_step and cur_step == st.next_step():
                        tag_right, tag_attr = f"{ICONS['next']} next step", curses.color_pair(C_CORAL) | curses.A_BOLD
                    elif cur_item["danger"]:
                        tag_right, tag_attr = f"{ICONS['warn']} confirm", curses.color_pair(C_RED) | curses.A_BOLD
                    elif cur_item.get("inline"):
                        tag_right, tag_attr = "● live stream", curses.color_pair(C_GREEN)
                    else:
                        tag_right, tag_attr = "○ interactive", curses.color_pair(C_MUTED)

                    g_rows: list[tuple] = [("__HEADER__", (cur_item["label"], tag_right, tag_attr))]

                    # Quiet single-line metadata subtitle (no A_REVERSE badge clutter)
                    meta_parts = [cat_key.lower(), st.branch, st.profile["name"]]
                    if st.with_vanilla:
                        meta_parts.append("+vanilla")
                    if cat_key == "BACKUP" and st.rclone_state != "ok":
                        meta_parts.append("rclone setup needed")
                    g_rows.append((" · ".join(meta_parts), curses.color_pair(C_MUTED)))
                    g_rows.append(("", 0))

                    # Optional left-gutter warning callout (no heavy 4-sided box)
                    if cur_item.get("warn"):
                        w_danger = cur_item.get("warn_level", "danger") == "danger"
                        w_col = C_RED if w_danger else C_AMBER
                        w_lbl = "Warning" if w_danger else "Note"
                        g_rows.append(("__GUTTER__", ("▎ ", w_lbl, w_col, True)))
                        for wl in textwrap.wrap(cur_item["warn"], width=max(12, gw - 3)):
                            g_rows.append(("__GUTTER__", ("▎ ", wl, w_col, False)))
                        g_rows.append(("", 0))

                    # Clean body description
                    for line in textwrap.wrap(cur_item["desc"], width=min(gw, 88)):
                        g_rows.append((line, curses.color_pair(C_SUB)))

                    g_rows.append(("", 0))

                    # Claude-Code-style left-gutter syntax-highlighted command preview
                    mode_lbl = "live" if cur_item.get("inline") else "tty"
                    g_rows.append((f"Command ({mode_lbl})", curses.color_pair(C_MUTED)))
                    inner_w = max(10, gw - 4)
                    toks = cur_item["cmd"].split(" ")
                    segs: list[tuple[str, int, bool]] = [("$", C_CORAL, True)]
                    seen_c = False
                    seen_sub = False
                    for tok in toks:
                        if not tok:
                            continue
                        if not seen_c and "=" in tok and not tok.startswith("-"):
                            ek, ev = tok.split("=", 1)
                            segs.append((ek + "=", C_AMBER, False))
                            if ev:
                                segs.append((ev, C_TEAL, False))
                        elif not seen_c:
                            segs.append((tok, C_TEXT, True))
                            seen_c = True
                            seen_sub = False
                        elif tok in ("&&", "||", "|", ";"):
                            segs.append((tok, C_CORAL, True))
                            seen_c = False
                            seen_sub = False
                        elif tok.startswith("-"):
                            segs.append((tok, C_PURPLE, False))
                        elif not seen_sub and not tok.startswith(("/", "./", "~", "'", '"')):
                            segs.append((tok, C_GREEN, False))
                            seen_sub = True
                        elif tok.startswith(("/", "./", "~", "'", '"', "http://", "https://")) or "=" in tok:
                            segs.append((tok, C_TEAL, False))
                        else:
                            segs.append((tok, C_SUB, False))

                    c_lines: list[list[tuple[str, int, bool]]] = [[]]
                    cw_cur = 0
                    for idx_s, (txt_s, cid, bld) in enumerate(segs):
                        tw = disp_width(txt_s)
                        no_sep = idx_s > 0 and segs[idx_s - 1][0].endswith("=") and segs[idx_s - 1][1] == C_AMBER
                        sep = 0 if (not c_lines[-1] or no_sep) else 1
                        if cw_cur + sep + tw <= inner_w:
                            if sep:
                                c_lines[-1].append((" ", C_TEXT, False))
                                cw_cur += 1
                            c_lines[-1].append((txt_s, cid, bld))
                            cw_cur += tw
                        else:
                            if c_lines[-1]:
                                c_lines.append([])
                                cw_cur = 0
                            c_lines[-1].append((txt_s, cid, bld))
                            cw_cur = tw
                    for cl in c_lines:
                        g_rows.append(("__CMD__", (cl, gw)))

                    g_rows.append(("", 0))
                    for idx_l, line in enumerate(textwrap.wrap(cur_item["tip"], width=max(12, min(gw, 88) - 4))):
                        prefix = "Tip: " if idx_l == 0 else "     "
                        g_rows.append((prefix + line, curses.color_pair(C_MUTED)))

                    if cur_step:
                        step_hint = "Press Enter to run  ·  Space to uncheck step" if cur_step in st.done_steps else "Press Enter to run  ·  Space to mark step done"
                        g_rows.append(("", 0))
                        g_rows.append((step_hint, curses.color_pair(C_MUTED)))

                    # Active Configuration Dashboard Table (clean typography + subtle hairlines)
                    g_rows.append(("", 0))
                    t_style = THEMES[st.theme_idx % len(THEMES)].get("table", "rounded")
                    cfg_rows = [
                        ["Branch", st.branch, "erofs primary track"],
                        ["Profile", st.profile["name"], f"[p] {st.profile['detail']}"],
                        ["Release Tag", "auto (completion date)" if st.tag == "auto" else st.tag, "[t] override tag"],
                        ["Sync", "SKIP_SYNC=1" if st.skip_sync else f"SYNC_JOBS={st.sync_jobs}", "[s] skip · [n] jobs"],
                        ["VM Policy", "Keep (NO_DELETE=1)" if st.no_delete else "Auto-delete after pipeline", "[d] toggle NO_DELETE"],
                        ["VM Profile", "Fallback (on-demand n2-64G + 2x NVMe)" if st.nvme_fallback else "Default (on-demand n2-48G + 1x 375G NVMe)", "[u] toggle NVMe fallback"],
                        ["Variants", ("debloat + vanilla (WITH_VANILLA=1)" if st.with_vanilla else "debloat only (vanilla OFF)"), "[a] toggle vanilla"],
                        ["Rclone / Drive", "configured (gdrive:)" if st.rclone_state == "ok" else ("installed, not configured" if st.rclone_state == "unconfigured" else "not installed"), "click ● rclone"],
                        ["Theme / Layout", f"{st.theme_name} · {st.layout_label}", "[g] theme · [v] layout"],
                        ["Pipeline Steps", f"{st.core_done_count()}/6 complete", "Next: " + (STEP_LABELS[st.next_step()] if st.next_step() else "All done")],
                    ]
                    g_rows.extend(build_table_rows("Active Configuration  [c] edit", ["Setting", "Value", "Shortcut / Notes"], cfg_rows, gw, style=t_style))

                    _guide_cache_key = _gk
                    _guide_cache_rows = g_rows

                max_gs = max(0, len(g_rows) - right_h)
                guide_scroll = max(0, min(guide_scroll, max_gs))
                visible = g_rows[guide_scroll:guide_scroll + right_h]
                for i, (kind, payload) in enumerate(visible):
                    if kind == "__HEADER__":
                        title_txt, t_right, t_attr = payload
                        tr_w = disp_width(t_right)
                        safe_put(stdscr, right_y + i, right_x, title_txt, max(8, gw - tr_w - 2), curses.color_pair(C_TEXT) | curses.A_BOLD)
                        if gw > tr_w + 8:
                            safe_put(stdscr, right_y + i, right_x + gw - tr_w, t_right, tr_w, t_attr)
                    elif kind == "__GUTTER__":
                        g_bar, g_txt, g_col, g_bld = payload
                        safe_put(stdscr, right_y + i, right_x, g_bar, 2, curses.color_pair(g_col) | curses.A_BOLD)
                        safe_put(stdscr, right_y + i, right_x + 2, g_txt, max(0, gw - 2), curses.color_pair(g_col) | (curses.A_BOLD if g_bld else 0))
                    elif kind == "__CMD__":
                        cl, bw = payload
                        safe_put(stdscr, right_y + i, right_x, "│", 1, curses.color_pair(C_LINE))
                        cx_c = right_x + 2
                        for txt_s, cid, bld in cl:
                            cx_c += safe_put(stdscr, right_y + i, cx_c, txt_s, max(0, right_x + bw - cx_c), curses.color_pair(cid) | (curses.A_BOLD if bld else 0))
                    elif kind == "__TTITLE__":
                        t_l, t_chip, t_r = payload
                        cx_tt = right_x
                        cx_tt += safe_put(stdscr, right_y + i, cx_tt, t_l, gw, curses.color_pair(C_LINE))
                        cx_tt += safe_put(stdscr, right_y + i, cx_tt, t_chip, max(0, right_x + gw - cx_tt), curses.color_pair(C_TEXT) | curses.A_BOLD)
                        safe_put(stdscr, right_y + i, cx_tt, t_r, max(0, right_x + gw - cx_tt), curses.color_pair(C_LINE))
                    elif kind == "__TROW__":
                        cells, widths, vbar, is_hdr = payload
                        cx_t = right_x
                        cx_t += safe_put(stdscr, right_y + i, cx_t, vbar, 1, curses.color_pair(C_LINE))
                        for ci, cw in enumerate(widths):
                            val = cells[ci] if ci < len(cells) else ""
                            cell_txt = " " + pad_w(truncate_w(val, cw), cw) + " "
                            if is_hdr:
                                attr_t = curses.color_pair(C_MUTED) | curses.A_BOLD
                            elif ci == 0:
                                attr_t = curses.color_pair(C_SUB)
                            elif ci == 1:
                                if "complete" in val or "configured (gdrive:)" in val:
                                    attr_t = curses.color_pair(C_GREEN)
                                elif "not installed" in val:
                                    attr_t = curses.color_pair(C_RED)
                                elif "not configured" in val or "SKIP_SYNC=1" in val or "NO_DELETE=1" in val:
                                    attr_t = curses.color_pair(C_AMBER)
                                else:
                                    attr_t = curses.color_pair(C_TEXT) | curses.A_BOLD
                            else:
                                attr_t = curses.color_pair(C_MUTED)
                            cx_t += safe_put(stdscr, right_y + i, cx_t, cell_txt, cw + 2, attr_t)
                            cx_t += safe_put(stdscr, right_y + i, cx_t, vbar, 1, curses.color_pair(C_LINE))
                    elif kind:
                        safe_put(stdscr, right_y + i, right_x, kind, gw, payload)

                if len(g_rows) > right_h:
                    sb_x = right_x + right_w - 1
                    thumb_h = max(1, int(right_h * right_h / len(g_rows)))
                    thumb_y = int((right_h - thumb_h) * (guide_scroll / max(1, max_gs)))
                    for i in range(right_h):
                        if thumb_y <= i < thumb_y + thumb_h:
                            safe_put(stdscr, right_y + i, sb_x, "┃", 1, curses.color_pair(C_CORAL))
                        else:
                            safe_put(stdscr, right_y + i, sb_x, "│", 1, curses.color_pair(C_LINE))

            # ── 3. COMMAND CODE ROUNDED COMPOSER BOX + QUIET STATUSLINE ─
            if pending_confirm is not None:
                box_border = curses.color_pair(C_RED)
            elif pending_input is not None or pending_picker is not None or st.filtering:
                box_border = curses.color_pair(C_CORAL)
            else:
                box_border = curses.color_pair(C_LINE)
            safe_put(stdscr, comp_top_y, mx, "╭" + "─" * max(0, uw - 2) + "╮", uw, box_border)
            safe_put(stdscr, prompt_y, mx, "│", 1, box_border)
            safe_put(stdscr, prompt_y, mx + uw - 1, "│", 1, box_border)
            safe_put(stdscr, comp_bot_y, mx, "╰" + "─" * max(0, uw - 2) + "╯", uw, box_border)

            in_x = mx + 2
            in_w = max(8, uw - 4)
            if pending_confirm is not None:
                c_right = "[y] run inline  ·  [n/esc] cancel"
                safe_put(stdscr, prompt_y, in_x, "▲ ", 2, curses.color_pair(C_RED) | curses.A_BOLD)
                safe_put(stdscr, prompt_y, in_x + 2, pending_confirm["prompt"], max(6, in_w - disp_width(c_right) - 4), curses.color_pair(C_TEXT) | curses.A_BOLD)
                if in_w > disp_width(c_right) + 12:
                    safe_put(stdscr, prompt_y, in_x + in_w - disp_width(c_right), c_right, disp_width(c_right), curses.color_pair(C_RED) | curses.A_BOLD)
            elif pending_input is not None:
                i_right = "⏎ submit · esc cancel"
                pfx = f"❯ {pending_input['label']}: "
                pw = disp_width(pfx)
                safe_put(stdscr, prompt_y, in_x, pfx, min(in_w, pw), curses.color_pair(C_CORAL) | curses.A_BOLD)
                _rv = pending_input["value"]
                val_disp = ("•" * len(_rv) if pending_input.get("secret") else _rv) + "▌"
                avail = max(4, in_w - pw - disp_width(i_right) - 2)
                if disp_width(val_disp) > avail:
                    val_disp = val_disp[-(avail):]
                safe_put(stdscr, prompt_y, in_x + pw, val_disp, avail, curses.color_pair(C_TEXT) | curses.A_BOLD)
                if in_w > pw + disp_width(i_right) + 8:
                    safe_put(stdscr, prompt_y, in_x + in_w - disp_width(i_right), i_right, disp_width(i_right), curses.color_pair(C_MUTED))
            elif pending_picker is not None:
                safe_put(stdscr, prompt_y, in_x, "❯ ", 2, curses.color_pair(C_CORAL) | curses.A_BOLD)
                pk_hint = f"{pending_picker.get('title', 'Select')}  ·  ↑↓ move · ⏎ choose · click row · esc back"
                safe_put(stdscr, prompt_y, in_x + 2, truncate_w(pk_hint, in_w - 2), in_w - 2, curses.color_pair(C_SUB))
            elif st.filtering or st.query:
                safe_put(stdscr, prompt_y, in_x, "❯ /", 3, curses.color_pair(C_CORAL) | curses.A_BOLD)
                q_disp = st.query + ("▌" if st.filtering else "")
                match_txt = f"{len(selectable)} matches · esc clear · ⏎ run"
                safe_put(stdscr, prompt_y, in_x + 3, q_disp, max(4, in_w - disp_width(match_txt) - 5), curses.color_pair(C_TEXT) | curses.A_BOLD)
                if in_w > disp_width(match_txt) + 12:
                    safe_put(stdscr, prompt_y, in_x + in_w - disp_width(match_txt), match_txt, disp_width(match_txt), curses.color_pair(C_MUTED))
            elif streamer.active:
                extra_w = " · w raw/clean" if streamer.is_build_log else ""
                safe_put(stdscr, prompt_y, in_x, "❯ ", 2, curses.color_pair(C_CORAL) | curses.A_BOLD)
                l_hint = f"drag copy · y all · z zoom{extra_w} · ↑↓ scroll · f follow · x stop · c close"
                safe_put(stdscr, prompt_y, in_x + 2, l_hint, in_w - 2, curses.color_pair(C_MUTED))
            else:
                safe_put(stdscr, prompt_y, in_x, "❯ ", 2, curses.color_pair(C_CORAL) | curses.A_BOLD)
                sel_lbl = cur_item["label"] if cur_item else "—"
                p_left = f"⏎ {sel_lbl} · / find · c config" if in_w < 68 else f"⏎ run '{sel_lbl}'   ·   / search   ·   c config   ·   ? help"
                p_right = "tab section · space done · q quit"
                safe_put(stdscr, prompt_y, in_x + 2, p_left, max(8, in_w - disp_width(p_right) - 4), curses.color_pair(C_SUB))
                if in_w > disp_width(p_right) + 22:
                    safe_put(stdscr, prompt_y, in_x + in_w - disp_width(p_right), p_right, disp_width(p_right), curses.color_pair(C_MUTED))

            # Quiet monochrome bottom /statusline
            s_right_parts = [
                (f"g {st.theme_name}", C_CORAL),
                (" · ", C_LINE),
                (f"v {st.layout_label}", C_BLUE),
                (" · ", C_LINE),
                (f"steps {st.core_done_count()}/6  ", C_GREEN if st.core_done_count() == 6 else C_TEAL),
            ]
            s_right_w = sum(disp_width(t) for t, _ in s_right_parts)
            s_left_parts = [
                ("  ", C_MUTED),
                (st.profile["name"], C_GREEN),
                (" · ", C_LINE),
                (f"jobs {st.sync_jobs}", C_BLUE),
                (" · ", C_LINE),
                (st.tag, C_PURPLE),
                (" · ", C_LINE),
                (f"skip-sync {'on' if st.skip_sync else 'off'}", C_AMBER if st.skip_sync else C_MUTED),
                (" · ", C_LINE),
                (f"auto-del {'off' if st.no_delete else 'on'}", C_AMBER if st.no_delete else C_GREEN),
            ]
            sx = mx
            max_sx = mx + max(8, uw - s_right_w - 2)
            for txt_s, col_s in s_left_parts:
                if sx >= max_sx:
                    break
                sx += safe_put(stdscr, status_y, sx, txt_s, max_sx - sx, curses.color_pair(col_s))
            if uw > s_right_w + 12:
                rx = mx + uw - s_right_w
                for txt_s, col_s in s_right_parts:
                    rx += safe_put(stdscr, status_y, rx, txt_s, max(0, mx + uw - rx), curses.color_pair(col_s))

            if active_modal == "config":
                draw_config_modal(stdscr, h, w, st, cfg_sel)
            elif active_modal == "help":
                draw_help_modal(stdscr, h, w)
            elif active_modal == "pipeline_launch":
                draw_pipeline_modal(stdscr, h, w, st, pl_sel, test_mode=bool(pending_modal_action and pending_modal_action.get("test_mode")))
            elif active_modal == "e2b_launch":
                draw_e2b_modal(stdscr, h, w, st, pl_sel)

            stdscr.noutrefresh()
            curses.doupdate()
            _last_draw_ts = time.monotonic()

            # ── 4. INPUT HANDLING ─────────────────────────────────────────
            key = -1
            while True:
                _wait_anim = streamer.running or (pending_picker is not None and bool(pending_picker.get("loading")))
                stdscr.timeout(30 if _wait_anim else 250)
                try:
                    key = stdscr.getch()
                except KeyboardInterrupt:
                    key = -2
                    break
                if key != -1:
                    break
                now_w = time.monotonic()
                if streamer.version_token() != last_stream_ver:
                    if (now_w - _last_draw_ts) >= 0.030:
                        break
                    continue
                if not _wait_anim:
                    continue
                if (now_w - last_spin_ts) >= 0.14:
                    break
            if key == -2:
                break
            if key == -1:
                continue
            need_redraw = True
            if key == curses.KEY_RESIZE:
                continue

            if pending_picker is not None:
                pk = pending_picker
                p_items = pk.get("items") or []
                if key in (27, ord("q"), ord("Q")):
                    pending_picker = None
                elif pk.get("loading"):
                    pass
                elif pk.get("error"):
                    if key in (curses.KEY_ENTER, 10, 13, ord(" ")):
                        pending_picker = None
                elif p_items:
                    if key in (curses.KEY_UP, ord("k")):
                        pk["sel"] = (pk.get("sel", 0) - 1) % len(p_items)
                    elif key in (curses.KEY_DOWN, ord("j")):
                        pk["sel"] = (pk.get("sel", 0) + 1) % len(p_items)
                    elif key == curses.KEY_PPAGE:
                        pk["sel"] = max(0, pk.get("sel", 0) - 6)
                    elif key == curses.KEY_NPAGE:
                        pk["sel"] = min(len(p_items) - 1, pk.get("sel", 0) + 6)
                    elif key == curses.KEY_HOME:
                        pk["sel"] = 0
                    elif key == curses.KEY_END:
                        pk["sel"] = len(p_items) - 1
                    elif key == curses.KEY_MOUSE:
                        try:
                            _, mx_c, my_c, _, bstate = curses.getmouse()
                            if bstate & curses.BUTTON4_PRESSED:
                                pk["sel"] = max(0, pk.get("sel", 0) - 1)
                            elif bstate & getattr(curses, "BUTTON5_PRESSED", 0):
                                pk["sel"] = min(len(p_items) - 1, pk.get("sel", 0) + 1)
                            elif bstate & (curses.BUTTON1_CLICKED | curses.BUTTON1_PRESSED | curses.BUTTON1_DOUBLE_CLICKED):
                                geom = pk.get("_geom")
                                if geom:
                                    gy, gx, gh, gw = geom
                                    if gy <= my_c < gy + gh and gx <= mx_c < gx + gw:
                                        clicked_idx = int(pk.get("scroll", 0)) + (my_c - gy)
                                        if 0 <= clicked_idx < len(p_items):
                                            if clicked_idx == pk.get("sel", 0) or (bstate & curses.BUTTON1_DOUBLE_CLICKED):
                                                chosen_item = p_items[clicked_idx]
                                                cb = pk.get("on_select")
                                                pending_picker = None
                                                if cb:
                                                    _safe_invoke(pk.get("title", "Picker"), cb, chosen_item)
                                                    if streamer.running or streamer.active:
                                                        focus = "right"
                                            else:
                                                pk["sel"] = clicked_idx
                        except curses.error:
                            pass
                    elif key in (curses.KEY_ENTER, 10, 13):
                        chosen_item = p_items[max(0, min(pk.get("sel", 0), len(p_items) - 1))]
                        cb = pk.get("on_select")
                        pending_picker = None
                        if cb:
                            _safe_invoke(pk.get("title", "Picker"), cb, chosen_item)
                            if streamer.running or streamer.active:
                                focus = "right"
                continue

            if active_modal == "help":
                if key in (27, ord("?"), ord("q"), ord("Q"), curses.KEY_ENTER, 10, 13, ord(" ")):
                    active_modal = None
                continue

            if active_modal == "config":
                n_cfg = len(_config_modal_items(st))
                if key in (27, ord("c"), ord("C"), ord("q"), ord("Q")):
                    active_modal = None
                elif key in (curses.KEY_UP, ord("k")):
                    cfg_sel = (cfg_sel - 1) % n_cfg
                elif key in (curses.KEY_DOWN, ord("j")):
                    cfg_sel = (cfg_sel + 1) % n_cfg
                elif key in (curses.KEY_ENTER, 10, 13, ord(" ")):
                    if cfg_sel == 0:
                        st.profile_idx = (st.profile_idx + 1) % len(PROFILES)
                    elif cfg_sel == 1:
                        active_modal = None
                        def _set_tag_m(v: str) -> None:
                            v = v.strip()
                            st.tag = v if (v and v.lower() != "auto") else "auto"
                        pending_input = {"label": "Release TAG (auto = completion date)", "value": st.tag, "on_submit": _set_tag_m, "focus_right": False}
                    elif cfg_sel == 2:
                        st.skip_sync = not st.skip_sync
                    elif cfg_sel == 3:
                        active_modal = None
                        def _set_jobs_m(v: str) -> None:
                            v = v.strip()
                            if v.isdigit() and int(v) > 0:
                                st.sync_jobs = v
                        pending_input = {"label": "SYNC_JOBS", "value": st.sync_jobs, "on_submit": _set_jobs_m, "focus_right": False}
                    elif cfg_sel == 4:
                        st.with_vanilla = not st.with_vanilla
                    elif cfg_sel == 5:
                        st.no_delete = not st.no_delete
                    elif cfg_sel == 6:
                        st.no_release = not st.no_release
                    elif cfg_sel == 7:
                        st.no_ota = not st.no_ota
                    elif cfg_sel == 8:
                        st.theme_idx = (st.theme_idx + 1) % len(THEMES)
                        init_theme(st.theme_idx)
                        save_prefs(st.theme_idx, st.layout_idx, st.done_steps)
                    elif cfg_sel == 9:
                        st.layout_idx = (st.layout_idx + 1) % len(LAYOUTS)
                        save_prefs(st.theme_idx, st.layout_idx, st.done_steps)
                    elif cfg_sel == 10:
                        st.reset_steps()
                    elif cfg_sel == 11:
                        st.nvme_fallback = not st.nvme_fallback
                continue

            if active_modal == "e2b_launch":
                n_e2b = len(_e2b_modal_items(st))
                def _launch_e2b_modal() -> None:
                    nonlocal active_modal, pending_modal_action, focus
                    act = pending_modal_action
                    active_modal = None
                    pending_modal_action = None
                    if act is not None:
                        lbl = act.get("label", "Mainline Kernel (E2B)")
                        streamer.active_action = lbl
                        _safe_invoke(lbl, act["fn"])
                        focus = "right"
                if key in (27, ord("q"), ord("Q"), ord("n"), ord("N")):
                    active_modal = None
                    pending_modal_action = None
                elif key in (curses.KEY_UP, ord("k")):
                    pl_sel = (pl_sel - 1) % n_e2b
                elif key in (curses.KEY_DOWN, ord("j")):
                    pl_sel = (pl_sel + 1) % n_e2b
                elif key in (ord("p"), ord("P")):
                    st.e2b_preset_idx = (st.e2b_preset_idx + 1) % len(E2B_PRESETS)
                elif key in (ord("m"), ord("M")):
                    st.e2b_mode = "android" if st.e2b_mode == "test-boot" else "test-boot"
                elif key in (ord("r"), ord("R")):
                    st.e2b_fresh = not st.e2b_fresh
                elif key in (ord("t"), ord("T")):
                    st.e2b_rebuild_tmpl = not st.e2b_rebuild_tmpl
                elif key in (ord("y"), ord("Y"), ord("g"), ord("G")):
                    _launch_e2b_modal()
                elif key in (curses.KEY_ENTER, 10, 13, ord(" ")):
                    if pl_sel == 0:
                        st.e2b_preset_idx = (st.e2b_preset_idx + 1) % len(E2B_PRESETS)
                    elif pl_sel == 1:
                        st.e2b_mode = "android" if st.e2b_mode == "test-boot" else "test-boot"
                    elif pl_sel == 2:
                        st.e2b_fresh = not st.e2b_fresh
                    elif pl_sel == 3:
                        st.e2b_rebuild_tmpl = not st.e2b_rebuild_tmpl
                    elif pl_sel == 4:
                        _launch_e2b_modal()
                continue

            if active_modal == "pipeline_launch":
                n_pl = len(_pipeline_modal_items(st))
                def _cycle_backup() -> None:
                    order = ("full", "minimal", "off")
                    st.backup_mode = order[(order.index(st.backup_mode) + 1) % len(order)] if st.backup_mode in order else "full"
                def _launch_pl() -> None:
                    nonlocal active_modal, pending_modal_action, focus
                    act = pending_modal_action
                    active_modal = None
                    pending_modal_action = None
                    if act is not None:
                        lbl = act.get("label", "Full Pipeline")
                        streamer.active_action = lbl
                        _safe_invoke(lbl, act["fn"])
                        focus = "right"
                if key in (27, ord("q"), ord("Q"), ord("n"), ord("N")):
                    active_modal = None
                    pending_modal_action = None
                elif key in (curses.KEY_UP, ord("k")):
                    pl_sel = (pl_sel - 1) % n_pl
                elif key in (curses.KEY_DOWN, ord("j")):
                    pl_sel = (pl_sel + 1) % n_pl
                elif key in (ord("s"), ord("S")):
                    st.skip_sync = not st.skip_sync
                elif key in (ord("r"), ord("R")):
                    st.auto_restore = not st.auto_restore
                elif key in (ord("a"), ord("A")):
                    st.with_vanilla = not st.with_vanilla
                elif key in (ord("b"), ord("B")):
                    _cycle_backup()
                elif key in (ord("d"), ord("D")):
                    st.no_delete = not st.no_delete
                elif key in (ord("u"), ord("U")):
                    st.nvme_fallback = not st.nvme_fallback
                elif key in (ord("y"), ord("Y"), ord("g"), ord("G")):
                    _launch_pl()
                elif key in (curses.KEY_ENTER, 10, 13, ord(" ")):
                    if pl_sel == 0:
                        st.skip_sync = not st.skip_sync
                    elif pl_sel == 1:
                        st.auto_restore = not st.auto_restore
                    elif pl_sel == 2:
                        st.with_vanilla = not st.with_vanilla
                    elif pl_sel == 3:
                        _cycle_backup()
                    elif pl_sel == 4:
                        st.no_delete = not st.no_delete
                    elif pl_sel == 5:
                        st.nvme_fallback = not st.nvme_fallback
                    elif pl_sel == 6:
                        _launch_pl()
                continue

            if pending_confirm is not None:
                if key in (ord("y"), ord("Y")):
                    fn_run = pending_confirm["fn"]
                    act_lbl = pending_confirm.get("action_label", "")
                    pending_confirm = None
                    if act_lbl:
                        streamer.active_action = act_lbl
                    _safe_invoke(act_lbl or "Confirmed Action", fn_run)
                    focus = "right"
                elif key in (ord("n"), ord("N"), 27):
                    pending_confirm = None
                continue

            if pending_input is not None:
                if key == 27:
                    pending_input = None
                elif key in (curses.KEY_ENTER, 10, 13):
                    val = pending_input["value"]
                    cb = pending_input["on_submit"]
                    want_focus = pending_input.get("focus_right", True)
                    inp_lbl = pending_input.get("label", "Input")
                    pending_input = None
                    _safe_invoke(inp_lbl, cb, val)
                    if want_focus or streamer.active:
                        focus = "right"
                elif key in (curses.KEY_BACKSPACE, 127, 8):
                    pending_input["value"] = pending_input["value"][:-1]
                elif key == 21:  # Ctrl+U clear
                    pending_input["value"] = ""
                elif 32 <= key <= 126:
                    pending_input["value"] += chr(key)
                continue

            if st.filtering:
                if key == 27:
                    st.filtering = False
                    st.query = ""
                    sel_pos = 0
                elif key in (curses.KEY_ENTER, 10, 13):
                    st.filtering = False
                    if cur_item is not None:
                        if cur_item.get("input"):
                            inp = cur_item["input"]
                            pending_input = {"label": inp["label"], "value": inp.get("default", ""), "on_submit": inp["on_submit"], "focus_right": True}
                        elif cur_item.get("modal"):
                            active_modal = cur_item["modal"]
                            pl_sel = 0
                            pending_modal_action = cur_item
                        elif cur_item.get("confirm"):
                            pending_confirm = {"prompt": cur_item["confirm"], "fn": cur_item["fn"], "action_label": cur_item.get("label", "")}
                        elif cur_item.get("inline"):
                            streamer.active_action = cur_item.get("label", "")
                            _safe_invoke(cur_item.get("label", "Action"), cur_item["fn"])
                            focus = "right"
                        else:
                            set_drag_tracking(False)
                            curses.endwin()
                            try:
                                _safe_invoke(cur_item.get("label", "Action"), cur_item["fn"])
                            finally:
                                stdscr.clear()
                                stdscr.noutrefresh()
                                curses.doupdate()
                                if mouse_on:
                                    set_drag_tracking(True)
                elif key in (curses.KEY_BACKSPACE, 127, 8):
                    st.query = st.query[:-1]
                    sel_pos = 0
                elif key == curses.KEY_UP and selectable:
                    sel_pos = (sel_pos - 1) % len(selectable)
                elif key == curses.KEY_DOWN and selectable:
                    sel_pos = (sel_pos + 1) % len(selectable)
                elif 32 <= key <= 126:
                    st.query += chr(key)
                    sel_pos = 0
                continue

            if key == ord("?"):
                active_modal = "help"
                continue
            if key in (ord("c"), ord("C")) and not streamer.active:
                active_modal = "config"
                continue
            if key in (ord("q"), ord("Q")):
                break
            elif key == 27:
                if st.query:
                    st.query = ""
                    sel_pos = 0
                elif drag_start is not None:
                    dragging = False
                    drag_start = drag_end = None
                elif streamer.active:
                    streamer.close()
                    zoomed = False
                    focus = "left"
                else:
                    break
            elif key == curses.KEY_MOUSE:
                try:
                    _, mx_ev, my_ev, _, bstate = curses.getmouse()
                except curses.error:
                    continue
                up_ev = bool(bstate & getattr(curses, "BUTTON4_PRESSED", 0))
                dn_ev = bool(bstate & getattr(curses, "BUTTON5_PRESSED", 0))
                pressed = bool(bstate & (curses.BUTTON1_PRESSED | curses.BUTTON1_CLICKED))
                released = bool(bstate & (curses.BUTTON1_RELEASED | curses.BUTTON1_CLICKED))
                in_right = (zoomed and streamer.active) or ((mx_ev >= right_x) if wide else (my_ev >= right_y))

                if up_ev or dn_ev:
                    steps = 1 + _drain_mouse_wheel(up_ev)
                    dragging = False
                    drag_start = drag_end = None
                    if in_right:
                        if streamer.active:
                            streamer.scroll((3 * steps) if up_ev else (-3 * steps))
                        else:
                            guide_scroll = max(0, guide_scroll - 2 * steps) if up_ev else (guide_scroll + 2 * steps)
                    elif selectable:
                        sel_pos = (sel_pos - steps) % len(selectable) if up_ev else (sel_pos + steps) % len(selectable)
                    continue

                if pressed:
                    hit_hdr = None
                    for hb_name, (hbr, hbx0, hbx1) in hdr_btns.items():
                        if my_ev == hbr and hbx0 <= mx_ev <= hbx1:
                            hit_hdr = hb_name
                            break
                    if hit_hdr == "theme":
                        st.theme_idx = (st.theme_idx + 1) % len(THEMES)
                        init_theme(st.theme_idx)
                        save_prefs(st.theme_idx, st.layout_idx, st.done_steps)
                        continue
                    elif hit_hdr == "layout":
                        st.layout_idx = (st.layout_idx + 1) % len(LAYOUTS)
                        save_prefs(st.theme_idx, st.layout_idx, st.done_steps)
                        continue
                    elif hit_hdr == "rclone":
                        st.refresh_health()
                        streamer.start("Rclone & Drive Status", ["tools/cloud.sh", "rclone-status"])
                        continue
                    elif hit_hdr == "gh":
                        st.refresh_health()
                        streamer.start("GitHub Token Check", ["tools/cloud.sh", "gh-check"])
                        continue
                    elif hit_hdr == "ssh":
                        ssh_mgr.reconnect_async()
                        continue
                    elif hit_hdr and hit_hdr.startswith("tab:"):
                        st.tab_idx = int(hit_hdr.split(":", 1)[1]) % len(SPRINT_TABS)
                        target_tab = SPRINT_TABS[st.tab_idx]["id"]
                        st.query = ""
                        st.filtering = False
                        menu = build_menu(st, streamer)
                        selectable = [i for i, item in enumerate(menu) if item["type"] == "ACTION"]
                        sel_pos_by_midx = {mi: sp for sp, mi in enumerate(selectable)}
                        _cached_sig = st.menu_sig()
                        sel_pos = next((sp for sp, mi in enumerate(selectable) if menu[mi].get("tab") == target_tab), 0)
                        guide_scroll = 0
                        focus = "left"
                        continue

                if pressed and streamer.active:
                    hit_btn = None
                    for b_name, (br, bx0, bx1) in log_meta.get("buttons", {}).items():
                        if my_ev == br and bx0 <= mx_ev <= bx1:
                            hit_btn = b_name
                            break
                    if hit_btn == "copy":
                        if streamer.copy_all():
                            stdscr.clearok(True)
                        dragging = False
                        drag_start = drag_end = None
                        continue
                    elif hit_btn == "raw_toggle":
                        toggle_build_log_mode()
                        dragging = False
                        drag_start = drag_end = None
                        continue
                    elif hit_btn == "zoom":
                        zoomed = not zoomed
                        dragging = False
                        drag_start = drag_end = None
                        continue
                    elif hit_btn == "close":
                        streamer.close()
                        zoomed = False
                        focus = "left"
                        dragging = False
                        drag_start = drag_end = None
                        continue

                in_log_box = (
                    streamer.active
                    and log_meta["log_h"] > 0
                    and log_meta["log_y"] <= my_ev < log_meta["log_y"] + log_meta["log_h"]
                    and mx_ev >= log_meta["log_x"]
                )
                if streamer.active and (in_log_box or dragging):
                    max_r = max(0, len(log_meta["visible"]) - 1)
                    rel_r = max(0, min(max_r, my_ev - log_meta["log_y"]))
                    rel_c = max(0, min(log_meta["text_w"], mx_ev - log_meta["log_x"]))
                    if pressed and in_log_box:
                        focus = "right"
                        dragging = True
                        drag_start = (rel_r, rel_c)
                        drag_end = (rel_r, rel_c)
                    elif dragging:
                        drag_end = (rel_r, rel_c)
                    if released and dragging and drag_start is not None and drag_end is not None:
                        dragging = False
                        sel_txt = extract_selection(log_meta["visible"], drag_start, drag_end)
                        if sel_txt.strip():
                            if streamer.copy_selection(sel_txt):
                                stdscr.clearok(True)
                    continue

                if pressed and not in_right and my_ev in menu_row_map:
                    focus = "left"
                    sel_pos = menu_row_map[my_ev]
            elif key in (curses.KEY_RIGHT, ord("l")):
                st.tab_idx = (st.tab_idx + 1) % len(SPRINT_TABS)
                target_tab = SPRINT_TABS[st.tab_idx]["id"]
                st.query = ""
                menu = build_menu(st, streamer)
                selectable = [i for i, item in enumerate(menu) if item["type"] == "ACTION"]
                _cached_sig = st.menu_sig()
                sel_pos = next((sp for sp, mi in enumerate(selectable) if menu[mi].get("tab") == target_tab), 0)
                guide_scroll = 0
                focus = "left"
            elif key in (curses.KEY_LEFT, ord("h")):
                st.tab_idx = (st.tab_idx - 1) % len(SPRINT_TABS)
                target_tab = SPRINT_TABS[st.tab_idx]["id"]
                st.query = ""
                menu = build_menu(st, streamer)
                selectable = [i for i, item in enumerate(menu) if item["type"] == "ACTION"]
                _cached_sig = st.menu_sig()
                sel_pos = next((sp for sp, mi in enumerate(selectable) if menu[mi].get("tab") == target_tab), 0)
                guide_scroll = 0
                focus = "left"
            elif key == ord("/"):
                st.filtering = True
                focus = "left"
                sel_pos = 0
            elif streamer.active and key in (ord("x"), ord("X")):
                streamer.stop()
            elif streamer.active and key in (ord("c"), ord("C")):
                streamer.close()
                zoomed = False
                focus = "left"
                dragging = False
                drag_start = drag_end = None
            elif streamer.active and key in (ord("f"), ord("F")):
                streamer.toggle_follow()
            elif streamer.active and key in (ord("y"), ord("Y")):
                if streamer.copy_all():
                    stdscr.clearok(True)
            elif streamer.active and key in (ord("z"), ord("Z")):
                zoomed = not zoomed
            elif streamer.active and streamer.is_build_log and key in (ord("w"), ord("W")):
                toggle_build_log_mode()
            elif key in (ord("m"), ord("M")):
                mouse_on = not mouse_on
                dragging = False
                drag_start = drag_end = None
                try:
                    curses.mousemask((curses.ALL_MOUSE_EVENTS | getattr(curses, "REPORT_MOUSE_POSITION", 0)) if mouse_on else 0)
                    set_drag_tracking(mouse_on)
                except Exception:
                    pass
            elif key == ord("["):
                steps = 8 * (1 + _drain_repeat((ord("["),)))
                if streamer.active:
                    streamer.scroll(steps)
                else:
                    guide_scroll = max(0, guide_scroll - steps)
            elif key == ord("]"):
                steps = 8 * (1 + _drain_repeat((ord("]"),)))
                if streamer.active:
                    streamer.scroll(-steps)
                else:
                    guide_scroll += steps
            elif key in (curses.KEY_UP, ord("k")):
                steps = 1 + _drain_repeat((curses.KEY_UP, ord("k")))
                if focus == "right":
                    if streamer.active:
                        streamer.scroll(steps)
                    else:
                        guide_scroll = max(0, guide_scroll - steps)
                elif selectable:
                    sel_pos = (sel_pos - steps) % len(selectable)
            elif key in (curses.KEY_DOWN, ord("j")):
                steps = 1 + _drain_repeat((curses.KEY_DOWN, ord("j")))
                if focus == "right":
                    if streamer.active:
                        streamer.scroll(-steps)
                    else:
                        guide_scroll += steps
                elif selectable:
                    sel_pos = (sel_pos + steps) % len(selectable)
            elif ord("1") <= key <= ord("5"):
                st.tab_idx = (key - ord("1")) % len(SPRINT_TABS)
                target_tab = SPRINT_TABS[st.tab_idx]["id"]
                st.query = ""
                menu = build_menu(st, streamer)
                selectable = [i for i, item in enumerate(menu) if item["type"] == "ACTION"]
                _cached_sig = st.menu_sig()
                sel_pos = next((sp for sp, mi in enumerate(selectable) if menu[mi].get("tab") == target_tab), 0)
                guide_scroll = 0
                focus = "left"
            elif key == 9:
                if selectable:
                    sel_pos = jump_category(menu, selectable, sel_pos, 1)
                guide_scroll = 0
                focus = "left"
            elif key == curses.KEY_BTAB:
                if selectable:
                    sel_pos = jump_category(menu, selectable, sel_pos, -1)
                guide_scroll = 0
                focus = "left"
            elif key == curses.KEY_PPAGE:
                if focus == "right":
                    if streamer.active:
                        streamer.scroll(max(3, right_h - 4))
                    else:
                        guide_scroll = max(0, guide_scroll - max(3, right_h - 2))
                elif selectable:
                    sel_pos = max(0, sel_pos - 5)
            elif key == curses.KEY_NPAGE:
                if focus == "right":
                    if streamer.active:
                        streamer.scroll(-max(3, right_h - 4))
                    else:
                        guide_scroll += max(3, right_h - 2)
                elif selectable:
                    sel_pos = min(len(selectable) - 1, sel_pos + 5)
            elif key == curses.KEY_HOME:
                if focus == "right":
                    if streamer.active:
                        streamer.scroll_to_top()
                    else:
                        guide_scroll = 0
                elif selectable:
                    sel_pos = 0
            elif key == curses.KEY_END:
                if focus == "right":
                    if streamer.active:
                        streamer.scroll_to_bottom()
                    else:
                        guide_scroll = 9999
                elif selectable:
                    sel_pos = len(selectable) - 1
            elif key in (ord("a"), ord("A")):
                st.with_vanilla = not st.with_vanilla
            elif key in (ord("p"), ord("P")):
                st.profile_idx = (st.profile_idx + 1) % len(PROFILES)
            elif key in (ord("s"), ord("S")):
                st.skip_sync = not st.skip_sync
            elif key in (ord("r"), ord("R")):
                st.no_release = not st.no_release
            elif key in (ord("o"), ord("O")):
                st.no_ota = not st.no_ota
            elif key in (ord("d"), ord("D")):
                st.no_delete = not st.no_delete
            elif key in (ord("u"), ord("U")):
                st.nvme_fallback = not st.nvme_fallback
            elif key in (ord("n"), ord("N")):
                def _set_jobs(v: str) -> None:
                    v = v.strip()
                    if v.isdigit() and int(v) > 0:
                        st.sync_jobs = v
                pending_input = {"label": "SYNC_JOBS", "value": st.sync_jobs, "on_submit": _set_jobs, "focus_right": False}
            elif key == ord("t"):
                def _set_tag(v: str) -> None:
                    v = v.strip()
                    st.tag = v if (v and v.lower() != "auto") else "auto"
                pending_input = {"label": "Release TAG (auto = completion date)", "value": st.tag, "on_submit": _set_tag, "focus_right": False}
            elif key in (ord("g"), ord("G"), ord("T")):
                st.theme_idx = (st.theme_idx + 1) % len(THEMES)
                init_theme(st.theme_idx)
                save_prefs(st.theme_idx, st.layout_idx, st.done_steps)
            elif key in (ord("v"), ord("V")):
                st.layout_idx = (st.layout_idx + 1) % len(LAYOUTS)
                save_prefs(st.theme_idx, st.layout_idx, st.done_steps)
            elif key == ord(" ") and cur_item is not None and cur_item.get("step"):
                st.toggle_step(cur_item["step"])
            elif key == ord("0"):
                st.reset_steps()
            elif key in (curses.KEY_ENTER, 10, 13) and cur_item is not None:
                if cur_item.get("input"):
                    inp = cur_item["input"]
                    pending_input = {"label": inp["label"], "value": inp.get("default", ""), "on_submit": inp["on_submit"], "focus_right": True}
                elif cur_item.get("modal"):
                    active_modal = cur_item["modal"]
                    pl_sel = 0
                    pending_modal_action = cur_item
                elif cur_item.get("confirm"):
                    pending_confirm = {"prompt": cur_item["confirm"], "fn": cur_item["fn"], "action_label": cur_item.get("label", "")}
                elif cur_item.get("inline"):
                    streamer.active_action = cur_item.get("label", "")
                    _safe_invoke(cur_item.get("label", "Action"), cur_item["fn"])
                    focus = "right"
                else:
                    set_drag_tracking(False)
                    curses.endwin()
                    try:
                        _safe_invoke(cur_item.get("label", "Action"), cur_item["fn"])
                    finally:
                        stdscr.clear()
                        stdscr.noutrefresh()
                        curses.doupdate()
                        if mouse_on:
                            set_drag_tracking(True)
    finally:
        set_drag_tracking(False)
        ssh_mgr.stop()
        streamer.stop()


def main() -> int:
    if "--help" in sys.argv or "-h" in sys.argv:
        print(__doc__.strip())
        return 0
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        print("tools/studio.py requires an interactive terminal (TTY).", file=sys.stderr)
        return 1

    # Ensure terminal drag tracking is always cleaned up on SIGTERM
    def _on_term(_sig, _frame):
        set_drag_tracking(False)
        raise SystemExit(143)

    signal.signal(signal.SIGTERM, _on_term)
    os.environ.setdefault("ESCDELAY", "25")
    try:
        curses.wrapper(tui_main)
    except KeyboardInterrupt:
        set_drag_tracking(False)
    except Exception as exc:
        set_drag_tracking(False)
        print(f"TUI error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())