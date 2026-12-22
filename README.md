# crDroid 13.2 (Android 17) — Moto G8 Plus (`amogus_doha`)

Unofficial **crDroid 13.2 (Android 17)** build kit for the **Motorola Moto G8 Plus** (`doha`, XT2019-1/2, Snapdragon 665 / SM6125 `trinket`, 4 GB RAM / 3.5 GB usable, eMMC 5.1), maintained by **Ishwar Chandra** ([@ishwar-chandra](https://github.com/ishwar-chandra)).

The device tree and vendor blobs come from the community `doha` port (Aldair402 / moto-common). This repo holds the pinned manifest, the 32-patch set that makes it build, boot, and run smoothly on Android 17 + kernel `4.14.357-openela+`, the in-repo OTA feeds (`debloat`, `vanilla`, `test`), and the GCP/TUI automation tooling.

## Repository layout

| Path | Purpose |
| --- | --- |
| `default.xml`, `snippets/` | crDroid 17.0 manifest + pinned `doha` projects (`snippets/doha.xml`, kernel pinned to `erofs`) + crDroid overrides (`snippets/crdroid.xml`) |
| `patches/` | 32 project patches (`patches/<project path>.patch`) applied automatically by `build.sh` |
| `build.sh` | Syncs sources (`--force-sync`), auto-heals interrupted clang syncs, extracts Core-only NikGapps, applies patches, and builds the ROM |
| `tools/studio.py` | Interactive TUI + embedded utilities (`--check-patches`, `--logfmt`, `--bugreport`, `--extract-nikgapps`) |
| `tools/cloud.sh` | GCP VM lifecycle, `debloat`-default builds (`WITH_VANILLA=1` opt-in for `vanilla`), unattended VM-side `tmux` `pipeline`, GitHub Release, OTA, and Google Drive `restic` backup/restore |
| `tools/device.sh` | On-device ADB performance/hardening audit and smoke tests |
| `ota/` | In-repo OTA JSON feeds and changelogs (`ota/debloat/`, `ota/vanilla/`, `ota/test/`) |
| `docs/` | Step-by-step guide, optimization spec, bugreport tracker, open TODOs, and XDA post template |

## Quick start

Launch the interactive TUI (recommended — covers VM, pipeline, build, log, OTA, Drive backup, ADB, and Git actions):

```sh
./tools/studio.py
```

Or use the CLI directly:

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
```

For local Docker/native builds, flashing steps, GApps, Magisk, and troubleshooting, see [`docs/GUIDE.md`](docs/GUIDE.md).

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
