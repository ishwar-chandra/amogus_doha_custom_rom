# crDroid 13.2 (Android 17) — Moto G8 Plus (`amogus_doha`)

Unofficial **crDroid 13.2 (Android 17)** build kit for the **Motorola Moto G8 Plus** (`doha`, XT2019-1/2, Snapdragon 665 / SM6125 `trinket`, 4 GB RAM, eMMC 5.1), maintained by **Ishwar Chandra** ([@ishwar-chandra](https://github.com/ishwar-chandra)).

The device tree and vendor blobs come from the community `doha` port (Aldair402 / moto-common). This repo holds the pinned manifest, the 32-patch set that makes it build, boot, and run smoothly on Android 17 + kernel `4.14.357-openela+`, the in-repo OTA feeds, and the GCP/TUI automation tooling.

## Repository layout

| Path | Purpose |
| --- | --- |
| `default.xml`, `snippets/` | crDroid 17.0 manifest + pinned `doha` projects (`snippets/doha.xml`) + crDroid overrides (`snippets/crdroid.xml`) |
| `patches/` | 32 project patches (`patches/<project path>.patch`) applied automatically by `build.sh` |
| `build.sh` | Syncs sources (`--force-sync`), auto-heals interrupted clang syncs, applies patches, and builds the ROM |
| `tools/tui.py` | Zero-dependency 20/80 interactive terminal UI for all 27 VM, pipeline, build, log, OTA, Drive backup, ADB, and Git actions |
| `tools/gcp-build.sh` | GCP VM lifecycle, single/dual builds, unattended VM-side `tmux` `pipeline`, clean/raw log streaming, GitHub Release & OTA |
| `tools/drive-backup.sh` | Incremental Google Drive `restic` backup/restore/reset of `.repo` + `ccache` + encrypted passphrase recovery |
| `tools/perf-audit.sh`, `tools/bugreport-scan.py` | On-device ADB performance/hardening audit and automated bugreport analyzer |
| `ota/` | In-repo OTA JSON feeds and changelogs (`ota/test/`, `ota/debloat/`, `ota/vanilla/`) |
| `docs/` | Step-by-step guide, optimization spec, bugreport tracker, open TODOs, and XDA post template |

## Quick start

Launch the interactive TUI (recommended — covers every command with built-in guides and inline right-pane streaming):

```sh
./tools/tui.py
```

Or use the CLI directly:

```sh
# 1. Provision & prepare a GCP build VM (12 vCPU, 48 GB RAM, 2x 375 GB local NVMe)
tools/gcp-build.sh create && tools/gcp-build.sh setup

# 2. Optional: restore .repo + ccache from Google Drive (~45 GB) to skip the 9h cold build
tools/drive-backup.sh restore

# 3. Run the 100% unattended VM-side full pipeline in tmux 'pipeline'
#    (Debloat + Vanilla EROFS user builds -> GitHub Release -> both OTAs -> Drive backup -> auto VM delete)
#    Safe to close your laptop right after it starts.
tools/gcp-build.sh pipeline

# 4. Monitor anytime (clean filtered logs or full raw logs)
tools/gcp-build.sh pipeline-logs
tools/gcp-build.sh logs          # clean formatted build log
tools/gcp-build.sh logs --full   # full raw ~/build.log as-is
```

For local Docker/native builds, flashing steps, GApps, Magisk, and troubleshooting, see [`docs/GUIDE.md`](docs/GUIDE.md).

## Current status

- **Base**: crDroid 13.2 (`17.0` / Android 17), kernel `4.14.357-openela+` ([`ishwar-chandra/android_kernel_motorola_msm-4.14`](https://github.com/ishwar-chandra/android_kernel_motorola_msm-4.14), branch `erofs`).
- **Working**: Boots clean, RIL/calls/VoLTE/mobile data, Wi-Fi, Bluetooth/A2DP, NFC, fingerprint (`ets`/`fpc`), camera, sensors, Dolby Atmos, USB/MTP, Play Integrity spoofing, in-repo OTA (`debloat` / `vanilla` / `test`).
- **Key fixes in `patches/` (32 patches)**:
  - **Kernel 4.14 compatibility**: `dumpstate` `pidfd_open(2)` `ENOSYS` `waitpid` fallback, kernel IPA SSR `BUG()` panic guards (`ipa.c` & `ipa_nat.c`) with `vendor.ipacm` kept active for internet/hotspot/USB tethering, BPF/PSI/cgroup-freezer/zram/connmark/SYN-cookies config.
  - **Performance, memory & hardening**: `45°C` thermal skin ceiling, `lmkd` PSI (`70`/`700` ms) + heaviest-task kill, app freezer enabled, `zram0` lz4 with `page-cluster=0` and `min_free_kbytes=16384`, `ro.adb.secure=1`, `perfetto_boottrace=false`, `0.5x` default animations.
  - **Hardware & UI**: Dolby Atmos (`dms@2.0-service` SELinux callbacks + 4-part `DaxUI.apk` power-button & live icon fix), About Phone maintainer name, Launcher3 `widget_internal_focus_bg` resource guard, `init.aospa.perf.common.sh` missing-MDSS IRQ fix, SELinux policies, crDroid `system/security` + `external/rust/crates/openssl` manifest tracking.

## Documentation

- [`docs/GUIDE.md`](docs/GUIDE.md) — End-to-end build, TUI, VM pipeline, Drive backup, flashing, and release guide
- [`docs/OPTIMIZATION.md`](docs/OPTIMIZATION.md) — Shipped memory, thermal, scheduler, and security hardening spec
- [`docs/BUGREPORT.md`](docs/BUGREPORT.md) — Device bugreport audit summary and verified fixes
- [`docs/TODO.md`](docs/TODO.md) — Active open items and next verification steps
- [`CHANGELOG.md`](CHANGELOG.md) — Per-build changelog (also parsed for GitHub release notes)
