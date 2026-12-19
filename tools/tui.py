#!/usr/bin/env python3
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
import datetime
import json
import os
import re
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
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\r")

PROFILES = [
    {
        "name": "Test",
        "detail": "userdebug · ota/test · DEBLOAT=0",
        "flag": "--test",
        "env": {"OTA_CHANNEL": "test", "DEBLOAT": "0"},
    },
    {
        "name": "Release Std",
        "detail": "user · ota/standard · DEBLOAT=0",
        "flag": "--release",
        "env": {"OTA_CHANNEL": "standard", "DEBLOAT": "0"},
    },
    {
        "name": "Release Debloat",
        "detail": "user · ota/debloat · DEBLOAT=1",
        "flag": "--release",
        "env": {"OTA_CHANNEL": "debloat", "DEBLOAT": "1"},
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

CAT_META = {
    "VM":       {"icon": "◈", "color": C_BLUE},
    "BUILD":    {"icon": "⚙", "color": C_GREEN},
    "PIPELINE": {"icon": "❖", "color": C_PURPLE},
    "BACKUP":   {"icon": "↻", "color": C_AMBER},
    "DEVICE":   {"icon": "◎", "color": C_TEAL},
    "GIT":      {"icon": "⎇", "color": C_TEAL},
}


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
]

SPINNER_FRAMES = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")
TABLE_BORDERS = {
    "rounded": ("╭", "┬", "╮", "│", "├", "┼", "┤", "╰", "┴", "╯", "─"),
    "sharp":   ("┌", "┬", "┐", "│", "├", "┼", "┤", "└", "┴", "┘", "─"),
    "heavy":   ("┏", "┳", "┓", "┃", "┣", "╋", "┫", "┗", "┻", "┛", "━"),
}
_RE_NINJA_PCT = re.compile(r"\[\s*(\d{1,3})%\s+(\d+/\d+)(?:\s+[^\]]*)?\]")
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
        widths[-1] += min(18, avail - total)

    def hline(left: str, mid: str, right: str) -> str:
        return left + mid.join(h * (cw + 2) for cw in widths) + right

    out: list[tuple[str, object]] = []
    top = hline(tl, tm, tr)
    if title and len(top) > len(title) + 6:
        top = tl + h + f" {title} " + top[len(title) + 4:]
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
        out = subprocess.check_output(
            ["git", "-C", str(ROOT), "rev-parse", "--abbrev-ref", "HEAD"],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=2,
        ).strip()
        return out or "detached"
    except Exception:
        return "unknown"


def copy_to_clipboard(text: str) -> str:
    """Copy text to system clipboard (wl-copy / xclip / xsel / OSC 52)."""
    for cmd in (
        ["wl-copy"],
        ["xclip", "-selection", "clipboard"],
        ["xsel", "--clipboard", "--input"],
    ):
        if shutil.which(cmd[0]):
            try:
                p = subprocess.run(cmd, input=text, text=True, stderr=subprocess.DEVNULL, timeout=2)
                if p.returncode == 0:
                    return cmd[0]
            except Exception:
                pass
    try:
        b64 = base64.b64encode(text.encode("utf-8")).decode("ascii")
        sys.stdout.write(f"\x1b]52;c;{b64}\x07")
        sys.stdout.flush()
        return "osc52"
    except Exception:
        return ""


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
    elif not exe.startswith("/") and shutil.which(exe) is None:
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
        self._proc: subprocess.Popen | None = None
        self._thread: threading.Thread | None = None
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

    def queue_input(self, prompt: dict) -> None:
        with self._lock:
            self._queued_input = prompt
            self._ver += 1

    def pop_input(self) -> dict | None:
        with self._lock:
            p = self._queued_input
            self._queued_input = None
            return p

    def _append_locked(self, line: str) -> None:
        if len(self.lines) == self._max_lines:
            self._evicted += 1
        self.lines.append(line)
        self.last_output_at = time.monotonic()
        m_ninja = _RE_NINJA_PCT.search(line)
        if m_ninja:
            self.progress_pct = min(100.0, float(m_ninja.group(1)))
            self.progress_label = m_ninja.group(2)
        else:
            m_stage = _RE_STAGE.search(line)
            if m_stage:
                self.stage_label = f"Stage {m_stage.group(1)}: {m_stage.group(2).strip()[:36]}"
            else:
                m_pct = _RE_GEN_PCT.search(line)
                if m_pct:
                    self.progress_pct = min(100.0, float(m_pct.group(1)))
                    self.progress_label = ""
        self._seq += 1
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
        with self._lock:
            self.lines.clear()
            self._gen += 1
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
            self._ver += 1

        err = validate_command(argv)
        if err:
            with self._lock:
                self._append_locked(f"ERROR: {err}")
                self.running = False
                self.rc = 127
            return

        env = os.environ.copy()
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
                text=True,
                bufsize=1,
                errors="replace",
            )
            self._proc = proc
        except Exception as exc:
            with self._lock:
                self._append_locked(f"ERROR: Failed to launch command: {exc}")
                self.running = False
                self.rc = 1
            return

        def _reader(p: subprocess.Popen) -> None:
            try:
                assert p.stdout is not None
                for raw in p.stdout:
                    clean = ANSI_RE.sub("", raw.rstrip("\n")).expandtabs(4)
                    with self._lock:
                        self._append_locked(clean)
            except Exception as exc:
                with self._lock:
                    self._append_locked(f"ERROR: Stream interrupted ({exc})")
            finally:
                try:
                    rc = p.wait(timeout=2)
                except Exception:
                    rc = -1
                if rc == 0 and on_success is not None:
                    try:
                        on_success()
                    except Exception:
                        pass
                elif rc != 0 and not self.stopped and on_failure is not None:
                    try:
                        on_failure()
                    except Exception:
                        pass
                with self._lock:
                    self.rc = rc
                    self.running = False
                    self.ended_at = time.monotonic()
                    if rc == 0 and self.progress_pct is not None:
                        self.progress_pct = 100.0
                    self._ver += 1

        t = threading.Thread(target=_reader, args=(proc,), daemon=True)
        self._thread = t
        t.start()

    def stop(self) -> None:
        p = self._proc
        self._proc = None
        if p is not None and p.poll() is None:
            with self._lock:
                self.stopped = True
                self._ver += 1
            try:
                p.terminate()
                p.wait(timeout=1.5)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass
        with self._lock:
            self.running = False
            self._ver += 1

    def close(self) -> None:
        self.stop()
        with self._lock:
            self.active = False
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

    def copy_all(self) -> None:
        with self._lock:
            text = "\n".join(self.lines)
            n = len(self.lines)
        if not text:
            with self._lock:
                self.copy_notice = "nothing to copy"
            return
        via = copy_to_clipboard(text)
        with self._lock:
            self.copy_notice = f"✓ copied all {n} lines ({via})" if via else "clipboard unavailable"

    def copy_selection(self, text: str) -> None:
        if not text:
            return
        via = copy_to_clipboard(text)
        n = text.count("\n") + 1
        label = f"{len(text)} chars" if n == 1 else f"{n} lines"
        with self._lock:
            self.copy_notice = f"✓ copied {label} ({via})" if via else "clipboard unavailable"


class State:
    def __init__(self) -> None:
        self.profile_idx = 0
        self.sync_jobs = "4"
        self.skip_sync = False
        self.branch = git_branch()
        today_tag = f"crdroid-{datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d')}"
        self.tag = f"{today_tag}-erofs" if self.branch == "erofs" else today_tag
        self.no_release = False
        self.no_ota = False
        self.no_delete = (self.branch == "erofs")
        self.only_variant = ""
        self.query = ""
        self.filtering = False
        self.theme_idx, self.layout_idx, self.done_steps = load_prefs()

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
        env["TAG"] = self.tag
        if self.branch and self.branch != "unknown":
            env["BRANCH"] = self.branch
            env["OTA_BRANCH"] = self.branch
        if self.skip_sync:
            env["SKIP_SYNC"] = "1"
        return env

    def pipeline_env(self) -> dict:
        env = {
            "SYNC_JOBS": self.sync_jobs,
            "TAG": self.tag,
        }
        if self.branch and self.branch != "unknown":
            env["BRANCH"] = self.branch
            env["OTA_BRANCH"] = self.branch
        if self.skip_sync:
            env["SKIP_SYNC"] = "1"
        if self.no_delete:
            env["NO_DELETE"] = "1"
        if self.only_variant:
            env["ONLY_VARIANT"] = self.only_variant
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
    argv = ["tools/gcp-build.sh", "ota", tag, repo]
    if dry in ("", "y", "yes"):
        argv.append("--dry-run")
    run_cmd(argv, extra_env=st.build_env())


def prompt_promote(st: State) -> None:
    try:
        tag = input(f"\n\033[38;5;209m❯\033[0m Tag to promote (ota/test → ota/standard) \033[38;5;250m[{st.tag}]\033[0m: ").strip() or st.tag
        dry = input("\033[38;5;209m❯\033[0m Dry run first? \033[38;5;250m[Y/n]\033[0m: ").strip().lower()
    except (KeyboardInterrupt, EOFError):
        return
    argv = ["tools/gcp-build.sh", "promote", tag]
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
        area = input("\033[38;5;209m❯\033[0m Area filter \033[38;5;250m(blank=all, or diagnostics/selinux/thermal/panics)\033[0m: ").strip()
    except (KeyboardInterrupt, EOFError):
        return
    argv = ["tools/bugreport-scan.py"]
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
            ["bash", "-c", f"python3 tools/check-patches.py && git add -A && git commit -m {shlex.quote(m)} && git push"],
            on_success=_done,
        )

    def _run_ota(raw: str) -> None:
        parts = raw.strip().split()
        if not parts:
            return
        tag = parts[0]
        dry = "--dry-run" in parts
        repo_arg = next((x for x in parts[1:] if x != "--dry-run"), "ishwar-chandra/amogus_doha_custom_rom")
        argv = ["tools/gcp-build.sh", "ota", tag, repo_arg]
        if dry:
            argv.append("--dry-run")
        streamer.start(f"Update OTA ({tag})", argv, extra_env=b_env)

    def _run_promote(raw: str) -> None:
        parts = raw.strip().split()
        if not parts:
            return
        tag = parts[0]
        argv = ["tools/gcp-build.sh", "promote", tag]
        if "--dry-run" in parts:
            argv.append("--dry-run")
        streamer.start(f"Promote OTA ({tag})", argv)

    def _run_bugreport(raw: str) -> None:
        parts = shlex.split(raw.strip()) if raw.strip() else []
        if not parts:
            return
        path = os.path.expanduser(parts[0])
        argv = ["tools/bugreport-scan.py"]
        if len(parts) > 1:
            argv.extend(["--area", parts[1]])
        argv.append(path)
        streamer.start("Scan Bugreport", argv)

    def _save_and_recheck_gh_token(raw_val: str) -> None:
        tok = raw_val.strip()
        if not tok:
            return
        tok_path = Path.home() / ".config" / "crdroid-gh-token"
        tok_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        tok_path.write_text(tok, encoding="utf-8")
        os.chmod(tok_path, 0o600)
        _run_gh_check()

    def _run_gh_check() -> None:
        def _ask_new_token() -> None:
            streamer.queue_input({
                "label": "New GitHub PAT (saved 0600)",
                "value": "",
                "secret": True,
                "on_submit": _save_and_recheck_gh_token,
                "focus_right": True,
            })

        streamer.start(
            "GH Token Check",
            ["tools/gcp-build.sh", "gh-check"],
            on_success=lambda: st.mark_done("gh"),
            on_failure=_ask_new_token,
        )

    full = [
        {"type": "HEADER", "cat": "VM", "label": "PREP & VM"},
        {
            "type": "ACTION",
            "cat": "GIT",
            "step": "push",
            "label": "1. Commit & Push",
            "desc": "Stages all changes (git add -A), commits with your message, and pushes directly from inside the TUI.",
            "tip": "Run first whenever you updated scripts or patches so the GCP VM pulls your latest commits.",
            "cmd": "git add -A && git commit -m '<message>' && git push",
            "danger": False,
            "inline": True,
            "input": {"label": "Commit message", "default": "", "on_submit": _run_commit},
            "fn": lambda: None,
        },
        {
            "type": "ACTION",
            "cat": "VM",
            "step": "gh",
            "label": "2. GH Token Check",
            "desc": "Checks ~/.config/crdroid-gh-token permissions against GitHub. If missing or expired, automatically prompts for a new PAT, saves it (0600), and re-verifies.",
            "tip": "Run before shipping to verify or replace your GitHub PAT. Streams inline.",
            "cmd": fmt_cmd(["tools/gcp-build.sh", "gh-check"]),
            "danger": False,
            "inline": True,
            "fn": _run_gh_check,
        },
        {
            "type": "ACTION",
            "cat": "VM",
            "step": "create",
            "label": "3. Create VM",
            "desc": "Provisions a new GCP compute instance (default n2-custom-12-49152) with two 375 GB local NVMe SSDs and cloud-platform scope.",
            "tip": "Run once at the start of a build session, then run 4. Setup VM. Streams inline.",
            "cmd": fmt_cmd(["tools/gcp-build.sh", "create"]),
            "danger": False,
            "inline": True,
            "fn": lambda: streamer.start(
                "Create GCP VM",
                ["tools/gcp-build.sh", "create"],
                on_success=lambda: st.mark_done("create"),
            ),
        },
        {
            "type": "ACTION",
            "cat": "VM",
            "step": "setup",
            "label": "4. Setup VM",
            "desc": "Installs Android build packages, formats/mounts NVMe SSDs + swap, clones your repo branch, and saves VM metadata.",
            "tip": "Run right after 3. Create VM. Safe to re-run if interrupted. Streams inline.",
            "cmd": fmt_cmd(["tools/gcp-build.sh", "setup"]),
            "danger": False,
            "inline": True,
            "fn": lambda: streamer.start(
                "Setup GCP VM",
                ["tools/gcp-build.sh", "setup"],
                on_success=lambda: st.mark_done("setup"),
            ),
        },
        {"type": "SPACER"},
        {"type": "HEADER", "cat": "BACKUP", "label": "DRIVE CACHE"},
        {
            "type": "ACTION",
            "cat": "BACKUP",
            "step": "restore",
            "label": "5. Restore Drive",
            "desc": "Auto-recovers ~/.restic-pass from Drive if missing and restores .repo + ccache onto a fresh VM in tmux 'restore'.",
            "tip": "Run right after 4. Setup VM on a new VM to skip the 9-hour cold sync.",
            "cmd": fmt_cmd(["tools/drive-backup.sh", "restore"]),
            "danger": False,
            "inline": True,
            "fn": lambda: streamer.start(
                "Restore from Drive",
                ["tools/drive-backup.sh", "restore"],
                on_success=lambda: st.mark_done("restore"),
            ),
        },
        {
            "type": "ACTION",
            "cat": "BACKUP",
            "label": "Backup to Drive",
            "desc": "Creates a deduplicated restic snapshot of .repo + ccache in tmux 'backup' on the VM and uploads ~/.restic-pass to Drive.",
            "tip": "Incremental after first backup (uploads only changed chunks). Safe to close PC.",
            "cmd": fmt_cmd(["tools/drive-backup.sh", "backup"]),
            "danger": False,
            "inline": True,
            "fn": lambda: streamer.start("Backup to Drive", ["tools/drive-backup.sh", "backup"]),
        },
        {
            "type": "ACTION",
            "cat": "BACKUP",
            "label": "Backup Status",
            "desc": "Shows active backup/restore tmux sessions, latest log lines, restic snapshots, and VM NVMe disk usage.",
            "tip": "Streams directly in the right pane.",
            "cmd": fmt_cmd(["tools/drive-backup.sh", "status"]),
            "danger": False,
            "inline": True,
            "fn": lambda: streamer.start("Drive Backup Status", ["tools/drive-backup.sh", "status"]),
        },
        {
            "type": "ACTION",
            "cat": "BACKUP",
            "label": "Auth Drive",
            "desc": "Configures rclone gdrive: remote in ~/.config/rclone/rclone.conf with your Google OAuth credentials.",
            "tip": "Opens interactive OAuth prompt (only needed once per workstation).",
            "cmd": fmt_cmd(["tools/drive-backup.sh", "auth"]),
            "danger": False,
            "inline": False,
            "fn": lambda: run_cmd(["tools/drive-backup.sh", "auth"]),
        },
        {
            "type": "ACTION",
            "cat": "BACKUP",
            "label": "Reset Repo",
            "desc": "Purges the existing restic repo on Google Drive, generates a fresh ~/.restic-pass (mode 600), and uploads restic-pass.txt.",
            "tip": "Use only if you lost an old passphrase and want a clean slate.",
            "cmd": fmt_cmd(["tools/drive-backup.sh", "reset"]),
            "danger": True,
            "inline": True,
            "confirm": "Purge the entire Drive restic repo and generate a new passphrase?",
            "fn": lambda: streamer.start("Reset Drive Repo", ["tools/drive-backup.sh", "reset"]),
        },
        {"type": "SPACER"},
        {"type": "HEADER", "cat": "PIPELINE", "label": "SHIP (VM)"},
        {
            "type": "ACTION",
            "cat": "PIPELINE",
            "step": "pipeline",
            "label": "6. Full Pipeline",
            "desc": "100% unattended VM-side tmux pipeline: builds Standard + Debloat (user release), verifies both, publishes GitHub Release + both OTA feeds, runs incremental Google Drive restic backup, and self-deletes the VM (unless NO_DELETE=1).",
            "tip": "Launches inline right inside TUI! Toggle [d] NO_DELETE or [t] TAG first.",
            "cmd": fmt_cmd(["tools/gcp-build.sh", "pipeline"], p_env),
            "danger": True,
            "inline": True,
            "confirm": f"Launch Full Pipeline for '{st.tag}' ({'keep VM' if st.no_delete else 'auto-delete VM'})?",
            "fn": lambda: streamer.start(
                "Full Pipeline (VM)",
                ["tools/gcp-build.sh", "pipeline"],
                extra_env=p_env,
                on_success=lambda: (
                    st.mark_done("pipeline"),
                    streamer.start("Pipeline Logs", ["tools/gcp-build.sh", "pipeline-logs"]),
                ),
            ),
        },
        {
            "type": "ACTION",
            "cat": "PIPELINE",
            "step": "resume",
            "label": "7. Resume Pipeline",
            "desc": "Resumes the VM pipeline from the last completed checkpoint with RESUME=1: skips any variant whose zip + ~/build.prop.<channel> already exist on the VM (jumping straight to Release/OTA if all builds finished).",
            "tip": "Launches inline right inside TUI! Run 1. Commit & Push first if you fixed scripts.",
            "cmd": fmt_cmd(["tools/gcp-build.sh", "pipeline"], r_env),
            "danger": True,
            "inline": True,
            "confirm": f"Resume Pipeline (RESUME=1, from last checkpoint) for '{st.tag}' ({'keep VM' if st.no_delete else 'auto-delete VM'})?",
            "fn": lambda: streamer.start(
                "Resume Pipeline (VM)",
                ["tools/gcp-build.sh", "pipeline"],
                extra_env=r_env,
                on_success=lambda: (
                    st.mark_done("resume"),
                    streamer.start("Pipeline Logs", ["tools/gcp-build.sh", "pipeline-logs"]),
                ),
            ),
        },
        {
            "type": "ACTION",
            "cat": "PIPELINE",
            "label": "Pipeline Logs",
            "desc": "Streams ~/doha-pipeline.log live from the VM directly inside the right pane so you can monitor all 5 pipeline stages.",
            "tip": "Streams inline. Safe to close anytime; the VM tmux 'pipeline' keeps running.",
            "cmd": fmt_cmd(["tools/gcp-build.sh", "pipeline-logs"]),
            "danger": False,
            "inline": True,
            "fn": lambda: streamer.start("VM Pipeline Logs", ["tools/gcp-build.sh", "pipeline-logs"], raw_mode=False),
        },
        {
            "type": "ACTION",
            "cat": "PIPELINE",
            "label": "Validate Pipeline",
            "desc": "End-to-end verification scorecard: checks VM/tmux status, GitHub Release assets & sizes (Standard + Debloat + boot/dtbo/vbmeta), cross-validates both OTA JSON feeds against release bytes, and verifies the latest Google Drive restic snapshot.",
            "tip": "Works even after the VM auto-deletes! Streams full PASS/WARN/FAIL report inline.",
            "cmd": fmt_cmd(["tools/gcp-build.sh", "validate"], {"TAG": st.tag}),
            "danger": False,
            "inline": True,
            "fn": lambda: streamer.start("Validate Pipeline", ["tools/gcp-build.sh", "validate"], extra_env={"TAG": st.tag}),
        },
        {
            "type": "ACTION",
            "cat": "PIPELINE",
            "label": "Stop Pipeline",
            "desc": "Stops tmux 'pipeline', 'doha', and 'backup' sessions cleanly on the VM.",
            "tip": "Use only if you want to abort an active unattended pipeline.",
            "cmd": fmt_cmd(["tools/gcp-build.sh", "pipeline-stop"]),
            "danger": True,
            "inline": True,
            "confirm": "Stop tmux 'pipeline', 'doha', and 'backup' on the VM?",
            "fn": lambda: streamer.start("Stop Pipeline", ["tools/gcp-build.sh", "pipeline-stop"]),
        },
        {"type": "SPACER"},
        {"type": "HEADER", "cat": "BUILD", "label": "BUILD & LOGS"},
        {
            "type": "ACTION",
            "cat": "BUILD",
            "label": "Start Build",
            "desc": "Pulls latest pushed commits on the VM, syncs sources, applies all 32 patches, and launches crDroid build in tmux 'doha'.",
            "tip": "Streams launch output directly in the right pane without switching screens.",
            "cmd": fmt_cmd(["tools/gcp-build.sh", st.profile["flag"], "build"], b_env),
            "danger": False,
            "inline": True,
            "fn": lambda: streamer.start(
                f"Start Build ({st.profile['name']})",
                ["tools/gcp-build.sh", st.profile["flag"], "build"],
                extra_env=b_env,
            ),
        },
        {
            "type": "ACTION",
            "cat": "BUILD",
            "label": "Logs (Clean)",
            "desc": "Streams formatted, noise-filtered build logs via tools/logfmt.py directly in the right pane (suppresses compiler/AIDL/AAPT2/Kbuild noise).",
            "tip": "Click [ Full Raw ] or press w anytime to switch to raw unfiltered ~/build.log.",
            "cmd": fmt_cmd(["tools/gcp-build.sh", "logs"]),
            "danger": False,
            "inline": True,
            "fn": lambda: streamer.start("Build Logs (Clean)", ["tools/gcp-build.sh", "logs"], raw_mode=False, is_build_log=True),
        },
        {
            "type": "ACTION",
            "cat": "BUILD",
            "label": "Logs (Full Raw)",
            "desc": "Streams the entire raw ~/build.log from byte 0 completely as-is with zero filtering or reformatting.",
            "tip": "Best for inspecting full compiler errors or exact ninja lines. Click [ Clean ] to switch back.",
            "cmd": fmt_cmd(["tools/gcp-build.sh", "logs", "--full"]),
            "danger": False,
            "inline": True,
            "fn": lambda: streamer.start("Build Logs (Full Raw)", ["tools/gcp-build.sh", "logs", "--full"], raw_mode=True, is_build_log=True),
        },
        {
            "type": "ACTION",
            "cat": "BUILD",
            "label": "Build State",
            "desc": "Shows whether build.exit exists (0 = success), active tmux sessions, and the last 3 lines of ~/build.log.",
            "tip": "Quick one-shot status check in the right pane.",
            "cmd": fmt_cmd(["tools/gcp-build.sh", "state"]),
            "danger": False,
            "inline": True,
            "fn": lambda: streamer.start("Build State", ["tools/gcp-build.sh", "state"]),
        },
        {
            "type": "ACTION",
            "cat": "BUILD",
            "label": "Verify Zips",
            "desc": "Checks /mnt/build/zips on the VM for a releasable zip plus matching boot.img, dtbo.img, and vbmeta.img.",
            "tip": "Streams verification output directly in the right pane.",
            "cmd": fmt_cmd(["tools/gcp-build.sh", "verify"]),
            "danger": False,
            "inline": True,
            "fn": lambda: streamer.start("Verify Artifacts", ["tools/gcp-build.sh", "verify"]),
        },
        {
            "type": "ACTION",
            "cat": "BUILD",
            "label": "Stop Build",
            "desc": "Kills tmux 'doha' plus any lingering repo/git-remote-https sync processes cleanly on the VM.",
            "tip": "Use before restarting a sync or changing build flags.",
            "cmd": fmt_cmd(["tools/gcp-build.sh", "stop"]),
            "danger": True,
            "inline": True,
            "confirm": "Stop tmux 'doha' and any running repo/git sync on the VM?",
            "fn": lambda: streamer.start("Stop Build", ["tools/gcp-build.sh", "stop"]),
        },
        {"type": "SPACER"},
        {"type": "HEADER", "cat": "DEVICE", "label": "TOOLS & DEVICE"},
        {
            "type": "ACTION",
            "cat": "PIPELINE",
            "label": "Fetch Zips",
            "desc": "Copies all zips and images from the VM into ./gcp-out/ and verifies exact byte sizes (auto-retrying truncated transfers).",
            "tip": "Run before VM deletion if you want local flashable copies on this PC.",
            "cmd": fmt_cmd(["tools/gcp-build.sh", "fetch"]),
            "danger": False,
            "inline": True,
            "fn": lambda: streamer.start("Fetch Zips Locally", ["tools/gcp-build.sh", "fetch"]),
        },
        {
            "type": "ACTION",
            "cat": "PIPELINE",
            "label": "Publish Release",
            "desc": "Uploads all built zips/images in /mnt/build/zips to GitHub Release under the active TAG.",
            "tip": "Press [t] first to set TAG (default crdroid-YYYYMMDD). Streams inline.",
            "cmd": fmt_cmd(["tools/gcp-build.sh", "release"], {"TAG": st.tag}),
            "danger": True,
            "inline": True,
            "confirm": f"Publish /mnt/build/zips to GitHub Release tag '{st.tag}'?",
            "fn": lambda: streamer.start("Publish Release", ["tools/gcp-build.sh", "release"], extra_env={"TAG": st.tag}),
        },
        {
            "type": "ACTION",
            "cat": "PIPELINE",
            "label": "Update OTA Feed",
            "desc": "Writes ota/<channel>/doha.json and ota/<channel>/doha_changelog.txt in your repo (supports --dry-run preview).",
            "tip": "Remove --dry-run to write & push. Streams inline.",
            "cmd": f"tools/gcp-build.sh ota {shlex.quote(st.tag)} <owner/repo> [--dry-run]",
            "danger": False,
            "inline": True,
            "input": {"label": "OTA tag [--dry-run]", "default": f"{st.tag} --dry-run", "on_submit": _run_ota},
            "fn": lambda: None,
        },
        {
            "type": "ACTION",
            "cat": "PIPELINE",
            "label": "Promote Test→Std",
            "desc": "Copies the tested ota/test/doha.json entry into ota/standard/doha.json without rebuilding.",
            "tip": "Remove --dry-run to push to GitHub. Streams inline.",
            "cmd": f"tools/gcp-build.sh promote {shlex.quote(st.tag)} [--dry-run]",
            "danger": False,
            "inline": True,
            "input": {"label": "Promote tag [--dry-run]", "default": f"{st.tag} --dry-run", "on_submit": _run_promote},
            "fn": lambda: None,
        },
        {
            "type": "ACTION",
            "cat": "VM",
            "label": "SSH into VM",
            "desc": "Opens an interactive SSH terminal on the GCP build VM.",
            "tip": "Opens VM shell (switches to terminal until you exit SSH).",
            "cmd": fmt_cmd(["tools/gcp-build.sh", "ssh"]),
            "danger": False,
            "inline": False,
            "fn": lambda: run_cmd(["tools/gcp-build.sh", "ssh"], pause=False),
        },
        {
            "type": "ACTION",
            "cat": "VM",
            "label": "Attach tmux",
            "desc": "Attaches directly to the live 'doha' tmux session on the VM.",
            "tip": "Opens VM tmux (press Ctrl-B then D to detach back to TUI).",
            "cmd": fmt_cmd(["tools/gcp-build.sh", "att"]),
            "danger": False,
            "inline": False,
            "fn": lambda: run_cmd(["tools/gcp-build.sh", "att"], pause=False),
        },
        {
            "type": "ACTION",
            "cat": "VM",
            "label": "Delete VM",
            "desc": "Permanently deletes the GCP instance and its ephemeral local NVMe disks to stop cloud billing immediately.",
            "tip": "Always ensure Fetch Zips and Drive Backup finished first! Confirms inside TUI.",
            "cmd": fmt_cmd(["tools/gcp-build.sh", "delete"]),
            "danger": True,
            "inline": True,
            "confirm": "Delete the GCP VM now? (Ensure fetch & backup finished!)",
            "fn": lambda: streamer.start("Delete GCP VM", ["tools/gcp-build.sh", "delete"]),
        },
        {
            "type": "ACTION",
            "cat": "DEVICE",
            "label": "Device Check (ADB)",
            "desc": "Runs tools/device-check.sh over ADB to verify Wi-Fi, tethering, Dolby, SELinux, and EROFS mounts after flashing.",
            "tip": "Connect Moto G8 Plus via USB with ADB enabled. Streams inline.",
            "cmd": "tools/device-check.sh",
            "danger": False,
            "inline": True,
            "fn": lambda: streamer.start("Device Check (ADB)", ["tools/device-check.sh"]),
        },
        {
            "type": "ACTION",
            "cat": "DEVICE",
            "label": "Flash ROM",
            "desc": "Runs tools/flash.sh interactively to flash boot/dtbo/vbmeta and sideload the fetched ROM zip.",
            "tip": "Suspends TUI for interactive fastboot/adb prompts.",
            "cmd": "tools/flash.sh",
            "danger": True,
            "inline": False,
            "fn": lambda: run_cmd(["tools/flash.sh"]),
        },
        {
            "type": "ACTION",
            "cat": "DEVICE",
            "label": "ADB Perf Audit",
            "desc": "Checks live thermal ceiling (45°C), schedutil rate limits, lmkd PSI, app freezer, zram, and hardened sysctls over ADB.",
            "tip": "Connect Moto G8 Plus via USB with ADB enabled. Streams inline.",
            "cmd": fmt_cmd(["tools/perf-audit.sh"]),
            "danger": False,
            "inline": True,
            "fn": lambda: streamer.start("ADB Perf & Hardening Audit", ["tools/perf-audit.sh"]),
        },
        {
            "type": "ACTION",
            "cat": "DEVICE",
            "label": "Scan Bugreport",
            "desc": "Runs tools/bugreport-scan.py against a captured Android bugreport to surface panics, SELinux denials, and errors.",
            "tip": "Enter '<path>' or '<path> <area>' (diagnostics/selinux/thermal/panics). Streams inline.",
            "cmd": "tools/bugreport-scan.py [--area <area>] <bugreport.zip>",
            "danger": False,
            "inline": True,
            "input": {"label": "Bugreport path [area]", "default": "", "on_submit": _run_bugreport},
            "fn": lambda: None,
        },
    ]
    if not st.query:
        return full

    q = st.query.lower()
    return [
        item for item in full
        if item["type"] == "ACTION" and q in f"{item['label']} {item['cat']} {item['desc']} {item['cmd']}".lower()
    ]

def draw_welcome_box(win, y: int, x: int, w: int, st: State, total_actions: int) -> tuple[int, dict[str, tuple[int, int, int]]]:
    """Minimal Command Code top bar: monochrome brand + subtle dark pills + quiet hairline."""
    hdr_btns: dict[str, tuple[int, int, int]] = {}
    t_pill = f" ◐ {st.theme_name} "
    l_pill = f" ⊞ {st.layout_label} "
    nxt = st.next_step()
    done_n = st.core_done_count()
    nxt_badge = f"▶ {STEP_LABELS[nxt]}  {done_n}/6" if nxt else f"✓ all done  {done_n}/6"
    nxt_col = C_CORAL if nxt else C_GREEN

    cx = x
    cx += safe_put(win, y, cx, "✦ ", w, curses.color_pair(C_CORAL) | curses.A_BOLD)
    cx += safe_put(win, y, cx, "doha", max(0, w - (cx - x)), curses.color_pair(C_TEXT) | curses.A_BOLD)
    cx += safe_put(win, y, cx, f"  ~/amogus_doha", max(0, w - (cx - x)), curses.color_pair(C_MUTED))
    cx += safe_put(win, y, cx, f"  ⎇ {st.branch}", max(0, w - (cx - x)), curses.color_pair(C_MUTED))

    lx = x + w - disp_width(l_pill)
    tx = lx - disp_width(t_pill) - 1
    if tx > cx + 2:
        safe_put(win, y, tx, t_pill, disp_width(t_pill), curses.color_pair(C_BTN_ALT))
        hdr_btns["theme"] = (y, tx, tx + disp_width(t_pill) - 1)
        safe_put(win, y, lx, l_pill, disp_width(l_pill), curses.color_pair(C_BTN))
        hdr_btns["layout"] = (y, lx, lx + disp_width(l_pill) - 1)
        nx = tx - disp_width(nxt_badge) - 2
        if nx > cx + 2:
            safe_put(win, y, nx, nxt_badge, disp_width(nxt_badge), curses.color_pair(nxt_col))

    if st.layout_id == "zen":
        return 1, hdr_btns

    safe_put(win, y + 1, x, "─" * w, w, curses.color_pair(C_LINE))
    return 3, hdr_btns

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
    log_h = max(1, h - 4)
    text_w = max(12, w - 2)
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

    if running and n_raw == 0:
        badge, b_col = f"{spin} connecting {fmt_elapsed(elapsed)}", C_AMBER
    elif running:
        badge, b_col = f"{spin} live {fmt_elapsed(elapsed)}", C_GREEN
    elif stopped:
        badge, b_col = f"■ stopped {fmt_elapsed(elapsed)}", C_AMBER
    elif rc == 0:
        badge, b_col = f"✓ exit 0 · {fmt_elapsed(elapsed)}", C_GREEN
    else:
        badge, b_col = f"✕ exit {rc} · {fmt_elapsed(elapsed)}", C_RED

    btn_specs = []
    if is_build_log:
        btn_specs.append(("raw_toggle", " Clean " if raw_mode else " Full Raw ", C_BTN_ALT))
    btn_specs.append(("copy", " Copy All ", C_BTN))
    btn_specs.append(("zoom", " Unzoom " if zoomed else " Zoom ", C_BTN))
    btn_specs.append(("close", " ✕ ", C_BTN))

    btn_total = sum(disp_width(lbl) + 1 for _, lbl, _ in btn_specs)
    right_reserve = btn_total + disp_width(badge) + 3

    safe_put(win, y, x, f"SHELL [{title}]", max(8, w - right_reserve), curses.color_pair(C_CORAL) | curses.A_BOLD)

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

    # Row 1: Command subtitle + copy/follow status
    sub = f"└ $ {cmd_str}"
    if notice:
        sub_r = f"  {notice}"
        sub_col = C_GREEN if notice.startswith("✓") else C_AMBER
    elif running and not follow:
        sub_r = f"  [paused +{eff_sb}]"
        sub_col = C_CORAL
    elif running and n_raw == 0:
        sub_r = "  [connecting…]"
        sub_col = C_AMBER
    elif running:
        idle_s = (now - last_out_at) if last_out_at else elapsed
        if idle_s >= 5.0:
            sub_r = f"  [{n_raw} lines · silent {int(idle_s)}s]"
            sub_col = C_AMBER
        else:
            sub_r = f"  [{n_raw} lines · follow]"
            sub_col = C_GREEN
    else:
        sub_r = f"  [{n_raw} lines]"
        sub_col = C_MUTED
    safe_put(win, y + 1, x, sub, max(6, w - disp_width(sub_r) - 1), curses.color_pair(C_MUTED))
    safe_put(win, y + 1, x + w - disp_width(sub_r), sub_r, disp_width(sub_r), curses.color_pair(sub_col))

    # Row 2: Live progress bar (determinate % or animated pulse while running)
    bar_w = max(10, min(26, w // 3))
    if prog_pct is not None:
        filled = max(0, min(bar_w, int(round(bar_w * prog_pct / 100.0))))
        bar_str = "▰" * filled + "▱" * (bar_w - filled)
        pct_txt = f" {prog_pct:5.1f}%" if (prog_pct % 1) else f" {int(prog_pct):3d}%"
        detail = " · ".join(x for x in (prog_lbl, stage_lbl) if x)
        info_txt = f"{pct_txt}" + (f" · {detail}" if detail else "")
        bar_col = C_GREEN if (not running and rc == 0) else (C_RED if (not running and rc) else C_CORAL)
    elif running:
        pos = int(now * 10) % max(1, bar_w)
        chars = ["▱"] * bar_w
        for k in range(4):
            chars[(pos + k) % bar_w] = "▰"
        bar_str = "".join(chars)
        status_msg = stage_lbl if stage_lbl else ("Connecting / SSH handshake in background…" if n_raw == 0 else "Streaming live output…")
        info_txt = f" {spin} {status_msg}"
        bar_col = C_AMBER if n_raw == 0 else C_GREEN
    else:
        bar_str = ("▰" * bar_w) if rc == 0 else ("▱" * bar_w)
        info_txt = f" Completed in {fmt_elapsed(elapsed)}" if rc == 0 else (f" Stopped after {fmt_elapsed(elapsed)}" if stopped else f" Failed (exit {rc}) after {fmt_elapsed(elapsed)}")
        bar_col = C_GREEN if rc == 0 else (C_AMBER if stopped else C_RED)
    safe_put(win, y + 2, x, bar_str, bar_w, curses.color_pair(bar_col) | curses.A_BOLD)
    safe_put(win, y + 2, x + bar_w, info_txt, max(0, w - bar_w), curses.color_pair(C_SUB))

    # Row 3: Hairline rule
    safe_put(win, y + 3, x, "─" * w, w, curses.color_pair(C_LINE))

    meta = {"buttons": buttons, "log_y": log_y, "log_x": x, "log_h": log_h, "text_w": text_w, "visible": slice_lines}

    if n_raw == 0:
        if running:
            safe_put(win, log_y + 1, x, f"{spin} Working in background ({fmt_elapsed(elapsed)} elapsed)…", w, curses.color_pair(C_AMBER) | curses.A_BOLD)
            safe_put(win, log_y + 2, x, "  Connecting via SSH / gcloud or waiting for first log line.", w, curses.color_pair(C_MUTED))
            safe_put(win, log_y + 3, x, "  Press [x] or click [ ✕ ] anytime to cancel.", w, curses.color_pair(C_MUTED))
        else:
            safe_put(win, log_y, x, "(no output)", w, curses.color_pair(C_MUTED))
        return meta

    norm_sel = sorted(sel_range) if sel_range else None

    for i, ln in enumerate(slice_lines):
        if raw_mode:
            # Full raw mode: print completely as-is in crisp uniform text
            col = C_TEXT
        else:
            low = ln.lower()
            if "error" in low or "fail" in low or "fatal" in low or "missing" in low or ln.startswith("│ ✖"):
                col = C_RED
            elif "warn" in low or ln.startswith("│ ▲"):
                col = C_AMBER
            elif "completed successfully" in low or "pipeline succeeded" in low or ln.startswith("│ ✔") or ln.startswith("✓"):
                col = C_GREEN
            elif ln.startswith("===") or ln.startswith(">>>") or ln.startswith("---") or ln.startswith("│ ▸"):
                col = C_BLUE
            elif ln.startswith("│ ▰"):
                col = C_PURPLE
            else:
                col = C_SUB

        if norm_sel and norm_sel[0][0] <= i <= norm_sel[1][0]:
            (r1, c1), (r2, c2) = norm_sel
            s_col = max(0, c1) if i == r1 else 0
            e_col = min(len(ln), c2 + 1) if i == r2 else len(ln)
            if s_col > 0:
                safe_put(win, log_y + i, x, ln[:s_col], s_col, curses.color_pair(col))
            if e_col > s_col:
                safe_put(win, log_y + i, x + s_col, ln[s_col:e_col], text_w - s_col, curses.color_pair(C_LOG_SEL))
            if e_col < len(ln):
                safe_put(win, log_y + i, x + e_col, ln[e_col:], text_w - e_col, curses.color_pair(col))
        else:
            safe_put(win, log_y + i, x, ln, text_w, curses.color_pair(col))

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
        set_drag_tracking(True)
    except Exception:
        mouse_on = False

    streamer = LogStreamer()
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
    log_meta: dict = {"buttons": {}, "log_y": 0, "log_x": 0, "log_h": 0, "text_w": 0, "visible": []}

    def toggle_build_log_mode() -> None:
        if streamer.raw_mode:
            streamer.start("Build Logs (Clean)", ["tools/gcp-build.sh", "logs"], raw_mode=False, is_build_log=True)
        else:
            streamer.start("Build Logs (Full Raw)", ["tools/gcp-build.sh", "logs", "--full"], raw_mode=True, is_build_log=True)

    last_stream_ver = -1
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
            stdscr.timeout(120 if streamer.running else -1)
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
            stdscr.timeout(120 if streamer.running else -1)
        return extra

    try:
        while True:
            stdscr.timeout(120 if streamer.running else -1)
            cur_ver = streamer.version_token()
            if not need_redraw and cur_ver == last_stream_ver:
                try:
                    key = stdscr.getch()
                except KeyboardInterrupt:
                    break
                if key == -1:
                    if streamer.running:
                        need_redraw = True
                    continue
                if key == curses.KEY_RESIZE:
                    need_redraw = True
                    continue
                curses.ungetch(key)
                need_redraw = True
                continue
            last_stream_ver = cur_ver
            need_redraw = False
            _q_in = streamer.pop_input()
            if _q_in is not None and pending_input is None:
                pending_input = _q_in

            menu = build_menu(st, streamer)
            selectable = [i for i, item in enumerate(menu) if item["type"] == "ACTION"]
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

            if h < 16 or w < 56:
                msg = "Terminal too small — resize to at least 56×16 (q to quit)"
                safe_put(stdscr, max(0, h // 2), max(0, (w - len(msg)) // 2), msg, w - 1, curses.color_pair(C_CORAL))
                stdscr.refresh()
                k = stdscr.getch()
                if k in (ord("q"), ord("Q"), 27):
                    break
                continue

            mx = 2 if w >= 96 else 1
            uw = w - (mx * 2)

            # ── 1. COMMAND CODE HEADER BAR ────────────────────────────────
            top_y = 0 if (st.layout_id == "zen" or h < 22) else 1
            hdr_h, hdr_btns = draw_welcome_box(stdscr, top_y, mx, uw, st, 29)
            body_y = top_y + hdr_h

            # ── 2. DYNAMIC LAYOUT WORKSPACE (20/80, 30/70, Stacked, Zen) ──
            status_y = h - 1
            comp_bot_y = h - 2
            prompt_y = h - 3
            comp_top_y = h - 4
            body_h = max(4, comp_top_y - body_y - 1)
            wide = (uw >= 80) and (st.layout_id != "stacked")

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
                right_h = max(6, int(body_h * 0.70))
                left_h = max(3, body_h - right_h - 1)
                left_w = uw - 2
                right_x = mx + 1
                right_y = body_y + left_h + 1
                right_w = uw - 2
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
                        safe_put(stdscr, ry, list_x, item["label"], list_w, curses.color_pair(C_MUTED) | curses.A_BOLD)
                    else:
                        menu_row_map[ry] = selectable.index(m_idx)
                        is_sel = (m_idx == cur_idx)
                        step_id = item.get("step")
                        is_done = bool(step_id and step_id in st.done_steps)
                        is_next = bool(step_id and step_id == st.next_step())
                        if is_sel:
                            pfx = "❯✓" if is_done else ("❯▶" if is_next else "❯ ")
                            if item["danger"] and not is_done:
                                safe_put(stdscr, ry, list_x, pfx, 2, curses.color_pair(C_SEL_RED) | curses.A_BOLD)
                                safe_put(stdscr, ry, list_x + 2, pad_w(item["label"], list_w - 2), list_w - 2, curses.color_pair(C_SEL_RED) | curses.A_BOLD)
                            else:
                                safe_put(stdscr, ry, list_x, pfx, 2, curses.color_pair(C_SEL_BAR) | curses.A_BOLD)
                                safe_put(stdscr, ry, list_x + 2, pad_w(item["label"], list_w - 2), list_w - 2, curses.color_pair(C_SEL_BG) | curses.A_BOLD)
                        else:
                            if is_done:
                                safe_put(stdscr, ry, list_x, "✓", 1, curses.color_pair(C_GREEN) | curses.A_BOLD)
                                safe_put(stdscr, ry, list_x + 2, item["label"], list_w - 3, curses.color_pair(C_GREEN))
                            elif is_next:
                                safe_put(stdscr, ry, list_x, "▶", 1, curses.color_pair(C_CORAL) | curses.A_BOLD)
                                safe_put(stdscr, ry, list_x + 2, item["label"], list_w - 3, curses.color_pair(C_TEXT) | curses.A_BOLD)
                            elif step_id:
                                safe_put(stdscr, ry, list_x, "◻", 1, curses.color_pair(C_RED if item["danger"] else C_MUTED))
                                safe_put(stdscr, ry, list_x + 2, item["label"], list_w - 3, curses.color_pair(C_RED if item["danger"] else C_SUB))
                            elif item["danger"]:
                                safe_put(stdscr, ry, list_x, "·", 1, curses.color_pair(C_RED))
                                safe_put(stdscr, ry, list_x + 2, item["label"], list_w - 3, curses.color_pair(C_SUB))
                            else:
                                safe_put(stdscr, ry, list_x, "·", 1, curses.color_pair(C_MUTED))
                                safe_put(stdscr, ry, list_x + 2, item["label"], list_w - 3, curses.color_pair(C_SUB))

                if len(menu) > left_h:
                    sb_x = mx + left_w
                    thumb_h = max(1, int(left_h * left_h / len(menu)))
                    thumb_y = int((left_h - thumb_h) * (scroll / max(1, len(menu) - left_h)))
                    for i in range(left_h):
                        if thumb_y <= i < thumb_y + thumb_h:
                            safe_put(stdscr, body_y + i, sb_x, "┃", 1, curses.color_pair(C_CORAL))

            # ── 2B. RIGHT (80%): INLINE LOGS OR TYPOGRAPHIC GUIDE ─────────
            if streamer.active:
                sel_r = (drag_start, drag_end) if (drag_start is not None and drag_end is not None) else None
                log_meta = draw_log_pane(stdscr, right_y, right_x, right_h, right_w, streamer, zoomed=zoomed, sel_range=sel_r)
            elif cur_item is not None:
                gw = max(16, right_w - 2)
                cur_step = cur_item.get("step")
                if cur_step and cur_step in st.done_steps:
                    tag_right, tag_col = "✓ done", C_GREEN
                elif cur_step and cur_step == st.next_step():
                    tag_right, tag_col = "▶ next step", C_CORAL
                elif cur_step:
                    tag_right, tag_col = "◻ pending", C_MUTED
                elif cur_item.get("inline"):
                    tag_right, tag_col = "● inline stream", C_MUTED
                else:
                    tag_right, tag_col = "interactive", C_MUTED

                g_rows: list[tuple] = [("__HEADER__", None)]
                g_rows.append(("─" * gw, curses.color_pair(C_LINE)))
                g_rows.append(("", 0))

                for line in textwrap.wrap(cur_item["desc"], width=min(gw, 78)):
                    g_rows.append((line, curses.color_pair(C_SUB)))

                g_rows.append(("", 0))
                for idx_l, line in enumerate(textwrap.wrap(cur_item["tip"], width=min(max(12, gw - 2), 76))):
                    prefix = "└ " if idx_l == 0 else "  "
                    g_rows.append((prefix + line, curses.color_pair(C_MUTED)))

                if cur_item["danger"]:
                    g_rows.append(("└ ▲ asks [y/N] confirmation before running", curses.color_pair(C_RED)))
                if cur_step:
                    step_hint = "└ press [Space] to uncheck · [0] to reset all" if cur_step in st.done_steps else "└ press [Enter] to run · [Space] to mark done"
                    g_rows.append((step_hint, curses.color_pair(C_MUTED)))

                g_rows.append(("", 0))

                # Rounded Command Code shell card
                box_w = min(gw, 82)
                inner_w = max(10, box_w - 4)
                top_lbl = "─ shell "
                g_rows.append(("╭" + top_lbl + "─" * max(0, box_w - 2 - len(top_lbl)) + "╮", curses.color_pair(C_LINE)))

                toks = cur_item["cmd"].split(" ")
                segs = [("$", C_CORAL, True)]
                seen_c = False
                for tok in toks:
                    if not seen_c and "=" in tok and not tok.startswith("-"):
                        segs.append((tok, C_MUTED, False))
                    elif not seen_c:
                        segs.append((tok, C_TEXT, True))
                        seen_c = True
                    elif tok.startswith("-"):
                        segs.append((tok, C_MUTED, False))
                    elif tok in ("&&", "||", "|"):
                        segs.append((tok, C_MUTED, False))
                        seen_c = False
                    else:
                        segs.append((tok, C_SUB, False))

                c_lines: list[list[tuple[str, int, bool]]] = [[]]
                cw_cur = 0
                for txt_s, cid, bld in segs:
                    tw = disp_width(txt_s)
                    sep = 1 if c_lines[-1] else 0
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
                    g_rows.append(("__CMD__", (cl, box_w)))
                g_rows.append(("╰" + "─" * max(0, box_w - 2) + "╯", curses.color_pair(C_LINE)))

                # Formatted Session & Build Config Table
                g_rows.append(("", 0))
                t_style = THEMES[st.theme_idx % len(THEMES)].get("table", "rounded")
                cfg_rows = [
                    ["Branch", st.branch, "[b] toggle restructuring/erofs"],
                    ["Profile", st.profile["name"], f"[p] {st.profile['detail']}"],
                    ["Release Tag", st.tag, "[t] edit Release & OTA tag"],
                    ["Sync", "SKIP_SYNC=1" if st.skip_sync else f"SYNC_JOBS={st.sync_jobs}", "[s] skip · [n] jobs"],
                    ["VM Policy", "Keep (NO_DELETE=1)" if st.no_delete else "Auto-delete after pipeline", "[d] toggle NO_DELETE"],
                    ["Variants", st.only_variant or ("all (std/deb/van)" if st.branch == "erofs" else "all (std/deb)"), "[w] cycle single-variant test"],
                    ["Theme / Layout", f"{st.theme_name} · {st.layout_label}", "[g] theme · [v] layout"],
                    ["Pipeline Steps", f"{st.core_done_count()}/6 complete", "Next: " + (STEP_LABELS[st.next_step()] if st.next_step() else "All done")],
                ]
                g_rows.extend(build_table_rows("Active Configuration", ["Setting", "Value", "Notes"], cfg_rows, min(gw, 82), style=t_style))

                max_gs = max(0, len(g_rows) - right_h)
                guide_scroll = max(0, min(guide_scroll, max_gs))
                visible = g_rows[guide_scroll:guide_scroll + right_h]
                for i, (kind, payload) in enumerate(visible):
                    if kind == "__HEADER__":
                        safe_put(stdscr, right_y + i, right_x, cur_item["label"], gw - disp_width(tag_right) - 2, curses.color_pair(C_TEXT) | curses.A_BOLD)
                        cx_cat = right_x + gw - disp_width(tag_right)
                        if cx_cat > right_x + 4:
                            safe_put(stdscr, right_y + i, cx_cat, tag_right, disp_width(tag_right), curses.color_pair(tag_col))
                    elif kind == "__CMD__":
                        cl, bw = payload
                        safe_put(stdscr, right_y + i, right_x, "│", 1, curses.color_pair(C_LINE))
                        cx_c = right_x + 2
                        for txt_s, cid, bld in cl:
                            cx_c += safe_put(stdscr, right_y + i, cx_c, txt_s, right_x + bw - 2 - cx_c, curses.color_pair(cid) | (curses.A_BOLD if bld else 0))
                        safe_put(stdscr, right_y + i, right_x + bw - 1, "│", 1, curses.color_pair(C_LINE))
                    elif kind == "__TROW__":
                        cells, widths, vbar, is_hdr = payload
                        cx_t = right_x
                        cx_t += safe_put(stdscr, right_y + i, cx_t, vbar, 1, curses.color_pair(C_LINE))
                        for ci, cw in enumerate(widths):
                            val = cells[ci] if ci < len(cells) else ""
                            cell_txt = " " + pad_w(truncate_w(val, cw), cw) + " "
                            if is_hdr:
                                attr_t = curses.color_pair(C_CORAL) | curses.A_BOLD
                            elif ci == 0:
                                attr_t = curses.color_pair(C_TEXT) | curses.A_BOLD
                            elif ci == 1:
                                attr_t = curses.color_pair(C_GREEN if "complete" in val else C_BLUE)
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
            elif pending_input is not None or st.filtering:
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
                p_left = f"⏎ run '{sel_lbl}'   ·   / filter"
                p_right = "space check · 0 reset · tab section · q quit"
                safe_put(stdscr, prompt_y, in_x + 2, p_left, max(8, in_w - disp_width(p_right) - 4), curses.color_pair(C_SUB))
                if in_w > disp_width(p_right) + 22:
                    safe_put(stdscr, prompt_y, in_x + in_w - disp_width(p_right), p_right, disp_width(p_right), curses.color_pair(C_MUTED))

            # Quiet monochrome bottom /statusline
            s_left = (
                f"  {st.profile['name']} · jobs {st.sync_jobs} · {st.tag}"
                f" · skip-sync {'on' if st.skip_sync else 'off'}"
                f" · auto-del {'off' if st.no_delete else 'on'}"
            )
            s_right = f"g {st.theme_name} · v {st.layout_label} · steps {st.core_done_count()}/6  "
            safe_put(stdscr, status_y, mx, s_left, max(8, uw - disp_width(s_right) - 2), curses.color_pair(C_MUTED))
            if uw > disp_width(s_right) + 12:
                safe_put(stdscr, status_y, mx + uw - disp_width(s_right), s_right, disp_width(s_right), curses.color_pair(C_MUTED))

            stdscr.refresh()

            # ── 4. INPUT HANDLING ─────────────────────────────────────────
            try:
                key = stdscr.getch()
            except KeyboardInterrupt:
                break
            if key == -1:
                continue
            need_redraw = True
            if key == curses.KEY_RESIZE:
                continue

            if pending_confirm is not None:
                if key in (ord("y"), ord("Y")):
                    fn_run = pending_confirm["fn"]
                    pending_confirm = None
                    fn_run()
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
                    pending_input = None
                    cb(val)
                    if want_focus:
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
                        elif cur_item.get("confirm"):
                            pending_confirm = {"prompt": cur_item["confirm"], "fn": cur_item["fn"]}
                        elif cur_item.get("inline"):
                            cur_item["fn"]()
                            focus = "right"
                        else:
                            set_drag_tracking(False)
                            curses.endwin()
                            try:
                                cur_item["fn"]()
                            finally:
                                stdscr.clear()
                                stdscr.refresh()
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

                if pressed and streamer.active:
                    hit_btn = None
                    for b_name, (br, bx0, bx1) in log_meta.get("buttons", {}).items():
                        if my_ev == br and bx0 <= mx_ev <= bx1:
                            hit_btn = b_name
                            break
                    if hit_btn == "copy":
                        streamer.copy_all()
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
                            streamer.copy_selection(sel_txt)
                    continue

                if pressed and not in_right and my_ev in menu_row_map:
                    focus = "left"
                    sel_pos = menu_row_map[my_ev]
            elif key in (curses.KEY_RIGHT, ord("l")):
                focus = "right"
            elif key in (curses.KEY_LEFT, ord("h")):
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
                streamer.copy_all()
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
            elif streamer.active and key == ord("["):
                streamer.scroll(8 * (1 + _drain_repeat((ord("["),))))
            elif streamer.active and key == ord("]"):
                streamer.scroll(-8 * (1 + _drain_repeat((ord("]"),))))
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
            elif key == 9 and selectable:
                focus = "left"
                sel_pos = jump_category(menu, selectable, sel_pos, +1)
            elif key == curses.KEY_BTAB and selectable:
                focus = "left"
                sel_pos = jump_category(menu, selectable, sel_pos, -1)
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
            elif key in (ord("b"), ord("B")):
                target = "restructuring" if st.branch == "erofs" else "erofs"
                today_tag = f"crdroid-{datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d')}"
                dirty = subprocess.run(["git", "status", "--porcelain"], cwd=str(ROOT), capture_output=True, text=True)
                if dirty.returncode == 0 and not dirty.stdout.strip():
                    co = subprocess.run(["git", "checkout", target], cwd=str(ROOT), capture_output=True, text=True)
                    if co.returncode == 0:
                        st.branch = target
                else:
                    st.branch = target
                if st.branch == "erofs":
                    if st.tag == today_tag:
                        st.tag = f"{today_tag}-erofs"
                    st.no_delete = True
                else:
                    if st.tag == f"{today_tag}-erofs":
                        st.tag = today_tag
                    if st.only_variant == "vanilla":
                        st.only_variant = ""
            elif key in (ord("w"), ord("W")):
                opts = ("", "standard", "debloat", "vanilla") if st.branch == "erofs" else ("", "standard", "debloat")
                idx = opts.index(st.only_variant) if st.only_variant in opts else 0
                st.only_variant = opts[(idx + 1) % len(opts)]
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
                def _set_jobs(v: str) -> None:
                    v = v.strip()
                    if v.isdigit() and int(v) > 0:
                        st.sync_jobs = v
                pending_input = {"label": "SYNC_JOBS", "value": st.sync_jobs, "on_submit": _set_jobs, "focus_right": False}
            elif key == ord("t"):
                def _set_tag(v: str) -> None:
                    v = v.strip()
                    if v:
                        st.tag = v
                pending_input = {"label": "Release TAG", "value": st.tag, "on_submit": _set_tag, "focus_right": False}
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
                elif cur_item.get("confirm"):
                    pending_confirm = {"prompt": cur_item["confirm"], "fn": cur_item["fn"]}
                elif cur_item.get("inline"):
                    cur_item["fn"]()
                    focus = "right"
                else:
                    set_drag_tracking(False)
                    curses.endwin()
                    try:
                        cur_item["fn"]()
                    finally:
                        stdscr.clear()
                        stdscr.refresh()
                        if mouse_on:
                            set_drag_tracking(True)
    finally:
        set_drag_tracking(False)
        streamer.stop()


def main() -> int:
    if "--help" in sys.argv or "-h" in sys.argv:
        print(__doc__.strip())
        return 0
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        print("tools/tui.py requires an interactive terminal (TTY).", file=sys.stderr)
        return 1

    # Ensure terminal drag tracking is always cleaned up on SIGTERM
    def _on_term(_sig, _frame):
        set_drag_tracking(False)
        raise SystemExit(143)

    signal.signal(signal.SIGTERM, _on_term)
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
