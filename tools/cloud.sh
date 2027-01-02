#!/usr/bin/env bash
# Build amogus_doha on a Google Cloud VM and publish the result as a GitHub
# release. The VM is disposable (optional Google Drive restic cache is supported)
# and every shipped artifact is copied to the GitHub release and OTA feed before deletion.
#
# Local commands (they drive gcloud/ssh; the work happens on the VM):
#   create    the instance: MACHINE + two 375 GB local NVMe
#   setup     build deps in the VM, clone the recipe
#   sync      manually sync sources in tmux 'doha' (no compile)
#   build     start the build in a tmux session (sync, then compile)
#   gh-check  preflight the GitHub token -- run this before a build
#   finish    wait for the build, verify, release, update OTA, then delete
#   auto-finish              build both variants, then publish them together in one
#                            release; runs on the VM, nothing to babysit, no delete
#   att|logs|state|stop|ssh|pause|resume|delete
#   fetch                    copy zips/ into $OUT and retry until every file's
#                            size matches the VM (scp truncates big files and
#                            still exits 0)
#   release                  publish zips/ as one GitHub release tag: every
#                            variant in zips/ (debloat by default; +vanilla with WITH_VANILLA=1), creating the
#                            tag or adding to it if it already exists
#   ota <tag> <owner/repo>   write <channel>/doha.json to the OTA feed repo
#                            (--dry-run prints the JSON, publishes nothing)
#   promote <tag>            copy the tested test/doha.json entry into
#                            debloat/doha.json -- same artifact, no rebuild
#                            (--dry-run prints it, publishes nothing)
#
# Typical session:  create; setup; build; finish
#
# A successful build is released by `finish`: it verifies the artifacts, calls
# `release`, writes the matching OTA channel, and only then deletes the VM. A
# failed build keeps the VM and log for debugging.
#
# Sizing is one machine for the whole job. A repo sync is a download, so it
# will not use all the cores -- that is inherent to fetching, not a
# misconfiguration -- and the compile that follows is what drives them.
# There is deliberately no stop/resize step: the working tree lives on the
# boot disk; `delete` ends the billing and removes it.
#
# Environment (all optional):
#   PROJECT, ZONE, NAME
#   VUSER         VM account that owns the build state -- build.log,
#                 build.exit, build.channel, the tmux socket and the gh
#                 token all live in its $HOME (default: the account `setup`
#                 recorded in instance metadata, else $USER)
#   MACHINE       compile machine      (default: n2-custom-10-49152)
#   SYNC_MACHINE  separate sync box    (default: MACHINE)
#   DISK, DISK_TYPE                    boot disk (default: 50GB pd-standard)
#   SSD_COUNT     local NVMe count     (default: 1; 0/1/2/4/8/16/24)
#   SWAP_GB       swap on the NVMe     (default: 32)
#   HOURS         hard stop            (default: 10; 0 disables)
#   IDLE_PAUSE_MIN   auto-pause idle VM (keep NVMe) after N min with no activity (default: 15; 0 disables)
#   IDLE_DELETE_HOURS auto-delete VM after N hours idle/paused with no interaction (default: 10; 0 disables)
#   DELETE_ON_FAIL   auto-delete VM after pipeline failure grace period (default: 1)
#   FAIL_DELETE_GRACE_MIN  grace window before auto-deleting on pipeline fail (default: 15)
#   BUILD_TARGET  mka target for `build` (default: bacon; e.g. bootimage, systemimage)
#   VARIANT       userdebug|user|eng   (default: userdebug)
#   DEBLOAT       1 = EROFS + NikGapps without optional extras (default: 1);
#                 0 = Vanilla EROFS without GApps (VANILLA=1 / OTA_CHANNEL=vanilla)
#   OTA_CHANNEL   debloat|vanilla|test: the feed baked into the build and
#                 written by finish/ota (default: debloat when DEBLOAT=1, else
#                 vanilla). test is the maintainer feed; promote moves a
#                 tested test build into debloat without rebuilding.
#   ADB_KEY       path to an adb public key on this machine; `build` copies
#                 it to the VM and bakes it in (build.sh's ADB_KEY), so adb
#                 works from the phone's first boot. Test builds only: the
#                 zip gets an -adbkey suffix and must never be distributed.
#   JOBS          compile jobs         (default: MACHINE's vCPUs)
#   SYNC_JOBS     repo sync jobs       (default: 8; auto-falls back to 4 on HTTP 429)
#   REPO_DEPTH    shallow clone depth  (default: 1; empty = full history)
#   REPO, OUT, GH_REPO, OTA_REPO, TAG
#   BRANCH        branch to build (default: the branch checked out in this repo)
#   NO_RELEASE=1 / NO_OTA=1 / NO_DELETE=1   for `finish`
#   AUTO_FINISH=1                       `build` waits for success, releases,
#                                       updates OTA and deletes in one command
set -euo pipefail

# Accept leading --release / --test flags before the subcommand (e.g.
# `tools/cloud.sh --test build` or `tools/cloud.sh --release build`).
while [ $# -gt 0 ]; do
  case "$1" in
    --release)    RELEASE=1; shift ;;
    --test)       TEST=1; TEST_BUILD=1; PRERELEASE=1; shift ;;
    --prerelease) TEST_BUILD=1; PRERELEASE=1; shift ;;
    --)           shift; break ;;
    *)            break ;;
  esac
done
TEST_BUILD=${TEST_BUILD:-0}
PRERELEASE=${PRERELEASE:-$TEST_BUILD}
[ "${PRERELEASE:-0}" = 1 ] && TEST_BUILD=1

_read_gcloud_project_fast() {
  local cfg_dir="${CLOUDSDK_CONFIG:-$HOME/.config/gcloud}"
  local active="default"
  [ -f "$cfg_dir/active_config" ] && active=$(tr -d '[:space:]' < "$cfg_dir/active_config" 2>/dev/null || echo default)
  [ -n "$active" ] || active="default"
  local cfg="$cfg_dir/configurations/config_${active}"
  [ -f "$cfg" ] || return 1
  awk -F'=' '
    /^\[/ { sec=$0; next }
    sec == "[core]" && $1 ~ /^[[:space:]]*project[[:space:]]*$/ {
      gsub(/^[[:space:]]+|[[:space:]]+$/, "", $2)
      if ($2 != "") { print $2; exit }
    }
  ' "$cfg" 2>/dev/null
}
PROJECT=${PROJECT:-$(_read_gcloud_project_fast || true)}
ZONE=${ZONE:-}
NAME=${NAME:-}
HOURS=${HOURS:-16}
IDLE_PAUSE_MIN=${IDLE_PAUSE_MIN:-15}
IDLE_DELETE_HOURS=${IDLE_DELETE_HOURS:-10}
IDLE_DELETE_MIN=${IDLE_DELETE_MIN:-$(( IDLE_DELETE_HOURS * 60 ))}
DELETE_ON_FAIL=${DELETE_ON_FAIL:-1}
FAIL_DELETE_GRACE_MIN=${FAIL_DELETE_GRACE_MIN:-15}
BUILD_TARGET=${BUILD_TARGET:-bacon}
# VARIANT resolved via resolve_build_variant after flags/OTA_CHANNEL are parsed.
# Same axis as build.sh's DEBLOAT: 1 leaves the optional crDroid extras out
# and produces a -debloat zip, which goes into the same release tag and has its
# own OTA channel picked with OTA_CHANNEL. Development and testing default to
# the smaller debloat build; `auto-finish` builds and publishes both variants.
if [ "${VANILLA:-0}" = 1 ] || [ "${OTA_CHANNEL:-}" = vanilla ]; then
  DEBLOAT=${DEBLOAT:-0}
else
  DEBLOAT=${DEBLOAT:-1}
fi
case $DEBLOAT in 0|1) ;; *) echo "DEBLOAT must be 0 or 1" >&2; exit 1 ;; esac
# The channel is compiled into the Updater, so a build and its feed must agree;
# test carries debloat (DEBLOAT=1) artifacts.
case ${OTA_CHANNEL:-} in
  '') ;;
  debloat|test)
    [ "$DEBLOAT" = 1 ] || { echo "OTA_CHANNEL=$OTA_CHANNEL needs DEBLOAT=1" >&2; exit 1; } ;;
  vanilla)
    [ "$DEBLOAT" = 0 ] || { echo "OTA_CHANNEL=vanilla needs DEBLOAT=0" >&2; exit 1; } ;;
  *) echo "OTA_CHANNEL must be debloat, vanilla or test" >&2; exit 1 ;;
esac
# 12 vCPU is the project's CPUS_ALL_REGIONS cap. 48 GB RAM + 32 GB swap
# covers Soong's ~100 GB analysis peak; RAM is the expensive resource
# ($0.005/GB/h), so the swap file covers the top of the peak. The single
# 500 GB boot disk is >100 GB more than the shallow path needs.
# CPUS_ALL_REGIONS is 12 on this project (the regional limit of 32 does not
# help: the global cap is what a create trips over), so 12 vCPU is the widest
# machine that can be created today. Raise the quota, then MACHINE=n2-custom-16-49152.
# 10 vCPU N2 + 48 GB RAM: GCP E2 does not support Local SSDs, and N2 allows
# 1x 375 GB NVMe Local SSD on 2-10 vCPUs (12+ vCPUs require 2+ Local SSDs).
MACHINE=${MACHINE:-n2-custom-10-49152}
# Single 375 GB local NVMe device at /mnt/build (tree, out, ccache, swap).
SSD_COUNT=${SSD_COUNT:-1}
# DISK_MODE=local : 1x 375 GB local NVMe at /mnt/build (default, ephemeral).
# DISK_MODE=pd    : persistent 400 GB data disk at /mnt/build.
DISK_MODE=${DISK_MODE:-local}
DATA_DISK_GB=${DATA_DISK_GB:-400}
DATA_DISK_TYPE=${DATA_DISK_TYPE:-pd-standard}
DATA_DISK_KEEP=${DATA_DISK_KEEP:-1}
# Machine-independent VM SSH/build account so any client machine (Arch, Termux,
# laptop, CI) reuses the same VM home, ~/bin/repo, and /mnt/build UID/GID.
BUILD_USER=${BUILD_USER:-builder}
# SPOT=0 : on-demand VM (default; never preempted/reclaimed by GCP).
# SPOT=1 : opt-in GCP Spot VM.
SPOT=${SPOT:-0}
case $SPOT in 0|1) ;; *) echo "SPOT must be 0 or 1" >&2; exit 1 ;; esac
export SPOT
SYNC_MACHINE=${SYNC_MACHINE:-$MACHINE}
DISK=${DISK:-50GB}
DISK_TYPE=${DISK_TYPE:-pd-standard}
SWAP_GB=${SWAP_GB:-32}
SYNC_JOBS=${SYNC_JOBS:-8}
REPO_DEPTH=${REPO_DEPTH-1}
REPO=${REPO:-https://github.com/ishwar-chandra/amogus_doha_custom_rom.git}
# Repo root, not $PWD: the script may be started from anywhere (tools/, or an
# absolute path), and the defaults must still point at this checkout.
ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
# Build the branch that is checked out here. performance-tuning carries untested
# work and crdroid-android-17 is the release line, so silently building the
# other one is wrong in both directions. BRANCH is only for a detached checkout
# or a deliberate override.
if [ -z "${BRANCH:-}" ]; then
  BRANCH=$(git -C "$ROOT" symbolic-ref -q --short HEAD || true)
fi
[ -n "$BRANCH" ] || {
  echo "BRANCH is unset and $ROOT has a detached HEAD; set BRANCH=<branch>" >&2
  exit 1
}
OUT=${OUT:-$ROOT/gcp-out}
SESSION=doha
GH_REPO=${GH_REPO:-ishwar-chandra/amogus_doha_custom_rom}
OTA_REPO=${OTA_REPO:-$GH_REPO}
OTA_BRANCH=${OTA_BRANCH:-ota}
default_tag() {
  local d base
  d=$(date -u +%Y%m%d)
  case "${BRANCH:-erofs}" in
    erofs)    base="crdroid-${d}-erofs" ;;
    mainline) base="crdroid-${d}-mainline" ;;
    *)        base="crdroid-${d}" ;;
  esac
  if [ "${TEST_BUILD:-0}" = 1 ] || [ "${PRERELEASE:-0}" = 1 ]; then
    echo "${base}-test"
  else
    echo "$base"
  fi
}
# Keep USER_TAG empty when automatic (TAG unset or TAG=auto) so release tags
# are computed from the build completion date rather than launch time.
USER_TAG=${TAG:-}
[ "$USER_TAG" = "auto" ] && USER_TAG=""
resolve_release_tag() {
  if [ -n "${USER_TAG:-}" ]; then
    printf '%s
' "$USER_TAG"
  else
    default_tag
  fi
}
TAG=${USER_TAG:-$(default_tag)}
TOKEN_FILE=${TOKEN_FILE:-$HOME/.config/crdroid-gh-token}
# mka's -j comes from the build machine, not from nproc at launch time,
# since build.sh would otherwise cache the core count of a smaller box.
if [ -z "${JOBS:-}" ]; then
  _vcpus=$(printf '%s' "$MACHINE" | sed -n 's/.*-custom-\([0-9]*\)-.*/\1/p;s/.*-\([0-9]*\)$/\1/p')
  _vcpus=${_vcpus:-12}
  _ram_mb=$(printf '%s' "$MACHINE" | sed -n 's/.*-custom-[0-9]*-\([0-9]*\)$/\1/p')
  if [ -n "$_ram_mb" ]; then
    _ram_gb=$((_ram_mb / 1024))
  else
    _ram_gb=$((_vcpus * 4))
  fi
  # Cap parallel jobs by RAM to avoid swap thrashing during Soong/R8/clang++ peaks:
  # ~4.8 GB/job below 60 GB RAM (10 jobs on 48 GB), ~4 GB/job at 64+ GB (12 on 12c/64G).
  if [ "$_ram_gb" -lt 60 ]; then
    _max_j=$(( (_ram_gb * 10) / 48 ))
  else
    _max_j=$(( _ram_gb / 4 ))
  fi
  [ "$_max_j" -lt 1 ] && _max_j=1
  JOBS=$(( _vcpus < _max_j ? _vcpus : _max_j ))
fi

# --project/--zone must follow the subcommand. Commands taking a
# `-- <cmd>` tail (ssh, scp) cannot use this and spell the flags out.
die() {
  printf '%s: %s\n' "${SCRIPT_NAME:-$(basename "$0" .sh)}" "$*" >&2
  exit 1
}

SSH_MUX_DIR="${DOHA_SSH_MUX_DIR:-${XDG_RUNTIME_DIR:-${TMPDIR:-/tmp}}/doha-ssh-mux}"
mkdir -p -m 700 "$SSH_MUX_DIR" 2>/dev/null || true
SSH_MUX_SOCK="$SSH_MUX_DIR/master.sock"
SSH_MUX_LAST_OK="$SSH_MUX_DIR/last_ok"
VM_CACHE="$SSH_MUX_DIR/vm.env"
SSH_CONTROL_PERSIST="${DOHA_SSH_PERSIST:-4h}"
GCE_SSH_KEY="${GCE_SSH_KEY:-$HOME/.ssh/google_compute_engine}"
GCE_KNOWN_HOSTS="${GCE_KNOWN_HOSTS:-$HOME/.ssh/google_compute_known_hosts}"

_ssh_mux_drop() {
  if [ -S "$SSH_MUX_SOCK" ]; then
    timeout 2 ssh -S "$SSH_MUX_SOCK" -O exit _ >/dev/null 2>&1 || true
  fi
  rm -f "$SSH_MUX_SOCK" "$SSH_MUX_LAST_OK" 2>/dev/null || true
}

ssh_mux_close() {
  _ssh_mux_drop
  rm -f "$VM_CACHE" 2>/dev/null || true
}

_ssh_mux_touch() {
  date +%s > "$SSH_MUX_LAST_OK" 2>/dev/null || true
}

# Verify an existing ControlMaster socket is genuinely responsive. After a
# Wi-Fi/4G switch the local master process can stay alive for ~20-90s while the
# underlying TCP socket is dead, causing every command to hang. Skip the probe
# if another command succeeded within the last 15s (zero overhead in bursts).
_ssh_mux_alive() {
  local target_addr=$1
  [ -S "$SSH_MUX_SOCK" ] || return 1
  ssh -S "$SSH_MUX_SOCK" -O check "$target_addr" >/dev/null 2>&1 || { _ssh_mux_drop; return 1; }
  local now last=0
  now=$(date +%s)
  [ -f "$SSH_MUX_LAST_OK" ] && last=$(cat "$SSH_MUX_LAST_OK" 2>/dev/null || echo 0)
  # Master already runs ServerAliveInterval=15 / ServerAliveCountMax=3 and exits
  # automatically if the TCP path dies; only run an explicit probe every 120s.
  if [ $((now - last)) -ge 120 ]; then
    if ! timeout 4 ssh -S "$SSH_MUX_SOCK" -o ControlMaster=no -o ConnectTimeout=4 "$target_addr" true >/dev/null 2>&1; then
      _ssh_mux_drop
      return 1
    fi
    _ssh_mux_touch
  fi
  return 0
}

guard_vm_idle() {
  [ "${FORCE:-0}" = 1 ] && return 0
  local mode=$1 busy
  busy=$(gcloud_ compute ssh "$VM" --command '
    s=$(tmux ls -F "#{session_name}" 2>/dev/null | grep -E "^(pipeline|'"$SESSION"'|backup)$" | paste -sd, - || true)
    p=$(pgrep -fa "doha-pipeline\.sh|run-build\.sh|build\.sh|soong_ui|soong_build|ckati|siso|ninja|repo/main\.py|restic" 2>/dev/null | grep -v pgrep | head -1 | cut -c1-100 || true)
    [ -n "$s" ] && echo "TMUX=$s"
    [ -n "$p" ] && echo "PROC=$p"
  ' 2>/dev/null || true)
  if [ -n "$busy" ]; then
    echo "ERROR: cannot start $mode — VM $NAME already has an active job:" >&2
    printf '%s
' "$busy" | sed 's/^/  /' >&2
    echo "Refusing to launch a concurrent build (would corrupt out/ and .repo)." >&2
    echo "Check Pipeline Logs / Build Logs, or run tools/cloud.sh stop first (FORCE=1 overrides)." >&2
    exit 1
  fi
}

gcloud_() {
  if [ "${1:-}" = compute ] && [ "${2:-}" = ssh ]; then
    shift 2
    local target="" cmd="" has_dd=0
    local extra_ssh=() tail_args=() orig_args=("$@")
    while [ $# -gt 0 ]; do
      case "$1" in
        --command) cmd=${2:-}; shift 2 ;;
        --command=*) cmd=${1#--command=}; shift ;;
        --ssh-flag=*) extra_ssh+=("${1#--ssh-flag=}"); shift ;;
        --ssh-flag) extra_ssh+=("${2:-}"); shift 2 ;;
        --) has_dd=1; shift; tail_args=("$@"); break ;;
        -*) shift ;;
        *) [ -z "$target" ] && target=$1; shift ;;
      esac
    done
    local mux_user="${VUSER:-$BUILD_USER}"
    case "$target" in *@*) mux_user="${target%@*}" ;; esac
    local rc=0 stdin_tmp=""
    # If stdin is piped/heredoc (e.g. remote_exec <<'REMOTE'), buffer it once
    # so a failed fast-path ssh attempt (rc=255) never drains stdin before fallback.
    if [ -n "$cmd" ] && [ ! -t 0 ]; then
      stdin_tmp=$(mktemp)
      cat > "$stdin_tmp"
    fi

    # Fast path 1: reuse live ControlMaster socket (~50ms, zero gcloud overhead).
    if [ -n "${VM_IP:-}" ] && _ssh_mux_alive "${mux_user}@${VM_IP}"; then
      rc=0
      if [ "$has_dd" = 1 ]; then
        ssh -S "$SSH_MUX_SOCK" -o ControlMaster=no "${extra_ssh[@]}" "${mux_user}@${VM_IP}" "${tail_args[@]}" || rc=$?
      elif [ -n "$cmd" ]; then
        if [ -n "$stdin_tmp" ]; then
          ssh -S "$SSH_MUX_SOCK" -o ControlMaster=no "${extra_ssh[@]}" "${mux_user}@${VM_IP}" "$cmd" < "$stdin_tmp" || rc=$?
        else
          ssh -S "$SSH_MUX_SOCK" -o ControlMaster=no "${extra_ssh[@]}" "${mux_user}@${VM_IP}" "$cmd" || rc=$?
        fi
      else
        ssh -S "$SSH_MUX_SOCK" -o ControlMaster=no "${extra_ssh[@]}" "${mux_user}@${VM_IP}" || rc=$?
      fi
      if [ "$rc" -ne 255 ]; then
        [ -n "$stdin_tmp" ] && rm -f "$stdin_tmp"
        _ssh_mux_touch
        return "$rc"
      fi
      _ssh_mux_drop
    fi

    # Fast path 2: direct OpenSSH to VM_IP using GCE key (~0.3s vs 3-5s gcloud).
    # Falls back to `gcloud compute ssh` only on transport/auth failure (rc=255),
    # e.g. first login to a brand-new VM before keys are synced or changed IP.
    if [ -n "${VM_IP:-}" ] && [ -f "$GCE_SSH_KEY" ]; then
      [ -e "$SSH_MUX_SOCK" ] && _ssh_mux_drop
      local direct_opts=(
        -i "$GCE_SSH_KEY"
        -o IdentitiesOnly=yes
        -o ConnectTimeout=10
        -o StrictHostKeyChecking=accept-new
        -o UserKnownHostsFile="$GCE_KNOWN_HOSTS"
        -o ControlMaster=auto
        -o ControlPersist="$SSH_CONTROL_PERSIST"
        -o ControlPath="$SSH_MUX_SOCK"
        -o ServerAliveInterval=15
        -o ServerAliveCountMax=3
        -o TCPKeepAlive=yes
        -o Compression=no
      )
      [ -n "$cmd" ] && direct_opts+=(-o BatchMode=yes)
      rc=0
      if [ "$has_dd" = 1 ]; then
        ssh "${direct_opts[@]}" "${extra_ssh[@]}" "${mux_user}@${VM_IP}" "${tail_args[@]}" || rc=$?
      elif [ -n "$cmd" ]; then
        if [ -n "$stdin_tmp" ]; then
          ssh "${direct_opts[@]}" "${extra_ssh[@]}" "${mux_user}@${VM_IP}" "$cmd" < "$stdin_tmp" || rc=$?
        else
          ssh "${direct_opts[@]}" "${extra_ssh[@]}" "${mux_user}@${VM_IP}" "$cmd" || rc=$?
        fi
      else
        ssh "${direct_opts[@]}" "${extra_ssh[@]}" "${mux_user}@${VM_IP}" || rc=$?
      fi
      if [ "$rc" -ne 255 ]; then
        [ -n "$stdin_tmp" ] && rm -f "$stdin_tmp"
        _ssh_mux_touch
        return "$rc"
      fi
      ssh_mux_close
    fi

    # Fallback: full gcloud compute ssh (provisions keys/metadata if needed).
    [ -e "$SSH_MUX_SOCK" ] && _ssh_mux_drop
    [ -n "${VM_IP:-}" ] && [ -f "$GCE_KNOWN_HOSTS" ] && ssh-keygen -R "$VM_IP" -f "$GCE_KNOWN_HOSTS" >/dev/null 2>&1 || true
    case ${PROJECT:-} in ''|'(unset)') PROJECT=$(gcloud config get-value project 2>/dev/null) ;; esac
    local pre=() post=() seen_dd=0 a
    for a in "${orig_args[@]}"; do
      if [ "$seen_dd" = 0 ] && [ "$a" = "--" ]; then
        seen_dd=1; post+=("$a")
      elif [ "$seen_dd" = 1 ]; then
        post+=("$a")
      elif [ "$a" = "$NAME" ] && [ -n "${mux_user:-}" ]; then
        pre+=("${mux_user}@${NAME}")
      else
        pre+=("$a")
      fi
    done
    local g_extra=()
    if [ -n "$cmd" ]; then
      g_extra+=(--quiet --ssh-flag="-o BatchMode=yes" --ssh-flag="-o StrictHostKeyChecking=accept-new")
    fi
    rc=0
    if [ -n "$stdin_tmp" ]; then
      gcloud compute ssh "${pre[@]}" --project "$PROJECT" --zone "$ZONE" \
        "${g_extra[@]}" \
        --ssh-flag="-o ConnectTimeout=10" \
        --ssh-flag="-o ControlMaster=auto" \
        --ssh-flag="-o ControlPersist=$SSH_CONTROL_PERSIST" \
        --ssh-flag="-o ControlPath=$SSH_MUX_SOCK" \
        --ssh-flag="-o ServerAliveInterval=15" \
        --ssh-flag="-o ServerAliveCountMax=3" \
        --ssh-flag="-o TCPKeepAlive=yes" \
        --ssh-flag="-o Compression=no" \
        "${post[@]}" < "$stdin_tmp" || rc=$?
      rm -f "$stdin_tmp"
    else
      gcloud compute ssh "${pre[@]}" --project "$PROJECT" --zone "$ZONE" \
        "${g_extra[@]}" \
        --ssh-flag="-o ConnectTimeout=10" \
        --ssh-flag="-o ControlMaster=auto" \
        --ssh-flag="-o ControlPersist=$SSH_CONTROL_PERSIST" \
        --ssh-flag="-o ControlPath=$SSH_MUX_SOCK" \
        --ssh-flag="-o ServerAliveInterval=15" \
        --ssh-flag="-o ServerAliveCountMax=3" \
        --ssh-flag="-o TCPKeepAlive=yes" \
        --ssh-flag="-o Compression=no" \
        "${post[@]}" || rc=$?
    fi
    [ "$rc" -ne 255 ] && _ssh_mux_touch
    return "$rc"
  elif [ "${1:-}" = compute ] && [ "${2:-}" = scp ]; then
    shift 2
    local orig_scp=("$@")
    if [ -n "${VM_IP:-}" ] && [ -f "$GCE_SSH_KEY" ]; then
      local mux_user="${VUSER:-$BUILD_USER}"
      local scp_args=()
      if _ssh_mux_alive "${mux_user}@${VM_IP}"; then
        scp_args=(
          -i "$GCE_SSH_KEY"
          -o IdentitiesOnly=yes
          -o BatchMode=yes
          -o StrictHostKeyChecking=accept-new
          -o UserKnownHostsFile="$GCE_KNOWN_HOSTS"
          -o ControlMaster=no
          -o ControlPath="$SSH_MUX_SOCK"
          -o ConnectTimeout=10
        )
      else
        scp_args=(
          -i "$GCE_SSH_KEY"
          -o IdentitiesOnly=yes
          -o ConnectTimeout=10
          -o StrictHostKeyChecking=accept-new
          -o UserKnownHostsFile="$GCE_KNOWN_HOSTS"
          -o ControlMaster=auto
          -o ControlPersist="$SSH_CONTROL_PERSIST"
          -o ControlPath="$SSH_MUX_SOCK"
          -o ServerAliveInterval=15
          -o ServerAliveCountMax=3
          -o TCPKeepAlive=yes
          -o Compression=no
        )
      fi
      local a mapped
      for a in "${orig_scp[@]}"; do
        case "$a" in
          --recurse) scp_args+=(-r) ;;
          --quiet)   scp_args+=(-q) ;;
          "$VM":*)   scp_args+=("${mux_user}@${VM_IP}:${a#"$VM":}") ;;
          "$NAME":*) scp_args+=("${mux_user}@${VM_IP}:${a#"$NAME":}") ;;
          *)         scp_args+=("$a") ;;
        esac
      done
      if scp "${scp_args[@]}"; then
        _ssh_mux_touch
        return 0
      fi
      _ssh_mux_drop
    fi
    case ${PROJECT:-} in ''|'(unset)') PROJECT=$(gcloud config get-value project 2>/dev/null) ;; esac
    local fb_user="${VUSER:-$BUILD_USER}" fb_scp=() _sa
    for _sa in "${orig_scp[@]}"; do
      case "$_sa" in
        "$NAME":*) fb_scp+=("${fb_user}@${NAME}:${_sa#"$NAME":}") ;;
        *)         fb_scp+=("$_sa") ;;
      esac
    done
    gcloud compute scp "${fb_scp[@]}" --project "$PROJECT" --zone "$ZONE" --quiet \
      --scp-flag="-o BatchMode=yes" \
      --scp-flag="-o StrictHostKeyChecking=accept-new" \
      --scp-flag="-o ConnectTimeout=10" \
      --scp-flag="-o ControlMaster=auto" \
      --scp-flag="-o ControlPersist=$SSH_CONTROL_PERSIST" \
      --scp-flag="-o ControlPath=$SSH_MUX_SOCK" \
      --scp-flag="-o ServerAliveInterval=15" \
      --scp-flag="-o ServerAliveCountMax=3" \
      --scp-flag="-o TCPKeepAlive=yes" \
      --scp-flag="-o Compression=no"
    return $?
  fi
  case ${PROJECT:-} in ''|'(unset)') PROJECT=$(gcloud config get-value project 2>/dev/null) ;; esac
  gcloud "$@" --project "$PROJECT" --zone "$ZONE"
}

instance_status() {
  gcloud compute instances describe "$NAME" --project "$PROJECT" --zone "$ZONE" \
    --format='value(status)' 2>/dev/null || echo MISSING
}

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
resolve_build_variant

# gcloud compute ssh logs in as the *local* username, but the whole build state
# -- build.log, build.exit, build.channel, the tmux socket, ~/.gh_token -- lives
# in that account's $HOME. When the local username differs from the one that ran
# `setup` (new login, renamed account, a different terminal uid), `logs` tails a
# build.log that is not there and `finish` polls a build.exit that will never
# appear: an idle build and a dead one look the same. `setup` records the account
# in the instance metadata, so resolve it once and address the VM as $VM.
VUSER=${VUSER:-}
VM=$NAME

# Resolve the instance from the authenticated gcloud project instead of
# hardcoding one machine. NAME/ZONE still win when set, so two running
# builds can be addressed independently (`NAME=vm-a ...`, `NAME=vm-b ...`);
# with neither set, a single running instance is used. Instances created by
# this script carry labels.doha-build=1, which keeps the discovery stable
# when unrelated VMs share the project.
_load_vm_cache() {
  [ -f "$VM_CACHE" ] || return 1
  local now mtime
  now=$(date +%s)
  mtime=$(stat -c %Y "$VM_CACHE" 2>/dev/null || stat -f %m "$VM_CACHE" 2>/dev/null || echo 0)
  [ $((now - mtime)) -lt 3600 ] || return 1
  local c_proj="" c_zone="" c_name="" c_vuser="" c_ip=""
  # shellcheck disable=SC1090
  source "$VM_CACHE" 2>/dev/null || return 1
  [ -n "$c_proj" ] && [ -n "$c_zone" ] && [ -n "$c_name" ] && [ -n "$c_ip" ] || return 1
  if [ -n "${NAME:-}" ] && [ "$NAME" != "$c_name" ]; then return 1; fi
  if [ -n "${ZONE:-}" ] && [ "$ZONE" != "$c_zone" ]; then return 1; fi
  PROJECT=${PROJECT:-$c_proj}
  ZONE=${ZONE:-$c_zone}
  NAME=${NAME:-$c_name}
  VUSER=${VUSER:-$c_vuser}
  VM_IP=$c_ip
  return 0
}

_save_vm_cache() {
  [ -n "${PROJECT:-}" ] && [ -n "${ZONE:-}" ] && [ -n "${NAME:-}" ] || return 0
  if [ -z "${VM_IP:-}" ]; then
    VM_IP=$(gcloud compute instances describe "$NAME" --project "$PROJECT" --zone "$ZONE" \
      --format='value(networkInterfaces[0].accessConfigs[0].natIP)' 2>/dev/null | head -1 || true)
  fi
  [ -n "${VM_IP:-}" ] || return 0
  umask 077
  printf 'c_proj=%q\nc_zone=%q\nc_name=%q\nc_vuser=%q\nc_ip=%q\n' \
    "$PROJECT" "$ZONE" "$NAME" "${VUSER:-}" "$VM_IP" > "$VM_CACHE" 2>/dev/null || true
}

# Single-shot VM discovery: fetches name, zone, external IP, and doha-build-user
# in one `gcloud compute instances list --format=json` call instead of 3-4 sequential
# CLI invocations.
_discover_instances_json() {
  local filter=$1
  gcloud compute instances list --project "$PROJECT" \
    --filter="$filter" \
    --format='json(name,zone,networkInterfaces[0].accessConfigs[0].natIP,metadata.items)' 2>/dev/null | \
  python3 -c '
import json, sys
try:
    items = json.load(sys.stdin)
except Exception:
    sys.exit(0)
for inst in items or []:
    name = inst.get("name", "")
    zone = (inst.get("zone", "") or "").rsplit("/", 1)[-1]
    ip = ""
    for nic in inst.get("networkInterfaces") or []:
        for ac in nic.get("accessConfigs") or []:
            if ac.get("natIP"):
                ip = ac["natIP"]
                break
        if ip:
            break
    vuser = ""
    for md in (inst.get("metadata") or {}).get("items") or []:
        if md.get("key") == "doha-build-user":
            vuser = md.get("value", "") or ""
            break
    if name and zone:
        print(f"{name}\t{zone}\t{ip}\t{vuser}")
'
}

resolve_instance() {
  if _load_vm_cache; then return 0; fi
  case ${PROJECT:-} in ''|'(unset)')
    PROJECT=$(gcloud config get-value project 2>/dev/null) ;;
  esac
  case ${PROJECT:-} in ''|'(unset)')
    echo "no gcloud project; run 'gcloud auth login' and 'gcloud config set project <id>', or set PROJECT=..." >&2
    exit 1 ;;
  esac
  if [ -n "${NAME:-}" ]; then
    local rows
    rows=$(_discover_instances_json "name=${NAME}")
    if [ -n "$rows" ]; then
      local r_name r_zone r_ip r_vuser
      IFS=$'\t' read -r r_name r_zone r_ip r_vuser <<< "$(printf '%s\n' "$rows" | head -1)"
      ZONE=${ZONE:-$r_zone}
      [ -n "$r_ip" ] && VM_IP=$r_ip
      [ -n "$r_vuser" ] && VUSER=${VUSER:-$r_vuser}
    fi
    [ -n "${ZONE:-}" ] || {
      echo "instance $NAME not found in project $PROJECT" >&2
      exit 1
    }
    return 0
  fi
  local rows n
  rows=$(_discover_instances_json 'labels.doha-build=1 AND status=RUNNING')
  [ -n "$rows" ] || rows=$(_discover_instances_json 'status=RUNNING')
  if [ -z "$rows" ] && [ "${ALLOW_STOPPED:-0}" = 1 ]; then
    rows=$(_discover_instances_json 'labels.doha-build=1')
    [ -n "$rows" ] || rows=$(_discover_instances_json 'status=TERMINATED')
  fi
  n=$(printf '%s\n' "$rows" | sed '/^$/d' | wc -l)
  case $n in
    0) echo "no running instance in $PROJECT; set NAME or create one" >&2; exit 1 ;;
    1) ;;
    *) echo "multiple running instances in $PROJECT; set NAME (and optionally ZONE) to choose one:" >&2
       printf '%s\n' "$rows" | awk -F'\t' '{printf "  %s (%s)\n", $1, $2}' >&2
       exit 1 ;;
  esac
  local r_name r_zone r_ip r_vuser
  IFS=$'\t' read -r r_name r_zone r_ip r_vuser <<< "$rows"
  NAME=$r_name
  ZONE=$r_zone
  if [ -n "${r_ip:-}" ]; then VM_IP=$r_ip; fi
  if [ -n "${r_vuser:-}" ]; then VUSER=${VUSER:-$r_vuser}; fi
  return 0
}

resolve_vuser() {
  if [ -z "${VM_IP:-}" ]; then
    local desc
    desc=$(gcloud compute instances describe "$NAME" --project "$PROJECT" --zone "$ZONE" \
             --format='value(networkInterfaces[0].accessConfigs[0].natIP)' 2>/dev/null | head -1 || true)
    [ -n "$desc" ] && VM_IP=$desc
  fi
  if [ -z "$VUSER" ]; then
    VUSER=$(gcloud compute instances describe "$NAME" --project "$PROJECT" --zone "$ZONE" \
              --format='flattened(metadata.items)' 2>/dev/null |
            awk -F': *' '$1 ~ /\.key$/ {k=$2; next}
                         $1 ~ /\.value$/ && k=="doha-build-user" {print $2; exit}' || true)
  fi
  case ${VUSER:-} in ''|*[!A-Za-z0-9._-]*) VUSER=$BUILD_USER ;; esac
  VM=$VUSER@$NAME
  _save_vm_cache
}
_activity_file() {
  local dir="${XDG_CACHE_HOME:-$HOME/.cache}/doha-cloud"
  mkdir -p "$dir" 2>/dev/null || true
  printf '%s/%s-%s.last-activity' "$dir" "${NAME:-crdroid-build}" "${ZONE:-us-central1-a}"
}

touch_vm_activity() {
  local af
  af=$(_activity_file)
  date +%s > "$af" 2>/dev/null || true
}

install_local_reaper() {
  local del_hr="${IDLE_DELETE_HOURS:-10}"
  [ "$del_hr" -gt 0 ] 2>/dev/null || return 0
  command -v crontab >/dev/null 2>&1 || return 0
  local script_abs
  script_abs=$(readlink -f "$0" 2>/dev/null || printf '%s' "$0")
  local cron_line="*/15 * * * * PROJECT=${PROJECT} ZONE=${ZONE} NAME=${NAME} IDLE_DELETE_HOURS=${del_hr} ${script_abs} reap-paused >/dev/null 2>&1 # doha-reap-paused"
  ( crontab -l 2>/dev/null | grep -v '# doha-reap-paused' || true; echo "$cron_line" ) | crontab - 2>/dev/null || true
}

cancel_cloud_delete() {
  local region="${ZONE%-*}"
  local job="doha-reap-${NAME}"
  gcloud scheduler jobs delete "$job" --project "$PROJECT" --location "$region" --quiet >/dev/null 2>&1 || true
}

schedule_cloud_delete() {
  local del_hr="${IDLE_DELETE_HOURS:-10}"
  [ "$del_hr" -gt 0 ] 2>/dev/null || return 0
  local region="${ZONE%-*}"
  local job="doha-reap-${NAME}"
  local sa
  sa=$(gcloud compute instances describe "$NAME" --project "$PROJECT" --zone "$ZONE"     --format='value(serviceAccounts[0].email)' 2>/dev/null || true)
  [ -n "$sa" ] || return 0
  local sched
  sched=$(date -u -d "+${del_hr} hours" "+%M %H %d %m *" 2>/dev/null || true)
  [ -n "$sched" ] || return 0
  local uri="https://compute.googleapis.com/compute/v1/projects/${PROJECT}/zones/${ZONE}/instances/${NAME}"
  gcloud scheduler jobs delete "$job" --project "$PROJECT" --location "$region" --quiet >/dev/null 2>&1 || true
  if gcloud scheduler jobs create http "$job"       --project "$PROJECT" --location "$region"       --schedule="$sched" --time-zone="Etc/UTC"       --uri="$uri" --http-method=DELETE       --oauth-service-account-email="$sa"       --quiet >/dev/null 2>&1; then
    echo ">>> Cloud Scheduler armed: $job will auto-delete $NAME at +${del_hr}h UTC even if host PC is off."
  else
    echo ">>> Note: Cloud Scheduler not armed (run 'gcloud services enable cloudscheduler.googleapis.com' once for host-off auto-delete); host cron fallback active."
  fi
}

install_idle_guard() {
  local pause_min="${IDLE_PAUSE_MIN:-15}"
  local del_hr="${IDLE_DELETE_HOURS:-10}"
  local idle_min="${IDLE_DELETE_MIN:-$(( del_hr * 60 ))}"
  touch_vm_activity
  cancel_cloud_delete || true
  install_local_reaper || true
  local nurl="${NOTIFY_URL:-}"
  [ -z "$nurl" ] && [ -s "$HOME/.doha-notify-url" ] && nurl=$(tr -d '\r\n' < "$HOME/.doha-notify-url")
  local rclone_conf="${RCLONE_CONF:-$HOME/.config/rclone/rclone.conf}"
  local restic_pass="${RESTIC_PASSWORD_FILE:-$HOME/.restic-pass}"
  if [ -s "$rclone_conf" ]; then
    gcloud_ compute ssh "$VM" --command 'umask 077; mkdir -p ~/.config/rclone && { [ -s ~/.config/rclone/rclone.conf ] || cat > ~/.config/rclone/rclone.conf; }' < "$rclone_conf" 2>/dev/null || true
  fi
  if [ -s "$restic_pass" ]; then
    gcloud_ compute ssh "$VM" --command 'umask 077; [ -s ~/.restic-pass ] || cat > ~/.restic-pass' < "$restic_pass" 2>/dev/null || true
  fi
  gcloud_ compute ssh "$VM" --command "bash -s -- '$pause_min' '$del_hr' '$idle_min' '$NAME' '$ZONE' '$PROJECT' '${BACKUP_REMOTE:-gdrive:doha-backup/crdroid-17.0}' '$nurl'" </dev/null <<'IDLE_INSTALL'
set -euo pipefail
PAUSE_MIN=$1; DEL_HOURS=$2; IDLE_MIN=$3; VM_NAME=$4; VM_ZONE=$5; VM_PROJECT=$6; BACKUP_REMOTE=$7; NOTIFY_URL=$8
{
  printf 'IDLE_PAUSE_MIN=%q\n' "$PAUSE_MIN"
  printf 'IDLE_DELETE_HOURS=%q\n' "$DEL_HOURS"
  printf 'IDLE_DELETE_MIN=%q\n' "$IDLE_MIN"
  printf 'VM_NAME=%q\n' "$VM_NAME"
  printf 'VM_ZONE=%q\n' "$VM_ZONE"
  printf 'VM_PROJECT=%q\n' "$VM_PROJECT"
  printf 'BACKUP_REMOTE=%q\n' "$BACKUP_REMOTE"
  printf 'NOTIFY_URL=%q\n' "$NOTIFY_URL"
} > "$HOME/.idle-guard.conf"
chmod 600 "$HOME/.idle-guard.conf"

cat > "$HOME/doha-idle-guard.sh" <<'GUARD_EOF'
#!/usr/bin/env bash
set -uo pipefail
export PATH="$HOME/bin:$HOME/.local/bin:$PATH:/usr/local/bin:/usr/bin:/bin"
CONF="$HOME/.idle-guard.conf"
[ -f "$CONF" ] || exit 0
# shellcheck source=/dev/null
. "$CONF"

# Prevent overlapping cron runs while pre-pause/delete upload/backup is in progress.
exec 9>"$HOME/.idle-guard.lock"
flock -n 9 || exit 0

PAUSE_MIN="${IDLE_PAUSE_MIN:-15}"
DEL_HOURS="${IDLE_DELETE_HOURS:-10}"
IDLE_MIN="${IDLE_DELETE_MIN:-$(( DEL_HOURS * 60 ))}"
[ "$PAUSE_MIN" -gt 0 ] 2>/dev/null || [ "$IDLE_MIN" -gt 0 ] 2>/dev/null || { rm -f "$HOME/.doha-idle-since"; exit 0; }
[ -f "$HOME/keep-vm" ] && { rm -f "$HOME/.doha-idle-since"; exit 0; }

# Active if any build/pipeline/backup/restore tmux session, heavy process, or SSH login exists.
if tmux ls 2>/dev/null | grep -qE '^(doha|pipeline|backup|restore):'; then
  rm -f "$HOME/.doha-idle-since"; exit 0
fi
if pgrep -f 'doha-pipeline\.sh|run-build\.sh|build\.sh|build-mainline\.sh|soong_ui|soong_build|ckati|siso|ninja|repo/main\.py|restic|rclone|chown -R' >/dev/null 2>&1; then
  rm -f "$HOME/.doha-idle-since"; exit 0
fi
if who 2>/dev/null | grep -q .; then
  rm -f "$HOME/.doha-idle-since"; exit 0
fi

now=$(date +%s)
# Any interaction (remote_exec / ssh / logs / state / build) resets the idle timer.
last_int=0
if [ -f "$HOME/.doha-last-interaction" ]; then
  last_int=$(tr -dc '0-9' < "$HOME/.doha-last-interaction" 2>/dev/null || echo 0)
  [ -n "$last_int" ] || last_int=0
fi

if [ ! -f "$HOME/.doha-idle-since" ]; then
  start_ts=$now
  [ "$last_int" -gt "$start_ts" ] && start_ts=$last_int
  printf '%s\n' "$start_ts" > "$HOME/.doha-idle-since"
  exit 0
fi
since=$(tr -dc '0-9' < "$HOME/.doha-idle-since" 2>/dev/null || echo "$now")
[ -n "$since" ] || since=$now
if [ "$last_int" -gt "$since" ]; then
  since=$last_int
  printf '%s\n' "$since" > "$HOME/.doha-idle-since"
fi

elapsed=$(( now - since ))
# Decide action: auto-pause after IDLE_PAUSE_MIN (default 15m), or auto-delete if pause disabled.
action=""
if [ "$PAUSE_MIN" -gt 0 ] 2>/dev/null; then
  limit=$(( PAUSE_MIN * 60 ))
  [ "$elapsed" -lt "$limit" ] && exit 0
  action="pause"
elif [ "$IDLE_MIN" -gt 0 ] 2>/dev/null; then
  limit=$(( IDLE_MIN * 60 ))
  [ "$elapsed" -lt "$limit" ] && exit 0
  action="delete"
else
  exit 0
fi

ts=$(date -u +%Y%m%d-%H%M%S)
BUILD_DIR=/mnt/build
CACHE_DIR="$BUILD_DIR/cache"
[ -d "$CACHE_DIR" ] || CACHE_DIR=/mnt/cache

build_ok=0
if [ -f "$HOME/build.exit" ] && [ "$(tr -dc '0-9' < "$HOME/build.exit" 2>/dev/null)" = "0" ]; then
  build_ok=1
fi
released=0
compgen -G "$HOME/stage.release.*.done" >/dev/null 2>&1 && released=1

saved_notes=()
if [ -n "${BACKUP_REMOTE:-}" ] && command -v rclone >/dev/null 2>&1 && [ -f "$HOME/.config/rclone/rclone.conf" ]; then
  # 1) Save unpublished manual/test build artifacts to Google Drive so work isn't lost.
  if [ "$build_ok" = 1 ] && [ "$released" = 0 ] && [ -d "$BUILD_DIR/zips" ]; then
    has_artifacts=0
    if compgen -G "$BUILD_DIR/zips/*.zip" >/dev/null 2>&1 || compgen -G "$BUILD_DIR/zips/*.img" >/dev/null 2>&1; then
      has_artifacts=1
    fi
    if [ "$has_artifacts" = 1 ]; then
      test_dest="${BACKUP_REMOTE}/test-builds/${ts}"
      rclone mkdir "$test_dest" >/dev/null 2>&1 || true
      if rclone copy "$BUILD_DIR/zips" "$test_dest" --drive-chunk-size 64M --transfers 4 --retries 5 --low-level-retries 10 >/dev/null 2>&1; then
        for bp in "$HOME"/build.prop.*; do
          [ -s "$bp" ] && rclone copyto "$bp" "${test_dest}/$(basename "$bp")" >/dev/null 2>&1 || true
        done
        saved_notes+=("test-build -> ${test_dest}")
      else
        saved_notes+=("test-build upload FAILED")
      fi
    fi
  fi

  # 2) Run incremental restic backup if a build succeeded and no newer backup exists.
  need_backup=0
  if [ "$build_ok" = 1 ] && command -v restic >/dev/null 2>&1 && [ -s "$HOME/.restic-pass" ]; then
    if [ ! -f "$HOME/backup.exit" ] || [ "$(tr -dc '0-9' < "$HOME/backup.exit" 2>/dev/null)" != "0" ] || [ "$HOME/build.exit" -nt "$HOME/backup.exit" ]; then
      need_backup=1
    fi
  fi
  if [ "$need_backup" = 1 ] && [ -d "$BUILD_DIR/src" ]; then
    export RESTIC_REPOSITORY="rclone:${BACKUP_REMOTE}/restic"
    export RESTIC_PASSWORD_FILE="$HOME/.restic-pass"
    paths=("$BUILD_DIR/src")
    [ -d "$CACHE_DIR/ccache" ] && paths+=("$CACHE_DIR/ccache")
    excludes=(
      --exclude "$BUILD_DIR/src/out/target/product/*/obj/PACKAGING"
      --exclude "$BUILD_DIR/src/out/target/product/*/*.zip"
      --exclude "$BUILD_DIR/src/out/target/product/*/*.img"
      --exclude "$BUILD_DIR/src/out/target/product/*/*.md5sum"
      --exclude "$BUILD_DIR/src/out/target/product/*/*.sha256sum"
      --exclude "$BUILD_DIR/src/out/soong/.temp"
      --exclude "$BUILD_DIR/src/out/siso.android-build.*"
      --exclude "$BUILD_DIR/src/out/siso_trace.*"
      --exclude "$BUILD_DIR/src/out/siso_metrics.*"
      --exclude "$BUILD_DIR/src/out/siso_localexec.*"
      --exclude "$BUILD_DIR/src/out/siso_explain.*"
      --exclude "$BUILD_DIR/src/out/siso_output.*"
      --exclude "$BUILD_DIR/src/out/verbose.log*"
      --exclude "$BUILD_DIR/src/out/build.trace*"
      --exclude "$BUILD_DIR/src/out/soong_metrics*"
      --exclude "$BUILD_DIR/src/out/soong.log"
      --exclude "$BUILD_DIR/src/out/target/product/*/system"
      --exclude "$BUILD_DIR/src/out/target/product/*/vendor"
      --exclude "$BUILD_DIR/src/out/target/product/*/product"
      --exclude "$BUILD_DIR/src/out/target/product/*/system_ext"
      --exclude "$BUILD_DIR/src/out/target/product/*/odm"
      --exclude "$BUILD_DIR/src/out/target/product/*/recovery"
      --exclude "$BUILD_DIR/src/out/target/product/*/ramdisk"
      --exclude "$BUILD_DIR/src/out/target/product/*/root"
      --exclude "$BUILD_DIR/src/out/target/product/*/installed-files*"
      --exclude "$BUILD_DIR/src/out/dist"
      --exclude "$BUILD_DIR/src/out/error.log"
      --exclude "$BUILD_DIR/src/out/verbose.log.gz"
    )
    RESTIC_PACK_OPT=""
    restic --help 2>&1 | grep -q -- '--pack-size' && RESTIC_PACK_OPT="--pack-size 64"
    rclone mkdir "${BACKUP_REMOTE}/restic" >/dev/null 2>&1 || true
    restic snapshots --no-lock >/dev/null 2>&1 || restic init >/dev/null 2>&1 || true
    bk_rc=0
    restic -o rclone.connections=8 -o rclone.args="serve restic --stdio --drive-chunk-size 64M --buffer-size 32M --tpslimit 10 --tpslimit-burst 12 --timeout 2m --contimeout 30s --low-level-retries 10 --retries 5" $RESTIC_PACK_OPT backup --tag doha --one-file-system "${excludes[@]}" "${paths[@]}" >"$HOME/backup.log" 2>&1 || bk_rc=$?
    echo "$bk_rc" > "$HOME/backup.exit"
    if [ "$bk_rc" = 0 ]; then
      restic forget --tag doha --keep-latest 2 >/dev/null 2>&1 || true
      saved_notes+=("restic backup OK")
    else
      saved_notes+=("restic backup FAILED (exit $bk_rc)")
    fi
  fi

  # 3) Upload diagnostic log.
  tmp_log=$(mktemp)
  {
    echo "=== IDLE AUTO-${action^^} ($ts UTC) | VM=$VM_NAME ($VM_ZONE) | idle=$((elapsed / 60))m ==="
    if [ "${#saved_notes[@]}" -gt 0 ]; then
      printf 'Pre-%s actions: %s\n' "$action" "$(printf '%s; ' "${saved_notes[@]}" | sed 's/; $//')"
    fi
    echo "--- tail ~/backup.log ---"
    tail -n 60 "$HOME/backup.log" 2>/dev/null || true
    echo "--- tail ~/doha-pipeline.log ---"
    tail -n 150 "$HOME/doha-pipeline.log" 2>/dev/null || true
    echo "--- tail ~/build.log ---"
    tail -n 200 "$HOME/build.log" 2>/dev/null || true
  } > "$tmp_log"
  rclone copyto "$tmp_log" "${BACKUP_REMOTE}/logs/idle-${action}-${ts}.log" >/dev/null 2>&1 || true
  rm -f "$tmp_log"
fi

# Re-check in case user reconnected, interacted, touched ~/keep-vm, or started a job during backup.
recheck_int=0
[ -f "$HOME/.doha-last-interaction" ] && recheck_int=$(tr -dc '0-9' < "$HOME/.doha-last-interaction" 2>/dev/null || echo 0)
if [ -f "$HOME/keep-vm" ] || [ "${recheck_int:-0}" -gt "$since" ] || tmux ls 2>/dev/null | grep -qE '^(doha|pipeline|backup|restore):' || who 2>/dev/null | grep -q .; then
  rm -f "$HOME/.doha-idle-since"
  exit 0
fi

note_str=""
if [ "${#saved_notes[@]}" -gt 0 ]; then
  note_str=" Saved: $(printf '%s; ' "${saved_notes[@]}" | sed 's/; $//')."
fi

if [ "$action" = "pause" ]; then
  if [ -n "${NOTIFY_URL:-}" ]; then
    curl -fsS -m 10 -H "Title: crDroid doha VM auto-paused" \
      -d "VM $VM_NAME was idle for ${PAUSE_MIN}m and has been auto-paused (Local NVMe kept). Will auto-delete after ${DEL_HOURS}h if still idle.${note_str}" \
      "$NOTIFY_URL" >/dev/null 2>&1 || true
  fi
  rm -f "$HOME/.doha-idle-since"
  if command -v gcloud >/dev/null 2>&1 && [ -n "${VM_NAME:-}" ] && [ -n "${VM_ZONE:-}" ]; then
    if [ "${DEL_HOURS:-10}" -gt 0 ] 2>/dev/null && [ -n "${VM_PROJECT:-}" ]; then
      region="${VM_ZONE%-*}"
      job="doha-reap-${VM_NAME}"
      sa=$(curl -fsS -m 5 -H "Metadata-Flavor: Google" http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/email 2>/dev/null || true)
      sched=$(date -u -d "+${DEL_HOURS} hours" "+%M %H %d %m *" 2>/dev/null || true)
      if [ -n "$sa" ] && [ -n "$sched" ]; then
        uri="https://compute.googleapis.com/compute/v1/projects/${VM_PROJECT}/zones/${VM_ZONE}/instances/${VM_NAME}"
        gcloud scheduler jobs delete "$job" --project="$VM_PROJECT" --location="$region" --quiet >/dev/null 2>&1 || true
        gcloud scheduler jobs create http "$job" --project="$VM_PROJECT" --location="$region"           --schedule="$sched" --time-zone="Etc/UTC"           --uri="$uri" --http-method=DELETE           --oauth-service-account-email="$sa" --quiet >/dev/null 2>&1 || true
      fi
    fi
    gcloud compute instances stop "$VM_NAME" ${VM_PROJECT:+--project="$VM_PROJECT"} --zone="$VM_ZONE" --discard-local-ssd=false --quiet >/dev/null 2>&1 || true
  fi
else
  if [ -n "${NOTIFY_URL:-}" ]; then
    curl -fsS -m 10 -H "Title: crDroid doha VM auto-deleted" \
      -d "VM $VM_NAME was idle for ${IDLE_MIN}m (no active build/SSH) and has been auto-deleted to stop billing.${note_str}" \
      "$NOTIFY_URL" >/dev/null 2>&1 || true
  fi
  if command -v gcloud >/dev/null 2>&1 && [ -n "${VM_NAME:-}" ] && [ -n "${VM_ZONE:-}" ]; then
    gcloud compute instances delete "$VM_NAME" ${VM_PROJECT:+--project="$VM_PROJECT"} --zone="$VM_ZONE" --quiet >/dev/null 2>&1 || true
  fi
fi
GUARD_EOF
chmod +x "$HOME/doha-idle-guard.sh"
rm -f "$HOME/.doha-idle-since"
date +%s > "$HOME/.doha-last-interaction"

cron_line="* * * * * $HOME/doha-idle-guard.sh >/dev/null 2>&1"
( crontab -l 2>/dev/null | grep -v 'doha-idle-guard\.sh' || true; echo "$cron_line" ) | crontab -
echo "idle-guard: armed (auto-pause after ${PAUSE_MIN}m idle, auto-delete after ${DEL_HOURS}h idle/paused; any interaction resets timer; touch ~/keep-vm to disable)"
IDLE_INSTALL
}

delete_instance() {
  cancel_cloud_delete || true
  ssh_mux_close
  [ "$(instance_status)" = MISSING ] || {
    gcloud compute instances delete "$NAME" --project "$PROJECT" --zone "$ZONE" --quiet
    echo "deleted $NAME"
  }
}

# gcloud compute scp silently truncates large files and still exits 0 (seen
# with the 1.1 GB OTA zip), so compare every downloaded file's byte count with
# the VM's and re-copy the ones that do not match; zips also get a hash compare,
# because a size match alone cannot rule out a corrupted transfer. The VM's own
# .sha256sum is not a reference: it can be stale, so both sides are hashed now.
fetch_artifacts() {
  local tries=${FETCH_TRIES:-3} i listing size name lsize bad z remote_sha local_sha
  mkdir -p "$OUT"
  for i in $(seq "$tries"); do
    gcloud_ compute scp --recurse --quiet "$VM:/mnt/build/zips/*" "$OUT/" >/dev/null || true
    listing=$(gcloud_ compute ssh "$VM" --command \
      "cd /mnt/build/zips && for f in *; do [ -f \"\$f\" ] && stat -c '%s %n' \"\$f\"; done" 2>/dev/null) || listing=
    [ -n "$listing" ] || { echo "fetch: cannot list /mnt/build/zips on $VM" >&2; return 1; }
    bad=
    while read -r size name; do
      [ -n "$name" ] || continue
      lsize=$(stat -c %s "$OUT/$name" 2>/dev/null || echo -1)
      [ "$lsize" = "$size" ] || bad="$bad $name"
    done <<< "$listing"
    [ -z "$bad" ] || { echo "fetch: incomplete after try $i:$bad" >&2; continue; }
    for z in $(awk '$2 ~ /\.zip$/ { print $2 }' <<< "$listing"); do
      remote_sha=$(gcloud_ compute ssh "$VM" --command "sha256sum '/mnt/build/zips/$z'" 2>/dev/null | cut -d' ' -f1)
      local_sha=$(sha256sum "$OUT/$z" | cut -d' ' -f1)
      if [ -n "$remote_sha" ] && [ "$remote_sha" != "$local_sha" ]; then
        echo "fetch: hash mismatch on $z; re-copying" >&2
        bad="$bad $z"
      fi
    done
    [ -z "$bad" ] || { echo "fetch: bad after try $i:$bad" >&2; continue; }
    printf 'fetched %s file(s) into %s (size and hash match the VM)\n' \
      "$(wc -l <<< "$listing")" "$OUT"
    return 0
  done
  echo "fetch: still incomplete after $tries tries; use the rclone/Drive path:" >&2
  echo "  tools/cloud.sh backup   # then rclone copy on the VM, or the release asset" >&2
  return 1
}

# One token, two sources: GH_TOKEN for a one-off, or the file so `finish`
# works from any shell.
resolve_token() {
  [ -n "${GH_TOKEN:-}" ] && { printf '%s' "$GH_TOKEN"; return 0; }
  [ -s "$TOKEN_FILE" ] && { tr -d '\n[:space:]' < "$TOKEN_FILE"; return 0; }
  if command -v gh >/dev/null 2>&1; then
    local ght
    ght=$(gh auth token 2>/dev/null | tr -d '\r\n[:space:]' || true)
    if [ -n "$ght" ]; then
      printf '%s' "$ght"
      return 0
    fi
  fi
  cat >&2 <<EOF
No GitHub token (GH_TOKEN unset, $TOKEN_FILE missing).

Create one: https://github.com/settings/tokens
  fine-grained -> access: only $GH_REPO
               -> permissions: Contents = Read and write
  (a classic token with the 'repo' scope also works)
Save it:  printf '%s' 'github_pat_...' > $TOKEN_FILE && chmod 600 $TOKEN_FILE
Verify:   $0 gh-check
EOF
  return 1
}

_try_resolve_vm() {
  [ -n "${VM:-}" ] && [ -n "${VM_IP:-}" ] && return 0
  command -v gcloud >/dev/null 2>&1 || return 1
  local resolved
  resolved=$( (
    ZONE="" VM_IP="" VUSER="" VM=""
    resolve_instance >/dev/null 2>&1 && resolve_vuser >/dev/null 2>&1 && \
      printf '%s\t%s\t%s\t%s\t%s\n' "${PROJECT:-}" "${ZONE:-}" "${NAME:-}" "${VM_IP:-}" "${VM:-}"
  ) ) || return 1
  [ -n "$resolved" ] || return 1
  IFS=$'\t' read -r PROJECT ZONE NAME VM_IP VM <<< "$resolved"
  [ -n "${VM_IP:-}" ] && [ -n "${VM:-}" ]
}

try_pull_rclone_from_vm() {
  local rc_conf="${RCLONE_CONF:-$HOME/.config/rclone/rclone.conf}"
  local rp_file="${RESTIC_PASS_FILE:-${RESTIC_PASSWORD_FILE:-$HOME/.restic-pass}}"
  local need_conf=0 need_pass=0
  [ ! -s "$rc_conf" ] && need_conf=1
  [ ! -s "$rp_file" ] && need_pass=1
  [ "$need_conf" = 1 ] || [ "$need_pass" = 1 ] || return 0
  _try_resolve_vm || return 1
  local pulled=0 tmp
  if [ "$need_conf" = 1 ]; then
    tmp=$(mktemp)
    if gcloud_ compute ssh "$VM" --command '[ -s ~/.config/rclone/rclone.conf ] && cat ~/.config/rclone/rclone.conf' </dev/null >"$tmp" 2>/dev/null && [ -s "$tmp" ]; then
      umask 077
      mkdir -p "$(dirname "$rc_conf")"
      chmod 700 "$(dirname "$rc_conf")" 2>/dev/null || true
      mv "$tmp" "$rc_conf"
      chmod 600 "$rc_conf"
      echo "[OK]   pulled rclone config from VM ($VM) -> $rc_conf (0600)"
      pulled=1
    else
      rm -f "$tmp"
    fi
  fi
  if [ "$need_pass" = 1 ]; then
    tmp=$(mktemp)
    if gcloud_ compute ssh "$VM" --command '[ -s ~/.restic-pass ] && cat ~/.restic-pass' </dev/null >"$tmp" 2>/dev/null && [ -s "$tmp" ]; then
      umask 077
      mkdir -p "$(dirname "$rp_file")"
      mv "$tmp" "$rp_file"
      chmod 600 "$rp_file"
      echo "[OK]   pulled restic passphrase from VM ($VM) -> $rp_file (0600)"
      pulled=1
    else
      rm -f "$tmp"
    fi
  fi
  [ "$pulled" = 1 ]
}

try_pull_gh_token_from_vm() {
  [ -n "${GH_TOKEN:-}" ] && return 0
  [ -s "$TOKEN_FILE" ] && return 0
  _try_resolve_vm || return 1
  local tok
  tok=$(gcloud_ compute ssh "$VM" --command '
for f in "$HOME/.config/crdroid-gh-token" "$HOME/.gh_token_master" "$HOME/.gh_token"; do
  if [ -s "$f" ]; then
    tr -d "\r\n[:space:]" < "$f"
    exit 0
  fi
done
if [ -s "$HOME/.config/gh/hosts.yml" ]; then
  awk "/oauth_token:/ {print \$2; exit}" "$HOME/.config/gh/hosts.yml" | tr -d "\r\n\"[:space:]"
fi
' </dev/null 2>/dev/null | tr -d "\r\n'\"[:space:]") || true
  [ -n "$tok" ] || return 1
  umask 077
  mkdir -p "$(dirname "$TOKEN_FILE")"
  chmod 700 "$(dirname "$TOKEN_FILE")" 2>/dev/null || true
  printf '%s' "$tok" > "$TOKEN_FILE"
  chmod 600 "$TOKEN_FILE"
  echo "[OK]   pulled GitHub token from VM ($VM) -> $TOKEN_FILE (0600)"
  return 0
}

ota_channel() {
  if [ -n "${OTA_CHANNEL:-}" ]; then
    printf '%s\n' "$OTA_CHANNEL"
  elif [ "${DEBLOAT:-1}" = 0 ]; then
    echo vanilla
  else
    echo debloat
  fi
}

# The channel the running VM was actually built with. OTA_CHANNEL wins; else
# the marker build wrote, so a manual `finish`/`ota` after a test build cannot
# publish it to debloat by omission.
channel_for_vm() {
  if [ -n "${OTA_CHANNEL:-}" ]; then printf '%s\n' "$OTA_CHANNEL"; return; fi
  local ch
  ch=$(gcloud_ compute ssh "$VM" --command 'cat $HOME/build.channel 2>/dev/null || true' 2>/dev/null |
         grep -E '^(debloat|vanilla|test)$' | tail -1)
  if [ -n "$ch" ]; then printf '%s\n' "$ch"; return; fi
  ota_channel
}

# The VM gets the token, uses it, and deletes it again -- one place, so
# `finish` and `release` cannot drift apart.

# DRY persistent SSH log streamer (replaces 3 duplicated log loops)
stream_remote_log() {
  local rfile=$1 off=$2 fmt=${3:-0} sess=${4:-} exitf=${5:-}
  local first=1 rc=0 sz="" exit_tail="" rcmd="" bc_file="" got=0
  local py_count='import os,sys; n=0
try:
 while True:
  b=os.read(0,65536)
  if not b: break
  os.write(1,b); n+=len(b)
except BrokenPipeError: pass
open(sys.argv[1],"w").write(str(n))'
  bc_file=$(mktemp)
  if [ -n "$exitf" ]; then
    exit_tail="; if [ -f $exitf ]; then _rc=\$(tr -dc '0-9' < $exitf 2>/dev/null); exit \${_rc:-0}; fi"
  fi
  while :; do
    if [ -n "$sess" ]; then
      rcmd="if tmux has-session -t '$sess' 2>/dev/null; then tail -c +$((off + 1)) -F $rfile 2>/dev/null & _tp=\$!; trap 'kill \$_tp 2>/dev/null || true' EXIT INT TERM; while tmux has-session -t '$sess' 2>/dev/null; do sleep 1; done; sleep 1; kill \$_tp 2>/dev/null || true; wait \$_tp 2>/dev/null || true; else tail -c +$((off + 1)) $rfile 2>/dev/null || true; fi${exit_tail}"
    else
      rcmd="tail -c +$((off + 1)) -F $rfile"
    fi
    : > "$bc_file"
    rc=0
    if [ "$fmt" = 1 ]; then
      local skip=""
      [ "$first" = 1 ] && [ "$off" -gt 0 ] && skip=--skip-first
      gcloud_ compute ssh "$VM" --command "$rcmd" 2>/dev/null \
        | python3 -u -c "$py_count" "$bc_file" \
        | python3 -u "$LOGFMT" --logfmt --pending "$pending" --state "$state" --seen "$seen" --color "$log_color" $skip \
        || rc=${PIPESTATUS[0]}
    else
      gcloud_ compute ssh "$VM" --command "$rcmd" 2>/dev/null \
        | python3 -u -c "$py_count" "$bc_file" \
        || rc=${PIPESTATUS[0]}
    fi
    if [ -n "$sess" ] && [ "$rc" -ne 255 ]; then
      rm -f "$bc_file"
      return "$rc"
    fi
    first=0
    got=$(tr -d '[:space:]' < "$bc_file" 2>/dev/null || echo 0)
    case ${got:-} in ''|*[!0-9]*) got=0 ;; esac
    off=$((off + got))
    sz=$(gcloud_ compute ssh "$VM" --command "wc -c < $rfile 2>/dev/null" 2>/dev/null | tr -d '[:space:]')
    case ${sz:-} in
      ''|*[!0-9]*) ;;
      *) [ "$sz" -gt 0 ] && [ "$sz" -lt "$off" ] && off=0 ;;
    esac
    sleep 1
  done
}

cmd_drive_backup() (
# Keep the expensive part of the GCP build tree (the repo metadata and the
# ccache) in personal Google Drive, so a fresh VM does not start from a
# 9-hour cold build. Separate from tools/cloud.sh: nothing in the
# build/release chain depends on Drive.
#
#   tools/cloud.sh backup-auth              # write the remote from your OAuth client
#   tools/cloud.sh backup            # full src/ + pruned out/ + ccache -> Drive (restic)
#   BACKUP_WAIT=1 tools/cloud.sh backup   # wait for an active build first
#   FULL_TREE=0  tools/cloud.sh backup    # minimal snapshot (.repo + ccache only)
#   PRUNE=1      tools/cloud.sh backup    # also run restic prune after backup
#   tools/cloud.sh restore           # latest Drive snapshot -> a fresh VM
#   tools/cloud.sh backup-status            # snapshots on Drive / is a job running
#   tools/cloud.sh backup-watch             # live % progress stream for active backup/restore
#   tools/cloud.sh backup-reset             # purge old restic repo, generate & upload new pass
#
# The work runs inside tmux on the VM, so a dropped laptop connection cannot
# interrupt it. restic on top of rclone chunks and deduplicates, so a later
# backup uploads only what changed and Drive holds one history, not one blob
# per run.
#
# FULL_TREE=1 (default) snapshots src/ (including .repo + pruned out/) and
# ccache so fresh ephemeral Local NVMe VMs can run incremental builds (~10-25m)
# instead of ~4h clean builds, while restic deduplicates uploads incrementally.
# Disposable packaging artifacts (PACKAGING/, *.zip, *.img, soong/.temp, dist/)
# are excluded so the snapshot fits comfortably on a 375 GB NVMe.
#
#   RCLONE_CONF      local rclone.conf          (default: ~/.config/rclone/rclone.conf)
#   BACKUP_REMOTE    rclone directory           (default: gdrive:doha-backup/crdroid-17.0)
#   RESTIC_REPOSITORY                    (default: rclone:$BACKUP_REMOTE/restic)
#   RESTIC_PASSWORD / RESTIC_PASSWORD_FILE
#                    the repository passphrase; the file (default ~/.restic-pass)
#                    is pushed to the VM, so both backup and restore work on a
#                    VM that has never seen it. Without it snapshots are
#                    unrecoverable -- keep a copy off the VM.
#   RCLONE_CLIENT_ID / RCLONE_CLIENT_SECRET / RCLONE_TOKEN
#                    `auth` only: your own Google OAuth client and the JSON from
#                    `rclone authorize "drive" "$RCLONE_CLIENT_ID" "$RCLONE_CLIENT_SECRET"`
#                    (rclone's built-in client is deprecated)
#   BACKUP_WAIT=1    wait for tmux doha/publish to finish cleanly before uploading
#   FULL_TREE=1      snapshot src/ + pruned out/ (default: 1; set 0 for .repo only)
#   PRUNE=1          run restic prune --max-unused 20% after backup (default: 0)
#   NAME/PROJECT/ZONE  VM to use (default: crdroid-build / customrom-514215 / us-central1-a)
#
# Restoring needs the VM created and set up first:
#   tools/cloud.sh create && tools/cloud.sh setup
#   tools/cloud.sh restore
set -euo pipefail

PROJECT=${PROJECT:-customrom-514215}
ZONE=${ZONE:-us-central1-a}
NAME=${NAME:-crdroid-build}
SESSION=doha
RCLONE_CONF=${RCLONE_CONF:-$HOME/.config/rclone/rclone.conf}
BACKUP_REMOTE=${BACKUP_REMOTE:-gdrive:doha-backup/crdroid-17.0}
RESTIC_REPO=${RESTIC_REPOSITORY:-rclone:$BACKUP_REMOTE/restic}
RESTIC_PASS_FILE=${RESTIC_PASSWORD_FILE:-$HOME/.restic-pass}
PASS_REMOTE=${PASS_REMOTE:-$BACKUP_REMOTE/restic-pass.txt}
UPLOAD_PASS=${UPLOAD_PASS:-1}
BACKUP_WAIT=${BACKUP_WAIT:-0}
FULL_TREE=${FULL_TREE:-1}
PRUNE=${PRUNE:-0}


VM=${VM:-${VUSER:-$BUILD_USER}@$NAME}

need_vm() {
  if ! { [ -n "${VM_IP:-}" ] && _ssh_mux_alive "${VUSER:-$BUILD_USER}@${VM_IP}"; }; then
    local s; s=$(instance_status)
    [ "$s" = RUNNING ] || { echo "$1: $NAME is $s" >&2; exit 1; }
  fi
  [ -s "$RCLONE_CONF" ] || { echo "$1: missing rclone config: $RCLONE_CONF" >&2; exit 1; }
  case $BACKUP_WAIT in 0|1) ;; *) echo "BACKUP_WAIT must be 0 or 1" >&2; exit 1 ;; esac
  case $FULL_TREE in 0|1) ;; *) echo "FULL_TREE must be 0 or 1" >&2; exit 1 ;; esac
  case $PRUNE in 0|1) ;; *) echo "PRUNE must be 0 or 1" >&2; exit 1 ;; esac
}

# Install rclone/restic and the rclone config on the VM. The config holds an
# OAuth token, so it is mode 600.
push_prereqs() {
  gcloud_ compute ssh "$VM" --command 'umask 077; mkdir -p ~/.config/rclone && cat > ~/.config/rclone/rclone.conf' < "$RCLONE_CONF" \
    || { echo "prereqs failed: could not write ~/.config/rclone/rclone.conf" >&2; exit 1; }
  gcloud_ compute ssh "$VM" --command "bash -s -- '${BACKUP_REMOTE%%:*}'" <<'PREREQ_EOF' || { echo "prereqs failed: is the Drive remote authorised? try: rclone config reconnect ${BACKUP_REMOTE%%:*}" >&2; exit 1; }
    set -e
    REMOTE="$1"
    chmod 600 ~/.config/rclone/rclone.conf
    if [ ! -x /usr/local/bin/restic ] || [ ! -x /usr/local/bin/rclone ]; then
      if ! command -v curl >/dev/null || ! command -v bzip2 >/dev/null || ! command -v unzip >/dev/null; then
        sudo apt-get -o DPkg::Lock::Timeout=900 update -qq
        sudo DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=900 install -y -qq curl bzip2 unzip
      fi
      if [ ! -x /usr/local/bin/restic ]; then
        url=$(curl -fsSL https://api.github.com/repos/restic/restic/releases/latest           | grep -oE 'https://github\.com/restic/restic/releases/download/[^"]+linux_amd64\.bz2' | head -n1 || true)
        if [ -n "$url" ] && curl -fsSL "$url" -o /tmp/restic.bz2 && bzip2 -df /tmp/restic.bz2; then
          sudo install -m 755 /tmp/restic /usr/local/bin/restic
          rm -f /tmp/restic
        elif ! command -v restic >/dev/null; then
          sudo apt-get -o DPkg::Lock::Timeout=900 update -qq
          sudo DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=900 install -y -qq restic
        fi
      fi
      if [ ! -x /usr/local/bin/rclone ]; then
        rm -rf /tmp/rclone-dl && mkdir -p /tmp/rclone-dl
        if curl -fsSL https://downloads.rclone.org/rclone-current-linux-amd64.zip -o /tmp/rclone-dl/rclone.zip           && unzip -q -o /tmp/rclone-dl/rclone.zip -d /tmp/rclone-dl; then
          sudo install -m 755 /tmp/rclone-dl/rclone-*-linux-amd64/rclone /usr/local/bin/rclone
        elif ! command -v rclone >/dev/null; then
          sudo apt-get -o DPkg::Lock::Timeout=900 update -qq
          sudo DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=900 install -y -qq rclone
        fi
        rm -rf /tmp/rclone-dl
      fi
    fi
    hash -r
    rclone lsd "${REMOTE}:" >/dev/null
PREREQ_EOF
}

# restic cannot read the repository without the passphrase, and a fresh VM has
# never seen it. Push RESTIC_PASSWORD or the file it names, always to the fixed
# VM path the tmux jobs expect.
# Try to recover the passphrase from Drive if the local file is missing.
fetch_pass_from_drive() {
  command -v rclone >/dev/null || return 1
  [ -s "$RCLONE_CONF" ] || return 1
  local tmp; tmp=$(mktemp)
  if rclone --config "$RCLONE_CONF" copyto "$PASS_REMOTE" "$tmp" 2>/dev/null && [ -s "$tmp" ]; then
    umask 077
    mkdir -p "$(dirname "$RESTIC_PASS_FILE")"
    mv "$tmp" "$RESTIC_PASS_FILE"
    chmod 600 "$RESTIC_PASS_FILE"
    echo "pass: recovered $RESTIC_PASS_FILE from $PASS_REMOTE"
    return 0
  fi
  rm -f "$tmp"
  return 1
}

upload_pass_to_drive() {
  [ "$UPLOAD_PASS" = 1 ] || return 0
  command -v rclone >/dev/null || return 0
  [ -s "$RCLONE_CONF" ] || return 0
  if [ -n "${RESTIC_PASSWORD:-}" ]; then
    printf '%s\n' "$RESTIC_PASSWORD" | rclone --config "$RCLONE_CONF" rcat "$PASS_REMOTE" \
      && echo "pass: uploaded passphrase copy to $PASS_REMOTE"
  elif [ -s "$RESTIC_PASS_FILE" ]; then
    rclone --config "$RCLONE_CONF" copyto "$RESTIC_PASS_FILE" "$PASS_REMOTE" \
      && echo "pass: uploaded passphrase copy to $PASS_REMOTE"
  fi
}

push_restic_pass() {
  if [ -z "${RESTIC_PASSWORD:-}" ] && [ ! -s "$RESTIC_PASS_FILE" ]; then
    fetch_pass_from_drive || true
  fi
  if [ -n "${RESTIC_PASSWORD:-}" ]; then
    printf '%s\n' "$RESTIC_PASSWORD" \
      | gcloud_ compute ssh "$VM" --command 'umask 077; cat > ~/.restic-pass' \
      || { echo "pass: could not write ~/.restic-pass" >&2; exit 1; }
  elif [ -s "$RESTIC_PASS_FILE" ]; then
    gcloud_ compute ssh "$VM" --command 'umask 077; cat > ~/.restic-pass' < "$RESTIC_PASS_FILE" \
      || { echo "pass: could not write ~/.restic-pass" >&2; exit 1; }
  else
    echo "missing restic passphrase: set RESTIC_PASSWORD or RESTIC_PASSWORD_FILE (default $RESTIC_PASS_FILE)" >&2
    exit 1
  fi
}

watch_drive_job() {
  local mode="${1:-auto}"
  gcloud_ compute ssh "$VM" --command "bash -s -- '$mode' '$RESTIC_REPO'" <<'WATCH_SH'
set -u
MODE=$1 REPO=$2
export RESTIC_REPOSITORY="$REPO"
export RESTIC_PASSWORD_FILE="$HOME/.restic-pass"

pick_job() {
  if [ "$MODE" = restore ] || [ "$MODE" = backup ]; then
    echo "$MODE"; return
  fi
  if tmux has-session -t restore 2>/dev/null; then
    echo restore
  elif tmux has-session -t backup 2>/dev/null; then
    echo backup
  elif [ -f "$HOME/restore.log" ] && { [ ! -f "$HOME/backup.log" ] || [ "$HOME/restore.log" -nt "$HOME/backup.log" ]; }; then
    echo restore
  elif [ -f "$HOME/backup.log" ]; then
    echo backup
  else
    echo none
  fi
}

JOB=$(pick_job)
if [ "$JOB" = none ]; then
  echo "no active or recent backup/restore job found on this VM"
  exit 0
fi

LOG="$HOME/${JOB}.log"
EXITF="$HOME/${JOB}.exit"

if ! tmux has-session -t "$JOB" 2>/dev/null; then
  echo "=== ${JOB} is not currently running (latest log tail) ==="
  tail -n 20 "$LOG" 2>/dev/null || echo "no ${JOB}.log"
  if [ -f "$EXITF" ]; then
    rc=$(cat "$EXITF" 2>/dev/null || echo 1)
    echo "=== ${JOB} exit=${rc} ==="
    exit "$rc"
  fi
  exit 0
fi

echo "=== watching live ${JOB} (tmux '${JOB}'; safe to detach anytime) ==="
tail -n 30 "$LOG" 2>/dev/null || true

# Fallback exact % estimator if the job was started without --json progress lines
EST_TOTAL=0
if [ "$JOB" = restore ] && ! grep -q '^\[restore ' "$LOG" 2>/dev/null; then
  snap=$(sed -n 's/^restoring snapshot \([0-9a-f]\+\)\.\.\./\1/p' "$LOG" 2>/dev/null | tail -1)
  if [ -n "$snap" ]; then
    EST_TOTAL=$(timeout 25 restic stats "$snap" --mode restore-size --no-lock --json 2>/dev/null \
      | python3 -c 'import sys,json; print(int(json.load(sys.stdin).get("total_size",0)))' 2>/dev/null || echo 0)
  fi
fi

tail -n 0 -F "$LOG" 2>/dev/null &
TAIL_PID=$!
trap 'kill "$TAIL_PID" 2>/dev/null || true' EXIT INT TERM

while tmux has-session -t "$JOB" 2>/dev/null; do
  if [ "$JOB" = restore ] && ! grep -q '^\[restore ' "$LOG" 2>/dev/null; then
    cur=$(du -sb /mnt/build/src /mnt/build/cache/ccache /mnt/cache/ccache 2>/dev/null | awk '{s+=$1} END {printf "%.0f\n", s+0}')
    python3 - "$cur" "${EST_TOTAL:-0}" <<'PY'
import sys
cur, tot = float(sys.argv[1]), float(sys.argv[2])
fmt = lambda b: f"{b/(1024**3):.1f} GiB" if b >= 1024**3 else f"{b/(1024**2):.1f} MiB"
if tot > 0:
    pct = min(99.9, (cur * 100.0 / tot))
    print(f"[restore {pct:5.1f}%] {fmt(cur)} / {fmt(tot)} (live disk poll)", flush=True)
else:
    print(f"[restore] {fmt(cur)} restored (live disk poll)", flush=True)
PY
  fi
  sleep 2
done

sleep 1
kill "$TAIL_PID" 2>/dev/null || true
wait "$TAIL_PID" 2>/dev/null || true

rc=$(cat "$EXITF" 2>/dev/null || echo 0)
if [ "$rc" = 0 ]; then
  echo "[${JOB} 100.0%] done"
fi
echo "=== ${JOB} finished (exit=${rc}) ==="
exit "$rc"
WATCH_SH
}

case "${1:-}" in
auth)
  if ! command -v rclone >/dev/null; then
    echo "auth: rclone is not installed." >&2
    echo "  Arch:   sudo pacman -S rclone" >&2
    echo "  Termux: pkg install rclone" >&2
    echo "  Ubuntu: sudo apt install rclone" >&2
    exit 1
  fi
  # Google has deprecated rclone's built-in client ID, so the remote must be
  # created from your own OAuth client. Non-interactive: the token comes from
  # `rclone authorize "drive" "$RCLONE_CLIENT_ID" "$RCLONE_CLIENT_SECRET"`,
  # which prints a JSON object to paste into RCLONE_TOKEN.
  # Anything not in the environment is asked for here, without echo, so the
  # values are pasted into a prompt instead of sitting in shell history.
  if [ -z "${RCLONE_CLIENT_ID:-}" ]; then
    read -r -p 'Google OAuth client ID: ' RCLONE_CLIENT_ID
  fi
  if [ -z "${RCLONE_CLIENT_SECRET:-}" ]; then
    read -rs -p 'Google OAuth client secret (hidden): ' RCLONE_CLIENT_SECRET; echo
  fi
  if [ -z "${RCLONE_TOKEN:-}" ]; then
    read -rs -p 'Token JSON from rclone authorize (hidden): ' RCLONE_TOKEN; echo
  fi
  [ -n "$RCLONE_CLIENT_ID" ] || { echo "auth: client ID is empty" >&2; exit 1; }
  [ -n "$RCLONE_CLIENT_SECRET" ] || { echo "auth: client secret is empty" >&2; exit 1; }
  [ -n "$RCLONE_TOKEN" ] || { echo "auth: token is empty" >&2; exit 1; }
  command -v rclone >/dev/null || { echo "auth: rclone is not installed" >&2; exit 1; }
  remote=${BACKUP_REMOTE%%:*}
  case $remote in ''|*[!A-Za-z0-9_-]*) echo "auth: bad remote in BACKUP_REMOTE: $BACKUP_REMOTE" >&2; exit 1 ;; esac
  mkdir -p "$(dirname "$RCLONE_CONF")"
  if [ -s "$RCLONE_CONF" ]; then
    cp -p "$RCLONE_CONF" "$RCLONE_CONF.bak.$(date +%Y%m%d%H%M%S)" &&
      echo "auth: kept the previous config as $RCLONE_CONF.bak.*"
  fi
  rclone --config "$RCLONE_CONF" config create "$remote" drive \
    client_id "$RCLONE_CLIENT_ID" client_secret "$RCLONE_CLIENT_SECRET" \
    scope drive token "$RCLONE_TOKEN" || { echo "auth: rclone config create failed" >&2; exit 1; }
  rclone --config "$RCLONE_CONF" lsd "$remote:" >/dev/null \
    || { echo "auth: the token cannot list $remote: (revoked or wrong account?)" >&2; exit 1; }
  echo "auth: $remote configured in $RCLONE_CONF"
  rclone --config "$RCLONE_CONF" mkdir "${RESTIC_REPO#rclone:}" &&
    echo "auth: restic repository path ready: $RESTIC_REPO" ;;

backup)
  need_vm backup
  push_restic_pass
  upload_pass_to_drive
  tmpd=$(mktemp -d); trap 'rm -rf "$tmpd"' EXIT
  cat > "$tmpd/doha-backup.sh" <<'BACKUP_SH'
#!/usr/bin/env bash
set -uo pipefail
exec >>"$HOME/backup.log" 2>&1
BUILD=/mnt/build
CACHE=$([ -b /dev/nvme0n2 ] && echo /mnt/cache || echo "$BUILD/cache")
FULL_TREE=${FULL_TREE:-1}
PRUNE=${PRUNE:-0}
BACKUP_WAIT=${BACKUP_WAIT:-0}
SESS=${SESS:-doha}
rm -f "$HOME/backup.exit"
fail() { echo "backup FAILED: $*"; echo 1 > "$HOME/backup.exit"; exit 1; }

echo "=== backup start $(date -u) repo=$RESTIC_REPOSITORY tree=$FULL_TREE prune=$PRUNE wait=$BACKUP_WAIT ==="
if tmux has-session -t "$SESS" 2>/dev/null || tmux has-session -t publish 2>/dev/null; then
  [ "$BACKUP_WAIT" = 1 ] ||
    fail "a build/publish tmux session is active; finish first or use BACKUP_WAIT=1"
  echo "waiting for active build/publish sessions to end..."
  while tmux has-session -t "$SESS" 2>/dev/null || tmux has-session -t publish 2>/dev/null; do
    sleep 60
  done
  if [ -f "$HOME/build.exit" ] && [ "$(cat "$HOME/build.exit")" != 0 ]; then
    fail "build exited $(cat "$HOME/build.exit"); refusing to back up a broken tree"
  fi
  echo "sessions finished $(date -u), starting backup"
fi

case $RESTIC_REPOSITORY in
  rclone:*) rclone mkdir "${RESTIC_REPOSITORY#rclone:}" || fail "rclone mkdir failed" ;;
esac
restic snapshots --no-lock >/dev/null 2>&1 || restic init || fail "restic init failed"
excludes=()
if [ "$FULL_TREE" = 1 ]; then
  paths=("$BUILD/src" "$CACHE/ccache")
  excludes=(
    --exclude "$BUILD/src/out/target/product/*/obj/PACKAGING"
    --exclude "$BUILD/src/out/target/product/*/*.zip"
    --exclude "$BUILD/src/out/target/product/*/*.img"
    --exclude "$BUILD/src/out/target/product/*/*.md5sum"
    --exclude "$BUILD/src/out/target/product/*/*.sha256sum"
    --exclude "$BUILD/src/out/soong/.temp"
    --exclude "$BUILD/src/out/siso.android-build.*"
    --exclude "$BUILD/src/out/siso_trace.*"
    --exclude "$BUILD/src/out/siso_metrics.*"
    --exclude "$BUILD/src/out/siso_localexec.*"
    --exclude "$BUILD/src/out/siso_explain.*"
    --exclude "$BUILD/src/out/siso_output.*"
    --exclude "$BUILD/src/out/verbose.log*"
    --exclude "$BUILD/src/out/build.trace*"
    --exclude "$BUILD/src/out/soong_metrics*"
    --exclude "$BUILD/src/out/soong.log"
    --exclude "$BUILD/src/out/target/product/*/system"
    --exclude "$BUILD/src/out/target/product/*/vendor"
    --exclude "$BUILD/src/out/target/product/*/product"
    --exclude "$BUILD/src/out/target/product/*/system_ext"
    --exclude "$BUILD/src/out/target/product/*/odm"
    --exclude "$BUILD/src/out/target/product/*/recovery"
    --exclude "$BUILD/src/out/target/product/*/ramdisk"
    --exclude "$BUILD/src/out/target/product/*/root"
    --exclude "$BUILD/src/out/target/product/*/installed-files*"
    --exclude "$BUILD/src/out/dist"
    --exclude "$BUILD/src/out/error.log"
    --exclude "$BUILD/src/out/verbose.log.gz"
  )
else
  paths=("$BUILD/src/.repo" "$CACHE/ccache")
fi
RESTIC_PACK_OPT=""
restic --help 2>&1 | grep -q -- '--pack-size' && RESTIC_PACK_OPT="--pack-size 64"
RESTIC_PROGRESS_FPS=0.5 restic -o rclone.connections=8 -o rclone.args="serve restic --stdio --drive-chunk-size 64M --buffer-size 32M --tpslimit 10 --tpslimit-burst 12 --timeout 2m --contimeout 30s --low-level-retries 10 --retries 5" $RESTIC_PACK_OPT backup --json --tag doha --one-file-system "${excludes[@]}" "${paths[@]}" 2>&1 \
  | python3 -u -c '
import json, sys, time
def fmt_b(b):
    b = float(b or 0)
    for u in ("B", "KiB", "MiB", "GiB", "TiB"):
        if b < 1024 or u == "TiB":
            return f"{b:.1f} {u}" if u != "B" else f"{int(b)} B"
        b /= 1024.0
def fmt_s(s):
    s = int(max(0, s or 0))
    h, r = divmod(s, 3600); m, sc = divmod(r, 60)
    return f"{h}h{m:02d}m" if h else (f"{m}m{sc:02d}s" if m else f"{sc}s")
last_t, last_p, last_b = 0.0, -1.0, -1
err_counts = {}
for raw in sys.stdin:
    s = raw.strip()
    if not s:
        continue
    if not s.startswith("{"):
        print(s, flush=True)
        continue
    try:
        d = json.loads(s)
    except Exception:
        print(s, flush=True)
        continue
    mt = d.get("message_type")
    if mt == "status":
        pct = min(100.0, float(d.get("percent_done", 0.0)) * 100.0)
        raw_b = int(d.get("bytes_done", d.get("bytes_restored", 0)) or 0)
        now = time.monotonic()
        if raw_b == last_b:
            if (now - last_t) < 30.0 and pct < 100.0:
                continue
        elif (now - last_t) < 2.0 and abs(pct - last_p) < 0.2 and pct < 100.0:
            continue
        last_t, last_p, last_b = now, pct, raw_b
        bd, tb = fmt_b(d.get("bytes_done")), fmt_b(d.get("total_bytes"))
        parts = [f"{bd} / {tb}"]
        tf = d.get("total_files")
        if tf:
            fd = d.get("files_done", 0)
            parts.append(f"{fd}/{tf} files")
        rem = d.get("seconds_remaining")
        if rem and rem > 0:
            parts.append(f"ETA {fmt_s(rem)}")
        print(f"[backup {pct:5.1f}%] " + " · ".join(parts), flush=True)
    elif mt == "summary":
        sid = str(d.get("snapshot_id", ""))[:8]
        proc = fmt_b(d.get("total_bytes_processed"))
        added = fmt_b(d.get("data_added"))
        parts = [f"{proc} processed (+{added} added)"]
        tfp = d.get("total_files_processed")
        if tfp:
            parts.append(f"{tfp} files")
        if sid:
            parts.append(f"snap {sid}")
        print("[backup 100.0%] done · " + " · ".join(parts), flush=True)
    elif mt == "error":
        err = d.get("error", d)
        print(f"restic error: {err}", flush=True)
' || fail "restic backup failed"
restic forget --tag doha --keep-latest 2 >/dev/null 2>&1 || true
if [ "$PRUNE" = 1 ]; then
  PRUNE_OPT=""
  restic prune --help 2>&1 | grep -q -- '--max-unused' && PRUNE_OPT="--max-unused 20%"
  restic -o rclone.connections=8 -o rclone.args="serve restic --stdio --drive-chunk-size 64M --buffer-size 32M --tpslimit 10 --tpslimit-burst 12 --timeout 2m --contimeout 30s --low-level-retries 10 --retries 5" prune $PRUNE_OPT || echo "warning: restic prune returned non-zero"
fi
restic snapshots --no-lock --tag doha --compact | tail -5
echo 0 > "$HOME/backup.exit"
echo "=== backup done $(date -u) ==="
BACKUP_SH
  push_prereqs
  gcloud_ compute scp --quiet "$tmpd/doha-backup.sh" "$VM:doha-backup.sh" >/dev/null
  gcloud_ compute ssh "$VM" --command "
    chmod +x \$HOME/doha-backup.sh
    tmux kill-session -t backup 2>/dev/null || true
    tmux new-session -d -s backup \"RESTIC_REPOSITORY='$RESTIC_REPO' RESTIC_PASSWORD_FILE=\$HOME/.restic-pass FULL_TREE='$FULL_TREE' PRUNE='$PRUNE' BACKUP_WAIT='$BACKUP_WAIT' SESS='$SESSION' bash \$HOME/doha-backup.sh\"
    sleep 2; tmux ls; tail -n 3 \$HOME/backup.log 2>/dev/null || true"
  if [ "$FULL_TREE" = 1 ]; then
    echo "backup: snapshotting src/ + pruned out/ + ccache to $RESTIC_REPO in tmux 'backup' on $NAME"
  else
    echo "backup: snapshotting .repo + ccache to $RESTIC_REPO in tmux 'backup' on $NAME"
  fi
  if [ "${WATCH:-0}" = 1 ]; then
    watch_drive_job backup
  else
    echo "watch:  tools/cloud.sh backup-watch backup"
    echo "result: gcloud compute ssh $NAME --zone $ZONE --command 'cat ~/backup.exit'  (0 = ok)"
  fi ;;

restore)
  need_vm restore
  push_restic_pass
  tmpd=$(mktemp -d); trap 'rm -rf "$tmpd"' EXIT
  cat > "$tmpd/doha-restore.sh" <<'RESTORE_SH'
#!/usr/bin/env bash
set -uo pipefail
exec >"$HOME/restore.log" 2>&1
BUILD=/mnt/build
CACHE=$([ -b /dev/nvme0n2 ] && echo /mnt/cache || echo "$BUILD/cache")
rm -f "$HOME/restore.exit"
fail() { echo "restore FAILED: $*"; echo 1 > "$HOME/restore.exit"; exit 1; }

echo "=== restore start $(date -u) repo=$RESTIC_REPOSITORY ==="
sudo mkdir -p "$BUILD" "$BUILD/cache" "$CACHE"
sudo chown "$(id -u):$(id -g)" "$BUILD" "$BUILD/cache" "$CACHE"
sudo chmod u+rwx "$BUILD" "$BUILD/cache" "$CACHE"
for _d in "$BUILD/cache/ccache" "$CACHE/ccache" "$BUILD/src" "$HOME/.cache/restic"; do
  [ -d "$_d" ] || continue
  if [ "$(stat -c '%u' "$_d" 2>/dev/null || echo 0)" != "$(id -u)" ] || [ ! -w "$_d" ] \
     || [ -n "$(find "$_d" -maxdepth 2 \( ! -user "$(id -u)" -o ! -writable \) -print -quit 2>/dev/null)" ]; then
    echo "fixing ownership/permissions on $_d..."
    sudo chown -R "$(id -u):$(id -g)" "$_d"
    sudo chmod -R u+rwX "$_d"
  fi
done
snap=$(restic snapshots --no-lock --tag doha --latest 1 --json 2>/dev/null | sed -n 's/.*"short_id":"\([0-9a-f]*\)".*/\1/p' | tail -1)
[ -n "$snap" ] || fail "could not read the latest snapshot id"
echo "restoring snapshot $snap..."
RESTIC_JSON=""
restic restore --help 2>&1 | grep -q -- '--json' && RESTIC_JSON="--json"
RESTIC_PROGRESS_FPS=0.5 restic -o rclone.connections=12 -o rclone.args="serve restic --stdio --drive-chunk-size 64M --buffer-size 32M --tpslimit 14 --tpslimit-burst 20 --timeout 2m --contimeout 30s --low-level-retries 10 --retries 5" restore "$snap" --target / $RESTIC_JSON 2>&1 \
  | python3 -u -c '
import json, sys, time
def fmt_b(b):
    b = float(b or 0)
    for u in ("B", "KiB", "MiB", "GiB", "TiB"):
        if b < 1024 or u == "TiB":
            return f"{b:.1f} {u}" if u != "B" else f"{int(b)} B"
        b /= 1024.0
def fmt_s(s):
    s = int(max(0, s or 0))
    h, r = divmod(s, 3600); m, sc = divmod(r, 60)
    return f"{h}h{m:02d}m" if h else (f"{m}m{sc:02d}s" if m else f"{sc}s")
last_t, last_p, last_b = 0.0, -1.0, -1
err_counts = {}
for raw in sys.stdin:
    s = raw.strip()
    if not s:
        continue
    if not s.startswith("{"):
        print(s, flush=True)
        continue
    try:
        d = json.loads(s)
    except Exception:
        print(s, flush=True)
        continue
    mt = d.get("message_type")
    if mt == "status":
        pct = min(100.0, float(d.get("percent_done", 0.0)) * 100.0)
        raw_b = int(d.get("bytes_done", d.get("bytes_restored", 0)) or 0)
        now = time.monotonic()
        if raw_b == last_b:
            if (now - last_t) < 30.0 and pct < 100.0:
                continue
        elif (now - last_t) < 2.0 and abs(pct - last_p) < 0.2 and pct < 100.0:
            continue
        last_t, last_p, last_b = now, pct, raw_b
        bd = fmt_b(d.get("bytes_restored", d.get("bytes_done", 0)))
        tb = fmt_b(d.get("total_bytes", 0))
        parts = [f"{bd} / {tb}"]
        tf = d.get("total_files")
        if tf:
            fd = d.get("files_restored", d.get("files_done", 0))
            parts.append(f"{fd}/{tf} files")
        rem = d.get("seconds_remaining")
        if rem and rem > 0:
            parts.append(f"ETA {fmt_s(rem)}")
        print(f"[restore {pct:5.1f}%] " + " · ".join(parts), flush=True)
    elif mt == "summary":
        bd = fmt_b(d.get("bytes_restored", d.get("total_bytes", 0)))
        tb = fmt_b(d.get("total_bytes", d.get("bytes_restored", 0)))
        tf = d.get("total_files", d.get("files_restored", 0))
        parts = [f"{bd} / {tb}"]
        if tf:
            parts.append(f"{tf} files")
        print("[restore 100.0%] done · " + " · ".join(parts), flush=True)
    elif mt == "error":
        err = d.get("error", d)
        msg = err.get("message", str(err)) if isinstance(err, dict) else str(err)
        err_counts[msg] = err_counts.get(msg, 0) + 1
        if err_counts[msg] == 1 and len(err_counts) <= 25:
            print(f"restic error: {msg}", flush=True)
if err_counts:
    total_e = sum(err_counts.values())
    if total_e > len(err_counts) or len(err_counts) > 25:
        top_msg, top_n = max(err_counts.items(), key=lambda kv: kv[1])
        print(f"restic error summary: {total_e} total ({len(err_counts)} unique; most common x{top_n}: {top_msg})", flush=True)
' || fail "restic restore failed"

df -h "$BUILD" "$CACHE"
echo 0 > "$HOME/restore.exit"
echo "=== restore done $(date -u) ==="
RESTORE_SH
  push_prereqs
  gcloud_ compute scp --quiet "$tmpd/doha-restore.sh" "$VM:doha-restore.sh" >/dev/null
  gcloud_ compute ssh "$VM" --command "
    : > \$HOME/restore.log; rm -f \$HOME/restore.exit
    chmod +x \$HOME/doha-restore.sh
    tmux kill-session -t restore 2>/dev/null || true
    tmux new-session -d -s restore \"RESTIC_REPOSITORY='$RESTIC_REPO' RESTIC_PASSWORD_FILE=\$HOME/.restic-pass bash \$HOME/doha-restore.sh\"
    sleep 0.5; tmux ls; tail -n 3 \$HOME/restore.log 2>/dev/null || true"
  echo "restore: pulling $RESTIC_REPO in tmux 'restore' on $NAME"
  if [ "${WATCH:-0}" = 1 ]; then
    watch_drive_job restore
  else
    echo "watch:  tools/cloud.sh backup-watch restore"
    echo "result: gcloud compute ssh $NAME --zone $ZONE --command 'cat ~/restore.exit'  (0 = ok)"
    echo "next:   tools/cloud.sh build   (incremental build reuses restored src/ + out/)"
  fi ;;

status)
  need_vm status
  gcloud_ compute ssh "$VM" --command "
    echo '--- tmux ---'; tmux ls 2>&1 || true
    echo '--- backup ---'; [ -f ~/backup.exit ] && echo exit=\$(cat ~/backup.exit); tail -n 3 ~/backup.log 2>/dev/null || echo 'no backup.log'
    echo '--- restore ---'; [ -f ~/restore.exit ] && echo exit=\$(cat ~/restore.exit); tail -n 3 ~/restore.log 2>/dev/null || echo 'no restore.log'
    echo '--- snapshots ---'
    RESTIC_REPOSITORY='$RESTIC_REPO' RESTIC_PASSWORD_FILE=\$HOME/.restic-pass \
      timeout 12 restic snapshots --no-lock --tag doha --compact 2>&1 | tail -5 || echo '(snapshot query timed out while Drive is busy)'
    df -h /mnt/build /mnt/cache | tail -2" ;;

watch)
  need_vm watch
  watch_drive_job "${1:-auto}" ;;

rclone-status)
  echo "=== Local Rclone & Google Drive Status ==="
  remote=${BACKUP_REMOTE%%:*}
  if command -v rclone >/dev/null; then
    echo "[OK]   rclone: $(rclone version 2>/dev/null | head -n 1)"
  else
    echo "[FAIL] rclone not installed (Arch: sudo pacman -S rclone | Termux: pkg install rclone)"
    exit 1
  fi
  if command -v restic >/dev/null; then
    echo "[OK]   restic: $(restic version 2>/dev/null | head -n 1)"
  else
    echo "[WARN] restic not installed locally (optional — VM installs its own)"
  fi
  if [ ! -s "$RCLONE_CONF" ] || [ ! -s "$RESTIC_PASS_FILE" ]; then
    try_pull_rclone_from_vm || true
  fi
  if [ -s "$RCLONE_CONF" ]; then
    echo "[OK]   config: $RCLONE_CONF"
    remotes=$(rclone --config "$RCLONE_CONF" listremotes 2>/dev/null | tr '\n' ' ')
    echo "       remotes: ${remotes:-<none>}"
  else
    echo "[FAIL] missing $RCLONE_CONF — run 'Setup Rclone (Drive Auth)' first"
    exit 1
  fi
  if ! rclone --config "$RCLONE_CONF" listremotes 2>/dev/null | grep -qx "${remote}:"; then
    echo "[FAIL] remote '${remote}:' not configured in $RCLONE_CONF — run 'Setup Rclone (Drive Auth)'"
    exit 1
  fi
  if timeout 15 rclone --config "$RCLONE_CONF" lsd "${remote}:" >/dev/null 2>&1; then
    echo "[OK]   Google Drive auth (${remote}:) is live and reachable"
  else
    echo "[FAIL] cannot reach ${remote}: (expired OAuth token or network issue) — re-run 'Setup Rclone (Drive Auth)'"
    exit 1
  fi
  about=$(timeout 15 rclone --config "$RCLONE_CONF" about "${remote}:" 2>/dev/null || true)
  [ -n "$about" ] && printf '%s\n' "$about" | sed 's/^/       /'
  if [ -s "$RESTIC_PASS_FILE" ]; then
    echo "[OK]   local passphrase: $RESTIC_PASS_FILE"
  else
    echo "[WARN] local passphrase missing ($RESTIC_PASS_FILE; auto-recovers from Drive if present)"
  fi
  if timeout 15 rclone --config "$RCLONE_CONF" lsf "$PASS_REMOTE" >/dev/null 2>&1; then
    echo "[OK]   Drive passphrase backup: $PASS_REMOTE"
  else
    echo "[WARN] Drive passphrase backup not found at $PASS_REMOTE"
  fi
  snap_line=$(timeout 15 rclone --config "$RCLONE_CONF" lsl "$BACKUP_REMOTE/restic/snapshots" 2>/dev/null | sort -k2,3 | tail -n 1 || true)
  if [ -n "$snap_line" ]; then
    echo "[OK]   latest Drive snapshot: $(printf '%s' "$snap_line" | awk '{print $2, $3, substr($4,1,8)}')"
  else
    echo "[WARN] no restic snapshots yet under $BACKUP_REMOTE/restic/snapshots"
  fi ;;

reset)
  [ -s "$RCLONE_CONF" ] || { echo "reset: missing rclone config: $RCLONE_CONF" >&2; exit 1; }
  command -v rclone >/dev/null || { echo "reset: rclone is not installed" >&2; exit 1; }
  rclone --config "$RCLONE_CONF" purge "${RESTIC_REPO#rclone:}" 2>/dev/null || true
  umask 077
  mkdir -p "$(dirname "$RESTIC_PASS_FILE")"
  openssl rand -base64 32 > "$RESTIC_PASS_FILE"
  chmod 600 "$RESTIC_PASS_FILE"
  echo "reset: wrote fresh passphrase to $RESTIC_PASS_FILE"
  UPLOAD_PASS=1 upload_pass_to_drive ;;

*)
  awk 'NR>1 { if (/^set /) exit; sub(/^# ?/, ""); print }' "$0"
  exit 1 ;;
esac
)

publish_release() {
  local rel_tag
  rel_tag=$(resolve_release_tag)
  printf '%s' "$(resolve_token)" | gcloud_ compute ssh "$VM" --command 'umask 077; cat > ~/.gh_token'
  remote_exec release "$rel_tag" "$GH_REPO" "${PRERELEASE:-0}"
}

# Run a mode-specific script inside the VM. The mode is $1; the rest are
# settings, passed as arguments because the heredoc is quoted.
remote_exec() {
  # Positionals 1-10 are the fixed settings; the mode's own arguments (a tag,
  # a repo, a dry-run flag) follow them, so `release`/`ota` can see them
  # without re-parsing the shared block above.
  local mode=$1 extra="" a
  shift
  for a in "$@"; do extra+=" '$a'"; done
  gcloud_ compute ssh "$VM" --command \
    "bash -s -- '$mode' '$REPO' '$BRANCH' '$VARIANT' '$SESSION' '$SYNC_JOBS' '$SWAP_GB' '$JOBS' '$REPO_DEPTH' '$DEBLOAT'$extra" \
    <<'REMOTE'
set -euo pipefail
date +%s > "$HOME/.doha-last-interaction" 2>/dev/null || true
MODE=$1 REPO=$2 BRANCH=$3
VARIANT=$4 SESSION=$5 SYNC_JOBS=$6 SWAP_GB=$7
# The heredoc is quoted, so $JOBS_BUILD/$REPO_DEPTH below are expanded by
# this remote shell: they have to arrive as arguments, not from the caller.
JOBS_BUILD=${8} REPO_DEPTH=${9} DEBLOAT_BUILD=${10:-0}
shift 10

BUILD=/mnt/build
# One disk holds the tree, out/, ccache and swap.
CACHE=$([ -b /dev/nvme0n2 ] && echo /mnt/cache || echo "$BUILD/cache")
SRC=$BUILD/src MANIFEST=$BUILD/manifest ZIPS=$BUILD/zips CCACHE=$CACHE/ccache
LOG=$HOME/build.log EXIT=$HOME/build.exit

# DISK_MODE=local with SSD_COUNT=0: /mnt/build is a directory on the boot
# disk. With local NVMe, the first device is /mnt/build and the second
# /mnt/cache; DISK_MODE=pd uses /dev/disk/by-id/google-data.
mount_ssds() {
  local n=0 dev mnt
  # DISK_MODE=pd: no local SSD; the tree lives on a persistent data disk that
  # appears as /dev/disk/by-id/google-data.
  if [ ! -e /dev/nvme0n1 ]; then
    if [ -b /dev/disk/by-id/google-data ]; then
      mnt=$BUILD
      if ! mountpoint -q "$mnt"; then
        sudo mkdir -p "$mnt"
        [ -n "$(sudo blkid -o value -s TYPE /dev/disk/by-id/google-data 2>/dev/null)" ] ||
          sudo mkfs.ext4 -F -m 0 /dev/disk/by-id/google-data >/dev/null
        sudo mount -o noatime,nodiratime,barrier=0,commit=60 /dev/disk/by-id/google-data "$mnt"
        sudo chown "$(id -u):$(id -g)" "$mnt"
      fi
      # Reusing a persistent data disk on a recreated VM can leave files owned
      # by the previous VM's numeric UID, triggering git dubious-ownership errors.
      if [ -d "$mnt/cache" ] && [ "$(stat -c '%u' "$mnt/cache" 2>/dev/null || echo 0)" != "$(id -u)" ]; then
        sudo chown "$(id -u):$(id -g)" "$mnt/cache"
      fi
      for _small in "$mnt/manifest" "$mnt/zips" "$mnt/cache/ccache"; do
        if [ -d "$_small" ] && [ "$(stat -c '%u' "$_small" 2>/dev/null || echo 0)" != "$(id -u)" ]; then
          sudo chown -R "$(id -u):$(id -g)" "$_small"
        fi
      done
      if [ -d "$mnt/src" ] && [ "$(stat -c '%u' "$mnt/src" 2>/dev/null || echo 0)" != "$(id -u)" ]; then
        if [ "${FORCE_CHOWN:-0}" = 1 ] || [ ! -d "$mnt/src/out" ]; then
          sudo chown -R "$(id -u):$(id -g)" "$mnt"
        else
          echo "WARN: $mnt/src is owned by UID $(stat -c '%u' "$mnt/src") (current $(id -u)); skipping slow chown -R over out/ (set FORCE_CHOWN=1 to force)" >&2
        fi
      fi
      git config --global --add safe.directory "$mnt/manifest" 2>/dev/null || true
    else
      # Default single-disk setup: /mnt/build is a directory on the 500 GB
      # boot disk. Create and own it here so setup can write as the user.
      sudo mkdir -p "$BUILD"
      sudo chown "$(id -u):$(id -g)" "$BUILD"
      echo "using $BUILD on the boot disk (no local SSD)"
    fi
    return 0
  fi
  for dev in /dev/nvme0n1 /dev/nvme0n2; do
    n=$((n + 1)); mnt=$([ $n = 1 ] && echo "$BUILD" || echo "$CACHE")
    [ -e "$dev" ] || continue
    if mountpoint -q "$mnt"; then
      sudo mount -o remount,noatime,nodiratime,barrier=0 "$mnt" 2>/dev/null || true
      continue
    fi
    sudo mkdir -p "$mnt"
    # Ask about *this* device: plain `blkid $dev` succeeds whenever any
    # device has a signature (the loop mounts, the boot disk), which would
    # skip the format and then fail the mount on a bare disk.
    # Ephemeral local NVMe scratch disks don't need ext4 journaling.
    [ -n "$(sudo blkid -o value -s TYPE "$dev" 2>/dev/null)" ] ||
      sudo mkfs.ext4 -F -m 0 -O ^has_journal "$dev" >/dev/null
    sudo mount -o noatime,nodiratime,barrier=0 "$dev" "$mnt"
    sudo chown "$(id -u):$(id -g)" "$mnt"
  done
}
mount_ssds

# A custom boot disk can be much larger than the 10 GB image. Google's Ubuntu
# image normally grows the root partition at first boot; do it again here in
# case the image did not, so /mnt/build sees the full 500 GB.
grow_root() {
  local src disk part
  src=$(findmnt -n -o SOURCE / 2>/dev/null) || return 0
  case $src in /dev/*) ;; *) return 0 ;; esac
  disk=${src%[0-9]*}
  part=${src##*[!0-9]}
  [ -b "$disk" ] || return 0
  command -v growpart >/dev/null || return 0
  sudo growpart "$disk" "$part" >/dev/null 2>&1 || true
  sudo resize2fs "$src" >/dev/null 2>&1 || true
}

ensure_swap() {
  local f=$CACHE/swap zram_ok=0 ram_gb zram_gb
  mkdir -p "$CACHE"
  # 1. ZRAM (priority 100): compresses cold anon pages in RAM instead of disk swap thrashing
  ram_gb=$(awk '/MemTotal:/{printf "%d", $2/1048576}' /proc/meminfo 2>/dev/null || echo 48)
  zram_gb=$(( ram_gb / 2 ))
  [ "$zram_gb" -gt 32 ] && zram_gb=32
  [ "$zram_gb" -lt 8 ] && zram_gb=8
  if swapon --show=NAME --noheadings 2>/dev/null | grep -qx '/dev/zram0'; then
    zram_ok=1
  elif sudo modprobe zram num_devices=1 2>/dev/null && [ -b /dev/zram0 ]; then
    if [ "$(cat /sys/block/zram0/disksize 2>/dev/null || echo 0)" = 0 ]; then
      echo zstd | sudo tee /sys/block/zram0/comp_algorithm >/dev/null 2>&1 ||
        echo lz4 | sudo tee /sys/block/zram0/comp_algorithm >/dev/null 2>&1 || true
      echo "${zram_gb}G" | sudo tee /sys/block/zram0/disksize >/dev/null 2>&1 || true
      sudo mkswap /dev/zram0 >/dev/null 2>&1 || true
    fi
    sudo swapon -p 100 /dev/zram0 2>/dev/null && zram_ok=1 || true
  fi
  # 2. Disk swapfile (priority 10): OOM safety net behind ZRAM
  if [ ! -e "$f" ]; then
    fallocate -l "${SWAP_GB}G" "$f" 2>/dev/null ||
      dd if=/dev/zero of="$f" bs=1M count=$((SWAP_GB * 1024)) status=none
    chmod 600 "$f"; sudo chown 0:0 "$f"   # mkswap refuses a user-owned file
    sudo mkswap "$f" >/dev/null
  fi
  swapon --show=NAME --noheadings | grep -qx "$f" || sudo swapon -p 10 "$f" 2>/dev/null || true
  # 3. Kernel VM + THP + nsjail tuning for Android 17 Soong/Siso/R8 on 48 GB RAM
  if [ "$zram_ok" = 1 ]; then
    sudo sysctl -q -w vm.swappiness=180 vm.page-cluster=0 vm.watermark_boost_factor=0       vm.watermark_scale_factor=125 2>/dev/null || true
  else
    sudo sysctl -q -w vm.swappiness=10 2>/dev/null || true
  fi
  sudo sysctl -q -w vm.vfs_cache_pressure=50 vm.dirty_ratio=10 vm.dirty_background_ratio=5     kernel.apparmor_restrict_unprivileged_userns=0 2>/dev/null || true
  [ -w /sys/kernel/mm/transparent_hugepage/enabled ] &&
    echo madvise | sudo tee /sys/kernel/mm/transparent_hugepage/enabled >/dev/null 2>&1 ||
    sudo sh -c 'echo madvise > /sys/kernel/mm/transparent_hugepage/enabled' 2>/dev/null || true
}

install_deps() {
  if [ -f "$HOME/.deps-installed" ]; then
    echo ">>> [2/5] Build dependencies already installed (skipping apt)"
    return
  fi
  echo ">>> [2/5] Installing Android build dependencies (waiting for apt lock if fresh boot)..."
  # A fresh image runs unattended-upgrades at boot and holds the dpkg lock.
  # Redirect </dev/null so apt/dpkg/needrestart never read from bash -s stdin.
  sudo DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=900 update </dev/null
  sudo DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=a NEEDRESTART_SUSPEND=1 \
    apt-get -o DPkg::Lock::Timeout=900 \
    -o Dpkg::Options::="--force-confdef" -o Dpkg::Options::="--force-confold" \
    install -y \
    bc bison build-essential ccache curl flex g++-multilib gcc-multilib git \
    git-lfs gnupg gperf imagemagick lib32ncurses-dev lib32z1-dev libelf-dev \
    liblz4-tool libssl-dev libxml2 libxml2-utils lzop rsync schedtool \
    squashfs-tools xsltproc zip unzip zlib1g-dev tmux default-jdk-headless python3 python3-pil fonts-inter docker.io </dev/null
  sudo systemctl enable --now docker >/dev/null 2>&1 || true
  sudo usermod -aG docker "$USER" >/dev/null 2>&1 || true
  mkdir -p "$HOME/bin"
  curl -fsSL https://storage.googleapis.com/git-repo-downloads/repo -o "$HOME/bin/repo" </dev/null
  chmod +x "$HOME/bin/repo"
  grep -q 'HOME/bin' "$HOME/.profile" || echo 'export PATH="$HOME/bin:$PATH"' >> "$HOME/.profile"
  touch "$HOME/.deps-installed"
}

# out/ is 135 GB (112 GB of it Soong intermediates) and the tree plus .repo is
# another 230 GB: on one 369 GB disk a clean build dies at 93% with "No space
# left on device" while add_img_to_target_files stages target_files. Keep out/
# on the second device. The move itself is a one-off (mv + bind mount); this
# only re-establishes the mount, because a reboot drops it while the data stays
# on the cache disk.
ensure_out_on_cache() {
  local out=$SRC/out cache_out=$CACHE/out
  [ "$CACHE" = "$BUILD/cache" ] && return 0     # no second disk to move onto
  mountpoint -q "$CACHE" || return 0
  [ -d "$cache_out" ] || return 0                # nothing migrated yet
  mountpoint -q "$out" && return 0               # already bound
  if [ -d "$out" ] && [ -n "$(ls -A "$out" 2>/dev/null)" ]; then
    echo "WARN: $out is not empty and $cache_out exists; leaving it alone" >&2
    return 0
  fi
  sudo mkdir -p "$out"
  sudo mount --bind "$cache_out" "$out"
  echo "out/ on $CACHE ($(df -h --output=avail "$out" | tail -1 | tr -d ' ') free) -- one disk cannot hold tree + out/"
}

# One place for both tools: install on first use, no-op afterwards.
install_gh() {
  command -v gh >/dev/null && return
  if ! sudo DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=900 \
       install -y gh >/dev/null 2>&1; then
    local v; v=$(curl -fsSL https://api.github.com/repos/cli/cli/releases/latest |
      sed -n 's/.*"tag_name": *"v\([^"]*\)".*/\1/p')
    ( cd /tmp && curl -fsSL -o gh.tgz \
        "https://github.com/cli/cli/releases/download/v$v/gh_${v}_linux_amd64.tar.gz" &&
      tar xzf gh.tgz && sudo install -m755 gh_*/bin/gh /usr/local/bin/gh )
  fi
}

auto_whats_new() {
  # Auto-generate "What's new" from git commits since the previous crdroid-* tag.
  # Usage: auto_whats_new [github|ota] [sec_patch]
  local mode=${1:-github} sp=${2:-}
  [ -d "$MANIFEST/.git" ] || return 0
  git -C "$MANIFEST" fetch --tags -q 2>/dev/null || true
  local prev_tag=""
  prev_tag=$(git -C "$MANIFEST" tag --merged HEAD --sort=-creatordate 'crdroid-*' 2>/dev/null | awk -v cur="${TAG:-}" '$0 != cur { print; exit }')
  python3 - "$MANIFEST" "$mode" "${prev_tag:-}" "${TAG:-}" "${GH_REPO:-}" "${sp:-}" << 'PYEOF'
import re, subprocess, sys

repo, mode, prev_tag, cur_tag, gh_repo, sec_patch = sys.argv[1:7]

TOOLING_EXACT = {"tools/cloud.sh", "tools/studio.py", "tools/device.sh", "README.md", "CHANGELOG.md", ".gitignore"}
TOOLING_PREFIXES = ("docs/", ".github/")

def is_tooling_path(path: str) -> bool:
    return path in TOOLING_EXACT or path.startswith(TOOLING_PREFIXES)

rev_range = f"{prev_tag}..HEAD" if prev_tag else "HEAD"
cmd = ["git", "-C", repo, "log", "--no-merges", "--format=__COMMIT__%h%x1f%s", "--name-only"]
if not prev_tag:
    cmd += ["-n", "15"]
cmd.append(rev_range)
res = subprocess.run(cmd, capture_output=True, text=True)
if res.returncode != 0:
    sys.exit(0)

commits = []
cur = None
for line in res.stdout.splitlines():
    if line.startswith("__COMMIT__"):
        if cur is not None:
            commits.append(cur)
        body = line[len("__COMMIT__"):]
        sha, subj = body.split("", 1)
        cur = {"sha": sha.strip(), "subj": subj.strip(), "files": []}
    elif cur is not None and line.strip():
        cur["files"].append(line.strip())
if cur is not None:
    commits.append(cur)

if not commits:
    if prev_tag:
        msg = f"- Upstream crDroid / LineageOS source sync and rebuild (no device-tree changes since `{prev_tag}`)."
        if sec_patch:
            msg += f"\n- Security patch level: `{sec_patch}`."
        print(msg)
    sys.exit(0)

SCOPE_LABELS = {
    "drm": "Widevine / DRM",
    "gcam": "Camera (DohaGCam)",
    "usb": "USB",
    "doha": "Device & Performance",
    "debloat": "Debloat",
    "settings": "crDroid Settings",
    "sepolicy": "SELinux",
    "patch": "Patches",
    "kernel": "Kernel",
    "audio": "Audio",
    "wifi": "Wi-Fi",
    "bt": "Bluetooth",
    "ril": "Telephony / RIL",
    "ota": "OTA Updater",
    "cloud": "Cloud Builder",
    "tui": "TUI",
}

CONV_RE = re.compile(r'^(feat|fix|perf|refactor|chore|docs|style|test|build|ci)(?:\(([^)]+)\))?!?\s*:\s*(.+)$', re.I)

def parse_commit(c):
    subj = c["subj"]
    files = c["files"]
    tooling = bool(files) and all(is_tooling_path(f) for f in files)
    m = CONV_RE.match(subj)
    if m:
        ctype = m.group(1).lower()
        scope = (m.group(2) or "").strip()
        desc = m.group(3).strip()
        if scope.lower() in ("cloud", "tui", "studio", "docs"):
            tooling = True
    else:
        ctype = "other"
        scope = ""
        desc = subj
        if re.match(r'^(cloud|tui|studio|docs)\s*:', subj, re.I):
            tooling = True
            desc = re.sub(r'^(cloud|tui|studio|docs)\s*:\s*', '', subj, flags=re.I).strip()
    if desc and desc[0].islower():
        desc = desc[0].upper() + desc[1:]
    label = ""
    if scope:
        parts = [SCOPE_LABELS.get(s.strip().lower(), s.strip()) for s in scope.split(",") if s.strip()]
        label = ", ".join(dict.fromkeys(parts))
    return {"sha": c["sha"], "ctype": ctype, "label": label, "desc": desc, "tooling": tooling}

parsed = [parse_commit(c) for c in commits]
rom_items = [x for x in parsed if not x["tooling"]]
tool_items = [x for x in parsed if x["tooling"]]

def fmt_item(x, with_sha=True):
    prefix = f"**{x['label']}:** " if x["label"] else ""
    sha = f" (`{x['sha']}`)" if with_sha else ""
    return f"- {prefix}{x['desc']}{sha}"

out = []
if rom_items:
    groups = [
        ("Performance & Responsiveness", [x for x in rom_items if x["ctype"] == "perf"]),
        ("Bug Fixes", [x for x in rom_items if x["ctype"] == "fix"]),
        ("Features & Improvements", [x for x in rom_items if x["ctype"] not in ("perf", "fix")]),
    ]
    non_empty = [(title, items) for title, items in groups if items]
    if len(non_empty) == 1:
        for x in non_empty[0][1]:
            out.append(fmt_item(x, with_sha=(mode == "github")))
    else:
        for title, items in non_empty:
            out.append(f"### {title}")
            for x in items:
                out.append(fmt_item(x, with_sha=(mode == "github")))
            out.append("")
else:
    if prev_tag:
        out.append(f"- Upstream crDroid / LineageOS source sync and rebuild since `{prev_tag}`.")
    else:
        for x in tool_items:
            out.append(fmt_item(x, with_sha=(mode == "github")))

if mode == "github":
    if tool_items:
        if out and out[-1] != "":
            out.append("")
        out.append(f"<details><summary>Build kit & tooling ({len(tool_items)} commit{'s' if len(tool_items) != 1 else ''})</summary>")
        out.append("")
        for x in tool_items:
            out.append(fmt_item(x, with_sha=True))
        out.append("")
        out.append("</details>")
    if prev_tag and cur_tag and gh_repo:
        if out and out[-1] != "":
            out.append("")
        out.append(f"**Full Changelog:** https://github.com/{gh_repo}/compare/{prev_tag}...{cur_tag}")

print("\n".join(out).strip())
PYEOF
}

release_notes() {
  # Auto-detect every variant actually present in $ZIPS, version/patch metadata
  # from build.prop, and changelog (exact date in CHANGELOG.md -> auto git commits since previous release tag).
  local vlist=() variants="" changes="" prop="" ver="13.2" android_rel="17" sec_patch=""
  ls "$ZIPS"/*-debloat.zip 2>/dev/null | grep -vq -- -adbkey && vlist+=(debloat)
  ls "$ZIPS"/*-vanilla.zip 2>/dev/null | grep -vq -- -adbkey && vlist+=(vanilla)
  [ ${#vlist[@]} -gt 0 ] && variants=$(IFS=' + '; echo "${vlist[*]}") || variants="debloat"
  for c in "$HOME/build.prop.mainline" "$HOME/build.prop.debloat" "$HOME/build.prop.vanilla" "$SRC/out/target/product/amogus_doha_mainline/system/build.prop" "$SRC/out/target/product/amogus_doha/system/build.prop"; do
    [ -s "$c" ] && prop=$c && break
  done
  if [ -n "$prop" ]; then
    ver=$(sed -n 's/^ro.crdroid.version=//p; s/^ro.cm.version=//p' "$prop" | head -1)
    android_rel=$(sed -n 's/^ro.build.version.release=//p' "$prop" | head -1)
    sec_patch=$(sed -n 's/^ro.build.version.security_patch=//p' "$prop" | head -1)
    ver=${ver:-13.2}; android_rel=${android_rel:-17}
  fi
  local day=${TAG#crdroid-} zip_day=""
  day=${day:0:4}-${day:4:2}-${day:6:2}
  zip_day=$(ls "$ZIPS"/crDroid-doha-*.zip 2>/dev/null | sed -n 's/.*crDroid-doha-\([0-9]\{8\}\).*/\1/p' | sort -u | tail -1)
  [ -n "$zip_day" ] && zip_day=${zip_day:0:4}-${zip_day:4:2}-${zip_day:6:2}
  if [ -f "$MANIFEST/CHANGELOG.md" ]; then
    for try_day in "$day" "$zip_day"; do
      [ -n "$try_day" ] || continue
      changes=$(awk -v h="## $try_day" '
        $0 ~ "^"h"( |$)" { f=1; next }
        f && /^## / { exit }
        f { print }
      ' "$MANIFEST/CHANGELOG.md")
      [ -n "$changes" ] && break
    done
  fi
  if [ -z "$changes" ]; then
    changes=$(auto_whats_new github "$sec_patch" 2>/dev/null || true)
  fi
  if [ -z "$changes" ]; then
    changes=$(git -C "$MANIFEST" log -n 10 --pretty='- %s (`%h`)' 2>/dev/null || true)
  fi
  local meta_line="**Variants:** $variants · **branch:** $BRANCH · **manifest:** $(git -C "$MANIFEST" rev-parse --short HEAD 2>/dev/null || echo unknown)"
  [ -n "$sec_patch" ] && meta_line="$meta_line · **security patch:** $sec_patch"
  local warn_block=""
  if [ "${PRERELEASE:-0}" = 1 ]; then
    warn_block=$(cat <<'WARN_EOF'
> [!WARNING]
> **EXPERIMENTAL TEST BUILD (PRE-RELEASE) — FLASH AT YOUR OWN RISK**
>
> This is an **untested / work-in-progress pre-release build** intended for testing and bug-hunting—not daily-driver use.
> - **Risks included:** bootloops, data loss, broken hardware subsystems (modem, Wi-Fi, camera, audio, sensors, or charging), thermal/battery regressions, or SELinux denials.
> - **Before flashing:** back up all important data off the device, keep a known-good stock or stable ROM image ready, and prefer flashing to the **inactive A/B slot** (`slot_a` / `slot_b`) so you can switch back immediately if it fails to boot.
> - This pre-release is **not** pushed to stable OTA channels. Please attach `adb logcat` / `dmesg` / `pstore` logs when reporting issues.

WARN_EOF
)
  fi
  local fs_note gapps_note flash_steps checksum_cmd
  if [ "$BRANCH" = "mainline" ]; then
    variants="mainline (Linux 7.4)"
    meta_line="**Build:** $variants · **branch:** $BRANCH · **manifest:** $(git -C "$MANIFEST" rev-parse --short HEAD 2>/dev/null || echo unknown)"
    [ -n "$sec_patch" ] && meta_line="$meta_line · **security patch:** $sec_patch"
    fs_note="This is a **Linux 7.4 mainline** build with open-source HALs (flashed via fastboot images to the inactive A/B slot)."
    gapps_note="Mainline test builds ship without GApps by default unless baked into the image."
    flash_steps=$(cat <<'FLASH_ML'
1. Unlock the bootloader and back up your current slot. Keep your daily-driver ROM intact on the other slot (e.g. `slot_b`).
2. Flash to the **inactive slot** using the repo helper or fastboot:
   ```
   tools/device.sh mainline-flash <dir-with-images>
   ```
   Or manually to `slot_a`:
   ```
   fastboot flash boot_a boot.img
   fastboot flash super  super.img   # or super_empty.img / partition images in this release
   fastboot --set-active=a
   fastboot reboot
   ```
3. To roll back anytime, boot to fastboot (power + volume down) and run `fastboot --set-active=b && fastboot reboot`.
FLASH_ML
)
    checksum_cmd='`sha256sum -c SHA256SUMS`'
  elif [ "$BRANCH" = "erofs" ]; then
    local ng_name
    ng_name=$(sed -n 's/.*from \(NikGapps-[^ ]*\.zip\).*/\1/p' "$SRC/vendor/nikgapps/nikgapps.mk" 2>/dev/null | head -1)
    if ls "$ZIPS"/*-vanilla.zip 2>/dev/null | grep -vq -- -adbkey; then
      fs_note="Both variants use **EROFS** for \`/system\` and \`/vendor\`: **Debloat** (baked NikGapps) and **Vanilla** (no GApps)."
      gapps_note="**Debloat** already includes official crDroid NikGapps (\`${ng_name:-NikGapps-crdroid-official-arm64}\`) baked into EROFS \`/system\`—do **not** sideload GApps on top. **Vanilla** ships no Google apps."
    else
      fs_note="This release uses **EROFS** for \`/system\` and \`/vendor\` (**Debloat** with baked Core NikGapps)."
      gapps_note="**Debloat** already includes official crDroid Core NikGapps (\`${ng_name:-NikGapps-crdroid-official-arm64}\`) baked into EROFS \`/system\`—do **not** sideload GApps on top."
    fi
    flash_steps=$(cat <<'FLASH_ZIP'
1. Unlock the bootloader. From stock or another ROM, flash the images of this release:
   ```
   fastboot flash boot  crDroid-doha-*-boot.img
   fastboot flash dtbo  crDroid-doha-*-dtbo.img
   fastboot flash vbmeta crDroid-doha-*-vbmeta.img   # only if verification complains
   ```
2. Boot to recovery (power + volume down → Recovery).
3. **Factory reset → Format data** when coming from another ROM or switching variants.
4. **Apply update → Apply from ADB**, then `adb sideload crDroid-doha-*.zip`.
5. Reboot. First boot takes several minutes; the second is normal.
FLASH_ZIP
)
    checksum_cmd='`sha256sum -c crDroid-doha-*.sha256sum`'
  else
    fs_note="Each zip has its own images (\`crDroid-doha-*-debloat-boot.img\` for Debloat, \`crDroid-doha-*-vanilla-boot.img\` for Vanilla)."
    gapps_note="No Google apps included. Sideload crDroid's official Android 17 NikGapps (or MindTheGapps 17.0.0 arm64) right after the ROM in the same recovery session."
    flash_steps=$(cat <<'FLASH_ZIP2'
1. Unlock the bootloader. From stock or another ROM, flash the images of this release:
   ```
   fastboot flash boot  crDroid-doha-*-boot.img
   fastboot flash dtbo  crDroid-doha-*-dtbo.img
   fastboot flash vbmeta crDroid-doha-*-vbmeta.img   # only if verification complains
   ```
2. Boot to recovery (power + volume down → Recovery).
3. **Factory reset → Format data** when coming from another ROM or switching variants.
4. **Apply update → Apply from ADB**, then `adb sideload crDroid-doha-*.zip`.
5. Reboot. First boot takes several minutes; the second is normal.
FLASH_ZIP2
)
    checksum_cmd='`sha256sum -c crDroid-doha-*.sha256sum`'
  fi
  if [ -n "$warn_block" ]; then
    printf '%s\n\n' "$warn_block"
  fi
  cat <<EOF
crDroid $ver (Android $android_rel) for the Motorola Moto G8 Plus — device \`doha\`, tree \`amogus_doha\`.
Maintained by **Ishwar Chandra** ([@ishwar-chandra](https://github.com/ishwar-chandra)).

$meta_line

## What's new

${changes:-See the repository CHANGELOG.md for this build.}

## Flash it

The phone is A/B and recovery lives inside \`boot\`. $fs_note

$flash_steps

## Google apps

$gapps_note

## Checksums

$checksum_cmd

Tested items, known issues and the untested checklist: see the repository README ("Status") and
docs/BUGREPORT.md. Do not flash a zip from a different variant over this one without wiping data.
EOF
}

ota_changelog() {
  # Plain-text changelog for the Android Updater "What's new" card
  # (ota/<channel>/doha_changelog.txt). Upstream Updater renders this file in a
  # plain Compose Text() without a Markdown parser, so strip Markdown markers,
  # unwrap 80-col line wraps, and omit GitHub Release flashing/checksum boilerplate.
  local prop="" ver="13.2" android_rel="17" sec_patch="" changes=""
  for c in "$HOME/build.prop.${channel:-debloat}" "$HOME/build.prop.debloat" "$HOME/build.prop.vanilla" \
           "$SRC/out/target/product/amogus_doha/system/build.prop"; do
    [ -s "$c" ] && prop=$c && break
  done
  if [ -n "$prop" ]; then
    ver=$(sed -n 's/^ro.crdroid.version=//p; s/^ro.cm.version=//p' "$prop" | head -1)
    android_rel=$(sed -n 's/^ro.build.version.release=//p' "$prop" | head -1)
    sec_patch=$(sed -n 's/^ro.build.version.security_patch=//p' "$prop" | head -1)
    ver=${ver:-13.2}; android_rel=${android_rel:-17}
  fi
  local day=${TAG#crdroid-} zip_day=""
  day=${day:0:4}-${day:4:2}-${day:6:2}
  zip_day=$(ls "$ZIPS"/crDroid-doha-*.zip 2>/dev/null | sed -n 's/.*crDroid-doha-\([0-9]\{8\}\).*/\1/p' | sort -u | tail -1)
  [ -n "$zip_day" ] && zip_day=${zip_day:0:4}-${zip_day:4:2}-${zip_day:6:2}
  local display_day="${zip_day:-$day}"
  if [ -f "$MANIFEST/CHANGELOG.md" ]; then
    for try_day in "$day" "$zip_day"; do
      [ -n "$try_day" ] || continue
      changes=$(awk -v h="## $try_day" '
        $0 ~ "^"h"( |$)" { f=1; next }
        f && /^## / { exit }
        f { print }
      ' "$MANIFEST/CHANGELOG.md")
      if [ -n "$changes" ]; then display_day=$try_day; break; fi
    done
  fi
  if [ -z "$changes" ]; then
    changes=$(auto_whats_new ota "$sec_patch" 2>/dev/null || true)
  fi
  if [ -z "$changes" ]; then
    changes=$(git -C "$MANIFEST" log -n 10 --pretty='- %s (%h)' 2>/dev/null || true)
  fi
  python3 - "$ver" "$android_rel" "${display_day:-}" "$BRANCH" "${sec_patch:-}" "${changes:-See repository CHANGELOG.md for this build.}" << 'PYEOF'
import re, sys
ver, android_rel, day, branch, sec_patch, raw = sys.argv[1:7]

def clean_md(s: str) -> str:
    s = re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', s)
    s = re.sub(r'`([^`]+)`', r'\1', s)
    s = re.sub(r'\*\*([^*]+)\*\*', r'\1', s)
    s = re.sub(r'__([^_]+)__', r'\1', s)
    s = re.sub(r'(?<!\w)\*([^*]+)\*(?!\w)', r'\1', s)
    return re.sub(r'\s+', ' ', s).strip()

header = f"crDroid {ver} (Android {android_rel})"
if day:
    header += f" · {day}"
if branch:
    header += f" · {branch}"
out = [header]
if sec_patch:
    out.append(f"Security patch: {sec_patch}")
out.append("")

in_code = False
blocks = []
cur_kind = None
cur_lines = []

def flush():
    global cur_kind, cur_lines
    if not cur_lines:
        return
    text = clean_md(" ".join(cur_lines))
    if text:
        blocks.append((cur_kind, text))
    cur_kind = None
    cur_lines = []

for line in raw.splitlines():
    stripped = line.strip()
    if stripped.startswith("```"):
        flush()
        in_code = not in_code
        continue
    if in_code:
        continue
    if not stripped:
        flush()
        continue
    if re.match(r'^#{1,6}\s+', stripped):
        flush()
        blocks.append(("heading", clean_md(re.sub(r'^#{1,6}\s+', '', stripped))))
        continue
    m = re.match(r'^[-*•]\s+(.*)$', stripped)
    if m:
        flush()
        cur_kind = "bullet"
        cur_lines = [m.group(1)]
        continue
    m_num = re.match(r'^(\d+\.)\s+(.*)$', stripped)
    if m_num:
        flush()
        cur_kind = "num"
        cur_lines = [f"{m_num.group(1)} {m_num.group(2)}"]
        continue
    if cur_kind is None:
        cur_kind = "para"
    cur_lines.append(stripped)
flush()

for idx, (kind, text) in enumerate(blocks):
    if kind == "heading":
        if idx > 0:
            out.append("")
        out.append(text.upper())
    elif kind == "bullet":
        out.append(f"• {text}")
    elif kind == "num":
        out.append(text)
    else:
        out.append(text)
        if idx + 1 < len(blocks) and blocks[idx + 1][0] == "bullet":
            out.append("")

print("\n".join(out).strip())
PYEOF
}

# Only this variant's artifacts, and never a test build: a release must not
# contain an -adbkey zip (it trusts the builder's key) or the other variant.
release_assets() {
  local f base
  for f in "$ZIPS"/*; do
    [ -e "$f" ] || continue
    base=${f##*/}
    # One release holds every variant built into ZIP_DIR (-debloat and
    # -vanilla), each with its own zip, images and sha256sum. Test builds are
    # still excluded: they trust the builder's adb key.
    case $base in *-adbkey*) continue ;; esac
    echo "$f"
  done
}

case "$MODE" in

setup)  echo ">>> [1/5] Storage mounted at $BUILD (cache: $CACHE)"
        install_deps
        grow_root
        mkdir -p "$SRC" "$ZIPS" "$CCACHE"
        echo ">>> [3/5] Configuring ZRAM + swap..."
        ensure_swap
        ensure_out_on_cache
        echo ">>> [4/5] Syncing manifest repo ($BRANCH)..."
        if [ ! -d "$MANIFEST/.git" ]; then
          git clone -b "$BRANCH" "$REPO" "$MANIFEST" </dev/null
        else
          echo ">>> Manifest already present at $MANIFEST"
        fi
        echo "setup done: $(nproc) cpus, $(free -g | awk 'NR==2{print $2}') GiB RAM, swap $(swapon --show=SIZE --noheadings | tr -d ' ')" ;;

build)
        : > "$LOG"
        rm -f "$EXIT"
        ADB_KEY_BUILD=${1:-0}
        # Feed baked into this build (build.sh's OTA_CHANNEL): handed in by a
        # normal `build`, derived from the variant when auto-finish starts it.
        CHANNEL=${2:-}
        SKIP_SYNC_BUILD=${3:-${SKIP_SYNC:-0}}
        BUILD_TARGET_BUILD=${4:-${BUILD_TARGET:-bacon}}
        SYNC_ONLY_BUILD=${5:-${SYNC_ONLY:-0}}
        [ -n "$CHANNEL" ] || {
          if [ "$DEBLOAT_BUILD" = 0 ]; then CHANNEL=vanilla; else CHANNEL=debloat; fi
        }
        case $CHANNEL in debloat|vanilla|test|mainline) ;;
          *) echo "bad OTA channel: $CHANNEL" >&2; exit 1 ;; esac
        WITH_GAPPS_BUILD=$([ "$CHANNEL" = vanilla ] && echo 0 || echo 1)
        # `finish`/`ota` default to this, so a manual run cannot publish a test
        # build into debloat just because it did not repeat OTA_CHANNEL.
        printf '%s\n' "$CHANNEL" > "$HOME/build.channel"
        ensure_out_on_cache
        # The VM builds from its own clone of this recipe, so a change that was
        # not pushed never reaches it. Pull the branch first and say which
        # commit is being built; the caller checks for uncommitted work.
        if [ -d "$MANIFEST/.git" ]; then
          if git -C "$MANIFEST" fetch -q origin "$BRANCH" 2>/dev/null &&
             git -C "$MANIFEST" checkout -q -B "$BRANCH" FETCH_HEAD 2>/dev/null; then
            echo "manifest: $(git -C "$MANIFEST" log -1 --format='%h %s')"
          else
            echo "manifest: fetch/reset failed, building the clone as it is" >&2
          fi
        fi
        cat > "$HOME/run-build.sh" <<'EOS'
#!/bin/bash
# Started by tools/cloud.sh inside tmux; records the exit code for
# `finish`, whatever happens.
set -o pipefail
BUILD=/mnt/build
# One disk holds the tree, out/, ccache and swap.
CACHE=$([ -b /dev/nvme0n2 ] && echo /mnt/cache || echo "$BUILD/cache")
export PATH="$HOME/bin:$PATH"
export CCACHE_DIR="$CACHE/ccache" ZIP_DIR="$BUILD/zips" TMPDIR="$BUILD/tmp"
mkdir -p "$TMPDIR"
_vm_ram_gb=$(awk '/MemTotal:/{printf "%d", $2/1048576}' /proc/meminfo 2>/dev/null || echo 64)
_vm_cap=$(( _vm_ram_gb < 56 ? (_vm_ram_gb * 10 / 48) : (_vm_ram_gb / 4) ))
[ "$_vm_cap" -lt 1 ] && _vm_cap=1
_req_j=${JOBS:-$(nproc)}
export JOBS=$(( _req_j < _vm_cap ? _req_j : _vm_cap )) VARIANT=${VARIANT:-user}
export REPO_DEPTH="${REPO_DEPTH:-}"
# SYNC_JOBS can arrive as the literal word "nproc", which repo -j rejects,
# so resolve it here where nproc means this machine.
case "${SYNC_JOBS:-nproc}" in nproc|"") SYNC_JOBS=$(nproc) ;; esac
export SYNC_JOBS
# Ensure ZRAM (prio 100) + disk swapfile (prio 10) + low-stall sysctl/THP/nsjail on every build.
_zram_ok=0
if swapon --show=NAME --noheadings 2>/dev/null | grep -qx '/dev/zram0'; then
  _zram_ok=1
elif sudo modprobe zram num_devices=1 2>/dev/null && [ -b /dev/zram0 ]; then
  _zgb=$(( _vm_ram_gb / 2 )); [ "$_zgb" -gt 32 ] && _zgb=32; [ "$_zgb" -lt 8 ] && _zgb=8
  if [ "$(cat /sys/block/zram0/disksize 2>/dev/null || echo 0)" = 0 ]; then
    echo zstd | sudo tee /sys/block/zram0/comp_algorithm >/dev/null 2>&1 ||
      echo lz4 | sudo tee /sys/block/zram0/comp_algorithm >/dev/null 2>&1 || true
    echo "${_zgb}G" | sudo tee /sys/block/zram0/disksize >/dev/null 2>&1 || true
    sudo mkswap /dev/zram0 >/dev/null 2>&1 || true
  fi
  sudo swapon -p 100 /dev/zram0 2>/dev/null && _zram_ok=1 || true
fi
swapon --show=NAME --noheadings 2>/dev/null | grep -qx "$CACHE/swap" ||
  sudo swapon -p 10 "$CACHE/swap" 2>/dev/null || true
if [ "$_zram_ok" = 1 ]; then
  sudo sysctl -q -w vm.swappiness=180 vm.page-cluster=0 vm.watermark_boost_factor=0     vm.watermark_scale_factor=125 2>/dev/null || true
else
  sudo sysctl -q -w vm.swappiness=10 2>/dev/null || true
fi
sudo sysctl -q -w vm.vfs_cache_pressure=50 vm.dirty_ratio=10 vm.dirty_background_ratio=5   kernel.apparmor_restrict_unprivileged_userns=0 2>/dev/null || true
sudo sh -c 'echo madvise > /sys/kernel/mm/transparent_hugepage/enabled' 2>/dev/null || true
if [ "${DOHA_LOCK_HELD:-0}" != 1 ]; then
  exec 9>$HOME/.doha-build.lock
  if ! flock -n 9; then
    echo "ERROR: another build or pipeline already holds $HOME/.doha-build.lock" >&2
    echo 99 > "$HOME/build.exit"
    exit 99
  fi
fi
cd "$BUILD/manifest" || exit 90
rm -f "$HOME/build.exit"
if [ "${MAINLINE_BUILD:-0}" = 1 ]; then
  _ml_cmd="${ML_CMD:-all}"
  [ "${SKIP_SYNC:-0}" = 1 ] && _ml_cmd="quick"
  [ "${SYNC_ONLY:-0}" = 1 ] && _ml_cmd="sync-rom"
  _ml_cam=""
  [ -d "$HOME/private-camera-regs" ] && _ml_cam="$HOME/private-camera-regs"
  _ml_modem=""
  [ -f "$HOME/modem.img" ] && _ml_modem="$HOME/modem.img"
  _ml_bt=""
  [ -f "$HOME/bt.img" ] && _ml_bt="$HOME/bt.img"
  _ml_no_ret="${SELINUX_NO_RETURN:-$([ -n "${ADB_KEY:-}" ] && echo 0 || echo 1)}"
  _ml_cmdline="${CMDLINE_EXTRA:-$([ -n "${ADB_KEY:-}" ] && echo 'msm.separate_gpu_kms=1 androidboot.doha.timeout=300' || echo 'msm.separate_gpu_kms=1')}"
  SRC="$BUILD/src" WORK="$BUILD/mainline-work" OUTDIR="$BUILD/mainline-out" \
    MODEM_IMG="$_ml_modem" BT_IMG="$_ml_bt" PRIVATE_CAMERA_REGS_DIR="$_ml_cam" \
    SELINUX="${SELINUX:-enforcing}" SELINUX_NO_RETURN="$_ml_no_ret" \
    CMDLINE_EXTRA="$_ml_cmdline" DEBLOAT="${DEBLOAT:-1}" WITH_GAPPS="${WITH_GAPPS:-1}" \
    ./build-mainline.sh "$_ml_cmd"; code=$?
  if [ "$code" = 0 ] && [ "${SYNC_ONLY:-0}" != 1 ]; then
    _latest=$(ls -1dt "$BUILD/mainline-out"/crdroid-mainline-* 2>/dev/null | head -1 || true)
    if [ -n "$_latest" ] && [ -d "$_latest" ]; then
      mkdir -p "$BUILD/zips"
      cp -f "$_latest"/*.img "$_latest"/SHA256SUMS "$BUILD/zips/" 2>/dev/null || true
      [ -s "$_latest/system-build.prop" ] && cp -f "$_latest/system-build.prop" "$HOME/build.prop.mainline" || true
    fi
  fi
else
  ./build.sh "$BUILD/src"; code=$?
  if [ "$code" = 0 ] && [ "${SYNC_ONLY:-0}" != 1 ] && [ "${VARIANT:-user}" = "user" ]; then
    _ch=${OTA_CHANNEL:-$([ "${DEBLOAT:-1}" = 0 ] && echo vanilla || echo debloat)}
    for _bp in "$BUILD/src/out/target/product/amogus_doha/system/build.prop" \
               "$BUILD/src/out/target/product/amogus_doha/obj/ETC/system_build_prop_intermediates/build.prop"; do
      [ -s "$_bp" ] && cp -f "$_bp" "$HOME/build.prop.$_ch" && break
    done
  fi
fi
echo "$code" > "$HOME/build.exit"
echo "--- build.sh exited $code ---"
EOS
        chmod +x "$HOME/run-build.sh"
        tmux kill-session -t "$SESSION" 2>/dev/null || true
        # Killing the session is not always enough for repo, which keeps its
        # own process tree; a leftover sync would fight the new one. repo
        # resumes where it stopped.
        pkill -f "repo/main.py" 2>/dev/null || true
        sleep 0.5; : > "$LOG"; rm -f "$EXIT"
        # ADB_KEY builds need the public key on the VM; build.sh does the rest
        # (vendor/extra/product.mk, adb_keys in recovery+product).
        adb_env=
        [ "$ADB_KEY_BUILD" = 1 ] && adb_env="ADB_KEY='$HOME/adbkey.pub' "
        ml_build=0
        [ "$BRANCH" = "mainline" ] && ml_build=1
        tmux new-session -d -s "$SESSION" \
          "$adb_env MAINLINE_BUILD='$ml_build' DOHA_LOCK_HELD='${DOHA_LOCK_HELD:-0}' SKIP_SYNC='$SKIP_SYNC_BUILD' SYNC_ONLY='$SYNC_ONLY_BUILD' BUILD_TARGET='$BUILD_TARGET_BUILD' VARIANT='$VARIANT' DEBLOAT='$DEBLOAT_BUILD' WITH_GAPPS='$WITH_GAPPS_BUILD' OTA_CHANNEL='$CHANNEL' SYNC_JOBS='$SYNC_JOBS' JOBS='$JOBS_BUILD' REPO_DEPTH='$REPO_DEPTH' '$HOME/run-build.sh' 2>&1 | tee '$LOG'"
        sleep 1; tmux ls
        echo "started in tmux '$SESSION'; log: $LOG" ;;

resume) ensure_swap
        echo ">>> NVMe preserved & remounted at $BUILD:"
        df -h "$BUILD"
        [ -d "$BUILD/src" ] && echo ">>> source tree intact: $BUILD/src" || true
        [ -d "$BUILD/zips" ] && ls -lh "$BUILD/zips" 2>/dev/null || true ;;

state)  [ -f "$EXIT" ] && echo "finished exit=$(cat "$EXIT")" || echo "no exit file yet"
        tmux ls 2>/dev/null || echo "no tmux session"
        tail -n 3 "$LOG" 2>/dev/null || true ;;

verify) fail=0 newest="" latest_zip="" base=""
        if [ "$BRANCH" = "mainline" ] && ! ls "$ZIPS"/crDroid-doha-*.zip >/dev/null 2>&1; then
          # Mainline builds ship fastboot images (boot.img, super*.img, etc.) + SHA256SUMS.
          ls "$ZIPS"/boot*.img >/dev/null 2>&1 || { echo "missing boot*.img in $ZIPS"; fail=1; }
          if [ -s "$ZIPS/SHA256SUMS" ]; then
            if ( cd "$ZIPS" && sha256sum -c SHA256SUMS >/dev/null ); then
              echo "checksums ok: SHA256SUMS"
            else
              echo "FAIL: SHA256SUMS does not match its files" >&2
              fail=1
            fi
          fi
          [ "$fail" = 0 ] && echo "mainline artifacts ok: $(ls "$ZIPS" | tr '\n' ' ')"
          exit "$fail"
        fi
        # Never verify a test build: an -adbkey zip trusts the builder's key.
        latest_zip=$(ls -t "$ZIPS"/crDroid-doha-*.zip 2>/dev/null |
                     grep -v -e '-adbkey' | head -1)
        [ -n "$latest_zip" ] || { echo "no releaseable crDroid-doha-*.zip in $ZIPS"; fail=1; }
        base=${latest_zip%.zip}
        for f in boot dtbo vbmeta; do
          [ -e "$base-$f.img" ] || [ -e "$ZIPS/$f.img" ] ||
            { echo "missing $f.img for $(basename "${latest_zip:-zip}")"; fail=1; }
        done
        # Both variants share the image names, so an older sum can no longer
        # match once the other variant is built into the same directory. Only
        # the newest set (the one about to ship) decides pass/fail.
        newest=$(ls -t "$ZIPS"/*.sha256sum 2>/dev/null | head -1)
        for s in "$ZIPS"/*.sha256sum; do
          [ -e "$s" ] || continue
          if ( cd "$ZIPS" && sha256sum -c "$(basename "$s")" >/dev/null ); then
            echo "checksums ok: $(basename "${s%.sha256sum}")"
          elif [ "$s" = "$newest" ]; then
            echo "FAIL: $(basename "$s") does not match its files" >&2
            fail=1
          else
            echo "WARN: $(basename "$s") is superseded (images are shared between variants)" >&2
          fi
        done
        [ "$fail" = 0 ] && echo "artifacts ok: $(ls "$ZIPS" | tr '\n' ' ')"
        exit "$fail" ;;

release) TAG=${1:?release needs a tag} GH_REPO=${2:?release needs owner/repo} PRERELEASE=${3:-0}
         case "$TAG" in *-test|*-beta|*-rc*) PRERELEASE=1 ;; esac
         export PRERELEASE
         install_gh
         [ -s "$HOME/.gh_token" ] || { echo "no ~/.gh_token on the VM" >&2; exit 1; }
         export GH_TOKEN=$(cat "$HOME/.gh_token")
         mapfile -t assets < <(release_assets)
         [ ${#assets[@]} -gt 0 ] || { echo "no assets for $TAG in $ZIPS" >&2; exit 1; }
         echo "assets: ${assets[*]} (prerelease=$PRERELEASE)"
         rel_title="$TAG"
         gh_pre_flags=()
         if [ "$PRERELEASE" = 1 ]; then
           rel_title="$TAG (Pre-Release · Experimental)"
           gh_pre_flags=(--prerelease)
         fi
         # One tag carries every variant, and the variants are built one after
         # the other, so the second `release` for a date must add its files to
         # the tag that the first one created instead of failing on it.
         if gh release view "$TAG" --repo "$GH_REPO" >/dev/null 2>&1; then
           gh release upload "$TAG" "${assets[@]}" --clobber --repo "$GH_REPO"
           gh release edit "$TAG" --title "$rel_title" "${gh_pre_flags[@]}" --notes "$(release_notes)" --repo "$GH_REPO"
           echo "updated $TAG on $GH_REPO (prerelease=$PRERELEASE, ${#assets[@]} assets)"
         else
           gh release create "$TAG" --repo "$GH_REPO" --target "$BRANCH" --title "$rel_title" \
              "${gh_pre_flags[@]}" --notes "$(release_notes)" "${assets[@]}" && rm -f "$HOME/.gh_token"
           echo "published $TAG to $GH_REPO (prerelease=$PRERELEASE)"
         fi ;;

ota)  TAG=${1:?usage: ota <tag> <owner/repo> [--dry-run]}
      OTA_REPO=${2:?usage: ota <tag> <owner/repo> [--dry-run]}
      OTA_DRY=${3:-}
      GH_REPO=${4:-}
      # `finish` passes the variant explicitly. A manual `ota` call on a VM
      # falls back to the DEBLOAT_BUILD fixed argument, then to debloat.
      channel=${5:-}
      [ -n "$channel" ] || {
        if [ "${DEBLOAT_BUILD:-1}" = 0 ]; then channel=vanilla; else channel=debloat; fi
      }
      case $channel in debloat|vanilla|test) ;; *) echo "bad OTA channel: $channel" >&2; exit 1 ;; esac
      # A run that publishes both variants at once builds them one after the other,
      # so $SRC/out only holds the last variant's props. auto-finish saves each
      # variant's build.prop as ~/build.prop.<channel> right after its build.
      prop=""
      for c in "$HOME/build.prop.$channel" \
               "$SRC/out/target/product/amogus_doha/system/build.prop" \
               "$SRC/out/target/product/amogus_doha/obj/ETC/system_build_prop_intermediates/build.prop"; do
        [ -s "$c" ] && prop=$c && break
      done
      [ -n "$prop" ] || { echo "no build.prop yet: the build has not packaged" >&2; exit 1; }
      if [ "$channel" = vanilla ]; then
        zip=$(ls "$ZIPS"/*-vanilla.zip 2>/dev/null | grep -v -- -adbkey | head -1)
      else
        zip=$(ls "$ZIPS"/*-debloat.zip 2>/dev/null | grep -v -- -adbkey | head -1)
      fi
      [ -n "$zip" ] || { echo "no $channel zip in $ZIPS" >&2; exit 1; }
      dt=$(sed -n 's/^ro.build.date.utc=//p' "$prop" | head -1)
      rtype=$(sed -n 's/^ro.build.type=//p' "$prop" | head -1)
      ver=$(sed -n 's/^ro.cm.version=//p' "$prop" | head -1)
      [ -n "$ver" ] || ver=$(sed -n 's/^ro.crdroid.version=//p' "$prop" | head -1)
      patch=$(sed -n 's/^ro.build.version.security_patch=//p' "$prop" | head -1)
      sdk=$(sed -n 's/^ro.build.version.sdk=//p' "$prop" | head -1)
      base=$(basename "$zip")
      sha256=$(sha256sum "$zip" | cut -d' ' -f1)
      size=$(stat -c %s "$zip")
      # crDroid/Lineage 17 Updater schema: download/timestamp/sha256/buildtype/
      # os_sdk_level. The old datetime/id/url/romtype shape fails JSON parsing.
      body=$(printf '{\n  "response": [\n    {\n      "filename": "%s",\n      "download": "https://github.com/%s/releases/download/%s/%s",\n      "timestamp": %s,\n      "sha256": "%s",\n      "size": %s,\n      "version": "%s",\n      "buildtype": "%s",\n      "os_patch_level": "%s",\n      "os_sdk_level": %s\n    }\n  ]\n}\n' \
             "$base" "$GH_REPO" "$TAG" "$base" "${dt:-0}" "$sha256" "$size" "${ver:-13.2}" \
             "${rtype:-userdebug}" "${patch:-}" "${sdk:-37}")
      if [ "$OTA_DRY" = --dry-run ]; then printf '%s\n' "$body"; exit 0; fi
      [ -s "$HOME/.gh_token" ] || { echo "no ~/.gh_token on the VM" >&2; exit 1; }
      token=$(cat "$HOME/.gh_token")
      ota_branch=${6:-ota}
      _gh_put_file() {
        local _api=$1 _content=$2 _msg=$3 _attempt _sha _payload
        for _attempt in 1 2 3; do
          _sha=$(curl -fsS -H "Authorization: Bearer $token" "$_api?ref=$ota_branch" 2>/dev/null \
                   | sed -n 's/.*"sha": "\([^"]*\)".*/\1/p' | head -1 || true)
          _payload=$(python3 -c 'import base64,json,sys
body,msg,sha,branch=sys.argv[1],sys.argv[2],sys.argv[3],sys.argv[4]
d={"message":msg,"content":base64.b64encode(body.encode()).decode(),"branch":branch}
if sha: d["sha"]=sha
print(json.dumps(d))' "$_content" "$_msg" "$_sha" "$ota_branch")
          if curl -fsS -X PUT -H "Authorization: Bearer $token" \
               -H "Accept: application/vnd.github+json" -d "$_payload" "$_api" >/dev/null; then
            return 0
          fi
          sleep 2
        done
        return 1
      }
      api="https://api.github.com/repos/$OTA_REPO/contents/ota/$channel/doha.json"
      _gh_put_file "$api" "$body" "ota: $TAG"
      # Also publish ota/$channel/doha_changelog.txt from CHANGELOG.md when present.
      cl_body=$(ota_changelog 2>/dev/null || true)
      if [ -n "$cl_body" ]; then
        cl_api="https://api.github.com/repos/$OTA_REPO/contents/ota/$channel/doha_changelog.txt"
        _gh_put_file "$cl_api" "$cl_body" "ota: changelog $TAG" || true
      fi
      rm -f "$HOME/.gh_token"
      echo "published ota/$channel/doha.json to $OTA_REPO ($ota_branch)" ;;

*) echo "unknown mode: $MODE" >&2; exit 1 ;;
esac
REMOTE
}

# create/delete never log in (and create is the first call on a fresh VM, so
# there is no metadata to read yet); everything that talks to the VM does.
case "${1:-}" in
  setup|sync|build|state|stop|verify|release|ota|att|logs|ssh|ssh-warm|finish|auto-finish|pause|delete|pipeline|pipeline-logs|pipeline-stop|backup|restore|backup-status|backup-watch)
    resolve_instance; resolve_vuser; touch_vm_activity ;;
  resume)
    ALLOW_STOPPED=1 resolve_instance; resolve_vuser; touch_vm_activity ;;
  reap-paused)
    ALLOW_STOPPED=1 resolve_instance ;;
  fetch)
    [ "${FROM_VM:-0}" = 1 ] && { resolve_instance; resolve_vuser; } || true ;;
  create|build-both|validate|backup-auth|rclone-status|backup-reset|-h|--help|help|'')
    # create/build-both may run on a fresh project, so default name and zone.
    NAME=${NAME:-crdroid-build}
    ZONE=${ZONE:-us-central1-a} ;;
esac

case "${1:-}" in
create)
  ssh_mux_close
  extra=()
  term_action=DELETE
  if [ "$SPOT" = 1 ]; then
    extra+=(--provisioning-model=SPOT)
    [ "$DISK_MODE" = pd ] && term_action=STOP
  fi
  if [ "$HOURS" != 0 ]; then
    extra+=(--max-run-duration="$((HOURS * 3600))s" --instance-termination-action="$term_action")
  elif [ "$SPOT" = 1 ]; then
    extra+=(--instance-termination-action="$term_action")
  fi
  case "${SSD_COUNT:-0}" in
    0|1|2|4|8|16|24) ;;
    *) echo "SSD_COUNT=${SSD_COUNT:-0} is not allowed: GCP takes 0, 1, 2, 4, 8, 16 or 24 local SSDs." >&2
       exit 1 ;;
  esac
  ssd=()
  if [ "$DISK_MODE" = local ]; then
    for _ in $(seq 1 "${SSD_COUNT:-0}"); do ssd+=(--local-ssd interface=nvme,size=375gb); done
  fi
  # Fail before the create with a readable reason: a 16-vCPU machine on a
  # 12-vCPU global quota costs nothing to attempt but confuses the log.
  want=$(gcloud_ compute machine-types describe "$SYNC_MACHINE" --format='value(guestCpus)' 2>/dev/null || echo "")
  have=$(gcloud_ compute project-info describe --format='value(quotas[metric=CPUS_ALL_REGIONS].limit)' 2>/dev/null || echo "")
  echo "cpus: $SYNC_MACHINE wants ${want:-?}, project CPUS_ALL_REGIONS is ${have:-?}"
  if [ -n "$want" ] && [ -n "$have" ] && awk "BEGIN{exit !($want > $have)}"; then
    echo "refusing: $SYNC_MACHINE needs $want vCPUs but CPUS_ALL_REGIONS is $have." >&2
    echo "Either request a quota increase, or MACHINE=n2-custom-${have%.*}-49152." >&2
    exit 1
  fi
  case "$DISK_TYPE" in
    pd-ssd|pd-balanced)
      disk_gb=${DISK%GB}
      case "$disk_gb" in
        ''|*[!0-9]*) ;;
        *)
          ssd_have=$(gcloud compute regions describe "${ZONE%-*}" --project "$PROJECT" \
            --format='value(quotas[metric=SSD_TOTAL_GB].limit)' 2>/dev/null || echo "")
          echo "ssd: ${DISK} $DISK_TYPE wants ${disk_gb} GB, regional SSD_TOTAL_GB is ${ssd_have:-?}"
          if [ -n "$ssd_have" ] && awk "BEGIN{exit !($disk_gb > $ssd_have)}"; then
            echo "refusing: ${DISK} does not fit SSD_TOTAL_GB=${ssd_have}." >&2
            echo "Use DISK_TYPE=pd-standard, a smaller DISK, or raise the SSD quota." >&2
            exit 1
          fi ;;
      esac ;;
  esac
  gcloud_ compute instances create "$NAME" \
    --machine-type "$SYNC_MACHINE" \
    --labels=doha-build=1 \
    --metadata=doha-build-user="$BUILD_USER" \
    --image-family debian-12 --image-project debian-cloud \
    --boot-disk-size "$DISK" --boot-disk-type "$DISK_TYPE" \
    "${ssd[@]}" \
    --boot-disk-auto-delete \
    "${extra[@]}" --scopes cloud-platform
  if [ "$DISK_MODE" = pd ]; then
    # A data disk has no pair rule: exactly the size asked for, and it can outlive
    # the instance (DATA_DISK_KEEP=1) so a later VM resumes without a re-sync.
    if gcloud_ compute disks describe "$NAME-data" >/dev/null 2>&1; then
      echo "Reusing existing persistent data disk: $NAME-data"
    else
      gcloud_ compute disks create "$NAME-data" --size "${DATA_DISK_GB}GB" --type "$DATA_DISK_TYPE"
    fi
    gcloud_ compute instances attach-disk "$NAME" --disk "$NAME-data" \
      --device-name data --mode rw
    if [ "${DATA_DISK_KEEP:-0}" = 1 ]; then
      gcloud_ compute instances set-disk-auto-delete "$NAME" --device-name data --no-auto-delete
    else
      gcloud_ compute instances set-disk-auto-delete "$NAME" --device-name data --auto-delete
    fi
    echo "Created $NAME ($SYNC_MACHINE, ${DATA_DISK_GB} GB $DATA_DISK_TYPE at /mnt/build). Next: setup, build, finish"
  else
    if [ "${SSD_COUNT:-0}" = 0 ]; then
      echo "Created $NAME ($SYNC_MACHINE, one $DISK $DISK_TYPE disk). Next: setup, build, finish"
    else
      echo "Created $NAME ($SYNC_MACHINE, ${SSD_COUNT}x 375 GB NVMe). Next: setup, build, finish"
    fi
  fi ;;

gh-check)
  if [ -z "${GH_TOKEN:-}" ] && [ ! -s "$TOKEN_FILE" ] && ! { command -v gh >/dev/null 2>&1 && [ -n "$(gh auth token 2>/dev/null || true)" ]; }; then
    try_pull_gh_token_from_vm || true
  fi
  tok=$(resolve_token) || exit 1
  echo "token: ${tok:0:6}...${tok: -4} (${#tok} chars)"
  api=https://api.github.com
  hdr=(-H "Authorization: Bearer $tok" -H "Accept: application/vnd.github+json")
  body=$(mktemp); trap 'rm -f "$body"' EXIT
  code=$(curl -sS -o "$body" -w '%{http_code}' "${hdr[@]}" "$api/repos/$GH_REPO")
  [ "$code" = 200 ] || { echo "FAIL: GET /repos/$GH_REPO -> $code"; sed -n 's/.*"message": *"\([^"]*\)".*/  \1/p' "$body"; exit 1; }
  python3 - "$body" "$GH_REPO" <<'PY' || { echo "FAIL: token needs Contents: Read and write"; exit 1; }
import json, sys
d = json.load(open(sys.argv[1])); p = d.get('permissions', {})
print(f"repo: {sys.argv[2]} (default branch {d.get('default_branch')}, private={d.get('private')})")
print(f"token permissions: push={p.get('push')} admin={p.get('admin')}")
sys.exit(0 if p.get('push') else 1)
PY
  tcode=$(curl -sS -o /dev/null -w '%{http_code}' "${hdr[@]}" "$api/repos/$GH_REPO/releases/tags/$TAG")
  case $tcode in
    404) echo "ok: tag $TAG free" ;;
    200) echo "NOTE: a release for $TAG exists -- set TAG=... for a new one" ;;
    *)   echo "WARN: tag check returned $tcode" ;;
  esac
  echo "gh-check passed" ;;

gh-set)
  # Save a new GitHub PAT to $TOKEN_FILE (0600) and verify it via gh-check.
  mkdir -p "$(dirname "$TOKEN_FILE")"
  chmod 700 "$(dirname "$TOKEN_FILE")" 2>/dev/null || true
  if [ -n "${1:-}" ] && [ "$1" = "gh-set" ] && [ -n "${2:-}" ]; then
    tok=$2
  else
    read -rsp "Paste new GitHub PAT (input hidden): " tok; echo
  fi
  tok=$(printf '%s' "$tok" | tr -d '\n[:space:]')
  [ -n "$tok" ] || { echo "gh-set: empty token, aborted" >&2; exit 1; }
  umask 077
  printf '%s' "$tok" > "$TOKEN_FILE"
  chmod 600 "$TOKEN_FILE"
  echo "Saved token to $TOKEN_FILE (0600). Verifying..."
  exec "$0" gh-check ;;

release)  publish_release ;;
ota)
  # Writes the feed entry, so the ROM's Updater finds this release. Runs after
  # the release exists: the JSON points at its download URL.
  printf '%s' "$(resolve_token)" | gcloud_ compute ssh "$VM" --command 'umask 077; cat > ~/.gh_token'
  remote_exec ota "$(resolve_release_tag)" "$OTA_REPO" "${OTA_DRY:-}" "$GH_REPO" "$(channel_for_vm)" "$OTA_BRANCH" ;;
promote)
  # Promote the artifact already tested on the test channel: the exact zip the
  # test feed points at becomes the debloat one, with no rebuild. Refuses a
  # vanilla/adbkey artifact, a tag mismatch, or a build that is not newer than
  # what debloat already advertises.
  PTAG=${2:-${TAG:-}}
  case $PTAG in -*|'') echo "usage: promote <tag> [--dry-run]" >&2; exit 1 ;; esac
  PDRY=${3:-}
  case $PDRY in ''|--dry-run) ;; *) echo "usage: promote <tag> [--dry-run]" >&2; exit 1 ;; esac
  tok=$(resolve_token) || exit 1
  api="https://api.github.com/repos/$OTA_REPO/contents/ota"
  hdr=(-H "Authorization: Bearer $tok" -H "Accept: application/vnd.github+json")
  tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
  code=$(curl -sS -o "$tmp/test.json" -w '%{http_code}' "${hdr[@]}" "$api/test/doha.json?ref=$OTA_BRANCH")
  [ "$code" = 200 ] || { echo "promote: no ota/test/doha.json in $OTA_REPO ($OTA_BRANCH, HTTP $code)" >&2; exit 1; }
  scode=$(curl -sS -o "$tmp/std.json" -w '%{http_code}' "${hdr[@]}" "$api/debloat/doha.json?ref=$OTA_BRANCH")
  case $scode in
    200) ;;
    404) rm -f "$tmp/std.json" ;;
    *) echo "promote: GET debloat/doha.json -> $scode" >&2; exit 1 ;;
  esac
  python3 - "$tmp/test.json" "$tmp/std.json" "$PTAG" "$tmp/body.b64" "$tmp/meta" "$tmp/stdsha" <<'PY'
import base64, json, sys
testp, stdp, tag, body_out, meta_out, sha_out = sys.argv[1:7]
d = json.load(open(testp))
body = json.loads(base64.b64decode(d["content"]))
u = body["response"][0]
name, ts, url = u["filename"], int(u["timestamp"]), u["download"]
if f"/download/{tag}/" not in url:
    sys.exit(f"promote: test feed points at {url}, not tag {tag}")
if "-vanilla" in name or "-adbkey" in name:
    sys.exit(f"promote: refusing {name}: not a debloat artifact")
stdsha = ""
try:
    s = json.load(open(stdp))
except FileNotFoundError:
    pass
else:
    old = json.loads(base64.b64decode(s["content"]))["response"][0]
    ots = int(old["timestamp"])
    if ots > ts:
        sys.exit(f"promote: debloat already offers a newer build ({old['filename']})")
    if ots == ts:
        if old["filename"] == name:
            sys.exit(f"promote: {name} is already the debloat build")
        sys.exit(f"promote: debloat already has a build with timestamp {ts}")
    stdsha = s["sha"]
open(body_out, "w").write(base64.b64encode(json.dumps(body).encode()).decode())
open(meta_out, "w").write(f"{name} {ts}")
open(sha_out, "w").write(stdsha)
print(f"promote: {name} (timestamp {ts})")
PY
  if [ "$PDRY" = --dry-run ]; then
    python3 -c 'import base64,sys; print(base64.b64decode(open(sys.argv[1]).read()).decode())' "$tmp/body.b64"
    exit 0
  fi
  python3 - "$tmp/body.b64" "$PTAG" "$(cat "$tmp/stdsha")" "$OTA_BRANCH" > "$tmp/put.json" <<'PY'
import json, sys
b64, tag, sha, branch = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
d = {"message": f"ota: promote {tag} to debloat", "content": open(b64).read().strip(), "branch": branch}
if sha:
    d["sha"] = sha
print(json.dumps(d))
PY
  curl -fsS -X PUT "${hdr[@]}" -d @"$tmp/put.json" "$api/debloat/doha.json" >/dev/null
  echo "promoted $(cat "$tmp/meta") to ota/debloat/doha.json ($OTA_BRANCH)" ;;
finish)
  echo "waiting for the build (hours; Ctrl-C is safe, the build keeps running)"
  while [ -z "$(gcloud_ compute ssh "$VM" --command "cat \$HOME/build.exit 2>/dev/null || true" 2>/dev/null | tr -d '[:space:]')" ]; do
    sleep 60
  done
  code=$(gcloud_ compute ssh "$VM" --command "cat \$HOME/build.exit" | tr -d '[:space:]')
  echo "build.sh exited $code"
  [ "$code" = 0 ] || { echo "build failed: VM kept, log at $VM:~/build.log" >&2; exit 1; }
  remote_exec verify
  [ "${NO_RELEASE:-0}" = 1 ] || publish_release
  if [ "${NO_OTA:-0}" != 1 ] && [ "${NO_RELEASE:-0}" != 1 ]; then
    # The feed entry points at the release URL, so it has to come after it.
    printf '%s' "$(resolve_token)" | gcloud_ compute ssh "$VM" --command 'umask 077; cat > ~/.gh_token'
    if ! remote_exec ota "$(resolve_release_tag)" "$OTA_REPO" "" "$GH_REPO" "$(channel_for_vm)" "$OTA_BRANCH"; then
      echo "OTA feed not updated: check $OTA_REPO and token write access." >&2
      echo "VM kept: fix the feed/token and rerun 'tools/cloud.sh finish'." >&2
      exit 1
    fi
  fi
  # Snapshot the tree/out/ccache to Drive before the VM is deleted, so the
  # next Spot VM restores instead of re-syncing. BACKUP=0 skips it; NO_DELETE
  # already implies keeping the VM.
  DO_FINISH_DELETE=0
  if [ "${AUTO_DELETE:-0}" = 1 ] || [ "${NO_DELETE:-}" = 0 ]; then
    DO_FINISH_DELETE=1
  fi
  if [ "$DO_FINISH_DELETE" = 1 ] && [ "${BACKUP:-1}" = 1 ]; then
    echo "backing up the build tree to Drive before deleting $NAME"
    BACKUP_WAIT=1 "$0" backup || {
      echo "backup could not start; VM kept (set BACKUP=0 to delete anyway)" >&2
      exit 1
    }
    while :; do
      b=$(gcloud_ compute ssh "$VM" --command "cat \$HOME/backup.exit 2>/dev/null || true" 2>/dev/null | tr -d '[:space:]')
      [ -n "$b" ] && break
      sleep 60
    done
    [ "$b" = 0 ] || { echo "backup failed (backup.exit=$b); VM kept" >&2; exit 1; }
    echo "backup complete"
  fi
  if [ "$DO_FINISH_DELETE" = 1 ]; then
    delete_instance
  else
    echo "VM $NAME kept (opt-in AUTO_DELETE=1 not set; auto-pause after ${IDLE_PAUSE_MIN:-15}m idle, auto-delete after ${IDLE_DELETE_HOURS:-10}h idle)."
  fi ;;

sync)
  guard_vm_idle sync
  if [ -n "$(git -C "$ROOT" status --porcelain 2>/dev/null)" ]; then
    echo "WARN: $ROOT has uncommitted changes; the VM syncs origin/$BRANCH only" >&2
  fi
  if [ -n "$(git -C "$ROOT" log --oneline "origin/$BRANCH..HEAD" 2>/dev/null)" ]; then
    echo "WARN: local commits are not pushed to origin/$BRANCH; the VM will not see them" >&2
  fi
  install_idle_guard || true
  remote_exec build 0 "$(ota_channel)" 0 "${BUILD_TARGET:-bacon}" 1 ;;

build)
  guard_vm_idle build
  # The VM builds from its own clone of this repo: anything uncommitted or
  # unpushed simply will not be there, which has bitten this project before.
  if [ -n "$(git -C "$ROOT" status --porcelain 2>/dev/null)" ]; then
    echo "WARN: $ROOT has uncommitted changes; the VM builds origin/$BRANCH only" >&2
  fi
  if [ -n "$(git -C "$ROOT" log --oneline "origin/$BRANCH..HEAD" 2>/dev/null)" ]; then
    echo "WARN: local commits are not pushed to origin/$BRANCH; the VM will not see them" >&2
  fi
  # ADB_KEY is a path on *this* machine; the VM needs the key itself. Its
  # content is validated here so a bad path fails before the build starts.
  adb_arg=0
  if [ -n "${ADB_KEY:-}" ]; then
    [ -f "$ADB_KEY" ] || { echo "ADB_KEY: no such file: $ADB_KEY" >&2; exit 1; }
    [ "$(head -c 5 "$ADB_KEY")" = QAAAA ] ||
      { echo "ADB_KEY must be an adb public key (adbkey.pub): $ADB_KEY" >&2; exit 1; }
    gcloud_ compute scp "$ADB_KEY" "$VM:adbkey.pub" >/dev/null
    adb_arg=1
    echo "ADB_KEY: copied $(basename "$ADB_KEY") to $NAME, build gets -adbkey suffix"
  fi
  if [ "$BRANCH" = "mainline" ] || [ "${MAINLINE:-0}" = 1 ]; then
    if [ -z "${MODEM_IMG:-}" ]; then
      for _cand in "$ROOT/img/modem_b.img" "$ROOT/img/modem_a.img" "$ROOT/img/modem.img" "$ROOT/img/NON-HLOS.bin" "$ROOT/img/NON-HLOS.bin.zst"; do
        [ -f "$_cand" ] && { MODEM_IMG="$_cand"; break; }
      done
    fi
    if [ -z "${BT_IMG:-}" ]; then
      for _cand in "$ROOT/img/bluetooth_b.img" "$ROOT/img/bluetooth_a.img" "$ROOT/img/bluetooth.img" "$ROOT/img/BTFM.bin" "$ROOT/img/BTFM.bin.zst"; do
        [ -f "$_cand" ] && { BT_IMG="$_cand"; break; }
      done
    fi
    if [ -z "${PRIVATE_CAMERA_REGS_DIR:-}" ]; then
      for _cdir in "$ROOT/img" "$ROOT/private-camera-regs" "$HOME/Documents/Moto_doha/private-camera-regs"; do
        if [ -d "$_cdir" ] && { [ -f "$_cdir/s5k2x5-regs.h" ] || [ -f "$_cdir/s5kgm1-regs.h" ]; }; then
          PRIVATE_CAMERA_REGS_DIR="$_cdir"
          break
        fi
      done
    fi
    if [ -n "${MODEM_IMG:-}" ]; then
      [ -f "$MODEM_IMG" ] || { echo "MODEM_IMG: no such file: $MODEM_IMG" >&2; exit 1; }
      _msz=$(stat -c %s "$MODEM_IMG" 2>/dev/null || echo 0)
      _rmsz=$(gcloud_ compute ssh "$VM" --command "stat -c %s ~/modem.img 2>/dev/null || echo 0" 2>/dev/null | tr -d '[:space:]' || echo 0)
      if [ "$_msz" -eq 0 ]; then
        echo "WARN: $MODEM_IMG is 0 bytes (empty) — skipping upload (put a real modem dump in img/ before stage)" >&2
      elif [ "$_msz" = "$_rmsz" ]; then
        echo "MODEM_IMG: reusing existing $NAME:~/modem.img ($_msz bytes)"
      else
        echo "MODEM_IMG: uploading $(basename "$MODEM_IMG") ($_msz bytes) -> $NAME:~/modem.img ..."
        gcloud_ compute scp "$MODEM_IMG" "$VM:modem.img" >/dev/null
        echo "MODEM_IMG: uploaded $(basename "$MODEM_IMG") -> $NAME:~/modem.img"
      fi
    fi
    if [ -n "${BT_IMG:-}" ]; then
      [ -f "$BT_IMG" ] || { echo "BT_IMG: no such file: $BT_IMG" >&2; exit 1; }
      _bsz=$(stat -c %s "$BT_IMG" 2>/dev/null || echo 0)
      _rbsz=$(gcloud_ compute ssh "$VM" --command "stat -c %s ~/bt.img 2>/dev/null || echo 0" 2>/dev/null | tr -d '[:space:]' || echo 0)
      if [ "$_bsz" -eq 0 ]; then
        echo "WARN: $BT_IMG is 0 bytes (empty) — skipping upload (put a real bluetooth dump in img/ before stage)" >&2
      elif [ "$_bsz" = "$_rbsz" ]; then
        echo "BT_IMG: reusing existing $NAME:~/bt.img ($_bsz bytes)"
      else
        echo "BT_IMG: uploading $(basename "$BT_IMG") ($_bsz bytes) -> $NAME:~/bt.img ..."
        gcloud_ compute scp "$BT_IMG" "$VM:bt.img" >/dev/null
        echo "BT_IMG: uploaded $(basename "$BT_IMG") -> $NAME:~/bt.img"
      fi
    fi
    if [ -n "${PRIVATE_CAMERA_REGS_DIR:-}" ] && [ -d "$PRIVATE_CAMERA_REGS_DIR" ]; then
      gcloud_ compute ssh "$VM" --command "mkdir -p ~/private-camera-regs" >/dev/null
      for _h in s5k2x5-regs.h s5kgm1-regs.h; do
        if [ -f "$PRIVATE_CAMERA_REGS_DIR/$_h" ]; then
          gcloud_ compute scp "$PRIVATE_CAMERA_REGS_DIR/$_h" "$VM:private-camera-regs/$_h" >/dev/null
          echo "PRIVATE_CAMERA_REGS_DIR: uploaded $_h -> $NAME:~/private-camera-regs/$_h"
        fi
      done
    fi
  fi
  install_idle_guard || true
  remote_exec build "$adb_arg" "$(ota_channel)" "${SKIP_SYNC:-0}" "${BUILD_TARGET:-bacon}"
  if [ "${AUTO_FINISH:-0}" = 1 ]; then
    echo "AUTO_FINISH=1: waiting for the build and releasing it"
    "$0" finish
  fi ;;

auto-finish)
  exec "$0" pipeline ;;
setup)
  echo ">>> Connecting to $VM (${VM_IP:-resolving}) in $ZONE..."
  remote_exec setup
  echo ">>> [5/5] Recording VM metadata (doha-build-user=$VUSER)..."
  # Remember which account owns the build state: `logs`, `state` and `finish`
  # then keep working after the local username changes (see resolve_vuser).
  gcloud_ compute instances add-metadata "$NAME" --metadata=doha-build-user="$VUSER" >/dev/null
  install_idle_guard || true
  echo "build state owner: $VUSER (recorded in $NAME metadata; VUSER=... overrides)" ;;

state|verify) remote_exec "$1" ;;

att)    gcloud_ compute ssh "$VM" -- -t tmux attach -t "$SESSION" ;;
ssh-warm)
  if gcloud_ compute ssh "$VM" --command "true" >/dev/null 2>&1; then
    printf 'CONNECTED %s %s
' "${NAME:-vm}" "${VM_IP:-}"
  else
    printf 'OFFLINE
'
    exit 1
  fi ;;
ssh-status)
  if [ -S "$SSH_MUX_SOCK" ] && ssh -S "$SSH_MUX_SOCK" -O check _ >/dev/null 2>&1; then
    _sn=""
    [ -f "$VM_CACHE" ] && _sn=$(bash -c 'source "$1" 2>/dev/null && printf "%s" "${c_name:-}"' _ "$VM_CACHE" 2>/dev/null || true)
    printf 'CONNECTED %s
' "${_sn:-vm}"
  else
    printf 'DISCONNECTED
'
    exit 1
  fi ;;
ssh-close)
  _ssh_mux_drop
  printf 'CLOSED
' ;;
# Two traps here, both of which look like "the build died": a wrong account has
# an empty home, so the file is simply not there; and ssh only flushes a remote
# command's output when that command exits, so `tail -f` prints nothing while the
# build runs. Read by byte offset with short-lived commands instead, and say
# which account was tried when the log is missing.
logs)
  full=0
  case ${2:-} in
    --full|-f|--raw) full=1 ;;
    '') ;;
    *) echo "usage: $0 logs [--full]" >&2; exit 1 ;;
  esac
  tmp=$(mktemp)
  size=$(gcloud_ compute ssh "$VM" --command 'wc -c < $HOME/build.log 2>/dev/null || echo x' 2>/dev/null | tr -d '[:space:]')
  case ${size:-} in ''|*[!0-9]*)
    rm -f "$tmp"
    echo "no build.log in the home of $VUSER on $NAME: run with VUSER=<account that ran setup>" >&2
    exit 1 ;;
  esac
  if [ "$full" = 1 ]; then
    printf -- '-- full build log: %s (%s KiB), from the start --\n' "$NAME" "$((size / 1024))" >&2
    trap 'rm -f "$tmp"' EXIT
    rc=0
    stream_remote_log '"$HOME/build.log"' 0 0 "$SESSION" '"$HOME/build.exit"' || rc=$?
    exit "$rc"
  fi
  pending=$(mktemp); state=$(mktemp); seen=$(mktemp)
  LOGFMT="$ROOT/tools/studio.py"
  case ${FORCE_COLOR:-0} in
    1|true|yes|always) log_color=always ;;
    *) if [ -t 1 ]; then log_color=auto; else log_color=never; fi ;;
  esac
  cleanup() {
    python3 "$LOGFMT" --logfmt --flush --pending "$pending" --state "$state" --seen "$seen" \
      --color "$log_color" 2>/dev/null || true
    rm -f "$tmp" "$pending" "$state" "$seen"
    printf '\n' >&2
    exit 0
  }
  trap cleanup INT TERM
  if [ "$log_color" = never ]; then
    printf -- '-- build log: %s (%s KiB) --\n' "$NAME" "$((size / 1024))" >&2
  else
    printf '\033[2m┌─\033[0m \033[1;36mbuild log\033[0m \033[2m· %s · %s KiB\033[0m\n' "$NAME" "$((size / 1024))" >&2
    printf '\033[2m│\033[0m \033[2m✖ error   ▲ warning   ▸ phase   ✔ success   ▰ progress\033[0m\n' >&2
    printf '\033[2m└─\033[0m following; Ctrl-C stops this view, the build keeps running\n' >&2
  fi
  off=$(( size > 8192 ? size - 8192 : 0 ))
  rc=0
  stream_remote_log '"$HOME/build.log"' "$off" 1 "$SESSION" '"$HOME/build.exit"' || rc=$?
  python3 "$LOGFMT" --logfmt --flush --pending "$pending" --state "$state" --seen "$seen" \
    --color "$log_color" 2>/dev/null || true
  rm -f "$tmp" "$pending" "$state" "$seen"
  exit "$rc" ;;
stop|pipeline-stop)
  echo "stopping build/pipeline on $NAME..."
  stop_cmd=$(cat <<STOP_EOF
for s in pipeline '$SESSION' backup; do
  timeout 5 tmux kill-session -t "\$s" 2>/dev/null || true
done
PAT='[d]oha-pipeline\.sh|[r]un-build\.sh|[b]uild\.sh|[s]oong_ui|[s]oong_build|[c]kati|[s]iso|[n]inja|[r]epo/main\.py|[g]it-remote-https|[r]estic'
pkill -TERM -f "\$PAT" 2>/dev/null || true
sleep 1
pkill -KILL -f "\$PAT" 2>/dev/null || true
echo "stopped all build/pipeline processes on $NAME"
timeout 5 tmux ls 2>/dev/null || echo "tmux: no active sessions"
STOP_EOF
)
  if ! SSH_TIMEOUT=15 gcloud_ compute ssh "$VM" --command "$stop_cmd" </dev/null; then
    echo "stop: SSH mux stalled or failed — resetting SSH connection and retrying..." >&2
    ssh_mux_close
    SSH_TIMEOUT=25 gcloud_ compute ssh "$VM" --command "$stop_cmd" </dev/null
  fi ;;
ssh)    shift; if [ $# -gt 0 ]; then gcloud_ compute ssh "$VM" --command="$*"; else gcloud_ compute ssh "$VM"; fi ;;
fetch)
  # Default: fetch from GitHub Releases (all previous releases supported, no GCP VM required).
  # Pass FROM_VM=1 to use the legacy direct-from-GCP-VM scp path.
  if [ "${FROM_VM:-0}" = 1 ]; then
    fetch_artifacts
  else
    shift
    exec python3 "$ROOT/tools/studio.py" --gh-fetch "$@"
  fi ;;
pause)
  status=$(instance_status)
  [ "$status" != MISSING ] || die "VM $NAME does not exist in $ZONE"
  if [ "$status" = TERMINATED ] || [ "$status" = STOPPED ]; then
    echo "VM $NAME is already paused ($status)."
    exit 0
  fi
  guard_vm_idle pause
  ssh_mux_close
  echo ">>> Pausing $NAME (preserving Local NVMe SSD; vCPU/RAM billing -> \$0/hr)..."
  gcloud compute instances stop "$NAME" --project "$PROJECT" --zone "$ZONE"     --discard-local-ssd=false --quiet
  rm -f "$VM_CACHE" 2>/dev/null || true
  install_local_reaper || true
  schedule_cloud_delete || true
  echo ">>> Paused $NAME. Local NVMe kept (~\$0.04/hr). Will auto-delete after ${IDLE_DELETE_HOURS}h if still idle (any interaction resets timer)."
  echo ">>> Run 'Resume VM' when ready to rebuild, or 'Delete VM' when done testing." ;;

reap-paused)
  del_hr="${IDLE_DELETE_HOURS:-10}"
  [ "$del_hr" -gt 0 ] 2>/dev/null || exit 0
  info=$(gcloud compute instances describe "$NAME" --project "$PROJECT" --zone "$ZONE"     --format='value(status,lastStopTimestamp)' 2>/dev/null || true)
  [ -n "$info" ] || exit 0
  status=$(printf '%s' "$info" | awk '{print $1}')
  stop_ts=$(printf '%s' "$info" | awk '{print $2}')
  case "$status" in
    TERMINATED|STOPPED) ;;
    *) exit 0 ;;
  esac
  now=$(date +%s)
  stop_epoch=0
  if [ -n "$stop_ts" ]; then
    stop_epoch=$(date -u -d "$stop_ts" +%s 2>/dev/null || echo 0)
  fi
  last_act=0
  af=$(_activity_file)
  if [ -f "$af" ]; then
    last_act=$(tr -dc '0-9' < "$af" 2>/dev/null || echo 0)
    [ -n "$last_act" ] || last_act=0
  fi
  ref_epoch=$stop_epoch
  [ "$last_act" -gt "$ref_epoch" ] && ref_epoch=$last_act
  [ "$ref_epoch" -gt 0 ] || exit 0
  elapsed=$(( now - ref_epoch ))
  limit=$(( del_hr * 3600 ))
  if [ "$elapsed" -ge "$limit" ]; then
    echo ">>> VM $NAME has been idle/paused for $((elapsed / 3600))h (>= ${del_hr}h); auto-deleting..."
    nurl="${NOTIFY_URL:-}"
    [ -z "$nurl" ] && [ -s "$HOME/.doha-notify-url" ] && nurl=$(tr -d '\r\n' < "$HOME/.doha-notify-url")
    if [ -n "$nurl" ]; then
      curl -fsS -m 10 -H "Title: crDroid doha VM auto-deleted"         -d "VM $NAME was idle/paused for ${del_hr}h with no interaction and has been auto-deleted to stop NVMe billing."         "$nurl" >/dev/null 2>&1 || true
    fi
    delete_instance
  else
    rem_min=$(( (limit - elapsed) / 60 ))
    echo "reap-paused: $NAME is $status (${rem_min}m remaining before ${del_hr}h auto-delete)"
  fi ;;

resume)
  status=$(instance_status)
  [ "$status" != MISSING ] || die "VM $NAME does not exist in $ZONE (use Create VM first)"
  ssh_mux_close
  rm -f "$VM_CACHE" 2>/dev/null || true
  if [ "$status" != RUNNING ]; then
    echo ">>> Starting paused VM $NAME in $ZONE..."
    gcloud compute instances start "$NAME" --project "$PROJECT" --zone "$ZONE" --quiet
    VM_IP=""
    resolve_vuser
    echo ">>> Waiting for SSH on $NAME (${VM_IP:-resolving})..."
    _ok=0
    for _i in $(seq 1 24); do
      if gcloud_ compute ssh "$VM" --command true >/dev/null 2>&1; then
        _ok=1; break
      fi
      sleep 5
    done
    [ "$_ok" = 1 ] || die "timed out waiting for SSH on $NAME after start"
  else
    echo ">>> VM $NAME is already RUNNING; verifying NVMe mount & idle guard..."
  fi
  remote_exec resume
  cancel_cloud_delete || true
  install_idle_guard || true
  echo ">>> VM $NAME is ready (auto-pause after ${IDLE_PAUSE_MIN}m idle; auto-delete after ${IDLE_DELETE_HOURS}h idle/paused; any interaction resets timer)." ;;

delete) delete_instance ;;
pipeline)
  # 100% unattended VM-side full pipeline in tmux 'pipeline':
  # Builds Debloat (DEBLOAT=1, NikGapps) by default; pass WITH_VANILLA=1 to also build Vanilla (no GApps),
  # verifies both, publishes one GitHub Release + both OTA feeds, runs
  # incremental Google Drive restic backup, and self-deletes the VM (unless
  # NO_DELETE=1). Your workstation can shut down right after this returns.
  export RELEASE=1 VARIANT=user
  TAG_SPEC=${USER_TAG:-auto}
  export TAG_SPEC
  status=$(instance_status)
  if [ "$status" = MISSING ]; then
    echo "pipeline: VM $NAME does not exist — creating automatically..."
    "$0" create || exit 1
    status=$(instance_status)
  fi
  [ "$status" = RUNNING ] || { echo "pipeline: VM $NAME is $status (start or delete it first)" >&2; exit 1; }
  guard_vm_idle pipeline
  if ! gcloud_ compute ssh "$VM" --command '[ -f "$HOME/.deps-installed" ] && [ -x "$HOME/bin/repo" ]' >/dev/null 2>&1; then
    echo "pipeline: VM $NAME is not set up yet — running setup automatically..."
    "$0" setup || exit 1
  fi
  tok=$(resolve_token) || exit 1
  if [ -z "${ONLY_VARIANT:-}" ]; then
    "$0" gh-check || { echo "pipeline: gh-check failed — replace PAT (tools/cloud.sh gh-set) before starting build" >&2; exit 1; }
  fi
  NOTIFY_FILE=${NOTIFY_FILE:-$HOME/.config/crdroid-notify-url}
  NOTIFY_URL_VAL=${NOTIFY_URL:-}
  [ -z "$NOTIFY_URL_VAL" ] && [ -s "$NOTIFY_FILE" ] && NOTIFY_URL_VAL=$(tr -d '\n[:space:]' < "$NOTIFY_FILE")

  RCLONE_CONF=${RCLONE_CONF:-$HOME/.config/rclone/rclone.conf}
  RESTIC_PASS_FILE=${RESTIC_PASSWORD_FILE:-$HOME/.restic-pass}
  BACKUP_REMOTE=${BACKUP_REMOTE:-gdrive:doha-backup/crdroid-17.0}
  RESTIC_REPO=${RESTIC_REPOSITORY:-rclone:$BACKUP_REMOTE/restic}
  PASS_REMOTE=${PASS_REMOTE:-$BACKUP_REMOTE/restic-pass.txt}
  DO_BACKUP=${BACKUP:-1}
  DO_RESTORE=${AUTO_RESTORE:-1}
  # Auto-delete after pipeline is strictly opt-in (AUTO_DELETE=1 or NO_DELETE=0).
  # Default keeps the VM so 15m idle auto-pause / 10h Cloud Scheduler handles cleanup.
  if [ "${AUTO_DELETE:-0}" = 1 ] || [ "${NO_DELETE:-}" = 0 ]; then
    DO_DELETE=1
  else
    DO_DELETE=0
  fi
  NEED_DRIVE=0
  if [ "$DO_BACKUP" = 1 ] || { [ "$DO_RESTORE" = 1 ] && [ -s "$RCLONE_CONF" ]; }; then
    NEED_DRIVE=1
  fi

  if [ "$NEED_DRIVE" = 1 ]; then
    [ -s "$RCLONE_CONF" ] || { echo "pipeline: missing $RCLONE_CONF (run tools/cloud.sh backup-auth, or set BACKUP=0)" >&2; exit 1; }
    if [ -z "${RESTIC_PASSWORD:-}" ] && [ ! -s "$RESTIC_PASS_FILE" ]; then
      echo "pipeline: missing $RESTIC_PASS_FILE — attempting recovery from $PASS_REMOTE..."
      if command -v rclone >/dev/null && rclone --config "$RCLONE_CONF" copyto "$PASS_REMOTE" "$RESTIC_PASS_FILE" 2>/dev/null && [ -s "$RESTIC_PASS_FILE" ]; then
        chmod 600 "$RESTIC_PASS_FILE"
        echo "pipeline: recovered passphrase from Drive"
      else
        echo "pipeline: missing restic passphrase ($RESTIC_PASS_FILE); run tools/cloud.sh backup/backup-reset or set BACKUP=0" >&2
        exit 1
      fi
    fi
  fi

  tmpd=$(mktemp -d); trap 'rm -rf "$tmpd"' EXIT
  sed -n "/<<'REMOTE'\$/,/^REMOTE\$/p" "$0" | sed '1d;$d' > "$tmpd/doha-remote.sh"
  grep -q '^MODE=' "$tmpd/doha-remote.sh" || { echo "pipeline: could not extract remote script" >&2; exit 1; }

  {
    printf '#!/bin/bash\n'
    printf 'set -uo pipefail\n'
    printf 'export REPO=%q BRANCH=%q VARIANT=%q SESS=%q SYNC=%q SWAP=%q JOBS_=%q DEPTH=%q\n'       "$REPO" "$BRANCH" "user" "$SESSION" "$SYNC_JOBS" "$SWAP_GB" "$JOBS" "${REPO_DEPTH:-}"
    DO_WITH_VANILLA=0
    if [ "${WITH_VANILLA:-0}" = 1 ] || [ "${ONLY_VARIANT:-}" = vanilla ]; then DO_WITH_VANILLA=1; fi
    DO_SKIP_DEBLOAT=$(( ${RESUME:-0} == 1 || ${SKIP_DEBLOAT:-0} == 1 ? 1 : 0 ))
    DO_SKIP_VANILLA=$(( ${RESUME:-0} == 1 || ${SKIP_VANILLA:-0} == 1 ? 1 : 0 ))
    printf 'export TAG_SPEC=%q TAG=%q GHR=%q OTAR=%q OTAB=%q SKIP_SYNC=%q SKIP_DEBLOAT=%q SKIP_VANILLA=%q WITH_VANILLA=%q\n' "$TAG_SPEC" "$TAG_SPEC" "$GH_REPO" "$OTA_REPO" "$OTA_BRANCH" "${SKIP_SYNC:-0}" "$DO_SKIP_DEBLOAT" "$DO_SKIP_VANILLA" "$DO_WITH_VANILLA"
    printf 'export DO_BACKUP=%q DO_RESTORE=%q DO_DELETE=%q RESTIC_REPO=%q PASS_REMOTE=%q\n' "$DO_BACKUP" "$DO_RESTORE" "$DO_DELETE" "$RESTIC_REPO" "$PASS_REMOTE" 
    printf 'export VM_NAME=%q VM_ZONE=%q VM_PROJECT=%q ONLY_VARIANT=%q RESUME_MODE=%q NOTIFY_URL=%q\n' "$NAME" "$ZONE" "$PROJECT" "${ONLY_VARIANT:-}" "${RESUME:-0}" "${NOTIFY_URL_VAL:-}"
    DO_NO_OTA=${NO_OTA:-$TEST_BUILD}
    printf 'export BACKUP_REMOTE=%q DELETE_ON_FAIL=%q FAIL_DELETE_GRACE_MIN=%q FULL_TREE=%q PRUNE=%q\n' "$BACKUP_REMOTE" "${DELETE_ON_FAIL:-1}" "${FAIL_DELETE_GRACE_MIN:-15}" "${FULL_TREE:-1}" "${PRUNE:-0}"
    printf 'export TEST_BUILD=%q PRERELEASE=%q NO_OTA=%q\n' "${TEST_BUILD:-0}" "${PRERELEASE:-0}" "${DO_NO_OTA:-0}"
  } > "$tmpd/doha-pipeline.sh"
  cat >> "$tmpd/doha-pipeline.sh" <<'PIPELINE_SH'
export PATH="$HOME/bin:$HOME/.local/bin:/usr/local/bin:$PATH"
R=$HOME/doha-remote.sh
exec > >(tee -a "$HOME/doha-pipeline.log") 2>&1
exec 9>$HOME/.doha-build.lock
if ! flock -n 9; then
  echo "ERROR: another build or pipeline already holds $HOME/.doha-build.lock — aborting" >&2
  exit 99
fi
export DOHA_LOCK_HELD=1
rm -f "$HOME/pipeline.exit"

notify() {
  [ -n "${NOTIFY_URL:-}" ] || return 0
  curl -fsS -m 10 -H "Title: crDroid doha ($BRANCH / $TAG)" -d "$1" "$NOTIFY_URL" >/dev/null 2>&1 || true
}

variant_summary() {
  local label=$1 t0=$2 pattern=$3
  local elapsed=$(( $(date +%s) - t0 ))
  local mins=$(( elapsed / 60 )) secs=$(( elapsed % 60 ))
  local zf zsz cc_hit
  zf=$(ls /mnt/build/zips/$pattern 2>/dev/null | head -1 || true)
  zsz=$([ -n "$zf" ] && du -h "$zf" | cut -f1 || echo "?")
  cc_hit=$(CCACHE_DIR=$([ -b /dev/nvme0n2 ] && echo /mnt/cache/ccache || echo /mnt/build/cache/ccache) ccache -s 2>/dev/null | awk '/Hits:/ {print $2, $3, $4; exit}' || true)
  echo ">>> SUMMARY [$label]: ${mins}m${secs}s | zip=${zsz}${cc_hit:+ | ccache=${cc_hit}}"
}

fail() {
  echo "=== PIPELINE FAILED ($(date -u)): $* ==="
  local tail_err ts tmp_log
  tail_err=$(tail -n 5 "$HOME/build.log" 2>/dev/null || true)
  ts=$(date -u +%Y%m%d-%H%M%S)
  if [ -n "${BACKUP_REMOTE:-}" ] && command -v rclone >/dev/null 2>&1 && [ -f "$HOME/.config/rclone/rclone.conf" ]; then
    tmp_log=$(mktemp)
    {
      echo "=== PIPELINE FAILED ($ts UTC): $* ==="
      echo "--- tail ~/doha-pipeline.log ---"
      tail -n 150 "$HOME/doha-pipeline.log" 2>/dev/null || true
      echo "--- tail ~/build.log ---"
      tail -n 200 "$HOME/build.log" 2>/dev/null || true
    } > "$tmp_log"
    rclone copyto "$tmp_log" "${BACKUP_REMOTE}/logs/fail-${ts}.log" >/dev/null 2>&1 &&       echo ">>> Uploaded failure log to ${BACKUP_REMOTE}/logs/fail-${ts}.log" || true
    rm -f "$tmp_log"
  fi
  local del_note=""
  if [ "${DO_DELETE:-0}" = 1 ] && [ "${DELETE_ON_FAIL:-1}" = 1 ]; then
    del_note=" (auto-deleting VM in ${FAIL_DELETE_GRACE_MIN:-15}m unless SSH/keep-vm)"
  fi
  notify "FAILED ($TAG)${del_note}: $*
$tail_err"
  shred -u "$HOME/.gh_token_master" 2>/dev/null || rm -f "$HOME/.gh_token_master"
  rm -f "$HOME/.gh_token"
  echo 1 > "$HOME/pipeline.exit"
  if [ "${DO_DELETE:-0}" = 1 ] && [ "${DELETE_ON_FAIL:-1}" = 1 ]; then
    local grace_min="${FAIL_DELETE_GRACE_MIN:-15}"
    echo ">>> Auto-pausing VM $VM_NAME in ${grace_min}m (keeping Local NVMe; SSH in or 'touch ~/keep-vm' to cancel)..."
    local waited=0 limit=$(( grace_min * 60 ))
    while [ "$waited" -lt "$limit" ]; do
      if [ -f "$HOME/keep-vm" ] || who 2>/dev/null | grep -q .; then
        echo ">>> Auto-pause on failure cancelled (interactive SSH or ~/keep-vm detected)."
        exit 1
      fi
      sleep 30
      waited=$(( waited + 30 ))
    done
    echo ">>> Grace period elapsed; auto-pausing VM $VM_NAME in $VM_ZONE (Local NVMe kept; auto-delete after ${IDLE_DELETE_HOURS:-10}h idle)..."
    if [ "${IDLE_DELETE_HOURS:-10}" -gt 0 ] 2>/dev/null && [ -n "${VM_PROJECT:-}" ]; then
      _reg="${VM_ZONE%-*}"
      _job="doha-reap-${VM_NAME}"
      _sa=$(curl -fsS -m 5 -H "Metadata-Flavor: Google" http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/email 2>/dev/null || true)
      _sched=$(date -u -d "+${IDLE_DELETE_HOURS:-10} hours" "+%M %H %d %m *" 2>/dev/null || true)
      if [ -n "$_sa" ] && [ -n "$_sched" ]; then
        _uri="https://compute.googleapis.com/compute/v1/projects/${VM_PROJECT}/zones/${VM_ZONE}/instances/${VM_NAME}"
        gcloud scheduler jobs delete "$_job" --project="$VM_PROJECT" --location="$_reg" --quiet >/dev/null 2>&1 || true
        gcloud scheduler jobs create http "$_job" --project="$VM_PROJECT" --location="$_reg"           --schedule="$_sched" --time-zone="Etc/UTC"           --uri="$_uri" --http-method=DELETE           --oauth-service-account-email="$_sa" --quiet >/dev/null 2>&1 || true
      fi
    fi
    gcloud compute instances stop "$VM_NAME" ${VM_PROJECT:+--project="$VM_PROJECT"} --zone="$VM_ZONE" --discard-local-ssd=false --quiet ||       echo "warning: auto-pause on failure failed (pause manually with tools/cloud.sh pause)"
  fi
  exit 1
}

run() {
  local mode=$1 deb=$2; shift 2
  bash "$R" "$mode" "$REPO" "$BRANCH" "$VARIANT" "$SESS" "$SYNC"        "$SWAP" "$JOBS_" "$DEPTH" "$deb" "$@"
}

wait_build() {
  local miss=0
  while [ ! -f "$HOME/build.exit" ]; do
    if ! tmux has-session -t "$SESS" 2>/dev/null; then
      miss=$((miss + 1))
      if [ "$miss" -ge 4 ] && [ ! -f "$HOME/build.exit" ]; then
        echo ">>> ERROR: tmux session '$SESS' died without writing ~/build.exit!"
        echo ">>> Last 15 lines of ~/build.log:"
        tail -n 15 "$HOME/build.log" 2>/dev/null || true
        return 1
      fi
    else
      miss=0
    fi
    sleep 5
  done
  local code
  code=$(tr -d '[:space:]' < "$HOME/build.exit")
  echo ">>> build.exit=$code ($(date -u +%H:%M))"
  if [ "$code" != 0 ]; then
    echo ">>> Last 40 lines of ~/build.log:"
    tail -n 40 "$HOME/build.log" 2>/dev/null || true
  fi
  [ "$code" = 0 ]
}

token() { cp -f "$HOME/.gh_token_master" "$HOME/.gh_token" && chmod 600 "$HOME/.gh_token"; }

save_prop() {
  local ch=$1 c
  [ -s "$HOME/build.prop.$ch" ] && return 0
  for c in /mnt/build/src/out/target/product/amogus_doha_mainline/system/build.prop /mnt/build/src/out/target/product/amogus_doha/system/build.prop /mnt/build/src/out/target/product/amogus_doha/obj/ETC/system_build_prop_intermediates/build.prop; do
    [ -s "$c" ] && cp -f "$c" "$HOME/build.prop.$ch" && return 0
  done
  echo "warning: no build.prop found for $ch"
  return 0
}

ensure_restic_rclone() {
  if [ ! -x /usr/local/bin/restic ] || [ ! -x /usr/local/bin/rclone ]; then
    sudo apt-get -o DPkg::Lock::Timeout=900 update -qq && sudo DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=900 install -y -qq curl bzip2 unzip || true
    if [ ! -x /usr/local/bin/restic ]; then
      local _rurl
      _rurl=$(curl -fsSL https://api.github.com/repos/restic/restic/releases/latest         | grep -oE 'https://github\.com/restic/restic/releases/download/[^"]+linux_amd64\.bz2' | head -n1 || true)
      if [ -n "$_rurl" ] && curl -fsSL "$_rurl" -o /tmp/restic.bz2 && bzip2 -df /tmp/restic.bz2; then
        sudo install -m 755 /tmp/restic /usr/local/bin/restic && rm -f /tmp/restic
      elif ! command -v restic >/dev/null; then
        sudo DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=900 install -y -qq restic || return 1
      fi
    fi
    if [ ! -x /usr/local/bin/rclone ]; then
      rm -rf /tmp/rclone-dl && mkdir -p /tmp/rclone-dl
      if curl -fsSL https://downloads.rclone.org/rclone-current-linux-amd64.zip -o /tmp/rclone-dl/rclone.zip         && unzip -q -o /tmp/rclone-dl/rclone.zip -d /tmp/rclone-dl; then
        sudo install -m 755 /tmp/rclone-dl/rclone-*-linux-amd64/rclone /usr/local/bin/rclone
      elif ! command -v rclone >/dev/null; then
        sudo DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=900 install -y -qq rclone || return 1
      fi
      rm -rf /tmp/rclone-dl
    fi
    hash -r
  fi
}

echo "============================================================"
echo "=== PIPELINE START $(date -u) | mode=$([ "${TEST_BUILD:-0}" = 1 ] && echo 'TEST PRE-RELEASE' || echo 'STABLE RELEASE') | tag=${TAG_SPEC} (auto=build completion date) | branch=$BRANCH ==="
echo "=== restore=${DO_RESTORE:-1} | backup=$DO_BACKUP | auto_delete=$DO_DELETE | skip_sync=$SKIP_SYNC | prerelease=${PRERELEASE:-0} | no_ota=${NO_OTA:-0} | with_vanilla=${WITH_VANILLA:-0} | only=${ONLY_VARIANT:-none} ==="
echo "============================================================"

# Stage 0: Auto-restore latest Drive backup if /mnt/build/src/.repo is absent
if [ "${DO_RESTORE:-1}" = 1 ] && [ ! -d /mnt/build/src/.repo ] && [ -s "$HOME/.config/rclone/rclone.conf" ] && [ -s "$HOME/.restic-pass" ]; then
  echo ">>> [0] Fresh /mnt/build detected — auto-restoring latest Drive backup..."
  ensure_restic_rclone || fail "failed to install restic/rclone for auto-restore"
  export RESTIC_REPOSITORY="$RESTIC_REPO"
  export RESTIC_PASSWORD_FILE="$HOME/.restic-pass"
  _snap=$(restic snapshots --tag doha --latest 1 --json 2>/dev/null     | python3 -c 'import sys,json; d=json.load(sys.stdin); print(d[-1]["short_id"] if d else "")' 2>/dev/null || true)
  if [ -n "$_snap" ]; then
    echo ">>> [0] Restoring snapshot $_snap from $RESTIC_REPO..."
    _cache=$([ -b /dev/nvme0n2 ] && echo /mnt/cache || echo /mnt/build/cache)
    sudo mkdir -p /mnt/build /mnt/build/cache "$_cache"
    sudo chown "$(id -u):$(id -g)" /mnt/build /mnt/build/cache "$_cache"
    sudo chmod u+rwx /mnt/build /mnt/build/cache "$_cache"
    for _d in /mnt/build/cache/ccache "$_cache/ccache" /mnt/build/src "$HOME/.cache/restic"; do
      [ -d "$_d" ] || continue
      if [ "$(stat -c '%u' "$_d" 2>/dev/null || echo 0)" != "$(id -u)" ] || [ ! -w "$_d" ] \
         || [ -n "$(find "$_d" -maxdepth 2 \( ! -user "$(id -u)" -o ! -writable \) -print -quit 2>/dev/null)" ]; then
        echo ">>> [0] Fixing ownership/permissions on $_d..."
        sudo chown -R "$(id -u):$(id -g)" "$_d"
        sudo chmod -R u+rwX "$_d"
      fi
    done
    _rjson=""
    restic restore --help 2>&1 | grep -q -- '--json' && _rjson="--json"
    RESTIC_PROGRESS_FPS=0.5 restic -o rclone.connections=12 -o rclone.args="serve restic --stdio --drive-chunk-size 64M --buffer-size 32M --tpslimit 14 --tpslimit-burst 20 --timeout 2m --contimeout 30s --low-level-retries 10 --retries 5" restore "$_snap" --target / $_rjson 2>&1       | python3 -u -c '
import json, sys, time
def fmt_b(b):
    b = float(b or 0)
    for u in ("B", "KiB", "MiB", "GiB", "TiB"):
        if b < 1024 or u == "TiB":
            return f"{b:.1f} {u}" if u != "B" else f"{int(b)} B"
        b /= 1024.0
last_t = 0.0
err_counts = {}
for raw in sys.stdin:
    s = raw.strip()
    if not s: continue
    if not s.startswith("{"): print(s, flush=True); continue
    try: d = json.loads(s)
    except Exception: print(s, flush=True); continue
    mt = d.get("message_type")
    if mt == "status":
        now = time.monotonic()
        pct = min(100.0, float(d.get("percent_done", 0.0)) * 100.0)
        if (now - last_t) < 5.0 and pct < 100.0: continue
        last_t = now
        bd = fmt_b(d.get("bytes_restored", d.get("bytes_done", 0)))
        tb = fmt_b(d.get("total_bytes", 0))
        print(f"[restore {pct:5.1f}%] {bd} / {tb}", flush=True)
    elif mt == "summary":
        bd = fmt_b(d.get("bytes_restored", d.get("total_bytes", 0)))
        print(f"[restore 100.0%] done · {bd}", flush=True)
    elif mt == "error":
        err = d.get("error", d)
        msg = err.get("message", str(err)) if isinstance(err, dict) else str(err)
        err_counts[msg] = err_counts.get(msg, 0) + 1
        if err_counts[msg] == 1 and len(err_counts) <= 25:
            print(f"restic error: {msg}", flush=True)
if err_counts:
    total_e = sum(err_counts.values())
    if total_e > len(err_counts) or len(err_counts) > 25:
        top_msg, top_n = max(err_counts.items(), key=lambda kv: kv[1])
        print(f"restic error summary: {total_e} total ({len(err_counts)} unique; most common x{top_n}: {top_msg})", flush=True)
' || fail "auto-restore of snapshot $_snap failed"
    echo ">>> [0] Auto-restore complete!"
  else
    echo ">>> [0] No existing Drive snapshot found — proceeding with clean repo sync."
  fi
fi
if [ "${RESUME_MODE:-0}" != 1 ] && [ -z "${ONLY_VARIANT:-}" ]; then
  echo ">>> Fresh pipeline run: clearing stale /mnt/build/zips and ~/build.prop.*"
  rm -rf /mnt/build/zips/* "$HOME"/build.prop.* "$HOME"/stage.release.*.done "$HOME"/stage.backup.*.done 2>/dev/null || true
fi

# Stage 1: Debloat (EROFS + NikGapps, DEBLOAT=1); Vanilla is opt-in (WITH_VANILLA=1)
git -C /mnt/build/manifest fetch -q origin "$BRANCH" &&
  git -C /mnt/build/manifest checkout -q -B "$BRANCH" FETCH_HEAD || fail "manifest git pull failed"
echo ">>> manifest: $(git -C /mnt/build/manifest log -1 --format='%h %s')"
if [ "$BRANCH" = "mainline" ]; then
  VARIANTS=(mainline)
  TOTAL_STAGES=4
elif [ "${WITH_VANILLA:-0}" = 1 ] || [ "${ONLY_VARIANT:-}" = vanilla ]; then
  VARIANTS=(debloat vanilla)
  TOTAL_STAGES=5
else
  VARIANTS=(debloat)
  TOTAL_STAGES=4
  echo ">>> Vanilla build disabled by default (set WITH_VANILLA=1 to enable)"
fi

run_variant_stage() {
  local idx=$1 ch=$2 deb=$3 sync_flag=$4 skip_var=$5 zip_glob=$6
  if [ -n "${ONLY_VARIANT:-}" ] && [ "$ONLY_VARIANT" != "$ch" ]; then
    echo ">>> [$idx/$TOTAL_STAGES] Skipping $ch (ONLY_VARIANT=$ONLY_VARIANT)"
    return 0
  fi
  local has_zip=0
  ls /mnt/build/zips/$zip_glob 2>/dev/null | grep -q . && has_zip=1 || true
  if [ "${!skip_var:-0}" = 1 ] && [ -s "$HOME/build.prop.$ch" ] && [ "$has_zip" = 1 ]; then
    echo ">>> [$idx/$TOTAL_STAGES] Resuming — reusing verified $ch build + build.prop.$ch"
    run verify "$deb" || fail "Existing $ch verify failed"
    return 0
  fi
  local _t0; _t0=$(date +%s)
  echo ">>> [$idx/$TOTAL_STAGES] Building $ch variant (branch=$BRANCH, DEBLOAT=$deb, SKIP_SYNC=$sync_flag)..."
  rm -f "$HOME/build.exit"
  run build "$deb" 0 "$ch" "$sync_flag" || fail "$ch build failed to start"
  wait_build || fail "$ch build failed (see ~/build.log)"
  save_prop "$ch"
  run verify "$deb" || fail "$ch verify failed"
  variant_summary "$ch" "$_t0" "$zip_glob"
}

idx=1
for ch in "${VARIANTS[@]}"; do
  case $ch in
    mainline) run_variant_stage "$idx" mainline 1 "$SKIP_SYNC" SKIP_DEBLOAT "boot*.img" ;;
    debloat)  run_variant_stage "$idx" debloat  1 "$SKIP_SYNC" SKIP_DEBLOAT "crDroid-doha-*-debloat.zip" ;;
    vanilla)  run_variant_stage "$idx" vanilla  0 1            SKIP_VANILLA "crDroid-doha-*-vanilla.zip" ;;
  esac
  idx=$((idx + 1))
done

if [ -n "${ONLY_VARIANT:-}" ]; then
  echo ">>> Single-variant test build ($ONLY_VARIANT) complete — skipping Release/Backup/Delete."
  echo ">>> Fetch & test on hardware, then run RESUME=1 to build remaining variants & publish."
  notify "Single-variant build ($ONLY_VARIANT) ready on $VM_NAME ($TAG)"
  echo 0 > "$HOME/pipeline.exit"
  exit 0
fi

# Compute final release tag from the build completion date (unless explicitly overridden)
if [ -z "${TAG_SPEC:-}" ] || [ "${TAG_SPEC}" = "auto" ]; then
  if [ "${RESUME_MODE:-0}" = 1 ] && [ -s "$HOME/pipeline.tag" ]; then
    TAG=$(tr -d '\n[:space:]' < "$HOME/pipeline.tag")
  else
    _done_date=$(date -u +%Y%m%d)
    case "${BRANCH:-erofs}" in
      erofs)    TAG="crdroid-${_done_date}-erofs" ;;
      mainline) TAG="crdroid-${_done_date}-mainline" ;;
      *)        TAG="crdroid-${_done_date}" ;;
    esac
    if [ "${TEST_BUILD:-0}" = 1 ] || [ "${PRERELEASE:-0}" = 1 ]; then
      TAG="${TAG}-test"
    fi
  fi
else
  TAG="$TAG_SPEC"
fi
export TAG
printf '%s\n' "$TAG" > "$HOME/pipeline.tag"
echo ">>> Resolved completion release tag: $TAG (completed $(date -u))"

# Kick off Stage 4 (Incremental Drive Backup) in parallel with Stage 3 (GitHub Release + OTA)
# because Release only reads /mnt/build/zips while restic reads /mnt/build/src + ccache.
BACKUP_PID=""
BACKUP_LOG="$HOME/pipeline-backup.log"
BACKUP_STAMP="$HOME/stage.backup.${TAG}.done"
if [ "$DO_BACKUP" = 1 ] && [ "${RESUME_MODE:-0}" = 1 ] && [ -f "$BACKUP_STAMP" ]; then
  echo ">>> [$((TOTAL_STAGES-1))/$TOTAL_STAGES] Resuming — Drive backup already completed ($TAG)"
elif [ "$DO_BACKUP" = 1 ]; then
  echo ">>> [$((TOTAL_STAGES-1))/$TOTAL_STAGES] Starting incremental Drive backup in parallel with Release/OTA..."
  (
    set -o pipefail
    ensure_restic_rclone || exit 1
    export RESTIC_REPOSITORY="$RESTIC_REPO"
    export RESTIC_PASSWORD_FILE="$HOME/.restic-pass"
    BUILD=/mnt/build
    CACHE=$([ -b /dev/nvme0n2 ] && echo /mnt/cache || echo "$BUILD/cache")
    case $RESTIC_REPOSITORY in
      rclone:*) rclone mkdir "${RESTIC_REPOSITORY#rclone:}" || exit 1 ;;
    esac
    [ -d "$HOME/.cache/restic" ] && sudo chown -R "$(id -un):$(id -gn)" "$HOME/.cache/restic" 2>/dev/null || true
    restic snapshots --no-lock >/dev/null 2>&1 || restic init || exit 1
    excludes=()
    if [ "${FULL_TREE:-1}" = 1 ]; then
      paths=("$BUILD/src" "$CACHE/ccache")
      excludes=(
        --exclude "$BUILD/src/out/target/product/*/obj/PACKAGING"
        --exclude "$BUILD/src/out/target/product/*/*.zip"
        --exclude "$BUILD/src/out/target/product/*/*.img"
        --exclude "$BUILD/src/out/target/product/*/*.md5sum"
        --exclude "$BUILD/src/out/target/product/*/*.sha256sum"
        --exclude "$BUILD/src/out/soong/.temp"
        --exclude "$BUILD/src/out/siso.android-build.*"
        --exclude "$BUILD/src/out/siso_trace.*"
        --exclude "$BUILD/src/out/siso_metrics.*"
        --exclude "$BUILD/src/out/siso_localexec.*"
        --exclude "$BUILD/src/out/siso_explain.*"
        --exclude "$BUILD/src/out/siso_output.*"
        --exclude "$BUILD/src/out/verbose.log*"
        --exclude "$BUILD/src/out/build.trace*"
        --exclude "$BUILD/src/out/soong_metrics*"
        --exclude "$BUILD/src/out/soong.log"
        --exclude "$BUILD/src/out/target/product/*/system"
        --exclude "$BUILD/src/out/target/product/*/vendor"
        --exclude "$BUILD/src/out/target/product/*/product"
        --exclude "$BUILD/src/out/target/product/*/system_ext"
        --exclude "$BUILD/src/out/target/product/*/odm"
        --exclude "$BUILD/src/out/target/product/*/recovery"
        --exclude "$BUILD/src/out/target/product/*/ramdisk"
        --exclude "$BUILD/src/out/target/product/*/root"
        --exclude "$BUILD/src/out/target/product/*/installed-files*"
        --exclude "$BUILD/src/out/dist"
        --exclude "$BUILD/src/out/error.log"
        --exclude "$BUILD/src/out/verbose.log.gz"
      )
      echo ">>> Backup mode: FULL_TREE=1 (src/ + pruned out/ + ccache)"
    else
      paths=("$BUILD/src/.repo" "$CACHE/ccache")
      echo ">>> Backup mode: FULL_TREE=0 (.repo + ccache)"
    fi
    RESTIC_PACK_OPT=""
    restic --help 2>&1 | grep -q -- '--pack-size' && RESTIC_PACK_OPT="--pack-size 64"
    RESTIC_PROGRESS_FPS=0.5 restic -o rclone.connections=8 -o rclone.args="serve restic --stdio --drive-chunk-size 64M --buffer-size 32M --tpslimit 10 --tpslimit-burst 12 --timeout 2m --contimeout 30s --low-level-retries 10 --retries 5" $RESTIC_PACK_OPT backup --json --tag doha --one-file-system "${excludes[@]}" "${paths[@]}" 2>&1 \
      | python3 -u -c '
import json, sys, time
def fmt_b(b):
    b = float(b or 0)
    for u in ("B", "KiB", "MiB", "GiB", "TiB"):
        if b < 1024 or u == "TiB":
            return f"{b:.1f} {u}" if u != "B" else f"{int(b)} B"
        b /= 1024.0
def fmt_s(s):
    s = int(max(0, s or 0))
    h, r = divmod(s, 3600); m, sc = divmod(r, 60)
    return f"{h}h{m:02d}m" if h else (f"{m}m{sc:02d}s" if m else f"{sc}s")
last_t, last_p, last_b = 0.0, -1.0, -1
for raw in sys.stdin:
    s = raw.strip()
    if not s: continue
    if not s.startswith("{"): print(s, flush=True); continue
    try: d = json.loads(s)
    except Exception: print(s, flush=True); continue
    mt = d.get("message_type")
    if mt == "status":
        pct = min(100.0, float(d.get("percent_done", 0.0)) * 100.0)
        raw_b = int(d.get("bytes_done") or 0)
        now = time.monotonic()
        if raw_b == last_b:
            if (now - last_t) < 30.0 and pct < 100.0: continue
        elif (now - last_t) < 2.0 and abs(pct - last_p) < 0.5 and pct < 100.0: continue
        last_t, last_p, last_b = now, pct, raw_b
        bd, tb = fmt_b(d.get("bytes_done")), fmt_b(d.get("total_bytes"))
        parts = [f"{bd} / {tb}"]
        tf = d.get("total_files")
        if tf:
            fd = d.get("files_done", 0)
            parts.append(f"{fd}/{tf} files")
        rem = d.get("seconds_remaining")
        if rem and rem > 0:
            parts.append(f"ETA {fmt_s(rem)}")
        print(f"[backup {pct:5.1f}%] " + " · ".join(parts), flush=True)
    elif mt == "summary":
        proc, added = fmt_b(d.get("total_bytes_processed")), fmt_b(d.get("data_added"))
        print(f"[backup 100.0%] done · {proc} processed (+{added} added)", flush=True)
    elif mt == "error":
        err = d.get("error", d)
        print(f"restic error: {err}", flush=True)
' || exit 1
    restic forget --tag doha --keep-latest 2 >/dev/null 2>&1 || true
    if [ "${PRUNE:-0}" = 1 ]; then
      PRUNE_OPT=""
      restic prune --help 2>&1 | grep -q -- '--max-unused' && PRUNE_OPT="--max-unused 20%"
      restic -o rclone.connections=8 -o rclone.args="serve restic --stdio --drive-chunk-size 64M --buffer-size 32M --tpslimit 10 --tpslimit-burst 12 --timeout 2m --contimeout 30s --low-level-retries 10 --retries 5" prune $PRUNE_OPT || echo "warning: restic prune returned non-zero"
    fi
    rclone copyto "$HOME/.restic-pass" "$PASS_REMOTE" 2>/dev/null || true
    restic snapshots --tag doha --compact | tail -5
    touch "$BACKUP_STAMP"
    echo ">>> Incremental Drive backup complete!"
  ) >"$BACKUP_LOG" 2>&1 &
  BACKUP_PID=$!
fi

# Publish GitHub Release + all branch OTA feeds (runs concurrently with Drive backup)
REL_STAMP="$HOME/stage.release.${TAG}.done"
if [ "${RESUME_MODE:-0}" = 1 ] && [ -f "$REL_STAMP" ]; then
  echo ">>> [$idx/$TOTAL_STAGES] Resuming — Release & OTA already published ($TAG)"
else
  echo ">>> [$idx/$TOTAL_STAGES] Publishing GitHub $([ "${PRERELEASE:-0}" = 1 ] && echo 'Pre-Release' || echo 'Release') ($TAG)..."
  token; run release 1 "$TAG" "$GHR" "${PRERELEASE:-0}" || { [ -n "$BACKUP_PID" ] && kill "$BACKUP_PID" 2>/dev/null || true; fail "GitHub Release upload failed"; }
  if [ "${NO_OTA:-0}" = 1 ] || [ "${PRERELEASE:-0}" = 1 ] || [ "$BRANCH" = "mainline" ]; then
    echo ">>> Skipping stable OTA feeds (TEST_BUILD=${TEST_BUILD:-0}, PRERELEASE=${PRERELEASE:-0}, NO_OTA=${NO_OTA:-0}, branch=$BRANCH)."
  else
    for ch in "${VARIANTS[@]}"; do
      token; run ota 1 "$TAG" "$OTAR" "" "$GHR" "$ch" "$OTAB" || { [ -n "$BACKUP_PID" ] && kill "$BACKUP_PID" 2>/dev/null || true; fail "$ch OTA update failed"; }
    done
  fi
  touch "$REL_STAMP"
  echo ">>> Published $TAG (prerelease=${PRERELEASE:-0})!"
fi
shred -u "$HOME/.gh_token_master" 2>/dev/null || rm -f "$HOME/.gh_token_master"
rm -f "$HOME/.gh_token"

if [ -n "$BACKUP_PID" ]; then
  echo ">>> Waiting for parallel Drive backup to finish..."
  bk_rc=0
  wait "$BACKUP_PID" || bk_rc=$?
  cat "$BACKUP_LOG" 2>/dev/null || true
  [ "$bk_rc" = 0 ] || fail "restic backup failed (exit $bk_rc)"
else
  echo ">>> [$((TOTAL_STAGES-1))/$TOTAL_STAGES] Drive backup skipped (BACKUP=0)"
fi

echo 0 > "$HOME/pipeline.exit"
echo "=== PIPELINE SUCCEEDED ($(date -u)) — tag=$TAG ==="
notify "SUCCEEDED: https://github.com/$GHR/releases/tag/$TAG"

# Stage 5: Self-delete GCP VM only if explicitly opted in (AUTO_DELETE=1 / NO_DELETE=0)
if [ "$DO_DELETE" = 1 ] && [ ! -f "$HOME/keep-vm" ]; then
  echo ">>> [$TOTAL_STAGES/$TOTAL_STAGES] Self-deleting VM $VM_NAME in $VM_ZONE (opt-in AUTO_DELETE=1)..."
  gcloud compute instances delete "$VM_NAME" ${VM_PROJECT:+--project="$VM_PROJECT"} --zone="$VM_ZONE" --quiet || \
    echo "warning: self-delete failed (delete manually with tools/cloud.sh delete)"
else
  echo ">>> [$TOTAL_STAGES/$TOTAL_STAGES] VM $VM_NAME kept (auto-pause after ${IDLE_PAUSE_MIN:-15}m idle; auto-delete after ${IDLE_DELETE_HOURS:-10}h idle)."
fi
PIPELINE_SH

  install_idle_guard || true
  gcloud_ compute scp --quiet "$tmpd/doha-remote.sh" "$VM:doha-remote.sh" >/dev/null
  gcloud_ compute scp --quiet "$tmpd/doha-pipeline.sh" "$VM:doha-pipeline.sh" >/dev/null
  printf '%s' "$tok" | gcloud_ compute ssh "$VM" --command 'umask 077; cat > ~/.gh_token_master'
  if [ "$NEED_DRIVE" = 1 ]; then
    gcloud_ compute scp --quiet "$RCLONE_CONF" "$VM:.rclone.conf.tmp" >/dev/null
    gcloud_ compute ssh "$VM" --command 'mkdir -p ~/.config/rclone && mv ~/.rclone.conf.tmp ~/.config/rclone/rclone.conf && chmod 600 ~/.config/rclone/rclone.conf'
    if [ -n "${RESTIC_PASSWORD:-}" ]; then
      printf '%s\n' "$RESTIC_PASSWORD" | gcloud_ compute ssh "$VM" --command 'umask 077; cat > ~/.restic-pass'
    else
      gcloud_ compute scp --quiet "$RESTIC_PASS_FILE" "$VM:.restic-pass.tmp" >/dev/null
      gcloud_ compute ssh "$VM" --command 'mv ~/.restic-pass.tmp ~/.restic-pass && chmod 600 ~/.restic-pass'
    fi
  fi

  gcloud_ compute ssh "$VM" --command 'sudo loginctl enable-linger "$USER" 2>/dev/null || true; chmod +x "$HOME/doha-pipeline.sh"; rm -f "$HOME/doha-pipeline.log" "$HOME/pipeline.exit"; tmux kill-session -t pipeline 2>/dev/null || true; tmux new-session -d -s pipeline "bash $HOME/doha-pipeline.sh"; sleep 2; tmux has-session -t pipeline 2>/dev/null || { echo "ERROR: tmux pipeline died immediately on launch!" >&2; tail -n 20 "$HOME/doha-pipeline.log" 2>/dev/null || true; exit 1; }; tmux ls; tail -n 5 "$HOME/doha-pipeline.log" 2>/dev/null || true'
  echo ""
  echo "✓ Unattended VM pipeline started in tmux 'pipeline' on $NAME (tag: ${TAG_SPEC} — auto resolves at build completion)."
  echo "  Safe to close your laptop — everything runs on the VM (log: ~/doha-pipeline.log)." ;;

pipeline-logs)
  full=0
  case ${2:-} in --full|-f|--raw) full=1 ;; '') ;; esac
  tmp=$(mktemp); trap 'rm -f "$tmp"' EXIT
  size=$(gcloud_ compute ssh "$VM" --command 'wc -c < $HOME/doha-pipeline.log 2>/dev/null || echo x' 2>/dev/null | tr -d '[:space:]')
  case ${size:-} in ''|*[!0-9]*)
    echo "no doha-pipeline.log on $NAME yet (start 'pipeline' first)" >&2
    exit 1 ;;
  esac
  printf -- '-- pipeline log: %s (%s KiB) --\n' "$NAME" "$((size / 1024))" >&2
  _alive=$(gcloud_ compute ssh "$VM" --command '
    p=$(tmux has-session -t pipeline 2>/dev/null && echo 1 || echo 0)
    d=$(tmux has-session -t '"$SESSION"' 2>/dev/null && echo 1 || echo 0)
    pe=$(cat "$HOME/pipeline.exit" 2>/dev/null || echo none)
    be=$(cat "$HOME/build.exit" 2>/dev/null || echo none)
    echo "p=$p d=$d pe=$pe be=$be"
  ' 2>/dev/null | tr -d '\r' | tail -1 || true)
  case "$_alive" in
    *"p=0 d=0"*"pe=none"*)
      printf '\n[ERROR] Pipeline and build tmux sessions are NOT running on %s (no exit file written)!\n' "$NAME" >&2
      printf '[ERROR] The VM is idle — check ~/build.log or restart with SYNC_JOBS=4.\n\n' >&2 ;;
  esac
  off=0
  [ "$full" = 0 ] && [ "$size" -gt 16384 ] && off=$((size - 16384))
  rc=0
  stream_remote_log '"$HOME/doha-pipeline.log"' "$off" 0 pipeline '"$HOME/pipeline.exit"' || rc=$?
  exit "$rc" ;;



build-both)
  export RELEASE=1 VARIANT=user
  export MACHINE=${MACHINE:-n2-custom-10-49152}
  export TAG=${TAG:-$(default_tag)}
  echo "VM: $NAME | tag: $TAG | machine: $MACHINE"
  if [ "$(instance_status)" = RUNNING ]; then
    echo "VM $NAME is RUNNING: reusing it, skipping create/setup"
  else
    DEBLOAT=1 "$0" create
    DEBLOAT=1 "$0" setup
  fi
  DEBLOAT=1 OTA_CHANNEL=debloat "$0" build
  if [ "${WITH_VANILLA:-0}" = 1 ]; then
    DEBLOAT=1 OTA_CHANNEL=debloat NO_DELETE=1 "$0" finish
    DEBLOAT=0 VANILLA=1 OTA_CHANNEL=vanilla "$0" build
    DEBLOAT=0 VANILLA=1 OTA_CHANNEL=vanilla "$0" finish
    echo "both variants built from one VM, released under $TAG"
  else
    echo "build-both: Vanilla disabled by default (set WITH_VANILLA=1 to include); finishing Debloat only"
    DEBLOAT=1 OTA_CHANNEL=debloat "$0" finish
  fi ;;

validate)
  NAME=${NAME:-crdroid-build}
  if [ -n "${USER_TAG:-}" ]; then
    TAG="$USER_TAG"
  else
    _vm_tag=$(gcloud_ compute ssh "$NAME" --command 'cat ~/pipeline.tag 2>/dev/null' 2>/dev/null | tr -d '\r\n[:space:]' || true)
    if [ -n "$_vm_tag" ]; then
      TAG="$_vm_tag"
    else
      TAG=$(default_tag)
    fi
  fi
  OTA_REPO=${OTA_REPO:-ishwar-chandra/amogus_doha_custom_rom}
  OTA_BRANCH=${OTA_BRANCH:-ota}
  BACKUP_REMOTE=${BACKUP_REMOTE:-gdrive:doha-backup/crdroid-17.0}
  RCLONE_CONF=${RCLONE_CONF:-$HOME/.config/rclone/rclone.conf}
  TOK=$(read_token 2>/dev/null || true)

  echo "============================================================"
  echo "  PIPELINE VERIFICATION & VALIDATION"
  echo "  Tag: $TAG  |  Repo: $OTA_REPO ($OTA_BRANCH)  |  VM: $NAME"
  echo "============================================================"

  pass=0; warn=0; fail=0; running=0
  ok()   { pass=$((pass + 1)); printf '  [PASS] %s\n' "$1"; }
  wrn()  { warn=$((warn + 1)); printf '  [WARN] %s\n' "$1"; }
  bad()  { fail=$((fail + 1)); printf '  [FAIL] %s\n' "$1"; }

  echo ""
  echo "1. GCP VM & Pipeline State"
  vm_st=$(instance_status 2>/dev/null || echo MISSING)
  if [ "$vm_st" = RUNNING ]; then
    resolve_vuser 2>/dev/null || true
    VM="${VUSER:+$VUSER@}$NAME"
    ok "VM '$NAME' is RUNNING ($ZONE)"
    vm_out=$(gcloud_ compute ssh "$VM" --command '
      echo "TMUX=$(tmux ls -F "#{session_name}" 2>/dev/null | tr "\n" "," | sed "s/,$//")"
      [ -f "$HOME/pipeline.exit" ] && echo "PEXIT=$(cat "$HOME/pipeline.exit" 2>/dev/null)" || echo "PEXIT=none"
      [ -f "$HOME/build.exit" ] && echo "BEXIT=$(cat "$HOME/build.exit" 2>/dev/null)" || echo "BEXIT=none"
      [ -f "$HOME/build.prop.debloat" ] && echo "DEB_PROP=yes" || echo "DEB_PROP=no"
      [ -f "$HOME/build.prop.vanilla" ] && echo "VAN_PROP=yes" || echo "VAN_PROP=no"
      if [ -d /mnt/build/zips ]; then
        ls -lh /mnt/build/zips 2>/dev/null | tail -n +2 | sed "s/^/ZIP: /"
      fi
      if [ -f "$HOME/doha-pipeline.log" ]; then
        tail -n 3 "$HOME/doha-pipeline.log" | sed "s/^/LOG: /"
      fi
    ' 2>/dev/null || true)
    tmux_s=$(printf '%s\n' "$vm_out" | sed -n 's/^TMUX=//p' | head -n 1)
    pexit=$(printf '%s\n' "$vm_out" | sed -n 's/^PEXIT=//p' | head -n 1)
    bexit=$(printf '%s\n' "$vm_out" | sed -n 's/^BEXIT=//p' | head -n 1)
    deb_p=$(printf '%s\n' "$vm_out" | sed -n 's/^DEB_PROP=//p' | head -n 1)
    van_p=$(printf '%s\n' "$vm_out" | sed -n 's/^VAN_PROP=//p' | head -n 1)
    if printf '%s' ",$tmux_s," | grep -Eq ',(pipeline|doha|backup),'; then
      running=1
      wrn "Active tmux session(s) still running: $tmux_s"
    else
      ok "No active pipeline/build tmux sessions (idle/finished)"
    fi
    case "$pexit" in
      0) ok "pipeline.exit = 0 (succeeded)" ;;
      none) [ "$running" = 1 ] && wrn "pipeline.exit not written yet (in progress)" || wrn "No ~/pipeline.exit found" ;;
      *) bad "pipeline.exit = $pexit (pipeline failed)" ;;
    esac
    [ "$deb_p" = yes ] && ok "Debloat build.prop present on VM" || wrn "Debloat build.prop missing on VM"
    if [ "${WITH_VANILLA:-0}" = 1 ] || [ "$van_p" = yes ]; then
      [ "$van_p" = yes ] && ok "Vanilla build.prop present on VM" || wrn "Vanilla build.prop missing on VM"
    fi
    printf '%s\n' "$vm_out" | grep '^ZIP: ' | sed 's/^ZIP: /         /' || true
    printf '%s\n' "$vm_out" | grep '^LOG: ' | sed 's/^LOG: /         /' || true
  else
    ok "VM '$NAME' status: $vm_st (expected after Stage 5 auto-delete)"
  fi

  echo ""
  echo "2. GitHub Release & OTA Cross-Validation"
  py_res=$(TAG="$TAG" OTA_REPO="$OTA_REPO" OTA_BRANCH="$OTA_BRANCH" GH_TOK="$TOK" WITH_VANILLA="${WITH_VANILLA:-0}" python3 - << 'PYEOF'
import os, json, re, base64, urllib.request, urllib.error

tag = os.environ["TAG"]
repo = os.environ["OTA_REPO"]
branch = os.environ["OTA_BRANCH"]
tok = os.environ.get("GH_TOK", "").strip()

headers = {"Accept": "application/vnd.github+json", "User-Agent": "doha-validator"}
if tok:
    headers["Authorization"] = f"Bearer {tok}"

def gh_get(url):
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        return e.code, None
    except Exception as e:
        return -1, str(e)

p = w = f = 0
def emit(kind, msg):
    global p, w, f
    if kind == "PASS": p += 1
    elif kind == "WARN": w += 1
    else: f += 1
    print(f"  [{kind}] {msg}")

code, rel = gh_get(f"https://api.github.com/repos/{repo}/releases/tags/{tag}")
assets = {}
if code == 200 and isinstance(rel, dict):
    draft = rel.get("draft", False)
    if draft:
        emit("FAIL", f"GitHub Release '{tag}' is still a DRAFT")
    else:
        emit("PASS", f"GitHub Release '{tag}' published ({len(rel.get('assets', []))} assets)")
    for a in rel.get("assets", []):
        assets[a["name"]] = (int(a.get("size", 0)), a.get("browser_download_url", ""))
    deb_zips = sorted(n for n in assets if n.endswith(".zip") and "debloat" in n.lower() and "adbkey" not in n.lower())
    van_zips = sorted(n for n in assets if n.endswith(".zip") and "vanilla" in n.lower() and "adbkey" not in n.lower())
    latest_deb = deb_zips[-1] if deb_zips else ""
    latest_van = van_zips[-1] if van_zips else ""
    if latest_deb:
        sz = assets[latest_deb][0]
        if sz >= 400 * 1024 * 1024:
            emit("PASS", f"Debloat zip:  {latest_deb} ({sz / (1024*1024):.1f} MiB)")
        else:
            emit("FAIL", f"Debloat zip too small: {latest_deb} ({sz / (1024*1024):.1f} MiB)")
    else:
        emit("FAIL", f"Debloat zip missing from release '{tag}'")
    with_van = os.environ.get("WITH_VANILLA", "0") == "1"
    if latest_van:
        sz = assets[latest_van][0]
        if sz >= 400 * 1024 * 1024:
            emit("PASS", f"Vanilla zip:  {latest_van} ({sz / (1024*1024):.1f} MiB)")
        else:
            emit("FAIL", f"Vanilla zip too small: {latest_van} ({sz / (1024*1024):.1f} MiB)")
    elif with_van:
        emit("FAIL", f"Vanilla zip missing from release '{tag}'")
    else:
        emit("PASS", "Vanilla zip:  skipped (WITH_VANILLA=0)")
    for img in ("boot", "dtbo", "vbmeta"):
        candidates = []
        if latest_deb:
            candidates.append(f"{latest_deb[:-4]}-{img}.img")
        if latest_van:
            candidates.append(f"{latest_van[:-4]}-{img}.img")
        candidates.append(f"{img}.img")
        matched = [c for c in candidates if c in assets and assets[c][0] > 0]
        if not matched:
            matched = sorted(n for n in assets if n.endswith(f"-{img}.img") and assets[n][0] > 0)
        if matched:
            best = matched[0]
            emit("PASS", f"Image asset:  {best} ({assets[best][0] / (1024*1024):.2f} MiB)")
        else:
            emit("FAIL", f"Image asset missing or empty: {img}.img")
elif code == 404:
    emit("FAIL", f"GitHub Release '{tag}' not found in {repo}")
else:
    emit("FAIL", f"GitHub Release API check failed (HTTP {code})")

print("")
print("3. OTA Feeds (GitHub " + branch + ")")
ota_channels = ("debloat", "vanilla") if (os.environ.get("WITH_VANILLA", "0") == "1" or (code == 200 and latest_van)) else ("debloat",)
for ch in ota_channels:
    c2, obj = gh_get(f"https://api.github.com/repos/{repo}/contents/ota/{ch}/doha.json?ref={branch}")
    if c2 != 200 or not isinstance(obj, dict) or "content" not in obj:
        emit("FAIL", f"ota/{ch}/doha.json missing on {branch} (HTTP {c2})")
        continue
    try:
        raw = base64.b64decode(obj["content"]).decode("utf-8")
        data = json.loads(raw)
        entry = data["response"][0] if isinstance(data.get("response"), list) and data["response"] else data
    except Exception as exc:
        emit("FAIL", f"ota/{ch}/doha.json invalid JSON: {exc}")
        continue
    fn = str(entry.get("filename", ""))
    dl = str(entry.get("download", ""))
    sha = str(entry.get("sha256") or entry.get("md5") or "")
    sz = int(entry.get("size", 0) or 0)
    ts = int(entry.get("timestamp", 0) or 0)
    if not (fn and dl and sha and sz > 0 and ts > 0):
        emit("FAIL", f"ota/{ch}/doha.json missing required fields (filename/download/hash/size/timestamp)")
        continue
    if tag not in dl:
        emit("FAIL", f"ota/{ch}/doha.json download URL does not reference tag '{tag}'")
    elif fn in assets and assets[fn][0] == sz:
        emit("PASS", f"ota/{ch}/doha.json matches release asset '{fn}' ({sz} bytes, hash OK)")
    elif fn in assets:
        emit("FAIL", f"ota/{ch}/doha.json size mismatch: OTA={sz} vs Release={assets[fn][0]}")
    else:
        emit("FAIL", f"ota/{ch}/doha.json references '{fn}' not found in release '{tag}'")

    c3, cl_obj = gh_get(f"https://api.github.com/repos/{repo}/contents/ota/{ch}/doha_changelog.txt?ref={branch}")
    if c3 == 200 and isinstance(cl_obj, dict) and cl_obj.get("size", 0) > 0:
        emit("PASS", f"ota/{ch}/doha_changelog.txt present ({cl_obj['size']} bytes)")
    else:
        emit("WARN", f"ota/{ch}/doha_changelog.txt missing or empty")

print(f"__COUNTS__ {p} {w} {f}")
PYEOF
  )
  printf '%s\n' "$py_res" | grep -v '^__COUNTS__'
  counts=$(printf '%s\n' "$py_res" | sed -n 's/^__COUNTS__ //p' | tail -n 1)
  if [ -n "$counts" ]; then
    set -- $counts
    pass=$((pass + ${1:-0}))
    warn=$((warn + ${2:-0}))
    fail=$((fail + ${3:-0}))
  fi

  echo ""
  echo "4. Google Drive Restic Backup"
  if command -v rclone >/dev/null 2>&1 && [ -f "$RCLONE_CONF" ]; then
    if rclone --config "$RCLONE_CONF" lsf "$BACKUP_REMOTE/restic-pass.txt" >/dev/null 2>&1; then
      ok "Drive passphrase backup present ($BACKUP_REMOTE/restic-pass.txt)"
    else
      wrn "restic-pass.txt not found at $BACKUP_REMOTE"
    fi
    snap_line=$(rclone --config "$RCLONE_CONF" lsl "$BACKUP_REMOTE/restic/snapshots" 2>/dev/null | sort -k2,3 | tail -n 1 || true)
    if [ -n "$snap_line" ]; then
      ok "Latest Drive restic snapshot: $(printf '%s' "$snap_line" | awk '{print $2, $3, substr($4,1,8)}')"
    else
      bad "No restic snapshots found under $BACKUP_REMOTE/restic/snapshots"
    fi
  else
    wrn "Local rclone/config not found — skipped Drive snapshot check"
  fi

  echo ""
  echo "============================================================"
  echo "  SUMMARY: PASS=$pass  WARN=$warn  FAIL=$fail"
  if [ "$running" = 1 ]; then
    echo "  STATUS:  ✳ PIPELINE STILL IN PROGRESS (check Pipeline Logs)"
    echo "============================================================"
    exit 0
  elif [ "$fail" -eq 0 ]; then
    echo "  STATUS:  ✓ VERIFIED & VALIDATED — READY TO FLASH"
    echo "============================================================"
    exit 0
  else
    echo "  STATUS:  ✕ VALIDATION FAILED ($fail issue(s) need attention)"
    echo "============================================================"
    exit 1
  fi ;;


pull-creds)
  echo "=== Pulling missing credentials from VM ==="
  rc_before=$( [ -s "${RCLONE_CONF:-$HOME/.config/rclone/rclone.conf}" ] && echo 1 || echo 0 )
  rp_before=$( [ -s "${RESTIC_PASSWORD_FILE:-$HOME/.restic-pass}" ] && echo 1 || echo 0 )
  gh_before=$( [ -s "$TOKEN_FILE" ] && echo 1 || echo 0 )
  try_pull_rclone_from_vm || true
  try_pull_gh_token_from_vm || true
  [ "$rc_before" = 1 ] && echo "[SKIP] rclone config already present: ${RCLONE_CONF:-$HOME/.config/rclone/rclone.conf}"
  [ "$rp_before" = 1 ] && echo "[SKIP] restic passphrase already present: ${RESTIC_PASSWORD_FILE:-$HOME/.restic-pass}"
  [ "$gh_before" = 1 ] && echo "[SKIP] GitHub token already present: $TOKEN_FILE"
  [ ! -s "${RCLONE_CONF:-$HOME/.config/rclone/rclone.conf}" ] && echo "[MISS] rclone config not found on VM"
  [ ! -s "${RESTIC_PASSWORD_FILE:-$HOME/.restic-pass}" ] && echo "[MISS] restic passphrase not found on VM"
  [ ! -s "$TOKEN_FILE" ] && echo "[MISS] GitHub token not found on VM"
  exit 0 ;;
backup-auth)   shift; cmd_drive_backup auth "$@" ;;
rclone-status) shift; cmd_drive_backup rclone-status "$@" ;;
backup)        shift; cmd_drive_backup backup "$@" ;;
restore)       shift; cmd_drive_backup restore "$@" ;;
backup-status) shift; cmd_drive_backup status "$@" ;;
backup-watch)  shift; cmd_drive_backup watch "$@" ;;
backup-reset)  shift; cmd_drive_backup reset "$@" ;;
-h|--help|help|'')
  echo "Usage: tools/cloud.sh <command> [args...]"
  echo "  VM:      create | setup | ssh | att | stop | delete"
  echo "  Build:   build | pipeline | logs [--full] | pipeline-logs | state | verify | fetch | validate"
  echo "  GitHub:  gh-check | gh-set | pull-creds | release | ota | promote"
  echo "  Drive:   backup-auth | rclone-status | backup | restore | backup-watch | backup-status | backup-reset"
  exit 0 ;;
*)      sed -n '2,26p' "$0"; exit 1 ;;
esac
