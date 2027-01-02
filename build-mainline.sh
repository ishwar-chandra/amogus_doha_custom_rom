#!/usr/bin/env bash
# Build crDroid 13.2 (Android 17) for Motorola Moto G8 Plus (doha, XT2019-1)
# on the Linux 7.4 mainline kernel using ishwar-chandra/doha-mainline
# (doha-bringup) + ishwar-chandra/qcom-open-daemons (doha-bringup).
#
# Runs natively on a Linux build VM (no Docker required for the Android build;
# Mesa uses mainline/android/mesa/build-mesa.sh if MESA_OUT is not prebuilt).
#
# Usage:
#   ./build-mainline.sh [sync-rom|kernel|mesa|stage|build|all|selftest]
#
# Required for stage/all (cannot live in git — extract from your own phone):
#   MODEM_IMG   path to modem_a.img / modem_b.img / NON-HLOS.bin (or .zst)
#   BT_IMG      path to bluetooth_a.img / bluetooth_b.img / BTFM.bin (or .zst)
#   (OR set FW_STAGE=/path/to/fw-stage created by doha-mainline/mainline/firmware/extract.sh)
#
# Optional environment variables:
#   SRC                  crDroid 13.2 source dir (default: ./crdroid)
#   WORK                 mainline workspace dir (default: ./mainline-work)
#   DOHA_MAINLINE_REPO   default: https://github.com/ishwar-chandra/doha-mainline.git
#   DOHA_MAINLINE_BRANCH default: doha-bringup
#   LINUX_REPO           default: https://git.kernel.org/pub/scm/linux/kernel/git/torvalds/linux.git
#   LINUX_TAG            default: v7.4
#   SELINUX              enforcing (default) | permissive
#   SELINUX_NO_RETURN    1 to allow enforcing without bring-up timeout timer
#   ADB_KEY              path to adbkey.pub (test builds only; enables adb root on fresh /data)
#   CMDLINE_EXTRA        default: msm.separate_gpu_kms=1
#   DOHA_IMS_PLMN        default: 405871 (Jio India)
#   PRIVATE_CAMERA_REGS_DIR  optional local dir containing s5k2x5-regs.h and/or s5kgm1-regs.h
#   CAMERA_BLOBS_DIR     optional local dir containing vendor libmmcamera_mot_s5k*.so (auto-extracts headers)
#   JOBS                 compile parallelism (default: nproc)
#   OUTDIR               output directory for boot.img + super_*.img (default: ./out-mainline)
#   NAME                 output subfolder name (default: crdroid-mainline-YYYYMMDD-HHMM)
set -euo pipefail

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
SRC=${SRC:-$PWD/crdroid}
WORK=${WORK:-$PWD/mainline-work}
DOHA_MAINLINE_REPO=${DOHA_MAINLINE_REPO:-https://github.com/ishwar-chandra/doha-mainline.git}
DOHA_MAINLINE_BRANCH=${DOHA_MAINLINE_BRANCH:-doha-bringup}
DOHA_MAINLINE_DIR=${DOHA_MAINLINE_DIR:-$WORK/doha-mainline}
LINUX_REPO=${LINUX_REPO:-https://git.kernel.org/pub/scm/linux/kernel/git/torvalds/linux.git}
LINUX_TAG=${LINUX_TAG:-v7.4}
KSRC=${KSRC:-$WORK/linux-7.4-doha}
KOUT=${KOUT:-$WORK/kernel-out-android}
MESA_OUT=${MESA_OUT:-$WORK/mesa-out}
USERSPACE_SRC=${USERSPACE_SRC:-$WORK/userspace-src}
REGDB_CACHE=${REGDB_CACHE:-$WORK/wireless-regdb}
OUTDIR=${OUTDIR:-$PWD/out-mainline}
LOGDIR=${LOGDIR:-$OUTDIR/logs}
NAME=${NAME:-crdroid-mainline-$(date +%Y%m%d-%H%M)}
SELINUX=${SELINUX:-enforcing}
CMDLINE_EXTRA=${CMDLINE_EXTRA-msm.separate_gpu_kms=1}
DOHA_IMS_PLMN=${DOHA_IMS_PLMN:-405871}
JOBS=${JOBS:-$(nproc)}
WITH_GAPPS=${WITH_GAPPS:-1}
DEBLOAT=${DEBLOAT:-$WITH_GAPPS}
PRIVATE_CAMERA_REGS_DIR=${PRIVATE_CAMERA_REGS_DIR:-}
CAMERA_BLOBS_DIR=${CAMERA_BLOBS_DIR:-}
AUTO_FETCH_CAMERA_BLOBS=${AUTO_FETCH_CAMERA_BLOBS:-1}
DEVICE=amogus_doha_mainline
SUPER_DYNAMIC_LIMIT_BYTES=3854565376

# crDroid userspace patches from amogus_doha_custom_rom that are safe on
# mainline (explicitly excludes 4.14 kernel, device/motorola/amogus*,
# vendor/motorola/*, device/qcom/*, vendor/qcom/*, and hardware/motorola).
MAINLINE_SAFE_CRDROID_PATCHES=(
  frameworks/base
  packages/apps/Launcher3
  packages/apps/Settings
  packages/apps/crDroidSettings
  system/security
  vendor/lineage
)

die() { printf 'build-mainline: %s\n' "$*" >&2; exit 1; }

normalize_name() {
  case "$SELINUX" in
    permissive)
      case "$NAME" in *-permissive) ;; *) NAME="$NAME-permissive" ;; esac ;;
    enforcing)
      NAME="${NAME%-adbkey}"
      case "$NAME" in *-enforcing) ;; *) NAME="$NAME-enforcing" ;; esac ;;
    *) die "SELINUX must be permissive or enforcing (got: $SELINUX)" ;;
  esac
  [ -z "${ADB_KEY:-}" ] || case "$NAME" in *-adbkey) ;; *) NAME="$NAME-adbkey" ;; esac
}

check_selinux_return_guard() {
  [ "$SELINUX" = enforcing ] && [ "${SELINUX_NO_RETURN:-0}" != 1 ] || return 0
  [ -n "${ADB_KEY:-}" ] ||
    die "SELINUX=enforcing without ADB_KEY: set SELINUX_NO_RETURN=1 (for interactive recovery/power-key) or pass ADB_KEY + androidboot.doha.timeout=<s> + androidboot.slot_suffix=_a|_b in CMDLINE_EXTRA"
  [[ " $CMDLINE_EXTRA " =~ " androidboot.doha.timeout="[1-9][0-9]*" " ]] ||
    die "SELINUX=enforcing with return guard needs androidboot.doha.timeout=<seconds> in CMDLINE_EXTRA (or SELINUX_NO_RETURN=1)"
}

check_firmware_inputs() {
  if [ -n "${FW_STAGE:-}" ]; then
    [ -d "$FW_STAGE" ] || die "FW_STAGE=$FW_STAGE does not exist"
    return 0
  fi
  [ -n "${MODEM_IMG:-}" ] && [ -f "$MODEM_IMG" ] ||
    die "MODEM_IMG not set or missing (extract modem_a.img/modem_b.img or stock NON-HLOS.bin, or set FW_STAGE)"
  [ -n "${BT_IMG:-}" ] && [ -f "$BT_IMG" ] ||
    die "BT_IMG not set or missing (extract bluetooth_a.img/bluetooth_b.img or stock BTFM.bin, or set FW_STAGE)"
}

# Auto-fetch universal Global Retail (RETAIL) stock NON-HLOS.bin + BTFM.bin
# when no local MODEM_IMG/BT_IMG or FW_STAGE is supplied. Only generic SM6125/doha
# SoC firmware is extracted (FW_EFS=0, FW_SENSORS=0 — each phone keeps its own
# EFS/IMEI and calibration partitions at runtime).
ensure_firmware_inputs() {
  [ "${AUTO_FETCH_FIRMWARE:-1}" = 1 ] || return 0
  [ -n "${FW_STAGE:-}" ] && return 0
  local ch="${STOCK_FW_CHANNEL:-RETAIL}"
  local fw_dir="$WORK/firmware/$ch"
  local vb_dir="$WORK/firmware/vendor-blobs"

  # 1. Universal Global Retail (RETAIL) stock NON-HLOS.bin + BTFM.bin
  if [ ! -s "$fw_dir/NON-HLOS.bin" ] || [ ! -s "$fw_dir/BTFM.bin" ]; then
    mkdir -p "$fw_dir/dl" "$fw_dir/ext"
    echo "firmware: auto-fetching universal $ch stock firmware (NON-HLOS.bin + BTFM.bin)..."
    python3 "$HERE/tools/studio.py" --stock-fw --channel "$ch" --download-only --out "$fw_dir/dl" </dev/null
    local zipf
    zipf=$(ls -1t "$fw_dir/dl/$ch"/*.zip 2>/dev/null | head -1 || true)
    [ -f "$zipf" ] || die "failed to download stock firmware zip for channel $ch"
    unzip -q -j -o "$zipf" "*NON-HLOS.bin" "*BTFM.bin" -d "$fw_dir/ext"
    [ -s "$fw_dir/ext/NON-HLOS.bin" ] || die "NON-HLOS.bin not found inside $zipf"
    [ -s "$fw_dir/ext/BTFM.bin" ] || die "BTFM.bin not found inside $zipf"
    mv -f "$fw_dir/ext/NON-HLOS.bin" "$fw_dir/NON-HLOS.bin"
    mv -f "$fw_dir/ext/BTFM.bin" "$fw_dir/BTFM.bin"
    rm -rf "$fw_dir/dl" "$fw_dir/ext"
    echo "ok: cached universal $ch firmware (NON-HLOS.bin + BTFM.bin) in $fw_dir"
  else
    echo "ok: reusing cached $ch firmware in $fw_dir"
  fi
  [ -n "${MODEM_IMG:-}" ] && [ -f "$MODEM_IMG" ] || MODEM_IMG="$fw_dir/NON-HLOS.bin"
  [ -n "${BT_IMG:-}" ] && [ -f "$BT_IMG" ] || BT_IMG="$fw_dir/BTFM.bin"

  # 2. 10 universal SM6125/doha vendor blobs (touch, haptic, amp, GPU SQE,
  #    sensors registry, NFC config) from the pinned vendor repos — zero
  #    per-device EFS/IMEI/calibration data.
  local base_doha="https://raw.githubusercontent.com/aldair402/android_vendor_motorola_amogus_doha/7b6d8adfee61b37bea3f08715d89936dd74d6849"
  local base_amogus="https://raw.githubusercontent.com/aldair402/android_vendor_motorola_amogus/85187ccfe24f696f8ccfc68f2f03529fc0caa98f"
  local spec repo rel base dst src_dst fetched=0
  for spec in \
    "amogus_doha:proprietary/vendor/firmware/focaltech-ft8719-a0-0000-doha.bin" \
    "amogus_doha:proprietary/vendor/firmware/ds_Himax_firmware.bin" \
    "amogus_doha:proprietary/vendor/firmware/aw8695_haptic_doha.bin" \
    "amogus_doha:proprietary/vendor/etc/libnfc-nci.conf" \
    "amogus_doha:proprietary/vendor/etc/libnfc-nxp.conf" \
    "amogus:proprietary/vendor/firmware/a630_sqe.fw" \
    "amogus:proprietary/vendor/firmware/cs35l41-dsp1-prot.wmfw" \
    "amogus:proprietary/vendor/firmware/cs35l41-dsp1-spk-prot.bin" \
    "amogus:proprietary/vendor/firmware/cs35l41-dsp1-rcv-prot.bin" \
    "amogus:proprietary/vendor/etc/sensors/sns_reg_config" \
    "amogus:proprietary/vendor/lib/libmmcamera_mot_s5k2x5sp.so"; do
    repo="${spec%%:*}"
    rel="${spec#*:}"
    dst="$vb_dir/$repo/$rel"
    if [ ! -s "$dst" ]; then
      [ "$repo" = "amogus_doha" ] && base="$base_doha" || base="$base_amogus"
      mkdir -p "$(dirname "$dst")"
      curl -fsSL -o "$dst.part" "$base/$rel" || die "failed to fetch universal vendor blob $repo/$rel"
      mv -f "$dst.part" "$dst"
      fetched=$((fetched + 1))
    fi
    src_dst="$SRC/vendor/motorola/$repo/$rel"
    if [ ! -s "$src_dst" ]; then
      mkdir -p "$(dirname "$src_dst")"
      cp -f "$dst" "$src_dst"
    fi
  done
  if [ "$fetched" -gt 0 ]; then
    echo "ok: fetched $fetched universal vendor blob(s) into $vb_dir and staged in $SRC/vendor/motorola"
  else
    echo "ok: universal vendor blobs staged in $SRC/vendor/motorola/{amogus_doha,amogus}"
  fi
}
ensure_linux_firmware() {
  local base="${LINUX_FIRMWARE:-/lib/firmware}"
  local lf_dir="$WORK/linux-firmware"
  local ath="ath10k/WCN3990/hw1.0/firmware-5.bin"
  if { [ -f "$base/$ath" ] || [ -f "$base/$ath.zst" ] || [ -f "$base/$ath.xz" ]; } \
     && { [ -f "$base/regulatory.db" ] || [ -f "$base/regulatory.db.zst" ] || [ -f "$base/regulatory.db.xz" ]; } \
     && { [ -f "$base/regulatory.db.p7s" ] || [ -f "$base/regulatory.db.p7s.zst" ] || [ -f "$base/regulatory.db.p7s.xz" ]; }; then
    LINUX_FIRMWARE="$base"
    return 0
  fi
  if [ ! -s "$lf_dir/$ath" ]; then
    mkdir -p "$lf_dir/$(dirname "$ath")"
    if [ -f "$base/$ath" ]; then
      cp "$base/$ath" "$lf_dir/$ath"
    else
      echo "firmware: fetching upstream linux-firmware $ath..."
      curl -fsSL -o "$lf_dir/$ath.part" \
        "https://git.kernel.org/pub/scm/linux/kernel/git/firmware/linux-firmware.git/plain/$ath"
      mv -f "$lf_dir/$ath.part" "$lf_dir/$ath"
      echo "ok: cached $lf_dir/$ath"
    fi
  fi
  if [ ! -s "$lf_dir/regulatory.db" ] || [ ! -s "$lf_dir/regulatory.db.p7s" ]; then
    mkdir -p "$lf_dir"
    local rtmp="$WORK/wireless-regdb-git"
    rm -rf "$rtmp"
    echo "firmware: fetching upstream wireless-regdb (regulatory.db + .p7s)..."
    git clone --depth 1 -q https://git.kernel.org/pub/scm/linux/kernel/git/wens/wireless-regdb.git "$rtmp"
    cp "$rtmp/regulatory.db" "$rtmp/regulatory.db.p7s" "$lf_dir/"
    rm -rf "$rtmp"
    echo "ok: cached $lf_dir/regulatory.db(.p7s)"
  fi
  LINUX_FIRMWARE="$lf_dir"
}

ensure_doha_mainline() {
  mkdir -p "$WORK"
  if [ ! -d "$DOHA_MAINLINE_DIR/.git" ]; then
    git clone --branch "$DOHA_MAINLINE_BRANCH" --single-branch "$DOHA_MAINLINE_REPO" "$DOHA_MAINLINE_DIR"
  else
    git -C "$DOHA_MAINLINE_DIR" fetch origin "$DOHA_MAINLINE_BRANCH"
    git -C "$DOHA_MAINLINE_DIR" checkout -f -B "$DOHA_MAINLINE_BRANCH" FETCH_HEAD
    git -C "$DOHA_MAINLINE_DIR" clean -fdq
  fi
  echo "[COMMIT] doha-mainline ($DOHA_MAINLINE_BRANCH @ $(git -C "$DOHA_MAINLINE_DIR" rev-parse --short HEAD)) — $(git -C "$DOHA_MAINLINE_DIR" log -1 --format=%s 2>/dev/null || true)"
}

apply_crdroid_userspace_patches() {
  local proj patchfile
  for proj in "${MAINLINE_SAFE_CRDROID_PATCHES[@]}"; do
    patchfile="$HERE/patches/$proj.patch"
    [ -f "$patchfile" ] || continue
    [ -d "$SRC/$proj" ] || { echo "warn: $SRC/$proj missing, skipping $proj.patch"; continue; }
    if git -C "$SRC/$proj" apply --check "$patchfile" 2>/dev/null; then
      git -C "$SRC/$proj" apply "$patchfile"
      echo "applied crDroid patch: $proj"
    elif git -C "$SRC/$proj" apply --reverse --check "$patchfile" 2>/dev/null; then
      echo "already applied crDroid patch: $proj"
    else
      echo "warn: crDroid patch $proj did not apply cleanly (check manually if needed)"
    fi
  done

  # BSNL India default APN fix (strip default from legacy proxy bsnllive when bsnlnet exists)
  local apns="$SRC/vendor/lineage/prebuilt/common/etc/apns-conf.xml"
  if [ -f "$apns" ]; then
    python3 - "$apns" <<'PYEOF'
import re, sys
from pathlib import Path

p = Path(sys.argv[1])
txt = p.read_text(encoding="utf-8", errors="surrogateescape")
apn_tag_re = re.compile(r'<apn\b[^>]*/>', re.S)
attr_re = re.compile(r'(\w+)="([^"]*)"')
bsnlnet_pairs = set()
for m in apn_tag_re.finditer(txt):
    a = dict(attr_re.findall(m.group(0)))
    if a.get("mcc") == "404" and a.get("apn", "").lower() == "bsnlnet" and not a.get("proxy", "").strip():
        if "default" in [t.strip().lower() for t in a.get("type", "").split(",")]:
            bsnlnet_pairs.add((a.get("mcc", ""), a.get("mnc", "")))
changed = [0]
def fix(m):
    tag = m.group(0)
    a = dict(attr_re.findall(tag))
    if (a.get("mcc", ""), a.get("mnc", "")) in bsnlnet_pairs and a.get("apn", "").lower() == "bsnllive" and a.get("proxy", "").strip():
        types = [t.strip() for t in a.get("type", "").split(",") if t.strip()]
        nt = [t for t in types if t.lower() != "default"]
        if len(nt) != len(types):
            changed[0] += 1
            rep = ",".join(nt) if nt else "wap"
            return re.sub(r'type="[^"]*"', f'type="{rep}"', tag, count=1)
    return tag
new_txt = apn_tag_re.sub(fix, txt)
if changed[0]:
    p.write_text(new_txt, encoding="utf-8", errors="surrogateescape")
    print(f"ok: stripped 'default' from {changed[0]} legacy proxy bsnllive APN(s)")
PYEOF
  fi
}

cleanup_legacy_414_tree() {
  [ -d "$SRC" ] || return 0
  # When resuming from a restored 4.14 backup, remove obsolete snippets/doha.xml
  # working trees (never touching device/motorola/amogus_doha_mainline*) and
  # reset the 4 legacy 4.14 kernel-workaround repos so repo sync succeeds cleanly.
  local rel
  for rel in     kernel/motorola/msm-4.14     hardware/motorola     device/motorola/amogus     device/motorola/amogus-kernel     device/motorola/amogus_doha     device/motorola/common     device/motorola/targets     device/qcom/common     device/qcom/qssi     device/sony/sepolicy     vendor/motorola     vendor/motorola-dolby     vendor/qcom/common     vendor/qcom/opensource/audio/sm8150     vendor/qcom/opensource/audio/st-hal     vendor/qcom/opensource/data-ipa-cfg-mgr     vendor/qcom/opensource/data-ipa-cfg-mgr-legacy     vendor/qcom/opensource/display-commonsys-intf     vendor/qcom/opensource/display/sm8150     vendor/qcom/opensource/gps/legacy     vendor/qcom/opensource/media/sm8150     vendor/qcom/opensource/recovery-ext     vendor/qcom/opensource/thermal     hardware/qcom/bootctrl     prebuilts/clang/host/linux-x86/clang-r383902; do
    if [ "$rel" = "vendor/motorola" ]; then
      if [ -e "$SRC/vendor/motorola/.git" ] || [ -e "$SRC/vendor/motorola/amogus/.git" ] || [ -e "$SRC/vendor/motorola/amogus_doha/.git" ]; then
        rm -rf "$SRC/vendor/motorola"
        echo "cleanup: removed obsolete 4.14 tree vendor/motorola"
      fi
    elif [ -e "$SRC/$rel" ]; then
      rm -rf "$SRC/$rel"
      echo "cleanup: removed obsolete 4.14 tree $rel"
    fi
  done
  # Fix AOSPA -> AOSP external/fastrpc hooks mismatch from 4.14 backups
  if [ -d "$SRC/.repo/project-objects/android_external_fastrpc.git" ] ||      [ -d "$SRC/.repo/projects/external/fastrpc.git" ] && [ -d "$SRC/.repo/project-objects/platform/external/fastrpc.git" ]; then
    rm -rf "$SRC/external/fastrpc"            "$SRC/.repo/projects/external/fastrpc.git"            "$SRC/.repo/project-objects/platform/external/fastrpc.git"            "$SRC/.repo/project-objects/android_external_fastrpc.git"
    echo "cleanup: cleared stale external/fastrpc repo metadata"
  fi
  for rel in frameworks/av frameworks/native packages/modules/Connectivity system/zygote; do
    if [ -d "$SRC/$rel/.git" ] || [ -f "$SRC/$rel/.git" ]; then
      git -C "$SRC/$rel" reset --hard -q 2>/dev/null || true
      git -C "$SRC/$rel" clean -fd -q 2>/dev/null || true
    fi
  done
}

do_sync_rom() {
  cleanup_legacy_414_tree
  SYNC_ONLY=1 "$HERE/build.sh" "$SRC"
  apply_crdroid_userspace_patches
}


version_lt() {
  [ "$1" != "$2" ] && [ "$(printf '%s\n%s\n' "$1" "$2" | sort -V | head -1)" = "$1" ]
}

resolve_kernel_toolchain() {
  # Auto-detect AOSP Clang and Rust prebuilts (preferring doha-mainline's tested
  # clang-r596125 / rustc 1.91.1, falling back to the newest available in $SRC).
  if [ -z "${CLANG:-}" ] || [ ! -x "$CLANG/bin/clang" ]; then
    if [ -x "$SRC/prebuilts/clang/host/linux-x86/clang-r596125/bin/clang" ]; then
      CLANG="$SRC/prebuilts/clang/host/linux-x86/clang-r596125"
    else
      CLANG=$(ls -d "$SRC"/prebuilts/clang/host/linux-x86/clang-r* 2>/dev/null | sort -V | tail -1 || true)
    fi
  fi
  [ -n "${CLANG:-}" ] && [ -x "$CLANG/bin/clang" ] || die "no AOSP clang found under $SRC/prebuilts/clang/host/linux-x86"

  if [ -z "${RUSTC:-}" ] || [ ! -x "$RUSTC" ]; then
    if [ -x "$SRC/prebuilts/rust-toolchain/linux-x86/1.91.1/bin/rustc" ]; then
      RUSTC="$SRC/prebuilts/rust-toolchain/linux-x86/1.91.1/bin/rustc"
    else
      RUSTC=$(ls "$SRC"/prebuilts/rust-toolchain/linux-x86/1.*/bin/rustc 2>/dev/null | sort -V | tail -1 || true)
    fi
  fi
  [ -n "${RUSTC:-}" ] && [ -x "$RUSTC" ] || die "no AOSP rustc found under $SRC/prebuilts/rust-toolchain/linux-x86"

  if [ -z "${BINDGEN:-}" ]; then
    BINDGEN="$SRC/prebuilts/clang-tools/linux-x86/bin/bindgen"
  fi

  # Guard against rust-lang/rust-bindgen#3264: bindgen < 0.72.1 with libclang >= 22
  # emits opaque `pub _address: u8` structs for C kernel headers (breaking rust/kernel.o).
  local clang_maj bg_ver cached_bg cargo_bin libdir
  clang_maj=$("$CLANG/bin/clang" --version 2>/dev/null | sed -nE 's/.*clang version ([0-9]+).*/\1/p' | head -1)
  clang_maj=${clang_maj:-0}
  bg_ver=""
  if [ -x "$BINDGEN" ]; then
    bg_ver=$("$BINDGEN" --version 2>/dev/null | grep -oE '[0-9]+\.[0-9]+\.[0-9]+' | head -1 || true)
  fi

  if [ -z "$bg_ver" ] || { [ "$clang_maj" -ge 22 ] && version_lt "$bg_ver" "0.72.1"; }; then
    cached_bg="$WORK/bindgen-0.72.1/bin/bindgen"
    if [ ! -x "$cached_bg" ]; then
      cargo_bin="$(dirname "$RUSTC")/cargo"
      [ -x "$cargo_bin" ] || cargo_bin=$(ls "$SRC"/prebuilts/rust-toolchain/linux-x86/1.*/bin/cargo 2>/dev/null | sort -V | tail -1 || true)
      [ -x "$cargo_bin" ] || cargo_bin=$(command -v cargo || true)
      [ -x "$cargo_bin" ] || die "bindgen (${bg_ver:-missing}) < 0.72.1 with clang $clang_maj and no cargo available to build bindgen-cli 0.72.1"
      echo "toolchain: AOSP bindgen (${bg_ver:-missing}) < 0.72.1 with clang $clang_maj (rust-bindgen#3264); building cached bindgen-cli 0.72.1..."
      mkdir -p "$WORK/bindgen-0.72.1"
      CARGO_HOME="${CARGO_HOME:-$WORK/cargo-home}" \
        RUSTC="$RUSTC" \
        CC="$CLANG/bin/clang" \
        PATH="$(dirname "$cargo_bin"):$CLANG/bin:$PATH" \
        "$cargo_bin" install --locked --root "$WORK/bindgen-0.72.1" bindgen-cli --version 0.72.1
    fi
    BINDGEN="$cached_bg"
    if [ -z "${LIBCLANG_PATH:-}" ]; then
      for libdir in \
        "$CLANG/lib" \
        "$CLANG/lib64" \
        "$SRC/prebuilts/clang-tools/linux-x86/lib64" \
        $(ls -d /usr/lib/llvm-*/lib 2>/dev/null | sort -Vr) \
        /usr/lib/x86_64-linux-gnu; do
        if [ -d "$libdir" ] && ls "$libdir"/libclang*.so* >/dev/null 2>&1; then
          LIBCLANG_PATH="$libdir"
          break
        fi
      done
    fi
    if [ -d "$KOUT/rust" ] && [ ! -f "$KOUT/rust/.bindgen-0.72.1" ]; then
      rm -rf "$KOUT/rust"
      echo "toolchain: cleared stale $KOUT/rust bindings for bindgen 0.72.1"
    fi
  fi

  echo "ok: kernel toolchain CLANG=$(basename "$CLANG") (clang $clang_maj) RUSTC=$("$RUSTC" --version | awk '{print $2}') BINDGEN=$("$BINDGEN" --version 2>/dev/null | head -1)${LIBCLANG_PATH:+ LIBCLANG_PATH=$LIBCLANG_PATH}"
}

ensure_camera_blobs() {
  [ "${AUTO_FETCH_CAMERA_BLOBS:-1}" = 1 ] || return 0
  [ -z "$PRIVATE_CAMERA_REGS_DIR" ] || return 0
  [ -z "$CAMERA_BLOBS_DIR" ] || return 0

  local cb_dir="$WORK/firmware/camera-blobs"
  mkdir -p "$cb_dir"
  local base_doha="https://raw.githubusercontent.com/aldair402/android_vendor_motorola_amogus_doha/7b6d8adfee61b37bea3f08715d89936dd74d6849/proprietary/vendor/lib"
  local base_amogus="https://raw.githubusercontent.com/aldair402/android_vendor_motorola_amogus/85187ccfe24f696f8ccfc68f2f03529fc0caa98f/proprietary/vendor/lib"
  local fetched=0
  if [ ! -s "$cb_dir/libmmcamera_mot_s5kgm1sp_doha.so" ]; then
    curl -fsSL -o "$cb_dir/libmmcamera_mot_s5kgm1sp_doha.so.part" "$base_doha/libmmcamera_mot_s5kgm1sp_doha.so" \
      || die "failed to fetch libmmcamera_mot_s5kgm1sp_doha.so"
    mv -f "$cb_dir/libmmcamera_mot_s5kgm1sp_doha.so.part" "$cb_dir/libmmcamera_mot_s5kgm1sp_doha.so"
    fetched=$((fetched + 1))
  fi
  if [ ! -s "$cb_dir/libmmcamera_mot_s5k2x5sp.so" ]; then
    curl -fsSL -o "$cb_dir/libmmcamera_mot_s5k2x5sp.so.part" "$base_amogus/libmmcamera_mot_s5k2x5sp.so" \
      || die "failed to fetch libmmcamera_mot_s5k2x5sp.so"
    mv -f "$cb_dir/libmmcamera_mot_s5k2x5sp.so.part" "$cb_dir/libmmcamera_mot_s5k2x5sp.so"
    fetched=$((fetched + 1))
  fi
  CAMERA_BLOBS_DIR="$cb_dir"
  if [ "$fetched" -gt 0 ]; then
    echo "ok: fetched $fetched camera sensor blob(s) into $cb_dir (local-only, never committed)"
  else
    echo "ok: reusing cached camera sensor blobs in $cb_dir"
  fi
}

_kernel_input_stamp() {
  {
    printf 'LINUX_TAG=%s\n' "$LINUX_TAG"
    sha256sum "$DOHA_MAINLINE_DIR"/mainline/patches/*.patch 2>/dev/null || true
    sha256sum "$DOHA_MAINLINE_DIR"/mainline/build.sh "$DOHA_MAINLINE_DIR"/mainline/config* 2>/dev/null || true
    find "$DOHA_MAINLINE_DIR/mainline/camera" -maxdepth 2 -type f 2>/dev/null | sort | xargs -r sha256sum 2>/dev/null || true
    if [ -n "${PRIVATE_CAMERA_REGS_DIR:-}" ] && [ -d "$PRIVATE_CAMERA_REGS_DIR" ]; then
      find "$PRIVATE_CAMERA_REGS_DIR" -maxdepth 1 -type f 2>/dev/null | sort | xargs -r sha256sum 2>/dev/null || true
    elif [ -n "${CAMERA_BLOBS_DIR:-}" ] && [ -d "$CAMERA_BLOBS_DIR" ]; then
      find "$CAMERA_BLOBS_DIR" -maxdepth 1 -type f 2>/dev/null | sort | xargs -r sha256sum 2>/dev/null || true
    fi
  } | sha256sum | awk '{print $1}'
}

_stage_input_stamp() {
  {
    printf 'SELINUX=%s\nSELINUX_NO_RETURN=%s\nCMDLINE_EXTRA=%s\nWITH_GAPPS=%s\nDEBLOAT=%s\nDOHA_IMS_PLMN=%s\n'       "$SELINUX" "${SELINUX_NO_RETURN:-0}" "$CMDLINE_EXTRA" "$WITH_GAPPS" "$DEBLOAT" "$DOHA_IMS_PLMN"
    [ -n "${ADB_KEY:-}" ] && [ -f "$ADB_KEY" ] && sha256sum "$ADB_KEY" || printf 'ADB_KEY=none\n'
    sha256sum "$DOHA_MAINLINE_DIR/mainline/android/build.sh"       "$DOHA_MAINLINE_DIR/mainline/userspace/pins.txt"       "$DOHA_MAINLINE_DIR/mainline/cmdline-doha.txt" 2>/dev/null || true
    find "$DOHA_MAINLINE_DIR/mainline/android/device"          "$DOHA_MAINLINE_DIR/mainline/android/patches"          "$DOHA_MAINLINE_DIR/mainline/android/mesa" -type f 2>/dev/null | sort | xargs -r sha256sum 2>/dev/null || true
    [ -f "$KOUT/doha-camera-modules/kernel-build-id" ] && cat "$KOUT/doha-camera-modules/kernel-build-id" || printf 'kbid=none\n'
    [ -f "$MESA_OUT/lib64/MESA_VERSION" ] && cat "$MESA_OUT/lib64/MESA_VERSION" || printf 'mesa=none\n'
    printf 'FW_STAGE=%s MODEM_IMG=%s BT_IMG=%s\n' "${FW_STAGE:-}" "${MODEM_IMG:-}" "${BT_IMG:-}"
    [ -n "${MODEM_IMG:-}" ] && [ -f "$MODEM_IMG" ] && stat -c '%s %Y' "$MODEM_IMG" || true
    [ -n "${BT_IMG:-}" ] && [ -f "$BT_IMG" ] && stat -c '%s %Y' "$BT_IMG" || true
  } | sha256sum | awk '{print $1}'
}

do_kernel() {
  [ -d "$SRC/prebuilts/clang" ] || die "crDroid tree not synced at $SRC (run: $0 sync-rom)"
  ensure_doha_mainline
  ensure_camera_blobs
  local kstamp
  kstamp=$(_kernel_input_stamp)
  if [ "${FORCE_KERNEL:-0}" != 1 ]      && [ "$(cat "$KOUT/.doha-kernel-done.sha256" 2>/dev/null || true)" = "$kstamp" ]      && [ -s "$KOUT/arch/arm64/boot/Image.gz" ]      && [ -s "$KOUT/arch/arm64/boot/dts/qcom/sm6125-motorola-doha.dtb" ]      && [ -s "$KOUT/vmlinux" ]      && [ -s "$KOUT/doha-camera-modules/kernel-build-id" ] \
     && [ -s "$KOUT/doha-fingerprint-modules/kernel-build-id" ] \
     && [ -s "$KOUT/doha-firmware-modules/kernel-build-id" ]; then
    echo "ok: kernel already up-to-date (stamp ${kstamp:0:12}) — skipping config & kbuild"
    return 0
  fi
  local patches_sha
  patches_sha=$(sha256sum "$DOHA_MAINLINE_DIR"/mainline/patches/*.patch | sha256sum | awk '{print $1}')
  if [ ! -d "$KSRC/.git" ]; then
    git clone --depth 1 --branch "$LINUX_TAG" "$LINUX_REPO" "$KSRC"
    git -C "$KSRC" config user.name "doha-mainline"
    git -C "$KSRC" config user.email "doha-mainline@localhost"
    git -C "$KSRC" tag -f doha-base HEAD
    git -C "$KSRC" am "$DOHA_MAINLINE_DIR"/mainline/patches/*.patch
    printf '%s\n' "$patches_sha" > "$KSRC/.doha-patches-sha256"
  elif [ "$(cat "$KSRC/.doha-patches-sha256" 2>/dev/null || true)" != "$patches_sha" ]; then
    echo "kernel: patch series updated — re-applying mainline/patches/*.patch onto base..."
    local base_ref
    base_ref=$(git -C "$KSRC" rev-parse --verify -q doha-base || git -C "$KSRC" rev-list --max-parents=0 HEAD | tail -n 1)
    git -C "$KSRC" am --abort 2>/dev/null || true
    git -C "$KSRC" reset --hard -q "$base_ref"
    git -C "$KSRC" clean -fdq -e .doha-patches-sha256
    git -C "$KSRC" tag -f doha-base "$base_ref"
    git -C "$KSRC" am "$DOHA_MAINLINE_DIR"/mainline/patches/*.patch
    printf '%s\n' "$patches_sha" > "$KSRC/.doha-patches-sha256"
  fi
  resolve_kernel_toolchain

  local tc_env=(
    ANDROID=1 AOSP="$SRC" KSRC="$KSRC" KOUT="$KOUT" LOGDIR="$LOGDIR"
    CLANG="$CLANG" RUSTC="$RUSTC" BINDGEN="$BINDGEN"
  )
  [ -n "${LIBCLANG_PATH:-}" ] && tc_env+=(LIBCLANG_PATH="$LIBCLANG_PATH")
  [ -n "${PRIVATE_CAMERA_REGS_DIR:-}" ] && tc_env+=(PRIVATE_CAMERA_REGS_DIR="$PRIVATE_CAMERA_REGS_DIR")
  [ -n "${CAMERA_BLOBS_DIR:-}" ] && tc_env+=(CAMERA_BLOBS_DIR="$CAMERA_BLOBS_DIR")

  env "${tc_env[@]}" "$DOHA_MAINLINE_DIR/mainline/build.sh" config
  env "${tc_env[@]}" "$DOHA_MAINLINE_DIR/mainline/build.sh" kernel
  [ -d "$KOUT/rust" ] && touch "$KOUT/rust/.bindgen-0.72.1"
  printf '%s\n' "$kstamp" > "$KOUT/.doha-kernel-done.sha256"
}

ensure_android_ndk_r29() {
  if [ -n "${NDK:-}" ] && [ -x "$NDK/toolchains/llvm/prebuilt/linux-x86_64/bin/aarch64-linux-android35-clang" ]; then
    return 0
  fi
  if [ -x "$HOME/android/ndk/android-ndk-r29/toolchains/llvm/prebuilt/linux-x86_64/bin/aarch64-linux-android35-clang" ]; then
    NDK="$HOME/android/ndk/android-ndk-r29"
    return 0
  fi
  NDK="${NDK:-$WORK/ndk/android-ndk-r29}"
  if [ -x "$NDK/toolchains/llvm/prebuilt/linux-x86_64/bin/aarch64-linux-android35-clang" ]; then
    return 0
  fi
  local ndk_parent zip_path
  ndk_parent=$(dirname "$NDK")
  mkdir -p "$ndk_parent"
  zip_path="$ndk_parent/android-ndk-r29-linux.zip"
  echo "mesa: downloading android-ndk-r29-linux.zip into $ndk_parent..."
  curl -fsSL -o "$zip_path.part" "https://dl.google.com/android/repository/android-ndk-r29-linux.zip"
  mv -f "$zip_path.part" "$zip_path"
  unzip -q -o "$zip_path" -d "$ndk_parent"
  rm -f "$zip_path"
  [ -x "$NDK/toolchains/llvm/prebuilt/linux-x86_64/bin/aarch64-linux-android35-clang" ] || \
    die "android-ndk-r29 extracted to $ndk_parent but clang API 35 not found at $NDK"
  echo "ok: android-ndk-r29 ready at $NDK"
}

do_mesa() {
  ensure_doha_mainline
  if [ -f "$MESA_OUT/lib64/.complete" ]; then
    echo "ok: reusing completed Mesa build in $MESA_OUT"
    return 0
  fi
  ensure_android_ndk_r29
  command -v docker >/dev/null 2>&1 || die "docker not installed (required by build-mesa.sh; run: sudo apt-get install -y docker.io && sudo usermod -aG docker \$USER)"
  DOHA_MESA_ALLOW_UNPINNED=1 DOHA_MESA_OUT_ROOTS="$WORK:$HOME/android:$HOME/doha/mainline" \
    TREE="$SRC" MESA_OUT="$MESA_OUT" LOGDIR="$LOGDIR" NDK="$NDK" \
    "$DOHA_MAINLINE_DIR/mainline/android/mesa/build-mesa.sh"
}

do_stage() {
  normalize_name
  check_selinux_return_guard
  ensure_firmware_inputs
  check_firmware_inputs
  ensure_linux_firmware
  ensure_doha_mainline
  [ -d "$SRC/.repo" ] || die "no crDroid source tree at $SRC (run: $0 sync-rom)"

  local sstamp
  sstamp=$(_stage_input_stamp)
  if [ "${FORCE_STAGE:-0}" != 1 ]      && [ "$(cat "$WORK/.doha-stage-done.sha256" 2>/dev/null || true)" = "$sstamp" ]      && [ -f "$SRC/device/motorola/$DEVICE/device.mk" ]      && [ -s "$SRC/device/motorola/$DEVICE-kernel/Image.gz-dtb" ]      && [ -s "$SRC/device/motorola/$DEVICE-mesa/lib64/MESA_VERSION" ]      && [ -d "$SRC/vendor/open/qcom-daemons" ]; then
    echo "ok: staging already up-to-date (stamp ${sstamp:0:12}) — skipping do_stage (preserving Soong mtimes)"
    return 0
  fi

  # Delegate staging to doha-mainline's own build.sh sync, pointed at our crDroid $SRC
  PATH="$PATH:/usr/sbin:/sbin" DOHA_NO_DOCKER=1 TREE="$SRC" BASE="$SRC" KOUT="$KOUT" MESA_OUT="$MESA_OUT" \
    USERSPACE_SRC="$USERSPACE_SRC" REGDB_CACHE="$REGDB_CACHE" \
    OUTDIR="$OUTDIR" LOGDIR="$LOGDIR" NAME="$NAME" \
    SELINUX="$SELINUX" SELINUX_NO_RETURN="${SELINUX_NO_RETURN:-0}" \
    CMDLINE_EXTRA="$CMDLINE_EXTRA" \
    MODEM_IMG="${MODEM_IMG:-}" BT_IMG="${BT_IMG:-}" FW_STAGE="${FW_STAGE:-}" \
    LINUX_FIRMWARE="$LINUX_FIRMWARE" \
    ADB_KEY="${ADB_KEY:-}" \
    "$DOHA_MAINLINE_DIR/mainline/android/build.sh" sync

  local dev_mk="$SRC/device/motorola/$DEVICE/device.mk"
  # Optional NikGapps Core baking (same extractor as 4.14 build.sh)
  if [ "$WITH_GAPPS" = 1 ]; then
    if [ ! -f "$SRC/vendor/nikgapps/nikgapps.mk" ]; then
      python3 "$HERE/tools/studio.py" --extract-nikgapps "$SRC/vendor/nikgapps"
    fi
    if [ -f "$SRC/vendor/nikgapps/nikgapps.mk" ] && ! grep -q "vendor/nikgapps/nikgapps.mk" "$dev_mk"; then
      printf '\nPRODUCT_SOONG_NAMESPACES += vendor/nikgapps\n$(call inherit-product, vendor/nikgapps/nikgapps.mk)\n' >> "$dev_mk"
      echo "ok: wired NikGapps Core into $DEVICE/device.mk"
    fi
  fi

  if [ "$DEBLOAT" = 1 ] && ! grep -q "DEBLOAT_BUILD" "$dev_mk"; then
    printf '\nDEBLOAT_BUILD := 1\n' >> "$dev_mk"
  fi
  printf '%s\n' "$sstamp" > "$WORK/.doha-stage-done.sha256"
  echo "ok: staged crDroid 13.2 + mainline tree at $SRC"
}

log_source_revisions() {
  if [ -d "$HERE/.git" ]; then
    local rb rsha rsub
    rb=$(git -C "$HERE" rev-parse --abbrev-ref HEAD 2>/dev/null || echo "HEAD")
    rsha=$(git -C "$HERE" rev-parse --short HEAD 2>/dev/null || true)
    rsub=$(git -C "$HERE" log -1 --format=%s 2>/dev/null || true)
    [ -n "$rsha" ] && echo "[COMMIT] amogus_doha_custom_rom ($rb @ $rsha) — $rsub"
  fi
  if [ -d "$DOHA_MAINLINE_DIR/.git" ]; then
    local dsha dsub
    dsha=$(git -C "$DOHA_MAINLINE_DIR" rev-parse --short HEAD 2>/dev/null || true)
    dsub=$(git -C "$DOHA_MAINLINE_DIR" log -1 --format=%s 2>/dev/null || true)
    [ -n "$dsha" ] && echo "[COMMIT] doha-mainline ($DOHA_MAINLINE_BRANCH @ $dsha) — $dsub"
  fi
  if [ -d "$SRC/.repo/manifests/.git" ]; then
    local mb msha msub
    mb=$(git -C "$SRC/.repo/manifests" rev-parse --abbrev-ref HEAD 2>/dev/null || echo "default")
    msha=$(git -C "$SRC/.repo/manifests" rev-parse --short HEAD 2>/dev/null || true)
    msub=$(git -C "$SRC/.repo/manifests" log -1 --format=%s 2>/dev/null || true)
    [ -n "$msha" ] && echo "[MANIFEST] repo-manifests ($mb @ $msha) — $msub"
  fi
}

do_build() {
  normalize_name
  check_selinux_return_guard
  ensure_doha_mainline
  log_source_revisions
  [ -d "$SRC/device/motorola/$DEVICE" ] || die "mainline device tree not staged in $SRC (run: $0 stage)"
  apply_crdroid_userspace_patches

  mkdir -p "$OUTDIR" "$LOGDIR"
  local partial="$OUTDIR/.$NAME.partial"
  [ ! -e "$OUTDIR/$NAME" ] || die "$OUTDIR/$NAME already exists; set another NAME"
  rm -rf "$partial" && mkdir -p "$partial"
  trap '[ -z "${partial:-}" ] || rm -rf "$partial"' EXIT

  (
    cd "$SRC"
    export ALLOW_MISSING_DEPENDENCIES=true
    export DOHA_IMS_PLMN="$DOHA_IMS_PLMN"
    if [ -n "${ADB_KEY:-}" ]; then
      export BUILD_NUMBER="adbkey.$(date +%Y%m%d%H%M%S)"
    fi
    # Release-safe build speedups & RAM-aware Soong/R8 guards carried forward from erofs
    export SKIP_ABI_CHECKS=${SKIP_ABI_CHECKS:-true}
    export USE_THINLTO_CACHE=${USE_THINLTO_CACHE:-true}
    if command -v ccache >/dev/null 2>&1; then
      export USE_CCACHE=1 CCACHE_EXEC
      CCACHE_EXEC=$(command -v ccache)
      ccache --set-config=max_size="${CCACHE_SIZE:-80G}" >/dev/null 2>&1 || true
      ccache --set-config=compression=true >/dev/null 2>&1 || true
      ccache --set-config=compression_level=1 >/dev/null 2>&1 || true
      ccache --set-config=compiler_check=content >/dev/null 2>&1 || true
      ccache --set-config=inode_cache=true >/dev/null 2>&1 || true
      ccache --set-config=base_dir=/ >/dev/null 2>&1 || true
      ccache --set-config=hash_dir=false >/dev/null 2>&1 || true
      ccache --set-config=sloppiness=time_macros,include_file_mtime,include_file_ctime,pch_defines,file_macro,locale,random_seed >/dev/null 2>&1 || true
    fi
    _host_ram_gb=$(awk '/MemTotal:/{printf "%d", $2/1048576}' /proc/meminfo 2>/dev/null || echo 64)
    if [ "$_host_ram_gb" -le 56 ]; then
      export GOMEMLIMIT="${GOMEMLIMIT:-28GiB}"
      export NINJA_HIGHMEM_NUM_JOBS="${NINJA_HIGHMEM_NUM_JOBS:-2}"
    elif [ "$_host_ram_gb" -le 96 ]; then
      export GOMEMLIMIT="${GOMEMLIMIT:-46GiB}"
      export NINJA_HIGHMEM_NUM_JOBS="${NINJA_HIGHMEM_NUM_JOBS:-3}"
    fi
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
        pat = re.compile(rf'({rule_name}\s*=\s*pctx\.AndroidStaticRule\(\s*"{rule_name}"\s*,\s*blueprint\.RuleParams\{{)(.*?)(\}}\s*,)', re.S)
        def _add_pool(m):
            body = m.group(2)
            if "Pool:" in body:
                return m.group(0)
            changed[0] += 1
            return m.group(1) + body.rstrip() + f"\n\t\t\tPool:        {pool_sym},\n\t\t" + m.group(3)
        txt = pat.sub(_add_pool, txt, count=1)
    if changed[0]:
        p.write_text(txt)
        print(f"build-mainline: patched {changed[0]} local R8 rule(s) in build/soong/java/dex.go to use {pool_sym}")
PYEOF
    fi
    # Optional build-time bootanimation footer stamp carried forward from erofs
    if [ "${STAMP_BOOTANIM:-1}" = 1 ] && [ -f "$HERE/tools/stamp_bootanim.py" ]; then
      if python3 -c "import PIL" 2>/dev/null; then
        python3 "$HERE/tools/stamp_bootanim.py" "$SRC" "${BOOTANIM_LINE1:-Maintained by Ishwar Chandra}" "${BOOTANIM_LINE2:-github.com/ishwar-chandra}" "${BOOTANIM_CANVAS_W:-1080}" "${BOOTANIM_CANVAS_H:-2280}" "${BOOTANIM_LOGO_SCALE:-0.80}" "${BOOTANIM_FONT:-$HERE/assets/fonts/PlaywriteID.ttf}" || echo "build-mainline: bootanimation stamp skipped (non-fatal)"
      fi
    fi
    product="out/target/product/$DEVICE"
    _stage_stamp=$(cat "$WORK/.doha-stage-done.sha256" 2>/dev/null || true)
    _soong_stamp=$(cat "$product/.doha-soong-done.sha256" 2>/dev/null || true)
    _existing_tf=$(ls -t "$product"/obj/PACKAGING/target_files_intermediates/*"$DEVICE"-target_files*.zip 2>/dev/null | head -1 || true)
    _dev_newer=""
    if [ -s "$product/boot.img" ] && [ -d "device/motorola/$DEVICE" ]; then
      _dev_newer=$(find "device/motorola/$DEVICE" -type f -newer "$product/boot.img" -print -quit 2>/dev/null || true)
    fi
    if [ "${FORCE_SOONG:-0}" != 1 ] && [ "${SKIP_SYNC:-0}" = 1 ]        && [ -n "$_stage_stamp" ] && [ "$_stage_stamp" = "$_soong_stamp" ]        && [ -s "$product/boot.img" ] && [ -s "$product/system/build.prop" ]        && [ -n "$_existing_tf" ] && [ -s "$_existing_tf" ] && [ -z "$_dev_newer" ]; then
      echo "ok: Soong outputs already up-to-date (stamp ${_soong_stamp:0:12}) — skipping m bootimage target-files-package"
    else
      set +eu
      # shellcheck disable=SC1091
      source build/envsetup.sh
      breakfast "$DEVICE" userdebug || exit 1
      m -j"$JOBS" bootimage target-files-package || exit 1
      set -eu
      [ -n "$_stage_stamp" ] && printf '%s\n' "$_stage_stamp" > "$product/.doha-soong-done.sha256"
    fi

    # Run doha-mainline's built-in product verification checks
    export DOHA_SELINUX="$SELINUX" DOHA_NO_RETURN="${SELINUX_NO_RETURN:-0}" DOHA_NIKGAPPS="${WITH_GAPPS:-0}"
    # shellcheck disable=SC1091
    source "$DOHA_MAINLINE_DIR/mainline/android/container-build.sh" --source-only
    missing=0
    doha_check_product
    [ "$missing" = 0 ] || exit 1

    tf=$(ls -t "$product"/obj/PACKAGING/target_files_intermediates/*"$DEVICE"-target_files*.zip | head -1)
    [ -f "$tf" ] || die "target-files zip not found in $product"
    echo "target files: $tf"

    # Verify summed logical EROFS images fit inside the 3.854 GiB retrofit super partition
    tf_dir="${tf%.zip}"
    total_dyn=0
    for part in system system_ext product vendor; do
      img_p=""
      if [ -f "$product/$part.img" ]; then
        img_p="$product/$part.img"
      elif [ -f "$tf_dir/IMAGES/$part.img" ]; then
        img_p="$tf_dir/IMAGES/$part.img"
      fi
      if [ -n "$img_p" ]; then
        psz=$(stat -c %s "$img_p")
        total_dyn=$((total_dyn + psz))
      fi
    done
    echo "dynamic partitions total: $((total_dyn / 1048576)) MiB / $((SUPER_DYNAMIC_LIMIT_BYTES / 1048576)) MiB"
    [ "$total_dyn" -le "$SUPER_DYNAMIC_LIMIT_BYTES" ] || \
      die "dynamic partitions ($total_dyn bytes) exceed super limit ($SUPER_DYNAMIC_LIMIT_BYTES bytes); try DEBLOAT=1 or WITH_GAPPS=0"

    rm -rf /tmp/doha-mainline-super && mkdir -p /tmp/doha-mainline-super
    PATH="$PWD/out/host/linux-x86/bin:$PATH" \
      python3 build/make/tools/releasetools/build_super_image.py "$tf" /tmp/doha-mainline-super

    cp "$product/boot.img" "$partial/"
    cp /tmp/doha-mainline-super/*.img "$partial/"
    cp "$product/system/build.prop" "$partial/system-build.prop"
    rm -rf /tmp/doha-mainline-super
  )

  # Optional: type-check Android binder layer of radio-hal-open against the built out/
  local tc="$SRC/vendor/open/qcom-daemons/daemons/radio-hal/gen/typecheck-android.sh"
  if [ -x "$tc" ]; then
    echo "running radio-hal-open Android binder typecheck..."
    AOSP="$SRC" "$tc" /tmp/radio-hal-typecheck || echo "warn: radio-hal typecheck exited non-zero"
  fi

  (cd "$partial" && sha256sum ./*.img > SHA256SUMS)
  mv "$partial" "$OUTDIR/$NAME"
  partial=""
  echo "ok: crDroid 13.2 mainline images ready in $OUTDIR/$NAME"
  ls -lh "$OUTDIR/$NAME"
}

do_selftest() {
  local pass=0 fail=0
  assert_ok() { if "$@"; then pass=$((pass+1)); else echo "FAIL: $*" >&2; fail=$((fail+1)); fi; }
  assert_fail() { if ! "$@" 2>/dev/null; then pass=$((pass+1)); else echo "FAIL (expected error): $*" >&2; fail=$((fail+1)); fi; }

  # 1. Verify no 4.14 kernel/device/QTI-blob patches are in MAINLINE_SAFE_CRDROID_PATCHES
  local bad=0 p
  for p in "${MAINLINE_SAFE_CRDROID_PATCHES[@]}"; do
    case "$p" in
      kernel/*|device/motorola/*|vendor/motorola/*|device/qcom/*|vendor/qcom/*|hardware/motorola|frameworks/av|frameworks/native|packages/modules/Connectivity|system/zygote) bad=1 ;;
    esac
  done
  assert_ok test "$bad" -eq 0

  # 2. Verify SELINUX name normalization
  assert_ok bash -c "SELINUX=enforcing NAME=test1; source /dev/stdin; normalize_name; [ \"\$NAME\" = test1-enforcing ]" < <(declare -f normalize_name die)
  assert_ok bash -c "SELINUX=permissive NAME=test1; source /dev/stdin; normalize_name; [ \"\$NAME\" = test1-permissive ]" < <(declare -f normalize_name die)
  assert_fail bash -c "SELINUX=bogus NAME=test1; source /dev/stdin; normalize_name" < <(declare -f normalize_name die)

  # 3. Verify SELINUX return guard blocks enforcing without ADB_KEY / SELINUX_NO_RETURN
  assert_fail env -u ADB_KEY SELINUX=enforcing SELINUX_NO_RETURN=0 bash -c 'source /dev/stdin; check_selinux_return_guard' < <(declare -f check_selinux_return_guard die)
  assert_ok env -u ADB_KEY SELINUX=enforcing SELINUX_NO_RETURN=1 bash -c 'source /dev/stdin; check_selinux_return_guard' < <(declare -f check_selinux_return_guard die)
  assert_ok env ADB_KEY=/tmp/k SELINUX=enforcing SELINUX_NO_RETURN=0 CMDLINE_EXTRA="msm.separate_gpu_kms=1 androidboot.doha.timeout=300" bash -c 'source /dev/stdin; check_selinux_return_guard' < <(declare -f check_selinux_return_guard die)

  # 4. Verify firmware input guard fails when neither FW_STAGE nor MODEM_IMG+BT_IMG is set
  assert_fail env -u FW_STAGE -u MODEM_IMG -u BT_IMG bash -c 'source /dev/stdin; check_firmware_inputs' < <(declare -f check_firmware_inputs die)
  local td
  td=$(mktemp -d)
  assert_ok env FW_STAGE="$td" bash -c 'source /dev/stdin; check_firmware_inputs' < <(declare -f check_firmware_inputs die)
  rm -rf "$td"

  # 5. Verify build-mainline.sh passes syntax check
  assert_ok bash -n "$HERE/build-mainline.sh"

  # 6. Verify default.xml does not sync 4.14 snippets/doha.xml on mainline
  assert_fail grep -q '<include name="snippets/doha.xml"' "$HERE/default.xml"

  # 7. Verify cleanup_legacy_414_tree removes obsolete 4.14 dirs without touching amogus_doha_mainline
  local ctd
  ctd=$(mktemp -d)
  mkdir -p "$ctd/kernel/motorola/msm-4.14" "$ctd/device/motorola/amogus_doha" "$ctd/device/motorola/amogus_doha_mainline" "$ctd/vendor/motorola/amogus_doha/proprietary/vendor/firmware"
  assert_ok env SRC="$ctd" bash -c 'source /dev/stdin; cleanup_legacy_414_tree >/dev/null; [ ! -e "$SRC/kernel/motorola/msm-4.14" ] && [ ! -e "$SRC/device/motorola/amogus_doha" ] && [ -d "$SRC/device/motorola/amogus_doha_mainline" ] && [ -d "$SRC/vendor/motorola/amogus_doha/proprietary/vendor/firmware" ]' < <(declare -f cleanup_legacy_414_tree)
  rm -rf "$ctd"

  echo "build-mainline.sh selftest: $pass passed, $fail failed"
  [ "$fail" -eq 0 ]
}

case "${1:-all}" in
  sync-rom) do_sync_rom ;;
  kernel)   do_kernel ;;
  mesa)     do_mesa ;;
  stage)    do_stage ;;
  build)    do_build ;;
  quick)    do_kernel; do_mesa; do_stage; do_build ;;
  all)      do_sync_rom; do_kernel; do_mesa; do_stage; do_build ;;
  selftest) do_selftest ;;
  *) echo "usage: $0 [sync-rom|kernel|mesa|stage|build|quick|all|selftest]" >&2; exit 2 ;;
esac
