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

## Still Optional / Pending
### 1. Sensor Config Build-Time Copy & Rejected Vendor Props (Cosmetic)
- Copy `/vendor/etc/sensors/config-doha/*` into `$(TARGET_COPY_OUT_VENDOR)/etc/sensors/config/`
  at build time in `device/motorola/amogus_doha/device.mk` and remove the runtime
  `mount --bind` in `device/motorola/amogus/rootdir/vendor/bin/init.amogus.sh`
  (avoids granting `sys_admin` to `amogus-sh`, which violates AOSP `neverallow`).
- Move these 5 rejected vendor props out of `device/motorola/common/common-prop.mk`
  (plus `persist.demo.hdmirotationlock`) into `PRODUCT_SYSTEM_PROPERTIES` or
  `PRODUCT_PRODUCT_PROPERTIES`:
  - `bluetooth.profile.tbs.server.enabled`
  - `bluetooth.profile.vc.server.enabled`
  - `ro.lmk.threshold_decay`
  - `ril.subscription.types`
  - `persist.data.qmi.adb_logmask`
  - `persist.demo.hdmirotationlock`
