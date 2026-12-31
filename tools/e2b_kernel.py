#!/usr/bin/env python3
"""E2B sandbox backend for Moto G8 Plus (doha) Linux 7.4 mainline kernel builds.

Respects E2B Hobby sandbox limits (max 8 vCPU, 8 GiB RAM, 25 GiB min free disk
/ ~30 GB total filesystem) while allowing smaller resource presets when max
capacity is not needed.

Usage:
  python3 tools/e2b_kernel.py status
  python3 tools/e2b_kernel.py setup-template [--preset light|balanced|max]
  python3 tools/e2b_kernel.py build [--preset light|balanced|max] [--mode test-boot|android]
  python3 tools/e2b_kernel.py boot-latest [--fb] [--serial <id>] [--dry-run]
  python3 tools/e2b_kernel.py selftest
"""
from __future__ import annotations

import argparse
import hashlib
import inspect
import os
import shlex
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parent.parent
KEY_FILE = Path(os.environ.get("E2B_KEY_FILE", str(Path.home() / ".config" / "e2b-api-key")))
DEFAULT_TEMPLATE = os.environ.get("E2B_KERNEL_TEMPLATE", "doha-kernel-builder")
DEFAULT_DOHA_REPO = os.environ.get(
    "DOHA_MAINLINE_REPO", "https://github.com/ishwar-chandra/doha-mainline.git"
)
DEFAULT_DOHA_BRANCH = os.environ.get("DOHA_MAINLINE_BRANCH", "doha-bringup")
DEFAULT_LINUX_REPO = os.environ.get(
    "LINUX_REPO", "https://git.kernel.org/pub/scm/linux/kernel/git/torvalds/linux.git"
)
DEFAULT_LINUX_TAG = os.environ.get("LINUX_TAG", "v7.4")
DEFAULT_OUTDIR = ROOT / "out-mainline"
LAST_SANDBOX_FILE = DEFAULT_OUTDIR / ".last-e2b-sandbox"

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
    # E2B requires memory in 128 MiB increments above base memory.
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
            "Python package 'e2b' is not installed. Run: pip install --upgrade e2b"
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
            # AOSP shim so doha-mainline/mainline/build.sh runs unmodified without an AOSP checkout.
            "mkdir -p /opt/aosp-shim/prebuilts/build-tools/common "
            "/opt/aosp-shim/prebuilts/build-tools/linux-x86/bin "
            "/opt/aosp-shim/system/tools/mkbootimg",
            "ln -sfn /usr/share/bison /opt/aosp-shim/prebuilts/build-tools/common/bison",
            "ln -sfn /usr/bin/m4 /opt/aosp-shim/prebuilts/build-tools/linux-x86/bin/m4",
            "ln -sfn /usr/bin/mkbootimg /opt/aosp-shim/system/tools/mkbootimg/mkbootimg.py",
            # Rust + rust-src + bindgen-cli for ANDROID=1 (Linux 7.4 Rust Binder).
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
    """Generate the self-contained bash script executed inside the E2B sandbox."""
    if mode not in ("test-boot", "android"):
        raise ValueError(f"Invalid mode '{mode}' (expected 'test-boot' or 'android')")

    android_flag = "1" if mode == "android" else "0"
    no_cfi_flag = "1" if no_cfi else "0"
    no_fw_flag = "1" if no_firmware else "0"
    steps = "config kernel panels" if mode == "android" else "config kernel panels headers initramfs bootimg"

    return f"""#!/usr/bin/env bash
set -euo pipefail

export PATH="/opt/rust/cargo/bin:/usr/bin:/bin:$PATH"
export RUSTUP_HOME=/opt/rust/rustup
export CARGO_HOME=/opt/rust/cargo

WORK=/tmp/doha-e2b
DOHA_DIR="$WORK/doha-mainline"
KSRC="$WORK/linux-src"
KOUT="$WORK/kernel-out"
OUTDIR="$WORK/out"
LOGDIR="$OUTDIR/logs"
ARTDIR="$WORK/artifacts"
mkdir -p "$WORK" "$KOUT" "$OUTDIR" "$LOGDIR" "$ARTDIR"

echo ">>> [1/5] Environment & disk check"
echo "CPU cores: $(nproc) (using -j{jobs}) | RAM: $(free -h | awk '/^Mem:/{{print $2}}')"
df -h "$WORK"

echo ">>> [2/5] Preparing doha-mainline ({doha_branch})"
if [ -d "$DOHA_DIR/.git" ]; then
  git -C "$DOHA_DIR" fetch --depth=1 origin {shlex.quote(doha_branch)}
  git -C "$DOHA_DIR" checkout -B {shlex.quote(doha_branch)} "origin/{doha_branch}"
else
  git clone --depth=1 --branch {shlex.quote(doha_branch)} --single-branch {shlex.quote(doha_repo)} "$DOHA_DIR"
fi
echo "doha-mainline HEAD: $(git -C "$DOHA_DIR" rev-parse --short HEAD)"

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

for step in {steps}; do
  echo ">>> Running mainline/build.sh $step"
  "$DOHA_DIR/mainline/build.sh" "$step"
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


def _pause_sandbox(sbx) -> bool:
    """Pause sandbox (preserving disk + state) instead of killing it."""
    for method in ("pause", "beta_pause"):
        fn = getattr(sbx, method, None)
        if callable(fn):
            fn()
            return True
    return False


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
    print(f"  e2b Python SDK : {'OK (' + sdk_ver + ')' if sdk_ok else 'MISSING (pip install --upgrade e2b)'}")
    print(f"  E2B API Key    : {'OK' if key else f'MISSING (set E2B_API_KEY or save to {KEY_FILE})'}")
    print(f"  Template Name  : {DEFAULT_TEMPLATE}")
    print(f"  Limits (Hobby) : max {E2B_MAX_CPU} vCPU · {E2B_MAX_MEMORY_MB // 1024} GB RAM · {E2B_MAX_MIN_FREE_DISK_MB // 1024} GB free disk (~30 GB total)")
    print("  Presets:")
    for spec in PRESETS.values():
        print(f"    - {spec.name:8s} : {spec.description}")

    latest = DEFAULT_OUTDIR / "latest-e2b"
    if latest.exists():
        print(f"  Latest Output  : {latest.resolve()}")
    else:
        print("  Latest Output  : none yet")
    paused_id = _load_paused_sandbox(DEFAULT_OUTDIR)
    print(f"  Paused Sandbox : {paused_id or 'none'}")
    return 0 if (sdk_ok and key) else 1


def cmd_setup_template(args: argparse.Namespace) -> int:
    key = resolve_api_key()
    if not key:
        print(f"ERROR: E2B_API_KEY not set and {KEY_FILE} not found.", file=sys.stderr)
        return 1

    e2b = import_e2b()
    spec = clamp_resources(
        preset=args.preset,
        cpu_count=args.cpu,
        memory_mb=args.memory_mb,
        min_free_disk_mb=args.min_free_disk_mb,
    )
    tmpl_name = resolve_template_name(spec.name, args.template)
    print(f">>> Building E2B template '{tmpl_name}' ({spec.description})")

    os.environ["E2B_API_KEY"] = key
    Template = e2b.Template
    default_build_logger = getattr(e2b, "default_build_logger", None)

    tmpl = (
        Template()
        .from_image("debian:trixie")
        .set_user("root")
        .run_cmd(build_template_setup_script())
        .set_user("user")
    )

    build_kwargs = {
        "cpu_count": spec.cpu_count,
        "memory_mb": spec.memory_mb,
        "min_free_disk_mb": spec.min_free_disk_mb,
        "skip_cache": bool(args.skip_cache),
        "api_key": key,
    }
    if default_build_logger is not None:
        build_kwargs["on_build_logs"] = default_build_logger()

    filtered = _filter_kwargs(Template.build, build_kwargs)
    info = Template.build(tmpl, tmpl_name, **filtered)
    print(f"✔ Template ready: {info}")
    return 0


def cmd_build(args: argparse.Namespace) -> int:
    spec = clamp_resources(
        preset=args.preset,
        cpu_count=args.cpu,
        memory_mb=args.memory_mb,
        min_free_disk_mb=args.min_free_disk_mb,
    )
    stamp = time.strftime("%Y%m%d-%H%M%S")
    out_dir = Path(args.outdir) / f"e2b-{args.mode}-{stamp}"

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

    tmpl_name = resolve_template_name(spec.name, args.template)
    if args.dry_run:
        print(f"[DRY RUN] Template={tmpl_name} | Preset={spec.name} ({spec.description})")
        print(f"[DRY RUN] Output dir={out_dir}")
        print(script)
        return 0

    key = resolve_api_key()
    if not key:
        print(f"ERROR: E2B_API_KEY not set and {KEY_FILE} not found.", file=sys.stderr)
        return 1

    e2b = import_e2b()
    os.environ["E2B_API_KEY"] = key
    out_dir.mkdir(parents=True, exist_ok=True)

    Sandbox = e2b.Sandbox
    outdir_root = Path(args.outdir)
    resume_id = args.sandbox_id or (_load_paused_sandbox(outdir_root) if args.resume else None)
    if args.resume and not resume_id:
        print("✖ No paused sandbox ID found to resume. Start a fresh build instead.", file=sys.stderr)
        return 1

    if resume_id:
        print(f">>> Resuming paused E2B sandbox '{resume_id}' (timeout={args.timeout}s)")
        connect_kwargs = _filter_kwargs(
            Sandbox.connect,
            {"timeout": int(args.timeout), "api_key": key},
        )
        sbx = Sandbox.connect(resume_id, **connect_kwargs)
    else:
        print(f">>> Creating E2B sandbox from template '{tmpl_name}' ({spec.description})")
        create_kwargs = _filter_kwargs(
            Sandbox.create,
            {
                "template": tmpl_name,
                "timeout": int(args.timeout),
                "lifecycle": {"on_timeout": "pause"},
                "api_key": key,
            },
        )
        sbx = Sandbox.create(**create_kwargs)

    sbx_id = getattr(sbx, "sandbox_id", resume_id or "unknown")
    downloaded_ok = False
    try:
        print(f">>> Sandbox {sbx_id} active (timeout={args.timeout}s; auto-pause on error/timeout)")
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
                raise
        if rc != 0:
            print(f"✖ Kernel build failed with exit code {rc}", file=sys.stderr)
            return rc

        print(f">>> Downloading artifacts to {out_dir}")
        ls_res = sbx.commands.run("ls -1 /tmp/doha-e2b/artifacts")
        files = [ln.strip() for ln in (ls_res.stdout or "").splitlines() if ln.strip()]
        if not files:
            print("✖ No artifacts found in /tmp/doha-e2b/artifacts", file=sys.stderr)
            return 1

        for fname in files:
            data = sbx.files.read(f"/tmp/doha-e2b/artifacts/{fname}", format="bytes")
            dest = out_dir / fname
            dest.write_bytes(data)
            sha = hashlib.sha256(data).hexdigest()[:12]
            print(f"  ✔ {fname:32s} {len(data) / (1024 * 1024):6.2f} MiB  sha256:{sha}…")

        # Verify core kernel artifact is present and non-empty locally before deleting sandbox.
        expected_core = f"{args.name}.img" if args.mode == "test-boot" else "Image.gz"
        core_path = out_dir / expected_core
        if not core_path.is_file() or core_path.stat().st_size == 0:
            print(f"✖ Expected artifact '{expected_core}' missing or empty locally; keeping sandbox paused.", file=sys.stderr)
            return 1

        latest_link = outdir_root / "latest-e2b"
        try:
            if latest_link.is_symlink() or latest_link.exists():
                latest_link.unlink()
            latest_link.symlink_to(out_dir.name)
        except OSError:
            pass

        downloaded_ok = True
        print(f"\n✔ Mainline kernel artifacts verified & saved locally to: {out_dir}")
        boot_img = out_dir / f"{args.name}.img"
        if boot_img.is_file():
            print("Safe RAM-only test boot (never touches flash; reboot returns to crDroid 4.14):")
            print(f"  fastboot boot {boot_img}")
        return 0
    finally:
        if downloaded_ok:
            print(f">>> Build & download verified — deleting E2B sandbox {sbx_id}…")
            try:
                sbx.kill()
                _clear_paused_sandbox(outdir_root)
            except Exception as exc:
                print(f"Warning: failed to kill sandbox cleanly: {exc}", file=sys.stderr)
        else:
            print(f">>> Pausing E2B sandbox {sbx_id} to preserve build state & logs (not deleting)…")
            try:
                if _pause_sandbox(sbx):
                    _save_paused_sandbox(sbx_id, outdir_root)
                    print(f"⏸ Sandbox {sbx_id} paused. Resume with: python3 tools/e2b_kernel.py build --resume")
                    print(f"  Or delete when done: python3 tools/e2b_kernel.py kill-paused")
                else:
                    print("Warning: installed e2b SDK does not expose pause(); sandbox left running until timeout.", file=sys.stderr)
            except Exception as exc:
                print(f"Warning: failed to pause sandbox {sbx_id}: {exc}", file=sys.stderr)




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


def cmd_boot_latest(args: argparse.Namespace) -> int:
    latest = Path(args.outdir) / "latest-e2b"
    if not latest.exists():
        print(f"✖ No E2B build found at {latest}. Run 'Build Mainline Kernel (E2B)' first.", file=sys.stderr)
        return 1

    img_name = f"{args.name}-fb.img" if args.fb else f"{args.name}.img"
    img = latest / img_name
    if not img.is_file():
        # Fall back to any boot-*.img in latest-e2b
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

    argv = [fastboot or "fastboot"]
    if args.serial:
        argv.extend(["-s", args.serial])
    argv.extend(["boot", str(img.resolve())])

    print(f">>> RAM-only fastboot boot (non-destructive): {' '.join(shlex.quote(a) for a in argv)}")
    if args.dry_run:
        return 0
    return subprocess.call(argv)


def cmd_selftest(_args: argparse.Namespace) -> int:
    passed = 0

    # 1. Preset resolution & hard E2B Hobby ceilings
    for pname, expected in (
        ("light", (4, 4096, 12288)),
        ("balanced", (6, 6144, 16384)),
        ("max", (8, 8192, 22528)),
    ):
        s = clamp_resources(pname)
        assert (s.cpu_count, s.memory_mb, s.min_free_disk_mb) == expected, f"{pname}: {s}"
        passed += 1

    # 2. Over-limit clamping (must never exceed 8 vCPU / 8192 MiB / 25600 MiB free disk)
    clamped = clamp_resources("max", cpu_count=32, memory_mb=65536, min_free_disk_mb=99999)
    assert clamped.cpu_count == E2B_MAX_CPU, clamped
    assert clamped.memory_mb == E2B_MAX_MEMORY_MB, clamped
    assert clamped.min_free_disk_mb == E2B_MAX_MIN_FREE_DISK_MB, clamped
    passed += 1

    # 3. Under-limit & 128 MiB alignment clamping
    low = clamp_resources("light", cpu_count=0, memory_mb=2000, min_free_disk_mb=512)
    assert low.cpu_count == E2B_MIN_CPU, low
    assert low.memory_mb == 1920, low  # 128 MiB aligned
    assert low.min_free_disk_mb == E2B_MIN_FREE_DISK_MB, low
    passed += 1

    # 4. Template setup script includes Clang, Rust 1.91.1 + rust-src, bindgen, and AOSP shim
    tscript = build_template_setup_script()
    for token in ("clang", "lld", "mkbootimg", "rust-src", "bindgen-cli", "/opt/aosp-shim"):
        assert token in tscript, f"missing {token} in template script"
    passed += 1

    # 5. Remote kernel script generation for both test-boot and android modes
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
    assert "ANDROID=0" in s_test and "NO_FIRMWARE=1" in s_test and "initramfs bootimg" in s_test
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

    # 6. Preset-specific fixed-size template naming
    assert resolve_template_name("balanced") == f"{DEFAULT_TEMPLATE}-balanced"
    assert resolve_template_name("light", "custom-tmpl") == "custom-tmpl"
    passed += 1

    # 7. Idempotent resume guard & pause helper
    assert ".doha-patches-applied" in s_test
    class _FakeSbx:
        def __init__(self): self.paused = False
        def pause(self): self.paused = True
    fs = _FakeSbx()
    assert _pause_sandbox(fs) and fs.paused
    passed += 1

    print(f"✔ e2b_kernel selftest: {passed}/{passed} passed.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="E2B sandbox backend for doha Linux 7.4 mainline kernel builds")
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("status", help="Check E2B SDK, API key, presets, and latest artifacts")
    sub.add_parser("selftest", help="Run offline unit tests (no API key or network needed)")

    def add_resource_flags(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--preset", choices=tuple(PRESETS), default="balanced", help="Resource preset (default: balanced)")
        sp.add_argument("--cpu", type=int, default=None, help=f"Override vCPUs (1..{E2B_MAX_CPU})")
        sp.add_argument("--memory-mb", type=int, default=None, help=f"Override RAM in MiB (1024..{E2B_MAX_MEMORY_MB})")
        sp.add_argument(
            "--min-free-disk-mb",
            type=int,
            default=None,
            help=f"Override min free disk in MiB (4096..{E2B_MAX_MIN_FREE_DISK_MB})",
        )
        sp.add_argument("--template", default=None, help=f"Override E2B template name (default: {DEFAULT_TEMPLATE}-<preset>)")

    sp_tmpl = sub.add_parser("setup-template", help="Build reusable E2B template with Clang/LLVM/Rust/mkbootimg")
    add_resource_flags(sp_tmpl)
    sp_tmpl.add_argument("--skip-cache", action="store_true", help="Rebuild template layers without cache")

    sp_build = sub.add_parser("build", help="Compile Linux 7.4 mainline kernel in an E2B sandbox and download artifacts")
    add_resource_flags(sp_build)
    sp_build.add_argument("--mode", choices=("test-boot", "android"), default="test-boot", help="test-boot (RAM fastboot boot) or android (ANDROID=1 Rust Binder)")
    sp_build.add_argument("--doha-repo", default=DEFAULT_DOHA_REPO)
    sp_build.add_argument("--doha-branch", default=DEFAULT_DOHA_BRANCH)
    sp_build.add_argument("--linux-repo", default=DEFAULT_LINUX_REPO)
    sp_build.add_argument("--linux-tag", default=DEFAULT_LINUX_TAG)
    sp_build.add_argument("--name", default="boot-mainline-7", help="Boot image base name")
    sp_build.add_argument("--no-cfi", action="store_true", help="Disable SCS/kCFI on android builds")
    sp_build.add_argument("--with-firmware", action="store_true", help="Attempt firmware staging (requires blobs in sandbox)")
    sp_build.add_argument("--cmdline-extra", default="msm.separate_gpu_kms=1")
    sp_build.add_argument("--outdir", default=str(DEFAULT_OUTDIR))
    sp_build.add_argument("--timeout", type=int, default=3000, help="Sandbox timeout in seconds (default: 3000)")
    sp_build.add_argument("--resume", action="store_true", help="Resume the last paused E2B sandbox instead of creating a new one")
    sp_build.add_argument("--sandbox-id", default="", help="Explicit E2B sandbox ID to resume")
    sp_build.add_argument("--dry-run", action="store_true", help="Print remote build script without starting a sandbox")

    sp_kill = sub.add_parser("kill-paused", help="Delete the last paused E2B sandbox")
    sp_kill.add_argument("--outdir", default=str(DEFAULT_OUTDIR))
    sp_kill.add_argument("--sandbox-id", default="", help="Explicit sandbox ID to delete")

    sp_boot = sub.add_parser("boot-latest", help="RAM-only fastboot boot of the latest downloaded E2B image")
    sp_boot.add_argument("--outdir", default=str(DEFAULT_OUTDIR))
    sp_boot.add_argument("--name", default="boot-mainline-7")
    sp_boot.add_argument("--fb", action="store_true", help="Boot the -fb.img (msm.modeset=0) fallback image")
    sp_boot.add_argument("--serial", default=os.environ.get("DOHA_TEST_SERIAL", ""))
    sp_boot.add_argument("--dry-run", action="store_true")

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    dispatch = {
        "status": cmd_status,
        "setup-template": cmd_setup_template,
        "build": cmd_build,
        "boot-latest": cmd_boot_latest,
        "kill-paused": cmd_kill_paused,
        "selftest": cmd_selftest,
    }
    return dispatch[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())
