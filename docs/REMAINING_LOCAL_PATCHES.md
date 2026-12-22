# Remaining Local-Tree Patches

## Completed (Now in `patches/`)
- [x] **Kernel IPA SSR Panic Guard** — implemented in `patches/kernel/motorola/msm-4.14.patch`
  (`drivers/platform/msm/ipa/ipa_v3/ipa.c`: replaced both `BUG()` calls in
  `ipa3_q6_pre_shutdown_cleanup()` with `WARN_ON_ONCE(1); IPA_ACTIVE_CLIENTS_DEC_SIMPLE(); return;`).
- [x] **`dumpstate` 4.14 `pidfd_open` `ENOSYS` Fallback** — implemented in
  `patches/frameworks/native.patch` (`cmds/dumpstate/DumpstateUtil.cpp`:
  `waitpid(..., WNOHANG)` polling fallback on `ENOSYS`).
- [x] **Wi-Fi `power_profile.xml` audit** — verified `doha_overlay/res/xml/power_profile.xml`
  values (`wifi.on=0.597`, `wifi.active=41.623`, `wifi.scan=65.088`) are already realistic.
- [x] **Widevine L1 `CONFIG_QCOM_SMCINVOKE=y`** — enabled in `patches/kernel/motorola/msm-4.14.patch`
  (`arch/arm64/configs/vendor/amogus_defconfig`) so `/dev/smcinvoke` is available for `WVCdm` L1.
- [x] **Rejected Vendor Props** — moved `bluetooth.profile.tbs.server.enabled`,
  `bluetooth.profile.vc.server.enabled`, `ril.subscription.types`,
  `persist.demo.hdmirotationlock`, and `persist.data.qmi.adb_logmask` into
  `PRODUCT_PRODUCT_PROPERTIES` in `patches/device/motorola/amogus_doha.patch` (`device.mk`);
  `persist.debug.wfd.enable=1` is already in `PRODUCT_PROPERTY_OVERRIDES`; dropped typo `ro.lmk.threshold_decay`.

## Still Optional / Pending
### 1. Sensor Config Build-Time Copy (Cosmetic)
- Audit `vendor/motorola/amogus*` on the build VM for duplicate filenames in
  `/vendor/etc/sensors/config/`, then copy `/vendor/etc/sensors/config-doha/*` into
  `$(TARGET_COPY_OUT_VENDOR)/etc/sensors/config/` at build time in
  `device/motorola/amogus_doha/device.mk`, remove the runtime `mount --bind` in
  `device/motorola/amogus/rootdir/vendor/bin/init.amogus.sh`, and drop the `amogus-sh`
  `dontaudit` lines in `sepolicy/vendor/doha_fixes.te`.
- See [`docs/TODO.md`](TODO.md) for the full list of remaining bugs tracked from the 2026-12-21 bugreport deep scan.
