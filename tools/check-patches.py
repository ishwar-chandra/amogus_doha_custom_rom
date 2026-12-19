#!/usr/bin/env python3
"""Audit unified-diff hunk header line counts across patches/**/*.patch.

Catches off-by-one @@ -old,N +new,M @@ headers before commit so `git apply`
never silently truncates trailing lines.
"""
import re
import sys
from pathlib import Path

HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def audit_patch(path: Path) -> list[str]:
    errors: list[str] = []
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    i = 0
    n = len(lines)
    while i < n:
        m = HUNK_RE.match(lines[i])
        if not m:
            i += 1
            continue
        hdr_line = i + 1
        exp_old = int(m.group(2)) if m.group(2) is not None else 1
        exp_new = int(m.group(4)) if m.group(4) is not None else 1
        got_old = 0
        got_new = 0
        i += 1
        while i < n:
            ln = lines[i]
            if (
                ln.startswith("diff --git ")
                or ln.startswith("@@ ")
                or ln.startswith("--- ")
                or ln.startswith("+++ ")
                or ln.startswith("index ")
                or ln.startswith("new file mode ")
                or ln.startswith("deleted file mode ")
                or ln.startswith("old mode ")
                or ln.startswith("new mode ")
                or ln.startswith("rename from ")
                or ln.startswith("rename to ")
                or ln.startswith("GIT binary patch")
                or ln.startswith("Binary files ")
                or ln == "-- "
            ):
                break
            if ln.startswith("\\ No newline at end of file"):
                i += 1
                continue
            if ln.startswith("-"):
                got_old += 1
            elif ln.startswith("+"):
                got_new += 1
            elif ln.startswith(" ") or ln == "":
                got_old += 1
                got_new += 1
            else:
                break
            i += 1
        if got_old != exp_old or got_new != exp_new:
            errors.append(
                f"{path}:{hdr_line}: hunk header expects (-{exp_old},+{exp_new}) "
                f"but body has (-{got_old},+{got_new})"
            )
    return errors


def main() -> int:
    root = Path(__file__).resolve().parent.parent / "patches"
    if not root.is_dir():
        print("check-patches: patches/ directory not found", file=sys.stderr)
        return 1
    patches = sorted(root.rglob("*.patch"))
    all_errors: list[str] = []
    for p in patches:
        all_errors.extend(audit_patch(p))
    if all_errors:
        print(f"FAIL: {len(all_errors)} malformed hunk header(s) found:", file=sys.stderr)
        for e in all_errors:
            print(f"  {e}", file=sys.stderr)
        return 1
    print(f"OK: {len(patches)} patches audited, 0 hunk header errors.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
