# Optimization & Hardening Spec (`amogus_doha`)

Targets the Moto G8 Plus (`trinket` / SM6125, **3.5 GB usable RAM**, **eMMC 5.1**, kernel `4.14.357-openela+`) for responsive multitasking, controlled thermals, and zero-overhead baseline hardening without degrading battery life, networking, or stability.

## Shipped configuration (verified in `out/` & `patches/`)

| Domain | Setting | Effect |
| --- | --- | --- |
| **Memory (`lmkd`)** | `ro.lmk.use_psi=true`, `psi_partial_stall_ms=70`, `psi_complete_stall_ms=700`, `kill_heaviest_task=true` | Reclaims bloated background apps early under real stall pressure instead of letting `kswapd0` thrash eMMC |
| **App Freezer** | `CONFIG_CGROUP_FREEZER=y`, `persist.device_config.activity_manager_native_boot.use_freezer=true` | Freezes cached background processes to cut idle CPU wakeups |
| **Swap (`zram0`)** | `CONFIG_ZRAM=y`, `lz4` compression, `vm.page-cluster=0`, `vm.min_free_kbytes=16384` | Single-page swap-in (eliminates 32 KB readahead latency) and safe binder allocation headroom without `kswapd0` thrashing |
| **CPU Scheduler** | Stock `init.qcom.post_boot.sh` `schedutil` defaults | Avoids aggressive rate-limit regressions while preserving stock Qualcomm touch/boost tuning |
| **Thermal** | `SKIN_THROTTLE_C=45` (`vendor/qcom/opensource/thermal.patch`) | Raises skin throttle ceiling from aggressive stock defaults to 45°C while keeping hardware trip points intact |
| **UI Responsiveness** | `0.5x` default window/transition/animator scales (`frameworks/base.patch`) | Snappier perceived navigation on 60 Hz display |
| **Kernel & Network Hardening** | `CONFIG_SYN_COOKIES=y`, `CONFIG_NETFILTER_XT_*CONNMARK=y`, `tcp_timestamps=0`, `accept/send_redirects=0`, `use_tempaddr=2` | Zero-overhead network privacy and connmark support (`rp_filter` omitted to preserve Android multi-table routing; heavy SLAB/usercopy options dropped for 4 GB RAM responsiveness) |
| **Privacy & Telemetry** | `ro.adb.secure=1`, `ro.config.enable_perfetto_boottrace=false`, `ro.error.receiver.system.apps=` | Enforces ADB auth, disables boot trace overhead and system crash-receiver leaks |
| **Tether / IPA** | `vendor.ipacm` kept running; IPA SSR `BUG()` guarded with `WARN_ON_ONCE(1)` in `ipa.c` & `ipa_nat.c` | Preserves internet, hotspot, and USB tethering while preventing Q6/IPA shutdown kernel panics |

## On-device verification

After flashing, connect via USB and run:

```sh
tools/device.sh perf    # or "ADB Perf Audit" inside ./tools/studio.py
```

Checks live sysfs/prop values for thermal ceiling, `lmkd` PSI, app freezer, `zram0`, `page-cluster`, `min_free_kbytes`, and network sysctls.
