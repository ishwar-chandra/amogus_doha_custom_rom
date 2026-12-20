# Open TODOs (`amogus_doha`)

Historical completed items live in [`CHANGELOG.md`](../CHANGELOG.md) and git history.

## Immediate (next flash — 2026-12-19 rebuild)
- [ ] Run incremental **Full Pipeline (VM)** on `crdroid-build` (`TAG=crdroid-20261219 SKIP_SYNC=1 NO_DELETE=1 tools/gcp-build.sh pipeline`) to publish the single updated Standard + Debloat `crdroid-20261219` release and refresh both OTA feeds.
- [ ] Flash the rebuilt `crdroid-20261219` zip on `doha` and verify:
  - Internet (Wi-Fi + mobile data), Hotspot, USB tethering, and VPN work cleanly (`vendor.ipacm` running, `rp_filter=0`).
  - Dolby Atmos in-app power button toggles on/off reliably and repaints its icon live (including after using the Quick Settings tile).
  - Settings → About Phone displays `Ishwar Chandra (@ishwar-chandra)` under Device maintainer.
  - `tools/perf-audit.sh` shows `45°C` thermal ceiling, `lmkd` PSI (`70`/`700`), app freezer, `zram0`, `page-cluster=0`, and `min_free_kbytes=16384`.
- [ ] Capture a fresh bugreport (`adb bugreport`) and verify zero `dms@2.0-service` crashes, zero Settings ANRs, and clean SELinux logs.

## Optional / Future
- [ ] Clean up cosmetic vendor sensor-config copy / rejected vendor prop warnings (see `docs/REMAINING_LOCAL_PATCHES.md`).
- [ ] Evaluate contributing `doha` fixes to upstream mainline SM6125 (`#87`) once calls/VoLTE, camera, and fingerprint mature.
