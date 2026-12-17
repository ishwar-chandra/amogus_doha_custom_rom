# Remaining Local-Tree Patches (Require Synced AOSP Sources)

The fixes below modify upstream lines whose exact surrounding context is not
present in the patch-only repository, so generate their hunks directly in your
synced `crdroid/` tree with `git diff` and append them to the corresponding
`patches/*.patch` files:

## 1. Kernel IPA SSR Panic Guard (`patches/kernel/motorola/msm-4.14.patch`)
In `crdroid/kernel/motorola/msm-4.14/drivers/platform/msm/ipa/ipa_v3/ipa.c`,
inside `ipa3_q6_pre_shutdown_cleanup()` (around line 4112–4117):
- Replace `BUG();` after `IPAERR("Failed to redirect exceptions to APPS\n");`
  with `return res;` (or `return -EFAULT;` matching the function's return var).
- Regenerate: `git -C crdroid/kernel/motorola/msm-4.14 diff > patches/kernel/motorola/msm-4.14.patch`

## 2. `dumpstate` 4.14 `pidfd_open` `ENOSYS` Fallback (`patches/frameworks/native.patch`)
In `crdroid/frameworks/native/cmds/dumpstate/dumpstate.cpp`:
- Where `pidfd_open()` is called for child commands, fall back to `kill(pid, sig)`
  + `waitpid()` when `pidfd_open()` returns `-1` with `errno == ENOSYS`.
- Generate: `git -C crdroid/frameworks/native diff > patches/frameworks/native.patch`
  (`build.sh` auto-discovers `patches/frameworks/native.patch`).

## 3. Sensor Config Copy & Remaining 6 Rejected Vendor Props
- Copy `/vendor/etc/sensors/config-doha/*` into `$(TARGET_COPY_OUT_VENDOR)/etc/sensors/config/`
  at build time in `device/motorola/amogus_doha/device.mk` and remove the runtime
  `mount --bind` in `device/motorola/amogus/rootdir/vendor/bin/init.amogus.sh`
  (avoids granting `sys_admin` to `amogus-sh`, which violates AOSP `neverallow`).
- Move these 6 props out of vendor prop files (`build_doha.prop` / `amogus` /
  `common`) into `PRODUCT_SYSTEM_PROPERTIES` or `PRODUCT_PRODUCT_PROPERTIES`:
  - `persist.demo.hdmirotationlock`
  - `ro.lmk.threshold_decay`
  - `persist.data.qmi.adb_logmask`
  - `bluetooth.profile.tbs.server.enabled`
  - `bluetooth.profile.vc.server.enabled`
  - `ril.subscription.types`
