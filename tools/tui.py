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
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import textwrap
import threading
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


def init_theme() -> None:
    try:
        curses.use_default_colors()
    except curses.error:
        pass
    if curses.COLORS >= 256:
        curses.init_pair(C_CORAL,   209, -1)   # warm coral (focus)
        curses.init_pair(C_TEXT,    255, -1)   # pure white
        curses.init_pair(C_SUB,     252, -1)   # crisp off-white
        curses.init_pair(C_MUTED,   248, -1)   # clear silver
        curses.init_pair(C_LINE,    243, -1)   # visible hairline
        curses.init_pair(C_GREEN,   114, -1)   # emerald green (build / go / live)
        curses.init_pair(C_BLUE,    117, -1)   # sky blue (VM / infra / cmd)
        curses.init_pair(C_PURPLE,  141, -1)   # lavender (pipeline / release / OTA)
        curses.init_pair(C_AMBER,   221, -1)   # warm gold (backup / tips / warn)
        curses.init_pair(C_TEAL,    80,  -1)   # aqua teal (diagnostics / git)
        curses.init_pair(C_RED,     203, -1)   # coral red (danger / errors)
        curses.init_pair(C_SEL_BG,  255, 238)  # subtle slate + white
        curses.init_pair(C_SEL_BAR, 209, 238)  # coral pointer on slate
        curses.init_pair(C_SEL_RED, 255, 52)   # deep crimson + white (danger focus)
        curses.init_pair(C_BTN,     255, 24)   # clean clickable button pill
        curses.init_pair(C_BTN_ALT, 16,  141)  # lavender toggle button pill
        curses.init_pair(C_LOG_SEL, 16,  117)  # crisp sky-blue text selection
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

    def _append_locked(self, line: str) -> None:
        if len(self.lines) == self._max_lines:
            self._evicted += 1
        self.lines.append(line)
        self._seq += 1
        self._ver += 1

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
                with self._lock:
                    self.rc = rc
                    self.running = False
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
        self.tag = f"crdroid-{datetime.date.today().strftime('%Y%m%d')}"
        self.no_release = False
        self.no_ota = False
        self.no_delete = False
        self.branch = git_branch()
        self.query = ""
        self.filtering = False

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

    def pipeline_env(self) -> dict:
        env = {
            "SYNC_JOBS": self.sync_jobs,
            "TAG": self.tag,
        }
        if self.skip_sync:
            env["SKIP_SYNC"] = "1"
        if self.no_delete:
            env["NO_DELETE"] = "1"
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
        return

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
            return

    env = os.environ.copy()
    if extra_env:
        env.update({k: str(v) for k, v in extra_env.items()})
    try:
        rc = subprocess.call(argv, cwd=str(ROOT), env=env)
        if rc == 0:
            print("\n\033[38;5;114;1m✓ Completed (exit 0)\033[0m")
        else:
            print(f"\n\033[38;5;203;1m✕ Exited with code {rc}\033[0m")
    except KeyboardInterrupt:
        print("\n\033[38;5;221m■ Interrupted by user.\033[0m")
    except Exception as exc:
        print(f"\033[38;5;203;1m✕ Error:\033[0m {exc}")

    if pause:
        try:
            input("\n\033[38;5;250mPress Enter to return…\033[0m")
        except (KeyboardInterrupt, EOFError):
            pass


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
    run_cmd(["bash", "-c", f"git add -A && git commit -m {shlex.quote(msg)} && git push"])
    st.branch = git_branch()


def build_menu(st: State, streamer: LogStreamer) -> list:
    b_env = st.build_env()
    p_env = st.pipeline_env()
    f_env = st.finish_env()
    full = [
        {"type": "HEADER", "cat": "PIPELINE", "label": "Pipeline (VM)"},
        {
            "type": "ACTION",
            "cat": "PIPELINE",
            "label": "Full Pipeline (VM)",
            "desc": "100% unattended VM-side tmux pipeline: builds Standard + Debloat (user release), verifies both, publishes GitHub Release + both OTA feeds, runs incremental Google Drive restic backup, and self-deletes the VM (unless NO_DELETE=1).",
            "tip": "Safe to close/shut down your PC right after it starts! Toggle [d] NO_DELETE or [t] TAG first.",
            "cmd": fmt_cmd(["tools/gcp-build.sh", "pipeline"], p_env),
            "danger": True,
            "inline": False,
            "fn": lambda: run_cmd(
                ["tools/gcp-build.sh", "pipeline"],
                extra_env=p_env,
                confirm=f"Launch unattended VM tmux 'pipeline' for tag '{st.tag}' (both variants + release + OTA + Drive backup + {'keep VM' if st.no_delete else 'auto-delete VM'})?",
            ),
        },
        {
            "type": "ACTION",
            "cat": "PIPELINE",
            "label": "Pipeline Logs",
            "desc": "Streams ~/doha-pipeline.log live from the VM directly inside the right 80% pane so you can monitor all 5 pipeline stages.",
            "tip": "Streams inline. Safe to close anytime; the VM tmux 'pipeline' keeps running.",
            "cmd": fmt_cmd(["tools/gcp-build.sh", "pipeline-logs"]),
            "danger": False,
            "inline": True,
            "fn": lambda: streamer.start("VM Pipeline Logs", ["tools/gcp-build.sh", "pipeline-logs"], raw_mode=False),
        },
        {
            "type": "ACTION",
            "cat": "PIPELINE",
            "label": "Stop Pipeline",
            "desc": "Stops tmux 'pipeline', 'doha', and 'backup' sessions cleanly on the VM.",
            "tip": "Use only if you want to abort an active unattended pipeline.",
            "cmd": fmt_cmd(["tools/gcp-build.sh", "pipeline-stop"]),
            "danger": True,
            "inline": False,
            "fn": lambda: run_cmd(
                ["tools/gcp-build.sh", "pipeline-stop"],
                confirm="Stop tmux 'pipeline', 'doha', and 'backup' on the VM?",
            ),
        },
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
            "tip": "Press [t] first to set TAG (default crdroid-YYYYMMDD).",
            "cmd": fmt_cmd(["tools/gcp-build.sh", "release"], {"TAG": st.tag}),
            "danger": True,
            "inline": False,
            "fn": lambda: run_cmd(
                ["tools/gcp-build.sh", "release"],
                extra_env={"TAG": st.tag},
                confirm=f"Publish /mnt/build/zips to GitHub Release tag '{st.tag}'?",
            ),
        },
        {
            "type": "ACTION",
            "cat": "PIPELINE",
            "label": "Update OTA Feed",
            "desc": "Writes ota/<channel>/doha.json and ota/<channel>/doha_changelog.txt in your repo (supports --dry-run preview).",
            "tip": "Run after Publish Release so the download URL resolves.",
            "cmd": f"tools/gcp-build.sh ota {shlex.quote(st.tag)} <owner/repo> [--dry-run]",
            "danger": False,
            "inline": False,
            "fn": lambda: prompt_ota(st),
        },
        {
            "type": "ACTION",
            "cat": "PIPELINE",
            "label": "Promote Test→Std",
            "desc": "Copies the tested ota/test/doha.json entry into ota/standard/doha.json without rebuilding.",
            "tip": "Offers a --dry-run preview first before pushing to GitHub.",
            "cmd": f"tools/gcp-build.sh promote {shlex.quote(st.tag)} [--dry-run]",
            "danger": False,
            "inline": False,
            "fn": lambda: prompt_promote(st),
        },
        {"type": "SPACER"},
        {"type": "HEADER", "cat": "BUILD", "label": "Build & Logs"},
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
            "desc": "Streams formatted, noise-filtered build logs via tools/logfmt.py directly in the right 80% pane (suppresses Kotlin/shallow-clone chatter).",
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
            "inline": False,
            "fn": lambda: run_cmd(
                ["tools/gcp-build.sh", "stop"],
                confirm="Stop tmux 'doha' and any running repo/git sync on the VM?",
            ),
        },
        {"type": "SPACER"},
        {"type": "HEADER", "cat": "VM", "label": "VM & Env"},
        {
            "type": "ACTION",
            "cat": "VM",
            "label": "Create VM",
            "desc": "Provisions a new GCP compute instance (default n2-custom-12-49152) with two 375 GB local NVMe SSDs and cloud-platform scope.",
            "tip": "Run once at the start of a build session, then run Setup VM. Streams inline.",
            "cmd": fmt_cmd(["tools/gcp-build.sh", "create"]),
            "danger": False,
            "inline": True,
            "fn": lambda: streamer.start("Create GCP VM", ["tools/gcp-build.sh", "create"]),
        },
        {
            "type": "ACTION",
            "cat": "VM",
            "label": "Setup VM",
            "desc": "Installs Android build packages, formats/mounts NVMe SSDs + swap, clones your repo branch, and saves VM metadata.",
            "tip": "Run right after Create VM. Safe to re-run if interrupted. Streams inline.",
            "cmd": fmt_cmd(["tools/gcp-build.sh", "setup"]),
            "danger": False,
            "inline": True,
            "fn": lambda: streamer.start("Setup GCP VM", ["tools/gcp-build.sh", "setup"]),
        },
        {
            "type": "ACTION",
            "cat": "VM",
            "label": "GH Token Check",
            "desc": "Checks ~/.config/crdroid-gh-token permissions against GitHub so release/OTA publishing won't fail.",
            "tip": "Run before Full Pipeline to verify your PAT is valid. Streams inline.",
            "cmd": fmt_cmd(["tools/gcp-build.sh", "gh-check"]),
            "danger": False,
            "inline": True,
            "fn": lambda: streamer.start("GH Token Check", ["tools/gcp-build.sh", "gh-check"]),
        },
        {
            "type": "ACTION",
            "cat": "VM",
            "label": "SSH into VM",
            "desc": "Opens an interactive SSH terminal on the GCP build VM.",
            "tip": "Useful for configuring ~/.gitcookies or inspecting /mnt/build/src directly.",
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
            "tip": "Press Ctrl-B then D to detach safely without stopping the build.",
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
            "tip": "Always ensure Fetch Zips and Drive Backup finished first! Confirms [y/N].",
            "cmd": fmt_cmd(["tools/gcp-build.sh", "delete"]),
            "danger": True,
            "inline": False,
            "fn": lambda: run_cmd(
                ["tools/gcp-build.sh", "delete"],
                confirm="Delete the GCP VM now? (Ensure fetch & backup finished!)",
            ),
        },
        {"type": "SPACER"},
        {"type": "HEADER", "cat": "BACKUP", "label": "Drive Backup"},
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
            "label": "Restore Drive",
            "desc": "Auto-recovers ~/.restic-pass from Drive if missing and restores .repo + ccache onto a fresh VM in tmux 'restore'.",
            "tip": "Run right after Create + Setup on a new VM to skip the 9-hour cold sync.",
            "cmd": fmt_cmd(["tools/drive-backup.sh", "restore"]),
            "danger": False,
            "inline": True,
            "fn": lambda: streamer.start("Restore from Drive", ["tools/drive-backup.sh", "restore"]),
        },
        {
            "type": "ACTION",
            "cat": "BACKUP",
            "label": "Backup Status",
            "desc": "Shows active backup/restore tmux sessions, latest log lines, restic snapshots, and VM NVMe disk usage.",
            "tip": "Streams directly in the right 80% pane.",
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
            "tip": "Only needed once per workstation (or if your OAuth token expired).",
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
            "inline": False,
            "fn": lambda: run_cmd(
                ["tools/drive-backup.sh", "reset"],
                confirm="Purge the entire Drive restic repo and generate a new passphrase?",
            ),
        },
        {"type": "SPACER"},
        {"type": "HEADER", "cat": "DEVICE", "label": "Device & Git"},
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
            "tip": "Prompts for file path and optional area filter.",
            "cmd": "tools/bugreport-scan.py [--area <area>] <bugreport.zip>",
            "danger": False,
            "inline": False,
            "fn": prompt_bugreport,
        },
        {
            "type": "ACTION",
            "cat": "GIT",
            "label": "Commit & Push",
            "desc": "Displays git status -s, prompts for a commit message, stages all changes (git add -A), commits, and pushes.",
            "tip": "Push before Start Build or Full Pipeline so the GCP VM fetches your latest patches.",
            "cmd": "git add -A && git commit -m '<message>' && git push",
            "danger": False,
            "inline": False,
            "fn": lambda: quick_commit(st),
        },
    ]
    if not st.query:
        return full

    q = st.query.lower()
    return [
        item for item in full
        if item["type"] == "ACTION" and q in f"{item['label']} {item['cat']} {item['desc']} {item['cmd']}".lower()
    ]


def draw_welcome_box(win, y: int, x: int, w: int, st: State, total_actions: int) -> int:
    """Refined Claude Code-style header box with crisp spaced typography."""
    h = 5
    border = curses.color_pair(C_CORAL)
    try:
        win.addstr(y, x, "╭" + "─" * (w - 2) + "╮", border)
        for row in range(y + 1, y + h - 1):
            win.addstr(row, x, "│", border)
            win.addstr(row, x + w - 1, "│", border)
        win.addstr(y + h - 1, x, "╰" + "─" * (w - 2) + "╯", border)
    except curses.error:
        pass

    safe_put(win, y, x + 2, " ✻  A M O G U S   D O H A  ", w - 4, curses.color_pair(C_CORAL) | curses.A_BOLD)

    ix = x + 3
    iw = w - 6

    left1 = "crDroid 13.2  ·  Android 17  ·  Moto G8 Plus (doha)"
    right1 = f"⎇ {st.branch}  ·  {total_actions} actions"
    safe_put(win, y + 1, ix, left1, iw, curses.color_pair(C_TEXT) | curses.A_BOLD)
    rx1 = x + w - 3 - disp_width(right1)
    if rx1 > ix + disp_width(left1) + 2:
        safe_put(win, y + 1, rx1, right1, disp_width(right1), curses.color_pair(C_PURPLE) | curses.A_BOLD)

    cx = ix
    limit = x + w - 3
    cx += safe_put(win, y + 2, cx, "PROFILE ", limit - cx, curses.color_pair(C_MUTED))
    cx += safe_put(win, y + 2, cx, st.profile["name"], limit - cx, curses.color_pair(C_GREEN) | curses.A_BOLD)
    cx += safe_put(win, y + 2, cx, "   JOBS ", limit - cx, curses.color_pair(C_MUTED))
    cx += safe_put(win, y + 2, cx, f"{st.sync_jobs}", limit - cx, curses.color_pair(C_BLUE) | curses.A_BOLD)
    cx += safe_put(win, y + 2, cx, "   SKIP_SYNC ", limit - cx, curses.color_pair(C_MUTED))
    cx += safe_put(
        win, y + 2, cx,
        "ON" if st.skip_sync else "OFF",
        limit - cx,
        (curses.color_pair(C_AMBER) | curses.A_BOLD) if st.skip_sync else curses.color_pair(C_MUTED),
    )
    cx += safe_put(win, y + 2, cx, "   TAG ", limit - cx, curses.color_pair(C_MUTED))
    cx += safe_put(win, y + 2, cx, st.tag, limit - cx, curses.color_pair(C_PURPLE) | curses.A_BOLD)
    cx += safe_put(win, y + 2, cx, "   AUTO_DEL ", limit - cx, curses.color_pair(C_MUTED))
    safe_put(
        win, y + 2, cx,
        "OFF" if st.no_delete else "ON",
        limit - cx,
        (curses.color_pair(C_AMBER) | curses.A_BOLD) if st.no_delete else curses.color_pair(C_GREEN),
    )

    safe_put(
        win, y + 3, ix,
        "20/80 layout · / filter · tab section · p profile · n jobs · s skip-sync · t tag · d keep-VM",
        iw,
        curses.color_pair(C_MUTED),
    )
    return h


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
    log_y = y + 3
    log_h = max(1, h - 3)
    text_w = max(12, w - 2)
    (
        slice_lines, n_raw, total_v, max_sb,
        running, stopped, rc, title, cmd_str,
        follow, eff_sb, notice, raw_mode, is_build_log,
    ) = streamer.get_view(text_w, log_h)
    buttons: dict[str, tuple[int, int, int]] = {}

    if running:
        badge, b_col = "● live", C_GREEN
    elif stopped:
        badge, b_col = "■ stopped", C_AMBER
    elif rc == 0:
        badge, b_col = "✓ exit 0", C_GREEN
    else:
        badge, b_col = f"✕ exit {rc}", C_RED

    btn_specs = []
    if is_build_log:
        btn_specs.append(("raw_toggle", " Clean " if raw_mode else " Full Raw ", C_BTN_ALT))
    btn_specs.append(("copy", " Copy All ", C_BTN))
    btn_specs.append(("zoom", " Unzoom " if zoomed else " Zoom ", C_BTN))
    btn_specs.append(("close", " ✕ ", C_BTN))

    btn_total = sum(disp_width(lbl) + 1 for _, lbl, _ in btn_specs)
    right_reserve = btn_total + disp_width(badge) + 3

    safe_put(win, y, x, title, max(8, w - right_reserve), curses.color_pair(C_TEXT) | curses.A_BOLD)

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
    sub = f"$ {cmd_str}"
    if notice:
        sub_r = f"  {notice}"
        sub_col = C_GREEN if notice.startswith("✓") else C_AMBER
    elif running and not follow:
        sub_r = f"  [paused +{eff_sb}]"
        sub_col = C_CORAL
    elif running:
        sub_r = "  [follow]"
        sub_col = C_MUTED
    else:
        sub_r = f"  [{n_raw} lines]"
        sub_col = C_MUTED
    safe_put(win, y + 1, x, sub, max(6, w - disp_width(sub_r) - 1), curses.color_pair(C_MUTED))
    safe_put(win, y + 1, x + w - disp_width(sub_r), sub_r, disp_width(sub_r), curses.color_pair(sub_col))

    # Row 2: Hairline rule
    safe_put(win, y + 2, x, "─" * w, w, curses.color_pair(C_LINE))

    meta = {"buttons": buttons, "log_y": log_y, "log_x": x, "log_h": log_h, "text_w": text_w, "visible": slice_lines}

    if n_raw == 0:
        msg = "Waiting for output…" if running else "(no output)"
        safe_put(win, log_y, x, msg, w, curses.color_pair(C_MUTED))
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
    init_theme()

    mouse_on = True
    try:
        curses.mouseinterval(0)
        curses.mousemask(curses.ALL_MOUSE_EVENTS | getattr(curses, "REPORT_MOUSE_POSITION", 0))
        set_drag_tracking(True)
    except Exception:
        mouse_on = False

    st = State()
    streamer = LogStreamer()
    sel_pos = 0
    focus = "left"
    guide_scroll = 0
    last_sel_idx = -1
    zoomed = False
    dragging = False
    drag_start: tuple[int, int] | None = None
    drag_end: tuple[int, int] | None = None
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
                    continue
                if key == curses.KEY_RESIZE:
                    need_redraw = True
                    continue
                curses.ungetch(key)
                need_redraw = True
                continue
            last_stream_ver = cur_ver
            need_redraw = False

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

            # ── 1. HEADER BOX ─────────────────────────────────────────────
            top_y = 1 if h >= 24 else 0
            hdr_h = draw_welcome_box(stdscr, top_y, mx, uw, st, 27)

            body_y = top_y + hdr_h + 1
            if st.filtering or st.query:
                safe_put(stdscr, body_y, mx + 1, "/ ", 3, curses.color_pair(C_CORAL) | curses.A_BOLD)
                q_disp = st.query + ("▌" if st.filtering else "")
                safe_put(stdscr, body_y, mx + 3, q_disp, uw - 24, curses.color_pair(C_TEXT) | curses.A_BOLD)
                match_txt = f"{len(selectable)} matches  (Esc to clear)"
                safe_put(stdscr, body_y, mx + uw - disp_width(match_txt) - 1, match_txt, disp_width(match_txt), curses.color_pair(C_MUTED))
                body_y += 2

            # ── 2. STRICT 20% / 80% HAIRLINE-DIVIDED WORKSPACE ────────────
            footer_y = h - 1
            divider_y = h - 2
            body_h = max(4, divider_y - body_y)
            wide = uw >= 80

            if zoomed and streamer.active:
                left_w = 0
                left_h = 0
                right_x = mx + 1
                right_y = body_y
                right_w = uw - 2
                right_h = body_h
            elif wide:
                left_w = max(21, int(uw * 0.20))   # strict 20% left menu
                div_x = mx + left_w + 1
                right_x = div_x + 3
                right_w = max(30, (mx + uw) - right_x - 1)  # remaining ~80% right window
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
                        cm = CAT_META.get(item["cat"], CAT_META["VM"])
                        hdr_txt = f"{cm['icon']} {item['label'].upper()}"
                        safe_put(stdscr, ry, list_x, hdr_txt, list_w, curses.color_pair(cm["color"]) | curses.A_BOLD)
                    else:
                        menu_row_map[ry] = selectable.index(m_idx)
                        is_sel = (m_idx == cur_idx)
                        if is_sel:
                            if item["danger"]:
                                safe_put(stdscr, ry, list_x, "❯ ", 2, curses.color_pair(C_SEL_RED) | curses.A_BOLD)
                                safe_put(stdscr, ry, list_x + 2, pad_w(item["label"], list_w - 2), list_w - 2, curses.color_pair(C_SEL_RED) | curses.A_BOLD)
                            else:
                                safe_put(stdscr, ry, list_x, "❯ ", 2, curses.color_pair(C_SEL_BAR) | curses.A_BOLD)
                                safe_put(stdscr, ry, list_x + 2, pad_w(item["label"], list_w - 2), list_w - 2, curses.color_pair(C_SEL_BG) | curses.A_BOLD)
                        else:
                            if item["danger"]:
                                safe_put(stdscr, ry, list_x, "▲", 1, curses.color_pair(C_RED))
                                safe_put(stdscr, ry, list_x + 2, item["label"], list_w - 3, curses.color_pair(C_RED))
                            else:
                                mark = "●" if item.get("inline") else " "
                                safe_put(stdscr, ry, list_x, mark, 1, curses.color_pair(C_GREEN) if item.get("inline") else 0)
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
                gw = max(12, right_w - 2)
                cm = CAT_META.get(cur_item["cat"], CAT_META["VM"])
                tag_right = "● streams inline" if cur_item.get("inline") else f"{cm['icon']} {cur_item['cat']}"
                g_rows: list[tuple] = [("__HEADER__", None)]
                if cur_item["danger"]:
                    g_rows.append(("▲ Destructive / external — asks [y/N] confirmation before running", curses.color_pair(C_RED) | curses.A_BOLD))
                g_rows.append(("─" * gw, curses.color_pair(C_LINE)))
                g_rows.append(("", 0))
                g_rows.append(("W H A T   I T   D O E S", curses.color_pair(C_BLUE) | curses.A_BOLD))
                for line in textwrap.wrap(cur_item["desc"], width=gw):
                    g_rows.append((line, curses.color_pair(C_TEXT)))
                g_rows.append(("", 0))
                g_rows.append(("W H E N   T O   U S E", curses.color_pair(C_AMBER) | curses.A_BOLD))
                for idx_l, line in enumerate(textwrap.wrap(cur_item["tip"], width=max(10, gw - 2))):
                    prefix = "↳ " if idx_l == 0 else "  "
                    g_rows.append((prefix + line, curses.color_pair(C_AMBER)))
                g_rows.append(("", 0))
                g_rows.append(("C O M M A N D", curses.color_pair(C_PURPLE) | curses.A_BOLD))

                toks = cur_item["cmd"].split(" ")
                segs = [("$", C_GREEN, True)]
                seen_c = False
                for tok in toks:
                    if not seen_c and "=" in tok and not tok.startswith("-"):
                        segs.append((tok, C_AMBER, False))
                    elif not seen_c:
                        segs.append((tok, C_BLUE, True))
                        seen_c = True
                    elif tok.startswith("-"):
                        segs.append((tok, C_PURPLE, False))
                    elif tok in ("&&", "||", "|"):
                        segs.append((tok, C_MUTED, False))
                        seen_c = False
                    else:
                        segs.append((tok, C_TEXT, False))
                c_lines: list[list[tuple[str, int, bool]]] = [[]]
                cw_cur = 0
                cw_lim = max(10, gw - 3)
                for txt_s, cid, bld in segs:
                    tw = disp_width(txt_s)
                    sep = 1 if c_lines[-1] else 0
                    if cw_cur + sep + tw <= cw_lim:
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
                    g_rows.append(("__CMD__", cl))

                max_gs = max(0, len(g_rows) - right_h)
                guide_scroll = max(0, min(guide_scroll, max_gs))
                visible = g_rows[guide_scroll:guide_scroll + right_h]
                for i, (kind, payload) in enumerate(visible):
                    if kind == "__HEADER__":
                        safe_put(stdscr, right_y + i, right_x, cur_item["label"], gw - disp_width(tag_right) - 2, curses.color_pair(C_TEXT) | curses.A_BOLD)
                        cx_cat = right_x + gw - disp_width(tag_right)
                        if cx_cat > right_x + 4:
                            col_tag = C_GREEN if cur_item.get("inline") else cm["color"]
                            safe_put(stdscr, right_y + i, cx_cat, tag_right, disp_width(tag_right), curses.color_pair(col_tag) | curses.A_BOLD)
                    elif kind == "__CMD__":
                        safe_put(stdscr, right_y + i, right_x, "│", 1, curses.color_pair(C_PURPLE))
                        cx_c = right_x + 2
                        for txt_s, cid, bld in payload:
                            cx_c += safe_put(stdscr, right_y + i, cx_c, txt_s, right_x + gw - cx_c, curses.color_pair(cid) | (curses.A_BOLD if bld else 0))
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

            # ── 3. CLEAN FOOTER ───────────────────────────────────────────
            safe_put(stdscr, divider_y, mx, "─" * uw, uw, curses.color_pair(C_LINE))
            if st.filtering:
                foot = "type to filter · ↑↓ move · ⏎ run · esc clear"
            elif streamer.active:
                extra_w = " · w clean/raw" if streamer.is_build_log else ""
                foot = f"drag to copy · y copy all · z zoom{extra_w} · ↑↓/wheel scroll · ←/→ pane · f follow · x stop · c close · q quit"
            elif focus == "right":
                foot = "↑↓/pgup/pgdn scroll guide · ← menu · ⏎ run · / filter · q quit"
            else:
                foot = "↑↓ move · → focus right · ⏎ run · / filter · tab section · p/n/s/t/d flags · q quit"
            safe_put(stdscr, footer_y, mx + 1, foot, uw - 2, curses.color_pair(C_MUTED))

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

            if st.filtering:
                if key == 27:
                    st.filtering = False
                    st.query = ""
                    sel_pos = 0
                elif key in (curses.KEY_ENTER, 10, 13):
                    st.filtering = False
                    if cur_item is not None:
                        if cur_item.get("inline"):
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
                val = edit_setting(stdscr, "SYNC_JOBS (e.g. 2 or 4)", st.sync_jobs, mouse_on)
                if val.isdigit() and int(val) > 0:
                    st.sync_jobs = val
            elif key in (ord("t"), ord("T")):
                st.tag = edit_setting(stdscr, "Release TAG", st.tag, mouse_on)
            elif key in (curses.KEY_ENTER, 10, 13) and cur_item is not None:
                if cur_item.get("inline"):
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
