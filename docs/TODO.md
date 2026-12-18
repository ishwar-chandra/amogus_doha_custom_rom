# Open TODOs (`amogus_doha`)

Historical completed items live in [`CHANGELOG.md`](../CHANGELOG.md) and git history.

## Immediate (next flash — 2026-12-18 build)
- [ ] Run **Full Pipeline (VM)** (`tools/gcp-build.sh pipeline`) to publish Standard + Debloat `user` releases, update `ota/standard` & `ota/debloat`, back up to Drive, and delete the VM.
- [ ] Flash the 2026-12-18 build on `doha` and run `tools/perf-audit.sh` to verify `schedutil` (`up_rate_limit_us=500`), `45°C` thermal ceiling, `lmkd` PSI (`70`/`700`), app freezer, `zram0`, and `vendor.ipacm`/`vendor.ipacm-diag` stopped.
- [ ] Capture a fresh bugreport (`adb bugreport`) and verify zero `dumpstate` `ENOSYS` errors, zero `init.aospa.perf.common.sh` exit-1 errors, and stable USB tethering.
- [ ] Rotate `~/.gitcookies` token if used on GCP.

## Optional / Future
- [ ] Clean up cosmetic vendor sensor-config copy / rejected vendor prop warnings (see `docs/REMAINING_LOCAL_PATCHES.md`).
- [ ] Evaluate contributing `doha` fixes to upstream mainline SM6125 (`#87`) once calls/VoLTE, camera, and fingerprint mature.
