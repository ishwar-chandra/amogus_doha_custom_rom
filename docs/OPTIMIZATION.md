# Optimization & Hardening Spec (`amogus_doha`)

Targets the Moto G8 Plus (`trinket` / SM6125, **3.5 GB usable RAM**, **eMMC 5.1**, kernel `4.14.357-openela+`) for responsive multitasking, controlled thermals, and baseline security hardening without degrading battery life or stability.

## Shipped configuration (verified in `out/` & `patches/`)

| Domain | Setting | Effect |
| --- | --- | --- |
| **Memory (`lmkd`)** | `ro.lmk.use_psi=true`, `psi_partial_stall_ms=70`, `psi_complete_stall_ms=700`, `kill_heaviest_task=true` | Reclaims bloated background apps early under real stall pressure instead of letting kswapd thrash eMMC |
| **App Freezer** | `CONFIG_CGROUP_FREEZER=y`, `persist.device_config.activity_manager_native_boot.use_freezer=true` | Freezes cached background processes to cut idle CPU wakeups |
| **Swap (`zram0`)** | `CONFIG_ZRAM=y`, `lz4` compression, `vm.page-cluster=0`, `vm.min_free_kbytes=32768` | Single-page swap-in (eliminates 32 KB readahead latency) and safe low-memory headroom |
| **CPU Scheduler** | `schedutil` `up_rate_limit_us=500` on `cpu0` & `cpu4` (applied on `vendor.post_boot.parsed=1`) | Faster ramp-up on touch/launch without being overwritten by `init.qcom.post_boot.sh` |
| **Thermal** | `SKIN_THROTTLE_C=45` (`vendor/qcom/opensource/thermal.patch`) | Raises skin throttle ceiling from aggressive stock defaults to 45°C while keeping hardware trip points intact |
| **UI Responsiveness** | `0.5x` default window/transition/animator scales (`frameworks/base.patch`) | Snappier perceived navigation on 60 Hz display |
| **Kernel Hardening** | `CONFIG_SLAB_FREELIST_RANDOM=y`, `CONFIG_SLAB_FREELIST_HARDENED=y`, `CONFIG_HARDENED_USERCOPY=y`, `CONFIG_SYN_COOKIES=y`, `CONFIG_NETFILTER_XT_*CONNMARK=y` | Heap/usercopy exploit mitigations + netfilter connmark support (`CONFIG_SECURITY_YAMA` unsupported in 4.14 Kconfig) |
| **Privacy & Telemetry** | `ro.adb.secure=1`, `ro.config.enable_perfetto_boottrace=false`, `ro.error.receiver.system.apps=` | Enforces ADB auth, disables boot trace overhead and system crash-receiver leaks |
| **Tether / IPA** | `vendor.ipacm` & `vendor.ipacm-diag` stopped in `init.amogus.rc`; IPA SSR `BUG()` guarded in `ipa.c` | Prevents legacy HIDL 1.0 tether offload crashes and Q6/IPA shutdown kernel panics |

## On-device verification

After flashing, connect via USB and run:

```sh
tools/perf-audit.sh    # or "ADB Perf Audit" inside ./tools/tui.py
```

Checks live sysfs/prop values for thermal ceiling, `schedutil` rate limits, `lmkd` PSI, app freezer, `zram0`, `page-cluster`, `min_free_kbytes`, and hardened kernel sysctls.
