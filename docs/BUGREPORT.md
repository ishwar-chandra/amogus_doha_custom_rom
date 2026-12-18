# Device Bugreport Tracker (`amogus_doha`)

Condensed audit tracker across bugreport captures **A–K** (latest: **Capture K**, `bugreport-doha-CP2A.260605.016-2026-12-18-00-34-52.zip` on the 2026-12-09 build). Full historical logs remain in git history.

## Verified fixes (Captures A–K)

| Area | Symptom | Root cause & fix |
| --- | --- | --- |
| **IPA / Q6 SSR panic** | Kernel panic reboot during USB tethering (`ipa3_q6_pre_shutdown_cleanup`) | Replaced both `BUG()` calls in `drivers/platform/msm/ipa/ipa_v3/ipa.c` with `WARN_ON_ONCE(1)` + client decrement + early return; stopped `vendor.ipacm` & `vendor.ipacm-diag` |
| **`dumpstate` timeouts** | `could not kill command ... even with SIGKILL` during bugreport capture | Added `ENOSYS` `waitpid(..., WNOHANG)` fallback in `frameworks/native/cmds/dumpstate/DumpstateUtil.cpp` for kernel 4.14 lacking `pidfd_open(2)` |
| **Post-boot `schedutil` & IRQ script** | `up_rate_limit_us` reset to `0`; `init.aospa.perf.common.sh` exited `1` on boot | Moved `schedutil` writes to `vendor.post_boot.parsed=1` in `init.amogus.rc`; guarded missing legacy `MDSS` IRQ directory in `init.aospa.perf.common.sh` |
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
tools/bugreport-scan.py <bugreport.zip>   # or "Scan Bugreport" inside ./tools/tui.py
```
