#!/usr/bin/env bash
# Unified on-device ADB & Fastboot toolkit for Motorola Moto G8 Plus (doha).
#
# Usage:
#   tools/device.sh <command> [args...]
#
# Commands:
#   flash       [DIR] [--list|--set N|--dry-run|--yes]   Flash ROM zip + images
#   check       [--verbose]                               Post-flash health check
#   perf                                                  Runtime tuning audit
#   multitask   [--repeat N]                              App residency benchmark
#   gms-trim    [status|apply|revert ...]                 Trim GMS components
#   integrity   [status|install <keybox.xml>]             TrickyStore keybox tool
#   trace       <pkg> [secs] [--no-launch]                Capture app failure trace
#   dexopt                                                Run speed-profile dexopt
set -euo pipefail

TOOLS_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
ROOT_DIR=$(cd "$TOOLS_DIR/.." && pwd)

# --- Shared helpers (DRY) ---
# Shared Bash library for build.sh and tools/*.sh (sourced, not executed directly).
# Single source of truth for kit defaults, ANSI colors, check reporting,
# ADB helpers, and gcloud helpers.

# Kit tuning defaults (shared by build.sh and tools/perf-audit.sh so they never drift).
DEFAULT_SKIN_THROTTLE_C=45
DEFAULT_READAHEAD_KB=128
DEFAULT_ZRAM_MB=2560

die() {
  printf '%s: %s
' "${SCRIPT_NAME:-$(basename "$0" .sh)}" "$*" >&2
  exit 1
}

init_colors() {
  if [ -t 1 ] && [ "${TERM:-dumb}" != dumb ] && [ -z "${NO_COLOR:-}" ]; then
    G=$'\033[32m'; Y=$'\033[33m'; R=$'\033[31m'; D=$'\033[2m'; B=$'\033[1m'; N=$'\033[0m'
  else
    G= Y= R= D= B= N=
  fi
}

# Check-suite reporting helpers (used by device-check.sh and perf-audit.sh).
init_check_counters() {
  PASS=0; WARN=0; FAIL=0; SKIP=0
  fails=()
  init_colors
}

pass()  { PASS=$((PASS+1)); printf '  %sPASS%s %s
' "$G" "$N" "$*"; }
warn()  { WARN=$((WARN+1)); printf '  %sWARN%s %s
' "$Y" "$N" "$*"; }
fail()  { FAIL=$((FAIL+1)); fails+=("$*"); printf '  %sFAIL%s %s
' "$R" "$N" "$*"; }
skip()  { SKIP=$((SKIP+1)); printf '  %sSKIP%s %s
' "$D" "$N" "$*"; }
info()  { printf '  %sinfo%s %s
' "$D" "$N" "$*"; }
head2() { printf '
%s%s%s
' "$B" "$1" "$N"; }

# ADB helpers.
adb_sh()   { "${ADB:-adb}" shell "$@" 2>/dev/null | tr -d '\r'; }
adb_prop() { adb_sh getprop "$1"; }

need_adb_device() {
  local adb_bin="${ADB:-adb}"
  command -v "$adb_bin" >/dev/null || die "$adb_bin not found"
  local state
  state=$("$adb_bin" devices | awk 'NR>1 && $2!=""{print $2; exit}')
  if [ "$state" != device ]; then
    printf '%s: no device in '''device''' state (adb sees: %s)
'       "${SCRIPT_NAME:-$(basename "$0" .sh)}" "${state:-nothing}" >&2
    exit 1
  fi
}

# GCP helpers (require PROJECT, ZONE, NAME in caller's environment).
gcloud_() { gcloud "$@" --project "$PROJECT" --zone "$ZONE"; }

instance_status() {
  gcloud compute instances describe "$NAME" --project "$PROJECT" --zone "$ZONE"     --format='value(status)' 2>/dev/null || echo MISSING
}

# Resolve build VARIANT from RELEASE / TEST / OTA_CHANNEL / DEV_BUILD / ADB_KEY.
# - RELEASE=1 forces VARIANT=user and rejects DEV_BUILD=1 or ADB_KEY.
# - TEST=1 (or OTA_CHANNEL=test, DEV_BUILD=1, ADB_KEY set) defaults to userdebug.
# - Otherwise (standard/debloat release), defaults to user unless VARIANT is set.
resolve_build_variant() {
  RELEASE=${RELEASE:-0}
  TEST=${TEST:-0}
  case $RELEASE in 0|1) ;; *) die "RELEASE must be 0 or 1" ;; esac
  case $TEST in 0|1) ;; *) die "TEST must be 0 or 1" ;; esac
  if [ "$RELEASE" = 1 ] && [ "$TEST" = 1 ]; then
    die "RELEASE=1 and TEST=1 are mutually exclusive"
  fi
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

cmd_flash() (
  SCRIPT_NAME="device.sh flash"
# Flash a doha build from an artifacts directory (default: ./gcp-out).
#
# A "set" is what build.sh copied out of one build: a zip, boot/dtbo/vbmeta
# images and a .sha256sum naming them. Sets are discovered through that
# .sha256sum, so both layouts work — build.sh's current <zipname>-boot.img and
# the older plain boot.img. Only sets whose files are all present are
# selectable; every other variant (release, userdebug, GApps) is listed but
# disabled, because no artifact for it exists in this directory.
#
# Usage:
#   tools/flash.sh [ARTIFACT_DIR] [--list] [--set N] [--dry-run] [--yes]
#                  [--sideload-only] [--no-color]
#
#   --list           print the detected sets, then exit
#   --set N          pick entry N without prompting
#   --dry-run        print the fastboot/adb commands instead of running them
#   --yes            skip the confirmation prompt
#   --sideload-only  skip the images; wait for recovery and sideload only
#   --current-slot   flash boot/dtbo/vbmeta into the active slot only (default:
#                    both slots, because the sideload installs into the *other*
#                    one — a hand-flashed active slot is how a phone ends up
#                    booting a mismatched pair and hanging at the animation)
#   --no-color       plain text (also honours NO_COLOR=1)
#
# Waits are tunable: WAIT_FB (60s for the fastboot screen), WAIT_ADB (180s for
# adb to appear after the reboot to recovery), WAIT_SIDELOAD (300s for the
# phone to enter sideload mode once you pick Apply from ADB).
#
# The build variant (user vs userdebug) is NOT recorded in these artifacts:
# crDroid sets PRODUCT_NOT_DEBUGGABLE_IN_USERDEBUG, so both report
# user/release-keys. Keep one directory per variant (gcp-out-user,
# gcp-out-userdebug) if you build both. Only the -adbkey suffix is
# distinguishable: a test build whose adb trusts the builder's key.
set -euo pipefail

DIR=${ARTIFACTS_DIR:-}
LIST=0 SET="" VARIANT_WANT="" DRY=0 YES=0 SIDELOAD_ONLY=0 SLOT_ALL=1 COLOR=auto
WAIT_FB=${WAIT_FB:-60} WAIT_ADB=${WAIT_ADB:-180} WAIT_SIDELOAD=${WAIT_SIDELOAD:-300}
while [ $# -gt 0 ]; do
  case $1 in
    --list) LIST=1 ;;
    --set) SET=${2:?--set needs a number}; shift ;;
    --variant) VARIANT_WANT=${2:?--variant needs a value}; shift ;;
    --dry-run) DRY=1 ;;
    --yes) YES=1 ;;
    --sideload-only) SIDELOAD_ONLY=1 ;;
    --current-slot) SLOT_ALL=0 ;;
    --no-color) COLOR=never ;;
    -h|--help) sed -n '2,29p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    -*) echo "unknown argument: $1" >&2; exit 2 ;;
    *) DIR=$1 ;;   # a bare argument is the artifacts directory
  esac
  shift
done

# ---- colour + layout -------------------------------------------------------
# Status goes to stderr (so --list stays pipeable); the menu follows the same
# rule. Colour only when that stream is a terminal, so logs and pipes stay
# clean. Width is re-read on every render, so resizing the window is fine.
if [ "$COLOR" = never ] || [ -n "${NO_COLOR:-}" ] || [ "${TERM:-dumb}" = dumb ] || [ ! -t 2 ]; then
  B= DIM= R= G= Y= C= M= INV=
else
  B=$'\033[1m' DIM=$'\033[2m' R=$'\033[0m' G=$'\033[32m' Y=$'\033[33m'
  C=$'\033[36m' M=$'\033[35m' INV=$'\033[7m'
fi
trap 'printf "%s" "${R:-}" >&2' EXIT

W=80
width() {
  local c=${COLUMNS:-0}
  [ "$c" -gt 0 ] 2>/dev/null || c=$(tput cols 2>/dev/null) || c=80
  case $c in ''|*[!0-9]*) c=80 ;; esac
  [ "$c" -lt 56 ] && c=56
  [ "$c" -gt 120 ] && c=120
  W=$((c > 4 ? c - 2 : 56))
  echo "$W"
}

fit() {  # fit "string" width -> truncated with an ellipsis
  local s=$1 n=$2
  if [ "${#s}" -le "$n" ]; then printf '%s' "$s"; else printf '%s…' "${s:0:$((n - 1))}"; fi
}

rule() { width >/dev/null; printf '%s%s%s\n' "$DIM" "$(printf '─%.0s' $(seq 1 "$W"))" "$R" >&2; }
title() {
  width >/dev/null
  printf '\n%s%s%s%s\n' "$B" "$M" "$1" "$R" >&2
  printf '%s%s%s\n' "$DIM" "$(printf '─%.0s' $(seq 1 "$W"))" "$R" >&2
}
step()  { printf '%s▸%s %s%s%s\n' "$C" "$R" "$B" "$*" "$R" >&2; }
ok()    { printf '  %s✔%s %s\n' "$G" "$R" "$*" >&2; }
warn()  { printf '  %s▲%s %s%s%s\n' "$Y" "$R" "$Y" "$*" "$R" >&2; }
err()   { printf '  %s✖%s %s%s%s\n' "$R" "$R" "$B" "$*" "$R" >&2; }
note()  { printf '  %s•%s %s%s%s\n' "$DIM" "$R" "$DIM" "$*" "$R" >&2; }
kv()    { printf '  %s%-8s%s %s\n' "$DIM" "$1" "$R" "$2" >&2; }
ask()   { printf '\n%s?%s %s%s%s ' "$M" "$R" "$B" "$1" "$R" >&2; }

# ---- locate the artifacts --------------------------------------------------
HERE=$(cd "$TOOLS_DIR" && pwd)
DIR=${DIR:-$HERE/../gcp-out}
RESOLVED=$(cd "$DIR" 2>/dev/null && pwd) || {
  err "no such directory: $DIR"
  note "pull a build first: tools/cloud.sh fetch"
  exit 1
}
DIR=$RESOLVED

# ---- detection -------------------------------------------------------------
S_NAME=() S_KIND=() S_ZIP=() S_BOOT=() S_DTBO=() S_VBMETA=() S_SUM=() S_SIZE=() S_TIME=()

add_set() {  # $1 sum, $2 zip, $3 boot, $4 dtbo, $5 vbmeta
  [ -f "$2" ] && [ -f "$3" ] && [ -f "$4" ] && [ -f "$5" ] || return 0
  S_NAME+=("$(basename "${2%.zip}")")
  case ${2##*/} in
    *-adbkey.zip) S_KIND+=("ADB_KEY test") ;;
    *)            S_KIND+=("release/userdebug") ;;
  esac
  S_ZIP+=("$2") S_BOOT+=("$3") S_DTBO+=("$4") S_VBMETA+=("$5") S_SUM+=("$1")
  S_SIZE+=("$(du -h "$2" | cut -f1)")
  S_TIME+=("$(date -r "$2" '+%Y-%m-%d %H:%M')")
}

# Primary: the .sha256sum build.sh wrote, which names that build's files.
for sum in "$DIR"/*.sha256sum; do
  [ -f "$sum" ] || continue
  zip="" boot="" dtbo="" vbmeta=""
  while read -r _hash path; do
    case $path in
      *.zip)         [ -z "$zip" ] && zip=$DIR/${path##*/} ;;
      *boot.img)     [ -z "$boot" ] && boot=$DIR/${path##*/} ;;
      *dtbo.img)     dtbo=$DIR/${path##*/} ;;
      *vbmeta.img)   vbmeta=$DIR/${path##*/} ;;
    esac
  done < "$sum"
  [ -n "$zip" ] && add_set "$sum" "$zip" "${boot:-/x}" "${dtbo:-/x}" "${vbmeta:-/x}"
done

# Fallback: a zip carrying <name>-images but no .sha256sum (hand-copied).
for zip in "$DIR"/*.zip; do
  [ -f "$zip" ] || continue
  already=0
  for n in ${S_ZIP[@]+"${S_ZIP[@]}"}; do [ "$n" = "$zip" ] && already=1; done
  [ "$already" = 1 ] && continue
  base=${zip%.zip}
  add_set "" "$zip" "$base-boot.img" "$base-dtbo.img" "$base-vbmeta.img"
done

# ---- menu ------------------------------------------------------------------
# One entry, two lines: the artifact name gets the full width, the metadata
# sits underneath. A table collapses on narrow terminals; this does not.
menu() {
  local i name badge
  width >/dev/null
  for i in ${S_NAME[@]+"${!S_NAME[@]}"}; do
    name=$(fit "${S_NAME[$i]}" $((W - 6)))
    case ${S_KIND[$i]} in
      ADB_KEY*) printf '  %s%2d%s  %s%s%s\n' "$B" "$((i + 1))" "$R" "$Y" "$name" "$R" >&2
                badge="${Y}ADB_KEY test build${R}" ;;
      *)        printf '  %s%2d%s  %s\n' "$B" "$((i + 1))" "$R" "$name" >&2
                badge="${DIM}release/userdebug${R}" ;;
    esac
    printf '      %s%s · %s · %s%s\n' "$DIM" "$badge" "${S_SIZE[$i]}" "${S_TIME[$i]}" "$R" >&2
  done
  [ ${#S_NAME[@]} -eq 0 ] && printf '  %s(none — pull a build first: tools/cloud.sh fetch)%s\n' "$DIM" "$R" >&2
  return 0
}

legend() {
  title "what is not selectable"
  printf '%s' "$DIM" >&2
  printf 'release (user) and userdebug are not recorded in the artifacts — crDroid\n' >&2
  printf 'spoofs user/release-keys, so both sets look alike; keep one directory per\n' >&2
  printf 'variant and pass it as the argument.  vanilla (no GApps) is every current\n' >&2
  printf 'build (GApps are sideloaded separately); GApps baked in is planned.%s\n' "$R" >&2
}

banner() {
  width >/dev/null
  printf '\n%s%s┌─%s %sdoha flasher%s\n' "$B" "$M" "$R" "$B" "$R" >&2
  printf '%s│%s  %s%s%s\n' "$M" "$R" "$DIM" "$DIR" "$R" >&2
  printf '%s└─%s %sflash a build · %d set(s) found%s\n' "$M" "$R" "$DIM" "${#S_NAME[@]}" "$R" >&2
  rule
}

# ---- list mode -------------------------------------------------------------
if [ "$LIST" = 1 ]; then
  banner; menu err; rule
  exit 0
fi

[ ${#S_NAME[@]} -gt 0 ] || { err "nothing to flash in $DIR"; exit 1; }

banner
menu err
rule
legend

# ---- pick ------------------------------------------------------------------
pick=""
if [ -n "$SET" ]; then
  pick=$SET
elif [ -n "$VARIANT_WANT" ] && [ "$VARIANT_WANT" != "all" ]; then
  v_low=$(printf '%s' "$VARIANT_WANT" | tr '[:upper:]' '[:lower:]')
  for idx in "${!S_NAME[@]}"; do
    n_low=$(printf '%s' "${S_NAME[$idx]}" | tr '[:upper:]' '[:lower:]')
    case $v_low in
      vanilla)
        [[ "$n_low" == *vanilla* ]] && { pick=$((idx + 1)); break; } ;;
      debloat)
        [[ "$n_low" == *debloat* || "$n_low" == *gapps* ]] && { pick=$((idx + 1)); break; } ;;
      *)
        [[ "$n_low" == *"$v_low"* ]] && { pick=$((idx + 1)); break; } ;;
    esac
  done
  if [ -z "$pick" ] && [ "${#S_NAME[@]}" -eq 1 ]; then
    pick=1
  fi
  if [ -n "$pick" ]; then
    ok "selected set $pick (${S_NAME[$((pick - 1))]})"
  fi
fi
if [ -z "$pick" ]; then
  if [ "${#S_NAME[@]}" -eq 1 ] && { [ "$YES" = 1 ] || [ ! -t 0 ]; }; then
    pick=1
    ok "auto-selected set 1 (${S_NAME[0]})"
  elif [ ! -t 0 ]; then
    err "multiple sets found in $DIR and stdin is non-interactive — pass --set N or --variant <name>"
    exit 1
  else
    ask "Which set? [1-${#S_NAME[@]}, q]"
    read -r pick || { printf '\n' >&2; err "cancelled (no input)"; exit 1; }
  fi
fi
case $pick in q|Q|"") err "cancelled"; exit 1 ;; esac
{ [[ $pick =~ ^[0-9]+$ ]] && [ "$pick" -ge 1 ] && [ "$pick" -le ${#S_NAME[@]} ]; } || {
  err "not a valid entry: $pick"
  note "only the numbered sets above exist"
  exit 1
}

i=$((pick - 1))
zip=${S_ZIP[$i]} boot=${S_BOOT[$i]} dtbo=${S_DTBO[$i]} vbmeta=${S_VBMETA[$i]}
sum=${S_SUM[$i]} kind=${S_KIND[$i]}

# ---- verify ----------------------------------------------------------------
if [ -n "$sum" ]; then
  step "verifying $(basename "$zip")"
  if [ "$DRY" = 1 ]; then
    note "would run: sha256sum -c $(basename "$sum")"
  else
    ( cd "$DIR" && sha256sum -c "$(basename "$sum")" >/dev/null ) || {
      err "checksum mismatch — do not flash this copy (incomplete transfer?)"
      exit 1
    }
    ok "checksums match"
  fi
else
  warn "no .sha256sum for this set — skipping verification"
fi

# ---- plan ------------------------------------------------------------------
title "flash plan"
kv boot   "$(basename "$boot")"
kv dtbo   "$(basename "$dtbo")"
kv vbmeta "$(basename "$vbmeta")"
kv system "$(basename "$zip")   (sideload)"
kv kind   "$kind"

if [ "$kind" = "ADB_KEY test" ]; then
  printf '\n' >&2
  warn "test build: its adb trusts the builder's key"
  note "never share it; flash it only after Factory reset → Format data, or"
  note "Android's trade-in mode owns adb until the setup wizard finishes."
fi

rule
step "sequence (A/B phone, current slot)"
note "1. fastboot flash boot / dtbo / vbmeta"
note "2. reboot to recovery"
note "3. Factory reset → Format data   (required when changing adb-key state)"
note "4. Apply update → Apply from ADB, then this script sideloads"
rule

if [ "$YES" = 0 ] && [ "$DRY" = 0 ]; then
  ask "Continue? [y/N]"
  read -r go || { printf '\n' >&2; exit 1; }
  case $go in y|Y) ;; *) err "cancelled"; exit 1 ;; esac
fi

run() { if [ "$DRY" = 1 ]; then printf '  %s$%s %s\n' "$C" "$R" "$*" >&2; else "$@"; fi; }

adb_state()  { adb devices 2>/dev/null | awk 'NR>1 && $2!="" {print $2; exit}'; }
adb_serial() { adb devices 2>/dev/null | awk 'NR>1 && $2!="" {print $1; exit}'; }
adb_count()  { adb devices 2>/dev/null | awk 'NR>1 && $2!=""' | wc -l; }
fb_serial()  { fastboot devices 2>/dev/null | awk 'NF{print $1; exit}'; }

# Wait for a device to reach $goal (recovery|sideload), up to $2 s.
wait_adb() {
  local goal=$1 secs=$2 start=$SECONDS st spin=0 el
  while :; do
    st=$(adb_state)
    if [ "$st" = "$goal" ] || { [ "$goal" = recovery ] && [ "$st" = sideload ]; }; then
      [ -t 2 ] && printf '\r%*s\r' "$W" '' >&2
      ok "adb: $st"
      return 0
    fi
    el=$((SECONDS - start))
    if [ "$el" -ge "$secs" ]; then
      [ -t 2 ] && printf '\r%*s\r' "$W" '' >&2
      err "adb stayed '${st:-none}' for ${secs}s"
      return 1
    fi
    if [ -t 2 ]; then
      spin=$(((spin + 1) % 4))
      printf '\r  %s%s%s waiting for %s  %s(%s)%s' "$DIM" "$(printf '|/-\\' | cut -c$((spin + 1)))" "$R" \
        "$goal" "$DIM" "${st:-no device}, ${el}s" "$R" >&2
    elif [ $((el % 5)) -eq 0 ]; then
      note "waiting for adb $goal (${st:-no device}, ${el}s / ${secs}s)..."
    fi
    sleep 1
  done
}

# ---- device state ----------------------------------------------------------
step "looking for the phone"
if [ "$DRY" = 0 ] && [ "$(adb_count)" -gt 1 ] 2>/dev/null; then
  err "more than one adb device attached — unplug the others"
  adb devices >&2
  exit 1
fi

if [ "$SIDELOAD_ONLY" = 0 ]; then
  if [ "$DRY" = 0 ]; then
    if [ -z "$(fb_serial)" ]; then
      st_now=$(adb_state)
      if [ "$st_now" = "device" ]; then
        step "adb device detected — rebooting into bootloader (fastboot)"
        adb reboot bootloader || true
      elif [ "$st_now" = "unauthorized" ]; then
        warn "adb sees an unauthorized device — unlock phone & allow USB debugging, or boot fastboot manually (Power + Vol Down)"
      fi
    fi
    if [ -z "$(fb_serial)" ] && [[ "$(adb_state)" != "recovery" && "$(adb_state)" != "sideload" ]]; then
      start=$SECONDS
      until [ -n "$(fb_serial)" ]; do
        el=$((SECONDS - start))
        [ "$el" -ge "$WAIT_FB" ] && break
        if [ -t 2 ]; then
          printf '\r%s  ⋯%s fastboot… %ss  %s' "$DIM" "$R" "$el" "" >&2
        elif [ $((el % 5)) -eq 0 ]; then
          note "waiting for fastboot device (${el}s / ${WAIT_FB}s) — Power + Vol Down if not in bootloader..."
        fi
        sleep 1
      done
      [ -t 2 ] && printf '\r%*s\r' "$W" '' >&2
    fi
  fi
  if [ -z "$(fb_serial)" ] && [ "$DRY" = 0 ]; then
    case $(adb_state) in
      recovery|sideload) warn "no fastboot device, but adb sees $(adb_state) — skipping images" ;;
      *)
        err "no phone in fastboot"
        note "power + volume down → fastboot screen → plug USB, then re-run"
        note "on Linux: if 'fastboot devices' shows 'no permissions', install android-udev or check USB cable/port"
        note "or, from recovery:  tools/device.sh flash --sideload-only"
        exit 1 ;;
    esac
  else
    slot_arg=(); [ "$SLOT_ALL" = 1 ] && slot_arg=(--slot=all)
    run fastboot flash "${slot_arg[@]}" boot   "$boot"
    run fastboot flash "${slot_arg[@]}" dtbo   "$dtbo"
    run fastboot flash "${slot_arg[@]}" vbmeta "$vbmeta"
    run fastboot reboot recovery
  fi
fi

if [ "$DRY" = 1 ]; then
  printf '  %s$%s adb wait-for-device   %s# up to %ss, state recovery|sideload%s\n' \
    "$C" "$R" "$DIM" "$WAIT_ADB" "$R" >&2
  printf '  %s$%s adb sideload %s\n' "$C" "$R" "$zip" >&2
  ok "dry run — nothing was flashed"
  exit 0
fi

# Recovery needs 20-60 s to bring adbd up; the old script went straight to
# `adb sideload` and failed here.
step "waiting for recovery"
if ! wait_adb recovery "$WAIT_ADB"; then
  err "adb never appeared"
  note "phone booted Android instead of recovery → power+volume down, pick Recovery"
  note "recovery up but no USB → replug, or try another port"
  note "stale adb server → adb kill-server, then re-run"
  note "nothing was sideloaded; resume with:  ./flash.sh --sideload-only"
  exit 1
fi

if [ "$(adb_state)" != "sideload" ]; then
  printf '\n' >&2
  step "select  Apply update → Apply from ADB  on the phone"
  note "that puts it in sideload mode; waiting ${WAIT_SIDELOAD}s"
  wait_adb sideload "$WAIT_SIDELOAD" || {
    err "phone never entered sideload mode"
    note "select Apply from ADB and re-run with --sideload-only"
    exit 1
  }
fi

serial=$(adb_serial)
step "sideloading $(basename "$zip") → $serial"
adb -s "$serial" sideload "$zip"
ok "sideload finished"
note "format data if you changed the adb-key state, then reboot"
note "first boot after a wipe takes several minutes"
)

cmd_check() (
  SCRIPT_NAME="device.sh check"
# Read-only health check for a booted doha phone over adb.
#
# Runs every check the device can answer without root, prints PASS / WARN /
# FAIL / SKIP per line, then a summary. Exit status is the number of FAILs
# (capped at 99), so it can gate a release. The only write is a 4-byte /sdcard
# probe that is deleted immediately.
#
#   tools/device-check.sh [--verbose]
#
# What needs a human (touch panels, calls, camera capture, GNSS fix) is
# reported as SKIP with what to try; README "Status" is the manual checklist.
set -uo pipefail

VERBOSE=0
[ "${1:-}" = --verbose ] && VERBOSE=1

init_check_counters
sh_()  { adb_sh "$@"; }
prop() { adb_prop "$@"; }
need_adb_device

MODEL=$(prop ro.product.device) SERIAL=$(adb get-serialno)
printf '%sdoha health check%s  %s (%s)\n' "$B" "$N" "$MODEL" "$SERIAL"
printf '%s%s%s\n' "$D" "$(printf '─%.0s' $(seq 1 64))" "$N"

# ------------------------------------------------------------------- boot
head2 "boot"
[ "$(prop sys.boot_completed)" = 1 ] && pass "boot_completed=1" || fail "boot_completed=$(prop sys.boot_completed)"
[ "$(prop init.svc.bootanim)" = stopped ] && pass "boot animation finished" || warn "bootanim=$(prop init.svc.bootanim)"
UP=$(sh_ cat /proc/uptime | cut -d' ' -f1 | cut -d. -f1)
[ -n "$UP" ] && pass "up ${UP}s ($((UP/60)) min)" || warn "cannot read uptime"
info "sdk=$(prop ro.build.version.sdk) type=$(prop ro.build.type) slot=$(prop ro.boot.slot_suffix)"
info "built $(prop ro.build.date)"

# -------------------------------------------------------------- stability
head2 "stability"
FATALS=$(adb logcat -d 2>/dev/null | grep -c "FATAL EXCEPTION")
if [ "$FATALS" = 0 ]; then
  pass "no FATAL EXCEPTION in the current log buffer"
else
  warn "$FATALS FATAL EXCEPTION entr(ies) in the current log buffer"
  adb logcat -d 2>/dev/null | grep -A1 "FATAL EXCEPTION" | grep -oE "Process: [a-zA-Z0-9._]+" |
    sort | uniq -c | sed 's/^/       /'
fi
ANR=$(adb logcat -d 2>/dev/null | grep -c "ANR in ")
[ "$ANR" = 0 ] && pass "no ANR recorded" || warn "$ANR ANR line(s) in logcat"
TOMB=$(sh_ ls /data/tombstones 2>/dev/null | wc -l)
[ "${TOMB:-0}" -le 2 ] 2>/dev/null && pass "tombstones: ${TOMB:-0} file(s)" || warn "tombstones: $TOMB files"
WDOG=$(adb logcat -d -b all 2>/dev/null | grep -c "WATCHDOG KILLING SYSTEM PROCESS")
[ "$WDOG" = 0 ] && pass "no system_server watchdog kill in the buffer" || warn "watchdog kills: $WDOG"

# --------------------------------------------------------------- security
head2 "security / SELinux"
VBS=$(prop ro.boot.verifiedbootstate)
case $VBS in
  orange) pass "verified boot: orange (unlocked bootloader)" ;;
  green)  warn "verified boot: green — reports locked/verified, unexpected on an unlocked phone" ;;
  *)      warn "verified boot: ${VBS:-unknown}" ;;
esac
ENF=$(sh_ getenforce); [ "$ENF" = Enforcing ] && pass "SELinux enforcing" || fail "SELinux ${ENF:-unknown}"
AVC=$(adb logcat -d -b all 2>/dev/null | grep -c "avc: denied")
[ "$AVC" = 0 ] && pass "no SELinux denials in logcat" || warn "$AVC avc denial line(s)"
[ "$(prop ro.adb.secure)" = 1 ] && pass "adb authentication on (ro.adb.secure=1)" || warn "ro.adb.secure=$(prop ro.adb.secure)"
[ "$(prop persist.sys.usb.config)" = adb ] && info "persist.sys.usb.config=adb (usb debugging or a test build)"

# ----------------------------------------------------------------- radios
head2 "radios"
WIFION=$(sh_ dumpsys wifi | grep -c "Wi-Fi is enabled")
[ "${WIFION:-0}" -ge 1 ] 2>/dev/null && pass "Wi-Fi enabled" || info "Wi-Fi switched off"
SSID=$(sh_ dumpsys wifi | grep -m1 "mWifiInfo" | sed -n 's/.*SSID: \([^,]*\).*/\1/p')
case $SSID in
  ""|"<none>"|"<unknown ssid>")
    [ "${WIFION:-0}" -ge 1 ] 2>/dev/null && warn "Wi-Fi on but not associated" ;;
  *) pass "Wi-Fi associated: $SSID" ;;
esac
BT=$(sh_ dumpsys bluetooth_manager | sed -n 's/^ *State: *//p' | head -1)
case $BT in
  ON)  pass "bluetooth on" ;;
  OFF) pass "bluetooth service up (switched off)" ;;
  *)   warn "bluetooth state '${BT:-unknown}'" ;;
esac
SIM=$(prop gsm.sim.state)
case $SIM in *LOADED*) pass "SIM state: $SIM" ;; *) warn "SIM state: ${SIM:-unknown}" ;; esac
VOICE=$(sh_ dumpsys telephony.registry | grep -m1 "mServiceState" | grep -oE "mVoiceRegState=[0-9]\([A-Z_]+\)")
case $VOICE in
  *IN_SERVICE*) pass "voice registered (${VOICE})" ;;
  "")           warn "voice registration not reported" ;;
  *)            warn "voice ${VOICE}" ;;
esac
DATA_ON=$(sh_ settings get global mobile_data)
DATA=$(sh_ dumpsys telephony.registry | grep -m1 "mServiceState" | grep -oE "mDataRegState=[0-9]\([A-Z_]+\)")
case $DATA in
  *IN_SERVICE*) pass "mobile data registered (${DATA})" ;;
  *) if [ "$DATA_ON" = 1 ]; then
       warn "mobile data enabled but not registered (${DATA}) — APN or coverage"
     else
       info "mobile data switched off in settings (mobile_data=0)"
     fi ;;
esac
if adb shell ping -c1 -W2 1.1.1.1 >/dev/null 2>&1; then
  pass "internet reachable (ICMP 1.1.1.1)"
else
  skip "no internet path right now (Wi-Fi and mobile data both off)"
fi
NFC=$(sh_ dumpsys nfc | sed -n 's/^mState=//p' | head -1)
case $NFC in
  on|off) pass "NFC service up (${NFC})" ;;
  *)      warn "NFC state '${NFC:-unknown}'" ;;
esac

# ---------------------------------------------------------------- sensors
head2 "sensors / input"
NSENS=$(sh_ dumpsys sensorservice | sed -n 's/^Total \([0-9]*\) h\/w sensors.*/\1/p' | head -1)
[ "${NSENS:-0}" -gt 5 ] 2>/dev/null && pass "$NSENS hardware sensors registered" || warn "sensors reported: ${NSENS:-0}"
NACC=$(sh_ dumpsys sensorservice | grep -ci "Accelerometer")
[ "${NACC:-0}" -ge 1 ] 2>/dev/null && pass "accelerometer present" || warn "no accelerometer in sensor list"
NTOUCH=$(sh_ dumpsys input | grep -c "TOUCHSCREEN")
[ "${NTOUCH:-0}" -ge 1 ] 2>/dev/null && pass "touchscreen device declared" || warn "no touchscreen in input dump"
FP=$(sh_ dumpsys fingerprint | grep -m1 -o '"service":"[^"]*"')
[ -n "$FP" ] && pass "fingerprint HAL: $FP" || warn "fingerprint HAL did not report"
skip "panel behaviour (double-tap-to-wake, edge taps) needs a finger"

# ------------------------------------------------------------------ media
head2 "media / camera / display"
CAM=$(sh_ dumpsys media.camera | sed -n 's/Number of camera devices: //p')
[ "${CAM:-0}" -ge 3 ] 2>/dev/null && pass "$CAM camera devices" || warn "camera devices: ${CAM:-0}"
if adb shell test -x /system/bin/screenrecord; then
  pass "screenrecord binary present"
else
  warn "no /system/bin/screenrecord"
fi
# File presence is not a Widevine security-level assertion; L1 still has to be
# proven in a DRM-info app (see the plan's Verification steps).
if adb shell test -e /vendor/lib64/liboemcrypto.so; then
  pass "OEMCrypto library present (/vendor/lib64/liboemcrypto.so)"
else
  fail "OEMCrypto library missing (/vendor/lib64/liboemcrypto.so)"
fi
NAUD=$(sh_ dumpsys audio | grep -ciE "Active communication device|type:earpiece|type:speaker")
[ "${NAUD:-0}" -ge 1 ] 2>/dev/null && pass "audio outputs enumerated" || warn "audio outputs not reported"
RES=$(sh_ wm size | sed -n 's/Physical size: //p')
HZ=$(sh_ dumpsys display | sed -n 's/.*fps=\([0-9.]*\).*/\1/p' | head -1)
[ -n "$RES" ] && pass "display ${RES}${HZ:+ @ ${HZ}fps}" || warn "cannot read display size"
DISPON=$(sh_ dumpsys display | grep -c "mScreenState=ON")
[ "${DISPON:-0}" -ge 1 ] 2>/dev/null && info "screen on" || info "screen off"
skip "camera capture, video playback and speaker sound need a human"

# --------------------------------------------------------------- storage
head2 "storage / memory / thermal"
DUSE=$(sh_ df /data | awk 'NR==2{print $5" used, "$4" free"}')
[ -n "$DUSE" ] && pass "/data ${DUSE}" || warn "cannot read /data usage"
MEMAVAIL=$(sh_ grep MemAvailable /proc/meminfo | awk '{print $2}')
if [ "${MEMAVAIL:-0}" -gt 200000 ] 2>/dev/null; then
  pass "MemAvailable $((MEMAVAIL/1024)) MiB"
else
  warn "MemAvailable ${MEMAVAIL:-?} kB"
fi
if adb shell 'echo x > /sdcard/.doha-write-test && rm /sdcard/.doha-write-test' >/dev/null 2>&1; then
  pass "/sdcard writable"
else
  fail "/sdcard not writable"
fi
LEV=$(sh_ dumpsys battery | sed -n 's/^ *level: //p' | head -1)
TEMP=$(sh_ dumpsys battery | sed -n 's/^ *temperature: //p' | head -1)
if [ -n "$LEV" ]; then
  pass "battery ${LEV}%${TEMP:+, $((TEMP/10)).$((TEMP%10)) °C}"
else
  warn "battery state unavailable"
fi
CPU_T=$(sh_ dumpsys thermalservice | grep -m1 "mName=CPU" | sed -n 's/.*mValue=\([0-9.]*\).*/\1/p')
[ -n "$CPU_T" ] && pass "CPU ${CPU_T} °C" || skip "no CPU thermal reading"

# --------------------------------------------------------------- summary
printf '\n%s%s%s\n' "$D" "$(printf '─%.0s' $(seq 1 64))" "$N"
printf '%s%d passed%s · %s%d warned%s · %s%d failed%s · %s%d skipped%s\n' \
  "$G" "$PASS" "$N" "$Y" "$WARN" "$N" "$R" "$FAIL" "$N" "$D" "$SKIP" "$N"
if [ "$FAIL" -gt 0 ]; then
  printf '\nfailures:\n'
  printf '  - %s\n' "${fails[@]}"
fi
[ "$VERBOSE" = 1 ] && info "for a full report: adb logcat -b all -d > logcat.txt"
[ "$FAIL" -gt 99 ] && exit 99
exit "$FAIL"
)

cmd_perf() (
  SCRIPT_NAME="device.sh perf"
# Read-only audit of the runtime tuning doha actually ends up with.
#
# The build writes the same knobs from three places (init.amogus.rc,
# qcom-post-boot's init.qcom.post_boot.sh, and device/qcom/common's
# init.aospa.perf.common.rc), so the intended value and the effective value can
# differ. This prints PASS / WARN / FAIL / SKIP per knob against what build.sh
# and the patches ask for, then a summary. Exit status is the number of FAILs
# (capped at 99), so it can gate a release.
#
#   tools/perf-audit.sh                     # audit the attached phone
#   READAHEAD_KB=512 tools/perf-audit.sh    # audit a build made with that knob
#   SKIN_THROTTLE_C=45 tools/perf-audit.sh  # same for the thermal threshold
#
# Expected values, all from the pinned trees:
#   governor        schedutil        post_boot.legacy.sh trinket block (soc_id 394/467/468)
#   read_ahead_kb   $READAHEAD_KB     patches/device/qcom/common.patch (single owner)
#   nr_requests     128              init.amogus.rc, kernel default
#   SwapTotal       ~2560 MB         patches/device/motorola/amogus.patch (fstab zramsize)
#                                    override with ZRAM_MB=<n> when the kit value changes
#   /data           nodiscard        patches/device/motorola/amogus.patch (fstab)
#   swappiness, page-cluster, watermark_scale_factor
#                   vendor-owned     reported as information, never graded as ROM regressions
#   zram0 comp_algorithm             reported when readable; unreadable is SKIP
set -uo pipefail


READAHEAD_KB=${READAHEAD_KB:-$DEFAULT_READAHEAD_KB}
ZRAM_MB=${ZRAM_MB:-$DEFAULT_ZRAM_MB}
SKIN_THROTTLE_C=${SKIN_THROTTLE_C:-$DEFAULT_SKIN_THROTTLE_C}
# Internal: run against a fake sysfs tree instead of a phone (used to test this
# script without hardware). Paths are read as $PERF_AUDIT_ROOT/<path>.
FAKE_ROOT=${PERF_AUDIT_ROOT:-}

init_check_counters

# Value of a sysfs/proc file, with \r stripped. Empty means "not present".
val() {
  if [ -n "$FAKE_ROOT" ]; then
    cat "$FAKE_ROOT$1" 2>/dev/null | tr -d '\r'
  else
    adb shell cat "$1" 2>/dev/null | tr -d '\r'
  fi
}

# exist PATH -> 0 if the node can be read
exist() { [ -n "$(val "$1")" ]; }

# node_exists PATH -> 0 if the path exists, including directories such as
# /sys/module/sched_walt (never cat a directory through val()).
node_exists() {
  if [ -n "$FAKE_ROOT" ]; then
    [ -e "$FAKE_ROOT$1" ]
  else
    [ "$(adb shell "[ -e $1 ] && echo yes" 2>/dev/null | tr -d '\r')" = yes ]
  fi
}

# blocked PATH -> 0 if the node exists but this shell cannot read it (root-only)
blocked() {
  if [ -n "$FAKE_ROOT" ]; then
    [ -e "$FAKE_ROOT$1" ] || return 1
    [ -r "$FAKE_ROOT$1" ] || return 0
    return 1
  fi
  case "$(adb shell "[ -e $1 ] && echo e; [ -r $1 ] || echo d" 2>/dev/null | tr -d '\r')" in
    *d*) return 0 ;;
  esac
  return 1
}

# dumpsys_text SERVICE -> text, or a fake fixture for PERF_AUDIT_ROOT testing.
dumpsys_text() {
  if [ -n "$FAKE_ROOT" ]; then
    [ -f "$FAKE_ROOT/dumpsys/$1" ] && cat "$FAKE_ROOT/dumpsys/$1"
  else
    adb shell dumpsys "$1" 2>/dev/null | tr -d '\r'
  fi
}

# expect PATH WANT LABEL [tolerance-style: exact]
expect() {
  local path=$1 want=$2 label=$3 got
  got=$(val "$path")
  if [ -z "$got" ]; then
    if blocked "$path"; then
      skip "$label (needs root: $path exists, shell cannot read it)"
    else
      skip "$label (node $path not present)"
    fi
  elif [ "$got" = "$want" ]; then
    pass "$label = $got"
  else
    fail "$label = $got, want $want"
  fi
}

if [ -z "$FAKE_ROOT" ]; then
  command -v adb >/dev/null || { echo "adb not found" >&2; exit 1; }
  STATE=$(adb devices | awk 'NR>1 && $2!=""{print $2; exit}')
  [ "$STATE" = device ] || {
    echo "no device in 'device' state (adb sees: ${STATE:-nothing})" >&2
    exit 1
  }
  SERIAL=$(adb get-serialno)
  printf '%sdoha performance audit%s  serial %s\n' "$B" "$N" "$SERIAL"
else
  printf '%sdoha performance audit%s  fake root %s\n' "$B" "$N" "$FAKE_ROOT"
fi
printf '%s%s%s\n' "$D" "$(printf '─%.0s' $(seq 1 64))" "$N"

# --------------------------------------------------------------------- cpu
head2 "cpu"
# 4.14 exposes per-cpu cpufreq nodes, 5.x+ uses policyN. Check both.
POL0=/sys/devices/system/cpu/cpufreq/policy0
POL4=/sys/devices/system/cpu/cpufreq/policy4
exist "$POL0/scaling_governor" || POL0=/sys/devices/system/cpu/cpu0/cpufreq
exist "$POL4/scaling_governor" || POL4=/sys/devices/system/cpu/cpu4/cpufreq
expect "$POL0/scaling_governor" schedutil "little cluster governor"
expect "$POL4/scaling_governor" schedutil "big cluster governor"
for p in "$POL0" "$POL4"; do
  g=$(val "$p/scaling_governor")
  [ -n "$g" ] || continue
  info "$(basename "$(dirname "$p")") governor=$g min=$(val "$p/scaling_min_freq") max=$(val "$p/scaling_max_freq")" \
       "hispeed=$(val "$p/schedutil/hispeed_freq") hispeed_load=$(val "$p/schedutil/hispeed_load")"
done
if node_exists /sys/module/sched_walt; then
  warn "sched_walt module present; WALT is not compiled in this kernel"
else
  skip "walt/core_ctl tuning paths absent (CONFIG_SCHED_WALT/CORE_CTL are off)"
fi

# ---------------------------------------------------------------------- io
head2 "io"
expect /sys/block/mmcblk0/queue/nr_requests 128 "mmcblk0 nr_requests"
expect /sys/block/mmcblk0/queue/read_ahead_kb "$READAHEAD_KB" "mmcblk0 read_ahead_kb"
if [ -n "$(val /sys/block/mmcblk0/queue/scheduler)" ]; then
  info "mmcblk0 scheduler=$(val /sys/block/mmcblk0/queue/scheduler)" \
       "rotational=$(val /sys/block/mmcblk0/queue/rotational)" \
       "iostats=$(val /sys/block/mmcblk0/queue/iostats)"
fi
DATA_OPTS=$(val /proc/mounts | awk '$2=="/data"{print $4; exit}')
if [ -z "$DATA_OPTS" ]; then
  skip "/data mount options not readable"
else
  case ",$DATA_OPTS," in
    *,nodiscard,*) pass "/data mounted nodiscard" ;;
    *) fail "/data mount options '$DATA_OPTS' lack nodiscard (fstab not applied?)" ;;
  esac
fi
if [ -n "$FAKE_ROOT" ]; then
  DM_LIST=$(ls -d "$FAKE_ROOT"/sys/block/dm-* 2>/dev/null | sed "s|$FAKE_ROOT||")
else
  DM_LIST=$(adb shell 'ls -d /sys/block/dm-* 2>/dev/null' | tr -d '\r')
fi
DM_OK=0 DM_BAD=() DM_UNREAD=()
for d in $DM_LIST; do
  ra=$(val "$d/queue/read_ahead_kb")
  if [ -z "$ra" ]; then
    blocked "$d/queue/read_ahead_kb" && DM_UNREAD+=("$d")
    continue
  fi
  if [ "$ra" = "$READAHEAD_KB" ]; then DM_OK=$((DM_OK+1)); else DM_BAD+=("$d=$ra"); fi
done
if [ ${#DM_BAD[@]} -gt 0 ]; then
  fail "dm-* read_ahead_kb mismatch: ${DM_BAD[*]} (want $READAHEAD_KB)"
else
  [ "$DM_OK" -gt 0 ] && pass "all $DM_OK readable mapped devices read_ahead_kb=$READAHEAD_KB"
  [ ${#DM_UNREAD[@]} -gt 0 ] && \
    skip "${#DM_UNREAD[@]} mapped device queue nodes unreadable (needs root): ${DM_UNREAD[*]}"
  [ "$DM_OK" -eq 0 ] && [ ${#DM_UNREAD[@]} -eq 0 ] && skip "no dm-* queue nodes visible"
fi

# ------------------------------------------------------------------ memory
head2 "memory"
MT=$(val /proc/meminfo | awk '/^MemTotal:/{print $2}')
ST=$(val /proc/meminfo | awk '/^SwapTotal:/{print $2}')
[ -n "$MT" ] && info "MemTotal $((MT/1024)) MB" || warn "cannot read MemTotal"
if [ -n "$ST" ]; then
  ST_MB=$((ST/1024))
  # ZRAM_MB is what the fstab asks for; allow 15% slack for kernel rounding.
  if [ "$ST_MB" -ge $((ZRAM_MB * 85 / 100)) ] && [ "$ST_MB" -le $((ZRAM_MB * 115 / 100)) ]; then
    pass "SwapTotal ${ST_MB} MB (${ZRAM_MB} MB zram from fstab)"
  elif [ "$ST_MB" -lt $((ZRAM_MB * 85 / 100)) ]; then
    fail "SwapTotal ${ST_MB} MB — fstab zramsize did not grow (stale fstab?)"
  else
    warn "SwapTotal ${ST_MB} MB above the expected ${ZRAM_MB} MB window"
  fi
  SF=$(val /proc/meminfo | awk '/^SwapFree:/{print $2}')
  [ -n "$SF" ] && info "SwapFree $((SF/1024)) MB of ${ST_MB} MB"
else
  fail "no swap — zram is not enabled"
fi
val /proc/swaps | sed -n '2,5p' | while read -r line; do [ -n "$line" ] && info "swap: $line"; done
for p in swappiness page-cluster watermark_scale_factor; do
  v=$(val "/proc/sys/vm/$p")
  if [ -n "$v" ]; then
    info "vm.$p=$v (vendor/post-boot owned; informational, not a ROM regression)"
  else
    skip "vm.$p not readable"
  fi
done
DS=$(val /sys/block/zram0/disksize)
[ -n "$DS" ] && info "zram0 disksize $((DS/1024/1024)) MB"
CA=$(val /sys/block/zram0/comp_algorithm)
if [ -n "$CA" ]; then
  info "zram0 comp_algorithm=$CA"
else
  skip "zram0 comp_algorithm not readable"
fi
MM=$(val /sys/block/zram0/mm_stat)
if [ -n "$MM" ]; then
  set -- $MM
  if [ "${1:-0}" -gt 0 ] 2>/dev/null; then
    info "zram0 orig=$(( $1 /1024/1024 )) MB compressed=$(( ${2:-0} /1024/1024 )) MB mem=$(( ${3:-0} /1024/1024 )) MB"
  fi
fi
P=$(val /proc/pressure/memory | awk '/^some/{print $2}' | sed 's/avg10=//')
[ -n "${P:-}" ] && info "/proc/pressure/memory some avg10=${P}%" ||
  skip "/proc/pressure/memory not readable (CONFIG_PSI is on, needs a live shell)"
for p in ro.lmk.psi_partial_stall_ms ro.lmk.swap_free_low_percentage ro.lmk.thrashing_limit \
         ro.lmk.thrashing_limit_decay ro.lmk.psi_complete_stall_ms; do
  if [ -n "$FAKE_ROOT" ]; then
    v=$(cat "$FAKE_ROOT/props/$p" 2>/dev/null | tr -d '\r')
  else
    v=$(adb shell getprop "$p" 2>/dev/null | tr -d '\r')
  fi
  [ -n "$v" ] && info "$p=$v"
done

# ----------------------------------------------------------------- thermal
head2 "thermal"
# SKIN_THROTTLE_C is the skin threshold; lmh/cpu/gpu zones are separate limiters
# and must not be compared to it.
SKINT=0 SKINZ= MAXT=0 MAXZ=
if [ -n "$FAKE_ROOT" ]; then
  ZONES=$(ls -d "$FAKE_ROOT"/sys/class/thermal/thermal_zone* 2>/dev/null | sed "s|$FAKE_ROOT||")
else
  ZONES=$(adb shell 'ls -d /sys/class/thermal/thermal_zone* 2>/dev/null' | tr -d '\r')
fi
for z in $ZONES; do
  t=$(val "$z/temp"); ty=$(val "$z/type")
  [ -n "$t" ] || continue
  case "$ty" in
    *skin*|*quiet_therm*|*xo_therm*)
      if [ "$t" -gt "$SKINT" ] 2>/dev/null; then SKINT=$t; SKINZ=$ty; fi ;;
  esac
  if [ "$t" -gt "$MAXT" ] 2>/dev/null; then MAXT=$t; MAXZ=$ty; fi
done
if [ "$SKINT" -gt 0 ]; then
  MC=$((SKINT/1000))
  if [ "$MC" -ge "$SKIN_THROTTLE_C" ]; then
    warn "skin zone ${SKINZ} ${MC}C >= SKIN_THROTTLE ${SKIN_THROTTLE_C}C (throttling expected)"
  else
    pass "skin zone ${SKINZ} ${MC}C < SKIN_THROTTLE ${SKIN_THROTTLE_C}C"
  fi
else
  skip "no skin*/quiet_therm* zone readable — skin headroom unknown"
fi
[ "$MAXT" -gt 0 ] && info "hottest zone ${MAXZ} $((MAXT/1000))C (bus/cpu limiter, not the skin threshold)"
TH=$(dumpsys_text thermalservice)
if [ -n "$TH" ]; then
  TSTAT=$(printf '%s\n' "$TH" | awk 'tolower($1)=="thermal" && tolower($2)=="status:"{print $3; exit}')
  if [ -n "$TSTAT" ]; then
    if [ "$TSTAT" -gt 0 ] 2>/dev/null; then
      warn "framework Thermal Status: $TSTAT (throttling)"
    else
      info "framework Thermal Status: $TSTAT"
    fi
  else
    skip "framework Thermal Status not reported by dumpsys thermalservice"
  fi
  FWSKIN=$(printf '%s\n' "$TH" | \
    sed -n '/mName=skin/!d; s/.*mValue=\([0-9.]*\).*/\1/p' | tail -1)
  if [ -n "$FWSKIN" ]; then
    info "framework skin temperature ${FWSKIN}C"
  else
    skip "framework skin temperature not reported by dumpsys thermalservice"
  fi
else
  skip "dumpsys thermalservice not readable"
fi
if [ -z "$FAKE_ROOT" ]; then
  for svc in thermal-engine android.hardware.thermal@2.0-service.qti \
             android.hardware.thermal-service.qti; do
    pid=$(adb shell pidof "$svc" 2>/dev/null | tr -d '\r')
    [ -n "$pid" ] && info "$svc running (pid $pid)"
  done
fi

# ----------------------------------------------------------------- wakeups
head2 "wakeups"
WS=$(val /sys/kernel/debug/wakeup_sources)
if [ -n "$WS" ]; then
  printf '%s\n' "$WS" | awk 'NR==1 || $2+0>0' | head -8 | while read -r line; do info "$line"; done
else
  skip "wakeup_sources needs root (ro.debuggable=0); use a bugreport instead"
fi

# ----------------------------------------------------------------- summary
printf '\n%ssummary%s  PASS %d  WARN %d  FAIL %d  SKIP %d\n' "$B" "$N" "$PASS" "$WARN" "$FAIL" "$SKIP"
if [ "$FAIL" -gt 0 ]; then
  printf '%sthe phone is not running the tuning this build asks for:%s\n' "$R" "$N"
  for f in "${fails[@]}"; do printf '  - %s\n' "$f"; done
fi
[ "$FAIL" -gt 99 ] && FAIL=99
exit "$FAIL"
)

cmd_multitask() (
  SCRIPT_NAME="device.sh multitask"
# Multitask probe: can doha keep a working set resident, and how long does each
# app take to come back after being cycled out?
#
#   tools/perf-multitask.sh [--repeat N]
#
# Each cycle force-stops every app and measures a cold launch (am start -W
# TotalTime), then re-launches them in the same order: TotalTime 0 means it was
# still resident, anything else is a reload (the lag people actually notice).
# A sample is accepted only when am reports Status: ok, TotalTime is numeric,
# and the requested package is the first topResumedActivity. Failed launches are
# invalid, never zero-millisecond residents. Medians average the two middle
# values for an even sample count and p90 is nearest-rank; invalid samples are
# excluded from both. Read-only apart from force-stopping the listed apps; no
# settings are changed.
set -uo pipefail

PKGS=${PKGS:-"com.android.settings com.android.chrome com.whatsapp org.telegram.messenger com.google.android.gm com.google.android.apps.photos com.truecaller com.google.android.googlequicksearchbox"}
REPEAT=3

usage() {
  cat >&2 <<'EOF'
usage: tools/perf-multitask.sh [--repeat N]

  --repeat N   cold/warm cycles for every app (default 3, N must be > 0)
EOF
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --repeat)
      [ "$#" -ge 2 ] || { echo "--repeat needs a value" >&2; usage; exit 2; }
      REPEAT=$2
      shift 2
      ;;
    --repeat=*)
      REPEAT=${1#*=}
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "unknown argument: $1" >&2
      usage
      exit 2
      ;;
  esac
done

case "$REPEAT" in
  ''|*[!0-9]*) echo "--repeat must be a positive integer" >&2; exit 2 ;;
esac
[ "$REPEAT" -gt 0 ] || { echo "--repeat must be greater than zero" >&2; exit 2; }

command -v adb >/dev/null || { echo "adb not found" >&2; exit 1; }
ensure_device() { [ "$(adb devices | awk 'NR>1 && $2=="device"{c++} END{print c+0}')" -ge 1 ]; }
lost() { echo "$1 — device lost; re-run when it is back" >&2; exit 3; }
ensure_device || { echo "no device attached" >&2; exit 1; }

comp_of() {
  adb shell "cmd package resolve-activity --brief -c android.intent.category.LAUNCHER $1" 2>/dev/null \
    | tr -d '\r' | tail -1
}
valid_comp() { # requested-package component
  case "$2" in "$1"/*) return 0 ;; esac
  return 1
}
top_resumed() {
  adb shell "dumpsys activity activities" 2>/dev/null | tr -d '\r' \
    | awk '/topResumedActivity/{print; exit}'
}
mem_summary() {
  adb shell "cat /proc/meminfo" 2>/dev/null | tr -d '\r' | awk '
    /^MemAvailable:/{m=$2} /^SwapFree:/{s=$2} /^SwapTotal:/{t=$2}
    END{
      if (m == "" && s == "") { print "unavailable"; exit }
      printf "MemAvailable %d MB, SwapFree %d/%d MB", m/1024, s/1024, t/1024
    }'
}
kill_count() {
  adb logcat -b all -d -s am_kill 2>/dev/null | awk '/am_kill/{n++} END{print n+0}'
}

LOAD_TOTAL=
launch() { # pkg component -> 0 accepted, 1 invalid
  local p=$1 c=$2 out status total top
  ensure_device || lost "launch"
  out=$(adb shell "am start -W -n $c" 2>/dev/null | tr -d '\r')
  ensure_device || lost "launch"
  status=$(printf '%s\n' "$out" | awk '/^Status:/{print $2; exit}')
  total=$(printf '%s\n' "$out" | awk '/^TotalTime:/{print $2; exit}')
  top=$(top_resumed) || true
  [ "$status" = "ok" ] || return 1
  case "$total" in ''|*[!0-9]*) return 1 ;; esac
  case "$top" in *"$p/"*) ;; *) return 1 ;; esac
  LOAD_TOTAL=$total
  return 0
}

dist_stats() { # space-separated samples -> "median p90" (nearest rank)
  printf '%s\n' $1 | awk 'NF' | sort -n | awk '
    {a[NR]=$1}
    END{
      if (NR == 0) { print "- -"; exit }
      if (NR % 2) med=a[(NR+1)/2]
      else med=(a[NR/2]+a[NR/2+1])/2
      r=int((9*NR+9)/10)
      if (r < 1) r=1
      if (r > NR) r=NR
      printf "%.1f %d\n", med, a[r]
    }'
}

declare -A COLD WARM RES REL INVALID
kill_before=$(kill_count)
mem_before=$(mem_summary)

for ((cycle=1; cycle<=REPEAT; cycle++)); do
  printf '\ncycle %d/%d — cold start after force-stop\n' "$cycle" "$REPEAT"
  for p in $PKGS; do
    ensure_device || lost "cold pass cycle $cycle (last: $p)"
    c=$(comp_of "$p")
    if [ -z "$c" ] || ! valid_comp "$p" "$c"; then
      INVALID[$p]=$(( ${INVALID[$p]:-0} + 1 ))
      printf '%-42s %10s %s\n' "$p" "-" "invalid component: ${c:-none}"
      continue
    fi
    adb shell "am force-stop $p" >/dev/null 2>&1
    ensure_device || lost "cold pass cycle $cycle (last: $p)"
    if launch "$p" "$c"; then
      COLD[$p]="${COLD[$p]:-} $LOAD_TOTAL"
      printf '%-42s %10s %s\n' "$p" "$LOAD_TOTAL" "cold"
    else
      INVALID[$p]=$(( ${INVALID[$p]:-0} + 1 ))
      printf '%-42s %10s %s\n' "$p" "-" "invalid launch"
    fi
  done

  printf '\ncycle %d/%d — relaunch in the same order (0 = still resident)\n' "$cycle" "$REPEAT"
  for p in $PKGS; do
    ensure_device || lost "warm pass cycle $cycle (last: $p)"
    c=$(comp_of "$p")
    if [ -z "$c" ] || ! valid_comp "$p" "$c"; then
      INVALID[$p]=$(( ${INVALID[$p]:-0} + 1 ))
      printf '%-42s %10s %s\n' "$p" "-" "invalid component: ${c:-none}"
      continue
    fi
    if launch "$p" "$c"; then
      WARM[$p]="${WARM[$p]:-} $LOAD_TOTAL"
      if [ "$LOAD_TOTAL" -eq 0 ]; then
        RES[$p]=$(( ${RES[$p]:-0} + 1 ))
        printf '%-42s %10s %s\n' "$p" "$LOAD_TOTAL" "resident"
      else
        REL[$p]=$(( ${REL[$p]:-0} + 1 ))
        printf '%-42s %10s %s\n' "$p" "$LOAD_TOTAL" "RELOAD"
      fi
    else
      INVALID[$p]=$(( ${INVALID[$p]:-0} + 1 ))
      printf '%-42s %10s %s\n' "$p" "-" "invalid launch"
    fi
  done
done

ensure_device || lost "final summary"
kill_after=$(kill_count)
mem_after=$(mem_summary)

printf '\n%-42s %10s %9s %10s %9s %8s %6s %7s\n' \
  app cold_med cold_p90 warm_med warm_p90 resident reload invalid
TOT_RES=0 TOT_REL=0 TOT_INV=0
for p in $PKGS; do
  read -r cold_med cold_p90 <<< "$(dist_stats "${COLD[$p]:-}")"
  read -r warm_med warm_p90 <<< "$(dist_stats "${WARM[$p]:-}")"
  r=${RES[$p]:-0} rl=${REL[$p]:-0} iv=${INVALID[$p]:-0}
  TOT_RES=$((TOT_RES + r))
  TOT_REL=$((TOT_REL + rl))
  TOT_INV=$((TOT_INV + iv))
  printf '%-42s %10s %9s %10s %9s %8d %6d %7d\n' \
    "$p" "$cold_med" "$cold_p90" "$warm_med" "$warm_p90" "$r" "$rl" "$iv"
done

printf '\nresident %d, reloaded %d, invalid %d across %d warm cycles\n' \
  "$TOT_RES" "$TOT_REL" "$TOT_INV" "$REPEAT"
printf 'memory: before %s; after %s\n' "$mem_before" "$mem_after"
printf 'am_kill: before %d, after %d (%d during run)\n' \
  "$kill_before" "$kill_after" "$((kill_after - kill_before))"
)

cmd_gms_trim() (
  SCRIPT_NAME="device.sh gms-trim"
# Trim Google Play Services components that cost background time on this phone.
#
# Cherry-picked from the Infamick Magisk script (see docs/OPTIMIZATION.md), which
# disables 302 GMS components in one shot - including Pay, Nearby/Quick Share and
# Play Games. Same mechanism here, but the list is grouped so you disable only
# what you do not use, and everything can be put back.
#
# Component list: tools/gms-trim.components (group<TAB>component). chimera and
# phenotype entries from that script are deliberately excluded: chimera carries
# GMS push/intent delivery and phenotype carries Play Services flag config.
#
# State: tools/.gms-trim.state (gitignored). Disabled components persist in /data
# across OTA updates, so this is run-once, not per-boot.
#
# Usage:
#   tools/gms-trim.sh --list                 # groups with component counts
#   tools/gms-trim.sh --dry-run              # default groups, change nothing
#   tools/gms-trim.sh                        # apply default groups (ads,analytics,stats)
#   tools/gms-trim.sh -g ads,analytics,cast  # pick groups
#   tools/gms-trim.sh -g all                 # every group (breaks Pay/Nearby/Games)
#   tools/gms-trim.sh --restore              # re-enable what this tool disabled
#   tools/gms-trim.sh --su                   # force `su -c pm ...` (Magisk/KernelSU)
#
# On a build that reports ro.debuggable=0 (this one does) plain `pm disable` is
# refused, but a Magisk/KernelSU shell is root and works - the tool detects that
# and switches to `su -c` by itself; --su just forces it.

set -euo pipefail

ADB=${ADB:-adb}
PKG=com.google.android.gms
HERE="$(dirname "$(readlink -f "$0")")"
SCRIPT_NAME=gms-trim
LIST="$HERE/gms-trim.components"
STATE_FILE="$HERE/.gms-trim.state"
DEFAULT_GROUPS="ads,analytics,stats"

SU=0

# pm wrapper: root shell if the device has one, otherwise the adb shell user.
pm_do() {
    if [ "$SU" = 1 ]; then
        "$ADB" shell "su -c 'pm $*'"
    else
        "$ADB" shell "pm $*"
    fi
}

detect_root() {
    local uid
    uid=$("$ADB" shell id -u 2>/dev/null | tr -d '\r' || echo 2000)
    if [ "$uid" = 0 ]; then SU=0; return; fi
    if [ "$SU" = 0 ] && "$ADB" shell su -c id 2>/dev/null | tr -d '\r' | grep -q 'uid=0'; then
        printf 'gms-trim: root shell detected, using su -c\n'
        SU=1
    fi
}

[ -f "$LIST" ] || die "missing $LIST"

all_groups() { awk -F'\t' '!/^#/ && NF>=2 {print $1}' "$LIST" | sort -u | tr '\n' ' ' | sed 's/ $//'; }

components_for() {
    local g gg
    for g in $(printf '%s' "$1" | tr ',' ' '); do
        if [ "$g" = all ]; then
            for gg in $(all_groups); do
                awk -F'\t' -v G="$gg" '$1==G {print $2}' "$LIST"
            done
        else
            awk -F'\t' -v G="$g" '$1==G {print $2}' "$LIST"
        fi
    done | sort -u
}

need_device() {
    "$ADB" get-state >/dev/null 2>&1 || die "no device over adb (check adb devices)"
    pm_do path "$PKG" >/dev/null 2>&1 || die "$PKG is not installed"
    detect_root
}

do_list() {
    need_device
    printf '%-12s %6s\n' GROUP COUNT
    for g in $(all_groups); do
        printf '%-12s %6s\n' "$g" "$(awk -F'\t' -v G="$g" '!/^#/ && $1==G' "$LIST" | wc -l)"
    done
    printf '\nDefault groups: %s  (root shell: %s)\n' "$DEFAULT_GROUPS" \
        "$([ "$SU" = 1 ] && echo "su -c" || echo "adb shell")"
}

do_restore() {
    need_device
    [ -s "$STATE_FILE" ] || die "nothing recorded in $STATE_FILE"
    ok=0; bad=0
    while IFS= read -r comp; do
        [ -n "$comp" ] || continue
        if pm_do enable "$comp" 2>&1 | grep -qi 'new state'; then
            printf 'enabled   %s\n' "$comp"; ok=$((ok + 1))
        else
            printf 'FAILED    %s\n' "$comp"; bad=$((bad + 1))
        fi
    done < "$STATE_FILE"
    printf '\n%d re-enabled, %d failed\n' "$ok" "$bad"
    [ "$bad" -eq 0 ] && rm -f "$STATE_FILE"
    return $([ "$bad" -eq 0 ] && echo 0 || echo 1)
}

dry=0
groups=$DEFAULT_GROUPS
action=apply
while [ $# -gt 0 ]; do
    case "$1" in
        --list) action=list; shift ;;
        --restore) action=restore; shift ;;
        --dry-run) dry=1; shift ;;
        --su) SU=1; shift ;;
        -g|--groups) groups=${2:-}; shift 2; [ -n "$groups" ] || die "empty --groups" ;;
        -h|--help) sed -n '2,26p' "$0"; exit 0 ;;
        *) die "unknown argument '$1' (try --help)" ;;
    esac
done

[ "$action" = list ] && { do_list; exit 0; }
[ "$action" = restore ] && { do_restore; exit $?; }

for g in $(printf '%s' "$groups" | tr ',' ' '); do
    [ "$g" = all ] && continue
    awk -F'\t' -v G="$g" '$1==G' "$LIST" | grep -q . || die "unknown group '$g' (try --list)"
done

need_device
components=$(components_for "$groups")
[ -n "$components" ] || die "no components matched $groups"

if [ "${dry:-0}" = 1 ]; then
    printf 'would disable:\n'
    printf '%s\n' "$components" | sed 's/^/  /'
    printf '\n%d component(s) in groups %s - nothing changed\n' \
        "$(printf '%s\n' "$components" | wc -l)" "$groups"
    exit 0
fi

ok=0; denied=0; : > "$STATE_FILE.tmp"
while IFS= read -r comp; do
    [ -n "$comp" ] || continue
    out=$(pm_do disable "$comp" 2>&1 | tr -d '\r' || true)
    case "$out" in
        *SecurityException*|*"Permission denial"*|*"not allowed"*|*Exception*)
            printf 'denied   %s\n' "$comp"; denied=$((denied + 1)) ;;
        *"new state"*|*isabled*)
            printf 'disabled %s\n' "$comp"
            printf '%s\n' "$comp" >> "$STATE_FILE.tmp"; ok=$((ok + 1)) ;;
        *)
            printf 'unknown  %s  [%s]\n' "$comp" "$out"; denied=$((denied + 1)) ;;
    esac
done <<< "$components"

if [ "$ok" -eq 0 ]; then
    rm -f "$STATE_FILE.tmp"
    die "every change was refused - this build does not let the shell change component state (ro.debuggable=0 here), so use a rooted build"
fi
cat "$STATE_FILE.tmp" >> "$STATE_FILE"
sort -u -o "$STATE_FILE" "$STATE_FILE"
rm -f "$STATE_FILE.tmp"
printf '\n%d disabled in groups %s, %d refused. Recorded in %s\n' "$ok" "$groups" "$denied" "$STATE_FILE"
)

cmd_integrity() (
  SCRIPT_NAME="device.sh integrity"
# Install or inspect the keybox that crDroid's built-in TrickyStore needs, without root.
#
# Why: on doha the vendor keymaster (android.hardware.keymaster@4.1-service-qti) answers
# every attested key generation with vendor error -10003, so no Google-rooted attestation
# chain exists and the Play Integrity API returns UNEVALUATED for every field regardless of
# PIF config (measured 2026-11-21). crDroid 13.2 ships TrickyStore, which detects the broken
# TEE and generates a chain signed by the keybox instead; with a keybox imported, KeyAttestation
# shows a complete chain ("Bootloader is locked", Keymaster 4.1, TrustedEnvironment).
#
# A keybox is a file of Google attestation keys. This kit never ships or downloads one: keys
# leak, Google revokes them in waves, and importing one is the user's own call. Supply your
# own file; crDroid's blog names places to look.
#
#   tools/integrity-setup.sh status            # device, GApps, PIF config, keybox, boot props
#   tools/integrity-setup.sh import keybox.xml # import + restart the GMS family
#   tools/integrity-setup.sh clear             # remove the keybox and prompt state, keep targets
#   tools/integrity-setup.sh check             # launch vvb2060 KeyAttestation to read the chain
#
# The import writes the same Settings.Secure key (spoof_trickystore_keybox) and target list
# that crDroid Settings > Misc > TrickyStore writes, so the GUI keeps working afterwards.
# A legacy target list written by older versions of this tool is deleted so crDroid's
# AxSpoofManagerService can seed its full default list; custom entries are preserved.
#
#   ADB      adb binary (default: adb)
#   KEYBOX   same as `import`'s file argument
set -euo pipefail

ADB=${ADB:-adb}
TARGETS_KEY=spoof_trickystore_target
KEYBOX_KEY=spoof_trickystore_keybox
PIF_KEY=spoof_pif_config
NEEDED_PROMPT_KEY=spoof_trickystore_needed_prompt
ATTEST_STATE_KEY=spoof_trickystore_attest_state
KA_PKG=io.github.vvb2060.keyattestation
DEFAULT_TARGETS="android
com.android.vending!
com.google.android.gsf!
com.google.android.gms!"
LEGACY_TARGETS="android
com.android.vending
com.google.android.gsf"
GMS_FAMILY="com.android.vending
com.google.android.gms
com.google.android.gsf
com.google.android.safetycore
com.google.android.rkpdapp
com.google.android.contactkeys"
TMP_WORK=

SCRIPT_NAME=integrity-setup
cleanup() { [ -z "$TMP_WORK" ] || rm -rf "$TMP_WORK"; }
trap cleanup EXIT

need_device() { need_adb_device; }
sh() { "$ADB" shell "$@"; }

has_pkg() { sh "pm list packages $1" 2>/dev/null | grep -q "package:$1"; }

# Reads a Settings.Secure string. `settings get` prints the literal `null` for an unset key.
get_setting() {
    sh "settings get secure $1" 2>/dev/null | tr -d '\r' | sed -e '/^[[:space:]]*$/d'
}

# One package per line, no surrounding whitespace or blank lines.
clean_list() {
    printf '%s\n' "$1" | tr -d '\r' \
        | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//' -e '/^$/d'
}

# Legacy state is an unset key, the bare `null` sentinel, or exactly the list older
# versions of this script wrote (`null` plus android/vending/gsf, in that order).
is_legacy_targets() {
    local raw=$1 norm
    norm=$(clean_list "$raw")
    if [ -z "$norm" ] || [ "$norm" = "null" ]; then
        return 0
    fi
    if [ "$norm" = "$LEGACY_TARGETS" ]; then
        return 0
    fi
    if [ "$norm" = "null
$LEGACY_TARGETS" ]; then
        return 0
    fi
    return 1
}

# Mode-aware exact match: `pkg`, `pkg?`, `pkg!` and `pkg-` all count, substrings never do.
target_present() {
    local list=$1 pkg=$2
    if [ -z "$list" ] || [ "$list" = "null" ]; then
        return 1
    fi
    printf '%s\n' "$list" | grep -Eqx -- "${pkg//./\\.}[?!-]?"
}

# Appends whichever defaults are absent. Existing lines, order and mode suffixes are kept;
# the literal `null` sentinel is never carried into a written list.
merge_default_targets() {
    local merged entry pkg
    merged=$(clean_list "$1" | grep -vx -- 'null' || true)
    # On doha, hardware Keymaster cannot mint an attestation leaf cert (-10003),
    # so bare GMS/Vending/GSF entries fail with keystore2 "No leaf certificate provided".
    # Upgrade bare entries to '!' (software cert-gen) while preserving explicit user modes.
    merged=$(printf '%s
' "$merged" | sed -E 's/^(com\.google\.android\.gms|com\.android\.vending|com\.google\.android\.gsf)$/\1!/')
    while IFS= read -r entry; do
        [ -n "$entry" ] || continue
        pkg=${entry%[?!-]}
        if ! target_present "$merged" "$pkg"; then
            if [ -n "$merged" ]; then
                merged="$merged
$entry"
            else
                merged=$entry
            fi
        fi
    done <<<"$DEFAULT_TARGETS"
    printf '%s' "$merged"
}

write_targets() {
    local value=$1 stored
    [ -n "$value" ] || die "refusing to write an empty target list"
    sh "settings put secure $TARGETS_KEY '$value'" >/dev/null
    stored=$(get_setting "$TARGETS_KEY")
    [ -n "$stored" ] && [ "$stored" != "null" ] \
        || die "target list did not land in Settings.Secure"
}

# Saves the keybox's consumers from stale state. Only installed packages are touched.
stop_gms_family() {
    local pkg
    while IFS= read -r pkg; do
        [ -n "$pkg" ] || continue
        if has_pkg "$pkg"; then
            sh "am force-stop $pkg" >/dev/null 2>&1 || true
        fi
    done <<<"$GMS_FAMILY"
}

# After import: either reseed the legacy tool-owned list or merge into a customized one.
ensure_target_list() {
    local current seeded i merged
    current=$(get_setting "$TARGETS_KEY")
    if is_legacy_targets "$current"; then
        sh "settings delete secure $TARGETS_KEY" >/dev/null
        seeded=
        for i in $(seq 1 10); do
            sleep 1
            seeded=$(get_setting "$TARGETS_KEY")
            if [ -n "$seeded" ] && [ "$seeded" != "null" ] \
                && target_present "$seeded" com.google.android.gms; then
                break
            fi
        done
        if [ -z "$seeded" ] || [ "$seeded" = "null" ] \
            || ! target_present "$seeded" com.google.android.gms; then
            die "TrickyStore did not seed default targets; open Settings > Misc > TrickyStore"
        fi
        current=$seeded
    fi
    merged=$(merge_default_targets "$current")
    if [ "$merged" != "$(clean_list "$current")" ]; then
        write_targets "$merged"
    fi
}

# Decoded XML must be complete: a truncated file must never reach `settings put`.
validate_keybox_xml() {
    local xml=$1 label=$2
    [ -s "$xml" ] || die "$label is empty"
    { grep -qi '<Keybox' "$xml" && grep -qi '</Keybox>' "$xml"; } \
        || die "$label is not a complete keybox (<Keybox> element missing or truncated)"
    { grep -qi '<PrivateKey' "$xml" && grep -qi '</PrivateKey>' "$xml"; } \
        || die "$label is not a complete keybox (<PrivateKey> element missing or truncated)"
    if command -v python3 >/dev/null 2>&1; then
        python3 -c 'import sys, xml.etree.ElementTree as ET; ET.parse(sys.argv[1])' "$xml" \
            || die "$label is not well-formed XML"
    fi
    if ! grep -qi 'algorithm="rsa"' "$xml"; then
        printf 'warning: %s has no RSA keypair (ECDSA-only keyboxes fail RSA attestation checks)\n' "$label" >&2
    fi
    if ! grep -qi 'algorithm="ecdsa"' "$xml"; then
        printf 'warning: %s has no ECDSA keypair (RSA-only keyboxes fail ECDSA attestation checks)\n' "$label" >&2
    fi
}

# TrickyStoreService logs its own parse verdict; surface it instead of hiding a bad keybox.
report_ts_parse_failures() {
    local hits
    hits=$(sh 'logcat -d -s TrickyStoreService' 2>/dev/null | tr -d '\r' \
        | grep -iE 'parse|malformed|invalid|fail|error' | tail -n 5 || true)
    if [ -n "$hits" ]; then
        printf 'TrickyStoreService reported a keybox problem:\n%s\n' "$hits" >&2
    fi
}

cmd_status() {
    need_device
    printf 'device          %s\n' "$(sh getprop ro.product.device | tr -d '\r')"
    printf 'build           %s (%s)\n' "$(sh getprop ro.build.display.id | tr -d '\r')" \
        "$(sh getprop ro.build.date.utc | tr -d '\r')"
    printf 'gms/vending     '
    if has_pkg com.google.android.gms && has_pkg com.android.vending; then
        printf 'installed\n'
    else
        printf 'MISSING - Play Integrity is inert without them\n'
    fi
    printf 'verified boot   state=%s locked=%s (kernel cmdline: %s)\n' \
        "$(sh getprop ro.boot.verifiedbootstate | tr -d '\r')" \
        "$(sh getprop ro.boot.flash.locked | tr -d '\r')" \
        "$(sh cat /proc/cmdline | tr ' ' '\n' | sed -n 's/^androidboot.verifiedbootstate=//p' | tr -d '\r')"
    local pif kb targets
    pif=$(get_setting "$PIF_KEY")
    printf 'PIF config      '
    if [ -n "$pif" ] && [ "$pif" != "null" ]; then
        printf 'loaded (%s)\n' "$(printf '%s' "$pif" \
            | sed -n 's/.*"FINGERPRINT": *"\([^"]*\)".*/\1/p')"
    else
        printf 'none - crDroid Settings > Misc > Play Integrity Fix\n'
    fi
    kb=$(get_setting "$KEYBOX_KEY")
    printf 'keybox          '
    if [ -n "$kb" ] && [ "$kb" != "null" ]; then
        printf 'installed (%s chars base64)\n' "${#kb}"
    else
        printf 'NONE - the built-in feature has nothing to sign with\n'
    fi
    targets=$(get_setting "$TARGETS_KEY")
    if [ -n "$targets" ] && [ "$targets" != "null" ]; then
        targets=$(clean_list "$targets" | grep -vx -- 'null' || true)
    fi
    printf 'targets         '
    case "$targets" in
        ""|null) printf 'unset - import seeds the crDroid default list\n' ;;
        *) printf '%s\n' "$targets" | paste -sd, - ;;
    esac
    printf 'KeyAttestation  '
    has_pkg "$KA_PKG" && printf 'installed\n' || printf 'not installed\n'
}

cmd_import() {
    need_device
    local file=${1:-${KEYBOX:-}}
    [ -n "$file" ] || die "usage: integrity-setup.sh import <keybox.xml>"
    [ -r "$file" ] || die "cannot read $file"

    TMP_WORK=$(mktemp -d) || die "cannot create a temporary directory"
    local xml=$file
    if ! grep -q '<' "$file"; then
        # Base64 input: decode one layer, then re-encode canonically below.
        local b64=$TMP_WORK/input.b64
        tr -d '[:space:]' <"$file" >"$b64"
        [ -s "$b64" ] || die "$file is empty"
        if ! base64 -d "$b64" >"$TMP_WORK/keybox.xml" 2>/dev/null; then
            die "$file is not valid base64"
        fi
        xml=$TMP_WORK/keybox.xml
    fi
    validate_keybox_xml "$xml" "$file"

    # Exactly one layer of contiguous base64, whatever the input wrapping was.
    local payload
    payload=$(base64 -w0 <"$xml")
    [ -n "$payload" ] || die "$file produced an empty payload"
    case "$payload" in
        *[!A-Za-z0-9+/=]*) die "$file produced an unsafe base64 payload" ;;
    esac

    sh "settings put secure $KEYBOX_KEY '$payload'"
    local stored
    stored=$(get_setting "$KEYBOX_KEY")
    [ -n "$stored" ] && [ "$stored" != "null" ] \
        || die "keybox did not land in Settings.Secure"

    ensure_target_list
    stop_gms_family
    report_ts_parse_failures

    printf 'imported %s\n' "$file"
    printf 'targets:  %s\n' "$(get_setting "$TARGETS_KEY" | paste -sd, -)"
    printf 'next:     tools/integrity-setup.sh check\n'
}

cmd_clear() {
    need_device
    sh "settings delete secure $KEYBOX_KEY" >/dev/null
    sh "settings delete secure $NEEDED_PROMPT_KEY" >/dev/null
    sh "settings delete secure $ATTEST_STATE_KEY" >/dev/null
    stop_gms_family
    printf 'keybox and prompt state removed (target list kept)\n'
}

cmd_check() {
    need_device
    if has_pkg "$KA_PKG"; then
        # TrickyStore only rewrites attestation for packages on the target list, so the
        # checker has to be on it for the chain to be visible. Any existing mode wins.
        local cur merged
        cur=$(get_setting "$TARGETS_KEY")
        case "$cur" in
            ""|null) cur= ;;
            *) cur=$(clean_list "$cur") ;;
        esac
        if ! target_present "$cur" "$KA_PKG"; then
            if [ -n "$cur" ]; then
                cur="$cur
$KA_PKG?"
            else
                cur="$KA_PKG?"
            fi
            merged=$(merge_default_targets "$cur")
            write_targets "$merged"
            printf 'added %s? to the TrickyStore target list\n' "$KA_PKG"
        fi
        sh "am force-stop $KA_PKG" >/dev/null 2>&1 || true
        local out
        if ! out=$(sh "am start -W -n $KA_PKG/.home.HomeActivity" 2>&1); then
            die "could not launch $KA_PKG (am start failed)"
        fi
        case "$out" in
            *"Status: ok"*) ;;
            *) die "could not launch $KA_PKG: $(printf '%s' "$out" | tr '\n' ' ')" ;;
        esac
        printf '%s\n' 'KeyAttestation opened: a full chain with "Bootloader is locked" means the keybox works;'
        printf '%s\n' '-10003 means no keybox is installed (or it failed to parse).'
    else
        printf '%s is not installed; its APK is on github.com/vvb2060/KeyAttestation\n' "$KA_PKG"
    fi
}

case "${1:-status}" in
    status) cmd_status ;;
    import) shift; cmd_import "$@" ;;
    clear)  cmd_clear ;;
    check)  cmd_check ;;
    -h|--help) sed -n '2,26p' "$0" ;;
    *) die "unknown command '$1' (status|import|clear|check)" ;;
esac
)

cmd_trace() (
  SCRIPT_NAME="device.sh trace"
# Capture what an app actually does when it fails: its own log lines, the
# system's complaints about it, a screenshot, and the activity stack.
#
#   ./tools/app-trace.sh com.anthropic.claude            # launch and watch 25 s
#   ./tools/app-trace.sh com.anthropic.claude 60         # watch longer
#   ./tools/app-trace.sh com.anthropic.claude 30 --no-launch   # it is already open
#
# Writes ./app-trace/<pkg>-<timestamp>/ with logcat.txt, system.txt,
# screenshot.png, window.txt, props.txt and a summary.txt. Everything is plain
# text so it can be read (or handed to bugreport-scan.py) afterwards.
set -euo pipefail

pkg=${1:?usage: app-trace.sh <package> [seconds] [--no-launch]}
secs=${2:-25}
launch=1
[ "${3:-}" = "--no-launch" ] && launch=0

command -v adb >/dev/null || { echo "adb not in PATH" >&2; exit 1; }
[ "$(adb get-state 2>/dev/null)" = device ] || { echo "no device: connect it and allow USB debugging" >&2; exit 1; }

out=app-trace/$pkg-$(date +%Y%m%d-%H%M%S)
mkdir -p "$out"

adb shell pm path "$pkg" >/dev/null 2>&1 || { echo "$pkg is not installed" >&2; exit 1; }

# A fresh buffer, so the trace only holds this run.
adb logcat -c 2>/dev/null || true
if [ "$launch" = 1 ]; then
    adb shell monkey -p "$pkg" -c android.intent.category.LAUNCHER 1 >/dev/null 2>&1 ||
        adb shell am start "$(adb shell cmd package resolve-activity --brief "$pkg" | tail -1)" >/dev/null
fi

sleep "$secs"

pid=$(adb shell pidof "$pkg" 2>/dev/null | tr -d '\r')
{
    echo "package: $pkg"
    echo "pid: ${pid:-<not running>}"
    echo "captured: $(date -u +%FT%TZ)"
    echo
    echo "activity stack:"; adb shell dumpsys activity activities 2>/dev/null | grep -E "topResumedActivity|mResumedActivity|Hist #0" | head -5
    echo
    echo "process state:"; adb shell dumpsys activity processes 2>/dev/null | grep -A2 -E "ProcessRecord.*$pkg" | head -6
} > "$out/summary.txt"

adb logcat -d > "$out/logcat.txt" 2>/dev/null || true
# Everything the app itself logged, plus every system line that names it.
{
    [ -n "$pid" ] && adb logcat -d --pid="$pid" 2>/dev/null || true
    grep -a "$pkg" "$out/logcat.txt" || true
} | sort -u > "$out/system.txt"

adb exec-out screencap -p > "$out/screenshot.png" 2>/dev/null || rm -f "$out/screenshot.png"
adb shell dumpsys window 2>/dev/null | grep -E "mCurrentFocus|mFocusedApp" > "$out/window.txt" || true
adb shell getprop > "$out/props.txt" 2>/dev/null || true

echo "captured ${secs}s of $pkg into $out"
echo "  summary.txt     pid and activity state"
echo "  system.txt      the app's own log plus system lines naming it"
echo "  screenshot.png  what was on screen (if the app rendered)"
echo
echo "next: grep -iE 'fatal|exception|error|anr|integrity|webview|ssl' $out/system.txt | head -40"
)

cmd_dexopt() (
  SCRIPT_NAME="device.sh dexopt"
# Compile every installed package ahead of time, the way the Infamick script's
# "Boost Performance" entry does.
#
# What it runs: `cmd package compile -m speed-profile -a`. That is the same pass
# Android performs while charging+idle (bg-dexopt-job), so on a settled device it
# has nothing left to do; it earns its keep right after a flash or a big app update.
#
# Do not use `-m speed` here: measured on this phone, full AOT made warm reloads
# slower (2060/3123/2512/2769 ms -> 2655/2464/4359/5972 ms) and did not keep a
# single extra app resident. See docs/OPTIMIZATION.md.
#
# Usage: tools/dexopt-all.sh [-m speed-profile|verify] [--wait]
#   --wait   wait for the device to finish and keep printing progress every 30 s
set -euo pipefail

ADB=${ADB:-adb}
MODE=speed-profile
WAIT=0
while [ $# -gt 0 ]; do
    case "$1" in
        -m|--mode) MODE=${2:?missing mode}; shift 2 ;;
        --wait) WAIT=1; shift ;;
        -h|--help) sed -n '2,16p' "$0"; exit 0 ;;
        *) printf 'dexopt-all: unknown argument %s\n' "$1" >&2; exit 1 ;;
    esac
done

case "$MODE" in
    speed-profile|verify|speed) ;;
    *) printf 'dexopt-all: unsupported mode %s\n' "$MODE" >&2; exit 1 ;;
esac
if [ "$MODE" = speed ]; then
    printf 'dexopt-all: -m speed is measured to regress warm reloads on this device; continuing anyway\n' >&2
fi

"$ADB" get-state >/dev/null 2>&1 || { printf 'dexopt-all: no device over adb\n' >&2; exit 1; }

printf 'compiling all packages with -m %s ...\n' "$MODE"
t0=$(date +%s)
if [ "$WAIT" = 1 ]; then
    "$ADB" shell "cmd package compile -m $MODE -a" &
    pid=$!
    while kill -0 "$pid" 2>/dev/null; do
        sleep 30
        printf '  %ss elapsed, packages still compiling: %s\n' \
            "$(( $(date +%s) - t0 ))" \
            "$("$ADB" shell 'ps -A | grep -c dex2oat' 2>/dev/null | tr -d '\r' || echo '?')"
    done
    wait "$pid" || { printf 'dexopt-all: compile failed\n' >&2; exit 1; }
else
    "$ADB" shell "cmd package compile -m $MODE -a" || { printf 'dexopt-all: compile failed\n' >&2; exit 1; }
fi
printf 'done in %ss\n' "$(( $(date +%s) - t0 ))"
)


cmd_mainline_flash() (
# Safe dual-slot installer / updater / rollback for crDroid 13.2 + Linux 7.4 Mainline
# on Motorola Moto G8 Plus (doha). Auto-detects the active slot and installs mainline
# to the INACTIVE slot so your working 4.14 erofs ROM on the active slot stays untouched.
#
# Usage:
#   tools/device.sh mainline-flash dump-fw-hashes [OUT_FILE]
#   tools/device.sh mainline-flash verify-fw-hashes [FILE]
#   tools/device.sh mainline-flash install [--go] [--fw-hashes FILE] <image-dir>
#   tools/device.sh mainline-flash update  [--go] [--fw-hashes FILE] <image-dir>
#   tools/device.sh mainline-flash return  [--go]
set -euo pipefail

ADB=${ADB:-adb}
FASTBOOT=${FASTBOOT:-fastboot}
DEFAULT_HASH_FILE="${HOME}/.config/doha-fw-hashes.sha256"

ml_die() { printf 'mainline-flash: %s\n' "$*" >&2; exit 1; }

other_slot() {
  case "$1" in
    a) echo b ;;
    b) echo a ;;
    *) ml_die "invalid slot: '$1'" ;;
  esac
}

ml_usage() {
  cat <<'EOF'
Usage:
  tools/device.sh mainline-flash dump-fw-hashes [OUT_FILE]
      (on rooted ROM via ADB) Hash all _a/_b firmware partitions and verify A == B.
  tools/device.sh mainline-flash verify-fw-hashes [FILE]
      Verify an existing firmware hash dump has >= 5 matching A == B pairs and 0 diffs.
  tools/device.sh mainline-flash install [--go] [--fw-hashes FILE] <image-dir>
      Dry-run by default. With --go: verifies doha + battery >=3900mV + FW A==B,
      flashes mainline to the INACTIVE slot (keeping your active erofs slot untouched),
      erases userdata, and switches active slot to the newly flashed slot.
  tools/device.sh mainline-flash update [--go] [--fw-hashes FILE] <image-dir>
      Update the CURRENTLY ACTIVE mainline slot WITHOUT wiping /data.
  tools/device.sh mainline-flash return [--go]
      Roll back to the OTHER slot (your erofs ROM): erases userdata, switches active slot, reboots.
EOF
}

verify_fw_hashes_file() {
  local f=${1:-$DEFAULT_HASH_FILE}
  [ -r "$f" ] || ml_die "firmware hash file not found: $f (run: tools/device.sh mainline-flash dump-fw-hashes while booted on your erofs ROM)"
  local res pairs bad
  res=$(awk '
    NF>=2 && length($1)==64 && $1 ~ /^[0-9a-fA-F]+$/ {
      p=$2; sub(/^.*\//, "", p)
      if (p ~ /_[ab]$/) {
        b=substr(p, 1, length(p)-2)
        sl=substr(p, length(p))
        if (b=="boot" || b=="dtbo" || b=="vbmeta" || b=="system" || b=="vendor" || b=="product" || b=="system_ext") next
        h[b,sl]=tolower($1); names[b]=1
      }
    }
    END {
      pairs=0; bad=0
      for (b in names) {
        if ((b,"a") in h && (b,"b") in h) {
          pairs++
          if (h[b,"a"] != h[b,"b"]) { print "DIFF: " b "_a != " b "_b" > "/dev/stderr"; bad++ }
        } else {
          print "UNPAIRED: " b > "/dev/stderr"; bad++
        }
      }
      print pairs, bad
    }' "$f") || ml_die "failed to parse $f"
  read -r pairs bad <<< "$res"
  [ "${pairs:-0}" -ge 5 ] || ml_die "only ${pairs:-0} A/B firmware pairs in $f (need >= 5)"
  [ "${bad:-1}" -eq 0 ] || ml_die "Slot A and Slot B firmware DIFFER or are unpaired ($bad issue(s)) — DO NOT switch slots until both slots have identical stock firmware!"
  printf '[OK]   firmware hashes verified: %d A/B pairs identical (%s)\n' "$pairs" "$f"
}

check_image_dir() {
  local d=$1 target=${2:-}
  [ -d "$d" ] || ml_die "image dir not found: $d"
  local f
  for f in boot.img super_system.img super_vendor.img; do
    [ -r "$d/$f" ] || ml_die "missing required image: $d/$f"
  done
  local cmdline_words
  cmdline_words=$(head -c 2048 "$d/boot.img" | tr -c '[:graph:]' '\n' | grep -a '^androidboot\.' || true)
  if grep -q '^androidboot\.doha\.timeout=' <<< "$cmdline_words"; then
    ml_die "$d/boot.img has androidboot.doha.timeout (bring-up timer) — rebuild with SELINUX_NO_RETURN=1 and no timeout before persistent install"
  fi
  if [ -n "$target" ]; then
    local other
    other=$(other_slot "$target")
    if grep -qx "androidboot\\.slot_suffix=_${other}" <<< "$cmdline_words"; then
      ml_die "$d/boot.img hardcodes androidboot.slot_suffix=_${other}, which conflicts with target slot _${target}"
    fi
  fi
}

fb_getvar() {
  "$FASTBOOT" getvar "$1" 2>&1 | sed -n "s/^$1: *//p" | tr -d '\r' | head -1
}

check_fastboot_doha() {
  "$FASTBOOT" devices 2>/dev/null | grep -q '[[:space:]]fastboot' || ml_die "no device detected in fastboot mode"
  local prod
  prod=$(fb_getvar product)
  case "$prod" in
    doha|doha_*) ;;
    *) ml_die "refusing: connected fastboot product is '${prod:-unknown}', expected doha" ;;
  esac
}

check_battery_mv() {
  local min_mv=${1:-3900}
  local raw mv
  raw=$(fb_getvar battery-voltage)
  mv=$(printf '%s' "$raw" | sed -nE 's/^([0-9]+).*/\1/p')
  if [ -n "$mv" ] && [ "$mv" -lt 10 ]; then
    mv=$(awk -v r="$raw" 'BEGIN{ sub(/[^0-9.].*/,"",r); printf "%d", r*1000 }')
  fi
  [ -n "${mv:-}" ] || ml_die "could not read fastboot battery-voltage (got '${raw:-empty}')"
  [ "$mv" -ge "$min_mv" ] || ml_die "battery voltage ${mv} mV < ${min_mv} mV minimum — charge phone first"
  printf '[OK]   battery-voltage: %s mV (>= %s mV)\n' "$mv" "$min_mv"
}

confirm_phrase() {
  local prompt=$1 phrase=$2 ans=""
  [ -t 0 ] || ml_die "interactive terminal required to confirm: $prompt"
  printf '\nAbout to %s\nType "%s" to continue: ' "$prompt" "$phrase"
  read -r ans
  [ "$ans" = "$phrase" ] || ml_die "aborted (confirmation did not match)"
}

set_active_safe() {
  local slot=$1 out
  out=$("$FASTBOOT" set_active "$slot" 2>&1) || ml_die "fastboot set_active $slot failed: $out"
  printf '%s\n' "$out"
  if grep -qi "risk of bricking" <<< "$out"; then
    ml_die "bootloader warned 'risk of bricking HW' — STOPPING IMMEDIATELY"
  fi
  local cur
  cur=$(fb_getvar current-slot)
  [ "$cur" = "$slot" ] || ml_die "expected current-slot=$slot after set_active, got '${cur:-unknown}'"
}

sub=${1:-}
[ -n "$sub" ] || { ml_usage; exit 0; }
shift

case "$sub" in
  -h|--help|help)
    ml_usage
    exit 0
    ;;
  dump-fw-hashes)
    out="${1:-$DEFAULT_HASH_FILE}"
    "$ADB" get-state >/dev/null 2>&1 || ml_die "no adb device connected (boot into your erofs ROM first)"
    "$ADB" root >/dev/null 2>&1 || true
    sleep 1
    mkdir -p "$(dirname "$out")"
    echo "Hashing all A/B firmware partitions on device (this takes ~15-30s)..."
    _hash_script='
      BYNAME=""
      for d in /dev/block/by-name /dev/block/bootdevice/by-name /dev/block/platform/soc/*.sdhci/by-name /dev/block/platform/soc*/*.mmc/by-name /dev/block/platform/*/by-name; do
        if [ -d "$d" ] && ls "$d"/*_a >/dev/null 2>&1; then
          BYNAME="$d"
          break
        fi
      done
      if [ -z "$BYNAME" ]; then
        echo "NO_BYNAME_DIR" >&2
        exit 2
      fi
      for p in "$BYNAME"/*_a "$BYNAME"/*_b; do
        [ -e "$p" ] || continue
        n=${p##*/}
        b=${n%_[ab]}
        case "$b" in
          boot|dtbo|vbmeta|system|vendor|product|system_ext|userdata|super|metadata|misc|cache) continue ;;
        esac
        sha256sum "$p"
      done
    '
    if [ "$("$ADB" shell id -u </dev/null 2>/dev/null | tr -d "\r")" = "0" ]; then
      "$ADB" shell "$_hash_script" </dev/null | tr -d '\r' > "$out.tmp" || { rm -f "$out.tmp"; ml_die "failed to read firmware partitions"; }
    else
      "$ADB" shell "su -c '$_hash_script'" </dev/null | tr -d '\r' > "$out.tmp" || { rm -f "$out.tmp"; ml_die "failed to read firmware partitions (ensure adb root, Recovery ADB, or Magisk root is active)"; }
    fi
    mv -f "$out.tmp" "$out"
    verify_fw_hashes_file "$out"
    ;;
  verify-fw-hashes)
    verify_fw_hashes_file "${1:-$DEFAULT_HASH_FILE}"
    ;;
  install|update)
    go=0 fwhash="$DEFAULT_HASH_FILE" dir=""
    while [ $# -gt 0 ]; do
      case "$1" in
        --go) go=1; shift ;;
        --fw-hashes) fwhash="${2:?missing --fw-hashes FILE}"; shift 2 ;;
        -h|--help) ml_usage; exit 0 ;;
        -*) ml_die "unknown flag: $1" ;;
        *) dir="$1"; shift ;;
      esac
    done
    [ -n "$dir" ] || ml_die "usage: tools/device.sh mainline-flash $sub [--go] [--fw-hashes FILE] <image-dir>"
    check_image_dir "$dir"
    echo "== Plan ($sub): $dir =="
    sha256sum "$dir/boot.img" "$dir/super_system.img" "$dir/super_vendor.img"
    if [ "$sub" = install ]; then
      echo "  1. detect active slot (<cur>) -> target INACTIVE slot (<other>)"
      echo "  2. verify product=doha, battery>=3900mV, FW hashes A==B"
      echo "  3. fastboot erase userdata"
      echo "  4. fastboot flash system_<other> $dir/super_system.img"
      echo "  5. fastboot flash vendor_<other> $dir/super_vendor.img"
      echo "  6. fastboot flash boot_<other>   $dir/boot.img"
      echo "  7. fastboot set_active <other> && fastboot reboot"
    else
      echo "  1. detect active mainline slot (<cur>)"
      echo "  2. verify product=doha, battery>=3750mV, FW hashes A==B"
      echo "  3. fastboot flash system_<cur> $dir/super_system.img  (userdata KEPT)"
      echo "  4. fastboot flash vendor_<cur> $dir/super_vendor.img"
      echo "  5. fastboot flash boot_<cur>   $dir/boot.img"
      echo "  6. fastboot reboot"
    fi
    if [ "$go" != 1 ]; then
      echo
      echo "Dry run complete (nothing written). Re-run with --go to flash."
      exit 0
    fi
    check_fastboot_doha
    if [ -r "$fwhash" ]; then
      verify_fw_hashes_file "$fwhash"
    else
      sa=$(fb_getvar "slot-successful:a"); sb=$(fb_getvar "slot-successful:b")
      ua=$(fb_getvar "slot-unbootable:a"); ub=$(fb_getvar "slot-unbootable:b")
      if [ "$sa" = "yes" ] && [ "$sb" = "yes" ] && [ "$ua" = "no" ] && [ "$ub" = "no" ]; then
        printf '[OK]   fastboot confirms both slots A & B are already bootable (slot-successful: a=%s, b=%s; unbootable: a=%s, b=%s)\n' "$sa" "$sb" "$ua" "$ub"
      else
        verify_fw_hashes_file "$fwhash"
      fi
    fi
    cur=$(fb_getvar current-slot)
    case "$cur" in a|b) ;; *) ml_die "could not determine current-slot (got '${cur:-empty}')" ;; esac
    if [ "$sub" = install ]; then
      target=$(other_slot "$cur")
      check_image_dir "$dir" "$target"
      check_battery_mv 3900
      printf '[OK]   active slot is _%s (untouched) -> installing mainline to INACTIVE slot _%s\n' "$cur" "$target"
    else
      target="$cur"
      check_image_dir "$dir" "$target"
      check_battery_mv 3750
      printf '[OK]   updating active mainline slot _%s (userdata kept)\n' "$target"
    fi
    bsize_hex=$(fb_getvar "partition-size:boot_${target}")
    if [[ "$bsize_hex" =~ ^0x[0-9a-fA-F]+$ ]]; then
      bsize=$((bsize_hex))
      fsize=$(stat -c %s "$dir/boot.img")
      [ "$fsize" -le "$bsize" ] || ml_die "boot.img ($fsize B) exceeds boot_${target} ($bsize B)"
    fi
    if [ "$sub" = install ]; then
      confirm_phrase "ERASE USERDATA and flash mainline images to INACTIVE slot _${target} (keeping _${cur} untouched)" "FLASH SLOT ${target^^}"
      "$FASTBOOT" erase userdata || ml_die "erase userdata failed (slot _${cur} untouched)"
    else
      confirm_phrase "update active mainline slot _${target} (userdata kept)" "UPDATE SLOT ${target^^}"
    fi
    "$FASTBOOT" flash "system_${target}" "$dir/super_system.img" || ml_die "flash system_${target} failed"
    "$FASTBOOT" flash "vendor_${target}" "$dir/super_vendor.img" || ml_die "flash vendor_${target} failed"
    "$FASTBOOT" flash "boot_${target}"   "$dir/boot.img"         || ml_die "flash boot_${target} failed"
    if [ "$sub" = install ]; then
      [ "$(fb_getvar current-slot)" = "$cur" ] || ml_die "unexpected slot change after flashing — stopping"
      confirm_phrase "switch active slot from _${cur} to _${target} (GPT slot bits)" "SWITCH TO ${target^^}"
      set_active_safe "$target"
    fi
    "$FASTBOOT" reboot
    echo "[OK]   rebooted into mainline on slot _${target}."
    ;;
  return)
    go=0
    [ "${1:-}" = "--go" ] && go=1
    echo "== Plan (return to other slot) =="
    echo "  1. verify product=doha & detect current slot (<cur> -> <other>)"
    echo "  2. fastboot erase userdata"
    echo "  3. fastboot set_active <other> && fastboot reboot"
    if [ "$go" != 1 ]; then
      echo
      echo "Dry run complete (nothing written). Re-run with --go to switch back."
      exit 0
    fi
    check_fastboot_doha
    cur=$(fb_getvar current-slot)
    target=$(other_slot "$cur")
    confirm_phrase "ERASE USERDATA and switch back from slot _${cur} to slot _${target}" "RETURN TO ${target^^}"
    "$FASTBOOT" erase userdata || ml_die "erase userdata failed"
    set_active_safe "$target"
    "$FASTBOOT" reboot
    echo "[OK]   rebooted into slot _${target}."
    ;;
  *)
    ml_die "unknown subcommand: $sub (try: tools/device.sh mainline-flash --help)"
    ;;
esac
)


cmd_mainline_verify() (
# Read-only on-device hardware verification suite for crDroid 13.2 + Linux 7.4 Mainline
# on Moto G8 Plus (doha). Runs over ADB and checks every subsystem in one pass.
#
# Usage: tools/device.sh mainline-verify
set -euo pipefail
ADB=${ADB:-adb}
if [ "${1:-}" = "-h" ] || [ "${1:-}" = "--help" ]; then
  echo "Usage: tools/device.sh mainline-verify"
  echo "  Read-only hardware verification of a booted mainline ROM over ADB:"
  echo "  kernel/slot/SELinux, cameras (S5K2X5/S5KGM1 + GPU ISP), PMI632 charger,"
  echo "  CS35L41 speaker protection, WCD9370 headphone jack, NFC, microSD, ALS, FPC, modem."
  exit 0
fi

"$ADB" get-state >/dev/null 2>&1 || { echo "mainline-verify: no adb device connected" >&2; exit 1; }
"$ADB" root >/dev/null 2>&1 || true
sleep 1

"$ADB" shell '
G="\033[32mPASS\033[0m"; Y="\033[33mWARN\033[0m"; R="\033[31mFAIL\033[0m"
row() { printf "  %-20s [%b] %s\n" "$1" "$2" "$3"; }

echo "=== Moto G8 Plus (doha) Mainline Hardware Check ==="
kver=$(uname -r)
slot=$(getprop ro.boot.slot_suffix)
sel=$(getenforce 2>/dev/null || echo unknown)
case "$kver" in
  7.*|6.*) row "Kernel / Slot" "$G" "$kver (slot ${slot:-?}, SELinux=$sel)" ;;
  *)       row "Kernel / Slot" "$Y" "$kver (not mainline 7.x; slot ${slot:-?}, SELinux=$sel)" ;;
esac

cam_en=$(getprop persist.vendor.doha.camera)
cam_gpu=$(getprop persist.vendor.doha.camera.gpu_isp)
s2x5=$(ls -d /sys/bus/i2c/drivers/s5k2x5/*-0010 2>/dev/null | head -1)
sgm1=$(ls -d /sys/bus/i2c/drivers/s5kgm1/*-0010 2>/dev/null | head -1)
if [ -n "$s2x5" ] && [ -n "$sgm1" ]; then
  row "Cameras" "$G" "front(s5k2x5) + rear(s5kgm1) bound (prop=${cam_en:-?}, gpu_isp=${cam_gpu:-0})"
elif [ -n "$s2x5" ] || [ -n "$sgm1" ]; then
  row "Cameras" "$Y" "partial: s5k2x5=${s2x5:+ok} s5kgm1=${sgm1:+ok} (prop=${cam_en:-?})"
else
  row "Cameras" "$R" "no sensor bound (prop=${cam_en:-0}; rebuild with camera auto-extract)"
fi

bat=""
for _b in /sys/class/power_supply/pmi632-battery /sys/class/power_supply/battery; do
  [ -d "$_b" ] && { bat="$_b"; break; }
done
if [ -n "$bat" ]; then
  st=$(cat "$bat/status" 2>/dev/null)
  cap=$(cat "$bat/capacity" 2>/dev/null)
  uv=$(cat "$bat/voltage_now" 2>/dev/null)
  ua=$(cat "$bat/current_now" 2>/dev/null)
  tp=$(cat "$bat/temp" 2>/dev/null)
  wc=$(cat /sys/module/qcom_pmi632_charger/parameters/wall_charge 2>/dev/null || echo "?")
  row "PMI632 Charger" "$G" "${st:-?} ${cap:-?}% $(( ${uv:-0} / 1000 ))mV $(( ${ua:-0} / 1000 ))mA temp=$(( ${tp:-0} / 10 )).$(( ${tp:-0} % 10 ))C wall_charge=$wc"
else
  row "PMI632 Charger" "$R" "/sys/class/power_supply/pmi632-battery (or battery) missing"
fi

if dmesg 2>/dev/null | grep -qi "cs35l41.*firmware\|cs35l41.*DSP"; then
  row "Speaker (CS35L41)" "$G" "firmware loaded (test volume gradually)"
elif ls /sys/bus/spi/drivers/cs35l41*/* 2>/dev/null | grep -q spi; then
  row "Speaker (CS35L41)" "$Y" "amp bound (check dmesg for protection firmware)"
else
  row "Speaker (CS35L41)" "$Y" "status unreadable without root dmesg"
fi

jack=$(cat /sys/class/extcon/*/state 2>/dev/null | grep -i HEADPHONE | head -1 || true)
if [ -n "$jack" ]; then
  row "Headphone Jack" "$G" "$jack"
else
  row "Headphone Jack" "$Y" "codec present (plug headset to verify extcon state)"
fi

if [ -e /dev/nq-nci ]; then
  row "NFC (/dev/nq-nci)" "$G" "device node present (tap a tag to verify read)"
else
  row "NFC (/dev/nq-nci)" "$Y" "/dev/nq-nci not present"
fi

if [ -b /dev/block/mmcblk1 ]; then
  row "microSD" "$G" "/dev/block/mmcblk1 detected"
else
  row "microSD" "$Y" "no card detected (or slot empty)"
fi

als=$(dumpsys sensorservice 2>/dev/null | grep -i "Light" | head -1 | cut -c1-60 || true)
if [ -n "$als" ]; then
  row "Light Sensor" "$G" "$als"
else
  row "Light Sensor" "$Y" "ALS not listed in sensorservice"
fi

fps=$(getprop ro.vendor.hw.fps_id)
if [ -d /sys/bus/platform/drivers/fpc1020-tee ]; then
  row "Fingerprint HW" "$Y" "fpc1020-tee sideband present (fps_id=${fps:-?}; enrollment needs TrustZone)"
else
  row "Fingerprint HW" "$Y" "no mainline HAL yet (fps_id=${fps:-?})"
fi

op=$(getprop gsm.sim.operator.alpha)
wifi=$(ip -o -4 addr show wlan0 2>/dev/null | awk "{print \$4}" | head -1)
row "Modem / Wi-Fi" "$G" "SIM=${op:-none} wlan0=${wifi:-down}"
' </dev/null
)


cmd_mainline_tune() (
# Safe runtime toggles for gated mainline features on Moto G8 Plus (doha).
# Usage:
#   tools/device.sh mainline-tune wall-charge on|off
#   tools/device.sh mainline-tune gpu-isp     on|off
#   tools/device.sh mainline-tune rear-cam    on|off
set -euo pipefail
ADB=${ADB:-adb}
sub=${1:-}; val=${2:-}
if [ -z "$sub" ] || [ "$sub" = "-h" ] || [ "$sub" = "--help" ]; then
  cat <<'EOF'
Usage:
  tools/device.sh mainline-tune wall-charge on|off   Toggle 1.5A wall charging (attended use only!)
  tools/device.sh mainline-tune gpu-isp     on|off   Toggle GPU ISP + color matrix and restart camera HAL
  tools/device.sh mainline-tune rear-cam    on|off   Toggle rear main S5KGM1 camera (takes effect on reboot)
EOF
  exit 0
fi
case "$val" in
  on|1)  num=1 ;;
  off|0) num=0 ;;
  *) echo "mainline-tune: expected on|off (got '${val:-empty}')" >&2; exit 2 ;;
esac
"$ADB" get-state >/dev/null 2>&1 || { echo "mainline-tune: no adb device connected" >&2; exit 1; }
"$ADB" root >/dev/null 2>&1 || true
sleep 1

case "$sub" in
  wall-charge)
    "$ADB" shell "echo $num > /sys/module/qcom_pmi632_charger/parameters/wall_charge &&
      cat /sys/module/qcom_pmi632_charger/parameters/wall_charge &&
      b=/sys/class/power_supply/pmi632-battery; [ -d \$b ] || b=/sys/class/power_supply/battery; cat \$b/status \$b/voltage_now \$b/current_now \$b/temp" </dev/null
    ;;
  gpu-isp)
    "$ADB" shell "setprop persist.vendor.doha.camera.gpu_isp $num &&
      stop vendor.camera-provider-2-7-libcamera 2>/dev/null || true;
      killall android.hardware.camera.provider-V1-libcamera-service 2>/dev/null || true;
      echo gpu_isp=$(getprop persist.vendor.doha.camera.gpu_isp)" </dev/null
    ;;
  rear-cam)
    "$ADB" shell "setprop persist.vendor.doha.camera.rear $num && echo rear_cam=$(getprop persist.vendor.doha.camera.rear) (reboot to apply)" </dev/null
    ;;
  *)
    echo "mainline-tune: unknown target '$sub' (use wall-charge, gpu-isp, or rear-cam)" >&2
    exit 2
    ;;
esac
)

case "${1:-}" in
  flash)          shift; cmd_flash "$@" ;;
  check)          shift; cmd_check "$@" ;;
  perf)           shift; cmd_perf "$@" ;;
  multitask)      shift; cmd_multitask "$@" ;;
  gms-trim)       shift; cmd_gms_trim "$@" ;;
  integrity)      shift; cmd_integrity "$@" ;;
  trace)          shift; cmd_trace "$@" ;;
  dexopt)         shift; cmd_dexopt "$@" ;;
  mainline-flash) shift; cmd_mainline_flash "$@" ;;
  mainline-verify) shift; cmd_mainline_verify "$@" ;;
  mainline-tune)  shift; cmd_mainline_tune "$@" ;;
  -h|--help|help|'')
    sed -n '2,15p' "$0" | sed 's/^# \?//'
    exit 0 ;;
  *)
    die "unknown command: $1 (try: tools/device.sh --help)" ;;
esac
