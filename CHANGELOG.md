# Changelog

Unofficial crDroid 13.2 (Android 17) for the Motorola Moto G8 Plus (`doha`,
in-tree device `amogus_doha`), maintained by **Ishwar Chandra**
([@ishwar-chandra](https://github.com/ishwar-chandra)). One section per build;
the date in the heading is what `tools/cloud.sh release` matches to fill the
GitHub release notes.

## 2027-01-02 (Mainline Linux 7.4 Pre-Release)

Experimental crDroid 13.2 (Android 17) on **mainline Linux 7.4** (`doha-mainline` on top of Christiaan's `p1265-alpha`) with open-source Rust HALs (`qcom-open-daemons`), E2B kernel build backend, and real-hardware RAM-boot verification.

- **Base Mainline Port (Christiaan `p1265-alpha`).** Linux 7.4 SM6125 bringup, Tianma/Himax panel auto-detection, DRM/KMS display & PMI632 LCDB rails, Mesa Adreno GPU, touch boost & `schedutil` CPUfreq, CS35L41/CS48L32 audio & headphone jack, open Rust HALs (single-SIM radio/VoLTE/GNSS/thermal/vibrator), Wi-Fi 2.4/5 GHz, Bluetooth, USB/ADB/MTP, flashlight, `libcamera` front/rear, FPC1020 fingerprint, rotation/proximity/light sensors, and RAM-only diagnostic initramfs.
- **Charging, Hotspot, NFC & Kernel Readiness (`doha-mainline`).** Enabled safe 1.5 A PMI632 wall charging by default on Android builds, relaxed `rp_filter` for hotspot/tethering routing, added `ro.vendor.nfc.recovery=true`, enabled `CONFIG_COMPAT` + `DOHA_32BIT` for 32-bit apps, added `CONFIG_MMC_CRYPTO` + `DOHA_FBE=sw` software encryption toggle (dropped unknown `CONFIG_QCOM_ICE`), and wired `DOHA_WIDEVINE` / `DOHA_VOWIFI` hooks.
- **Dual-SIM (DSDS), Jio Slot 2 VoLTE/IMS & HAL Fixes (`qcom-open-daemons`).** Wired `/slot2` AIDL, `PowerVote`, `SlotLayout`, configurable primary slot, and QMI WDS Bind Subscription (`0x00af`) for Jio Slot 2 VoLTE/IMS; allowed verified Indian carrier short codes (`198`, `199`, `121`, `1909`) while keeping emergency numbers strictly blocked; mapped `skin-thermal` to `SKIN`, fixed GNSS state/LOC poll guards, cleared cached vibrator effect ID on `ENODEV`, and silenced `radio-hal` `-D warnings`.
- **EROFS, Instant Boot, Power HAL & crDroid 13.2 Port (`doha-mainline`).** Switched EROFS (`system`, `system_ext`, `product`, `vendor`) to `lz4hc,12` with 4 KiB pcluster, configured instant `verify`-only first boot with background LITTLE-core (`0–3`) `speed-profile` AOT, 16 MiB odex/vdex madvise, USAP pool `1–2`, and precompiled UI apps (`SystemUI`, `Launcher3QuickStep`, `Settings`, `TeleService`); switched Power HAL to `android.hardware.power-service.lineage-libperfmgr`, added `DOHA_NIKGAPPS=1` check, integrated clean-room S5K2X5/S5KGM1 camera `.ko` builds, and rebased crDroid 13.2 fingerprint lockout & init/SMS guards.
- **RAM-Only Stress Test & Hardware Verification (`doha-mainline`, `tools/e2b_kernel.py`).** Added `doha.stresstest=1` (4-core CPU + 64 MiB DRAM + thermal check with `nolibc` `readdir_r` fix). Verified on real Moto G8 Plus (`Tianma FT8719`, Linux `7.4.0-doha+`): 3/3 DPMS/LCDB blank cycles passed and `stresstest: PASS` (`workers=4/4`, `mem=64M`, `mem_errs=0`, `32.2 °C -> 41.6 °C`).
- **Build Kit, TUI & VM Lifecycle (`tools/studio.py`, `tools/cloud.sh`, `tools/e2b_kernel.py`, `build-mainline.sh`, `build.sh`).** Added E2B sandbox mainline kernel backend with step-level resume and automatic `doha-mainline` sync on resume; made VM auto-delete strictly opt-in across all pipelines with 15m idle auto-pause + 10h GCP Cloud Scheduler one-shot auto-delete; added `[COMMIT]` / `[MANIFEST]` revision highlighting across TUI Clean logs, Full Raw logs, and pinned header badges.

## 2026-12-22

EROFS performance tuning, Core-only NikGapps, Widevine L1 kernel support, and
deep bugreport fixes (`bugreport-doha-CP2A.260605.016-2026-12-21-16-07-13.zip`).

- **DSDS 4G/LTE default network fix (`amogus.patch`, `amogus_doha.patch`).**
  Switched `ro.telephony.default_network` from `10,10` (Global/CDMA+EvDo) to
  `9,9` (`LTE/GSM/WCDMA`) and dropped legacy CDMA `ril.subscription.types=NV,RUIM`
  to eliminate wasted CDMA scan cycles and DSDS LTE attach stalls on GSM/LTE-only
  `doha`.
- **Kernel `erofs` branch (`ishwar-chandra/android_kernel_motorola_msm-4.14` `028d4bebc`).**
  Branched `erofs` from `beta` and pinned it in `snippets/doha.xml`. Switched
  default EROFS `cache_strategy` from `READAROUND` to `READAHEAD` (eliminates
  4K double-caching on 3.5 GB usable RAM), raised `max_sync_decompress_pages`
  from `3` to `8` (32 KiB synchronous decompression), and disabled unused
  `CONFIG_EROFS_FS_POSIX_ACL`.
- **EROFS image & eMMC 5.1 queue tuning (`amogus.patch`).** Lowered
  `BOARD_EROFS_PCLUSTER_SIZE` from `262144` to `4096` (eliminating 64×
  random-read decompression amplification) and upgraded `BOARD_EROFS_COMPRESSOR`
  to `lz4hc,12`. Updated `fstab.qcom` `/system` and `/vendor` EROFS mount flags
  to `ro,cache_strategy=readahead,nouser_xattr`, kept `mmcblk0` `iostats=0`, and
  set `rq_affinity=2` after `sys.boot_completed=1`.
- **Core-only NikGapps (`tools/studio.py`).** Filtered `--extract-nikgapps` to
  `AppSet/Core/` by default (GMS, Play Store, GSF, Calendar & Contacts Sync) and
  dropped the `NikGapps_` module prefix so Play Store updates survive dirty
  flashes and OTAs.
- **Memory, graphics & Widevine L1 (`amogus_doha.patch`, `amogus.patch`, `msm-4.14.patch`).**
  Disabled `CONFIG_ZRAM_DEDUP` and tuned `zram0` from 4 GiB to 2.5 GiB
  (`DEFAULT_ZRAM_MB=2560` in `build.sh`/`tools/device.sh`). Moved LMKD PSI
  (`70`/`700` ms), app freezer, SurfaceFlinger client composition cache
  (`disable_client_composition_cache=0`), and compact USAP pool (`1`–`2`) to
  `PRODUCT_PRODUCT_PROPERTIES` so they override `/system` and `/vendor` defaults.
  Enabled `CONFIG_QCOM_SMCINVOKE=y` for Widevine L1 (`/dev/smcinvoke`).
- **SELinux & vendor prop fixes (`amogus_doha.patch`).** Replaced
  `neverallow`-violating `amogus-sh` `sys_admin`/`mounton` rules in
  `doha_fixes.te` with `dontaudit`, and moved 5 valid rejected vendor props
  (`bluetooth.profile.tbs.server.enabled`, `bluetooth.profile.vc.server.enabled`,
  `ril.subscription.types`, `persist.demo.hdmirotationlock`,
  `persist.data.qmi.adb_logmask`) into `PRODUCT_PRODUCT_PROPERTIES`.
- **Debloat, privacy & UX defaults (`targets.patch`, `amogus_doha.patch`, `frameworks/base.patch`, `Settings.patch`).**
  Removed 8 extra unused apps (`MusicFX`, `Jelly`, `BasicDreams`, `PhotoTable`,
  `EasterEgg`, `BookmarkProvider`, `BluetoothMidiService`, `Tag`) while keeping
  all Print services and optional apps. Disabled `perfetto` (`persist.traced.enable=0`)
  and Android Privacy Sandbox / AdServices kill switches, set Cloudflare Private
  DNS (`one.one.one.one`) as the clean-install default, and changed default
  animation scales from `1.0x` to `0.5x`.
- **Updater & build kit (`Updater.patch`, `vendor/lineage.patch`, `tools/cloud.sh`, `tools/studio.py`).**
  Formatted OTA `doha_changelog.txt` as clean unwrapped plain text for the
  Updater "What's new" card and pointed "Show complete changelog" to GitHub's
  rendered `CHANGELOG.md`. Rebased `Updater.patch` and `vendor/lineage.patch`
  for upstream crDroid 17.0, disabled `vanilla` by default (opt-in via
  `WITH_VANILLA=1` / TUI `[a]`), sped up Drive `restic` backups/restores, and
  added fail-fast tmux detection in `tools/cloud.sh`.
- **Docs & backlog.** Updated `README.md`, `docs/GUIDE.md`, `docs/XDA.md`,
  `docs/TODO.md`, and `docs/REMAINING_LOCAL_PATCHES.md` to match the current
  `erofs` branch, `tools/studio.py`/`cloud.sh`/`device.sh` CLI, and remaining
  tracked bugs (`aconfigd`, `imsrcsd` `RefBase`, `time_daemon`, `SubSettings` ANRs).

## 2026-12-19

Fixes from the 2026-12-18 build bugreport (`bugreport-doha-CP2A.260605.016-2026-12-19-03-26-34.zip`).

- **Internet, Hotspot, USB Tethering, VPN & Settings ANRs (`init.amogus.rc`).** Removed
  the `stop vendor.ipacm` and `stop vendor.ipacm-diag` triggers (which deadlocked
  `OffloadHalHidlImpl` and `"android.tethering"`, breaking Hotspot/USB tethering
  and causing 3x Settings ANRs) and removed `net.ipv4.conf.all.rp_filter=1`
  (which broke Android multi-table policy routing for VPNs and tethering). Kernel
  IPA SSR guards in `ipa.c` and `ipa_nat.c` remain active.
- **UI responsiveness & memory pressure (`init.amogus.rc`, `amogus_defconfig`).**
  Reverted `vm.min_free_kbytes` from `32768` back to `16384`, removed the
  `schedutil` rate-limit overrides, and dropped `CONFIG_SLAB_FREELIST_RANDOM`,
  `CONFIG_SLAB_FREELIST_HARDENED`, and `CONFIG_HARDENED_USERCOPY` to eliminate
  `kswapd0` thrashing and LMKD kills while keeping zero-overhead hardening and
  `page-cluster=0`.
- **Dolby Atmos in-app power button & live icon repaint (`dolby/DaxUI.apk`).**
  Replaced the old 1-instruction NOP workaround with a proper 4-part smali fix:
  restored `MainActivity.dsPowerChanged()` OFF branch so the power icon repaints
  live, moved `mPowerOffLayout` into `R.id.containerView` (below the toolbar),
  raised `MainActivity` `DolbyAudioEffect` priority to `1` so Quick Settings
  tile usage no longer locks out `hasControl()`, and made `FragPower.onClick()`
  update the UI immediately after `setDsOn()`.
- **Device maintainer name in About Phone (`crDroidSettings.patch`).** Set
  `build_maintainer_unofficial` to `Ishwar Chandra (@ishwar-chandra)` so About
  Phone displays the maintainer name on unofficial builds.
- **Dolby Atmos HAL crash loop (`sepolicy/vendor/dolby.te`).** Added missing
  reverse `binder_call(hal_dms_default, platform_app)` and
  `binder_call(hal_dms_default, platform_app_36)` rules to stop `dms@2.0-service`
  `SIGABRT` crashes.
- **SELinux & `vendor_init` cleanup (`doha_fixes.te`, `init.amogus.rc`).**
  Silenced `vendor_ims`, `vendor_sensors_qti`, and `vendor_hal_rcsservice`
  `vendor_diag_device` audit spam via `dontaudit`, and removed 4 Treble-denied
  `vendor_init` sysctl writes already handled by AOSP `init.rc`.
- **Build tooling (`tools/gcp-build.sh`).** Fixed misplaced `validate)` case arm
  so `setup`/`build`/`pipeline` dispatch properly.

## 2026-12-18

Fixes from the 2026-12-18 bugreport (`bugreport-doha-CP2A.260605.016-2026-12-18-00-34-52.zip`,
captured on the 2026-12-09 build after a `kernel_panic` reboot during USB tethering).

- **Kernel IPA SSR `BUG()` guard (`ipa.c`).** Replaced both `BUG()` calls in
  `ipa3_q6_pre_shutdown_cleanup()` (`drivers/platform/msm/ipa/ipa_v3/ipa.c` in
  `patches/kernel/motorola/msm-4.14.patch`) with `WARN_ON_ONCE(1)`,
  `IPA_ACTIVE_CLIENTS_DEC_SIMPLE()`, and an early `return` so a stalled Q6/IPA
  never hard-panics the kernel. Also stopped orphaned `vendor.ipacm-diag`
  alongside `vendor.ipacm`.
- **`dumpstate` kernel-4.14 `pidfd_open` `ENOSYS` fallback.** Added
  `patches/frameworks/native.patch` (`cmds/dumpstate/DumpstateUtil.cpp`) so
  `waitpid_with_timeout()` falls back to `waitpid(..., WNOHANG)` polling when
  `pidfd_open(2)` returns `ENOSYS`, eliminating bugreport `could not kill command
  ... even with SIGKILL` failures.
- **Post-boot `schedutil` & `init.aospa.perf.common.sh` fixes.** Moved
  `schedutil` rate-limit writes in `init.amogus.rc` from `sys.boot_completed=1`
  to `vendor.post_boot.parsed=1` so `init.qcom.post_boot.sh` no longer resets
  `up_rate_limit_us` back to `0`. Fixed `write_irq_affinity()` in
  `device/qcom/common/vendor/init/init.aospa.perf.common.sh` so missing legacy
  `MDSS` IRQs on `doha` don't cause the script to exit `1`.
- **Interactive Terminal UI (`tools/tui.py`).** Added a zero-dependency
  `curses` TUI covering all 27 VM, build, release/OTA, Google Drive restic
  backup, ADB audit, bugreport scan, and Git actions in a 20/80 split layout
  with semantic color-coding, live `/` filtering, inline right-pane command
  and log streaming (`Start Build`, `Watch Build Logs`, `Backup/Restore`,
  `Status`, etc.), right-pane-only mouse drag-select copy, and clickable
  `[ Copy All ]` / `[ Full Raw | Clean ]` / `[ Zoom ]` / `[ ✕ ]` controls.
- **Unattended VM-side `pipeline` (`tools/gcp-build.sh pipeline`).** Runs
  both Standard + Debloat `user` builds, GitHub Release, both OTA feeds,
  incremental Google Drive `restic` backup, and optional VM self-delete
  inside VM `tmux 'pipeline'` without requiring the workstation to stay on.
- **Manifest & build-kit updates.** Tracked `crdroidandroid/android_system_security`
  and `crdroidandroid/android_external_rust_crates_openssl` in `default.xml` and
  `snippets/crdroid.xml`; added clang prebuilts sync auto-heal in `build.sh`;
  added `--test`/`--release`/`stop` and `SYNC_JOBS=4` default in
  `tools/gcp-build.sh`; added Drive passphrase backup/auto-recovery, `reset`,
  and `--latest 1` in `tools/drive-backup.sh`.
- **Legacy IPA hardware tether offload disabled (`vendor.ipacm`).** Active
  HIDL 1.0 tether offload (`tetheroffload.control@1.0`) under Android 17
  triggered modem IPA asserts (`ipa_hal.c:2393`, `IRQ_STTS: 0x01812080`)
  followed by a kernel panic in `ipa3_q6_pre_shutdown_cleanup`. Stopped
  `vendor.ipacm` via `init.amogus.rc` (`patches/device/motorola/amogus.patch`)
  so tethering falls back cleanly to software forwarding.
- **Dolby Atmos (`daxService`) SELinux fixed for Android 17 `platform_app_36`.**
  Because `DaxUI-patched` and `daxService` are re-signed with the platform key
  and target SDK ≤ 36, Android 17 runs them in `platform_app_36` rather than
  `priv_app_36`, causing 101 `hal_dms_hwservice` `find` denials and
  `NoSuchElementException`. Added `device/motorola/amogus_doha/sepolicy/vendor/dolby.te`
  via `patches/device/motorola/amogus_doha.patch` granting `platform_app` and
  `platform_app_36` access to `hal_dms_hwservice` and `binder_call` to
  `hal_dms_default`.
- **Netfilter `CONNMARK` enabled in kernel defconfig.** `iptables`/`ip6tables`
  logged `Extension CONNMARK is not supported` on every tethering/netd rule
  update. Enabled `CONFIG_NETFILTER_XT_CONNMARK`,
  `CONFIG_NETFILTER_XT_TARGET_CONNMARK`, and `CONFIG_NETFILTER_XT_MATCH_CONNMARK`
  in `patches/kernel/motorola/msm-4.14.patch`.
- **Location daemon (`vendor_location`) sensor service access restored.**
  Removing `location_slim_daemon.te` from `device/qcom/common` left
  `vendor_location` denied `find` on `fwk_sensor_service`. Added
  `sepolicy/vendor/vendor_location.te` in `patches/device/motorola/amogus_doha.patch`.
- **Persist partition block device labeled and SELinux noise cleaned up.**
  Labeled `/dev/block/platform/soc/4744000.sdhci/by-name/persist` as
  `persist_block_device` (`patches/device/motorola/amogus.patch`) so `e2fsck`
  on `/mnt/product/persist` succeeds. Added `set_prop(vendor_init, vendor_cnd_prop)`
  (`patches/device/qcom/common.patch`), `vendor_hw_touch_prop` + `proc_cmdline`
  read for `vendor_moto_init_shell`, `vendor_soc_name_prop` read for
  `hal_health_default`, and `dontaudit` rules for harmless `installd`,
  `dumpstate`, and `gpuservice` (`fs_bpf`) probes
  (`patches/device/motorola/amogus_doha.patch`, `patches/system/sepolicy.patch`).

- **Thermal skin throttling threshold raised from 40 °C to 45 °C.**
  `dumpsys thermalservice` in Capture K showed `skin` (`xo_therm`) hitting
  46.34 °C (`Thermal Status: 3`, `SEVERE`) while battery was 38.5 °C. Raised
  the default `SKIN_THROTTLE_C` in `build.sh` from `40` to `45`.
- **Build kit efficiency & hygiene improvements.** `build.sh` now checks
  `snippets/` alongside `default.xml` for uncommitted changes, caches
  per-project patch hashes and `worktree_id` trees to avoid hashing/scanning
  unchanged repos twice, sets `ccache` `hash_dir=false` for cross-path cache
  hits, auto-runs `mka installclean` when `DEBLOAT` flips, and uses
  `cp --reflink=auto` for artifact copies. Fixed a stray trailing-space line
  in `patches/vendor/qcom/opensource/media/sm8150.patch` (`media_codecs.xml`
  hunk count) and added `diagnostics` detectors (`Thermal Status >= 2`,
  `vendor_init` prop rejections, `dumpstate` `SIGKILL` failures) to
  `tools/bugreport-scan.py`.

- **DRY script consolidation (`tools/lib.sh`, `gcp-build.sh build-both`).**
  Extracted duplicated tuning defaults (`DEFAULT_SKIN_THROTTLE_C=45`,
  `DEFAULT_READAHEAD_KB=128`, `DEFAULT_ZRAM_MB=4096`), ANSI colors,
  `pass`/`warn`/`fail`/`skip`/`info`/`head2` check reporters, `die`, ADB
  helpers, and `gcloud_`/`instance_status` into one shared Bash library
  (`tools/lib.sh`) sourced by `build.sh` and `tools/*.sh`—fixing a silent
  `SKIN_THROTTLE_C` default drift between `build.sh` and `tools/perf-audit.sh`.
  Folded the redundant `tools/gcp-build-both.sh` wrapper into
  `tools/gcp-build.sh build-both` and disabled Python bytecode emission
  (`sys.dont_write_bytecode = True`) in `bugreport-scan.py`/`logfmt.py`.

- **Release/test variant defaults (`--release` / `--test`).** Added shared
  `resolve_build_variant()` in `tools/lib.sh` used by both `build.sh` and
  `tools/gcp-build.sh`: `--release` / `RELEASE=1` (and `gcp-build.sh build-both`)
  always builds `VARIANT=user` and rejects `DEV_BUILD=1`/`ADB_KEY`; `--test` /
  `TEST=1` / `OTA_CHANNEL=test` defaults to `VARIANT=userdebug`.
- **Responsiveness, memory & GrapheneOS-inspired privacy hardening.** Set
  `vm.page-cluster=0`, `schedutil` rate limits (`500`/`10000` µs), `lmkd` PSI
  thresholds (`70`/`700` ms, `kill_heaviest_task=true`), and `cached_apps_freezer`
  (`patches/device/motorola/amogus.patch`, `amogus_doha.patch`). Added 4.14
  kernel hardening (`SLAB_FREELIST_RANDOM`, `SLAB_FREELIST_HARDENED`,
  `HARDENED_USERCOPY`, `SECURITY_YAMA`, `SYN_COOKIES`), `sysctl` hardening
  (`kptr_restrict=2`, `dmesg_restrict=1`, `perf_event_paranoid=2`,
  `unprivileged_bpf_disabled=1`, `tcp_timestamps=0`, `rp_filter=1`,
  `accept/send_redirects=0`, IPv6 `use_tempaddr=2`), and disabled boottrace /
  auto crash-upload props.

- **In-repo OTA feeds (`ota/`).** Merged the separate `doha-ota` repository
  directly into `ota/{standard,debloat}/` inside `amogus_doha_custom_rom`.
  `patches/packages/apps/Updater.patch` now renders `@OTA_BRANCH@/ota/@UPDATER_CHANNEL@/`,
  and `tools/gcp-build.sh` defaults `OTA_REPO=$GH_REPO` / `OTA_BRANCH=$BRANCH`,
  publishing both `ota/<channel>/doha.json` and `ota/<channel>/doha_changelog.txt`
  directly to the same repository.

Pending local-tree patches (see `docs/REMAINING_LOCAL_PATCHES.md`): replace
`BUG()` in `ipa3_q6_pre_shutdown_cleanup` (`ipa.c:4117`), add a `pidfd_open`
`ENOSYS` fallback in `frameworks/native/cmds/dumpstate/dumpstate.cpp`, move the
remaining 6 rejected vendor properties to system/product props, and switch
`config-doha` sensors from runtime bind-mount to build-time `PRODUCT_COPY_FILES`.
All 2026-12-18 changes are code-fixed and pending on-device verification.

## 2026-12-10 (released)

Fixes from the 2026-12-10 bugreport (first capture on the 2026-12-09 build) and
release housekeeping.

- **Shorter artifact names.** `crDroidAndroid-17.0-<date>-amogus_doha-v13.2`
  repeated the device and version in the zip, every image and the checksum
  file. Artifacts are now `crDroid-doha-<date>[-debloat][-dev][-adbkey].zip`
  with `-boot.img`, `-dtbo.img`, `-vbmeta.img` and `.sha256sum` beside them.
  `build.sh` takes the date from crDroid's own zip name, so the artifact date
  still matches the build date baked into the ROM.
- **MotoActions no longer holds a partial wakelock while the screen is on.**
  `MotoActionsService` acquired `MotoActions:WakeLock` on every
  `ACTION_SCREEN_ON` and released it only on `ACTION_SCREEN_OFF`; the display
  already keeps the device awake, so the lock bought nothing and a missed
  screen-off broadcast could block suspend indefinitely. The capture showed it
  held from boot. Removed in `patches/hardware/motorola/MotoActions.patch`,
  which already carried the `libqsap_shim` disable.
- **Moto extension telephony service reachable.** `vendor_qtelephony` (the
  MotoExt app) was denied `find` on `motoexttelephony` and
  `moto_ext_telephony.registry`, both unlabeled (`default_android_service`).
  Logcat said `MotoExtTM: moto ext telephony registry not ready` and Settings →
  About phone reported `getPrimaryImei` unsupported. One labeled allow in
  `patches/device/qcom/sepolicy.patch`. Device-unverified.
- **Release notes carry a change list.** `release_notes` now copies the
  CHANGELOG section for the tag date into the GitHub release, and the notes name
  the maintainer instead of calling the build "unofficial".

Known issues: the two `gatekeeper@1.0` / `keymaster@4.1` SIGABRTs at shutdown
are vendor HALs deleting their singleton from `sig_handler`; no source project
in this manifest builds them. Shutdown spends the full 10 s budget
(`powerctl_shutdown_time_ms:10040`), mostly `system_server`. P9 EEPROM reads,
P11 Wi-Fi HAL channel query, P13 USB log noise, D6 attestation, D8 RTT, D9 IMEI
and the vendor-only HAL blobs are unchanged. Dolby's DaxUI keeps probing
`hal_dms_hwservice` and is denied by design; daxService drives the HAL.

## 2026-12-08 (unreleased)

Fixes from the 2026-12-04 and 2026-12-08 bugreports (same 2026-11-28 build).

- **Modem SSR no longer stalls the IPA notifier.** A modem firmware assert left
  `ipa3_q6_pre_shutdown_cleanup` waiting on a dead Q6 for the full 20 s and
  beyond. The kernel patch skips those immediate commands while SSR is active,
  and also guards `ipa3_table_dma_cmd`, so `ipacm` can exit. Hung-task and
  workqueue watchdogs are enabled to capture any remaining shutdown blocker.
- **Wi-Fi Display / prop typo restored.** `0061d76` fixed
  `persist.debug.wfd.enable` and dropped `ro.product.bevice`, but `8ac868d`
  regenerated the binary device patch and lost both hunks. Re-added and verified
  with `git apply --check` against the pinned device tree.
- **ADSP close wait bounded.** `fastrpc_file_free` now marks the file closing
  before releasing the DSP process and waits at most 5 s for that kernel invoke;
  a dead ADSP no longer holds shutdown until the reboot monitor. The context is
  leaked rather than freed while the DSP may still own it. Device-unverified.
- **Binder page reserve raised** from 16 MB to 32 MB after the 2026-12-08
  capture still showed one order-0 failure; unverified until the camera+Chrome
  replay is clean.
- **Dolby AC-4/E-AC-3 decoders packaged.** The donor's `libstagefrightdolby`,
  `libdeccfg`, `libstagefright_soft_{ac4,ddp}dec` and
  `media_codecs_dolby_audio.xml` are copied, and the trinket `media_codecs.xml`
  now includes the Dolby fragment. Device-unverified.

Known issues: P9 EEPROM reads still return `-22` after retries (needs the
failing slave identified); P11 Wi-Fi HAL channel query, P13 USB log noise,
D6 attestation, D8 RTT, D9 IMEI and the vendor-only HAL blobs are unchanged.
DaxService still logs a shutdown-time NPE in its prebuilt APK. The new 5 s
ADSP close timeout and the IPA SSR guard are device-unverified.

## 2026-11-28 (released)

Build `crDroidAndroid-17.0-20261128-amogus_doha-v13.1` (standard + debloat,
userdebug; manifest `2719d1f`). The key points cover **everything since the
last published build, `crdroid-20261120-3`**; the 2026-11-27 draft below
details the intermediate build.

### Key points

- **Kernel moved to the fork's `lts` branch** (`def1be59`): 106 commits on
  top of the old `fix` pin, carrying the 4.14.357 OpenELA baseline. The
  kernel patch is rebased onto that tip; the `lts` merge's duplicate
  `POWER_SUPPLY_PROP_ONLINE` case is dropped, the `/proc/cmdline` append is
  bounded together with boot-time scheduler margins, the glink IRQ stays
  enabled without wake arming (the P2 RPM suspend deadlock), and Doze motion
  sensing is off for idle battery.
- **Dolby Atmos replaced and working.** The stock QPIS30.28 port cannot work
  on Android 17 (its 2019 `libswdap` rejects every DAP parameter with `-3`),
  so the ROM now carries the DAX3 3.6 package (`vendor/motorola-dolby`):
  `DaxUI`, `daxService`, the `dms@2.0` HAL and the DAP tuning,
  platform-signed, with the effect registered in the trinket
  `audio_effects.xml`. The in-app power button works too: the vendor APK's
  off-state branch is nop'd (`DaxUI-patched`), so the UI no longer collapses
  into the full-screen image.
- **`frameworks/base` no longer rewrites `INTERACT_ACROSS_USERS_FULL`** -
  platform-signing the Dolby apps grants the signature permission, so the
  `privileged` protection-level change and its privapp allowlist are gone.
- **Boot and system fixes**: pre-reboot dexopt survives symlinked
  `system_ext`/`product` (`art`); the old audio HAL's `-38` frozen-state
  callback is tolerated (`frameworks/av`); 0.5x animations by default; a page
  reserve and malformed-SMS SCTS handling; the Wi-Fi Display prop is fixed;
  OEMCrypto is packaged.
- **Settings and product**: crDroidSettings' Kotlin call is fixed and the
  patch rebased; the `vendor/lineage` debloat patch is rebased onto the
  MatLog block; the stale AudioFX APK is removed by a one-time `installclean`.
- **Build and release**: standard and debloat both build and publish; the
  maintainer `test` OTA channel with `promote` is in place; GitHub release and
  OTA feed automation; `out/` lives on the second disk; the build VM is
  discovered from the gcloud project.
- **Docs**: README/GUIDE/TODO/OPTIMIZATION synced; the P20-P23 fixes and the
  Dolby stack are recorded.

### Known issues

- Dolby AC-4/E-AC-3 decoding is not enabled (the donor's codec libraries and
  `media_codecs_dolby_audio.xml` are not carried).
- Moto-only hooks stay inert without the missing Moto apps: `daxService`
  requests `com.motorola.gamemode.permission.LAUNCH_GAMEMODE` and
  `MotoDolbyV3` requests `com.motorola.permission.ACCESS_CHECKIN`.
- DaxUI's power icon does not repaint live and the button is unreliable in
  practice; the Quick Settings tile remains the reliable toggle
  (`docs/TODO.md`).

### Verified

- The 2026-11-28 build runs the `dms@2.0` HAL and `daxservice`, DaxUI renders
  the presets, and the app's power button flips the DAP effect
  `Disabled`/`Enabled` while music plays (`dumpsys media.audio_policy`), with
  `doOnDapParamUpdate` on every press and the HAL committing its parameter
  sets.

## 2026-11-27 (unreleased)

Build `crDroidAndroid-17.0-20261127-amogus_doha-v13.1` (standard, userdebug;
manifest `46259d0`). Baseline: the last published build, `crdroid-20261120-3`
(no release notes were recorded for it or for any earlier tag).

### Highlights

- **Dolby Atmos** from the stock `QPIS30.28` firmware is now packaged end to
  end: Moto Audio (`MotoDolbyV3`), `daxService`, the DMS HIDL 1.0 HAL,
  `libswdap`/`libdapparamstorage`/`libdlbdsservice`, the Moto framework jars,
  permissions, VINTF entry and SELinux domain. The DAP effect is registered
  with audioserver, so the DSP is actually engaged, not just the UI installed.
- **Kernel moved to the fork's `lts` branch** (`def1be59`): 106 commits on top
  of the previous `fix` pin, carrying the 4.14.357 OpenELA baseline and the
  device fixes merged into `lts`. The kernel patch was rebased on that tip.
- **Build/release tooling**: VM discovery from the gcloud project, formatted
  live build logs, a maintainer test OTA channel, and `out/` on the second
  disk so packaging fits.
- **System fixes**: Wi-Fi Display prop corrected, pre-reboot dexopt no longer
  aborts on symlinked partitions, 0.5x animations by default, a page reserve
  and malformed-SMS SCTS handling, and several crDroidSettings patches
  rebased to keep Settings-core booting.

### Dolby Atmos

- `8ac868d` port the stock QPIS30.28 Dolby stack: `MotoDolbyV3` (Moto Audio),
  `daxService`, `vendor.dolby.hardware.dms@1.0` HIDL service and impl, DMS
  libraries, `libswdap` sound effect, `dax-default.xml`, init service,
  `hal_dms` SELinux policy, Moto addon/motosignature/settings-shared jars and
  permission XMLs, hidden-API whitelist, and the
  `persist.vendor.audio_fx.current=dolby` property.
- `f253d25` package the Dolby APKs as `BUILD_PREBUILT` modules (Android 17
  rejects APKs in `PRODUCT_COPY_FILES`); `daxService` is a privileged app with
  its privapp-permissions whitelist.
- `9ca8e7d` declare the APK's required `com.motorola.frameworks.core.addon`
  uses-library at the module level so Android 17's
  `enforce_uses_libraries` check passes.
- `24db7e5` skip `check_elf_files` for the stock DMS service binary, whose
  `DT_NEEDED` libraries are copied blobs rather than build modules.
- `e466f4b` declare the DMS HAL in a device framework compatibility matrix so
  `check_vintf_all` accepts `vendor.dolby.hardware.dms@1.0::IDms/default`.
- `46259d0` register the `dap` library and effect in the audio HAL's trinket
  `audio_effects.xml` — the file that actually becomes
  `/vendor/etc/audio_effects.xml`; the entries in `device/motorola/common`'s
  rootdir file are only a fallback because the audio HAL copy overrides them.
- AudioFX is filtered out of `PRODUCT_PACKAGES` so the ROM does not ship two
  audio-effect UIs.

> An earlier 2026-11-27 build had the Dolby APKs and service but no `dap`
> registration (the app opened, the DSP never engaged). This changelog and the
> final zip describe the fixed build.

### Dolby runtime fixes (bugreport 2026-11-27 20:21)

The first build with the registered effect crashed on device. The bugreport
showed two independent failures and three policy gaps:

- `com.dolby.daxservice` crashed 956 times in `DaxService.onCreate` with
  `SecurityException: ... requires android.permission.INTERACT_ACROSS_USERS_FULL`;
  the privapp whitelist only granted `INTERACT_ACROSS_USERS` and `MANAGE_USERS`.
  Grant `_FULL`.
- The DMS HAL exited status 1 immediately: `avc: denied { add } for
  interface=android.hidl.base::IBase ... tcontext=hidl_base_hwservice`, so
  `IDms::registerAsService()` failed and logged "Cannot register IDms vendor
  service". Allow `hal_dms_default hidl_base_hwservice:hwservice_manager add`.
- SELinux denied `find` on `hal_dms_hwservice` from `priv_app_36` (daxService)
  and `hal_audio_default` (the audio HAL loading `libswdap`); the
  `hal_client_domain(priv_app/audioserver, hal_dms)` aliases compiled to
  `priv_app_202604`/`audioserver_202604` and did not cover those domains. Add
  both client domains.
- The native `DolbyManagerService` had no `service_contexts` entry; add the
  type and the `hal_dms_default` add / effect+app find rules.
- Create `/data/vendor/dolby` in `on post-fs-data` (before HAL services start),
  not only in `on boot`.
- Moto Audio's 5 crashes were the downstream symptom
  (`content://com.dolby.daxservice.dolbyprovider/3/status` failed while
  daxService was restarting), not a separate UI bug.
- Other bugreport findings are vendor/pre-existing and outside this patch: one
  GNSS fatal signal, gatekeeper/keymaster fatal signals,
  `addFrozenStateChangeCallback returned -38` from the old audio HAL, and
  `motoexttelephony` service denials.


The next device run showed the HAL/effect side fixed (`IDms` registered,
`DAP FULL` loaded) but `daxService` still crashed: on Android 17
`INTERACT_ACROSS_USERS_FULL` is `signature|installer|module|role` (the privapp
whitelist cannot grant it), and SELinux still denied `hal_dms_hwservice` find
for `priv_app_36`/`hal_audio_default`. `patches/frameworks/base.patch` adds
`privileged` to the permission (the app keeps its stock signature, preserving
the DMS/Dolby broadcast relationship), and
`patches/device/motorola/amogus_doha.patch` adds the explicit client rules.
The stale `AudioFX` APK left by incremental builds is now removed
automatically: `build.sh` runs one `mka installclean` when the filtered package
is still staged, then returns to incremental builds.

### art and frameworks/av (2026-11-27 bugreport)

- **`patches/art.patch`** (project `art`): pre-reboot dexopt aborted with
  `Check failed: !OR_RETURN(IsSelfOrParentSymlink(target))
  /mnt/pre_reboot_dexopt/chroot/system_ext/lib` on every OTA; the archive has
  five tombstones (`tombstone_00..04`). The device ships `system_ext` and
  `product` as symlinks inside `/system`; the patch skips the bind mount when
  the target is behind a symlink, which resolves inside the chroot, so dexopt
  sees the same files.
- **`patches/frameworks/av.patch`** (project `frameworks/av`): `AudioFlinger`
  and `AAudioClientTracker` call the optional frozen-state callback; the 4.14
  binder returns `INVALID_OPERATION` (-ENOSYS), 200x as "returned -38". The
  patch ignores exactly that code and still warns on other failures. The call
  is on the client binder, not the audio HAL.
- **Vendor-only findings, not patched** (no source in the manifest, or expected
  on this ROM): `xtra-daemon`/`DgnssNtripSourc` SIGSEGV and
  `gatekeeper@1.0`/`keymaster@4.1` SIGABRT at `QSEECom_shutdown_app` are stock
  blobs that restart; `moto_ext_telephony.registry` needs the stock Moto
  framework; Google service-missing lines mean no GApps; `keystore2`
  attestation fails on the vendor keymaster (TrickyStore + user keybox is the
  route); the vendor supplicant lacks `setBtCoexistenceMode`, and Passpoint
  null-OSU/DHCP logs are network conditions.

### Kernel

- `0baf855` pin the kernel project to `lts` (`def1be59`, ahead 106/behind 0
  against the old `fix` pin). `patches/kernel/motorola/msm-4.14.patch` still
  applies to that tip.
- `9e75983` drop the duplicate `POWER_SUPPLY_PROP_ONLINE` switch case the
  `lts` merge introduced in `qpnp-smb5.c` (clang: duplicate case value); the
  kernel patch was regenerated against `lts`.
- `15f3b03` bound the `/proc/cmdline` append and apply boot-time scheduler
  margins.
- `b66e16d` keep the glink IRQ enabled without wake arming (the P2 RPM suspend
  deadlock fix) and `f213397` move the IRQ changes into the kernel fork.
- `a270fa3` disable Doze motion sensing for idle battery.

### System, device and settings

- `0061d76` fix the Wi-Fi Display property and drop a duplicated prop.
- `3657c62` stop aborting pre-reboot dexopt on symlinked partitions.
- `845c885` ship 0.5x window/transition animations by default.
- `60e0986` keep a page reserve and tolerate malformed SMS SCTS timestamps.
- `b37632d` rebase the `vendor/lineage` debloat patch onto the new MatLog
  block.
- `faa0cfc` package OEMCrypto and remove dead boot work.
- `6ab8fbd`/`eb85ded` fix the crDroidSettings Kotlin call and rebase the patch
  onto the new import block.
- `a270fa3` Doze motion sensing off (battery).
- `6885cb4` ask once per build when Play Integrity needs a keybox;
  `46e85b3`/`442aa9f`/`d8a6d8c` add `integrity-setup.sh`, repair the
  TrickyStore keybox import and correct the bugreport/performance probes.

### Build, release and tooling

- `0e51e82` discover the build VM from the gcloud project instead of a
  hardcoded instance name; `75eba1e` address it as the account that owns the
  build state.
- `7aad242` keep `out/` on the second disk so packaging fits.
- `908f921` build the branch checked out in this repo by default.
- `7807c63` add the maintainer `test` OTA channel and `promote`.
- `2f8c7bd`/`340fb8d`/`ab31424`/`cf4ef83` add the formatted build log view
  (`logs`, wrapping, dedupe, `--full`/`--raw`).
- `a568a14` split Drive backup out of the build chain; `acfcf9e` record the
  Drive OAuth 7-day expiry and test-user trap.
- `a270fa3` and the other device commits above are applied through
  `patches/`, so a clean sync reproduces them.

### Documentation

- `1d37554`/`3c1a6bb` rewrite `AGENTS.md` around the patch pipeline;
  `95a95bf` record the prebuilt uses-library rule and the interrupted-sync
  recovery; `95a76e9`/`00e203e`/`307e8e1`/`03abe9e` record the P20–P23
  fixes; `73edf98` sync README/GUIDE/TODO/OPTIMIZATION with Dolby, logs and
  VM discovery; `441b6e3` pin the docs to `lts`; `fef6cda` documents the
  Dolby build checks.

### Known limitations

- Dolby Atmos is **device-untested**: this changelog records that the effect
  is registered, not that a phone has played processed audio yet. Verify with
  `dumpsys media.audio_flinger | grep -i dap` after flashing.
- Moto-only hooks cannot be restored without the missing Moto apps:
  `daxService` requests `com.motorola.gamemode.permission.LAUNCH_GAMEMODE`
  (Game Mode) and `MotoDolbyV3` requests
  `com.motorola.permission.ACCESS_CHECKIN`; those integrations stay inert.
- The kernel fork's `lts` merge still carries the duplicate case upstream; the
  patch removes it locally until the fork is fixed.

## Previous releases

No release notes were recorded for these tags. `git log <tag>..<next-tag>` is
the only record of what changed.

| Tag | Date |
|---|---|
| `crdroid-20261120-3` | 2026-11-20 |
| `crdroid-20261120-2` | 2026-11-20 |
| `crdroid-20261120` | 2026-11-20 |
| `crdroid-20261118` | 2026-11-18 |
| `v2.0.0` | 2026-11-14 |
| `v1.3.0-test1` | 2026-10-29 |
| `v1.2.1` | 2026-10-25 |
| `v1.2.0` | 2026-10-24 |
| `v1.0.2` | 2026-10-23 |
| `v1.0.1` | 2026-10-23 |
| `v1.0.0` | 2026-09-26 |
