#!/usr/bin/env bash
# Stream the build tree of the GCP VM to personal Google Drive, or bring it back
# onto a fresh VM, without touching tools/gcp-build.sh (the build/release chain).
#
#   tools/drive-backup.sh auth              # write the remote from your OAuth client
#   tools/drive-backup.sh backup            # ccache + src-tree + out -> Drive
#   BACKUP_WAIT=1 tools/drive-backup.sh backup   # wait for an active build first
#   SKIP_OUT=1 tools/drive-backup.sh backup # skip out.tar.zst
#   tools/drive-backup.sh restore           # Drive -> a fresh VM
#   tools/drive-backup.sh status            # what is on Drive / is a job running
#
# The work runs inside tmux on the VM, so a dropped laptop connection cannot
# interrupt it. Each stream is `tar | zstd | rclone rcat`: no temporary archive
# on the NVMe, three API calls instead of two million, and POSIX modes,
# symlinks and mtimes are preserved (so ninja still sees an incremental tree).
#
#   RCLONE_CONF      local rclone.conf          (default: ~/.config/rclone/rclone.conf)
#   BACKUP_REMOTE    rclone target directory    (default: gdrive:doha-backup/crdroid-17.0)
#   RCLONE_CLIENT_ID / RCLONE_CLIENT_SECRET / RCLONE_TOKEN
#                    `auth` only: your own Google OAuth client and the JSON from
#                    `rclone authorize "drive" "$RCLONE_CLIENT_ID" "$RCLONE_CLIENT_SECRET"`
#                    (rclone's built-in client is deprecated)
#   BACKUP_WAIT=1    wait for tmux doha/publish to finish cleanly before uploading
#   SKIP_OUT=1       do not upload/restore out.tar.zst (clean out/ rebuild)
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
SKIP_OUT=${SKIP_OUT:-0}
BACKUP_WAIT=${BACKUP_WAIT:-0}

gcloud_() { gcloud "$@" --project "$PROJECT" --zone "$ZONE"; }
instance_status() {
  gcloud compute instances describe "$NAME" --project "$PROJECT" --zone "$ZONE" \
    --format='value(status)' 2>/dev/null || echo MISSING
}

need_vm() {
  local s; s=$(instance_status)
  [ "$s" = RUNNING ] || { echo "$1: $NAME is $s" >&2; exit 1; }
  [ -s "$RCLONE_CONF" ] || { echo "$1: missing rclone config: $RCLONE_CONF" >&2; exit 1; }
  case $SKIP_OUT in 0|1) ;; *) echo "SKIP_OUT must be 0 or 1" >&2; exit 1 ;; esac
}

# Install rclone+zstd and the rclone config on the VM, then create the remote's
# parent directory. The config holds an OAuth token, so it is mode 600.
push_prereqs() {
  local tmpd=$1
  gcloud_ compute scp --quiet "$RCLONE_CONF" "$NAME:.rclone.conf.tmp" >/dev/null
  gcloud_ compute ssh "$NAME" --command "
    set -e
    mkdir -p ~/.config/rclone && mv ~/.rclone.conf.tmp ~/.config/rclone/rclone.conf
    chmod 600 ~/.config/rclone/rclone.conf
    if ! command -v rclone >/dev/null || ! command -v zstd >/dev/null || ! command -v restic >/dev/null; then
      sudo apt-get -o DPkg::Lock::Timeout=900 update -qq
      sudo DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=900 install -y -qq rclone zstd restic
    fi
    rclone lsd '${BACKUP_REMOTE%%:*}' >/dev/null
  " || { echo "prereqs failed: is the Drive remote authorised? try: rclone config reconnect ${BACKUP_REMOTE%%:*}" >&2; exit 1; }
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
  rclone --config "$RCLONE_CONF" mkdir "$BACKUP_REMOTE" &&
    echo "auth: $BACKUP_REMOTE ready for backup" ;;

backup)
  need_vm backup
  case $BACKUP_WAIT in 0|1) ;; *) echo "BACKUP_WAIT must be 0 or 1" >&2; exit 1 ;; esac
  tmpd=$(mktemp -d); trap 'rm -rf "$tmpd"' EXIT
  cat > "$tmpd/doha-backup.sh" <<'BACKUP_SH'
#!/bin/bash
set -uo pipefail
exec >>"$HOME/backup.log" 2>&1
BUILD=/mnt/build
CACHE=$([ -b /dev/nvme0n2 ] && echo /mnt/cache || echo "$BUILD/cache")
DEST=${DEST:?missing DEST}
SKIP_OUT=${SKIP_OUT:-0}
BACKUP_WAIT=${BACKUP_WAIT:-0}
SESS=${SESS:-doha}
rm -f "$HOME/backup.exit"
fail() { echo "backup FAILED: $*"; echo 1 > "$HOME/backup.exit"; exit 1; }

echo "=== backup start $(date -u) dest=$DEST skip_out=$SKIP_OUT wait=$BACKUP_WAIT ==="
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

[ -n "${RESTIC_PASSWORD_FILE:-}" ] || [ -n "${RESTIC_PASSWORD:-}" ] \
  || fail "missing restic passphrase (RESTIC_PASSWORD_FILE or RESTIC_PASSWORD)"
rclone mkdir "$DEST" || fail "rclone mkdir $DEST failed"
restic snapshots --no-lock >/dev/null 2>&1 || restic init || fail "restic init failed"
exclude=()
[ "$SKIP_OUT" = 1 ] && exclude=(--exclude 'src/out')
restic backup --tag doha --one-file-system "${exclude[@]}" "$BUILD/src" "$CACHE/ccache" \
  || fail "restic backup failed"
restic snapshots --tag doha --compact | tail -5
echo 0 > "$HOME/backup.exit"
echo "=== backup done $(date -u) ==="
BACKUP_SH
  push_prereqs "$tmpd"
  gcloud_ compute scp --quiet "$tmpd/doha-backup.sh" "$NAME:doha-backup.sh" >/dev/null
  gcloud_ compute ssh "$NAME" --command "
    chmod +x \$HOME/doha-backup.sh
    tmux kill-session -t backup 2>/dev/null || true
    tmux new-session -d -s backup \"RESTIC_REPOSITORY='${RESTIC_REPOSITORY:-rclone:gdrive:doha-backup/restic}' RESTIC_PASSWORD_FILE=\$HOME/.restic-pass DEST='$BACKUP_REMOTE' SKIP_OUT='$SKIP_OUT' BACKUP_WAIT='$BACKUP_WAIT' SESS='$SESSION' \$HOME/doha-backup.sh\"
    sleep 2; tmux ls; tail -n 3 \$HOME/backup.log 2>/dev/null || true"
  echo "backup: streaming to $BACKUP_REMOTE in tmux 'backup' on $NAME"
  echo "watch:  gcloud compute ssh $NAME --zone $ZONE --command 'tail -f ~/backup.log'"
  echo "result: gcloud compute ssh $NAME --zone $ZONE --command 'cat ~/backup.exit'  (0 = ok)" ;;

restore)
  need_vm restore
  tmpd=$(mktemp -d); trap 'rm -rf "$tmpd"' EXIT
  cat > "$tmpd/doha-restore.sh" <<'RESTORE_SH'
#!/bin/bash
set -uo pipefail
exec >>"$HOME/restore.log" 2>&1
BUILD=/mnt/build
CACHE=$([ -b /dev/nvme0n2 ] && echo /mnt/cache || echo "$BUILD/cache")
DEST=${DEST:?missing DEST}
SKIP_OUT=${SKIP_OUT:-0}
rm -f "$HOME/restore.exit"
fail() { echo "restore FAILED: $*"; echo 1 > "$HOME/restore.exit"; exit 1; }

echo "=== restore start $(date -u) repo=$RESTIC_REPOSITORY skip_out=$SKIP_OUT ==="
mkdir -p "$BUILD" "$CACHE"
restic snapshots --tag doha --last 1 >/dev/null 2>&1 || fail "no restic snapshot on $RESTIC_REPOSITORY"

snap=$(restic snapshots --tag doha --last 1 --json | sed -n 's/.*"short_id":"\([0-9a-f]*\)".*/\1/p' | tail -1)
[ -n "$snap" ] || fail "could not read the latest snapshot id"
echo "restoring snapshot $snap..."
restic restore "$snap" --target / || fail "restic restore failed"

df -h "$BUILD" "$CACHE"
echo 0 > "$HOME/restore.exit"
echo "=== restore done $(date -u) ==="
RESTORE_SH
  push_prereqs "$tmpd"
  gcloud_ compute ssh "$NAME" --command "RESTIC_REPOSITORY='${RESTIC_REPOSITORY:-rclone:gdrive:doha-backup/restic}' RESTIC_PASSWORD_FILE=\$HOME/.restic-pass restic snapshots --tag doha --last 1 >/dev/null" \
    || { echo "restore: no doha snapshot on ${RESTIC_REPOSITORY:-rclone:gdrive:doha-backup/restic}" >&2; exit 1; }
  gcloud_ compute scp --quiet "$tmpd/doha-restore.sh" "$NAME:doha-restore.sh" >/dev/null
  gcloud_ compute ssh "$NAME" --command "
    chmod +x \$HOME/doha-restore.sh
    tmux kill-session -t restore 2>/dev/null || true
    tmux new-session -d -s restore \"DEST='$BACKUP_REMOTE' SKIP_OUT='$SKIP_OUT' \$HOME/doha-restore.sh\"
    sleep 2; tmux ls; tail -n 3 \$HOME/restore.log 2>/dev/null || true"
  echo "restore: pulling from $BACKUP_REMOTE in tmux 'restore' on $NAME"
  echo "watch:  gcloud compute ssh $NAME --zone $ZONE --command 'tail -f ~/restore.log'"
  echo "result: gcloud compute ssh $NAME --zone $ZONE --command 'cat ~/restore.exit'  (0 = ok)"
  echo "next:   TAG=... tools/gcp-build.sh build   (incremental, ~20-40 min)" ;;

status)
  need_vm status
  gcloud_ compute ssh "$NAME" --command "
    echo '--- tmux ---'; tmux ls 2>&1
    echo '--- backup ---'; tail -n 3 ~/backup.log 2>/dev/null || echo 'no backup.log'
    echo '--- restore ---'; tail -n 3 ~/restore.log 2>/dev/null || echo 'no restore.log'
    echo '--- remote ---'; rclone ls '$BACKUP_REMOTE' 2>&1 | tail -5
    df -h /mnt/build /mnt/cache | tail -2" ;;

*)
  sed -n '2,30p' "$0" | sed 's/^# \?//'
  exit 1 ;;
esac
