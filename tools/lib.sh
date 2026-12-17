# Shared Bash library for build.sh and tools/*.sh (sourced, not executed directly).
# Single source of truth for kit defaults, ANSI colors, check reporting,
# ADB helpers, and gcloud helpers.

# Kit tuning defaults (shared by build.sh and tools/perf-audit.sh so they never drift).
DEFAULT_SKIN_THROTTLE_C=45
DEFAULT_READAHEAD_KB=128
DEFAULT_ZRAM_MB=4096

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
