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
  python3 -u - "$SYNC_JOBS" << 'PY_SYNC'
import os, re, signal, subprocess, sys, time

jobs = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 8
rate_re = re.compile(r"(?i)(?:\b(?:http\s*)?429\b|resource_exhausted|too many requests|rate[- ]?limit)")

checkout_jobs = max(jobs, os.cpu_count() or jobs)

def run_sync(j: int, watch_429: bool) -> tuple[int, bool]:
    retries = "2" if watch_429 else "5"
    cmd = [
        "repo", "sync", "-c", f"--jobs-network={j}", f"--jobs-checkout={checkout_jobs}",
        f"--retry-fetches={retries}",
        "--optimized-fetch", "--force-sync", "--force-checkout",
        "--no-tags", "--no-clone-bundle",
    ]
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
# Bake official crDroid NikGapps into vendor/nikgapps/ for Debloat EROFS builds.
if [ "$WITH_GAPPS" = 1 ]; then
  nikgapps_cache=${NIKGAPPS_CACHE_DIR:-$(dirname "$SRC")/cache/nikgapps}
  python3 "$HERE/tools/studio.py" --extract-nikgapps "$SRC/vendor/nikgapps" --cache-dir "$nikgapps_cache"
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
    python3 - "$SRC" "${BOOTANIM_LINE1:-Maintained by Ishwar Chandra}" "${BOOTANIM_LINE2:-github.com/ishwar-chandra}" <<'BOOTANIM_PY' || echo "build.sh: bootanimation stamp skipped (non-fatal)"
import io, os, shutil, sys, tarfile, zipfile
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

src_root = Path(sys.argv[1])
line1 = sys.argv[2]
line2 = sys.argv[3]

FONT_BOLD_CANDS = [
    "/usr/share/fonts/opentype/inter/InterDisplay-SemiBold.otf",
    "/usr/share/fonts/opentype/inter/Inter-SemiBold.otf",
    "/usr/share/fonts/truetype/inter/Inter-SemiBold.ttf",
    "/usr/share/fonts/truetype/roboto/unhinted/RobotoTTF/Roboto-Medium.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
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
        if os.path.isfile(c):
            try:
                return ImageFont.truetype(c, size)
            except Exception:
                pass
    return ImageFont.load_default()

def stamp_image_bytes(data: bytes, name: str) -> bytes:
    im = Image.open(io.BytesIO(data))
    orig_fmt = im.format or ("PNG" if name.lower().endswith(".png") else "JPEG")
    orig_mode = im.mode
    w, h = im.size
    if w < 180 or h < 180:
        return data
    work = im.convert("RGBA")
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    # Scale typography cleanly to frame width (Inter Display SemiBold + tracked Inter Regular)
    s1 = max(14, int(round(w * 0.030)))
    s2 = max(12, int(round(w * 0.022)))
    f1 = load_font(FONT_BOLD_CANDS, s1)
    f2 = load_font(FONT_REG_CANDS, s2)
    t1 = max(0.4, w * 0.0008)
    t2 = max(0.8, w * 0.0014)

    w1 = tracked_width(draw, line1, f1, t1)
    w2 = tracked_width(draw, line2, f2, t2)
    bottom_pad = max(16, int(round(h * 0.025)))
    gap = max(6, int(round(s1 * 0.40)))
    y2 = h - bottom_pad - s2
    y1 = y2 - gap - s1
    x1 = (w - w1) / 2.0
    x2 = (w - w2) / 2.0

    # Subtle dark shadow for contrast + crisp soft white/silver caption
    for dx, dy in ((0, 1), (0, 2)):
        draw_tracked(draw, x1 + dx, y1 + dy, line1, f1, (0, 0, 0, 175), t1)
        draw_tracked(draw, x2 + dx, y2 + dy, line2, f2, (0, 0, 0, 165), t2)
    draw_tracked(draw, x1, y1, line1, f1, (242, 245, 250, 242), t1)
    draw_tracked(draw, x2, y2, line2, f2, (162, 186, 214, 218), t2)

    out_im = Image.alpha_composite(work, overlay)
    if orig_fmt.upper() in ("JPEG", "JPG") or orig_mode in ("RGB", "P", "L"):
        # Avoid lossy default-palette dithering when converting indexed (P) crDroid frames
        out_im = out_im.convert("RGB")
    elif orig_mode != "RGBA":
        out_im = out_im.convert(orig_mode)
    buf = io.BytesIO()
    if orig_fmt.upper() in ("JPEG", "JPG"):
        out_im.save(buf, format="JPEG", quality=92)
    else:
        out_im.save(buf, format="PNG")
    return buf.getvalue()

def process_zip(path: Path) -> int:
    orig = path.with_name(path.name + ".doha-orig")
    if not orig.is_file():
        shutil.copy2(path, orig)
    tmp = path.with_name(path.name + ".tmp")
    count = 0
    with zipfile.ZipFile(orig, "r") as zin, zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_STORED) as zout:
        for info in zin.infolist():
            raw = zin.read(info.filename)
            if not info.is_dir() and info.filename.lower().endswith((".png", ".jpg", ".jpeg")):
                raw = stamp_image_bytes(raw, info.filename)
                count += 1
            zi = zipfile.ZipInfo(info.filename, date_time=info.date_time)
            zi.compress_type = zipfile.ZIP_STORED
            zi.external_attr = info.external_attr
            zout.writestr(zi, raw)
    tmp.replace(path)
    return count

def process_tar(path: Path) -> int:
    orig = path.with_name(path.name + ".doha-orig")
    if not orig.is_file():
        shutil.copy2(path, orig)
    tmp = path.with_name(path.name + ".tmp")
    mode_w = "w:gz" if path.name.endswith((".tar.gz", ".tgz")) else "w"
    count = 0
    with tarfile.open(orig, "r:*") as tin, tarfile.open(tmp, mode_w) as tout:
        for m in tin.getmembers():
            if m.isfile():
                raw = tin.extractfile(m).read()
                if m.name.lower().endswith((".png", ".jpg", ".jpeg")):
                    raw = stamp_image_bytes(raw, m.name)
                    count += 1
                ti = tarfile.TarInfo(m.name)
                ti.size = len(raw)
                ti.mode = m.mode
                ti.mtime = m.mtime
                tout.addfile(ti, io.BytesIO(raw))
            else:
                tout.addfile(m)
    tmp.replace(path)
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
        if not p.is_file() or p.name.endswith(".doha-orig"):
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
        print(f"build.sh: stamped {n} bootanimation frame(s) in {p.relative_to(src_root)} ('{line1}' / '{line2}')")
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
