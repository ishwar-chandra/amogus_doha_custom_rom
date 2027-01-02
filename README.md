# crDroid 13.2 (Android 17) — Moto G8 Plus (`amogus_doha`)

Unofficial **crDroid 13.2 (Android 17)** build kit for the **Motorola Moto G8 Plus** (`doha`, XT2019-1/2, Snapdragon 665 / SM6125 `trinket`, 4 GB RAM / 3.5 GB usable, eMMC 5.1), maintained by **Ishwar Chandra** ([@ishwar-chandra](https://github.com/ishwar-chandra)).

The device tree and vendor blobs come from the community `doha` port (Aldair402 / moto-common). This repo holds the pinned manifest, the 34-patch set that makes it build, boot, and run smoothly on Android 17 + kernel `4.14.357-openela+`, the in-repo OTA feeds (`debloat`, `vanilla`, `test`), and the interactive TUI + GCP/device automation tooling.

## Repository layout

| Path | Purpose |
| --- | --- |
| `default.xml`, `snippets/` | crDroid 17.0 manifest + pinned `doha` projects (`snippets/doha.xml`, kernel pinned to `erofs`) + crDroid overrides (`snippets/crdroid.xml`) |
| `patches/` | 34 project patches (`patches/<project path>.patch`) applied automatically by `build.sh` |
| `build.sh` | Syncs sources (`--jobs-network` / `--jobs-checkout` split with 429 fallback), extracts Core-only NikGapps, applies patches, manages `80G` `ccache`, and builds the ROM (`BUILD_TARGET=bacon\|bootimage\|systemimage\|vendorimage`) |
| `tools/studio.py` | Interactive multi-color TUI + embedded CLI utilities (`--gh-fetch`, `--stock-fw`, `--check-patches`, `--logfmt`, `--bugreport`, `--extract-nikgapps`) |
| `tools/cloud.sh` | GCP VM lifecycle with 3-layer idle-billing protection (`HOURS=10`, fail-delete grace + log upload, 30m idle cron watchdog), unattended VM-side `tmux` `pipeline`, GitHub Releases fetch/publish, OTA, and Google Drive `restic` backup/restore |
| `tools/device.sh` | Interactive fastboot/ADB flasher, device smoke checks, and ADB performance/hardening audit |
| `ota` branch | Dedicated orphan branch holding OTA JSON feeds and changelogs (`ota/debloat/`, `ota/vanilla/`, `ota/test/`) |
| `docs/` | Step-by-step guide, optimization spec, bugreport tracker, open TODOs, XDA template, and TUI screenshots |

---

## Interactive Studio TUI (`tools/studio.py`)

`tools/studio.py` is a zero-dependency (Python 3 stdlib + `curses`) command center for the entire ROM lifecycle — Git, GCP VM, Drive cache, unattended pipeline, clean/raw build logs, GitHub Releases, one-click flashing, Lolinet stock firmware recovery, and ADB diagnostics. Everything runs **100% interactively inside the TUI** (modals + inline 80% right-pane streaming), switching to the main console only for manual VM `SSH` / `tmux` sessions.

```sh
./tools/studio.py
# or
python3 tools/studio.py
```

### Runtime Screenshots

#### 1. Main Dashboard & Multi-Color Action Menu
Category-colored sections (`Prep & VM`, `Drive Cache`, `Ship Pipeline`, `Manual Build & Logs`, `Release & Device`), 6-step pipeline progress dots, live `Active Configuration` table, and a color-coded status bar.

![amogus_doha Studio — Main Dashboard](docs/screenshots/tui-dashboard.png)

#### 2. In-TUI GitHub Releases Picker (`Fetch Releases (GH)` / `Flash ROM (1-Click)`)
Browse all published GitHub Releases (latest + all previous tags, dates, variants, sizes, and `[LOCAL]` badges) directly in a centered modal — no GCP VM or `gcloud` required.

![amogus_doha Studio — GitHub Releases Picker Modal](docs/screenshots/tui-gh-releases.png)

#### 3. Live Process Stream & Blinking Status Dot (`● LIVE`)
Whenever any process runs inline, a **blinking `●` / `○` live dot** pulses in three places at once — the **top header** (`● LIVE: <process>`), the **left menu row** (`● ... LIVE`), and the **right log pane header** — with live progress bars, mouse drag-to-copy, zoom, and one-key stop (`x`).

![amogus_doha Studio — Live Process Stream & Blinking Status Dot](docs/screenshots/tui-live-stream.png)

#### 4. Full Fresh Install — Lolinet Stock Firmware Auto-Detect & Picker
Auto-detects your connected Moto G8 Plus codename and country/carrier over ADB or Fastboot, pre-selects the matching official Lolinet channel (all 28 channels supported), verifies MD5 checksums from `flashfile.xml`, and flashes stock partitions while keeping the bootloader unlocked.

![amogus_doha Studio — Lolinet Stock Firmware Auto-Detect & Picker](docs/screenshots/tui-stock-firmware.png)

---

### Full TUI Usage Guide

#### Workflow Sections (Tabs `1`–`5`)

| Tab | Section | Key Actions |
| --- | --- | --- |
| `1` | **Prep & VM** | `1. Commit & Push` (audits patches + commits + pushes), `2. GH Token Check`, `3. Create VM`, `4. Setup VM` |
| `2` | **Drive Cache** | `5. Restore Drive`, `Backup to Drive`, `Watch Backup/Restore`, `Backup Status`, `Rclone & Drive Status`, `Reset Repo` |
| `3` | **Ship Pipeline** | `6. Full Pipeline` (unattended VM-side build → verify → GitHub Release → OTA → Drive backup → auto-delete), `7. Resume Pipeline`, `Pipeline Logs`, `Validate Pipeline`, `Stop Pipeline` |
| `4` | **Manual Build & Logs** | `Start Build`, `Logs (Clean)` (filtered progress/phase/errors), `Logs (Full Raw)`, `Build State`, `Verify Zips`, `Stop Build` |
| `5` | **Release & Device** | `Fetch Releases (GH)`, `Publish Release`, `Update OTA Feed`, `Promote Test→Std`, `Flash ROM (1-Click)`, `Stock Firmware (Fresh)`, `Device Check (ADB)`, `ADB Perf Audit`, `Scan Bugreport`, `SSH into VM`, `Attach tmux`, `Delete VM` |

#### One-Click Flashing & Stock Firmware Flows

- **Download any release (`Fetch Releases (GH)`)**: Opens the GitHub Releases modal → pick any release (latest or previous) → pick variant (`Debloat`, `Vanilla`, or `All`) → streams resumable download + SHA-256 verification into `./gcp-out/<tag>/`.
- **One-click ROM flash (`Flash ROM (1-Click)`)**: Same in-TUI release + variant picker → red in-TUI confirmation bar (`[y] run inline`) → auto-downloads & SHA-256 verifies (skips if already local) → flashes `boot`/`dtbo`/`vbmeta` on both slots and sideloads via `tools/device.sh flash` live in the right pane.
- **Full fresh install (`Stock Firmware (Fresh)`)**: Auto-detects connected device country/carrier (`ro.carrier` / `ro.boot.carrier` / `fastboot getvar ro.carrier`) → selects matching official Lolinet channel (`RETIN`, `RETBR`, `RETEU`, `RETGB`, etc.) → pick Android 10 `QPIS30` build → choose **Full Fresh Flash** (MD5 verifies every image, skips `oem lock` so bootloader stays unlocked, wipes userdata & flashes `flashfile.xml`) or **Download Stock Zip Only**.
- **Termux support**: Launching `./tools/studio.py` on Termux works natively for VM management, builds, logs, Drive backups, and browsing/downloading GitHub Releases & Lolinet stock zips. USB-only actions (`Flash ROM (1-Click)`, `Device Check (ADB)`, `ADB Perf Audit`) are cleanly guarded as desktop-only, and `Stock Firmware (Fresh)` automatically runs in download-only mode on Termux.

#### Keyboard & Mouse Shortcuts

| Key / Input | Action |
| --- | --- |
| `↑` / `↓` or `j` / `k` | Move menu selection / scroll active pane or modal |
| `1`–`5` or `Tab` / `Shift+Tab` | Jump between sprint sections |
| `←` / `→` or `h` / `l` | Switch tabs or focus left/right pane |
| `/` | Live fuzzy search across all actions (`Esc` clears) |
| `Enter` | Run selected action / pick modal item |
| `Space` | Toggle step completion checkmark (`1`–`6`) |
| `c` | Open **Build Configuration** drawer (or close active log pane) |
| `z` / `f` / `w` | Zoom log pane / toggle auto-follow / toggle Clean vs. Full Raw build logs |
| `y` / Mouse drag | Copy full log (`y`) or drag-select text in the right log pane |
| `x` | Stop the currently running live process |
| `g` / `v` | Cycle color theme (`Command`, `Catppuccin`, `Nord`, etc.) / workspace layout |
| `p` `t` `s` `n` `a` `d` `r` `o` | Direct config hotkeys: Profile, Release Tag, `SKIP_SYNC`, `SYNC_JOBS`, `WITH_VANILLA`, `NO_DELETE`, `NO_RELEASE`, `NO_OTA` |
| `?` / `q` | Show keyboard shortcuts modal / quit TUI |

#### Embedded CLI Utilities (Headless / Scriptable)

```sh
python3 tools/studio.py --gh-fetch [--list] [--tag TAG] [--variant debloat|vanilla|all] [--flash]
python3 tools/studio.py --stock-fw [--list-channels] [--channel RETIN] [--list] [--download-only] [--dry-run]
python3 tools/studio.py --check-patches                # Audit all patches/**/*.patch hunk headers
python3 tools/studio.py --bugreport [--area X] <zip>   # Deep Android 17 bugreport scanner
python3 tools/studio.py --logfmt [args...]             # Build log formatter used by cloud.sh logs
```

---

## CLI Quick Start

```sh
# 1. Provision & prepare a GCP build VM (12 vCPU, 64 GB RAM, 2x 375 GB local NVMe)
tools/cloud.sh create && tools/cloud.sh setup

# 2. Optional: restore .repo + ccache from Google Drive (~45 GB) to skip the cold build
tools/cloud.sh restore

# 3. Run the unattended VM-side full pipeline in tmux 'pipeline'
#    (Debloat EROFS user build by default; set WITH_VANILLA=1 or press [a] in TUI to also build Vanilla)
tools/cloud.sh pipeline

# 4. Monitor anytime (clean filtered logs or full raw logs)
tools/cloud.sh pipeline-logs
tools/cloud.sh logs          # clean formatted build log
tools/cloud.sh logs --full   # full raw ~/build.log as-is

# 5. Fetch any published build from GitHub Releases (no GCP VM needed)
tools/cloud.sh fetch         # interactive release picker (pass FROM_VM=1 for legacy GCP SCP)
```

For local Docker/native builds, flashing steps, GApps, rooting (FolkPatch/APatch/KernelSU-Next), and troubleshooting, see [`docs/GUIDE.md`](docs/GUIDE.md).

## Current status

- **Base**: crDroid 13.2 (`17.0` / Android 17, `CP2A.260605.016`), kernel `4.14.357-openela+` ([`ishwar-chandra/android_kernel_motorola_msm-4.14`](https://github.com/ishwar-chandra/android_kernel_motorola_msm-4.14), branch `erofs`).
- **Branch & variants**: Sole active branch **`erofs`** with **2 variants**:
  - **`debloat`** (default): EROFS + **Core-only** official crDroid NikGapps (`AppSet/Core/`: Play Services, Play Store, GSF, Calendar/Contacts Sync — standard paths so Play Store updates survive OTAs) with bloat removed.
  - **`vanilla`** *(opt-in: `WITH_VANILLA=1` / TUI `[a]`)*: EROFS + full crDroid, no GApps.
- **Working**: Boots clean, RIL/calls/VoLTE/mobile data, Wi-Fi, Hotspot/USB tethering/VPN, Bluetooth/A2DP, NFC, fingerprint (`ets`/`fpc`), 4 cameras, 47 sensors, Dolby Atmos, USB/MTP, Play Integrity spoofing, in-repo OTA (`debloat` / `vanilla` / `test`).
- **Key EROFS & runtime tuning**:
  - **EROFS (`4K` pcluster + `lz4hc,12`)**: Eliminates 256 KiB random-read decompression amplification on eMMC 5.1; `fstab.qcom` mounts `/system` and `/vendor` with `ro,cache_strategy=readahead,nouser_xattr`; kernel defaults to `EROFS_ZIP_CACHE_READAHEAD`, `max_sync_decompress_pages=8` (32 KiB), and `CONFIG_EROFS_FS_POSIX_ACL` disabled; `mmcblk0` runs with `read_ahead_kb=128`, `iostats=0`, and `rq_affinity=2`.
  - **Memory, graphics & Widevine**: `2.5 GiB` LZ4 `zram0` (`CONFIG_ZRAM_DEDUP` disabled, `page-cluster=0`, `min_free_kbytes=16384`), `lmkd` PSI (`70`/`700` ms) + heaviest-task kill, app freezer enabled, SurfaceFlinger client composition cache enabled, compact USAP pool (`1`–`2`), and `CONFIG_QCOM_SMCINVOKE=y` for Widevine L1.
  - **Kernel 4.14 & hardware fixes**: `dumpstate` `pidfd_open(2)` `ENOSYS` `waitpid` fallback, kernel IPA SSR `BUG()` panic guards (`ipa.c` & `ipa_nat.c`) with `vendor.ipacm` active, Dolby Atmos (`dms@2.0-service` SELinux callbacks + 4-part `DaxUI.apk` fix), About Phone maintainer name, Launcher3 resource guard, and rejected vendor props moved to `PRODUCT_PRODUCT_PROPERTIES`.

## Documentation

- [`docs/GUIDE.md`](docs/GUIDE.md) — End-to-end build, TUI, VM pipeline, Drive backup, flashing, and release guide
- [`docs/OPTIMIZATION.md`](docs/OPTIMIZATION.md) — Memory, thermal, scheduler, and security hardening spec
- [`docs/BUGREPORT.md`](docs/BUGREPORT.md) — Device bugreport audit summary and verified fixes
- [`docs/TODO.md`](docs/TODO.md) — Active open items and remaining bugs from the 2026-12-21 deep scan
- [`docs/REMAINING_LOCAL_PATCHES.md`](docs/REMAINING_LOCAL_PATCHES.md) — Pending device-tree cleanups
- [`docs/XDA.md`](docs/XDA.md) — XDA release post template
- [`CHANGELOG.md`](CHANGELOG.md) — Per-build changelog (also parsed for GitHub release notes)

---

## Mainline Linux 7.4 Branch (`mainline`)

Alongside the daily-driver `erofs` branch (kernel `4.14`), the `mainline` branch builds **crDroid 13.2 (Android 17) on mainline Linux 7.4** (`doha-mainline` + open-source `qcom-open-daemons` Rust HALs, built on top of Christiaan's `p1265-alpha`):

- **Highlights added on top of upstream:** safe 1.5 A PMI632 wall charging, full Dual-SIM (DSDS) + Jio Slot 2 VoLTE/IMS, Indian carrier short codes (`198`/`199`/`121`/`1909`, emergency blocked), hotspot `rp_filter` fix, NFC recovery, 32-bit `CONFIG_COMPAT`/`DOHA_32BIT`, `MMC_CRYPTO`/`DOHA_FBE=sw`, Widevine & VoWiFi hooks, EROFS `lz4hc,12` 4K + instant-boot LITTLE-core AOT tuning, `lineage-libperfmgr` Power HAL, NikGapps Core verification, S5K2X5/S5KGM1 camera `.ko` builds, and `skin-thermal`/GNSS/vibrator/`radio-hal` fixes.
- **Fast E2B Kernel Builds & RAM-Only Hardware Test:** `tools/e2b_kernel.py` builds Linux 7.4 test boot images in an E2B sandbox with step-level resume, live `doha-mainline` sync, and `boot-latest` / `pull-pstore` helpers (verified on real hardware: 3/3 LCDB DPMS blank cycles, `stresstest: PASS` `workers=4/4`, `mem_errs=0`, `32.2 °C -> 41.6 °C`).
- **Safety & Observability:** VM auto-delete is strictly opt-in (`NO_DELETE=1` default) with 15m idle auto-pause + 10h GCP Cloud Scheduler safety reap, and all TUI/build logs highlight active `[COMMIT]` and `[MANIFEST]` revisions.
