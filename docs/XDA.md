[CENTER]
[IMG]https://i.imgur.com/BE3pE0l.png[/IMG]

[SIZE=5][B]crDroid 13.2 (Android 17) — Unofficial[/B][/SIZE]
[SIZE=3]Motorola Moto G8 Plus ([ICODE]doha[/ICODE] / [ICODE]amogus_doha[/ICODE]) • [B]EROFS Edition[/B][/SIZE]

[URL='https://github.com/ishwar-chandra/amogus_doha_custom_rom/releases/latest'][B]⬇ Download Latest Release[/B][/URL]  •  [URL='https://github.com/ishwar-chandra/amogus_doha_custom_rom/blob/erofs/CHANGELOG.md']Changelog[/URL]  •  [URL='https://github.com/ishwar-chandra/amogus_doha_custom_rom']Source[/URL]  •  [URL='https://github.com/ishwar-chandra/amogus_doha_custom_rom/blob/erofs/docs/TODO.md']Known Issues[/URL]
[/CENTER]

[SPOILER="Disclaimer"]
[CODE]
/*
 * Your warranty is now void.
 * I am not responsible for bricked devices, dead SD cards, or data loss.
 * Flash at your own risk.
 */
[/CODE]
[/SPOILER]

[SIZE=4][B]Build Info[/B][/SIZE]
[LIST]
[*][B]ROM / OS:[/B] crDroid 13.2 (Android 17) • [ICODE]user[/ICODE] • SELinux Enforcing
[*][B]Security Patch:[/B] December 1, 2026
[*][B]Device:[/B] Motorola Moto G8 Plus ([ICODE]XT2019-1[/ICODE] / [ICODE]XT2019-2[/ICODE])
[*][B]Kernel:[/B] Linux [ICODE]4.14.357-openela+[/ICODE] ([URL='https://github.com/ishwar-chandra/android_kernel_motorola_msm-4.14/tree/erofs']erofs branch[/URL])
[*][B]Filesystem:[/B] [B]EROFS[/B] ([ICODE]/system[/ICODE], [ICODE]/vendor[/ICODE]) + F2FS ([ICODE]/data[/ICODE])
[*][B]Maintainer:[/B] [USER=13061592]@ishwarch[/USER]
[/LIST]

[SIZE=4][B]Highlights[/B][/SIZE]
[LIST]
[*][B]4K EROFS + 4 GB RAM Tuning:[/B] Fast app launches and reduced eMMC wear with 4K EROFS, 2.5 GiB LZ4 ZRAM, LMKD PSI, and app freezer.
[*][B]Core NikGapps Built-In (Debloat):[/B] Play Store, GMS, GSF, and Calendar/Contacts Sync baked in—no separate GApps flash needed, and Play Store updates survive OTAs.
[*][B]Full Hardware Support:[/B] Dual-SIM VoLTE/IMS, all 4 cameras (Lineage Aperture + DSLR GCam config in repo), Dolby Atmos (with QS tile), DT2W, fingerprint, Hotspot, USB Tethering, VPN, and 1-tap OTA updates.
[/LIST]

[SPOILER="Under the Hood (EROFS, Kernel & Network Tuning)"]
[LIST]
[*][B]EROFS & eMMC 5.1:[/B] [ICODE]pcluster=4K[/ICODE], [ICODE]lz4hc,12[/ICODE], [ICODE]cache_strategy=readahead,nouser_xattr[/ICODE], [ICODE]max_sync_decompress_pages=8[/ICODE], [ICODE]iostats=0[/ICODE], [ICODE]rq_affinity=2[/ICODE].
[*][B]Memory & UI:[/B] 2.5 GiB LZ4 [ICODE]zram0[/ICODE] (dedup off), LMKD PSI [ICODE]70/700 ms[/ICODE], SurfaceFlinger client composition cache, compact USAP pool ([ICODE]1–2[/ICODE]), [ICODE]0.5x[/ICODE] default animation scales.
[*][B]Network & Radio:[/B] TCP BBR + FQ, [ICODE]default_network=9,9[/ICODE] (LTE/GSM/WCDMA), dual-SIM MCFG MBN auto-update, [ICODE]vendor.ipacm[/ICODE] active with kernel IPA SSR panic guards.
[/LIST]
[/SPOILER]

[SIZE=4][B]Downloads[/B][/SIZE]
[URL='https://github.com/ishwar-chandra/amogus_doha_custom_rom/releases/latest'][B]→ GitHub Releases (Always Latest)[/B][/URL]
[LIST]
[*][B]Debloat (Recommended):[/B] [ICODE]crDroid-doha-YYYYMMDD-erofs-debloat.zip[/ICODE] — EROFS + Core NikGapps baked in, unused extras removed.
[*][B]Vanilla (Optional):[/B] [ICODE]crDroid-doha-YYYYMMDD-erofs-vanilla.zip[/ICODE] — EROFS + full crDroid, [B]no GApps[/B] (use microG if needed).
[*][B]Important:[/B] [B]Do NOT sideload GApps[/B] on EROFS builds. Always flash the matching [ICODE]boot.img[/ICODE] (contains recovery) and [ICODE]dtbo.img[/ICODE] from the same release.
[/LIST]

[SIZE=4][B]Installation (Clean Flash)[/B][/SIZE]
[I]Requires latest stock Android 10 firmware on both slots. Clean flash is required when moving from EXT4 or switching variants.[/I]
[CODE]
fastboot flash boot crDroid-doha-*-boot.img
fastboot flash dtbo crDroid-doha-*-dtbo.img
# Only if verification complains:
# fastboot flash vbmeta crDroid-doha-*-vbmeta.img --disable-verity --disable-verification
[/CODE]
[LIST=1]
[*]Boot Recovery (Power + Vol Down) → [B]Factory reset → Format data[/B].
[*]Select [B]Apply update → Apply from ADB[/B] and run [ICODE]adb sideload crDroid-doha-*.zip[/ICODE].
[*]Reboot to system.
[/LIST]

[SPOILER="Dirty Flash, Root & Bug Reports"]
[B]Dirty Flash / OTA (same variant):[/B] Use the built-in OTA Updater or sideload the newer zip in Recovery and reboot.

[B]Root (Optional):[/B] Magisk 31.1 / APatch works systemlessly on EROFS — patch the matching release [ICODE]boot.img[/ICODE] and run [ICODE]fastboot flash boot magisk_patched-*.img[/ICODE].

[B]Bug Reports:[/B]
[CODE]
adb bugreport ./br.zip
python3 tools/studio.py --bugreport ./br.zip
[/CODE]
[/SPOILER]

[SIZE=4][B]Known Issues[/B][/SIZE]
[LIST]
[*]Widevine defaults to L3 on unlocked bootloaders; see [URL='https://github.com/ishwar-chandra/amogus_doha_custom_rom/blob/erofs/docs/TODO.md']docs/TODO.md[/URL] for all tracked items.
[/LIST]

[SPOILER="Experimental: Mainline Linux 7.4 Pre-Release (Testers Only — Not for Daily Use)"]
[B]WARNING:[/B] This is a separate experimental pre-release running [B]mainline Linux 7.4[/B] + open-source Rust HALs ([ICODE]qcom-open-daemons[/ICODE]). For daily use, stick to the stable [B]4.14 EROFS[/B] release above.

[URL='https://github.com/ishwar-chandra/amogus_doha_custom_rom/releases/tag/crdroid-20270102-mainline-test'][B]→ Download Mainline Linux 7.4 Test Pre-Release[/B][/URL]  •  [URL='https://github.com/ishwar-chandra/doha-mainline']doha-mainline Kernel[/URL]  •  [URL='https://github.com/ishwar-chandra/qcom-open-daemons']qcom-open-daemons[/URL]

[B]Base Mainline Port (Christiaan [ICODE]p1265-alpha[/ICODE]):[/B]
[LIST]
[*]Linux 7.4 SM6125 bringup, Tianma/Himax auto-detect, DRM/KMS display & PMI632 LCDB rails, Mesa Adreno GPU, touch boost & [ICODE]schedutil[/ICODE] CPUfreq, CS35L41/CS48L32 audio & headphone jack, open Rust HALs (radio/VoLTE/GNSS/thermal/vibrator), Wi-Fi 2.4/5 GHz, Bluetooth, USB/ADB/MTP, flashlight, [ICODE]libcamera[/ICODE] front/rear, FPC1020 fingerprint, sensors, and RAM-only diagnostic initramfs.
[/LIST]

[B]Our Fixes & Additions on Top:[/B]
[LIST]
[*]Safe 1.5 A PMI632 wall charging, full Dual-SIM (DSDS) + Jio Slot 2 VoLTE/IMS (QMI WDS bind), Indian carrier short codes ([ICODE]198/199/121/1909[/ICODE], emergency numbers strictly blocked).
[*]Hotspot [ICODE]rp_filter[/ICODE] routing fix, NFC recovery prop, 32-bit [ICODE]CONFIG_COMPAT[/ICODE]/[ICODE]DOHA_32BIT[/ICODE], [ICODE]MMC_CRYPTO[/ICODE]/[ICODE]DOHA_FBE=sw[/ICODE] toggle, Widevine & VoWiFi hooks.
[*]EROFS [ICODE]lz4hc,12[/ICODE] 4K tuning, instant [ICODE]verify[/ICODE]-only boot + LITTLE-core background AOT, precompiled UI apps, [ICODE]lineage-libperfmgr[/ICODE] Power HAL, NikGapps Core verification, crDroid 13.2 port, S5K2X5/S5KGM1 camera modules, and thermal/GNSS/vibrator/radio HAL stability fixes.
[*]Verified on real hardware (Tianma FT8719): 3/3 LCDB blank/unblank cycles and RAM-only CPU + 64 MiB DRAM stress test [B]PASS[/B] ([ICODE]workers=4/4[/ICODE], [ICODE]mem_errs=0[/ICODE], [ICODE]32.2 °C → 41.6 °C[/ICODE]).
[/LIST]

[B]Safe Testing & Flash Instructions:[/B]
[LIST=1]
[*][B]Back up all data[/B] and keep your working stable 4.14 EROFS ROM untouched on your current slot. Verify downloads with [ICODE]sha256sum -c SHA256SUMS[/ICODE].
[*][B]Option A — Zero-Risk RAM-Only Kernel Test (recommended first):[/B] Never touches flash; auto-reboots back to your daily ROM after ~3 min:
[CODE]
fastboot boot boot-mainline-7.img
# Or automated boot + live USB console + pstore log capture:
python3 tools/e2b_kernel.py boot-latest
[/CODE]
[*][B]Option B — Safe Inactive A/B Slot ROM Flash:[/B] Always flash to the inactive slot so you can roll back in 1 command:
[CODE]
tools/device.sh mainline-flash <dir-with-images>
# Instant rollback from fastboot (Power + Vol Down):
fastboot --set-active=<previous_slot> && fastboot reboot
[/CODE]
[*][B]Share Logs:[/B] Attach [ICODE]python3 tools/e2b_kernel.py pull-pstore[/ICODE], [ICODE]adb logcat -d > logcat.txt[/ICODE], and [ICODE]adb shell dmesg > dmesg.txt[/ICODE] when reporting bugs.
[/LIST]
[/SPOILER]

[SIZE=4][B]Credits & Sources[/B][/SIZE]
[LIST]
[*][B]Sources:[/B] [URL='https://github.com/ishwar-chandra/amogus_doha_custom_rom']Build Recipe & Patches[/URL] • [URL='https://github.com/ishwar-chandra/android_kernel_motorola_msm-4.14']Kernel (4.14 erofs)[/URL]
[*][B]Thanks:[/B] [USER=12919039]@Aldairsoraki[/USER], [USER=7198594]@Electimon[/USER], christiaan (4.14 [ICODE]lts[/ICODE] kernel base), crDroid, LineageOS, AOSPA, moto-common, and NikGapps.
[/LIST]
