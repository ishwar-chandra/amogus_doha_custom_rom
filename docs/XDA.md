[IMG]https://i.imgur.com/BE3pE0l.png[/IMG]

[B]crDroid 13.2 (Android 17) — Unofficial for Motorola Moto G8 Plus (doha) [EROFS][/B]
Special thanks to [USER=12919039]@Aldairsoraki[/USER], [USER=7198594]@Electimon[/USER], and christiaan (4.14 [ICODE]lts[/ICODE] kernel base).

[CODE]
/*
 * Your warranty is now void.
 * I am not responsible for bricked devices, dead SD cards, or data loss.
 * Flash at your own risk.
 */
[/CODE]

[B]BUILD INFO[/B]
• [B]OS / ROM:[/B] Android 17 (crDroid 13.2)
• [B]Filesystem:[/B] [B]EROFS[/B] ([ICODE]/system[/ICODE] & [ICODE]/vendor[/ICODE], [ICODE]lz4hc,12[/ICODE], [ICODE]pcluster=4K[/ICODE], [ICODE]cache_strategy=readahead[/ICODE]) + F2FS ([ICODE]/data[/ICODE])
• [B]Security Patch:[/B] December 1, 2026
• [B]Device:[/B] Motorola Moto G8 Plus ([ICODE]XT2019-1[/ICODE] / [ICODE]XT2019-2[/ICODE], codename [ICODE]doha[/ICODE] / [ICODE]amogus_doha[/ICODE])
• [B]Kernel:[/B] Linux 4.14.357-openela+ ([ICODE]ishwar-chandra/android_kernel_motorola_msm-4.14[/ICODE], branch [ICODE]erofs[/ICODE])
• [B]Build Type:[/B] [ICODE]user[/ICODE] (SELinux Enforcing)
• [B]Maintainer:[/B] [USER=13061592]@ishwarch[/USER]

[B]WHAT'S NEW (EROFS TUNED EDITION)[/B]
• [B]4K EROFS [ICODE]pcluster[/ICODE] + [ICODE]lz4hc,12[/ICODE]:[/B] Eliminates 256 KiB random-read decompression amplification on eMMC 5.1, paired with [ICODE]cache_strategy=readahead,nouser_xattr[/ICODE], POSIX ACLs disabled in kernel, [ICODE]max_sync_decompress_pages=8[/ICODE] (32 KiB), and [ICODE]mmcblk0[/ICODE] [ICODE]iostats=0[/ICODE] / [ICODE]rq_affinity=2[/ICODE].
• [B]Core-only Official crDroid NikGapps (Android 17):[/B] Baked directly into [B]Debloat[/B] builds (GMS, Play Store, GSF, Calendar & Contacts Sync only) on standard paths so Play Store app updates survive dirty flashes and OTAs.
• [B]Memory & Responsiveness:[/B] 2.5 GiB LZ4 [ICODE]zram0[/ICODE] ([ICODE]CONFIG_ZRAM_DEDUP[/ICODE] off), LMKD PSI [ICODE]70/700 ms[/ICODE], app freezer enabled, SurfaceFlinger client composition cache enabled, and compact USAP pool ([ICODE]1–2[/ICODE]).
• [B]Widevine L1 kernel support:[/B] Enabled [ICODE]CONFIG_QCOM_SMCINVOKE=y[/ICODE] for [ICODE]/dev/smcinvoke[/ICODE].
• [B]All 2026-12-19 fixes included:[/B] Internet/Hotspot/USB Tethering/VPN ([ICODE]vendor.ipacm[/ICODE] restored, [ICODE]rp_filter=1[/ICODE] removed), Dolby Atmos 4-part [ICODE]DaxUI[/ICODE] power-button & live icon fix, and About Phone maintainer name.

[B]DOWNLOAD (2 VARIANTS)[/B]
• [URL='https://github.com/ishwar-chandra/amogus_doha_custom_rom/releases/latest']Download Latest Release (Debloat & Vanilla zips, boot/dtbo/vbmeta images, sha256sums)[/URL]
• [B]Debloat[/B] ([ICODE]crDroid-doha-YYYYMMDD-debloat.zip[/ICODE]) — EROFS + Core-only official crDroid NikGapps baked in, bloat removed.
• [B]Vanilla[/B] ([ICODE]crDroid-doha-YYYYMMDD-vanilla.zip[/ICODE]) — EROFS + full crDroid, [B]no GApps[/B] (read-only EROFS; use microG if needed).
• Each variant ships matching [ICODE]boot.img[/ICODE] (contains recovery), [ICODE]dtbo.img[/ICODE], [ICODE]vbmeta.img[/ICODE], and [ICODE].sha256sum[/ICODE] ([ICODE]sha256sum -c crDroid-doha-*.sha256sum[/ICODE]).

[B]GAPPS NOTE[/B]
• [B]Do NOT sideload GApps[/B] on EROFS builds — [B]Debloat[/B] already has Core-only NikGapps baked in.

[B]WORKING / TESTED[/B]
• Display (1080×2280 @ 60 Hz), DT2W, touchscreen, 47 hardware sensors, all 4 cameras, fingerprint
• RIL / Dual-SIM / VoLTE / IMS, Wi-Fi, Hotspot, USB Tethering, VPN, Bluetooth
• Speaker / wired / BT audio, Dolby Atmos (in-app toggle & Quick Settings tile), screen recording
• SELinux Enforcing, 1-tap OTA Updater feeds (Debloat & Vanilla)

[B]KNOWN ISSUES[/B]
• See [URL='https://github.com/ishwar-chandra/amogus_doha_custom_rom/blob/erofs/docs/TODO.md']docs/TODO.md[/URL] for active tracked items from the latest bugreport scan.

[B]INSTALLATION[/B]
[I]Requires latest stock Android 10 firmware on BOTH slots. Clean flash (Format data) is recommended when migrating from ext4 builds or switching between Debloat / Vanilla.[/I]

[B]Clean Flash:[/B]
[CODE]
fastboot flash boot   crDroid-doha-*-boot.img
fastboot flash dtbo   crDroid-doha-*-dtbo.img
# Only if verification complains:
# fastboot flash vbmeta crDroid-doha-*-vbmeta.img --disable-verity --disable-verification
[/CODE]
1. Boot Recovery (Power + Vol Down) → [B]Factory reset → Format data[/B].
2. [B]Apply update → Apply from ADB[/B] → [ICODE]adb sideload crDroid-doha-*.zip[/ICODE].
3. Reboot (no separate GApps sideload needed for Debloat).

[B]Dirty Flash / Upgrade (same variant):[/B]
• Use the built-in OTA Updater (1-tap) or sideload the newer zip of the same variant in Recovery and reboot.

[B]Root (Optional):[/B]
• Magisk 31.1 / APatch (fully systemless, works cleanly on EROFS): patch the matching release [ICODE]boot.img[/ICODE] and run [ICODE]fastboot flash boot magisk_patched-*.img[/ICODE].

[B]CREDITS & SOURCES[/B]
• [B]Recipe & Patches:[/B] [URL='https://github.com/ishwar-chandra/amogus_doha_custom_rom']ishwar-chandra/amogus_doha_custom_rom[/URL] (branch [ICODE]erofs[/ICODE])
• [B]Kernel:[/B] [URL='https://github.com/ishwar-chandra/android_kernel_motorola_msm-4.14']ishwar-chandra/android_kernel_motorola_msm-4.14[/URL] (branch [ICODE]erofs[/ICODE])
• [B]Thanks:[/B] [USER=12919039]@Aldairsoraki[/USER], [USER=7198594]@Electimon[/USER], christiaan (4.14 [ICODE]lts[/ICODE] kernel base), crDroid, LineageOS, AOSPA, moto-common, NikGapps.

[B]BUG REPORTS[/B]
[CODE]
adb bugreport ./br.zip
./tools/device.sh
python3 tools/studio.py --bugreport ./br.zip
[/CODE]
