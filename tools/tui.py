#!/usr/bin/env python3
"""Modern Interactive Terminal UI for the amogus_doha custom ROM build kit.

Zero external dependencies (Python 3 stdlib + curses). Features a 256-color
palette with automatic 8-color fallback, crisp single-cell Unicode icons,
rounded card borders, hero typographic header, syntax-highlighted command
previews, pill status chips, category jumping (Tab), and responsive layout.
"""

import curses
import datetime
import os
import shlex
import subprocess
import sys
import textwrap
import unicodedata
from pathlib import Path

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parent.parent

PROFILES = [
    {
        "name": "Test",
        "short": "test · userdebug",
        "detail": "userdebug · ota/test · DEBLOAT=0",
        "flag": "--test",
        "env": {"OTA_CHANNEL": "test", "DEBLOAT": "0"},
    },
    {
        "name": "Release Standard",
        "short": "standard · user",
        "detail": "user · ota/standard · DEBLOAT=0",
        "flag": "--release",
        "env": {"OTA_CHANNEL": "standard", "DEBLOAT": "0"},
    },
    {
        "name": "Release Debloat",
        "short": "debloat · user",
        "detail": "user · ota/debloat · DEBLOAT=1",
        "flag": "--release",
        "env": {"OTA_CHANNEL": "debloat", "DEBLOAT": "1"},
    },
]

# Crisp 2-line half-block hero wordmark (pure single-width Unicode blocks)
HERO_ART = [
    "▄▀█ █▀▄▀█ █▀█ █▀▀ █ █ █▀   █▀▄ █▀█ █ █ ▄▀█",
    "█▀█ █ ▀ █ █▄█ █▄█ █▄█ ▄█   █▄▀ █▄█ █▀█ █▀█",
]

# Color pair IDs
C_BORDER = 1        # subtle muted border
C_BORDER_HI = 2     # highlighted / active border (sky)
C_ACCENT = 3        # primary accent (sky cyan)
C_LAVENDER = 4      # secondary accent (lavender/purple)
C_GREEN = 5         # success / build / ON
C_AMBER = 6         # warning / backup / tip
C_RED = 7           # danger / destructive
C_TEAL = 8          # device / diagnostics
C_ORANGE = 9        # git / tag
C_TEXT = 10         # bright body text
C_MUTED = 11        # dimmed secondary text
C_SEL_ROW = 12      # selected row (normal)
C_SEL_DANGER = 13   # selected row (danger)
C_SEL_BAR = 14      # selected left accent bar (sky on dark surface)
C_SEL_BAR_RED = 15  # selected left accent bar (red on dark surface)
C_CODE_BG = 16      # code block text on elevated dark bg
C_CODE_ENV = 17     # code block ENV=val
C_CODE_CMD = 18     # code block script/command
C_CODE_FLAG = 19    # code block --flags
C_CODE_PROMPT = 20  # code block $ prompt
C_PILL_SKY = 21     # pill badge: sky
C_PILL_GREEN = 22   # pill badge: green
C_PILL_LAV = 23     # pill badge: lavender
C_PILL_AMBER = 24   # pill badge: amber
C_PILL_RED = 25     # pill badge: red
C_PILL_TEAL = 26    # pill badge: teal
C_PILL_ORANGE = 27  # pill badge: orange
C_PILL_DIM = 28     # pill badge: inactive/off
C_KEYCAP = 29       # footer/setting keycap badge

CAT_STYLE = {
    "VM":      {"icon": "◈", "color": C_ACCENT,   "pill": C_PILL_SKY},
    "BUILD":   {"icon": "⚙", "color": C_GREEN,    "pill": C_PILL_GREEN},
    "RELEASE": {"icon": "❖", "color": C_LAVENDER, "pill": C_PILL_LAV},
    "BACKUP":  {"icon": "↻", "color": C_AMBER,    "pill": C_PILL_AMBER},
    "DEVICE":  {"icon": "◎", "color": C_TEAL,     "pill": C_PILL_TEAL},
    "GIT":     {"icon": "⎇", "color": C_ORANGE,   "pill": C_PILL_ORANGE},
}


def init_theme() -> bool:
    """Initialize rich 256-color Tokyo Night / Catppuccin palette, with 8-color fallback."""
    curses.use_default_colors()
    hi = curses.COLORS >= 256
    if hi:
        bg_sel = 24       # deep electric ocean blue selection
        bg_sel_red = 52   # deep crimson selection for danger actions
        bg_code = 234     # rich dark obsidian code surface
        bg_pill = 236     # dark chip background for inactive toggles
        bg_key = 54       # vivid deep violet keycap background
        c_sky = 45        # #00d7ff electric cyan
        c_neon = 51       # #00ffff bright neon cyan
        c_lav = 171       # #d75fff vibrant orchid/magenta
        c_purp = 135      # #af5fff vivid electric purple
        c_grn = 48        # #00ff87 vibrant neon mint
        c_amb = 220       # #ffd700 vivid gold
        c_red = 197       # #ff005f hot neon crimson
        c_teal = 50       # #00ffd7 electric turquoise
        c_org = 208       # #ff8700 vivid tangerine
        c_txt = 255       # #ffffff crisp pure white
        c_mut = 146       # #afafd7 soft periwinkle muted text
        c_brd = 62        # #5f5fd7 vibrant indigo borders & dividers

        curses.init_pair(C_BORDER,      c_brd,  -1)
        curses.init_pair(C_BORDER_HI,   c_sky,  -1)
        curses.init_pair(C_ACCENT,      c_sky,  -1)
        curses.init_pair(C_LAVENDER,    c_lav,  -1)
        curses.init_pair(C_GREEN,       c_grn,  -1)
        curses.init_pair(C_AMBER,       c_amb,  -1)
        curses.init_pair(C_RED,         c_red,  -1)
        curses.init_pair(C_TEAL,        c_teal, -1)
        curses.init_pair(C_ORANGE,      c_org,  -1)
        curses.init_pair(C_TEXT,        c_txt,  -1)
        curses.init_pair(C_MUTED,       c_mut,  -1)

        curses.init_pair(C_SEL_ROW,     255,    bg_sel)
        curses.init_pair(C_SEL_DANGER,  255,    bg_sel_red)
        curses.init_pair(C_SEL_BAR,     c_neon, bg_sel)
        curses.init_pair(C_SEL_BAR_RED, c_red,  bg_sel_red)

        curses.init_pair(C_CODE_BG,     c_txt,  bg_code)
        curses.init_pair(C_CODE_ENV,    c_amb,  bg_code)
        curses.init_pair(C_CODE_CMD,    c_neon, bg_code)
        curses.init_pair(C_CODE_FLAG,   c_lav,  bg_code)
        curses.init_pair(C_CODE_PROMPT, c_grn,  bg_code)

        curses.init_pair(C_PILL_SKY,    16,     c_sky)
        curses.init_pair(C_PILL_GREEN,  16,     c_grn)
        curses.init_pair(C_PILL_LAV,    16,     c_lav)
        curses.init_pair(C_PILL_AMBER,  16,     c_amb)
        curses.init_pair(C_PILL_RED,    255,    c_red)
        curses.init_pair(C_PILL_TEAL,   16,     c_teal)
        curses.init_pair(C_PILL_ORANGE, 16,     c_org)
        curses.init_pair(C_PILL_DIM,    c_mut,  bg_pill)
        curses.init_pair(C_KEYCAP,      c_neon, bg_key)
    else:
        curses.init_pair(C_BORDER,      curses.COLOR_WHITE,   -1)
        curses.init_pair(C_BORDER_HI,   curses.COLOR_CYAN,    -1)
        curses.init_pair(C_ACCENT,      curses.COLOR_CYAN,    -1)
        curses.init_pair(C_LAVENDER,    curses.COLOR_MAGENTA, -1)
        curses.init_pair(C_GREEN,       curses.COLOR_GREEN,   -1)
        curses.init_pair(C_AMBER,       curses.COLOR_YELLOW,  -1)
        curses.init_pair(C_RED,         curses.COLOR_RED,     -1)
        curses.init_pair(C_TEAL,        curses.COLOR_CYAN,    -1)
        curses.init_pair(C_ORANGE,      curses.COLOR_YELLOW,  -1)
        curses.init_pair(C_TEXT,        curses.COLOR_WHITE,   -1)
        curses.init_pair(C_MUTED,       curses.COLOR_WHITE,   -1)

        curses.init_pair(C_SEL_ROW,     curses.COLOR_BLACK,   curses.COLOR_CYAN)
        curses.init_pair(C_SEL_DANGER,  curses.COLOR_WHITE,   curses.COLOR_RED)
        curses.init_pair(C_SEL_BAR,     curses.COLOR_BLACK,   curses.COLOR_CYAN)
        curses.init_pair(C_SEL_BAR_RED, curses.COLOR_WHITE,   curses.COLOR_RED)

        curses.init_pair(C_CODE_BG,     curses.COLOR_WHITE,   -1)
        curses.init_pair(C_CODE_ENV,    curses.COLOR_YELLOW,  -1)
        curses.init_pair(C_CODE_CMD,    curses.COLOR_CYAN,    -1)
        curses.init_pair(C_CODE_FLAG,   curses.COLOR_MAGENTA, -1)
        curses.init_pair(C_CODE_PROMPT, curses.COLOR_GREEN,   -1)

        curses.init_pair(C_PILL_SKY,    curses.COLOR_BLACK,   curses.COLOR_CYAN)
        curses.init_pair(C_PILL_GREEN,  curses.COLOR_BLACK,   curses.COLOR_GREEN)
        curses.init_pair(C_PILL_LAV,    curses.COLOR_BLACK,   curses.COLOR_MAGENTA)
        curses.init_pair(C_PILL_AMBER,  curses.COLOR_BLACK,   curses.COLOR_YELLOW)
        curses.init_pair(C_PILL_RED,    curses.COLOR_WHITE,   curses.COLOR_RED)
        curses.init_pair(C_PILL_TEAL,   curses.COLOR_BLACK,   curses.COLOR_CYAN)
        curses.init_pair(C_PILL_ORANGE, curses.COLOR_BLACK,   curses.COLOR_YELLOW)
        curses.init_pair(C_PILL_DIM,    curses.COLOR_WHITE,   -1)
        curses.init_pair(C_KEYCAP,      curses.COLOR_BLACK,   curses.COLOR_WHITE)
    return hi


def disp_width(s: str) -> int:
    w = 0
    for ch in s:
        if unicodedata.combining(ch):
            continue
        w += 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
    return w


def truncate_w(s: str, max_w: int) -> str:
    if max_w <= 0:
        return ""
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


def pad_w(s: str, target_w: int) -> str:
    t = truncate_w(s, target_w)
    gap = max(0, target_w - disp_width(t))
    return t + (" " * gap)


def git_branch() -> str:
    try:
        out = subprocess.check_output(
            ["git", "-C", str(ROOT), "rev-parse", "--abbrev-ref", "HEAD"],
            stderr=subprocess.DEVNULL,
            text=True,
        ).strip()
        return out or "detached"
    except Exception:
        return "unknown"


class State:
    def __init__(self) -> None:
        self.profile_idx = 0
        self.sync_jobs = "4"
        self.skip_sync = False
        self.tag = f"crdroid-{datetime.date.today().strftime('%Y%m%d')}"
        self.no_release = False
        self.no_ota = False
        self.no_delete = False
        self.branch = git_branch()

    @property
    def profile(self) -> dict:
        return PROFILES[self.profile_idx]

    def build_env(self) -> dict:
        env = dict(self.profile["env"])
        env["SYNC_JOBS"] = self.sync_jobs
        env["TAG"] = self.tag
        if self.skip_sync:
            env["SKIP_SYNC"] = "1"
        return env

    def finish_env(self) -> dict:
        env = self.build_env()
        if self.no_release:
            env["NO_RELEASE"] = "1"
        if self.no_ota:
            env["NO_OTA"] = "1"
        if self.no_delete:
            env["NO_DELETE"] = "1"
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
) -> None:
    cmd_str = fmt_cmd(argv, extra_env)
    line_bar = "─" * min(72, max(36, len(cmd_str) + 4))
    print(f"\n\033[38;5;45m╭{line_bar}╮\033[0m")
    print(f"\033[38;5;48;1m❯\033[0m \033[38;5;51;1m{cmd_str}\033[0m")
    print(f"\033[38;5;45m╰{line_bar}╯\033[0m\n")
    if confirm:
        try:
            ans = input(f"\033[38;5;197;1m▲ {confirm} [y/N]: \033[0m").strip().lower()
        except (KeyboardInterrupt, EOFError):
            ans = ""
        if ans not in ("y", "yes"):
            print("\033[38;5;244m✕ Cancelled.\033[0m")
            try:
                input("\n\033[38;5;244mPress Enter to return to TUI…\033[0m")
            except (KeyboardInterrupt, EOFError):
                pass
            return
    env = os.environ.copy()
    if extra_env:
        env.update({k: str(v) for k, v in extra_env.items()})
    try:
        rc = subprocess.call(argv, cwd=str(ROOT), env=env)
        if rc == 0:
            print(f"\n\033[38;5;48;1m✓ Completed (exit 0)\033[0m")
        else:
            print(f"\n\033[38;5;197;1m✕ Exited with code {rc}\033[0m")
    except KeyboardInterrupt:
        print("\n\033[38;5;220;1m■ Interrupted\033[0m")
    except FileNotFoundError as exc:
        print(f"\033[38;5;197;1m✕ Error: {exc}\033[0m")
    if pause:
        try:
            input("\n\033[38;5;244mPress Enter to return to TUI…\033[0m")
        except (KeyboardInterrupt, EOFError):
            pass


def prompt_ota(st: State) -> None:
    tag = input(f"\n\033[38;5;51;1mRelease tag\033[0m [{st.tag}]: ").strip() or st.tag
    repo = (
        input("\033[38;5;51;1mGitHub repo\033[0m [ishwar-chandra/amogus_doha_custom_rom]: ").strip()
        or "ishwar-chandra/amogus_doha_custom_rom"
    )
    dry = input("\033[38;5;220;1mDry run first? [Y/n]:\033[0m ").strip().lower()
    argv = ["tools/gcp-build.sh", "ota", tag, repo]
    if dry in ("", "y", "yes"):
        argv.append("--dry-run")
    run_cmd(argv, extra_env=st.build_env())


def prompt_promote(st: State) -> None:
    tag = input(f"\n\033[38;5;51;1mTag to promote (ota/test -> ota/standard)\033[0m [{st.tag}]: ").strip() or st.tag
    dry = input("\033[38;5;220;1mDry run first? [Y/n]:\033[0m ").strip().lower()
    argv = ["tools/gcp-build.sh", "promote", tag]
    if dry in ("", "y", "yes"):
        argv.append("--dry-run")
    run_cmd(argv)


def prompt_bugreport() -> None:
    path = input("\n\033[38;5;51;1mPath to bugreport (.zip or .txt):\033[0m ").strip()
    if not path:
        print("\033[38;5;244m✕ Cancelled.\033[0m")
        input("\n\033[38;5;244mPress Enter to return to TUI…\033[0m")
        return
    area = input("\033[38;5;51;1mArea filter\033[0m (blank=all, or diagnostics/selinux/thermal/panics): ").strip()
    argv = ["tools/bugreport-scan.py"]
    if area:
        argv.extend(["--area", area])
    argv.append(os.path.expanduser(path))
    run_cmd(argv)


def quick_commit(st: State) -> None:
    print("\n\033[38;5;215;1m⎇  git status -s\033[0m")
    subprocess.call(["git", "-C", str(ROOT), "status", "-s"])
    try:
        msg = input("\n\033[38;5;51;1mCommit message\033[0m (blank to cancel): ").strip()
    except (KeyboardInterrupt, EOFError):
        msg = ""
    if not msg:
        print("\033[38;5;244m✕ Cancelled.\033[0m")
        try:
            input("\n\033[38;5;244mPress Enter to return to TUI…\033[0m")
        except (KeyboardInterrupt, EOFError):
            pass
        return
    run_cmd(["bash", "-c", f"git add -A && git commit -m {shlex.quote(msg)} && git push"])
    st.branch = git_branch()


def build_menu(st: State) -> list:
    b_env = st.build_env()
    f_env = st.finish_env()
    return [
        {"type": "HEADER", "cat": "VM", "icon": "◈", "label": "VM & ENVIRONMENT"},
        {
            "type": "ACTION",
            "cat": "VM",
            "icon": "+",
            "label": "Create GCP VM",
            "desc": "Provisions a new GCP compute instance (default n2-custom-12-49152) with two 375 GB local NVMe SSDs.",
            "tip": "Run this once at the start of a build session, then run Setup GCP VM.",
            "cmd": fmt_cmd(["tools/gcp-build.sh", "create"]),
            "danger": False,
            "fn": lambda: run_cmd(["tools/gcp-build.sh", "create"]),
        },
        {
            "type": "ACTION",
            "cat": "VM",
            "icon": "⚙",
            "label": "Setup GCP VM",
            "desc": "Installs Android build packages, formats/mounts NVMe SSDs + swap, clones your repo branch, and records VM user metadata.",
            "tip": "Run right after Create GCP VM. Safe to re-run if interrupted.",
            "cmd": fmt_cmd(["tools/gcp-build.sh", "setup"]),
            "danger": False,
            "fn": lambda: run_cmd(["tools/gcp-build.sh", "setup"]),
        },
        {
            "type": "ACTION",
            "cat": "VM",
            "icon": "✓",
            "label": "GitHub Token Preflight (gh-check)",
            "desc": "Checks ~/.config/crdroid-gh-token permissions against GitHub so release/OTA publishing won't fail after a long build.",
            "tip": "Run before a release build to verify your PAT is valid.",
            "cmd": fmt_cmd(["tools/gcp-build.sh", "gh-check"]),
            "danger": False,
            "fn": lambda: run_cmd(["tools/gcp-build.sh", "gh-check"]),
        },
        {
            "type": "ACTION",
            "cat": "VM",
            "icon": "❯",
            "label": "SSH into VM",
            "desc": "Opens an interactive SSH terminal on the GCP build VM.",
            "tip": "Useful for setting up ~/.gitcookies or inspecting /mnt/build/src directly.",
            "cmd": fmt_cmd(["tools/gcp-build.sh", "ssh"]),
            "danger": False,
            "fn": lambda: run_cmd(["tools/gcp-build.sh", "ssh"], pause=False),
        },
        {
            "type": "ACTION",
            "cat": "VM",
            "icon": "▣",
            "label": "Attach to Build tmux (att)",
            "desc": "Attaches directly to the live 'doha' tmux session on the VM.",
            "tip": "Press Ctrl-B then D to detach safely without stopping the build.",
            "cmd": fmt_cmd(["tools/gcp-build.sh", "att"]),
            "danger": False,
            "fn": lambda: run_cmd(["tools/gcp-build.sh", "att"], pause=False),
        },
        {
            "type": "ACTION",
            "cat": "VM",
            "icon": "✕",
            "label": "Delete GCP VM",
            "desc": "Permanently deletes the GCP instance and its ephemeral local NVMe disks to stop cloud billing immediately.",
            "tip": "Always run Fetch Zips and Drive Backup first! Asks confirmation before deleting.",
            "cmd": fmt_cmd(["tools/gcp-build.sh", "delete"]),
            "danger": True,
            "fn": lambda: run_cmd(
                ["tools/gcp-build.sh", "delete"],
                confirm="DELETE the GCP VM now? (Make sure fetch & backup finished!)",
            ),
        },
        {"type": "SPACER"},
        {"type": "HEADER", "cat": "BUILD", "icon": "⚙", "label": "BUILD & MONITOR"},
        {
            "type": "ACTION",
            "cat": "BUILD",
            "icon": "▶",
            "label": "Start Build (active profile)",
            "desc": "Pulls latest pushed commits on the VM, syncs sources, applies all 32 patches, and compiles crDroid in tmux 'doha'.",
            "tip": "Press [p] to switch Test / Release Standard / Release Debloat, [n] for SYNC_JOBS, [s] for SKIP_SYNC.",
            "cmd": fmt_cmd(["tools/gcp-build.sh", st.profile["flag"], "build"], b_env),
            "danger": False,
            "fn": lambda: run_cmd(["tools/gcp-build.sh", st.profile["flag"], "build"], extra_env=b_env),
        },
        {
            "type": "ACTION",
            "cat": "BUILD",
            "icon": "❖",
            "label": "Build Both Variants (Release)",
            "desc": "Builds both standard (DEBLOAT=0) and debloat (DEBLOAT=1) user release zips and publishes them together.",
            "tip": "Always builds signed 'user' variant. Best used for final public releases.",
            "cmd": fmt_cmd(["tools/gcp-build.sh", "build-both"], {"SYNC_JOBS": st.sync_jobs, "TAG": st.tag}),
            "danger": True,
            "fn": lambda: run_cmd(
                ["tools/gcp-build.sh", "build-both"],
                extra_env={"SYNC_JOBS": st.sync_jobs, "TAG": st.tag},
                confirm="Start full dual-variant release build (standard + debloat)?",
            ),
        },
        {
            "type": "ACTION",
            "cat": "BUILD",
            "icon": "≡",
            "label": "Watch Build Logs",
            "desc": "Streams formatted, colorized live build output from ~/build.log on the VM.",
            "tip": "Press Ctrl-C anytime to return to this TUI; the build keeps running on the VM.",
            "cmd": fmt_cmd(["tools/gcp-build.sh", "logs"]),
            "danger": False,
            "fn": lambda: run_cmd(["tools/gcp-build.sh", "logs"], pause=False),
        },
        {
            "type": "ACTION",
            "cat": "BUILD",
            "icon": "◉",
            "label": "Check Build State",
            "desc": "Displays whether build.exit exists (0 = success), active tmux sessions, and the last 3 lines of ~/build.log.",
            "tip": "Quick one-shot check without attaching to logs.",
            "cmd": fmt_cmd(["tools/gcp-build.sh", "state"]),
            "danger": False,
            "fn": lambda: run_cmd(["tools/gcp-build.sh", "state"]),
        },
        {
            "type": "ACTION",
            "cat": "BUILD",
            "icon": "■",
            "label": "Stop Running Build / Sync",
            "desc": "Kills tmux 'doha' plus any lingering repo/git-remote-https sync processes cleanly on the VM.",
            "tip": "Use before restarting a sync or changing build flags.",
            "cmd": fmt_cmd(["tools/gcp-build.sh", "stop"]),
            "danger": True,
            "fn": lambda: run_cmd(
                ["tools/gcp-build.sh", "stop"],
                confirm="Stop tmux 'doha' and any running repo/git sync on the VM?",
            ),
        },
        {
            "type": "ACTION",
            "cat": "BUILD",
            "icon": "✓",
            "label": "Verify Built Artifacts",
            "desc": "Checks /mnt/build/zips on the VM for a releasable zip plus matching boot.img, dtbo.img, and vbmeta.img.",
            "tip": "Automatically runs inside Finish, or run standalone to double-check.",
            "cmd": fmt_cmd(["tools/gcp-build.sh", "verify"]),
            "danger": False,
            "fn": lambda: run_cmd(["tools/gcp-build.sh", "verify"]),
        },
        {"type": "SPACER"},
        {"type": "HEADER", "cat": "RELEASE", "icon": "❖", "label": "ARTIFACTS, RELEASE & OTA"},
        {
            "type": "ACTION",
            "cat": "RELEASE",
            "icon": "⇩",
            "label": "Fetch Zips Locally (./gcp-out)",
            "desc": "Copies all zips and images from the VM into ./gcp-out/ and verifies exact byte sizes (auto-retrying truncated scp transfers).",
            "tip": "Run before Delete VM if you want to flash directly from this PC.",
            "cmd": fmt_cmd(["tools/gcp-build.sh", "fetch"]),
            "danger": False,
            "fn": lambda: run_cmd(["tools/gcp-build.sh", "fetch"]),
        },
        {
            "type": "ACTION",
            "cat": "RELEASE",
            "icon": "★",
            "label": "Finish Pipeline (All-in-One)",
            "desc": "Waits for the build, verifies artifacts, publishes GitHub release + in-repo OTA feed, backs up to Drive, and deletes the VM.",
            "tip": "Toggle [r] NO_RELEASE, [o] NO_OTA, [d] NO_DELETE above to skip any stage.",
            "cmd": fmt_cmd(["tools/gcp-build.sh", "finish"], f_env),
            "danger": True,
            "fn": lambda: run_cmd(
                ["tools/gcp-build.sh", "finish"],
                extra_env=f_env,
                confirm="Run Finish pipeline with the exact flags shown above?",
            ),
        },
        {
            "type": "ACTION",
            "cat": "RELEASE",
            "icon": "↻",
            "label": "Auto-Finish Both Variants (VM-side)",
            "desc": "Runs unattended inside tmux 'publish' on the VM: finishes current variant, builds the second variant, publishes both (no VM delete).",
            "tip": "Safe to disconnect your laptop after starting; check ~/doha-chain.log on the VM.",
            "cmd": fmt_cmd(["tools/gcp-build.sh", "auto-finish"], b_env),
            "danger": True,
            "fn": lambda: run_cmd(
                ["tools/gcp-build.sh", "auto-finish"],
                extra_env=b_env,
                confirm="Start unattended VM-side auto-finish chain for both variants?",
            ),
        },
        {
            "type": "ACTION",
            "cat": "RELEASE",
            "icon": "⇧",
            "label": "Publish GitHub Release Only",
            "desc": "Uploads all built zips/images in /mnt/build/zips to GitHub Release under the active TAG (creates or appends).",
            "tip": "Press [t] first to set TAG (default crdroid-YYYYMMDD).",
            "cmd": fmt_cmd(["tools/gcp-build.sh", "release"], {"TAG": st.tag}),
            "danger": True,
            "fn": lambda: run_cmd(
                ["tools/gcp-build.sh", "release"],
                extra_env={"TAG": st.tag},
                confirm=f"Publish /mnt/build/zips to GitHub Release tag '{st.tag}'?",
            ),
        },
        {
            "type": "ACTION",
            "cat": "RELEASE",
            "icon": "◈",
            "label": "Update OTA Feed Only",
            "desc": "Writes ota/<channel>/doha.json and ota/<channel>/doha_changelog.txt in your repo (supports --dry-run preview).",
            "tip": "Run after Publish GitHub Release so the download URL resolves.",
            "cmd": f"tools/gcp-build.sh ota {shlex.quote(st.tag)} <owner/repo> [--dry-run]",
            "danger": False,
            "fn": lambda: prompt_ota(st),
        },
        {
            "type": "ACTION",
            "cat": "RELEASE",
            "icon": "⇪",
            "label": "Promote Test -> Standard OTA",
            "desc": "Copies the tested ota/test/doha.json entry into ota/standard/doha.json so users get the exact verified build without rebuilding.",
            "tip": "Offers a --dry-run preview first before pushing to GitHub.",
            "cmd": f"tools/gcp-build.sh promote {shlex.quote(st.tag)} [--dry-run]",
            "danger": False,
            "fn": lambda: prompt_promote(st),
        },
        {"type": "SPACER"},
        {"type": "HEADER", "cat": "BACKUP", "icon": "↻", "label": "GOOGLE DRIVE BACKUP (RESTIC)"},
        {
            "type": "ACTION",
            "cat": "BACKUP",
            "icon": "◈",
            "label": "Authorize Google Drive (auth)",
            "desc": "Configures rclone gdrive: remote in ~/.config/rclone/rclone.conf using your personal Google OAuth client ID, secret, and token.",
            "tip": "Only needed once per workstation (or if your OAuth token expired).",
            "cmd": fmt_cmd(["tools/drive-backup.sh", "auth"]),
            "danger": False,
            "fn": lambda: run_cmd(["tools/drive-backup.sh", "auth"]),
        },
        {
            "type": "ACTION",
            "cat": "BACKUP",
            "icon": "⇧",
            "label": "Backup to Drive (.repo + ccache)",
            "desc": "Creates a deduplicated restic snapshot of .repo + ccache in tmux 'backup' and uploads a copy of ~/.restic-pass to Drive.",
            "tip": "First backup uploads ~45 GB; subsequent backups only upload changed chunks (minutes).",
            "cmd": fmt_cmd(["tools/drive-backup.sh", "backup"]),
            "danger": False,
            "fn": lambda: run_cmd(["tools/drive-backup.sh", "backup"]),
        },
        {
            "type": "ACTION",
            "cat": "BACKUP",
            "icon": "⇩",
            "label": "Restore Latest Snapshot from Drive",
            "desc": "Auto-recovers ~/.restic-pass from Drive if missing locally and restores .repo + ccache onto a fresh VM in tmux 'restore'.",
            "tip": "Run right after Create + Setup on a new VM to skip the 9-hour cold sync/compile.",
            "cmd": fmt_cmd(["tools/drive-backup.sh", "restore"]),
            "danger": False,
            "fn": lambda: run_cmd(["tools/drive-backup.sh", "restore"]),
        },
        {
            "type": "ACTION",
            "cat": "BACKUP",
            "icon": "◉",
            "label": "Backup / Restore Status",
            "desc": "Shows active backup/restore tmux sessions, latest log lines, restic snapshot list, and VM NVMe disk usage.",
            "tip": "Wait for 'backup' to leave tmux and a snapshot ID to appear before rebuilding or deleting VM.",
            "cmd": fmt_cmd(["tools/drive-backup.sh", "status"]),
            "danger": False,
            "fn": lambda: run_cmd(["tools/drive-backup.sh", "status"]),
        },
        {
            "type": "ACTION",
            "cat": "BACKUP",
            "icon": "✕",
            "label": "Reset Drive Repo & New Passphrase",
            "desc": "Purges the existing restic repo on Google Drive, generates a fresh ~/.restic-pass (mode 600), and uploads restic-pass.txt to Drive.",
            "tip": "Use only if you lost an old passphrase and want a clean slate.",
            "cmd": fmt_cmd(["tools/drive-backup.sh", "reset"]),
            "danger": True,
            "fn": lambda: run_cmd(
                ["tools/drive-backup.sh", "reset"],
                confirm="PURGE the entire Drive restic repo and generate a new passphrase?",
            ),
        },
        {"type": "SPACER"},
        {"type": "HEADER", "cat": "DEVICE", "icon": "◎", "label": "DEVICE DIAGNOSTICS & GIT"},
        {
            "type": "ACTION",
            "cat": "DEVICE",
            "icon": "◎",
            "label": "ADB Perf & Hardening Audit",
            "desc": "Checks live thermal ceiling (45°C), schedutil rate limits, lmkd PSI, app freezer, zram, and hardened sysctls over ADB.",
            "tip": "Connect your Moto G8 Plus via USB with ADB enabled after flashing a new build.",
            "cmd": fmt_cmd(["tools/perf-audit.sh"]),
            "danger": False,
            "fn": lambda: run_cmd(["tools/perf-audit.sh"]),
        },
        {
            "type": "ACTION",
            "cat": "DEVICE",
            "icon": "◈",
            "label": "Scan Bugreport (.zip / .txt)",
            "desc": "Runs tools/bugreport-scan.py against a captured Android bugreport to surface panics, SELinux denials, thermal throttling, and errors.",
            "tip": "Prompts for the file path and optional area filter (e.g. diagnostics, selinux, thermal).",
            "cmd": "tools/bugreport-scan.py [--area <area>] <bugreport.zip>",
            "danger": False,
            "fn": prompt_bugreport,
        },
        {
            "type": "ACTION",
            "cat": "GIT",
            "icon": "⎇",
            "label": "Git Status + Quick Commit & Push",
            "desc": "Displays git status -s, prompts for a commit message, stages all changes (git add -A), commits, and pushes to origin.",
            "tip": "Push before running Start Build so the GCP VM fetches your latest patches.",
            "cmd": "git add -A && git commit -m '<message>' && git push",
            "danger": False,
            "fn": lambda: quick_commit(st),
        },
    ]


def safe_put(win, y: int, x: int, text: str, max_w: int, attr: int = 0) -> int:
    """Safely draw display-width-truncated text and return the number of columns drawn."""
    if max_w <= 0 or y < 0 or x < 0:
        return 0
    clipped = truncate_w(text, max_w)
    try:
        win.addstr(y, x, clipped, attr)
    except curses.error:
        pass
    return disp_width(clipped)


def draw_card(
    win,
    y: int,
    x: int,
    h: int,
    w: int,
    title: str,
    right_badge: str,
    border_attr: int,
    title_attr: int,
    badge_attr: int,
) -> None:
    """Draw a sleek rounded card with embedded left title and optional right badge."""
    if h < 3 or w < 6:
        return
    try:
        win.addstr(y, x, "╭" + "─" * (w - 2) + "╮", border_attr)
        for row in range(y + 1, y + h - 1):
            win.addstr(row, x, "│", border_attr)
            win.addstr(row, x + w - 1, "│", border_attr)
        win.addstr(y + h - 1, x, "╰" + "─" * (w - 2) + "╯", border_attr)
    except curses.error:
        pass

    if title:
        t_str = f" {title} "
        safe_put(win, y, x + 2, t_str, w - 4, title_attr)

    if right_badge:
        b_str = f" {right_badge} "
        bw = disp_width(b_str)
        bx = x + w - 2 - bw
        min_bx = x + 4 + (disp_width(title) if title else 0)
        if bx >= min_bx:
            safe_put(win, y, bx, b_str, bw, badge_attr)


def draw_chip(win, y: int, x: int, limit_x: int, key: str, label: str, value: str, val_attr: int) -> int:
    """Draw a keycap + label + value chip and return next x coordinate."""
    avail = limit_x - x
    if avail < 6:
        return x
    cx = x
    if key:
        cx += safe_put(win, y, cx, f" {key} ", limit_x - cx, curses.color_pair(C_KEYCAP) | curses.A_BOLD)
        cx += safe_put(win, y, cx, " ", limit_x - cx, 0)
    if label:
        cx += safe_put(win, y, cx, f"{label} ", limit_x - cx, curses.color_pair(C_MUTED))
    if value:
        cx += safe_put(win, y, cx, value, limit_x - cx, val_attr)
    return cx


def draw_syntax_cmd(win, y: int, x: int, w: int, max_y: int, cmd_str: str) -> int:
    """Render a shaded code card with syntax-highlighted shell command tokens."""
    if y >= max_y or w < 10:
        return y

    # Tokenize while preserving readable wrapping
    tokens = cmd_str.split(" ")
    # Build (text, color_pair_id, is_bold) segments
    styled_tokens = [("$", C_CODE_PROMPT, True)]
    seen_cmd = False
    for tok in tokens:
        if not seen_cmd and "=" in tok and not tok.startswith("-"):
            styled_tokens.append((tok, C_CODE_ENV, False))
        elif not seen_cmd:
            styled_tokens.append((tok, C_CODE_CMD, True))
            seen_cmd = True
        elif tok.startswith("-"):
            styled_tokens.append((tok, C_CODE_FLAG, False))
        elif tok in ("&&", "||", "|"):
            styled_tokens.append((tok, C_CODE_PROMPT, True))
            seen_cmd = False
        else:
            styled_tokens.append((tok, C_CODE_BG, False))

    # Wrap tokens into visual lines of width (w - 4)
    inner_w = max(8, w - 4)
    lines: list[list[tuple[str, int, bool]]] = [[]]
    cur_len = 0
    for text, pair_id, is_bold in styled_tokens:
        tw = disp_width(text)
        sep = 1 if lines[-1] else 0
        if cur_len + sep + tw <= inner_w:
            if sep:
                lines[-1].append((" ", C_CODE_BG, False))
                cur_len += 1
            lines[-1].append((text, pair_id, is_bold))
            cur_len += tw
        else:
            # Start new line (or split overly long token)
            if lines[-1]:
                lines.append([])
                cur_len = 0
            if tw <= inner_w:
                lines[-1].append((text, pair_id, is_bold))
                cur_len = tw
            else:
                rem = text
                while rem:
                    chunk = truncate_w(rem, inner_w)
                    if chunk.endswith("…") and disp_width(rem) > inner_w:
                        chunk = rem[: max(1, inner_w)]
                    lines[-1].append((chunk, pair_id, is_bold))
                    rem = rem[len(chunk) :]
                    if rem:
                        lines.append([])
                cur_len = disp_width(lines[-1][-1][0]) if lines[-1] else 0

    bg_attr = curses.color_pair(C_CODE_BG)
    bar_attr = curses.color_pair(C_LAVENDER) | curses.A_BOLD

    # Top breathing line of code card if room allows
    if y + len(lines) + 1 < max_y:
        safe_put(win, y, x, "┃", 1, bar_attr)
        safe_put(win, y, x + 1, " " * (w - 1), w - 1, bg_attr)
        y += 1

    for line_segs in lines:
        if y >= max_y:
            break
        safe_put(win, y, x, "┃", 1, bar_attr)
        safe_put(win, y, x + 1, " " * (w - 1), w - 1, bg_attr)
        cx = x + 3
        limit_x = x + w - 1
        for text, pair_id, is_bold in line_segs:
            attr = curses.color_pair(pair_id) | (curses.A_BOLD if is_bold else 0)
            cx += safe_put(win, y, cx, text, limit_x - cx, attr)
        y += 1

    if y < max_y:
        safe_put(win, y, x, "┃", 1, bar_attr)
        safe_put(win, y, x + 1, " " * (w - 1), w - 1, bg_attr)
        y += 1

    return y


def edit_setting(stdscr, prompt: str, current: str) -> str:
    curses.endwin()
    try:
        val = input(f"\n\033[38;5;51;1m◆ {prompt}\033[0m [{current}]: ").strip()
        return val or current
    except (KeyboardInterrupt, EOFError):
        return current
    finally:
        stdscr.clear()
        stdscr.refresh()


def jump_category(menu: list, selectable: list, sel_pos: int, direction: int) -> int:
    """Jump selection to the first item of the next (+1) or previous (-1) category."""
    headers = [i for i, item in enumerate(menu) if item["type"] == "HEADER"]
    if not headers:
        return sel_pos
    cur_idx = selectable[sel_pos]
    # Find current header index
    cur_h = 0
    for hi, h_idx in enumerate(headers):
        if h_idx < cur_idx:
            cur_h = hi
    target_h = (cur_h + direction) % len(headers)
    target_h_idx = headers[target_h]
    for pos, m_idx in enumerate(selectable):
        if m_idx > target_h_idx:
            return pos
    return 0


def tui_main(stdscr) -> None:
    curses.curs_set(0)
    init_theme()

    st = State()
    sel_pos = 0

    while True:
        menu = build_menu(st)
        selectable = [i for i, item in enumerate(menu) if item["type"] == "ACTION"]
        sel_pos = max(0, min(sel_pos, len(selectable) - 1))
        cur_idx = selectable[sel_pos]
        cur_item = menu[cur_idx]

        stdscr.erase()
        h, w = stdscr.getmaxyx()

        if h < 16 or w < 56:
            msg = "▲ Terminal too small — resize to at least 56×16 (press q to quit)"
            safe_put(stdscr, max(0, h // 2), max(0, (w - disp_width(msg)) // 2), msg, w - 1, curses.color_pair(C_RED) | curses.A_BOLD)
            stdscr.refresh()
            k = stdscr.getch()
            if k in (ord("q"), ord("Q"), 27):
                break
            continue

        # Outer horizontal margin for visual breathing room
        mx = 2 if w >= 100 else (1 if w >= 76 else 0)
        uw = w - (mx * 2)  # usable inner width

        # ── 1. HERO HEADER ────────────────────────────────────────────────
        show_hero = (h >= 28 and uw >= 82)
        if show_hero:
            # 2-line crisp half-block wordmark + right-aligned metadata stack
            safe_put(stdscr, 1, mx + 1, HERO_ART[0], uw - 2, curses.color_pair(C_ACCENT) | curses.A_BOLD)
            safe_put(stdscr, 2, mx + 1, HERO_ART[1], uw - 2, curses.color_pair(C_LAVENDER) | curses.A_BOLD)

            r1_badge = f" ⎇ {st.branch} "
            r1_title = "crDroid 13.2 · Android 17  "
            r1_w = disp_width(r1_title) + disp_width(r1_badge)
            r1_x = mx + uw - r1_w - 1
            if r1_x > mx + disp_width(HERO_ART[0]) + 3:
                safe_put(stdscr, 1, r1_x, r1_title, uw, curses.color_pair(C_TEXT) | curses.A_BOLD)
                safe_put(stdscr, 1, r1_x + disp_width(r1_title), r1_badge, uw, curses.color_pair(C_PILL_ORANGE) | curses.A_BOLD)

            r2_sub = f"Moto G8 Plus (doha)  ·  {len(selectable)} Actions  ·  32 Patches"
            r2_x = mx + uw - disp_width(r2_sub) - 1
            if r2_x > mx + disp_width(HERO_ART[1]) + 3:
                safe_put(stdscr, 2, r2_x, r2_sub, uw, curses.color_pair(C_MUTED))

            cfg_y = 4
        else:
            # Compact single-line modern header
            title_l = "◆  A M O G U S   D O H A"
            sub_l = "   crDroid 13.2 · ROM Kit"
            safe_put(stdscr, 0, mx + 1, title_l, uw - 2, curses.color_pair(C_ACCENT) | curses.A_BOLD)
            safe_put(stdscr, 0, mx + 1 + disp_width(title_l), sub_l, uw - disp_width(title_l) - 2, curses.color_pair(C_MUTED))

            b_pill = f" ⎇ {st.branch} "
            bx = mx + uw - disp_width(b_pill) - 1
            if bx > mx + disp_width(title_l) + 4:
                safe_put(stdscr, 0, bx, b_pill, uw, curses.color_pair(C_PILL_ORANGE) | curses.A_BOLD)
            cfg_y = 1

        # ── 2. CONFIGURATION RIBBON (PILL CHIPS) ──────────────────────────
        cfg_h = 4
        draw_card(
            stdscr,
            cfg_y,
            mx,
            cfg_h,
            uw,
            "◈  ACTIVE CONFIGURATION",
            f"{st.profile['short']}",
            curses.color_pair(C_TEAL),
            curses.color_pair(C_ACCENT) | curses.A_BOLD,
            curses.color_pair(C_GREEN) | curses.A_BOLD,
        )

        # Row 1 inside config card: Profile + Sync + Tag
        rx = mx + 2
        limit_x = mx + uw - 2
        prof_pill = f" {st.profile['name']} "
        rx = draw_chip(stdscr, cfg_y + 1, rx, limit_x, "p", "Profile", prof_pill, curses.color_pair(C_PILL_GREEN) | curses.A_BOLD)
        rx += 3
        rx = draw_chip(stdscr, cfg_y + 1, rx, limit_x, "n", "Jobs", f" {st.sync_jobs} ", curses.color_pair(C_PILL_SKY) | curses.A_BOLD)
        rx += 3
        skip_pill = " ON " if st.skip_sync else " OFF "
        skip_attr = (curses.color_pair(C_PILL_AMBER) | curses.A_BOLD) if st.skip_sync else curses.color_pair(C_PILL_DIM)
        rx = draw_chip(stdscr, cfg_y + 1, rx, limit_x, "s", "SkipSync", skip_pill, skip_attr)
        rx += 3
        draw_chip(stdscr, cfg_y + 1, rx, limit_x, "t", "Tag", st.tag, curses.color_pair(C_ORANGE) | curses.A_BOLD)

        # Row 2 inside config card: Profile detail + Finish toggles
        rx2 = mx + 2
        safe_put(stdscr, cfg_y + 2, rx2, f"● {st.profile['detail']}", limit_x - rx2, curses.color_pair(C_MUTED))

        fin_label = "Finish skips:"
        r_pill = " NO_REL " if st.no_release else " rel "
        o_pill = " NO_OTA " if st.no_ota else " ota "
        d_pill = " NO_DEL " if st.no_delete else " del "
        r_attr = (curses.color_pair(C_PILL_AMBER) | curses.A_BOLD) if st.no_release else curses.color_pair(C_PILL_DIM)
        o_attr = (curses.color_pair(C_PILL_AMBER) | curses.A_BOLD) if st.no_ota else curses.color_pair(C_PILL_DIM)
        d_attr = (curses.color_pair(C_PILL_RED) | curses.A_BOLD) if st.no_delete else curses.color_pair(C_PILL_DIM)

        # Place finish flags cleanly on the right side of row 2 when room allows
        fin_block_w = disp_width(fin_label) + 1 + 4 + disp_width(r_pill) + 2 + 4 + disp_width(o_pill) + 2 + 4 + disp_width(d_pill)
        fin_x = limit_x - fin_block_w
        if fin_x > rx2 + disp_width(st.profile["detail"]) + 4:
            fx = fin_x
            fx += safe_put(stdscr, cfg_y + 2, fx, fin_label + " ", limit_x - fx, curses.color_pair(C_MUTED))
            fx = draw_chip(stdscr, cfg_y + 2, fx, limit_x, "r", "", r_pill, r_attr) + 2
            fx = draw_chip(stdscr, cfg_y + 2, fx, limit_x, "o", "", o_pill, o_attr) + 2
            draw_chip(stdscr, cfg_y + 2, fx, limit_x, "d", "", d_pill, d_attr)

        # ── 3. RESPONSIVE BODY (SPLIT vs STACKED) ─────────────────────────
        body_y = cfg_y + cfg_h + (1 if h >= 26 else 0)
        footer_h = 2 if h >= 22 else 1
        body_h = h - body_y - footer_h
        wide = uw >= 92

        if wide:
            gap = 2
            left_w = max(42, int((uw - gap) * 0.45))
            right_x = mx + left_w + gap
            right_w = uw - left_w - gap
            left_h = body_h
            right_y = body_y
            right_h = body_h
        else:
            right_h = min(13, max(9, body_h // 2 - 1))
            left_h = body_h - right_h
            left_w = uw
            right_x = mx
            right_y = body_y + left_h
            right_h = max(7, right_h)
            right_w = uw

        # ── 3A. LEFT PANE: ACTIONS MENU ───────────────────────────────────
        draw_card(
            stdscr,
            body_y,
            mx,
            left_h,
            left_w,
            "▸  ACTIONS",
            f"{sel_pos + 1} / {len(selectable)}",
            curses.color_pair(C_BORDER_HI),
            curses.color_pair(C_ACCENT) | curses.A_BOLD,
            curses.color_pair(C_MUTED) | curses.A_BOLD,
        )

        # Padding inside left card
        pad_top = 1 if left_h >= 12 else 0
        inner_y0 = body_y + 1 + pad_top
        inner_h = max(1, left_h - 2 - (pad_top * 2))
        inner_x = mx + 2
        inner_w = max(10, left_w - 5)  # leave room for right scrollbar

        # Smooth centered scroll
        scroll = 0
        if len(menu) > inner_h:
            scroll = max(0, min(len(menu) - inner_h, cur_idx - inner_h // 2))

        for offset in range(inner_h):
            m_idx = scroll + offset
            if m_idx >= len(menu):
                break
            item = menu[m_idx]
            ry = inner_y0 + offset

            if item["type"] == "SPACER":
                continue
            elif item["type"] == "HEADER":
                cstyle = CAT_STYLE.get(item["cat"], CAT_STYLE["VM"])
                h_prefix = f"{item['icon']}  {item['label']} "
                rule_len = max(0, inner_w - disp_width(h_prefix))
                safe_put(stdscr, ry, inner_x, h_prefix, inner_w, curses.color_pair(cstyle["color"]) | curses.A_BOLD)
                if rule_len > 0:
                    safe_put(stdscr, ry, inner_x + disp_width(h_prefix), "╌" * rule_len, rule_len, curses.color_pair(C_BORDER))
            else:
                is_sel = (m_idx == cur_idx)
                cstyle = CAT_STYLE.get(item["cat"], CAT_STYLE["VM"])
                icon = item.get("icon", "•")
                danger_tag = " ▲" if item["danger"] else ""

                if is_sel:
                    bar_attr = curses.color_pair(C_SEL_BAR_RED if item["danger"] else C_SEL_BAR) | curses.A_BOLD
                    row_attr = curses.color_pair(C_SEL_DANGER if item["danger"] else C_SEL_ROW) | curses.A_BOLD
                    safe_put(stdscr, ry, inner_x, "▎", 1, bar_attr)
                    body_txt = f" {icon}  {item['label']}{danger_tag}"
                    safe_put(stdscr, ry, inner_x + 1, pad_w(body_txt, inner_w - 1), inner_w - 1, row_attr)
                else:
                    ic_color = C_RED if item["danger"] else cstyle["color"]
                    txt_color = C_RED if item["danger"] else C_TEXT
                    safe_put(stdscr, ry, inner_x + 2, icon, 2, curses.color_pair(ic_color))
                    safe_put(stdscr, ry, inner_x + 5, item["label"], inner_w - 7, curses.color_pair(txt_color))
                    if item["danger"]:
                        dx = inner_x + inner_w - 2
                        safe_put(stdscr, ry, dx, "▲", 2, curses.color_pair(C_RED) | curses.A_BOLD)

        # Vertical scrollbar on right inner edge of Actions card
        if len(menu) > inner_h and inner_h >= 3:
            sb_x = mx + left_w - 2
            thumb_h = max(1, int(inner_h * inner_h / len(menu)))
            max_scroll = max(1, len(menu) - inner_h)
            thumb_y = int((inner_h - thumb_h) * (scroll / max_scroll))
            for i in range(inner_h):
                ch = "┃" if thumb_y <= i < thumb_y + thumb_h else "│"
                attr = curses.color_pair(C_ACCENT) if thumb_y <= i < thumb_y + thumb_h else curses.color_pair(C_BORDER)
                safe_put(stdscr, inner_y0 + i, sb_x, ch, 1, attr)

        # ── 3B. RIGHT/BOTTOM PANE: INSPECTOR & GUIDE ──────────────────────
        cstyle = CAT_STYLE.get(cur_item["cat"], CAT_STYLE["VM"])
        draw_card(
            stdscr,
            right_y,
            right_x,
            right_h,
            right_w,
            "✦  ACTION GUIDE",
            cur_item["cat"],
            curses.color_pair(cstyle["color"]),
            curses.color_pair(C_LAVENDER) | curses.A_BOLD,
            curses.color_pair(cstyle["color"]) | curses.A_BOLD,
        )

        ix = right_x + 3
        iw = max(12, right_w - 6)
        iy = right_y + (2 if right_h >= 14 else 1)
        max_iy = right_y + right_h - 1

        # Action Header: Category Pill + Prominent Bold Title
        pill_txt = f" {cur_item['cat']} "
        px = safe_put(stdscr, iy, ix, pill_txt, iw, curses.color_pair(cstyle["pill"]) | curses.A_BOLD)
        safe_put(stdscr, iy, ix + px + 2, cur_item["label"], iw - px - 2, curses.color_pair(C_TEXT) | curses.A_BOLD)
        iy += 1

        # Subtle horizontal divider under title
        if iy < max_iy:
            safe_put(stdscr, iy, ix, "─" * iw, iw, curses.color_pair(C_BORDER))
            iy += 1

        # Danger notice callout
        if cur_item["danger"] and iy < max_iy:
            safe_put(stdscr, iy, ix, "▎", 1, curses.color_pair(C_RED) | curses.A_BOLD)
            safe_put(
                stdscr,
                iy,
                ix + 2,
                "▲ Destructive / external action — confirms [y/N] before running",
                iw - 2,
                curses.color_pair(C_RED) | curses.A_BOLD,
            )
            iy += 1

        if right_h >= 16 and iy < max_iy:
            iy += 1  # extra breathing room

        # Section 1: WHAT IT DOES
        if iy < max_iy:
            safe_put(stdscr, iy, ix, "▸  WHAT IT DOES", iw, curses.color_pair(C_GREEN) | curses.A_BOLD)
            iy += 1
            for line in textwrap.wrap(cur_item["desc"], width=max(10, iw - 3)):
                if iy >= max_iy:
                    break
                safe_put(stdscr, iy, ix, "│", 1, curses.color_pair(C_BORDER))
                safe_put(stdscr, iy, ix + 3, line, iw - 3, curses.color_pair(C_TEXT))
                iy += 1

        if iy < max_iy:
            iy += 1

        # Section 2: WHEN TO USE
        if iy < max_iy:
            safe_put(stdscr, iy, ix, "✦  WHEN TO USE", iw, curses.color_pair(C_AMBER) | curses.A_BOLD)
            iy += 1
            for line in textwrap.wrap(cur_item["tip"], width=max(10, iw - 3)):
                if iy >= max_iy:
                    break
                safe_put(stdscr, iy, ix, "│", 1, curses.color_pair(C_BORDER))
                safe_put(stdscr, iy, ix + 3, line, iw - 3, curses.color_pair(C_AMBER))
                iy += 1

        if iy < max_iy:
            iy += 1

        # Section 3: COMMAND PREVIEW (Syntax-highlighted dark code block)
        if iy < max_iy:
            safe_put(stdscr, iy, ix, "❯  COMMAND PREVIEW", iw, curses.color_pair(C_LAVENDER) | curses.A_BOLD)
            iy += 1
            draw_syntax_cmd(stdscr, iy, ix, iw, max_iy, cur_item["cmd"])

        # ── 4. KEYCAP FOOTER BAR ──────────────────────────────────────────
        fy = h - 1
        fx = mx + 1
        flimit = mx + uw - 1
        footer_items = [
            ("↑↓/jk", "Move"),
            ("Tab", "Section"),
            ("Enter", "Run"),
            ("p/n/s/t", "Build"),
            ("r/o/d", "Finish"),
            ("q", "Quit"),
        ]
        for k_txt, d_txt in footer_items:
            need = disp_width(k_txt) + disp_width(d_txt) + 5
            if fx + need > flimit:
                break
            fx += safe_put(stdscr, fy, fx, f" {k_txt} ", flimit - fx, curses.color_pair(C_KEYCAP) | curses.A_BOLD)
            fx += safe_put(stdscr, fy, fx, f" {d_txt}   ", flimit - fx, curses.color_pair(C_MUTED))

        stdscr.refresh()

        # ── 5. INPUT HANDLING ─────────────────────────────────────────────
        key = stdscr.getch()
        if key == curses.KEY_RESIZE:
            continue
        elif key in (ord("q"), ord("Q"), 27):
            break
        elif key in (curses.KEY_UP, ord("k")):
            sel_pos = (sel_pos - 1) % len(selectable)
        elif key in (curses.KEY_DOWN, ord("j")):
            sel_pos = (sel_pos + 1) % len(selectable)
        elif key == 9:  # Tab -> next category
            sel_pos = jump_category(menu, selectable, sel_pos, +1)
        elif key == curses.KEY_BTAB:  # Shift-Tab -> prev category
            sel_pos = jump_category(menu, selectable, sel_pos, -1)
        elif key == curses.KEY_PPAGE:
            sel_pos = max(0, sel_pos - 5)
        elif key == curses.KEY_NPAGE:
            sel_pos = min(len(selectable) - 1, sel_pos + 5)
        elif key == curses.KEY_HOME:
            sel_pos = 0
        elif key == curses.KEY_END:
            sel_pos = len(selectable) - 1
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
        elif key in (ord("n"), ord("N")):
            val = edit_setting(stdscr, "SYNC_JOBS (e.g. 2 or 4)", st.sync_jobs)
            if val.isdigit() and int(val) > 0:
                st.sync_jobs = val
        elif key in (ord("t"), ord("T")):
            st.tag = edit_setting(stdscr, "Release TAG", st.tag)
        elif key in (curses.KEY_ENTER, 10, 13):
            curses.endwin()
            try:
                cur_item["fn"]()
            finally:
                stdscr.clear()
                stdscr.refresh()


def main() -> int:
    if "--help" in sys.argv or "-h" in sys.argv:
        print(__doc__.strip())
        return 0
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        print("tools/tui.py requires an interactive terminal (TTY).", file=sys.stderr)
        return 1
    curses.wrapper(tui_main)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
