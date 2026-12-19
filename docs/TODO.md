# Open TODOs (`amogus_doha` — `erofs` branch)

Historical completed items live in [`CHANGELOG.md`](../CHANGELOG.md) and git history.

## Immediate (first EROFS build & test)
- [ ] Run a test build on `crdroid-build` from branch `erofs` (`BRANCH=erofs OTA_BRANCH=erofs SKIP_SYNC=1 NO_DELETE=1 tools/gcp-build.sh pipeline`) and confirm all 3 variants (`standard`, `debloat`, `vanilla`) compile and package cleanly with zero Soong/Make errors.
- [ ] Flash the EROFS **Standard** or **Debloat** build onto the inactive A/B slot (keeping your working `ext4` `2026-12-19` build on the other slot as an instant rollback) and verify:
  - Boots cleanly on `erofs` `/system` + `/vendor` (`mount | grep erofs`).
  - Official crDroid NikGapps works out of the box (SetupWizard, Play Store, Play Services, zero `privapp-permissions` crashes).
  - Internet (Wi-Fi + mobile data), Hotspot, USB tethering, VPN, Dolby Atmos power button & icon repaint, and About Phone maintainer name all work identically to the `ext4` build.
  - OTA Updater points to `erofs` branch channel (`standard`, `debloat`, or `vanilla`) and rejects other channels.
- [ ] Merge `erofs` into `restructuring` (or promote as primary branch) once verified on-device.
