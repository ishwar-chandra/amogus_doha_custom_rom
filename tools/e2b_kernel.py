#!/usr/bin/env python3
"""E2B sandbox backend for Moto G8 Plus (doha) Linux 7.4 mainline kernel builds.

Respects E2B Hobby sandbox limits (max 8 vCPU, 8 GiB RAM, 25 GiB min free disk
/ ~30 GB total filesystem) while allowing smaller resource presets when max
capacity is not needed.

Key guarantees:
  - Auto-builds/updates the fixed-size template for the chosen preset when
    missing or when the toolchain definition changes (no manual 1-time step).
  - Auto-resumes the last paused sandbox unless --fresh is requested.
  - Pauses the sandbox on any error/failure/timeout/interrupt; deletes it ONLY
    after the build succeeds AND the core kernel image is verified locally.
  - Supports detached background execution (--bg) with persistent live log
    streaming (`logs`) so switching TUI tabs or closing the log pane never
    interrupts a running build.

Usage:
  python3 tools/e2b_kernel.py status
  python3 tools/e2b_kernel.py setup-template [--preset light|balanced|max] [--skip-cache]
  python3 tools/e2b_kernel.py build [--preset light|balanced|max] [--mode test-boot|android] [--bg]
  python3 tools/e2b_kernel.py logs [--no-follow]
  python3 tools/e2b_kernel.py stop
  python3 tools/e2b_kernel.py kill-paused
  python3 tools/e2b_kernel.py boot-latest [--fb] [--serial <id>] [--dry-run]
  python3 tools/e2b_kernel.py selftest
"""
from __future__ import annotations

import argparse
import datetime
import glob
import hashlib
import re
import select
import inspect
import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parent.parent
KEY_FILE = Path(os.environ.get("E2B_KEY_FILE", str(Path.home() / ".config" / "e2b-api-key")))
DEFAULT_TEMPLATE = os.environ.get("E2B_KERNEL_TEMPLATE", "doha-kernel-builder")
DEFAULT_TEMPLATE_IMAGE = "debian:trixie"
DEFAULT_DOHA_REPO = os.environ.get(
    "DOHA_MAINLINE_REPO", "https://github.com/ishwar-chandra/doha-mainline.git"
)
DEFAULT_DOHA_BRANCH = os.environ.get("DOHA_MAINLINE_BRANCH", "doha-bringup")
DEFAULT_LINUX_REPO = os.environ.get(
    "LINUX_REPO", "https://git.kernel.org/pub/scm/linux/kernel/git/torvalds/linux.git"
)
DEFAULT_LINUX_TAG = os.environ.get("LINUX_TAG", "v7.4")
DEFAULT_OUTDIR = ROOT / "out-mainline"

# Hard E2B Hobby sandbox ceilings (8 vCPU, 8 GiB RAM, 25 GiB free disk ≈ 30 GB total).
E2B_MAX_CPU = 8
E2B_MAX_MEMORY_MB = 8192
E2B_MAX_MIN_FREE_DISK_MB = 25600
E2B_MIN_CPU = 1
E2B_MIN_MEMORY_MB = 1024
E2B_MIN_FREE_DISK_MB = 4096


@dataclass(frozen=True)
class ResourceSpec:
    name: str
    cpu_count: int
    memory_mb: int
    min_free_disk_mb: int
    description: str


PRESETS: dict[str, ResourceSpec] = {
    "light": ResourceSpec(
        name="light",
        cpu_count=4,
        memory_mb=4096,
        min_free_disk_mb=12288,
        description="4 vCPU · 4 GB RAM · 12 GB free disk (lowest cost, great for test-boot)",
    ),
    "balanced": ResourceSpec(
        name="balanced",
        cpu_count=6,
        memory_mb=6144,
        min_free_disk_mb=16384,
        description="6 vCPU · 6 GB RAM · 16 GB free disk (recommended default)",
    ),
    "max": ResourceSpec(
        name="max",
        cpu_count=8,
        memory_mb=8192,
        min_free_disk_mb=22528,
        description="8 vCPU · 8 GB RAM · 22 GB free disk (max Hobby speed, safely under 30 GB)",
    ),
}


def clamp_resources(
    preset: str = "balanced",
    cpu_count: int | None = None,
    memory_mb: int | None = None,
    min_free_disk_mb: int | None = None,
) -> ResourceSpec:
    """Resolve preset + overrides and clamp strictly within E2B Hobby limits."""
    base = PRESETS.get(preset)
    if base is None:
        raise ValueError(f"Unknown preset '{preset}' (choose from: {', '.join(PRESETS)})")

    cpu = base.cpu_count if cpu_count is None else int(cpu_count)
    mem = base.memory_mb if memory_mb is None else int(memory_mb)
    disk = base.min_free_disk_mb if min_free_disk_mb is None else int(min_free_disk_mb)

    cpu = max(E2B_MIN_CPU, min(E2B_MAX_CPU, cpu))
    mem = max(E2B_MIN_MEMORY_MB, min(E2B_MAX_MEMORY_MB, mem))
    mem = (mem // 128) * 128
    disk = max(E2B_MIN_FREE_DISK_MB, min(E2B_MAX_MIN_FREE_DISK_MB, disk))

    return ResourceSpec(
        name=preset,
        cpu_count=cpu,
        memory_mb=mem,
        min_free_disk_mb=disk,
        description=f"{cpu} vCPU · {mem // 1024} GB RAM · {disk // 1024} GB free disk",
    )


def resolve_template_name(preset: str, override: str | None = None) -> str:
    """Return preset-specific fixed-size template name unless explicitly overridden."""
    if override:
        return override
    return f"{DEFAULT_TEMPLATE}-{preset}"


def resolve_api_key() -> str | None:
    """Return E2B API key from env or ~/.config/e2b-api-key (never echoed)."""
    env_key = os.environ.get("E2B_API_KEY", "").strip()
    if env_key:
        return env_key
    if KEY_FILE.is_file():
        try:
            key = KEY_FILE.read_text(encoding="utf-8").strip()
            if key:
                return key
        except OSError:
            pass
    return None


def import_e2b():
    """Import the e2b Python SDK with a clear install hint if missing."""
    try:
        import e2b  # type: ignore
        return e2b
    except ImportError as exc:
        raise RuntimeError(
            "Python package 'e2b' is not installed. On Debian 13 run:\n"
            "  python3 -m pip install --user --break-system-packages --upgrade e2b"
        ) from exc


def build_template_setup_script() -> str:
    """Shell command run during E2B template build to prepare kernel toolchain."""
    return " && ".join(
        [
            "export DEBIAN_FRONTEND=noninteractive",
            "apt-get update",
            (
                "apt-get install -y --no-install-recommends "
                "ca-certificates curl git clang lld llvm make bc bison flex m4 "
                "cpio xz-utils zstd python3 mkbootimg libssl-dev libelf-dev "
                "libclang-dev pkg-config gcc libc6-dev kmod file tar"
            ),
            "rm -rf /var/lib/apt/lists/*",
            "mkdir -p /opt/aosp-shim/prebuilts/build-tools/common "
            "/opt/aosp-shim/prebuilts/build-tools/linux-x86/bin "
            "/opt/aosp-shim/system/tools/mkbootimg",
            "ln -sfn /usr/share/bison /opt/aosp-shim/prebuilts/build-tools/common/bison",
            "ln -sfn /usr/bin/m4 /opt/aosp-shim/prebuilts/build-tools/linux-x86/bin/m4",
            "ln -sfn /usr/bin/mkbootimg /opt/aosp-shim/system/tools/mkbootimg/mkbootimg.py",
            "export RUSTUP_HOME=/opt/rust/rustup CARGO_HOME=/opt/rust/cargo",
            "mkdir -p /opt/rust",
            "curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs "
            "| sh -s -- -y --default-toolchain 1.91.1 --profile minimal --component rust-src",
            "/opt/rust/cargo/bin/cargo install --locked bindgen-cli --version 0.71.1",
            "chmod -R a+rX /opt/rust /opt/aosp-shim",
            "id -u user >/dev/null 2>&1 || useradd -m -s /bin/bash user",
            "clang --version && ld.lld --version && /opt/rust/cargo/bin/rustc --version && /opt/rust/cargo/bin/bindgen --version",
        ]
    )


def template_fingerprint(spec: ResourceSpec) -> str:
    """Stable hash of the base image, toolchain script, and resource sizing."""
    payload = f"{DEFAULT_TEMPLATE_IMAGE}|{spec.cpu_count}|{spec.memory_mb}|{spec.min_free_disk_mb}|{build_template_setup_script()}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _load_template_stamps(outdir: Path) -> dict[str, str]:
    f = outdir / ".e2b-templates.json"
    if not f.is_file():
        return {}
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_template_stamp(outdir: Path, tmpl_name: str, fp: str) -> None:
    stamps = _load_template_stamps(outdir)
    stamps[tmpl_name] = fp
    try:
        outdir.mkdir(parents=True, exist_ok=True)
        (outdir / ".e2b-templates.json").write_text(
            json.dumps(stamps, indent=2) + "\n", encoding="utf-8"
        )
    except OSError:
        pass


def build_remote_kernel_script(
    *,
    mode: str,
    doha_repo: str,
    doha_branch: str,
    linux_repo: str,
    linux_tag: str,
    name: str,
    no_cfi: bool,
    no_firmware: bool,
    cmdline_extra: str,
    jobs: int,
) -> str:
    """Generate the self-contained, step-resumable bash script executed inside E2B."""
    if mode not in ("test-boot", "android"):
        raise ValueError(f"Invalid mode '{mode}' (expected 'test-boot' or 'android')")

    android_flag = "1" if mode == "android" else "0"
    no_cfi_flag = "1" if no_cfi else "0"
    no_fw_flag = "1" if no_firmware else "0"
    steps = "config kernel panels" if mode == "android" else "config kernel panels headers initramfs bootimg"
    expected_core = f"{name}.img" if mode == "test-boot" else "Image.gz"

    return f"""#!/usr/bin/env bash
set -euo pipefail

export PATH="/opt/rust/cargo/bin:/usr/bin:/bin:$PATH"
export RUSTUP_HOME=/opt/rust/rustup
export CARGO_HOME=/opt/rust/cargo

WORK="$HOME/doha-e2b"
# On debian:trixie /tmp is a small RAM tmpfs (~3.9G); migrate any paused /tmp/doha-e2b onto root disk.
if [ -d /tmp/doha-e2b ] && [ ! -L /tmp/doha-e2b ]; then
  echo ">>> Migrating /tmp/doha-e2b (tmpfs) -> $WORK (root disk) to keep compiled objects..."
  rm -rf "$WORK"
  mv /tmp/doha-e2b "$WORK"
  ln -s "$WORK" /tmp/doha-e2b
  WORK=/tmp/doha-e2b
elif [ -L /tmp/doha-e2b ]; then
  WORK=/tmp/doha-e2b
fi
DOHA_DIR="$WORK/doha-mainline"
KSRC="$WORK/linux-src"
KOUT="$WORK/kernel-out"
OUTDIR="$WORK/out"
LOGDIR="$OUTDIR/logs"
ARTDIR="$WORK/artifacts"
STEPDIR="$WORK/.steps-{mode}"
mkdir -p "$WORK" "$KOUT" "$OUTDIR" "$LOGDIR" "$ARTDIR" "$STEPDIR"
export TMPDIR="$WORK/tmp"
mkdir -p "$TMPDIR"

echo ">>> [1/5] Environment & toolchain check"
echo "CPU cores: $(nproc) (using -j{jobs}) | RAM: $(free -h | awk '/^Mem:/{{print $2}}')"
clang --version | head -n 1
df -h "$HOME"

if [ -s "$ARTDIR/SHA256SUMS" ] && [ -s "$ARTDIR/{expected_core}" ]; then
  echo ">>> Already-built artifacts found in $ARTDIR — skipping rebuild and proceeding to download"
  ln -sfn "$ARTDIR" /tmp/doha-e2b-artifacts
  ls -lh "$ARTDIR"
  exit 0
fi

echo ">>> [2/5] Preparing doha-mainline ({doha_branch})"
if [ -d "$DOHA_DIR/.git" ]; then
  OLD_SHA="$(git -C "$DOHA_DIR" rev-parse --short HEAD 2>/dev/null || true)"
  OLD_PATCH_TREE="$(git -C "$DOHA_DIR" rev-parse HEAD:mainline/patches 2>/dev/null || true)"
  git -C "$DOHA_DIR" fetch --depth=1 origin {shlex.quote(doha_branch)}
  git -C "$DOHA_DIR" checkout -B {shlex.quote(doha_branch)} "origin/{doha_branch}"
  NEW_SHA="$(git -C "$DOHA_DIR" rev-parse --short HEAD)"
  NEW_PATCH_TREE="$(git -C "$DOHA_DIR" rev-parse HEAD:mainline/patches 2>/dev/null || true)"
  if [ "$OLD_SHA" = "$NEW_SHA" ]; then
    echo "[COMMIT] doha-mainline ({doha_branch} @ $NEW_SHA) — $(git -C "$DOHA_DIR" log -1 --format=%s) [up-to-date]"
  else
    echo "[COMMIT] doha-mainline ({doha_branch} @ $NEW_SHA) — $(git -C "$DOHA_DIR" log -1 --format=%s) [updated $OLD_SHA -> $NEW_SHA]"
    if [ -n "$OLD_PATCH_TREE" ] && [ "$OLD_PATCH_TREE" != "$NEW_PATCH_TREE" ]; then
      echo ">>> Kernel patches changed ($OLD_PATCH_TREE -> $NEW_PATCH_TREE); invalidating cached Linux tree & kernel stamps"
      rm -f "$KSRC/.doha-patches-applied" "$STEPDIR/config.done" "$STEPDIR/kernel.done" "$STEPDIR/panels.done" "$STEPDIR/headers.done"
    fi
  fi
else
  git clone --depth=1 --branch {shlex.quote(doha_branch)} --single-branch {shlex.quote(doha_repo)} "$DOHA_DIR"
  echo "[COMMIT] doha-mainline ({doha_branch} @ $(git -C "$DOHA_DIR" rev-parse --short HEAD)) — $(git -C "$DOHA_DIR" log -1 --format=%s)"
fi

echo ">>> [3/5] Preparing Linux {linux_tag} and applying doha patches"
if [ -f "$KSRC/.doha-patches-applied" ]; then
  echo "Reusing already-patched Linux tree in $KSRC"
else
  rm -rf "$KSRC"
  git clone --depth=1 --branch {shlex.quote(linux_tag)} --single-branch {shlex.quote(linux_repo)} "$KSRC"
  git -C "$KSRC" config user.name "doha-e2b"
  git -C "$KSRC" config user.email "doha-e2b@localhost"
  shopt -s nullglob
  PATCHES=("$DOHA_DIR"/mainline/patches/*.patch)
  if [ "${{#PATCHES[@]}}" -gt 0 ]; then
    git -C "$KSRC" am --3way "${{PATCHES[@]}}"
    echo "Applied ${{#PATCHES[@]}} patch(es) cleanly."
  else
    echo "Warning: no patches found in $DOHA_DIR/mainline/patches/"
  fi
  touch "$KSRC/.doha-patches-applied"
fi

echo ">>> [4/5] Building Linux {linux_tag} mainline kernel (mode={mode})"
export AOSP=/opt/aosp-shim
export CLANG=/usr
export RUSTC=/opt/rust/cargo/bin/rustc
export BINDGEN=/opt/rust/cargo/bin/bindgen
export KSRC KOUT OUTDIR LOGDIR
export NAME={shlex.quote(name)}
export ANDROID={android_flag}
export NO_CFI={no_cfi_flag}
export NO_FIRMWARE={no_fw_flag}
export CMDLINE_EXTRA={shlex.quote(cmdline_extra)}

step_is_done() {{
  local s="$1"
  case "$s" in
    config)
      # Never overwrite a valid .config on resume (make defconfig would force a full recompile).
      [ -f "$KOUT/.config" ] && [ -f "$KOUT/.doha-config-stamp" ] && grep -qx "android=$ANDROID" "$KOUT/.doha-config-stamp"
      ;;
    kernel)
      [ -f "$STEPDIR/kernel.done" ] && [ -s "$KOUT/arch/arm64/boot/Image.gz" ] && [ -s "$KOUT/arch/arm64/boot/dts/qcom/sm6125-motorola-doha.dtb" ]
      ;;
    panels)
      [ -f "$STEPDIR/panels.done" ]
      ;;
    headers)
      [ -f "$STEPDIR/headers.done" ] && [ -d "$KOUT/usr/include" ]
      ;;
    initramfs)
      [ -f "$STEPDIR/initramfs.done" ] && [ -s "$OUTDIR/$NAME/initramfs-doha.cpio.xz" ]
      ;;
    bootimg)
      [ -f "$STEPDIR/bootimg.done" ] && [ -s "$OUTDIR/$NAME.img" ] && [ -s "$OUTDIR/$NAME-fb.img" ]
      ;;
    *)
      return 1
      ;;
  esac
}}

for step in {steps}; do
  if step_is_done "$step"; then
    echo ">>> Skipping mainline/build.sh $step (already completed in resumed sandbox)"
    continue
  fi
  echo ">>> Running mainline/build.sh $step"
  "$DOHA_DIR/mainline/build.sh" "$step"
  touch "$STEPDIR/$step.done"
done

echo ">>> [5/5] Collecting artifacts"
cp "$KOUT/arch/arm64/boot/Image.gz" "$ARTDIR/Image.gz"
cp "$KOUT/arch/arm64/boot/dts/qcom/sm6125-motorola-doha.dtb" "$ARTDIR/sm6125-motorola-doha.dtb"
cat "$ARTDIR/Image.gz" "$ARTDIR/sm6125-motorola-doha.dtb" > "$ARTDIR/Image.gz-dtb"
cp "$KOUT/.config" "$ARTDIR/kernel.config"

if [ -f "$OUTDIR/$NAME.img" ]; then
  cp "$OUTDIR/$NAME.img" "$ARTDIR/$NAME.img"
fi
if [ -f "$OUTDIR/$NAME-fb.img" ]; then
  cp "$OUTDIR/$NAME-fb.img" "$ARTDIR/$NAME-fb.img"
fi
if [ -d "$KOUT/doha-camera-modules" ]; then
  tar -czf "$ARTDIR/doha-camera-modules.tar.gz" -C "$KOUT" doha-camera-modules
fi

(cd "$ARTDIR" && sha256sum * > SHA256SUMS)
ln -sfn "$ARTDIR" /tmp/doha-e2b-artifacts
ls -lh "$ARTDIR"
echo ">>> E2B kernel build complete"
"""

def _filter_kwargs(fn, kwargs: dict) -> dict:
    """Keep only keyword arguments supported by the installed e2b SDK version."""
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return kwargs
    if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()):
        return kwargs
    return {k: v for k, v in kwargs.items() if k in sig.parameters}


def _save_paused_sandbox(sandbox_id: str, outdir: Path) -> None:
    try:
        outdir.mkdir(parents=True, exist_ok=True)
        (outdir / ".last-e2b-sandbox").write_text(sandbox_id.strip() + "\n", encoding="utf-8")
    except OSError:
        pass


def _load_paused_sandbox(outdir: Path) -> str | None:
    f = outdir / ".last-e2b-sandbox"
    if not f.is_file():
        return None
    try:
        val = f.read_text(encoding="utf-8").strip()
        return val or None
    except OSError:
        return None


def _clear_paused_sandbox(outdir: Path) -> None:
    f = outdir / ".last-e2b-sandbox"
    try:
        if f.exists():
            f.unlink()
    except OSError:
        pass





def _discover_remote_paused_sandbox(e2b, key: str) -> str | None:
    """Fallback: ask E2B API for an existing paused/running doha-kernel sandbox if local state was lost."""
    Sandbox = e2b.Sandbox
    list_fn = getattr(Sandbox, "list", None)
    if not callable(list_fn):
        return None
    try:
        kwargs = _filter_kwargs(list_fn, {"api_key": key})
        SandboxQuery = getattr(e2b, "SandboxQuery", None)
        SandboxState = getattr(e2b, "SandboxState", None)
        if SandboxQuery is not None and SandboxState is not None:
            states = [s for s in (getattr(SandboxState, "PAUSED", None), getattr(SandboxState, "RUNNING", None)) if s is not None]
            if states and "query" in inspect.signature(list_fn).parameters:
                kwargs["query"] = SandboxQuery(state=states)
        paginator = list_fn(**kwargs)
        items = paginator.next_items() if hasattr(paginator, "next_items") else list(paginator)
        for item in items or []:
            meta = getattr(item, "metadata", None) or {}
            name = str(getattr(item, "name", "") or "")
            sbx_id = str(getattr(item, "sandbox_id", "") or "")
            if not sbx_id:
                continue
            if meta.get("app") == "doha-kernel" or name.startswith(DEFAULT_TEMPLATE):
                return sbx_id
    except Exception:
        return None
    return None

def _parse_sha256sums(text: str) -> dict[str, str]:
    """Parse standard sha256sum output into {filename: hex_digest}."""
    out: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        parts = line.split(None, 1)
        if len(parts) == 2 and len(parts[0]) == 64:
            digest = parts[0].lower()
            fname = parts[1].lstrip("*").strip()
            if fname and "/" not in fname:
                out[fname] = digest
    return out


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest().lower()


def _detect_remote_artifacts_dir(sbx, expected_core: str) -> str | None:
    """Return remote artifacts directory if SHA256SUMS + expected core artifact already exist."""
    cmd = (
        f'for d in /tmp/doha-e2b-artifacts "$HOME/doha-e2b/artifacts" /tmp/doha-e2b/artifacts; do '
        f'if [ -s "$d/SHA256SUMS" ] && [ -s "$d/{shlex.quote(expected_core)}" ]; then '
        f'echo "$d"; break; fi; done'
    )
    try:
        res = sbx.commands.run(cmd, timeout=30)
        found = (getattr(res, "stdout", "") or "").strip()
        return found or None
    except Exception:
        return None


def _download_file_with_retry(
    sbx,
    remote_path: str,
    dest: Path,
    *,
    expected_sha256: str | None = None,
    retries: int = 4,
) -> tuple[int, str, bool]:
    """Download a file from E2B with SHA-256 skip-if-present, HTTP/1.1 stream, and retry backoff.

    Returns (size_bytes, sha256_hex, skipped_cached).
    """
    if expected_sha256 and dest.is_file() and dest.stat().st_size > 0:
        local_sha = _file_sha256(dest)
        if local_sha == expected_sha256:
            return dest.stat().st_size, local_sha, True

    last_exc: Exception | None = None
    tmp_dest = dest.with_name(dest.name + ".part")
    for attempt in range(1, retries + 1):
        try:
            try:
                stream = sbx.files.read(remote_path, format="stream")
                h = hashlib.sha256()
                total = 0
                with tmp_dest.open("wb") as fh:
                    for chunk in stream:
                        b = bytes(chunk)
                        fh.write(b)
                        h.update(b)
                        total += len(b)
                got_sha = h.hexdigest().lower()
            except TypeError:
                data = bytes(sbx.files.read(remote_path, format="bytes"))
                tmp_dest.write_bytes(data)
                total = len(data)
                got_sha = hashlib.sha256(data).hexdigest().lower()

            if expected_sha256 and got_sha != expected_sha256:
                raise RuntimeError(
                    f"SHA-256 mismatch for {dest.name}: got {got_sha[:12]}, expected {expected_sha256[:12]}"
                )
            tmp_dest.replace(dest)
            return total, got_sha, False
        except Exception as exc:
            last_exc = exc
            try:
                if tmp_dest.exists():
                    tmp_dest.unlink()
            except OSError:
                pass
            if attempt < retries:
                wait_s = attempt * 2
                print(f"  ▲ Download retry {attempt}/{retries - 1} for {dest.name} in {wait_s}s ({exc})", flush=True)
                time.sleep(wait_s)
    raise RuntimeError(f"Failed to download {remote_path} after {retries} attempts: {last_exc}") from last_exc

def _pause_sandbox(sbx) -> bool:
    """Pause sandbox (preserving disk + state) instead of killing it."""
    for method in ("pause", "beta_pause"):
        fn = getattr(sbx, method, None)
        if callable(fn):
            fn()
            return True
    return False


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _running_bg_pid(outdir: Path) -> int | None:
    pf = outdir / "e2b.pid"
    if not pf.is_file():
        return None
    try:
        pid = int(pf.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None
    return pid if _pid_alive(pid) else None


def _ensure_template_built(
    *,
    e2b,
    key: str,
    spec: ResourceSpec,
    tmpl_name: str,
    outdir: Path,
    force_rebuild: bool = False,
    skip_cache: bool = False,
) -> None:
    """Build or update the E2B template automatically when missing or stale."""
    want_fp = template_fingerprint(spec)
    stamps = _load_template_stamps(outdir)
    if not force_rebuild and stamps.get(tmpl_name) == want_fp:
        return

    reason = "forced rebuild" if force_rebuild else (
        "toolchain updated (debian:trixie / Clang 19)" if tmpl_name in stamps else "first-time setup"
    )
    print(f">>> [0/5] Building E2B template '{tmpl_name}' ({spec.description}; {reason})", flush=True)

    Template = e2b.Template
    default_build_logger = getattr(e2b, "default_build_logger", None)
    tmpl = (
        Template()
        .from_image(DEFAULT_TEMPLATE_IMAGE)
        .set_user("root")
        .run_cmd(build_template_setup_script())
        .set_user("user")
    )
    build_kwargs = {
        "cpu_count": spec.cpu_count,
        "memory_mb": spec.memory_mb,
        "min_free_disk_mb": spec.min_free_disk_mb,
        "skip_cache": bool(skip_cache),
        "api_key": key,
    }
    if default_build_logger is not None:
        build_kwargs["on_build_logs"] = default_build_logger()

    filtered = _filter_kwargs(Template.build, build_kwargs)
    info = Template.build(tmpl, tmpl_name, **filtered)
    _save_template_stamp(outdir, tmpl_name, want_fp)
    print(f"✔ Template ready: {info}", flush=True)


def cmd_status(_args: argparse.Namespace) -> int:
    key = resolve_api_key()
    sdk_ok = False
    sdk_ver = "missing"
    try:
        e2b = import_e2b()
        sdk_ok = True
        sdk_ver = getattr(e2b, "__version__", "installed")
    except RuntimeError:
        pass

    print("E2B Mainline Kernel Backend Status")
    print(f"  e2b Python SDK : {'OK (' + sdk_ver + ')' if sdk_ok else 'MISSING (python3 -m pip install --user --break-system-packages --upgrade e2b)'}")
    print(f"  E2B API Key    : {'OK' if key else f'MISSING (set E2B_API_KEY or save to {KEY_FILE})'}")
    print(f"  Template Base  : {DEFAULT_TEMPLATE}-<preset> ({DEFAULT_TEMPLATE_IMAGE}, Clang 19)")
    print(f"  Limits (Hobby) : max {E2B_MAX_CPU} vCPU · {E2B_MAX_MEMORY_MB // 1024} GB RAM · {E2B_MAX_MIN_FREE_DISK_MB // 1024} GB free disk (~30 GB total)")

    bg_pid = _running_bg_pid(DEFAULT_OUTDIR)
    print(f"  Active Build   : {'RUNNING (PID ' + str(bg_pid) + ')' if bg_pid else 'idle'}")
    paused_id = _load_paused_sandbox(DEFAULT_OUTDIR)
    print(f"  Paused Sandbox : {paused_id or 'none'}")

    latest = DEFAULT_OUTDIR / "latest-e2b"
    print(f"  Latest Output  : {latest.resolve() if latest.exists() else 'none yet'}")
    return 0 if (sdk_ok and key) else 1


def cmd_setup_template(args: argparse.Namespace) -> int:
    key = resolve_api_key()
    if not key:
        print(f"ERROR: E2B_API_KEY not set and {KEY_FILE} not found.", file=sys.stderr)
        return 1
    e2b = import_e2b()
    os.environ["E2B_API_KEY"] = key
    spec = clamp_resources(
        preset=args.preset,
        cpu_count=args.cpu,
        memory_mb=args.memory_mb,
        min_free_disk_mb=args.min_free_disk_mb,
    )
    tmpl_name = resolve_template_name(spec.name, args.template)
    _ensure_template_built(
        e2b=e2b,
        key=key,
        spec=spec,
        tmpl_name=tmpl_name,
        outdir=DEFAULT_OUTDIR,
        force_rebuild=True,
        skip_cache=bool(args.skip_cache),
    )
    return 0


def _spawn_background_build(args: argparse.Namespace) -> int:
    outdir_root = Path(args.outdir)
    outdir_root.mkdir(parents=True, exist_ok=True)
    active_pid = _running_bg_pid(outdir_root)
    if active_pid:
        print(f"E2B build is already running in background (PID {active_pid}).")
        print("Re-attach with: python3 tools/e2b_kernel.py logs")
        return 0

    log_file = outdir_root / "e2b-live.log"
    exit_file = outdir_root / "e2b.exit"
    pid_file = outdir_root / "e2b.pid"
    try:
        if exit_file.exists():
            exit_file.unlink()
    except OSError:
        pass

    child_argv = [
        sys.executable,
        "-u",
        str(Path(__file__).resolve()),
        "build",
        "--preset", args.preset,
        "--mode", args.mode,
        "--doha-repo", args.doha_repo,
        "--doha-branch", args.doha_branch,
        "--linux-repo", args.linux_repo,
        "--linux-tag", args.linux_tag,
        "--name", args.name,
        "--cmdline-extra", args.cmdline_extra,
        "--outdir", str(outdir_root),
        "--timeout", str(args.timeout),
        "--_bg-worker",
    ]
    if args.cpu is not None:
        child_argv.extend(["--cpu", str(args.cpu)])
    if args.memory_mb is not None:
        child_argv.extend(["--memory-mb", str(args.memory_mb)])
    if args.min_free_disk_mb is not None:
        child_argv.extend(["--min-free-disk-mb", str(args.min_free_disk_mb)])
    if args.template:
        child_argv.extend(["--template", args.template])
    if args.no_cfi:
        child_argv.append("--no-cfi")
    if args.with_firmware:
        child_argv.append("--with-firmware")
    if args.fresh:
        child_argv.append("--fresh")
    if args.sandbox_id:
        child_argv.extend(["--sandbox-id", args.sandbox_id])
    if args.rebuild_template:
        child_argv.append("--rebuild-template")

    with open(log_file, "w", encoding="utf-8", buffering=1) as lf:
        lf.write(f">>> Starting detached E2B Mainline Kernel build ({args.preset} · {args.mode})\n")
        lf.flush()
        proc = subprocess.Popen(
            child_argv,
            cwd=str(ROOT),
            stdin=subprocess.DEVNULL,
            stdout=lf,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    pid_file.write_text(f"{proc.pid}\n", encoding="utf-8")
    print(f"✔ Started background E2B build (PID {proc.pid}) -> {log_file}")
    return 0


def cmd_build(args: argparse.Namespace) -> int:
    spec = clamp_resources(
        preset=args.preset,
        cpu_count=args.cpu,
        memory_mb=args.memory_mb,
        min_free_disk_mb=args.min_free_disk_mb,
    )
    outdir_root = Path(args.outdir)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    out_dir = outdir_root / f"e2b-{args.mode}-{stamp}"
    tmpl_name = resolve_template_name(spec.name, args.template)

    script = build_remote_kernel_script(
        mode=args.mode,
        doha_repo=args.doha_repo,
        doha_branch=args.doha_branch,
        linux_repo=args.linux_repo,
        linux_tag=args.linux_tag,
        name=args.name,
        no_cfi=args.no_cfi,
        no_firmware=not args.with_firmware,
        cmdline_extra=args.cmdline_extra,
        jobs=spec.cpu_count,
    )

    if args.dry_run:
        print(f"[DRY RUN] Template={tmpl_name} | Preset={spec.name} ({spec.description})")
        print(f"[DRY RUN] Output dir={out_dir}")
        print(script)
        return 0

    if args.bg and not args._bg_worker:
        return _spawn_background_build(args)

    rc_final = 1
    try:
        rc_final = _run_build_foreground(args, spec, tmpl_name, outdir_root, out_dir, script)
        return rc_final
    finally:
        if args._bg_worker:
            try:
                (outdir_root / "e2b.exit").write_text(f"{rc_final}\n", encoding="utf-8")
                pf = outdir_root / "e2b.pid"
                if pf.exists():
                    pf.unlink()
            except OSError:
                pass


def _run_build_foreground(
    args: argparse.Namespace,
    spec: ResourceSpec,
    tmpl_name: str,
    outdir_root: Path,
    out_dir: Path,
    script: str,
) -> int:
    key = resolve_api_key()
    if not key:
        print(f"ERROR: E2B_API_KEY not set and {KEY_FILE} not found.", file=sys.stderr)
        return 1

    try:
        e2b = import_e2b()
    except RuntimeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    os.environ["E2B_API_KEY"] = key
    outdir_root.mkdir(parents=True, exist_ok=True)
    Sandbox = e2b.Sandbox
    expected_core = f"{args.name}.img" if args.mode == "test-boot" else "Image.gz"

    # 1. Auto-resume saved paused sandbox unless --fresh or --rebuild-template was requested.
    sbx = None
    resume_id = ""
    if not args.fresh and not args.rebuild_template:
        resume_id = args.sandbox_id or (_load_paused_sandbox(outdir_root) or "")
        if not resume_id:
            found_id = _discover_remote_paused_sandbox(e2b, key)
            if found_id:
                resume_id = found_id
                _save_paused_sandbox(resume_id, outdir_root)
                print(f">>> Found existing E2B sandbox '{resume_id}' via E2B API — resuming instead of creating a new one", flush=True)

    if resume_id:
        print(f">>> Resuming paused E2B sandbox '{resume_id}' (timeout={args.timeout}s)", flush=True)
        connect_kwargs = _filter_kwargs(
            Sandbox.connect,
            {"timeout": int(args.timeout), "api_key": key},
        )
        last_conn_exc: Exception | None = None
        for attempt in range(1, 6):
            try:
                sbx = Sandbox.connect(resume_id, **connect_kwargs)
                break
            except Exception as exc:
                last_conn_exc = exc
                msg = str(exc).lower()
                if "not found" in msg or "404" in msg or "doesn't exist" in msg:
                    print(f"Paused sandbox '{resume_id}' no longer exists on E2B; starting fresh.", flush=True)
                    _clear_paused_sandbox(outdir_root)
                    sbx = None
                    resume_id = ""
                    last_conn_exc = None
                    break
                if attempt < 5:
                    wait_s = attempt * 3
                    print(f"  ▲ Resume retry {attempt}/4 for sandbox '{resume_id}' in {wait_s}s ({exc})", flush=True)
                    time.sleep(wait_s)
        if sbx is None and last_conn_exc is not None:
            print(
                f"ERROR: Could not reconnect to paused sandbox '{resume_id}' due to a transient error: {last_conn_exc}\n"
                f"Keeping '{resume_id}' saved so your build is not lost. Re-run to retry, or toggle Fresh to start over.",
                file=sys.stderr,
                flush=True,
            )
            return 1

    # 2. Ensure template exists & matches current debian:trixie/Clang 19 definition, then create sandbox.
    if sbx is None:
        _ensure_template_built(
            e2b=e2b,
            key=key,
            spec=spec,
            tmpl_name=tmpl_name,
            outdir=outdir_root,
            force_rebuild=bool(args.rebuild_template),
            skip_cache=bool(args.rebuild_template),
        )
        print(f">>> Creating E2B sandbox from template '{tmpl_name}' ({spec.description})", flush=True)
        create_kwargs = _filter_kwargs(
            Sandbox.create,
            {
                "template": tmpl_name,
                "timeout": int(args.timeout),
                "lifecycle": {"on_timeout": "pause"},
                "metadata": {"app": "doha-kernel", "mode": args.mode},
                "api_key": key,
            },
        )
        try:
            sbx = Sandbox.create(**create_kwargs)
        except Exception as exc:
            # If template was deleted remotely on E2B, rebuild once automatically and retry.
            if "not found" in str(exc).lower() or "404" in str(exc):
                print(f"Template '{tmpl_name}' not found remotely; rebuilding automatically…", flush=True)
                _ensure_template_built(
                    e2b=e2b,
                    key=key,
                    spec=spec,
                    tmpl_name=tmpl_name,
                    outdir=outdir_root,
                    force_rebuild=True,
                    skip_cache=True,
                )
                sbx = Sandbox.create(**create_kwargs)
            else:
                print(f"ERROR: Failed to create E2B sandbox: {exc}", file=sys.stderr, flush=True)
                return 1

    sbx_id = getattr(sbx, "sandbox_id", resume_id or "unknown")
    # Save sandbox ID immediately so even an abrupt crash preserves auto-resume.
    if sbx_id and sbx_id != "unknown":
        _save_paused_sandbox(sbx_id, outdir_root)

    downloaded_ok = False
    staging_dir = outdir_root / f"in-progress-{args.mode}"
    staging_dir.mkdir(parents=True, exist_ok=True)
    try:
        print(f">>> Sandbox {sbx_id} active (timeout={args.timeout}s; auto-pause on error/timeout)", flush=True)

        # Fast-path: if resuming a sandbox that already finished building, skip the build script entirely.
        remote_art_dir = _detect_remote_artifacts_dir(sbx, expected_core) if resume_id else None
        if remote_art_dir:
            print(
                f">>> Finished artifacts already present in {remote_art_dir} — skipping build and resuming download!",
                flush=True,
            )
        else:
            sbx.files.write("/tmp/run-doha-kernel.sh", script)
            try:
                res = sbx.commands.run(
                    "bash /tmp/run-doha-kernel.sh",
                    timeout=int(args.timeout),
                    on_stdout=lambda chunk: sys.stdout.write(chunk) or sys.stdout.flush(),
                    on_stderr=lambda chunk: sys.stderr.write(chunk) or sys.stderr.flush(),
                )
                rc = int(getattr(res, "exit_code", 0))
            except Exception as exc:
                rc = int(getattr(exc, "exit_code", 1) or 1)
                if not hasattr(exc, "exit_code"):
                    print(f"ERROR: E2B command stream interrupted: {exc}", file=sys.stderr, flush=True)
                    return 1
            if rc != 0:
                print(f"✖ Kernel build failed with exit code {rc}", file=sys.stderr, flush=True)
                return rc
            remote_art_dir = _detect_remote_artifacts_dir(sbx, expected_core) or "/tmp/doha-e2b-artifacts"

        print(f">>> Downloading artifacts (resumable) to {staging_dir}", flush=True)
        ls_res = sbx.commands.run(f"ls -1 {shlex.quote(remote_art_dir)}/")
        files = [ln.strip() for ln in (ls_res.stdout or "").splitlines() if ln.strip()]
        if not files:
            print(f"✖ No artifacts found in {remote_art_dir}", file=sys.stderr, flush=True)
            return 1

        # Download SHA256SUMS first so we can verify & skip already-downloaded local files.
        expected_hashes: dict[str, str] = {}
        if "SHA256SUMS" in files:
            sums_dest = staging_dir / "SHA256SUMS"
            sz, sha, _ = _download_file_with_retry(sbx, f"{remote_art_dir}/SHA256SUMS", sums_dest, retries=4)
            expected_hashes = _parse_sha256sums(sums_dest.read_text(encoding="utf-8", errors="replace"))
            print(f"  ✔ {'SHA256SUMS':32s} {sz / (1024 * 1024):6.2f} MiB  sha256:{sha[:12]}…", flush=True)
            files = [f for f in files if f != "SHA256SUMS"]

        for fname in files:
            dest = staging_dir / fname
            try:
                sz, sha, cached = _download_file_with_retry(
                    sbx,
                    f"{remote_art_dir}/{fname}",
                    dest,
                    expected_sha256=expected_hashes.get(fname),
                    retries=4,
                )
            except RuntimeError as exc:
                print(f"✖ {exc}", file=sys.stderr, flush=True)
                return 1
            tag = " (resumed/cached)" if cached else ""
            print(f"  ✔ {fname:32s} {sz / (1024 * 1024):6.2f} MiB  sha256:{sha[:12]}…{tag}", flush=True)

        core_path = staging_dir / expected_core
        if not core_path.is_file() or core_path.stat().st_size == 0:
            print(f"✖ Expected artifact '{expected_core}' missing or empty locally; keeping sandbox paused.", file=sys.stderr, flush=True)
            return 1

        # Finalize staging_dir -> timestamped out_dir once all artifacts are verified.
        if out_dir.exists():
            shutil.rmtree(out_dir)
        staging_dir.rename(out_dir)

        latest_link = outdir_root / "latest-e2b"
        try:
            if latest_link.is_symlink() or latest_link.exists():
                latest_link.unlink()
            latest_link.symlink_to(out_dir.name)
        except OSError:
            pass

        downloaded_ok = True
        print(f"\n✔ Mainline kernel artifacts verified & saved locally to: {out_dir}", flush=True)
        boot_img = out_dir / f"{args.name}.img"
        if boot_img.is_file():
            print("Safe RAM-only test boot (never touches flash; reboot returns to crDroid 4.14):", flush=True)
            print(f"  fastboot boot {boot_img}", flush=True)
        return 0
    except KeyboardInterrupt:
        print("\n■ Interrupted — pausing E2B sandbox instead of deleting…", flush=True)
        return 130
    finally:
        if downloaded_ok:
            print(f">>> Build & download verified — deleting E2B sandbox {sbx_id}…", flush=True)
            try:
                sbx.kill()
                _clear_paused_sandbox(outdir_root)
            except Exception as exc:
                print(f"Warning: failed to kill sandbox cleanly: {exc}", file=sys.stderr, flush=True)
        else:
            print(f">>> Pausing E2B sandbox {sbx_id} to preserve build state & logs (not deleting)…", flush=True)
            try:
                if _pause_sandbox(sbx):
                    _save_paused_sandbox(sbx_id, outdir_root)
                    print(f"⏸ Sandbox {sbx_id} paused. Re-run Mainline Kernel (E2B) to resume automatically.", flush=True)
                else:
                    print("Warning: installed e2b SDK does not expose pause(); sandbox left running until timeout.", file=sys.stderr, flush=True)
            except Exception as exc:
                print(f"Warning: failed to pause sandbox {sbx_id}: {exc}", file=sys.stderr, flush=True)

def cmd_logs(args: argparse.Namespace) -> int:
    outdir_root = Path(args.outdir)
    log_file = outdir_root / "e2b-live.log"
    exit_file = outdir_root / "e2b.exit"
    if not log_file.is_file():
        print(f"No E2B build log found yet at {log_file}.")
        print("Start 'Mainline Kernel (E2B)' first.")
        return 1

    with open(log_file, "r", encoding="utf-8", errors="replace") as f:
        while True:
            chunk = f.read()
            if chunk:
                sys.stdout.write(chunk)
                sys.stdout.flush()
            if args.no_follow:
                break
            pid = _running_bg_pid(outdir_root)
            if pid is None:
                # Drain any final bytes written just before worker exited.
                tail = f.read()
                if tail:
                    sys.stdout.write(tail)
                    sys.stdout.flush()
                break
            time.sleep(0.25)

    if exit_file.is_file():
        try:
            return int(exit_file.read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            pass
    return 0


def cmd_stop(args: argparse.Namespace) -> int:
    outdir_root = Path(args.outdir)
    pid = _running_bg_pid(outdir_root)
    if not pid:
        print("No background E2B build is currently running.")
        return 0
    print(f">>> Sending SIGINT to background E2B build (PID {pid}) so it pauses its sandbox cleanly…")
    try:
        os.kill(pid, signal.SIGINT)
    except OSError as exc:
        print(f"✖ Failed to signal PID {pid}: {exc}", file=sys.stderr)
        return 1
    for _ in range(40):
        if not _pid_alive(pid):
            print("✔ Background E2B build stopped cleanly.")
            return 0
        time.sleep(0.25)
    print(f"Warning: PID {pid} is still shutting down/pausing sandbox; check logs.")
    return 0


def cmd_kill_paused(args: argparse.Namespace) -> int:
    outdir_root = Path(args.outdir)
    sbx_id = args.sandbox_id or _load_paused_sandbox(outdir_root)
    if not sbx_id:
        print("No saved paused E2B sandbox ID found.")
        return 0
    key = resolve_api_key()
    if not key:
        print(f"ERROR: E2B_API_KEY not set and {KEY_FILE} not found.", file=sys.stderr)
        return 1
    e2b = import_e2b()
    os.environ["E2B_API_KEY"] = key
    Sandbox = e2b.Sandbox
    print(f">>> Deleting paused E2B sandbox {sbx_id}…")
    kill_fn = getattr(Sandbox, "kill", None)
    try:
        if callable(kill_fn):
            kill_kwargs = _filter_kwargs(kill_fn, {"api_key": key})
            kill_fn(sbx_id, **kill_kwargs)
        else:
            sbx = Sandbox.connect(sbx_id, **_filter_kwargs(Sandbox.connect, {"api_key": key}))
            sbx.kill()
        _clear_paused_sandbox(outdir_root)
        print(f"✔ Deleted sandbox {sbx_id}.")
        return 0
    except Exception as exc:
        print(f"✖ Failed to delete sandbox {sbx_id}: {exc}", file=sys.stderr)
        return 1


_FATAL_LOG_RE = re.compile(
    r"(Kernel panic|Unable to handle|Internal error:|\bOops:|\bBUG:|Call trace:)",
    re.IGNORECASE,
)


def _summarize_kernel_log(text: str) -> dict[str, int]:
    lines = text.splitlines()
    fatals = sum(1 for ln in lines if _FATAL_LOG_RE.search(ln))
    return {
        "lines": len(lines),
        "fatals": fatals,
        "has_linux_banner": int(bool(re.search(r"Linux version\s+", text))),
        "has_qseecom": int(bool(re.search(r"qseecom", text, re.IGNORECASE))),
        "has_fpc": int(bool(re.search(r"fpc1020", text, re.IGNORECASE))),
        "has_camera": int(bool(re.search(r"s5k2x5|s5kgm1|camss", text, re.IGNORECASE))),
        "stresstest_pass": int(bool(re.search(r"stresstest:\s+PASS", text))),
        "stresstest_fail": int(bool(re.search(r"stresstest:\s+FAIL", text))),
    }


def _capture_usb_acm_log(
    log_path: Path,
    pre_devices: set[str],
    wait_s: int = 45,
    timeout_s: int = 180,
) -> tuple[str | None, int]:
    """Wait for the phone's USB ACM kernel console (/dev/ttyACM*) and tee it to log_path."""
    deadline = time.monotonic() + max(1, wait_s)
    dev: str | None = None
    print(f">>> Waiting up to {wait_s}s for USB kernel console (/dev/ttyACM*)…", flush=True)
    while time.monotonic() < deadline:
        cur = sorted(glob.glob("/dev/ttyACM*"))
        new_devs = [d for d in cur if d not in pre_devices]
        if new_devs:
            dev = new_devs[0]
            break
        if len(cur) == 1 and not pre_devices:
            dev = cur[0]
            break
        time.sleep(0.25)

    if not dev:
        return None, 0

    print(f">>> Capturing live kernel log from {dev} -> {log_path} (Ctrl+C to stop)…", flush=True)
    try:
        fd = os.open(dev, os.O_RDONLY | os.O_NONBLOCK)
    except PermissionError:
        print(
            f"✖ Permission denied opening {dev}. Run: sudo usermod -aG dialout $USER "
            f"(or capture manually with: sudo cat {dev} | tee -a {shlex.quote(str(log_path))})",
            file=sys.stderr,
        )
        return dev, 0
    except OSError as exc:
        print(f"✖ Failed to open {dev}: {exc}", file=sys.stderr)
        return dev, 0

    try:
        import termios
        attrs = termios.tcgetattr(fd)
        attrs[0] = 0  # iflag
        attrs[1] = 0  # oflag
        attrs[3] = 0  # lflag (raw, no echo)
        termios.tcsetattr(fd, termios.TCSANOW, attrs)
    except Exception:
        pass

    captured = 0
    end_time = time.monotonic() + max(5, timeout_s)
    try:
        with open(log_path, "ab") as lf:
            lf.write(f"\n--- USB ACM KERNEL LOG ({dev}) ---\n".encode("utf-8"))
            lf.flush()
            while time.monotonic() < end_time:
                rlist, _, _ = select.select([fd], [], [], 1.0)
                if not rlist:
                    if not os.path.exists(dev):
                        break
                    continue
                try:
                    chunk = os.read(fd, 4096)
                except OSError:
                    break
                if not chunk:
                    if not os.path.exists(dev):
                        break
                    time.sleep(0.1)
                    continue
                captured += len(chunk)
                lf.write(chunk)
                lf.flush()
                sys.stdout.buffer.write(chunk)
                sys.stdout.buffer.flush()
    except KeyboardInterrupt:
        print("\n>>> Capture stopped by user (partial log preserved).", flush=True)
    finally:
        try:
            os.close(fd)
        except OSError:
            pass
    return dev, captured


def _pull_pstore_logs(
    dest_dir: Path,
    serial: str = "",
    wait_s: int = 90,
) -> list[Path]:
    """Wait for ADB after reboot back into 4.14 crDroid and pull on-device /sys/fs/pstore/*."""
    adb = shutil.which("adb")
    if not adb:
        print("⚠ 'adb' not found in PATH — skipping on-device pstore pull.", file=sys.stderr)
        return []
    adb_base = [adb]
    if serial:
        adb_base.extend(["-s", serial])

    if wait_s > 0:
        print(f">>> Waiting up to {wait_s}s for phone to reboot back into Android (ADB) to pull on-device pstore logs…", flush=True)
        deadline = time.monotonic() + wait_s
        ready = False
        while time.monotonic() < deadline:
            r = subprocess.run([*adb_base, "get-state"], capture_output=True, text=True, timeout=10)
            if r.returncode == 0 and "device" in (r.stdout or ""):
                ready = True
                break
            time.sleep(2.0)
        if not ready:
            print("⚠ ADB device not ready yet — run 'python3 tools/e2b_kernel.py pull-pstore' once Android finishes booting.", file=sys.stderr)
            return []

    # Try adb root (non-fatal), then list /sys/fs/pstore via su or direct shell
    subprocess.run([*adb_base, "root"], capture_output=True, text=True, timeout=10)
    time.sleep(1.0)

    def _sh(cmd: str) -> subprocess.CompletedProcess:
        r = subprocess.run([*adb_base, "shell", f"su -c {shlex.quote(cmd)}"], capture_output=True, text=True, timeout=15)
        if r.returncode == 0 and (r.stdout or "").strip():
            return r
        return subprocess.run([*adb_base, "shell", cmd], capture_output=True, text=True, timeout=15)

    ls_res = _sh("ls -1 /sys/fs/pstore 2>/dev/null || true")
    names = [ln.strip() for ln in (ls_res.stdout or "").splitlines() if ln.strip() and not ln.startswith("ls:")]
    if not names:
        print("⚠ /sys/fs/pstore is empty or unreadable (ensure root/ADB debugging is enabled on 4.14 crDroid).", file=sys.stderr)
        return []

    dest_dir.mkdir(parents=True, exist_ok=True)
    saved: list[Path] = []
    for name in names:
        safe = os.path.basename(name)
        r = _sh(f"cat /sys/fs/pstore/{shlex.quote(safe)}")
        if r.returncode == 0 and r.stdout:
            out_f = dest_dir / safe
            out_f.write_text(r.stdout, encoding="utf-8", errors="replace")
            saved.append(out_f)
    return saved


def cmd_pull_pstore(args: argparse.Namespace) -> int:
    logs_dir = ROOT / "logs"
    ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = logs_dir / f"pstore-{ts}"
    files = _pull_pstore_logs(dest, serial=args.serial, wait_s=args.wait)
    if not files:
        return 1
    combined = "\n".join(f.read_text(encoding="utf-8", errors="replace") for f in files)
    summary = _summarize_kernel_log(combined)
    print(
        f"✔ Pulled {len(files)} on-device pstore file(s) -> {dest}\n"
        f"  lines={summary['lines']} fatal_markers={summary['fatals']} "
        f"stresstest_pass={summary['stresstest_pass']} stresstest_fail={summary['stresstest_fail']} "
        f"qseecom={summary['has_qseecom']} fpc={summary['has_fpc']} camera={summary['has_camera']}"
    )
    return 0


def cmd_boot_latest(args: argparse.Namespace) -> int:
    latest = Path(args.outdir) / "latest-e2b"
    if not latest.exists():
        print(f"✖ No E2B build found at {latest}. Run 'Mainline Kernel (E2B)' first.", file=sys.stderr)
        return 1

    img_name = f"{args.name}-fb.img" if args.fb else f"{args.name}.img"
    img = latest / img_name
    if not img.is_file():
        matches = sorted(latest.glob("boot-*.img"))
        if matches:
            img = matches[0]
        else:
            print(f"✖ No boot image found in {latest.resolve()} (mode=android builds Image.gz/dtb only).", file=sys.stderr)
            return 1

    fastboot = shutil.which("fastboot")
    if not fastboot and not args.dry_run:
        print("✖ 'fastboot' not found in PATH. Install android-sdk-platform-tools.", file=sys.stderr)
        return 1

    fb_base = [fastboot or "fastboot"]
    if args.serial:
        fb_base.extend(["-s", args.serial])
    argv = [*fb_base, "boot", str(img.resolve())]

    logs_dir = ROOT / "logs"
    ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    log_path = logs_dir / f"ram-boot-{ts}.log"

    print(f">>> RAM-only fastboot boot (non-destructive): {' '.join(shlex.quote(a) for a in argv)}")
    print(f">>> Proof log will be saved to: {log_path}")
    if args.dry_run:
        return 0

    logs_dir.mkdir(parents=True, exist_ok=True)
    img_sha = _file_sha256(img)
    img_size = img.stat().st_size

    header_lines = [
        f"=== DOHA MAINLINE RAM-ONLY BOOT PROOF LOG ({ts}) ===",
        f"Image:   {img.resolve()}",
        f"Size:    {img_size} bytes",
        f"SHA-256: {img_sha}",
        f"Command: {' '.join(shlex.quote(a) for a in argv)}",
        "",
        "--- PRE-BOOT FASTBOOT DEVICE STATE ---",
    ]
    for var in ("product", "current-slot", "version-bootloader", "secure"):
        try:
            r = subprocess.run([*fb_base, "getvar", var], capture_output=True, text=True, timeout=10)
            out = ((r.stdout or "") + (r.stderr or "")).strip()
            header_lines.append(f"getvar {var}: {out}")
        except Exception as exc:
            header_lines.append(f"getvar {var}: <error: {exc}>")

    pre_devices = set(glob.glob("/dev/ttyACM*"))

    proc = subprocess.run(argv, capture_output=True, text=True)
    fb_out = ((proc.stdout or "") + (proc.stderr or "")).strip()
    if fb_out:
        print(fb_out, flush=True)
    header_lines.extend(["", "--- FASTBOOT BOOT OUTPUT ---", fb_out or "(no output)", f"exit_code={proc.returncode}"])
    log_path.write_text("\n".join(header_lines) + "\n", encoding="utf-8")

    if proc.returncode != 0:
        shutil.copyfile(log_path, logs_dir / "ram-boot-latest.log")
        print(f"✖ fastboot boot failed (exit {proc.returncode}). Log saved to {log_path}", file=sys.stderr)
        return proc.returncode

    if not getattr(args, "no_capture", False):
        dev, captured = _capture_usb_acm_log(
            log_path,
            pre_devices=pre_devices,
            wait_s=getattr(args, "capture_wait", 45),
            timeout_s=getattr(args, "capture_timeout", 180),
        )
        full_text = log_path.read_text(encoding="utf-8", errors="replace")
        summary = _summarize_kernel_log(full_text)
        summary_block = (
            f"\n--- SUMMARY ---\n"
            f"usb_acm_device={dev or 'none'} captured_bytes={captured} "
            f"lines={summary['lines']} fatal_markers={summary['fatals']} "
            f"linux_banner={summary['has_linux_banner']} qseecom={summary['has_qseecom']} "
            f"fpc={summary['has_fpc']} camera={summary['has_camera']} "
            f"stresstest_pass={summary['stresstest_pass']} stresstest_fail={summary['stresstest_fail']}\n"
        )
        with open(log_path, "a", encoding="utf-8") as lf:
            lf.write(summary_block)
        print(summary_block.strip(), flush=True)
        if captured == 0:
            print(
                f"⚠ No USB ACM kernel log captured (device={dev or 'not detected'}). "
                f"Check USB cable or dialout group; metadata saved in {log_path}",
                file=sys.stderr,
            )

    shutil.copyfile(log_path, logs_dir / "ram-boot-latest.log")
    print(f"✔ Full RAM-boot proof log saved: {log_path} (also {logs_dir / 'ram-boot-latest.log'})", flush=True)

    if not getattr(args, "no_pstore", False):
        pstore_dir = logs_dir / f"ram-boot-{ts}-pstore"
        pfiles = _pull_pstore_logs(pstore_dir, serial=args.serial, wait_s=getattr(args, "pstore_wait", 90))
        if pfiles:
            pcombined = "\n".join(f.read_text(encoding="utf-8", errors="replace") for f in pfiles)
            ps = _summarize_kernel_log(pcombined)
            print(
                f"✔ Pulled {len(pfiles)} on-device ramoops/pstore log(s) -> {pstore_dir} "
                f"(lines={ps['lines']} fatals={ps['fatals']} stresstest_pass={ps['stresstest_pass']})",
                flush=True,
            )
    return 0


def cmd_selftest(_args: argparse.Namespace) -> int:
    passed = 0

    for pname, expected in (
        ("light", (4, 4096, 12288)),
        ("balanced", (6, 6144, 16384)),
        ("max", (8, 8192, 22528)),
    ):
        s = clamp_resources(pname)
        assert (s.cpu_count, s.memory_mb, s.min_free_disk_mb) == expected, f"{pname}: {s}"
        passed += 1

    clamped = clamp_resources("max", cpu_count=32, memory_mb=65536, min_free_disk_mb=99999)
    assert (clamped.cpu_count, clamped.memory_mb, clamped.min_free_disk_mb) == (
        E2B_MAX_CPU, E2B_MAX_MEMORY_MB, E2B_MAX_MIN_FREE_DISK_MB
    )
    passed += 1

    low = clamp_resources("light", cpu_count=0, memory_mb=2000, min_free_disk_mb=512)
    assert (low.cpu_count, low.memory_mb, low.min_free_disk_mb) == (E2B_MIN_CPU, 1920, E2B_MIN_FREE_DISK_MB)
    passed += 1

    tscript = build_template_setup_script()
    for token in ("clang", "lld", "mkbootimg", "rust-src", "bindgen-cli", "/opt/aosp-shim"):
        assert token in tscript, f"missing {token}"
    passed += 1

    s_test = build_remote_kernel_script(
        mode="test-boot",
        doha_repo=DEFAULT_DOHA_REPO,
        doha_branch=DEFAULT_DOHA_BRANCH,
        linux_repo=DEFAULT_LINUX_REPO,
        linux_tag=DEFAULT_LINUX_TAG,
        name="boot-mainline-7",
        no_cfi=False,
        no_firmware=True,
        cmdline_extra="msm.separate_gpu_kms=1",
        jobs=6,
    )
    assert "ANDROID=0" in s_test and "NO_FIRMWARE=1" in s_test and ".doha-patches-applied" in s_test
    passed += 1

    s_and = build_remote_kernel_script(
        mode="android",
        doha_repo=DEFAULT_DOHA_REPO,
        doha_branch=DEFAULT_DOHA_BRANCH,
        linux_repo=DEFAULT_LINUX_REPO,
        linux_tag=DEFAULT_LINUX_TAG,
        name="boot-mainline-7",
        no_cfi=False,
        no_firmware=True,
        cmdline_extra="msm.separate_gpu_kms=1",
        jobs=8,
    )
    assert "ANDROID=1" in s_and and "for step in config kernel panels;" in s_and
    passed += 1

    assert resolve_template_name("balanced") == f"{DEFAULT_TEMPLATE}-balanced"
    assert resolve_template_name("light", "custom") == "custom"
    passed += 1

    fp1 = template_fingerprint(clamp_resources("light"))
    fp2 = template_fingerprint(clamp_resources("balanced"))
    assert len(fp1) == 16 and fp1 != fp2
    passed += 1

    class _FakeSbx:
        def __init__(self): self.paused = False
        def pause(self): self.paused = True
    fs = _FakeSbx()
    assert _pause_sandbox(fs) and fs.paused
    passed += 1

    assert "step_is_done" in s_test and 'grep -qx "android=$ANDROID"' in s_test
    passed += 1

    parsed = _parse_sha256sums(
        "5a093cc9d74dda292e8d2483acf2da6275242b1eb7aea9f97a3f62176236b6c2  boot-mainline-7.img\n"
        "ba20bb9c672f4fe67a0be04c13bb809335b582311bd2e3c10babd0c0b4c295ed  boot-mainline-7-fb.img\n"
    )
    assert parsed["boot-mainline-7.img"].startswith("5a093cc9")
    assert parsed["boot-mainline-7-fb.img"].startswith("ba20bb9c")
    passed += 1

    import tempfile
    with tempfile.TemporaryDirectory() as td:
        cached_f = Path(td) / "Image.gz"
        payload = b"kernel-test-bytes"
        cached_f.write_bytes(payload)
        want_sha = hashlib.sha256(payload).hexdigest()
        class _FailIfReadSbx:
            class files:
                @staticmethod
                def read(*_a, **_kw):
                    raise AssertionError("should not re-download verified cached file")
        sz, sha, skipped = _download_file_with_retry(_FailIfReadSbx(), "/remote/Image.gz", cached_f, expected_sha256=want_sha)
        assert skipped and sz == len(payload) and sha == want_sha
    passed += 1

    s_ok = _summarize_kernel_log("Linux version 7.4.0\nqcom_qseecom_app: ready\nfpc1020: probed\ns5k2x5: ok\n")
    assert s_ok["lines"] == 4 and s_ok["fatals"] == 0 and s_ok["has_linux_banner"] == 1
    assert s_ok["has_qseecom"] == 1 and s_ok["has_fpc"] == 1 and s_ok["has_camera"] == 1
    s_st = _summarize_kernel_log("doha5: stresstest: PASS workers=4/4 mem=64M mem_errs=0 temp_mc=35000->48000\n")
    assert s_st["stresstest_pass"] == 1 and s_st["stresstest_fail"] == 0 and s_st["fatals"] == 0
    s_bad = _summarize_kernel_log("Kernel panic - not syncing\nCall trace:\n")
    assert s_bad["fatals"] == 2
    passed += 1

    print(f"✔ e2b_kernel selftest: {passed}/{passed} passed.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="E2B sandbox backend for doha Linux 7.4 mainline kernel builds")
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("status", help="Check E2B SDK, API key, active/paused sandbox, and latest artifacts")
    sub.add_parser("selftest", help="Run offline unit tests (no API key or network needed)")

    def add_resource_flags(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--preset", choices=tuple(PRESETS), default="balanced", help="Resource preset (default: balanced)")
        sp.add_argument("--cpu", type=int, default=None, help=f"Override vCPUs (1..{E2B_MAX_CPU})")
        sp.add_argument("--memory-mb", type=int, default=None, help=f"Override RAM in MiB (1024..{E2B_MAX_MEMORY_MB})")
        sp.add_argument("--min-free-disk-mb", type=int, default=None, help=f"Override min free disk in MiB (4096..{E2B_MAX_MIN_FREE_DISK_MB})")
        sp.add_argument("--template", default=None, help=f"Override E2B template name (default: {DEFAULT_TEMPLATE}-<preset>)")

    sp_tmpl = sub.add_parser("setup-template", help="Build reusable E2B template with Clang 19/LLVM/Rust/mkbootimg")
    add_resource_flags(sp_tmpl)
    sp_tmpl.add_argument("--skip-cache", action="store_true", help="Rebuild template layers without cache")

    sp_build = sub.add_parser("build", help="Compile Linux 7.4 mainline kernel in E2B (auto-template + auto-resume)")
    add_resource_flags(sp_build)
    sp_build.add_argument("--mode", choices=("test-boot", "android"), default="test-boot")
    sp_build.add_argument("--doha-repo", default=DEFAULT_DOHA_REPO)
    sp_build.add_argument("--doha-branch", default=DEFAULT_DOHA_BRANCH)
    sp_build.add_argument("--linux-repo", default=DEFAULT_LINUX_REPO)
    sp_build.add_argument("--linux-tag", default=DEFAULT_LINUX_TAG)
    sp_build.add_argument("--name", default="boot-mainline-7")
    sp_build.add_argument("--no-cfi", action="store_true")
    sp_build.add_argument("--with-firmware", action="store_true")
    sp_build.add_argument("--cmdline-extra", default="msm.separate_gpu_kms=1 reboot=warm doha.blanktest=1 doha.stresstest=1")
    sp_build.add_argument("--outdir", default=str(DEFAULT_OUTDIR))
    sp_build.add_argument("--timeout", type=int, default=3000)
    sp_build.add_argument("--fresh", action="store_true", help="Ignore any paused sandbox and create a new one")
    sp_build.add_argument("--rebuild-template", action="store_true", help="Force-rebuild template with --skip-cache before building")
    sp_build.add_argument("--sandbox-id", default="", help="Explicit E2B sandbox ID to resume")
    sp_build.add_argument("--bg", action="store_true", help="Run detached in background and log to out-mainline/e2b-live.log")
    sp_build.add_argument("--_bg-worker", action="store_true", help=argparse.SUPPRESS)
    sp_build.add_argument("--dry-run", action="store_true")

    sp_logs = sub.add_parser("logs", help="Follow or display the live E2B build log (out-mainline/e2b-live.log)")
    sp_logs.add_argument("--outdir", default=str(DEFAULT_OUTDIR))
    sp_logs.add_argument("--no-follow", action="store_true")

    sp_stop = sub.add_parser("stop", help="Stop background E2B build cleanly (pauses sandbox instead of deleting)")
    sp_stop.add_argument("--outdir", default=str(DEFAULT_OUTDIR))

    sp_kill = sub.add_parser("kill-paused", help="Delete the last paused E2B sandbox")
    sp_kill.add_argument("--outdir", default=str(DEFAULT_OUTDIR))
    sp_kill.add_argument("--sandbox-id", default="")

    sp_boot = sub.add_parser("boot-latest", help="RAM-only fastboot boot of the latest downloaded E2B image")
    sp_boot.add_argument("--outdir", default=str(DEFAULT_OUTDIR))
    sp_boot.add_argument("--name", default="boot-mainline-7")
    sp_boot.add_argument("--fb", action="store_true")
    sp_boot.add_argument("--serial", default=os.environ.get("DOHA_TEST_SERIAL", ""))
    sp_boot.add_argument("--no-capture", action="store_true", help="Skip automatic USB ACM (/dev/ttyACM*) kernel log capture")
    sp_boot.add_argument("--capture-wait", type=int, default=45, help="Seconds to wait for /dev/ttyACM* after fastboot boot (default: 45)")
    sp_boot.add_argument("--capture-timeout", type=int, default=180, help="Max seconds to stream kernel log (default: 180)")
    sp_boot.add_argument("--no-pstore", action="store_true", help="Skip pulling on-device /sys/fs/pstore/* after reboot")
    sp_boot.add_argument("--pstore-wait", type=int, default=90, help="Seconds to wait for ADB after reboot to pull pstore (default: 90)")
    sp_boot.add_argument("--dry-run", action="store_true")

    sp_ps = sub.add_parser("pull-pstore", help="Pull on-device /sys/fs/pstore/* ramoops logs via ADB after a RAM boot")
    sp_ps.add_argument("--serial", default=os.environ.get("DOHA_TEST_SERIAL", ""))
    sp_ps.add_argument("--wait", type=int, default=30, help="Seconds to wait for ADB (default: 30)")

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    dispatch = {
        "status": cmd_status,
        "setup-template": cmd_setup_template,
        "build": cmd_build,
        "logs": cmd_logs,
        "stop": cmd_stop,
        "kill-paused": cmd_kill_paused,
        "boot-latest": cmd_boot_latest,
        "pull-pstore": cmd_pull_pstore,
        "selftest": cmd_selftest,
    }
    return dispatch[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())
