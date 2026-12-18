#!/usr/bin/env bash
# Keep the expensive part of the GCP build tree (the repo metadata and the
# ccache) in personal Google Drive, so a fresh VM does not start from a
# 9-hour cold build. Separate from tools/gcp-build.sh: nothing in the
# build/release chain depends on Drive.
#
#   tools/drive-backup.sh auth              # write the remote from your OAuth client
#   tools/drive-backup.sh backup            # .repo + ccache -> Drive (restic)
#   BACKUP_WAIT=1 tools/drive-backup.sh backup   # wait for an active build first
#   FULL_TREE=1  tools/drive-backup.sh backup    # also snapshot the worktrees
#   tools/drive-backup.sh restore           # latest Drive snapshot -> a fresh VM
#   tools/drive-backup.sh status            # snapshots on Drive / is a job running
#   tools/drive-backup.sh reset             # purge old restic repo, generate & upload new pass
#
# The work runs inside tmux on the VM, so a dropped laptop connection cannot
# interrupt it. restic on top of rclone chunks and deduplicates, so a later
# backup uploads only what changed and Drive holds one history, not one blob
# per run.
#
# Why the worktree is not in the snapshot by default: src/ is millions of small
# files that `repo sync` re-creates from the network in 10-25 minutes, while
# src/.repo (33G) is the part that costs a full re-download. ccache (12G) is
# what makes the build incremental. Together ~45G raw. FULL_TREE=1 adds the
# worktrees, which only saves the sync when the network is the bottleneck.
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
#   FULL_TREE=1      snapshot all of src/, not only src/.repo
#   NAME/PROJECT/ZONE  VM to use (default: crdroid-build / customrom-514215 / asia-south1-a)
#
# Restoring needs the VM created and set up first:
#   tools/gcp-build.sh create && tools/gcp-build.sh setup
#   tools/drive-backup.sh restore
set -euo pipefail

PROJECT=${PROJECT:-customrom-514215}
ZONE=${ZONE:-asia-south1-a}
NAME=${NAME:-crdroid-build}
SESSION=doha
RCLONE_CONF=${RCLONE_CONF:-$HOME/.config/rclone/rclone.conf}
BACKUP_REMOTE=${BACKUP_REMOTE:-gdrive:doha-backup/crdroid-17.0}
RESTIC_REPO=${RESTIC_REPOSITORY:-rclone:$BACKUP_REMOTE/restic}
RESTIC_PASS_FILE=${RESTIC_PASSWORD_FILE:-$HOME/.restic-pass}
PASS_REMOTE=${PASS_REMOTE:-$BACKUP_REMOTE/restic-pass.txt}
UPLOAD_PASS=${UPLOAD_PASS:-1}
BACKUP_WAIT=${BACKUP_WAIT:-0}
FULL_TREE=${FULL_TREE:-0}

# shellcheck source=tools/lib.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib.sh"

need_vm() {
  local s; s=$(instance_status)
  [ "$s" = RUNNING ] || { echo "$1: $NAME is $s" >&2; exit 1; }
  [ -s "$RCLONE_CONF" ] || { echo "$1: missing rclone config: $RCLONE_CONF" >&2; exit 1; }
  case $BACKUP_WAIT in 0|1) ;; *) echo "BACKUP_WAIT must be 0 or 1" >&2; exit 1 ;; esac
  case $FULL_TREE in 0|1) ;; *) echo "FULL_TREE must be 0 or 1" >&2; exit 1 ;; esac
}

# Install rclone/restic and the rclone config on the VM. The config holds an
# OAuth token, so it is mode 600.
push_prereqs() {
  gcloud_ compute scp --quiet "$RCLONE_CONF" "$NAME:.rclone.conf.tmp" >/dev/null
  gcloud_ compute ssh "$NAME" --command "
    set -e
    mkdir -p ~/.config/rclone && mv ~/.rclone.conf.tmp ~/.config/rclone/rclone.conf
    chmod 600 ~/.config/rclone/rclone.conf
    if ! command -v rclone >/dev/null || ! command -v restic >/dev/null; then
      sudo apt-get -o DPkg::Lock::Timeout=900 update -qq
      sudo DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=900 install -y -qq rclone restic
    fi
    rclone lsd '${BACKUP_REMOTE%%:*}:' >/dev/null
  " || { echo "prereqs failed: is the Drive remote authorised? try: rclone config reconnect ${BACKUP_REMOTE%%:*}" >&2; exit 1; }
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
      | gcloud_ compute ssh "$NAME" --command 'umask 077; cat > ~/.restic-pass' \
      || { echo "pass: could not write ~/.restic-pass" >&2; exit 1; }
  elif [ -s "$RESTIC_PASS_FILE" ]; then
    gcloud_ compute scp --quiet "$RESTIC_PASS_FILE" "$NAME:.restic-pass.tmp" >/dev/null
    gcloud_ compute ssh "$NAME" --command 'mv ~/.restic-pass.tmp ~/.restic-pass; chmod 600 ~/.restic-pass'
  else
    echo "missing restic passphrase: set RESTIC_PASSWORD or RESTIC_PASSWORD_FILE (default $RESTIC_PASS_FILE)" >&2
    exit 1
  fi
}

case "${1:-}" in
auth)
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
#!/bin/bash
set -uo pipefail
exec >>"$HOME/backup.log" 2>&1
BUILD=/mnt/build
CACHE=$([ -b /dev/nvme0n2 ] && echo /mnt/cache || echo "$BUILD/cache")
FULL_TREE=${FULL_TREE:-0}
BACKUP_WAIT=${BACKUP_WAIT:-0}
SESS=${SESS:-doha}
rm -f "$HOME/backup.exit"
fail() { echo "backup FAILED: $*"; echo 1 > "$HOME/backup.exit"; exit 1; }

echo "=== backup start $(date -u) repo=$RESTIC_REPOSITORY tree=$FULL_TREE wait=$BACKUP_WAIT ==="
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
if [ "$FULL_TREE" = 1 ]; then
  paths=("$BUILD/src" "$CACHE/ccache")
else
  paths=("$BUILD/src/.repo" "$CACHE/ccache")
fi
restic backup --tag doha --one-file-system "${paths[@]}" || fail "restic backup failed"
restic snapshots --tag doha --compact | tail -5
echo 0 > "$HOME/backup.exit"
echo "=== backup done $(date -u) ==="
BACKUP_SH
  push_prereqs
  gcloud_ compute scp --quiet "$tmpd/doha-backup.sh" "$NAME:doha-backup.sh" >/dev/null
  gcloud_ compute ssh "$NAME" --command "
    chmod +x \$HOME/doha-backup.sh
    tmux kill-session -t backup 2>/dev/null || true
    tmux new-session -d -s backup \"RESTIC_REPOSITORY='$RESTIC_REPO' RESTIC_PASSWORD_FILE=\$HOME/.restic-pass FULL_TREE='$FULL_TREE' BACKUP_WAIT='$BACKUP_WAIT' SESS='$SESSION' \$HOME/doha-backup.sh\"
    sleep 2; tmux ls; tail -n 3 \$HOME/backup.log 2>/dev/null || true"
  echo "backup: snapshotting .repo + ccache to $RESTIC_REPO in tmux 'backup' on $NAME"
  echo "watch:  gcloud compute ssh $NAME --zone $ZONE --command 'tail -f ~/backup.log'"
  echo "result: gcloud compute ssh $NAME --zone $ZONE --command 'cat ~/backup.exit'  (0 = ok)" ;;

restore)
  need_vm restore
  push_restic_pass
  tmpd=$(mktemp -d); trap 'rm -rf "$tmpd"' EXIT
  cat > "$tmpd/doha-restore.sh" <<'RESTORE_SH'
#!/bin/bash
set -uo pipefail
exec >>"$HOME/restore.log" 2>&1
BUILD=/mnt/build
CACHE=$([ -b /dev/nvme0n2 ] && echo /mnt/cache || echo "$BUILD/cache")
rm -f "$HOME/restore.exit"
fail() { echo "restore FAILED: $*"; echo 1 > "$HOME/restore.exit"; exit 1; }

echo "=== restore start $(date -u) repo=$RESTIC_REPOSITORY ==="
mkdir -p "$BUILD" "$CACHE"
restic snapshots --tag doha --latest 1 >/dev/null 2>&1 || fail "no doha snapshot on $RESTIC_REPOSITORY"

snap=$(restic snapshots --tag doha --latest 1 --json | sed -n 's/.*"short_id":"\([0-9a-f]*\)".*/\1/p' | tail -1)
[ -n "$snap" ] || fail "could not read the latest snapshot id"
echo "restoring snapshot $snap..."
restic restore "$snap" --target / || fail "restic restore failed"

df -h "$BUILD" "$CACHE"
echo 0 > "$HOME/restore.exit"
echo "=== restore done $(date -u) ==="
RESTORE_SH
  push_prereqs
  gcloud_ compute ssh "$NAME" --command "RESTIC_REPOSITORY='$RESTIC_REPO' RESTIC_PASSWORD_FILE=\$HOME/.restic-pass restic snapshots --tag doha --latest 1 >/dev/null" \
    || { echo "restore: no doha snapshot on $RESTIC_REPO" >&2; exit 1; }
  gcloud_ compute scp --quiet "$tmpd/doha-restore.sh" "$NAME:doha-restore.sh" >/dev/null
  gcloud_ compute ssh "$NAME" --command "
    chmod +x \$HOME/doha-restore.sh
    tmux kill-session -t restore 2>/dev/null || true
    tmux new-session -d -s restore \"RESTIC_REPOSITORY='$RESTIC_REPO' RESTIC_PASSWORD_FILE=\$HOME/.restic-pass \$HOME/doha-restore.sh\"
    sleep 2; tmux ls; tail -n 3 \$HOME/restore.log 2>/dev/null || true"
  echo "restore: pulling $RESTIC_REPO in tmux 'restore' on $NAME"
  echo "watch:  gcloud compute ssh $NAME --zone $ZONE --command 'tail -f ~/restore.log'"
  echo "result: gcloud compute ssh $NAME --zone $ZONE --command 'cat ~/restore.exit'  (0 = ok)"
  echo "next:   tools/gcp-build.sh build   (repo sync refills the worktrees, then increments)" ;;

status)
  need_vm status
  gcloud_ compute ssh "$NAME" --command "
    echo '--- tmux ---'; tmux ls 2>&1
    echo '--- backup ---'; tail -n 3 ~/backup.log 2>/dev/null || echo 'no backup.log'
    echo '--- restore ---'; tail -n 3 ~/restore.log 2>/dev/null || echo 'no restore.log'
    echo '--- snapshots ---'
    RESTIC_REPOSITORY='$RESTIC_REPO' RESTIC_PASSWORD_FILE=\$HOME/.restic-pass \
      restic snapshots --tag doha --compact 2>&1 | tail -5
    df -h /mnt/build /mnt/cache | tail -2" ;;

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
