# Open TODOs (`amogus_doha` — `erofs` branch)

Historical completed items live in [`CHANGELOG.md`](../CHANGELOG.md) and git history.

## Immediate (next EROFS build & verify)
- [ ] Run first rebuild on `crdroid-build` without `SKIP_SYNC=1` (so `repo` switches `kernel/motorola/msm-4.14` from `beta` to `erofs`) and with `FORCE_INSTALLCLEAN=1` in `build.sh` so stale non-core NikGapps APKs are purged from `out/` and `debloat` compiles cleanly (`vanilla` is disabled by default unless `WITH_VANILLA=1`).
- [ ] Verify Widevine L1 on-device after flashing (`CONFIG_QCOM_SMCINVOKE=y`, `ueventd.qcom.rc` `0660 system drmrpc`, `sepolicy_vndr` `tee_device` label, and `hal_drm_widevine.te` rw rule are all verified in place).
- [ ] Confirm 4K EROFS `pcluster` + 2.5 GiB LZ4 ZRAM + LMKD PSI (`70 ms`) + SF client composition cache + USAP pool resolve `kswapd0` thrashing and UI lag.

## High-Priority Bugs (From 2026-12-21 Bugreport Deep Scan)
- [ ] **`aconfigd` socket daemons exiting at boot (4,336 errors in 13 min)**: `system_aconfigd_socket_service` and `mainline_aconfigd_socket_service` start at ~8.6 s and immediately stop (`init.svc_debug_pid.*` empty), causing `SettingsToPropertiesMapper` to spam `java.io.IOException: No such file or directory` on every `DeviceConfig` change. Capture unfiltered boot `dmesg`/`logcat` around `aconfigd` (disable ratelimiting) to find the exact exit reason.
- [x] **`/vendor/bin/imsrcsd` 32× crash loop (`SIGABRT`/`SIGSEGV`)**: Disabled `vendor.imsrcsservice` in `patches/vendor/motorola/amogus.patch` (`proprietary/vendor/etc/init/imsrcsd.rc`); VoLTE/VoWiFi use `imsqmidaemon`/`imsdatadaemon` and Google Messages uses Jibe RCS.
- [ ] **Missing `time_daemon` (RTC / boot clock drift)**: `init.svc.time_daemon` is absent, causing 12× `QC-time-services: Lib:time_genoff_operation: Connection failed !!` from `system_server` and `rild`, and boot timestamps starting at `04-27` before NITZ/NTP sync. Restore `vendor.time_daemon` binary/rc/sepolicy or check whether `timekeep` is needed.
- [ ] **`com.android.settings.SubSettings` 4× ANR (5 s freeze)**: Main thread deadlocks in `TetherScreen.getTitle()` → `Utils.getTetheringLabel()` → `TetheringManager.getTetherableUsbRegexs()` → `waitForStarted()`. Also investigate `PackageSettings: Couldn't write -1 to /config/sdcardfs/com.android.tethering/appid`.

## Medium-Priority Bugs (SELinux, Media, Telephony & Framework)
- [ ] **Build-time sensor config copy (replace `init.amogus.sh` bind-mount)**: Audit `vendor/motorola/amogus*` on the build VM for overlapping filenames in `/vendor/etc/sensors/config/` vs `config-doha/`, copy `config-doha/*` directly into `$(TARGET_COPY_OUT_VENDOR)/etc/sensors/config/` at build time in `device.mk`, remove the runtime `mount --bind` from `init.amogus.sh`, and drop the `amogus-sh` `dontaudit` rules in `doha_fixes.te`.
- [ ] **`mediacodeclist_generator` SELinux denial on `vendor_sys_video_prop` (7×)**: Expose `vendor_sys_video_prop` via `vendor_public_prop` / `system_vendor_config_prop` in `sepolicy_vndr` (cannot be granted from vendor `.te` directly because `mediacodeclist_generator` is a private coredomain).
- [ ] **Codec2 (`QC2`) video pipeline errors**: Investigate missing `libqc2vppfilter.so` (`QC2Registry: dlopen failed`), `QC2V4l2Driver: Invalid device driver fd:-1` (90×), and `VendorCaps` platform VT/LTR/preprocess query failures (91×).
- [ ] **KeyMint / Play Integrity / TrickyStore path**: Resolve `gmscore_app` / `priv_app` / `untrusted_app` → `hal_keymint_service` denials (7×), `keystore2: Error::Km(-10003)` (`UNIMPLEMENTED`) on attestation key generation, and missing `aidl/trickystore_cert_processor.service` (6×).
- [ ] **Legacy vendor init & `dumpstate` polish**: ~~`qti-testscripts`~~ (fixed in `patches/device/qcom/common.patch`), `fsck.f2fs` → `sysfs` `getattr` (2×), `aflags` / `derive_sdk` / `perfetto` `dumpstate` denials, and `lshal debug -E vendor.qti.gnss@4.3::ILocHidlGnss/gnss_vendor` unkillable hang during bugreports.
- [ ] **Telephony & Framework cleanup**: Investigate `MotoExtTM: motoExtTelephony is null` (6×), `RilRatcheter: Same cell cannot have different RAT Families` (13×), `EmergencyNumberTracker` missing `/data/misc/emergencynumberdb/emergency_number_db`, `LineageHardwareManager` `am_wtf` (`Unable to get LineageHardwareService`) / missing `vendor.lineage.livedisplay`, `droid.launcher3: Invalid resource ID 0x00000000` (13×), and `TransitionChain` warnings (46×).

## Low-Priority / Kernel 4.14 Legacy Gaps
- [ ] **ART CMC GC (`CONFIG_USERFAULTFD`)**: Evaluate backporting/enabling `CONFIG_USERFAULTFD` on 4.14 (`ro.dalvik.vm.enable_uffd_gc` is currently `false`).
- [ ] **4.14 cgroup / BPF gaps**: `/dev/stune/nnapi-hal` hits 4.14 schedtune cgroup cap (`No space left on device`), `uclamp` is unsupported, and `/sys/fs/bpf/dmabuf/prog_dmabufIter_iter_dmabuf` / DMA-BUF heaps are absent (15× `statsd` puller failures). Track as expected 4.14 limitations until mainline bring-up.
