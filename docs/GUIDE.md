# Building, Releasing & Flashing crDroid 13.2 (`amogus_doha`)

## 1. Prerequisites

- **Device**: Moto G8 Plus (`doha`, XT2019-1/2) with unlocked bootloader and latest Android 10 stock firmware on both slots.
- **Host**: Linux x86-64 with `gcloud` (for GCP builds) or Docker / AOSP dependencies (for local builds, ~350 GB free disk).
- **Optional**: `adb`/`fastboot` for flashing; GitHub Fine-Grained PAT (`Contents: Read and write` on `ishwar-chandra/amogus_doha_custom_rom`) saved to `~/.config/crdroid-gh-token` (`chmod 600`) for releases/OTA.

```sh
git clone -b restructuring https://github.com/ishwar-chandra/amogus_doha_custom_rom.git
cd amogus_doha_custom_rom
```

---

## 2. Interactive Terminal UI (`./tools/studio.py`)

Zero external dependencies (Python 3 stdlib + `curses`). Covers all 27 VM, pipeline, build, log, OTA, Drive backup, ADB audit, and Git actions in a **20% / 80% split layout** with semantic color-coding:

```sh
./tools/studio.py
```

- **Inline right-pane streaming (`●`)**: `Start Build`, `Logs (Clean)`, `Logs (Full Raw)`, `Pipeline Logs`, `Build State`, `Verify Zips`, `Create/Setup VM`, `Fetch Zips`, `Backup/Restore/Status`, `GH Token Check`, and `ADB Perf Audit` stream live inside the right 80% pane without leaving the TUI.
- **Clean vs. Full Raw logs**: Choose `Logs (Clean)` (noise-filtered via `tools/logfmt.py`) or `Logs (Full Raw)` (`logs --full`, raw `~/build.log` as-is), or click **`[ Full Raw ]` / `[ Clean ]`** (`w`) to toggle live.
- **Copy & scroll**: Click-and-drag directly in the right log pane to select and auto-copy only right-pane text (zero left-menu bleed), click **`[ Copy All ]`** (`y`) for the full buffer, or **`[ Zoom ]`** (`z`) for 100%-width logs. Scroll via mouse wheel, `→` + `↑`/`↓`/`PgUp`/`PgDn`/`Home`/`End`, or `[`/`]`.
- **Shortcuts**: `/` live filter · `Tab` next section · `p` profile (`Test` / `Release Std` / `Release Debloat`) · `n` `SYNC_JOBS` · `s` `SKIP_SYNC` · `t` `TAG` · `d` toggle `NO_DELETE` · `f` follow · `x` stop stream · `c` close logs · `q` quit.

---

## 3. GCP VM Workflow & Unattended Pipeline

### 3.1 Create & setup VM (once per session)
Default VM: `n2-custom-12-49152` (12 vCPU, 48 GB RAM + 32 GB swap, 50 GB boot disk + two 375 GB local NVMe SSDs, `--scopes cloud-platform`).

```sh
tools/cloud.sh create
tools/cloud.sh setup
# Optional: restore .repo + ccache from Google Drive (~45 GB) to skip the 9h cold build
tools/cloud.sh restore
```

### 3.2 Unattended VM-side Full Pipeline (`tmux 'pipeline'`)
Runs **entirely on the VM** — safe to close or shut down your PC right after it starts:

```sh
tools/cloud.sh gh-check     # verify GitHub token once
tools/cloud.sh pipeline     # or select "Full Pipeline (VM)" in ./tools/studio.py
```

What `pipeline` executes in VM `tmux 'pipeline'` (`~/doha-pipeline.log`):
1. Builds **Standard** (`DEBLOAT=0`, `user`) → verifies artifacts.
2. Builds **Debloat** (`DEBLOAT=1`, `user`, `SKIP_SYNC=1`) → verifies artifacts.
3. Publishes both variants under one GitHub Release (`TAG`, default `crdroid-YYYYMMDD`), updates `ota/standard/doha.json` and `ota/debloat/doha.json`, and shreds GitHub tokens on the VM.
4. Runs an **incremental Google Drive `restic` backup** (`.repo` + `ccache`, prunes with `--keep-latest 1`).
5. **Self-deletes the GCP VM** once every step exits `0` (set `NO_DELETE=1` or toggle `[d]` in TUI to keep the VM).

Monitor or stop anytime:
```sh
tools/cloud.sh pipeline-logs        # live pipeline progress
tools/cloud.sh logs                 # clean filtered build log
tools/cloud.sh logs --full          # full raw ~/build.log as-is
tools/cloud.sh pipeline-stop        # abort VM pipeline/build/backup tmux sessions
```

### 3.3 Single builds & manual release
```sh
# Single test or release build (reuses running VM)
tools/cloud.sh --test build
SKIP_SYNC=1 tools/cloud.sh --release build   # fast incremental rebuild (~20-40 min)

# Download built zips/images to ./gcp-out/ (verified byte sizes)
tools/cloud.sh fetch

# Manual release / OTA / promote test -> standard
tools/cloud.sh release
tools/cloud.sh ota crdroid-YYYYMMDD ishwar-chandra/amogus_doha_custom_rom --dry-run
tools/cloud.sh promote crdroid-YYYYMMDD --dry-run

# Always delete VM when done to stop billing (~$0.50-0.65/hr while running)
tools/cloud.sh delete
```

---

## 4. Google Drive Backup & Restore (`tools/cloud.sh`)

Uses `restic` over `rclone` (`gdrive:doha-backup/crdroid-17.0/restic`). First backup uploads ~45 GB; subsequent backups are **deduplicated & incremental** (only changed chunks, a few minutes).

```sh
tools/cloud.sh auth      # one-time Google OAuth setup (~/.config/rclone/rclone.conf)
tools/cloud.sh backup    # snapshot .repo + ccache in VM tmux 'backup' + upload ~/.restic-pass
tools/cloud.sh restore   # auto-recovers ~/.restic-pass from Drive + restores onto fresh VM
tools/cloud.sh status    # tmux sessions, logs, snapshots, NVMe disk usage
tools/cloud.sh reset     # purge Drive repo + generate/upload fresh ~/.restic-pass
```

---

## 5. Local Build (Docker or Native)

```sh
mkdir -p ~/android/crdroid-17.0 ~/android/ccache/doha ~/doha/zips
docker run --rm -it --user "$(id -u):$(id -g)" -e HOME=/tmp \
  -v "$PWD:/manifest:ro" \
  -v ~/android/crdroid-17.0:/src \
  -v ~/android/ccache/doha:/ccache -e CCACHE_DIR=/ccache \
  -v ~/doha/zips:/zips -e ZIP_DIR=/zips \
  --entrypoint /manifest/build.sh \
  lineageos4microg/docker-lineage-cicd:latest /src
```

Key `build.sh` env vars: `VARIANT=user|userdebug`, `DEBLOAT=0|1`, `SYNC_JOBS=4`, `SKIP_SYNC=1`, `OTA_CHANNEL=standard|debloat|test`, `BUILD_USER_ADB_KEY=1`.

---

## 6. Flashing, GApps & Root

Outputs in `/mnt/build/zips` (or `./gcp-out/`): `crDroid-doha-YYYYMMDD.zip`, `.sha256sum`, `-boot.img`, `-dtbo.img`, `-vbmeta.img`.

### Clean flash (from stock or another ROM)
```sh
fastboot flash boot crDroid-doha-YYYYMMDD-boot.img
fastboot flash dtbo crDroid-doha-YYYYMMDD-dtbo.img
# Only if hitting dm-verity errors: fastboot flash vbmeta crDroid-doha-YYYYMMDD-vbmeta.img
fastboot reboot recovery
```
In recovery: **Factory reset → Format data/factory reset** → **Apply update → Apply from ADB**:
```sh
adb sideload crDroid-doha-YYYYMMDD.zip
```
- **GApps (optional)**: Reboot to recovery *after* sideloading the ROM (to switch slots), then `adb sideload <NikGapps-arm64-17>.zip`.
- **Root (optional)**: Patch `-boot.img` in Magisk and `fastboot flash boot magisk_patched.img`, or sideload Magisk in recovery.
- **Dirty update (same ROM)**: Sideload the new zip in recovery (or install via **Settings → System → Updater**); no data wipe needed.

---

## 7. Verification & Troubleshooting

```sh
tools/device.sh                                 # verify 45°C ceiling, schedutil, lmkd PSI, freezer, zram, sysctls
tools/studio.py --bugreport <bugreport.zip>             # scan panics, SELinux denials, thermal, errors
```

- **AOSP `HTTP 429` during sync**: Keep `SYNC_JOBS=4` (default) and place AOSP `~/.gitcookies` on the VM if needed.
- **`--force-sync not enabled` on remote switch**: Handled automatically by `build.sh` (`--force-sync`).
- **Missing `prebuilts/clang/host/linux-x86/Android.bp`**: Auto-healed by `build.sh` on interrupted syncs.
- **GitHub token rejected**: Ensure fine-grained PAT has **Contents: Read and write** on `ishwar-chandra/amogus_doha_custom_rom` and verify with `tools/cloud.sh gh-check`.