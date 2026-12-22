# Building, Releasing & Flashing crDroid 13.2 (`amogus_doha`)

## 1. Prerequisites

- **Device**: Moto G8 Plus (`doha`, XT2019-1/2) with unlocked bootloader and latest Android 10 stock firmware on both slots.
- **Host**: Linux x86-64 (or Termux) with `gcloud` (for GCP builds) or Docker / AOSP dependencies (for local builds, ~350 GB free disk).
- **Optional**: `adb`/`fastboot` for flashing; GitHub Fine-Grained PAT (`Contents: Read and write` on `ishwar-chandra/amogus_doha_custom_rom`) saved to `~/.config/crdroid-gh-token` (`chmod 600`) for releases/OTA.

```sh
git clone -b erofs https://github.com/ishwar-chandra/amogus_doha_custom_rom.git
cd amogus_doha_custom_rom
```

---

## 2. Interactive Terminal UI (`./tools/studio.py`)

Zero external dependencies (Python 3 stdlib + `curses`). Covers VM, pipeline, build, log, OTA, Drive backup, ADB audit, bugreport scanning, and Git actions:

```sh
./tools/studio.py
```

Embedded CLI modes inside `tools/studio.py`:
```sh
python3 tools/studio.py --check-patches              # audit patches/**/*.patch hunk headers
python3 tools/studio.py --bugreport <bugreport.zip>  # section-aware bugreport scanner
python3 tools/studio.py --extract-nikgapps <out_dir> # Core-only official crDroid NikGapps extractor
```

- **Inline right-pane streaming**: Builds, logs (`Logs (Clean)` / `Logs (Full Raw)`), pipeline status, Drive backup/restore, and ADB audits stream live inside the right pane.
- **Key shortcuts**: `/` live filter · `Tab` next section · `a` toggle `WITH_VANILLA` (OFF by default) · `p` profile (`Debloat` / `Vanilla` / `Test`) · `n` `SYNC_JOBS` · `s` `SKIP_SYNC` · `t` `TAG` · `d` toggle `NO_DELETE` · `f` follow · `x` stop stream · `c` close logs · `q` quit.

---

## 3. GCP VM Workflow & Unattended Pipeline (`tools/cloud.sh`)

### 3.1 Create & setup VM (once per session)
Default VM: `n2-custom-12-65536` (12 vCPU, 64 GB RAM + swap, 50 GB boot disk + two 375 GB local NVMe SSDs formatted `-O ^has_journal`, `--scopes cloud-platform`).

```sh
tools/cloud.sh create
tools/cloud.sh setup
# Optional: restore .repo + ccache from Google Drive (~45 GB) to skip the cold build
tools/cloud.sh restore
```

### 3.2 Unattended VM-side Full Pipeline (`tmux 'pipeline'`)
Runs **entirely on the VM** — safe to close or shut down your PC right after it starts:

```sh
tools/cloud.sh gh-check     # verify GitHub token once
tools/cloud.sh pipeline     # or select "Full Pipeline (VM)" in ./tools/studio.py
```

What `pipeline` executes in VM `tmux 'pipeline'` (`~/doha-pipeline.log`):
1. Builds **Debloat** (`WITH_GAPPS=1`, `DEBLOAT=1`, Core-only NikGapps baked in, `user`) → verifies artifacts.
2. *(Opt-in only, if `WITH_VANILLA=1` or toggled on via `[a]` in TUI)* Builds **Vanilla** (`WITH_GAPPS=0`, `DEBLOAT=0`, no GApps, `user`, `SKIP_SYNC=1`) → verifies artifacts.
3. Publishes built variant(s) under one GitHub Release (`TAG`, default `crdroid-YYYYMMDD-erofs`), updates `ota/debloat/doha.json` (plus `ota/vanilla/doha.json` when enabled) on the dedicated `ota` branch, and shreds GitHub tokens on the VM.
4. Runs an **incremental Google Drive `restic` backup** (`.repo` + `ccache`, prunes with `--keep-latest 1`).
5. **Self-deletes the GCP VM** once every step exits `0` (set `NO_DELETE=1` or toggle `[d]` in TUI to keep the VM).

Monitor or stop anytime:
```sh
tools/cloud.sh pipeline-logs        # live pipeline progress
tools/cloud.sh logs                 # clean filtered build log
tools/cloud.sh logs --full          # full raw ~/build.log as-is
tools/cloud.sh stop                 # abort VM pipeline/build/backup tmux sessions
```

### 3.3 Single builds & manual release
```sh
# Single test or release build (reuses running VM)
tools/cloud.sh --test build
SKIP_SYNC=1 tools/cloud.sh --release build   # fast incremental rebuild

# Download built zips/images to ./gcp-out/ (verified byte sizes)
tools/cloud.sh fetch

# Manual release / OTA / promote test -> debloat
tools/cloud.sh release
tools/cloud.sh ota crdroid-YYYYMMDD ishwar-chandra/amogus_doha_custom_rom --dry-run
tools/cloud.sh promote crdroid-YYYYMMDD --dry-run

# Always delete VM when done to stop billing
tools/cloud.sh delete
```

---

## 4. Google Drive Backup & Restore (`tools/cloud.sh`)

Uses `restic` over `rclone` (`gdrive:doha-backup/crdroid-17.0/restic`). Subsequent backups are deduplicated and incremental.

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

Key `build.sh` env vars: `VARIANT=user|userdebug`, `WITH_GAPPS=1|0`, `DEBLOAT=1|0`, `NIKGAPPS_CORE_ONLY=1|0`, `SYNC_JOBS=4`, `SKIP_SYNC=1`, `FORCE_INSTALLCLEAN=1`, `OTA_CHANNEL=debloat|vanilla|test`, `READAHEAD_KB=128`, `BUILD_USER_ADB_KEY=1`.

---

## 6. Flashing & Root

Outputs in `/mnt/build/zips` (or `./gcp-out/`): `crDroid-doha-YYYYMMDD-{debloat,vanilla}.zip`, `.sha256sum`, `-boot.img`, `-dtbo.img`, `-vbmeta.img`.

### Clean flash (from stock, ext4, or switching variants)
```sh
fastboot flash boot crDroid-doha-YYYYMMDD-boot.img
fastboot flash dtbo crDroid-doha-YYYYMMDD-dtbo.img
# Only if hitting dm-verity errors: fastboot flash vbmeta crDroid-doha-YYYYMMDD-vbmeta.img
fastboot reboot recovery
```
In recovery: **Factory reset → Format data/factory reset** → **Apply update → Apply from ADB**:
```sh
adb sideload crDroid-doha-YYYYMMDD-debloat.zip
```
- **GApps**: Do **not** sideload GApps on EROFS builds — **Debloat** already includes Core-only official crDroid NikGapps (`AppSet/Core/`).
- **Root (optional)**: Patch matching `-boot.img` in Magisk/APatch and run `fastboot flash boot magisk_patched.img`.
- **Dirty update (same variant)**: Sideload the new zip in recovery or install via **Settings → System → Updater**; no data wipe needed.

---

## 7. Verification & Troubleshooting

```sh
tools/device.sh                                     # verify 45°C ceiling, lmkd PSI, freezer, 2.5 GiB zram, read_ahead_kb=128
python3 tools/studio.py --bugreport <bugreport.zip> # scan panics, SELinux denials, tombstones, ANRs, errors
```

- **AOSP `HTTP 429` during sync**: Keep `SYNC_JOBS=4` (default) and place AOSP `~/.gitcookies` on the VM if needed.
- **Switching kernel pin (`beta` → `erofs`)**: Run one build without `SKIP_SYNC=1` (or sync `kernel/motorola/msm-4.14` once).
- **Purging stale staged APKs from `out/`**: Pass `FORCE_INSTALLCLEAN=1` to `build.sh` (runs `mka installclean` only; keeps `.repo` and `ccache`).
- **GitHub token rejected**: Ensure fine-grained PAT has **Contents: Read and write** on `ishwar-chandra/amogus_doha_custom_rom` and verify with `tools/cloud.sh gh-check`.