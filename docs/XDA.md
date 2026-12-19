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
• [B]Filesystem:[/B] [B]EROFS[/B] ([ICODE]/system[/ICODE] & [ICODE]/vendor[/ICODE], LZ4 compression, [ICODE]pcluster=256K[/ICODE]) + F2FS ([ICODE]/data[/ICODE])
• [B]Security Patch:[/B] December 1, 2026
• [B]Device:[/B] Motorola Moto G8 Plus ([ICODE]XT2019-1[/ICODE] / [ICODE]XT2019-2[/ICODE], codename [ICODE]doha[/ICODE] / [ICODE]amogus_doha[/ICODE])
• [B]Kernel:[/B] Linux 4.14.357-openela+ ([ICODE]ishwar-chandra/android_kernel_motorola_msm-4.14[/ICODE], branch [ICODE]beta[/ICODE])
• [B]Build Type:[/B] [ICODE]user[/ICODE] (SELinux Enforcing)
• [B]Maintainer:[/B] [USER=13061592]@ishwarch[/USER]

[B]WHAT'S NEW (EROFS EDITION)[/B]
• [B]Full EROFS [ICODE]/system[/ICODE] + [ICODE]/vendor[/ICODE]:[/B] Faster app launches and lower RAM page-cache overhead on eMMC 5.1, plus ~500–800 MB extra headroom inside [ICODE]doha[/ICODE]'s fixed 3.01 GB system partition.
• [B]Built-in Official crDroid NikGapps (Android 17):[/B] Baked directly into [B]Standard[/B] and [B]Debloat[/B] builds ([ICODE]NikGapps-crdroid-official-arm64-17-20261126.zip[/ICODE]) — zero recovery sideloading and true 1-tap OTA updates.
• [B]3 Variants & 3 OTA Channels:[/B] [B]Standard[/B] (EROFS + NikGapps), [B]Debloat[/B] (EROFS + NikGapps, bloat removed), and [B]Vanilla[/B] (EROFS, no GApps).
• [B]All 2026-12-19 fixes included:[/B] Internet/Hotspot/USB Tethering/VPN ([ICODE]vendor.ipacm[/ICODE] restored, [ICODE]rp_filter=1[/ICODE] removed), Dolby Atmos 4-part [ICODE]DaxUI[/ICODE] power-button & live icon fix, About Phone maintainer name, and tuned 16 MB [ICODE]min_free_kbytes[/ICODE].

[B]DOWNLOAD (3 VARIANTS)[/B]
• [URL='https://github.com/ishwar-chandra/amogus_doha_custom_rom/releases/latest']Download Latest Release (Standard, Debloat & Vanilla zips, boot/dtbo/vbmeta images, sha256sums)[/URL]
• [B]Standard[/B] ([ICODE]crDroid-doha-YYYYMMDD.zip[/ICODE]) — EROFS + full crDroid + official crDroid NikGapps baked in.
• [B]Debloat[/B] ([ICODE]crDroid-doha-YYYYMMDD-debloat.zip[/ICODE]) — EROFS + official crDroid NikGapps baked in, excludes Game Space, floating windows, MatLog, Twelve, Recorder, and Glimpse.
• [B]Vanilla[/B] ([ICODE]crDroid-doha-YYYYMMDD-vanilla.zip[/ICODE]) — EROFS + full crDroid, [B]no GApps[/B] (read-only EROFS; use microG if needed).
• Each variant ships matching [ICODE]boot.img[/ICODE] (contains recovery), [ICODE]dtbo.img[/ICODE], [ICODE]vbmeta.img[/ICODE], and [ICODE].sha256sum[/ICODE] ([ICODE]sha256sum -c crDroid-doha-*.sha256sum[/ICODE]).

[B]GAPPS NOTE[/B]
• [B]Do NOT sideload GApps[/B] on EROFS builds — [B]Standard[/B] and [B]Debloat[/B] already have official crDroid NikGapps baked in.

[B]WORKING / TESTED[/B]
• Display (1080×2280 @ 60 Hz), DT2W, touchscreen, 47 hardware sensors, all 4 cameras, fingerprint
• RIL / Dual-SIM / VoLTE / IMS, Wi-Fi, Hotspot, USB Tethering, VPN, Bluetooth
• Speaker / wired / BT audio, Dolby Atmos (in-app toggle & Quick Settings tile), screen recording
• SELinux Enforcing, 1-tap OTA Updater feeds (Standard, Debloat & Vanilla)

[B]KNOWN ISSUES[/B]
• None known — report any issues with logs (see below).

[B]INSTALLATION[/B]
[I]Requires latest stock Android 10 firmware on BOTH slots. Clean flash (Format data) is recommended when migrating from ext4 builds or switching between Standard / Debloat / Vanilla.[/I]

[B]Clean Flash:[/B]
[CODE]
fastboot flash boot   crDroid-doha-*-boot.img
fastboot flash dtbo   crDroid-doha-*-dtbo.img
# Only if verification complains:
# fastboot flash vbmeta crDroid-doha-*-vbmeta.img --disable-verity --disable-verification
[/CODE]
1. Boot Recovery (Power + Vol Down) → [B]Factory reset → Format data[/B].
2. [B]Apply update → Apply from ADB[/B] → [ICODE]adb sideload crDroid-doha-*.zip[/ICODE].
3. Reboot (no separate GApps sideload needed for Standard/Debloat).

[B]Dirty Flash / Upgrade (same variant):[/B]
• Use the built-in OTA Updater (1-tap) or sideload the newer zip of the same variant in Recovery and reboot.

[B]Root (Optional):[/B]
• Magisk 31.1 / APatch (fully systemless, works cleanly on EROFS): patch the matching release [ICODE]boot.img[/ICODE] and run [ICODE]fastboot flash boot magisk_patched-*.img[/ICODE].

[B]CREDITS & SOURCES[/B]
• [B]Recipe & Patches:[/B] [URL='https://github.com/ishwar-chandra/amogus_doha_custom_rom']ishwar-chandra/amogus_doha_custom_rom[/URL]
• [B]Kernel:[/B] [URL='https://github.com/ishwar-chandra/android_kernel_motorola_msm-4.14']ishwar-chandra/android_kernel_motorola_msm-4.14[/URL] ([ICODE]beta[/ICODE])
• [B]Thanks:[/B] [USER=12919039]@Aldairsoraki[/USER], [USER=7198594]@Electimon[/USER], christiaan (4.14 [ICODE]lts[/ICODE] kernel base), crDroid, LineageOS, AOSPA, moto-common, NikGapps.

[B]BUG REPORTS[/B]
[CODE]
adb bugreport ./br.zip
./tools/device-check.sh
./tools/bugreport-scan.py ./br.zip
[/CODE]
