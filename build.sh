#!/usr/bin/env bash
# Sync the crDroid 13 (Android 17) sources for amogus_doha (Moto G8 Plus),
# apply the fixes in patches/ and build the flashable zip.
#
# Usage: ./build.sh [SOURCE_DIR]      (default: ./crdroid)
#
# Environment:
#   JOBS          parallel build jobs (default: nproc)
#   BUILD_TARGET  mka target (default: bacon; e.g. bootimage, systemimage, vendorimage)
#   SYNC_JOBS     parallel repo sync jobs (default: 8; auto-falls back to 4 on HTTP 429)
#   SYNC_PROJECTS optional space-separated repo paths to sync selectively instead of
#                 the full tree (e.g. SYNC_PROJECTS="kernel/motorola/msm-4.14")
#   REPO_DEPTH    shallow-clone depth for repo init (unset = full history).
#                 REPO_DEPTH=1 downloads only each project's tip instead of
#                 ~100 GB of history, which also shrinks what the Drive
#                 backup has to carry. It needs the server to serve the
#                 exact commits the manifest pins; if a pin cannot be
#                 fetched shallow, repo says so and you drop back to a full
#                 sync (unset REPO_DEPTH and rerun).
#   MANIFEST_URL  manifest repo to init from (default: this checkout)
#   MANIFEST_BRANCH  manifest branch (default: this checkout's current
#                 branch, or main when MANIFEST_URL is set)
#   CCACHE_SIZE   ccache size limit (default: 80G)
#   SKIN_THROTTLE_C  skin temperature (°C) at which the thermal HAL reports
#                 throttling (default: 45)
#   OTA_CHANNEL   Updater feed baked into the build: debloat (default),
#                 vanilla or test. The test feed is the maintainer-only one
#                 used before an artifact is promoted to debloat; a build
#                 must be installed once before it can follow that feed.
#   ZIP_DIR       where finished builds are copied (default: zips/ next to
#                 SOURCE_DIR)
#   DEV_BUILD=1   skip dexpreopt/R8 and trim debug info for faster
#                 iteration; the zip gets a -dev suffix and must not ship
#   SKIP_SYNC=1   don't run repo init or repo sync
#   VARIANT       build variant: userdebug (default), user or eng.
#                 crDroid sets PRODUCT_NOT_DEBUGGABLE_IN_USERDEBUG, so both
#                 userdebug and user report ro.build.type=user and
#                 ro.debuggable=0; there is no adb root or shell dmesg.
#                 Read pstore from recovery.
#   ADB_KEY       test builds only: an adb public key (adbkey.pub) to trust
#                 in recovery and Android, with USB adb on by default, so
#                 adb works after a wipe without tapping "Allow"
#                 (doha_android#64). The zip gets an -adbkey suffix. Never
#                 release such a build.
set -euo pipefail

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
# Kit defaults & variant resolver (inlined so build.sh is standalone)
DEFAULT_SKIN_THROTTLE_C=45
DEFAULT_READAHEAD_KB=128
DEFAULT_ZRAM_MB=2560
die() { printf '%s: %s\n' "$(basename "$0" .sh)" "$*" >&2; exit 1; }
resolve_build_variant() {
  RELEASE=${RELEASE:-0}; TEST=${TEST:-0}
  case $RELEASE in 0|1) ;; *) die "RELEASE must be 0 or 1" ;; esac
  case $TEST in 0|1) ;; *) die "TEST must be 0 or 1" ;; esac
  [ "$RELEASE" = 1 ] && [ "$TEST" = 1 ] && die "RELEASE=1 and TEST=1 are mutually exclusive"
  if [ "$RELEASE" = 1 ]; then
    [ "${DEV_BUILD:-0}" = 0 ] || die "RELEASE=1 cannot be combined with DEV_BUILD=1"
    [ -z "${ADB_KEY:-}" ] || die "RELEASE=1 cannot be combined with ADB_KEY"
    VARIANT=user
  elif [ "$TEST" = 1 ] || [ "${OTA_CHANNEL:-}" = test ] || [ "${DEV_BUILD:-0}" = 1 ] || [ -n "${ADB_KEY:-}" ]; then
    VARIANT=${VARIANT:-userdebug}
  else
    VARIANT=${VARIANT:-user}
  fi
}
while [ $# -gt 0 ]; do
  case $1 in
    --release) RELEASE=1; shift ;;
    --test)    TEST=1; shift ;;
    --)        shift; break ;;
    -*)        die "unknown option: $1 (supported: --release, --test)" ;;
    *)         break ;;
  esac
done
SRC=$(mkdir -p "${1:-$PWD/crdroid}" && cd "${1:-$PWD/crdroid}" && pwd)
JOBS=${JOBS:-$(nproc)}
BUILD_TARGET=${BUILD_TARGET:-bacon}
# Start fast at 8 parallel sync jobs (fast local NVMe checkout after Drive
# restore and fast US fetches). If android.googlesource.com / GitHub returns a
# single HTTP 429 / RESOURCE_EXHAUSTED rate-limit error, repo_sync_smart()
# immediately kills the -j8 sync and falls back to -j4.
SYNC_JOBS=${SYNC_JOBS:-8}
MANIFEST_URL=${MANIFEST_URL:-$HERE}
DEVICE=amogus_doha
# Projects patched by the last run, as "<project> <patch blob> <tree>" lines.
STAMP=$SRC/.repo/doha-patches
SKIN_THROTTLE_C=${SKIN_THROTTLE_C:-$DEFAULT_SKIN_THROTTLE_C}
# VARIANT resolved after DEV_BUILD / OTA_CHANNEL below via resolve_build_variant.
# Dev-only speed switches. They change artifacts (no dexpreopt, no R8,
# less debug info), so the zip gets a -dev suffix and must never be
# published or fed to the Updater.
DEV_BUILD=${DEV_BUILD:-0}
case $DEV_BUILD in 0|1) ;; *) echo "DEV_BUILD must be 0 or 1" >&2; exit 1 ;; esac
# Variant axes (EROFS branch — 2 variants: debloat & vanilla):
#   debloat:  WITH_GAPPS=1, DEBLOAT=1 (default; official crDroid NikGapps baked in, bloat removed)
#   vanilla:  WITH_GAPPS=0, DEBLOAT=0 (no GApps, full crDroid features)
VANILLA=${VANILLA:-0}
case $VANILLA in 0|1) ;; *) echo "VANILLA must be 0 or 1" >&2; exit 1 ;; esac
if [ "$VANILLA" = 1 ] || [ "${OTA_CHANNEL:-}" = vanilla ] || [ "${WITH_GAPPS:-}" = 0 ]; then
  WITH_GAPPS=${WITH_GAPPS:-0}
  DEBLOAT=${DEBLOAT:-0}
else
  WITH_GAPPS=${WITH_GAPPS:-1}
  DEBLOAT=${DEBLOAT:-1}
fi
case $DEBLOAT in 0|1) ;; *) echo "DEBLOAT must be 0 or 1" >&2; exit 1 ;; esac
case $WITH_GAPPS in 0|1) ;; *) echo "WITH_GAPPS must be 0 or 1" >&2; exit 1 ;; esac
if [ "$WITH_GAPPS" = 0 ] && [ "$DEBLOAT" = 1 ]; then
  echo "WITH_GAPPS=0 (vanilla) cannot be combined with DEBLOAT=1" >&2; exit 1
fi
if [ "$WITH_GAPPS" = 1 ] && [ "$DEBLOAT" = 0 ]; then
  echo "Standard build removed; use DEBLOAT=1 WITH_GAPPS=1 (debloat) or VANILLA=1 (vanilla)" >&2; exit 1
fi
if [ "$WITH_GAPPS" = 0 ]; then
  UPDATER_CHANNEL=vanilla
else
  UPDATER_CHANNEL=debloat
fi
case ${OTA_CHANNEL:-} in
  '')      ;;
  vanilla) UPDATER_CHANNEL=vanilla
           [ "$WITH_GAPPS" = 0 ] && [ "$DEBLOAT" = 0 ] || { echo "OTA_CHANNEL=vanilla needs WITH_GAPPS=0 DEBLOAT=0" >&2; exit 1; } ;;
  debloat|test)
           UPDATER_CHANNEL=$OTA_CHANNEL
           [ "$DEBLOAT" = 1 ] && [ "$WITH_GAPPS" = 1 ] || { echo "OTA_CHANNEL=$OTA_CHANNEL needs DEBLOAT=1 WITH_GAPPS=1" >&2; exit 1; } ;;
  *)       echo "OTA_CHANNEL must be debloat, vanilla or test" >&2; exit 1 ;;
esac
resolve_build_variant
# Runtime read_ahead_kb applied to mmcblk0 and dm-*. device/qcom/common's
# init.aospa.perf.common.rc is the only writer that survives boot (it re-applies
# on vendor.post_boot.parsed=1, after qcom-post-boot); the value is rendered into
# patches/device/qcom/common.patch and patches/device/motorola/amogus.patch, so
# changing it re-applies those patches.
# 128 is AOSPA's own value and what the device ran before this knob existed.
READAHEAD_KB=${READAHEAD_KB:-$DEFAULT_READAHEAD_KB}
case $SKIN_THROTTLE_C in
  ''|*[!0-9]*) echo "SKIN_THROTTLE_C must be a whole number of °C" >&2; exit 1 ;;
esac
case $READAHEAD_KB in
  ''|*[!0-9]*) echo "READAHEAD_KB must be a whole number of KB" >&2; exit 1 ;;
esac

# repo needs a git identity, and git refuses to read a checkout owned by
# another user (common when this runs in a container). Pass both as
# command-line config so nothing is written to ~/.gitconfig.
name=$(git config user.name || echo builder)
email=$(git config user.email || echo builder@localhost)
export GIT_CONFIG_COUNT=3
export GIT_CONFIG_KEY_0=safe.directory GIT_CONFIG_VALUE_0='*'
export GIT_CONFIG_KEY_1=user.name GIT_CONFIG_VALUE_1="$name"
export GIT_CONFIG_KEY_2=user.email GIT_CONFIG_VALUE_2="$email"

cd "$SRC"

if [ "${SKIP_SYNC:-0}" != 1 ]; then
  # repo reads the manifest from a committed branch, while the patches come
  # from the working tree. Sync the branch that is checked out here, and refuse
  # to run with an uncommitted default.xml, so the two always match.
  if [ "$MANIFEST_URL" = "$HERE" ]; then
    if [ -z "${MANIFEST_BRANCH:-}" ]; then
      MANIFEST_BRANCH=$(git -C "$HERE" symbolic-ref -q --short HEAD) || {
        echo "$HERE has a detached HEAD; check out a branch or set MANIFEST_BRANCH" >&2
        exit 1
      }
    fi
    if ! git -C "$HERE" diff --quiet HEAD -- default.xml snippets/; then
      echo "default.xml or snippets/ has uncommitted changes; repo would not see them. Commit them first." >&2
      exit 1
    fi
  fi
  MANIFEST_BRANCH=${MANIFEST_BRANCH:-main}

  # Run init every time so a changed MANIFEST_URL or branch takes effect.
  # --partial-clone fetches blobs on checkout instead of downloading all
  # history up front. It is safer than --depth for the SHA-pinned doha
  # projects: repo falls back to a full fetch when a shallow pin cannot be
  # served, which can cost more than the initial partial clone.
  repo init -u "$MANIFEST_URL" -b "$MANIFEST_BRANCH" -m default.xml --git-lfs -g default,-darwin \
    --partial-clone ${REPO_DEPTH:+--depth="$REPO_DEPTH"}
  # --force-checkout lets a pin bump replace a project that still carries
  # the previous run's patch. Projects already at their pin aren't touched.
  # --optimized-fetch skips fetching a project already at its pinned SHA.
  # --force-sync is deliberately omitted: it can discard local Git data,
  # and the patch application already hard-resets each patched project.
  python3 -u - "$SYNC_JOBS" "${SYNC_PROJECTS:-}" << 'PY_SYNC'
import os, re, shlex, signal, subprocess, sys, time

jobs = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 8
sync_projects = shlex.split(sys.argv[2]) if len(sys.argv) > 2 and sys.argv[2].strip() else []
rate_re = re.compile(r"(?i)(?:\b(?:http\s*)?429\b|resource_exhausted|too many requests|rate[- ]?limit)")

checkout_jobs = max(jobs, os.cpu_count() or jobs)
if sync_projects:
    print(f"build.sh: selective repo sync for {len(sync_projects)} project(s): {' '.join(sync_projects)}", flush=True)

def run_sync(j: int, watch_429: bool) -> tuple[int, bool]:
    retries = "2" if watch_429 else "5"
    cmd = [
        "repo", "sync", "-c", f"--jobs-network={j}", f"--jobs-checkout={checkout_jobs}",
        f"--retry-fetches={retries}",
        "--optimized-fetch", "--force-sync", "--force-checkout",
        "--no-tags", "--no-clone-bundle",
    ] + sync_projects
    if not watch_429:
        return subprocess.call(cmd), False
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        start_new_session=True,
        text=True,
        bufsize=1,
        errors="replace",
    )
    hit_429 = False
    assert proc.stdout is not None
    for line in proc.stdout:
        sys.stdout.write(line)
        sys.stdout.flush()
        if rate_re.search(line):
            hit_429 = True
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                proc.wait()
            break
    else:
        proc.wait()
    return proc.returncode or 0, hit_429

if jobs > 4:
    rc, hit_429 = run_sync(jobs, watch_429=True)
    if hit_429:
        print(f"build.sh: rate limit detected at -j{jobs} — immediately falling back to -j4", flush=True)
        time.sleep(5)
        rc, _ = run_sync(4, watch_429=False)
    sys.exit(rc)
else:
    rc, _ = run_sync(jobs, watch_429=False)
    sys.exit(rc)
PY_SYNC
  # An interrupted sync can leave nested clang-r383902 in place while the parent
  # prebuilts/clang/host/linux-x86 checkout lacks Android.bp (breaking Soong on
  # trusty_dirgroup_prebuilts_clang_host_linux-x86). Self-heal automatically.
  if [ ! -f prebuilts/clang/host/linux-x86/Android.bp ]; then
    echo "build.sh: prebuilts/clang/host/linux-x86/Android.bp missing; force-resyncing clang prebuilts"
    rm -rf prebuilts/clang/host/linux-x86 \
           .repo/projects/prebuilts/clang/host/linux-x86.git \
           .repo/project-objects/platform/prebuilts/clang/host/linux-x86.git
    repo sync -c -j"$SYNC_JOBS" --retry-fetches=5 --force-sync --no-tags --no-clone-bundle \
      prebuilts/clang/host/linux-x86 prebuilts/clang/host/linux-x86/clang-r383902
  fi
fi

# Self-heal missing prebuilts/siso binary even when SKIP_SYNC=1 (an interrupted
# sync or Drive restore can leave prebuilts/siso without linux-x86/siso, causing
# Soong bootstrap to fail with execve ENOENT in 4s).
if [ ! -x prebuilts/siso/linux-x86/siso ]; then
  echo "build.sh: prebuilts/siso/linux-x86/siso missing; force-resyncing prebuilts/siso"
  rm -rf prebuilts/siso \
         .repo/projects/prebuilts/siso.git \
         .repo/project-objects/platform/prebuilts/siso.git
  repo sync -c -j"$SYNC_JOBS" --retry-fetches=5 --force-sync --force-checkout --no-tags --no-clone-bundle \
    prebuilts/siso
fi

# The tree object of a project's working tree, including untracked files, so
# we can tell whether it is still exactly as the last run left it.
worktree_id() {
  local index
  index=$(mktemp)
  (cd "$1" && cp "$(git rev-parse --git-path index)" "$index")
  GIT_INDEX_FILE=$index git -C "$1" add -A
  GIT_INDEX_FILE=$index git -C "$1" write-tree
  rm -f "$index"
}

reset_project() {
  git -C "$1" reset -q --hard
  git -C "$1" clean -q -fd
}

declare -A old_patch old_tree
if [ -f "$STAMP" ]; then
  while read -r proj blob tree; do
    old_patch[$proj]=$blob
    old_tree[$proj]=$tree
  done < "$STAMP"
fi

# Each patches/<project path>.patch applies to that project.
mapfile -t projects < <(cd "$HERE/patches" && find . -name '*.patch' | sed 's|^\./||; s|\.patch$||' | sort)
declare -A patched
for proj in "${projects[@]}"; do
  patched[$proj]=1
done

# Undo patches that were removed or renamed since the last run.
for proj in "${!old_patch[@]}"; do
  if [ -z "${patched[$proj]:-}" ] && [ -d "$proj" ]; then
    reset_project "$proj"
    echo "reverted $proj (its patch is gone)"
  fi
done

# Leave a project alone when its patch hasn't changed and its tree is
# exactly as the last run left it: rewriting the files would change their
# mtimes and make the build redo work. Otherwise reset it and apply the
# patch again, so a patch is never applied twice.
# Patches can contain @NAME@ placeholders for build settings. The recorded
# blob is that of the filled-in patch, so changing a setting counts as a
# changed patch.
OTA_BRANCH=${OTA_BRANCH:-ota}
render_patch() {
  sed -e "s/@SKIN_THROTTLE_MC@/$((SKIN_THROTTLE_C * 1000))/g" \
      -e "s/@DEBLOAT@/$DEBLOAT/g" \
      -e "s/@WITH_GAPPS@/$WITH_GAPPS/g" \
      -e "s/@READAHEAD_KB@/$READAHEAD_KB/g" \
      -e "s/@UPDATER_CHANNEL@/$UPDATER_CHANNEL/g" \
      -e "s|@OTA_BRANCH@|$OTA_BRANCH|g" \
      "$HERE/patches/$1.patch"
}

declare -A new_patch new_tree
for proj in "${projects[@]}"; do
  blob=$(render_patch "$proj" | git hash-object --stdin)
  new_patch[$proj]=$blob
  if [ "$blob" = "${old_patch[$proj]:-}" ]; then
    tree=$(worktree_id "$proj")
    if [ "$tree" = "${old_tree[$proj]:-}" ]; then
      new_tree[$proj]=$tree
      echo "unchanged patches/$proj.patch"
      continue
    fi
  fi
  reset_project "$proj"
  render_patch "$proj" | git -C "$proj" apply --whitespace=nowarn
  echo "applied patches/$proj.patch"
done

# An empty *file* at this path stops AOSP from treating
# device/motorola/amogus_doha/kernel-headers as the device's kernel header
# directory (it is added to the include path whenever the path exists, and
# there's no opt-out). The real headers come from
# PRODUCT_VENDOR_KERNEL_HEADERS, set in patches/device/motorola/targets.patch.
if [ ! -e device/motorola/amogus_doha/kernel-headers ]; then
  : > device/motorola/amogus_doha/kernel-headers
  unset 'new_tree[device/motorola/amogus_doha]'
fi

# Record the result only now, after kernel-headers exists, so the next run
# sees the same trees; reuse cached hashes/trees for unchanged projects.
for proj in "${projects[@]}"; do
  tree=${new_tree[$proj]:-$(worktree_id "$proj")}
  echo "$proj ${new_patch[$proj]} $tree"
done > "$STAMP.new"
mv "$STAMP.new" "$STAMP"

# Test builds can trust the build host's adb key (doha_android#64), through
# vendor/extra/product.mk, which vendor/lineage/config/common.mk inherits
# when it exists. It isn't in the manifest, so repo never touches it.
# PRODUCT_ADB_KEYS isn't used: Soong installs it only when ro.debuggable=1,
# and crDroid/LineageOS userdebug builds set ro.debuggable=0.
product=$SRC/out/target/product/$DEVICE
key_files=("$product/recovery/root/system/product/etc/security/adb_keys" "$product/product/etc/security/adb_keys")
# Bake official crDroid NikGapps and BigKaka AGC 9.6 GCam (_snap) into Debloat EROFS builds.
if [ "$WITH_GAPPS" = 1 ]; then
  nikgapps_cache=${NIKGAPPS_CACHE_DIR:-$(dirname "$SRC")/cache/nikgapps}
  python3 "$HERE/tools/studio.py" --extract-nikgapps "$SRC/vendor/nikgapps" --cache-dir "$nikgapps_cache"

  gcam_cache=${GCAM_CACHE_DIR:-$(dirname "$SRC")/cache/gcam}
  python3 - "$SRC/vendor/doha-gcam" "$gcam_cache" "$HERE/assets/gcam/doha_dslr.agc" "${GCAM_APK:-}" << 'PY_GCAM'
import hashlib, html, os, re, shutil, subprocess, sys, zipfile
from pathlib import Path

out_dir = Path(sys.argv[1])
cache_dir = Path(sys.argv[2])
cfg_src = Path(sys.argv[3])
override_apk = sys.argv[4].strip()

PAGE_URL = "https://www.celsoazevedo.com/files/android/google-camera/dev-BigKaka/f/dl98/"
APK_NAME = "AGC9.6.19_V7.0_snap.apk"
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"

def valid_apk(p: Path) -> bool:
    if not p.is_file() or p.stat().st_size < 50_000_000 or not zipfile.is_zipfile(p):
        return False
    try:
        with zipfile.ZipFile(p) as zf:
            return "AndroidManifest.xml" in zf.namelist()
    except Exception:
        return False

def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for ch in iter(lambda: f.read(1 << 20), b""):
            h.update(ch)
    return h.hexdigest()

cache_dir.mkdir(parents=True, exist_ok=True)
apk_path = Path(override_apk) if override_apk else (cache_dir / APK_NAME)

if not valid_apk(apk_path):
    if override_apk:
        raise RuntimeError(f"GCAM_APK is missing or invalid: {apk_path}")
    print(f"build.sh: fetching {APK_NAME} from Celso Azevedo...", flush=True)
    page = subprocess.check_output(
        ["curl", "-fsSL", "--max-time", "30", "-A", UA, PAGE_URL],
        text=True,
    )
    m = re.search(r'href="([^"]*' + re.escape(APK_NAME) + r')"', page)
    if not m:
        raise RuntimeError(f"Could not find {APK_NAME} link on {PAGE_URL}")
    dl_url = html.unescape(m.group(1))
    if dl_url.startswith("//"):
        dl_url = "https:" + dl_url
    elif dl_url.startswith("/"):
        dl_url = "https://www.celsoazevedo.com" + dl_url
    tmp = apk_path.with_suffix(".apk.part")
    subprocess.run(
        ["curl", "-fL", "-sS", "-A", UA, "-e", PAGE_URL, "-o", str(tmp), dl_url],
        check=True,
    )
    if not valid_apk(tmp):
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"Downloaded {APK_NAME} failed APK validation")
    tmp.replace(apk_path)
    print(f"build.sh: downloaded {APK_NAME} ({apk_path.stat().st_size // 1048576} MB)", flush=True)
else:
    print(f"build.sh: using cached {apk_path.name} ({apk_path.stat().st_size // 1048576} MB)", flush=True)

stamp_val = f"v3:{sha256(apk_path)[:24]}:{sha256(cfg_src)[:24]}"
stamp_file = out_dir / ".gcam_stamp"
if (
    stamp_file.is_file()
    and stamp_file.read_text().strip() == stamp_val
    and (out_dir / "Android.bp").is_file()
    and (out_dir / "Android.mk").is_file()
    and (out_dir / "gcam.mk").is_file()
    and (out_dir / APK_NAME).is_file()
):
    print("build.sh: vendor/doha-gcam already up to date", flush=True)
    sys.exit(0)

out_dir.mkdir(parents=True, exist_ok=True)
shutil.copy2(apk_path, out_dir / APK_NAME)
shutil.copy2(cfg_src, out_dir / "doha_dslr.agc")

# Pre-extract native libraries for preprocessed=true + extractNativeLibs=true:
# PackageManager does not extract .so files from read-only /product/app APKs,
# causing BigKaka's KillerApplication.unpackLib() to NPE on first launch.
# Install via BUILD_PREBUILT (LOCAL_MODULE_CLASS := ETC) instead of
# PRODUCT_COPY_FILES so Android 17's ELF prebuilt copy check never rejects them.
lib_root = out_dir / "lib"
if lib_root.exists():
    shutil.rmtree(lib_root)
abi_map = {"arm64-v8a": "arm64", "armeabi-v7a": "arm"}
mk_blocks = ["LOCAL_PATH := $(call my-dir)", ""]
pkg_names = ["DohaGCam"]
with zipfile.ZipFile(apk_path) as zf:
    for info in sorted(zf.infolist(), key=lambda x: x.filename):
        if not info.filename.startswith("lib/") or not info.filename.endswith(".so"):
            continue
        parts = info.filename.split("/")
        if len(parts) != 3 or parts[1] not in abi_map:
            continue
        dst_abi = abi_map[parts[1]]
        so_name = parts[2]
        dst = lib_root / dst_abi / so_name
        dst.parent.mkdir(parents=True, exist_ok=True)
        with zf.open(info) as src_f, dst.open("wb") as dst_f:
            shutil.copyfileobj(src_f, dst_f)
        safe_stem = "".join(c if c.isalnum() or c == "_" else "_" for c in so_name[:-3])
        mod_name = f"DohaGCam_lib_{dst_abi}_{safe_stem}"
        pkg_names.append(mod_name)
        mk_blocks.extend([
            "include $(CLEAR_VARS)",
            f"LOCAL_MODULE := {mod_name}",
            "LOCAL_MODULE_CLASS := ETC",
            f"LOCAL_MODULE_PATH := $(TARGET_OUT_PRODUCT)/app/DohaGCam/lib/{dst_abi}",
            f"LOCAL_SRC_FILES := lib/{dst_abi}/{so_name}",
            f"LOCAL_MODULE_STEM := {so_name}",
            "LOCAL_PRODUCT_MODULE := true",
            "include $(BUILD_PREBUILT)",
            "",
        ])

(out_dir / "Android.bp").write_text(f"""// Auto-generated by build.sh from {APK_NAME}
soong_namespace {{}}

android_app_import {{
    name: "DohaGCam",
    apk: "{APK_NAME}",
    filename: "DohaGCam.apk",
    presigned: true,
    preprocessed: true,
    skip_preprocessed_apk_checks: true,
    dex_preopt: {{
        enabled: false,
    }},
    product_specific: true,
    overrides: ["Aperture", "Camera2"],
}}
""")

(out_dir / "Android.mk").write_text("\n".join(mk_blocks))

pkg_lines = [f"    {m}" for m in pkg_names]
(out_dir / "gcam.mk").write_text(
    "# Auto-generated by build.sh (BigKaka AGC 9.6 V7.0 _snap + doha DSLR config)\n"
    "PRODUCT_PACKAGES += \\\n"
    + " \\\n".join(pkg_lines)
    + "\n\n"
    "PRODUCT_COPY_FILES += \\\n"
    "    vendor/doha-gcam/doha_dslr.agc:$(TARGET_COPY_OUT_PRODUCT)/etc/gcam/doha_dslr.agc\n"
)

stamp_file.write_text(stamp_val + "\n")
print("build.sh: generated vendor/doha-gcam (DohaGCam overrides Aperture + Camera2)", flush=True)
PY_GCAM
fi

rm -rf vendor/extra
if [ -n "${ADB_KEY:-}" ]; then
  key=$(cat "$ADB_KEY")
  case $key in
    QAAAA*) ;;
    *) echo "ADB_KEY must be an adb public key (adbkey.pub): $ADB_KEY" >&2; exit 1 ;;
  esac
  mkdir -p vendor/extra
  printf '%s\n' "$key" > vendor/extra/adb_keys
  cat > vendor/extra/product.mk <<'MK'
# Written by doha-crdroid build.sh because ADB_KEY was set (doha_android#64).
# Recovery's adbd and the system's adbd both trust /adb_keys, a symlink to
# /product/etc/security/adb_keys in both ramdisks. In recovery /product
# points to /system/product inside the ramdisk, so the key goes there; a
# file at recovery's /adb_keys is replaced by the symlink. ro.adb.secure
# stays 1.
PRODUCT_COPY_FILES += \
    vendor/extra/adb_keys:$(TARGET_COPY_OUT_RECOVERY)/root/system/product/etc/security/adb_keys \
    vendor/extra/adb_keys:$(TARGET_COPY_OUT_PRODUCT)/etc/security/adb_keys
PRODUCT_SYSTEM_DEFAULT_PROPERTIES += persist.sys.usb.config=adb
MK
else
  # Copied files stay in out/ after their rule is gone and would end up in
  # the images, so a normal build after a test build must delete them.
  rm -f "${key_files[@]}"
fi

export ALLOW_MISSING_DEPENDENCIES=true
# Release-safe build speedups (zero runtime impact on output ROM):
# - SKIP_ABI_CHECKS skips C++ header-abi-dumper/diff AST passes (saves 5-15 min)
# - USE_THINLTO_CACHE reuses ThinLTO bitcode across incremental/variant builds
export SKIP_ABI_CHECKS=${SKIP_ABI_CHECKS:-true}
export USE_THINLTO_CACHE=${USE_THINLTO_CACHE:-true}
if command -v ccache >/dev/null; then
  export USE_CCACHE=1 CCACHE_EXEC=$(command -v ccache)
  # Soong strips CCACHE_MAXSIZE/CCACHE_COMPRESS* from ninja's environment,
  # and build/make/core/ccache.mk overrides CCACHE_SLOPPINESS/BASEDIR, so
  # these must be written to ccache.conf instead of exported.
  ccache --set-config=max_size="${CCACHE_SIZE:-80G}" >/dev/null
  ccache --set-config=compression=true >/dev/null
  ccache --set-config=compression_level=1 >/dev/null
  ccache --set-config=compiler_check=content >/dev/null
  ccache --set-config=inode_cache=true >/dev/null 2>&1 || true
  ccache --set-config=base_dir=/ >/dev/null
  ccache --set-config=hash_dir=false >/dev/null
  ccache --set-config=sloppiness=time_macros,include_file_mtime,include_file_ctime,pch_defines,file_macro,locale,random_seed >/dev/null 2>&1 || true
  mkdir -p "${CCACHE_TEMPDIR:-/tmp/ccache-tmp}"
  ccache --set-config=temporary_dir="${CCACHE_TEMPDIR:-/tmp/ccache-tmp}" >/dev/null 2>&1 || true
fi

# RAM-aware Soong/Siso memory-stall protection (Android 17 soong_build + R8 spikes):
# - GOMEMLIMIT prevents soong_build Go heap from causing swap storms on <=56 GiB hosts
# - NINJA_HIGHMEM_NUM_JOBS caps simultaneous highmem/R8/link jobs independently of -j
_host_ram_gb=$(awk '/MemTotal:/{printf "%d", $2/1048576}' /proc/meminfo 2>/dev/null || echo 64)
if [ "$_host_ram_gb" -le 56 ]; then
  export GOMEMLIMIT="${GOMEMLIMIT:-28GiB}"
  export NINJA_HIGHMEM_NUM_JOBS="${NINJA_HIGHMEM_NUM_JOBS:-2}"
elif [ "$_host_ram_gb" -le 96 ]; then
  export GOMEMLIMIT="${GOMEMLIMIT:-46GiB}"
  export NINJA_HIGHMEM_NUM_JOBS="${NINJA_HIGHMEM_NUM_JOBS:-3}"
fi

# Idempotent R8 highmem_pool guard (LineageOS Gerrit 506574): prevents Siso from
# launching 12x 4 GB-heap local R8 jobs simultaneously on 48 GB RAM hosts.
if [ -f "$SRC/build/soong/java/dex.go" ]; then
  python3 - "$SRC/build/soong/java/dex.go" <<'PYEOF'
import re, sys
from pathlib import Path

p = Path(sys.argv[1])
txt = p.read_text()
pool_sym = "android.HighmemPool" if "android.HighmemPool" in txt else ("highmemPool" if "highmemPool" in txt else None)
if pool_sym:
    changed = [0]
    for rule_name in ("r8", "d8r8", "d8IncR8"):
        pat = re.compile(
            rf'({rule_name}\s*=\s*pctx\.AndroidStaticRule\(\s*"{rule_name}"\s*,\s*blueprint\.RuleParams\{{)(.*?)(\}}\s*,)',
            re.S,
        )
        def _add_pool(m):
            body = m.group(2)
            if "Pool:" in body:
                return m.group(0)
            changed[0] += 1
            return m.group(1) + body.rstrip() + f"\n\t\t\tPool:        {pool_sym},\n\t\t" + m.group(3)
        txt = pat.sub(_add_pool, txt, count=1)
    if changed[0]:
        p.write_text(txt)
        print(f"build.sh: patched {changed[0]} local R8 rule(s) in build/soong/java/dex.go to use {pool_sym}")
PYEOF
fi

# Fix BSNL India default APN selection in vendor/lineage apns-conf.xml:
# Legacy WAP APN "bsnllive" (proxy 10.220.67.131:8080) is listed before
# "bsnlnet" (no proxy) and both carry type="default", causing Android to
# auto-select the dead WAP proxy on BSNL 4G LTE (0 RX packets / timeouts).
# Strip "default" from proxy-bearing bsnllive entries whenever a proxy-less
# bsnlnet default APN exists for the same MCC+MNC.
if [ -f "$SRC/vendor/lineage/prebuilt/common/etc/apns-conf.xml" ]; then
  python3 - "$SRC/vendor/lineage/prebuilt/common/etc/apns-conf.xml" <<'PYEOF'
import re, sys
from pathlib import Path

p = Path(sys.argv[1])
txt = p.read_text(encoding="utf-8", errors="surrogateescape")

bsnlnet_pairs = set()
apn_tag_re = re.compile(r'<apn\b[^>]*/>', re.S)
attr_re = re.compile(r'(\w+)="([^"]*)"')

for m in apn_tag_re.finditer(txt):
    attrs = dict(attr_re.findall(m.group(0)))
    if (
        attrs.get("mcc") == "404"
        and attrs.get("apn", "").lower() == "bsnlnet"
        and not attrs.get("proxy", "").strip()
        and "default" in [t.strip().lower() for t in attrs.get("type", "").split(",")]
    ):
        bsnlnet_pairs.add((attrs.get("mcc", ""), attrs.get("mnc", "")))

changed = [0]
def _fix_bsnllive(m):
    tag = m.group(0)
    attrs = dict(attr_re.findall(tag))
    if (
        (attrs.get("mcc", ""), attrs.get("mnc", "")) in bsnlnet_pairs
        and attrs.get("apn", "").lower() == "bsnllive"
        and attrs.get("proxy", "").strip()
    ):
        types = [t.strip() for t in attrs.get("type", "").split(",") if t.strip()]
        new_types = [t for t in types if t.lower() != "default"]
        if len(new_types) != len(types):
            changed[0] += 1
            replacement = ",".join(new_types) if new_types else "wap"
            return re.sub(r'type="[^"]*"', f'type="{replacement}"', tag, count=1)
    return tag

new_txt = apn_tag_re.sub(_fix_bsnllive, txt)
if changed[0]:
    p.write_text(new_txt, encoding="utf-8", errors="surrogateescape")
    print(f"build.sh: stripped 'default' from {changed[0]} legacy proxy bsnllive APN(s) so bsnlnet is default")
PYEOF
fi

# Optional hybrid Siso + local bazel-remote cache (if daemon is listening on 127.0.0.1:9092)
if [ "${USE_BAZEL_REMOTE:-auto}" != "0" ] && (exec 3<>/dev/tcp/127.0.0.1/9092) 2>/dev/null; then
  exec 3>&- 2>/dev/null || true
  export USE_RBE=true USE_RBEPROXY=false RBE_service=127.0.0.1:9092
  echo "build.sh: detected local bazel-remote on 127.0.0.1:9092 (enabled Siso hybrid cache)"
fi

if [ "$DEV_BUILD" = 1 ]; then
  export WITH_DEXPREOPT=false DISABLE_PROGUARD=true \
         CLANG_DEFAULT_DEBUG_LEVEL=debug_level_1 \
         PRODUCT_MINIMIZE_JAVA_DEBUG_INFO=true
fi

# Optional build-time bootanimation footer stamp (keeps crDroid's official animation
# intact and adds maintainer name + GitHub profile cleanly at the bottom of each frame).
# Idempotent via .orig backup; skips gracefully if Pillow or archive is unavailable.
if [ "${STAMP_BOOTANIM:-1}" = 1 ]; then
  if ! python3 -c "import PIL" 2>/dev/null || [ ! -f /usr/share/fonts/opentype/inter/InterDisplay-SemiBold.otf ]; then
    if command -v apt-get >/dev/null 2>&1; then
      sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3-pil fonts-inter fonts-dejavu-core >/dev/null 2>&1 || true
    fi
  fi
  if python3 -c "import PIL" 2>/dev/null; then
    python3 - "$SRC" "${BOOTANIM_LINE1:-Maintained by Ishwar Chandra}" "${BOOTANIM_LINE2:-github.com/ishwar-chandra}" "${BOOTANIM_CANVAS_W:-1080}" "${BOOTANIM_CANVAS_H:-2280}" "${BOOTANIM_LOGO_SCALE:-0.80}" "${BOOTANIM_FONT:-$HERE/assets/fonts/PlaywriteID.ttf}" <<'BOOTANIM_PY' || echo "build.sh: bootanimation stamp skipped (non-fatal)"
import hashlib, io, math, os, re, shutil, sys, tarfile, zipfile
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter, ImageFont

src_root = Path(sys.argv[1])
line1 = sys.argv[2]
line2 = sys.argv[3]
canvas_w = int(sys.argv[4]) if len(sys.argv) > 4 else 1080
canvas_h = int(sys.argv[5]) if len(sys.argv) > 5 else 2280
logo_scale = float(sys.argv[6]) if len(sys.argv) > 6 else 0.80
bundled_font = sys.argv[7] if len(sys.argv) > 7 else ""

FONT_SCRIPT_CANDS = [
    bundled_font,
    "/usr/share/fonts/truetype/playwrite/PlaywriteID.ttf",
    "/usr/share/fonts/opentype/inter/InterDisplay-SemiBold.otf",
    "/usr/share/fonts/opentype/inter/Inter-SemiBold.otf",
    "/usr/share/fonts/truetype/inter/Inter-SemiBold.ttf",
    "/usr/share/fonts/truetype/roboto/unhinted/RobotoTTF/Roboto-Medium.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
]
FONT_REG_CANDS = [
    "/usr/share/fonts/opentype/inter/Inter-Regular.otf",
    "/usr/share/fonts/opentype/inter/InterDisplay-Regular.otf",
    "/usr/share/fonts/truetype/inter/Inter-Regular.ttf",
    "/usr/share/fonts/truetype/roboto/unhinted/RobotoTTF/Roboto-Regular.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/TTF/DejaVuSans.ttf",
]

def tracked_width(draw, text, font, tracking):
    if not text:
        return 0.0
    return sum(draw.textlength(ch, font=font) for ch in text) + tracking * (len(text) - 1)

def draw_tracked(draw, x, y, text, font, fill, tracking):
    cx = x
    for ch in text:
        draw.text((cx, y), ch, font=font, fill=fill)
        cx += draw.textlength(ch, font=font) + tracking

def load_font(cands, size):
    for c in cands:
        if c and os.path.isfile(c):
            try:
                f = ImageFont.truetype(c, size)
                try:
                    axes = f.get_variation_axes()
                    if any(a.get("name") == b"Weight" for a in axes):
                        f.set_variation_by_axes([400])
                except Exception:
                    pass
                return f, c
            except Exception:
                pass
    return ImageFont.load_default(), "default"

def rewrite_desc_txt(raw: bytes, tw: int, th: int) -> bytes:
    if tw <= 0 or th <= 0:
        return raw
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw
    lines = text.splitlines(keepends=True)
    for idx, ln in enumerate(lines):
        stripped = ln.rstrip("\r\n")
        m = re.match(r"^(\s*)(\d+)(\s+)(\d+)(\s+)(\d+)(\s*)$", stripped)
        if m:
            eol = ln[len(stripped):] or "\n"
            lines[idx] = f"{m.group(1)}{tw}{m.group(3)}{th}{m.group(5)}{m.group(6)}{m.group(7)}{eol}"
            break
    # Allow bootanimation outro (part2) to exit immediately once Android finishes booting
    # instead of blocking for 60 extra frames (~2s) after boot_progress_enable_screen.
    out = re.sub(r"(?m)^(\s*)c(\s+1\s+\d+\s+part2\b)", r"\1p\2", "".join(lines))
    return out.encode("utf-8")

def patch_sibling_bootanim_files(folder: Path, tw: int, th: int) -> None:
    if tw <= 0 or th <= 0:
        return
    desc = folder / "desc.txt"
    if desc.is_file():
        orig = desc.with_name(desc.name + ".doha-orig")
        if not orig.is_file():
            shutil.copy2(desc, orig)
        new_desc = rewrite_desc_txt(orig.read_bytes(), tw, th)
        if desc.read_bytes() != new_desc:
            desc.write_bytes(new_desc)
    mk = folder / "Android.mk"
    if mk.is_file():
        orig = mk.with_name(mk.name + ".doha-orig")
        if not orig.is_file():
            shutil.copy2(mk, orig)
        mk_txt = orig.read_text(encoding="utf-8", errors="ignore")
        new_mk = re.sub(
            r"(?m)^(\s*IMAGEHEIGHT\s*:?=\s*)\$\((?:IMAGEWIDTH|IMAGESIZE)\)\s*$",
            rf"\1$(if $(TARGET_SCREEN_HEIGHT),$(TARGET_SCREEN_HEIGHT),{th})",
            mk_txt,
        )
        new_mk = re.sub(
            r"(?m)^(\s*IMAGEWIDTH\s*:?=\s*)\$\(IMAGESIZE\)\s*$",
            rf"\1$(if $(TARGET_SCREEN_WIDTH),$(TARGET_SCREEN_WIDTH),{tw})",
            new_mk,
        )
        if new_mk != mk_txt and mk.read_text(encoding="utf-8", errors="ignore") != new_mk:
            mk.write_text(new_mk, encoding="utf-8")
    # crDroid 17.0+ builds bootanimation.zip via Android.bp + gen-bootanimation.sh,
    # which hardcodes square desc_w=680/desc_h=680 and would vertically squash our
    # full-screen (tw x th) frames unless the desc.txt header matches tw x th.
    gen_sh = folder / "gen-bootanimation.sh"
    if gen_sh.is_file():
        orig = gen_sh.with_name(gen_sh.name + ".doha-orig")
        if not orig.is_file():
            shutil.copy2(gen_sh, orig)
        sh_txt = orig.read_text(encoding="utf-8", errors="ignore")
        new_sh = re.sub(
            r'(?m)^(\s*echo\s+")\$\{desc_w\}\s+\$\{desc_h\}(\s+\$\{FPS\}"\s*>\s*"\$\{INTERMEDIATES\}/desc\.txt"\s*)$',
            rf'\g<1>{tw} {th}\g<2>',
            sh_txt,
        )
        if new_sh != sh_txt and gen_sh.read_text(encoding="utf-8", errors="ignore") != new_sh:
            gen_sh.write_text(new_sh, encoding="utf-8")

def nonblack_bbox(im: Image.Image):
    gray = im.convert("L").point(lambda p: 255 if p > 12 else 0)
    return gray.getbbox()

def merge_bbox(acc, box):
    if not box:
        return acc
    if not acc:
        return box
    return (min(acc[0], box[0]), min(acc[1], box[1]), max(acc[2], box[2]), max(acc[3], box[3]))

def ease_in_out_sine(u: float) -> float:
    u = max(0.0, min(1.0, u))
    return -(math.cos(math.pi * u) - 1.0) / 2.0

def ease_out_cubic(u: float) -> float:
    u = max(0.0, min(1.0, u))
    return 1.0 - (1.0 - u) ** 3

def make_slanted_reveal_mask(w: int, h: int, x_edge: float, feather: float = 18.0, slant: float = 0.20) -> Image.Image:
    m = Image.new("L", (w, h), 0)
    mp = m.load()
    y_mid = h * 0.5
    x_min = max(0, int(x_edge - feather - abs(slant) * h))
    x_max = min(w, int(x_edge + feather + abs(slant) * h) + 2)
    if x_min > 0:
        ImageDraw.Draw(m).rectangle([0, 0, x_min, h], fill=255)
    for y in range(h):
        local_edge = x_edge + (y_mid - y) * slant
        for x in range(x_min, x_max):
            diff = local_edge - x
            if diff >= feather:
                mp[x, y] = 255
            elif diff > -feather:
                mp[x, y] = int(round(255.0 * (diff + feather) / (2.0 * feather)))
    return m

L1_GRAD_STOPS = [
    (0.00, (255, 118, 118)),
    (0.22, (255, 196, 102)),
    (0.46, (124, 240, 178)),
    (0.72, (104, 214, 255)),
    (1.00, (192, 152, 255)),
]
L2_GRAD_STOPS = [
    (0.00, (125, 211, 252)),
    (0.50, (165, 200, 255)),
    (1.00, (196, 174, 255)),
]

def sample_gradient(stops, t: float):
    t = max(0.0, min(1.0, t))
    if t <= stops[0][0]:
        return stops[0][1]
    for i in range(len(stops) - 1):
        t0, c0 = stops[i]
        t1, c1 = stops[i + 1]
        if t <= t1:
            u = (t - t0) / max(1e-6, (t1 - t0))
            return tuple(int(round(c0[k] + (c1[k] - c0[k]) * u)) for k in range(3))
    return stops[-1][1]

def make_gradient_text(alpha_mask: Image.Image, stops, glow_alpha: int = 75):
    w, h = alpha_mask.size
    box = alpha_mask.getbbox()
    if not box:
        return Image.new("RGBA", (w, h), (0, 0, 0, 0)), (0, 0, w, h)
    x0, _, x1, _ = box
    span = max(1, x1 - x0)
    grad = Image.new("RGB", (w, h), (0, 0, 0))
    px = grad.load()
    for x in range(max(0, x0 - 20), min(w, x1 + 20)):
        c = sample_gradient(stops, (x - x0) / float(span))
        for y in range(h):
            px[x, y] = c
    colored = grad.convert("RGBA")
    colored.putalpha(alpha_mask)

    glow_a = alpha_mask.filter(ImageFilter.GaussianBlur(radius=5.0)).point(lambda p: int(p * glow_alpha / 255.0))
    glow = grad.convert("RGBA")
    glow.putalpha(glow_a)

    sh_a = alpha_mask.point(lambda p: int(p * 175 / 255))
    shadow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    sh_fill = Image.new("RGBA", (w, h), (0, 0, 0, 255))
    sh_fill.putalpha(sh_a)
    shadow.paste(sh_fill, (0, 2))

    out = Image.alpha_composite(shadow, glow)
    out = Image.alpha_composite(out, colored)
    return out, box

class FooterAnimator:
    """Pre-renders colorful crDroid-spectrum Playwrite Indonesia line1 + cyan-lavender
    Inter Regular line2 and generates per-frame sequential handwriting reveal strips."""
    def __init__(self, w: int, h: int):
        self.w = w
        self.h = h
        self.strip_h = max(220, int(round(h * 0.125)))
        self.strip_y0 = h - self.strip_h

        s1 = max(18, int(round(w * 0.031)))
        s2 = max(14, int(round(w * 0.024)))
        f1, self.font1_path = load_font(FONT_SCRIPT_CANDS, s1)
        f2, self.font2_path = load_font(FONT_REG_CANDS, s2)
        t2 = max(0.8, w * 0.0016)

        m1 = Image.new("L", (w, self.strip_h), 0)
        d1 = ImageDraw.Draw(m1)
        b1 = d1.textbbox((0, 0), line1, font=f1)
        w1 = b1[2] - b1[0]
        h1 = b1[3] - b1[1]

        m2 = Image.new("L", (w, self.strip_h), 0)
        d2 = ImageDraw.Draw(m2)
        w2 = tracked_width(d2, line2, f2, t2)

        bottom_pad = max(28, int(round(h * 0.048)))
        gap = max(14, int(round(s1 * 0.52)))
        y2 = self.strip_h - bottom_pad - s2
        y1 = y2 - gap - h1 - b1[1]
        x1 = (w - w1) / 2.0 - b1[0]
        x2 = (w - w2) / 2.0

        # Render full string at once so HarfBuzz keeps Playwrite cursive connections intact
        d1.text((x1, y1), line1, font=f1, fill=255)
        draw_tracked(d2, x2, y2, line2, f2, 240, t2)

        self.l1_layer, self.l1_box = make_gradient_text(m1, L1_GRAD_STOPS, glow_alpha=75)
        self.l2_layer, self.l2_box = make_gradient_text(m2, L2_GRAD_STOPS, glow_alpha=45)
        self.steady = Image.alpha_composite(self.l1_layer, self.l2_layer)

        # Precompute vertical stroke centroid per x column for the color-matched pen-tip glint
        self.col_y = {}
        px_a = m1.load()
        last_y = (self.l1_box[1] + self.l1_box[3]) / 2.0
        for x in range(self.l1_box[0], self.l1_box[2]):
            ys = [y for y in range(self.l1_box[1], self.l1_box[3]) if px_a[x, y] > 40]
            if ys:
                last_y = sum(ys) / len(ys)
            self.col_y[x] = last_y

    def render_overlay(self, intro_idx, intro_total):
        # None means loop/post-intro part -> full steady footer
        if intro_idx is None or intro_total <= 1:
            return self.steady

        # Finish line1 writing over ~72% of part0 (capped at 36 frames), line2 follows cleanly
        l1_start = 1
        l1_dur = max(8, min(36, int(round(intro_total * 0.72))))
        l2_start = max(l1_start + 4, int(round(l1_start + l1_dur * 0.78)))
        l2_dur = max(6, min(18, intro_total - l2_start))

        p1 = ease_in_out_sine((intro_idx - l1_start) / float(l1_dur))
        p2 = ease_out_cubic((intro_idx - l2_start) / float(l2_dur))
        if p1 >= 0.999 and p2 >= 0.999:
            return self.steady

        strip = Image.new("RGBA", (self.w, self.strip_h), (0, 0, 0, 0))
        if p1 > 0.0:
            if p1 >= 0.999:
                strip = Image.alpha_composite(strip, self.l1_layer)
            else:
                x0, x1 = self.l1_box[0] - 8, self.l1_box[2] + 12
                x_edge = x0 + (x1 - x0) * p1
                m1 = make_slanted_reveal_mask(self.w, self.strip_h, x_edge, feather=18.0, slant=0.20)
                masked1 = Image.new("RGBA", (self.w, self.strip_h), (0, 0, 0, 0))
                masked1.paste(self.l1_layer, (0, 0), m1)
                strip = Image.alpha_composite(strip, masked1)

                cx = max(self.l1_box[0], min(self.l1_box[2] - 1, int(round(x_edge))))
                cy = self.col_y[cx]
                spark = math.sin(p1 * math.pi) ** 0.5
                gc = sample_gradient(L1_GRAD_STOPS, (cx - self.l1_box[0]) / max(1.0, float(self.l1_box[2] - self.l1_box[0])))
                glint = Image.new("RGBA", (self.w, self.strip_h), (0, 0, 0, 0))
                gd = ImageDraw.Draw(glint)
                gd.ellipse([cx - 16, cy - 16, cx + 16, cy + 16], fill=(gc[0], gc[1], gc[2], int(145 * spark)))
                gd.ellipse([cx - 5, cy - 5, cx + 5, cy + 5], fill=(255, 255, 255, int(230 * spark)))
                glint = glint.filter(ImageFilter.GaussianBlur(radius=4.5))
                strip = Image.alpha_composite(strip, glint)

        if p2 > 0.0:
            if p2 >= 0.999:
                strip = Image.alpha_composite(strip, self.l2_layer)
            else:
                x0, x1 = self.l2_box[0] - 6, self.l2_box[2] + 10
                x_edge2 = x0 + (x1 - x0) * p2
                m2 = make_slanted_reveal_mask(self.w, self.strip_h, x_edge2, feather=20.0, slant=0.10)
                masked2 = Image.new("RGBA", (self.w, self.strip_h), (0, 0, 0, 0))
                masked2.paste(self.l2_layer, (0, 0), m2)
                strip = Image.alpha_composite(strip, masked2)

        return strip

def build_intro_index(img_names):
    parts = {}
    for name in img_names:
        norm = name.lstrip("./")
        part = norm.split("/", 1)[0] if "/" in norm else ""
        parts.setdefault(part, []).append(name)
    if not parts:
        return {}, 0
    intro_part = "part0" if "part0" in parts else sorted(parts.keys())[0]
    intro_frames = sorted(parts[intro_part])
    return {n: i for i, n in enumerate(intro_frames)}, len(intro_frames)

def stamp_image_bytes(data: bytes, name: str, union_bbox, anim_cache: dict, intro_idx, intro_total) -> bytes:
    im = Image.open(io.BytesIO(data))
    orig_fmt = im.format or ("PNG" if name.lower().endswith(".png") else "JPEG")
    orig_mode = im.mode
    w, h = im.size
    if w < 180 or h < 180:
        return data

    if canvas_w > 0 and canvas_h > 0:
        tw, th = max(w, canvas_w), max(h, canvas_h)
        rgba = im.convert("RGBA")
        if logo_scale > 0 and abs(logo_scale - 1.0) > 1e-3:
            nw = max(1, int(round(w * logo_scale)))
            nh = max(1, int(round(h * logo_scale)))
            rgba = rgba.resize((nw, nh), Image.LANCZOS)
            sx, sy = nw / float(w), nh / float(h)
        else:
            nw, nh = w, h
            sx, sy = 1.0, 1.0
        if union_bbox:
            vcx = ((union_bbox[0] + union_bbox[2]) / 2.0) * sx
            vcy = ((union_bbox[1] + union_bbox[3]) / 2.0) * sy
            ox = int(round(tw / 2.0 - vcx))
            oy = int(round(th / 2.0 - vcy))
        else:
            ox = (tw - nw) // 2
            oy = (th - nh) // 2
        work = Image.new("RGBA", (tw, th), (0, 0, 0, 255))
        work.paste(rgba, (ox, oy))
        w, h = tw, th
    else:
        work = im.convert("RGBA")

    key = (w, h)
    if key not in anim_cache:
        anim_cache[key] = FooterAnimator(w, h)
    fa = anim_cache[key]
    strip_ov = fa.render_overlay(intro_idx, intro_total)
    work.alpha_composite(strip_ov, (0, fa.strip_y0))

    out_im = work
    if orig_fmt.upper() in ("JPEG", "JPG") or orig_mode in ("RGB", "P", "L"):
        out_im = out_im.convert("RGB")
    elif orig_mode != "RGBA":
        out_im = out_im.convert(orig_mode)
    buf = io.BytesIO()
    if orig_fmt.upper() in ("JPEG", "JPG"):
        out_im.save(buf, format="JPEG", quality=92)
    else:
        out_im.save(buf, format="PNG")
    return buf.getvalue()

BOOTANIM_STAMP_VER = "v2"

def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()

def bootanim_input_hash(orig: Path) -> str:
    h = hashlib.sha256()
    h.update(BOOTANIM_STAMP_VER.encode("utf-8"))
    h.update(b"\0")
    h.update(sha256_file(orig).encode("utf-8"))
    for item in (line1, line2, str(canvas_w), str(canvas_h), f"{logo_scale:.6f}", bundled_font):
        h.update(b"\0")
        h.update(item.encode("utf-8"))
    if bundled_font and os.path.isfile(bundled_font):
        h.update(b"\0")
        h.update(sha256_file(Path(bundled_font)).encode("utf-8"))
    return h.hexdigest()[:24]

def process_zip(path: Path) -> int:
    orig = path.with_name(path.name + ".doha-orig")
    stamp = path.with_name(path.name + ".doha-stamp")
    if not orig.is_file():
        shutil.copy2(path, orig)
    in_hash = bootanim_input_hash(orig)
    if stamp.is_file() and path.is_file():
        expected = f"{in_hash}:{sha256_file(path)[:24]}"
        if stamp.read_text(encoding="utf-8", errors="ignore").strip() == expected:
            patch_sibling_bootanim_files(path.parent, canvas_w, canvas_h)
            return -1
    tmp = path.with_name(path.name + ".tmp")
    union_bbox = None
    img_names = []
    with zipfile.ZipFile(orig, "r") as zin:
        for info in zin.infolist():
            if not info.is_dir() and info.filename.lower().endswith((".png", ".jpg", ".jpeg")):
                img_names.append(info.filename)
                im = Image.open(io.BytesIO(zin.read(info.filename)))
                if im.width >= 180 and im.height >= 180:
                    union_bbox = merge_bbox(union_bbox, nonblack_bbox(im))
    intro_map, intro_total = build_intro_index(img_names)
    anim_cache = {}
    count = 0
    with zipfile.ZipFile(orig, "r") as zin, zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_STORED) as zout:
        for info in zin.infolist():
            raw = zin.read(info.filename)
            low_name = info.filename.lower()
            if not info.is_dir() and low_name.endswith((".png", ".jpg", ".jpeg")):
                raw = stamp_image_bytes(raw, info.filename, union_bbox, anim_cache, intro_map.get(info.filename), intro_total)
                count += 1
            elif not info.is_dir() and os.path.basename(low_name) == "desc.txt":
                raw = rewrite_desc_txt(raw, canvas_w, canvas_h)
            zi = zipfile.ZipInfo(info.filename, date_time=info.date_time)
            zi.compress_type = zipfile.ZIP_STORED
            zi.external_attr = info.external_attr
            zout.writestr(zi, raw)
    tmp.replace(path)
    stamp.write_text(f"{in_hash}:{sha256_file(path)[:24]}\n", encoding="utf-8")
    patch_sibling_bootanim_files(path.parent, canvas_w, canvas_h)
    return count

def process_tar(path: Path) -> int:
    orig = path.with_name(path.name + ".doha-orig")
    stamp = path.with_name(path.name + ".doha-stamp")
    if not orig.is_file():
        shutil.copy2(path, orig)
    in_hash = bootanim_input_hash(orig)
    if stamp.is_file() and path.is_file():
        expected = f"{in_hash}:{sha256_file(path)[:24]}"
        if stamp.read_text(encoding="utf-8", errors="ignore").strip() == expected:
            patch_sibling_bootanim_files(path.parent, canvas_w, canvas_h)
            return -1
    tmp = path.with_name(path.name + ".tmp")
    mode_w = "w:gz" if path.name.endswith((".tar.gz", ".tgz")) else "w"
    union_bbox = None
    img_names = []
    with tarfile.open(orig, "r:*") as tin:
        for m in tin.getmembers():
            if m.isfile() and m.name.lower().endswith((".png", ".jpg", ".jpeg")):
                img_names.append(m.name)
                im = Image.open(io.BytesIO(tin.extractfile(m).read()))
                if im.width >= 180 and im.height >= 180:
                    union_bbox = merge_bbox(union_bbox, nonblack_bbox(im))
    intro_map, intro_total = build_intro_index(img_names)
    anim_cache = {}
    count = 0
    with tarfile.open(orig, "r:*") as tin, tarfile.open(tmp, mode_w) as tout:
        for m in tin.getmembers():
            if m.isfile():
                raw = tin.extractfile(m).read()
                low_name = m.name.lower()
                if low_name.endswith((".png", ".jpg", ".jpeg")):
                    raw = stamp_image_bytes(raw, m.name, union_bbox, anim_cache, intro_map.get(m.name), intro_total)
                    count += 1
                elif os.path.basename(low_name) == "desc.txt":
                    raw = rewrite_desc_txt(raw, canvas_w, canvas_h)
                ti = tarfile.TarInfo(m.name)
                ti.size = len(raw)
                ti.mode = m.mode
                ti.mtime = m.mtime
                tout.addfile(ti, io.BytesIO(raw))
            else:
                tout.addfile(m)
    tmp.replace(path)
    stamp.write_text(f"{in_hash}:{sha256_file(path)[:24]}\n", encoding="utf-8")
    patch_sibling_bootanim_files(path.parent, canvas_w, canvas_h)
    return count

search_dirs = [
    src_root / "vendor" / "addons" / "prebuilt" / "bootanimation",
    src_root / "vendor" / "lineage" / "bootanimation",
    src_root / "vendor" / "crdroid" / "bootanimation",
]
targets = []
for d in search_dirs:
    if not d.is_dir():
        continue
    for p in sorted(d.iterdir()):
        if not p.is_file() or p.name.endswith((".doha-orig", ".doha-stamp")):
            continue
        low = p.name.lower()
        if low.endswith((".tar", ".tar.gz", ".tgz")) and "bootanimation" in low:
            targets.append(("tar", p))
        elif low.endswith(".zip") and ("1080" in low or low == "bootanimation.zip"):
            targets.append(("zip", p))

if not targets:
    print("build.sh: no crDroid bootanimation archive found to stamp; skipping")
else:
    for kind, p in targets:
        n = process_tar(p) if kind == "tar" else process_zip(p)
        if n < 0:
            print(f"build.sh: bootanimation already stamped (unchanged) in {p.relative_to(src_root)}")
        else:
            _, _f1 = load_font(FONT_SCRIPT_CANDS, 40)
            print(f"build.sh: stamped {n} bootanimation frame(s) ({canvas_w}x{canvas_h}, logo {int(round(logo_scale*100))}%, font={os.path.basename(_f1)}, color gradient) in {p.relative_to(src_root)} ('{line1}' / '{line2}')")
BOOTANIM_PY
  fi
fi

# envsetup.sh, breakfast and mka aren't errexit/nounset-clean, so check
# their results by hand.
set +eu
source build/envsetup.sh
breakfast "$DEVICE" "$VARIANT" || exit 1
# The targets patch filters AudioFX out of PRODUCT_PACKAGES, but an
# incremental out/ still carries the APK installed by an earlier build and
# would pack it into the system image. One installclean after the filter
# removes it; later builds stay incremental.
variant_stamp=$SRC/.repo/doha-variant
cur_flavor="${DEBLOAT}_${WITH_GAPPS}"
prev_flavor=$(cat "$variant_stamp" 2>/dev/null || echo "")
if [ "${FORCE_INSTALLCLEAN:-0}" = 1 ] ||
   [ -d "$product/system/app/AudioFX" ] ||
   [ -d "$product/system/priv-app/AudioFX" ] ||
   { [ -n "$prev_flavor" ] && [ "$prev_flavor" != "$cur_flavor" ]; }; then
  echo "Stale staged packages or variant change ($prev_flavor -> $cur_flavor) detected in $product: running installclean"
  mka installclean || exit 1
fi
printf '%s\n' "$cur_flavor" > "$variant_stamp"
# bacon alone: crDroid's OTA packaging uses the target-files staging
# directory and deletes it afterwards. Asking for target-files-package as
# well makes ninja zip that tree while it is being removed (lstat ENOENT).
mka -j"$JOBS" "$BUILD_TARGET" || exit 1
set -eu

if [ "$BUILD_TARGET" != "bacon" ]; then
  echo "build.sh: fast target '$BUILD_TARGET' complete in $product"
  ls -lh "$product"/*.img 2>/dev/null | tail -n 10 || true
  exit 0
fi

# The launcher's preview path is used by Recents and the widget picker, and this
# build has twice shipped it with a resources.arsc older than its own code: the
# missing drawable crashes LauncherAppWidgetHostView, and the interrupted bind
# leaves the workspace "loading", which silently disables every drag on the home
# screen (icons cannot be moved, folders cannot be made). A module-level clean
# does not fix it, only a build from an empty out/ does -- so fail here instead
# of handing out a zip whose launcher is already broken.
launcher_apk=$(find "$product" -path '*priv-app*' -name 'Launcher3*.apk' 2>/dev/null | head -1)
if [ -n "$launcher_apk" ]; then
  aapt2_bin=$SRC/out/host/linux-x86/bin/aapt2
  if [ -x "$aapt2_bin" ]; then
    # Dump once to a file instead of piping into `grep -q`: grep exits on its
    # first match, aapt2 then dies of SIGPIPE over the remaining ~3 MB of
    # resource table, and with pipefail that 141 reads as "drawable missing"
    # even when it is present.
    resdump=$(mktemp)
    if "$aapt2_bin" dump resources "$launcher_apk" >"$resdump" 2>/dev/null &&
       grep -q widget_internal_focus_bg "$resdump"; then
      echo "launcher resource table OK (widget_internal_focus_bg present)"
    else
      echo "ERROR: $(basename "$launcher_apk") has no widget_internal_focus_bg." >&2
      echo "       Code and resource table are out of step (stale resources.arsc)." >&2
      echo "       Delete out/ (or the Launcher3 intermediates) and build again." >&2
      rm -f "$resdump"
      exit 1
    fi
    rm -f "$resdump"
  else
    echo "WARNING: no aapt2 at $aapt2_bin; launcher resources unverified" >&2
  fi
fi

if [ -z "${ADB_KEY:-}" ]; then
  for f in "${key_files[@]}"; do
    [ ! -e "$f" ] || { echo "$f exists in a build without ADB_KEY" >&2; exit 1; }
  done
fi

# crDroid's bacon renames the OTA zip to crDroidAndroid-<version>.zip and
# then deletes the target_files intermediates, so the images cannot come
# from there (LineageOS hard-linked the zip and kept them). Take the zip
# from out/target/product/<device>/ and the images from PRODUCT_OUT.
# The zip name carries a YYYYMMDD date, so the newest sorts last.
dest=${ZIP_DIR:-$(dirname "$SRC")/zips}
zip=$(find "$product" -maxdepth 1 -name 'crDroidAndroid-*.zip' | sort | tail -1)
[ -n "$zip" ] || { echo "No crDroidAndroid-*.zip in $product" >&2; exit 1; }
built=$(basename "$zip" .zip)
# crDroid's own name is crDroidAndroid-<android>-<date>-<device>-v<version>,
# which repeats the device and the version in every image name. Keep only what
# the file cannot say itself: brand, device, date, variant.
# Use build completion date (UTC) rather than crDroid's build-start timestamp
date=$(date -u +%Y%m%d)
suffix=""
[ "$WITH_GAPPS" = 0 ] && suffix="-vanilla"
[ "$DEBLOAT" = 1 ] && suffix="-debloat"
[ "$DEV_BUILD" = 1 ] && suffix="$suffix-dev"
name=crDroid-doha-$date-erofs${suffix}${ADB_KEY:+-adbkey}
mkdir -p "$dest"
cp --reflink=auto "$zip" "$dest/$name.zip"
# Name the images after their zip, not plainly: debloat and vanilla builds
# keep different boot images (the product package list is compiled into the
# ramdisk), and both variants share ZIP_DIR, so plain boot.img/... would let
# one variant's images overwrite the other's. flash.sh reads the names out of
# the sha256sum below either way.
for img in boot dtbo vbmeta; do
  cp --reflink=auto "$product/$img.img" "$dest/$name-$img.img"
done
(cd "$dest" && sha256sum "$name.zip" "$name"-boot.img "$name"-dtbo.img "$name"-vbmeta.img > "$name.sha256sum")

echo
echo "Done. Build copied to $dest:"
ls -1 "$dest/$name"*
