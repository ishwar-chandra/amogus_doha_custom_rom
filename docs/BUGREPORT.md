# Device Bugreport Tracker (`amogus_doha`)

Condensed audit tracker across bugreport captures **A–L** (latest: **Capture L**, `bugreport-doha-CP2A.260605.016-2026-12-19-03-26-34.zip` on the 2026-12-18 build). Full historical logs remain in git history.

## Verified fixes (Captures A–L)

| Area | Symptom | Root cause & fix |
| --- | --- | --- |
| **IPA / Q6 SSR panic** | Kernel panic reboot during USB tethering (`ipa3_q6_pre_shutdown_cleanup`) | Replaced both `BUG()` calls in `drivers/platform/msm/ipa/ipa_v3/ipa.c` with `WARN_ON_ONCE(1)` + client decrement + early return (kernel-only guard; `vendor.ipacm` kept running) |
| **Internet / Tethering / VPN & ANRs** | Internet drops, broken hotspot/USB tethering, 3× Settings ANRs (`OffloadHalHidlImpl` deadlock) | Removed `stop vendor.ipacm` / `vendor.ipacm-diag` and strict `net.ipv4.conf.all.rp_filter=1` from `init.amogus.rc` |
| **UI lag & `kswapd0` thrashing** | Frame drops and LMKD kills on 3.5 GB RAM (`2026-12-18` build) | Reverted `min_free_kbytes` `32768 → 16384`, dropped `schedutil` overrides and heavy SLAB/usercopy defconfig options |
| **Dolby Atmos crash & power toggle** | `dms@2.0-service` `SIGABRT` crash loop; `DaxUI` power button stuck/unresponsive | Added reverse `binder_call(hal_dms_default, platform_app*)` SELinux rules; replaced 1-instruction `DaxUI.apk` NOP with 4-part smali fix (priority, overlay parent, OFF branch, live UI update) |
| **`dumpstate` timeouts** | `could not kill command ... even with SIGKILL` during bugreport capture | Added `ENOSYS` `waitpid(..., WNOHANG)` fallback in `frameworks/native/cmds/dumpstate/DumpstateUtil.cpp` for kernel 4.14 lacking `pidfd_open(2)` |
| **Post-boot IRQ script & `vendor_init` spam** | `init.aospa.perf.common.sh` exited `1`; denied `vendor_init` sysctls & `vendor_diag_device` audit spam | Guarded missing legacy `MDSS` IRQ directory; dropped 4 Treble-denied `vendor_init` sysctls and silenced `vendor_diag_device` probes via `dontaudit` |
| **Launcher3 / Settings / GMS** | Stale `widget_internal_focus_bg` crash, Sidebar crash, `AdvancedProtection` / Nearby Share AppOp / Find My Device sig | Patched in `Launcher3`, `frameworks/base`, and `crDroidSettings`; build verifies `widget_internal_focus_bg` presence |
| **Modem / Suspend / Audio / NFC** | Shutdown notifier timeout, glink/smp2p suspend deadlock, Dolby Atmos, NFC `-ENOTCONN`, A2DP underruns | Fixed in `msm-4.14.patch`, `audio/sm8150.patch`, `hardware/nxp/nfc.patch`, and `device/motorola/*` |
| **SELinux & Memory** | Early boot binder/OOM pressure, missing SELinux rules, pre-reboot dexopt on symlinked `system_ext` | Tuned `lmkd` PSI + freezer + `zram0`; updated `sepolicy` patches and `patches/art.patch` |
| **Manifest / Keystore2** | Missing `android.security.postprocessor-java-source` & `libopenssl` visibility | Tracked `crdroidandroid/android_system_security` and `crdroidandroid/android_external_rust_crates_openssl` in `snippets/crdroid.xml` |

## Remaining non-fatal / vendor-only observations (Capture K)

- **`Abort: Disabling non-boot cpus failed` (995× in `batterystats`)**: Kernel log confirms CPUs 1–7 shut down cleanly; aborts are mid-hotplug modem/IPA wakeups (`IPA_CLIENT_APPS_LAN_CONS`, `smp2p`, `mpm`) — normal on Qualcomm 4.14 vendor blobs, do **not** patch `kernel/cpu.c`.
- **RTC boot jump (`setState is called with an earlier timestamp`)**: One-time clock jump on boot before NITZ/NTP sync.
- **Vendor/app noise**: `SmcInvoke_MinkDescriptor` / `libqc2vppfilter.so` (15×), `RilRatcheter` (22×), and third-party app ANRs (MyJio/Truecaller) — non-blocking.
- **Key attestation (`-10003`)**: Expected on unlocked bootloader with software/spoofed Play Integrity.

## How to scan a new bugreport

```sh
tools/studio.py --bugreport <bugreport.zip>   # or "Scan Bugreport" inside ./tools/studio.py
```
