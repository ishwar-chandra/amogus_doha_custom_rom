[IMG]https://i.imgur.com/BE3pE0l.png[/IMG]

[B]crDroid 13.2 (Android 17) — Unofficial for Motorola Moto G8 Plus (doha)[/B]
Special thanks to [USER=12919039]@Aldairsoraki[/USER], [USER=7198594]@Electimon[/USER], and christiaan (4.14 [ICODE]lts[/ICODE] kernel).

[CODE]
/*
 * Your warranty is now void.
 * I am not responsible for bricked devices, dead SD cards, or data loss.
 * Flash at your own risk.
 */
[/CODE]

[B]BUILD INFO[/B]
• [B]OS / ROM:[/B] Android 17 (crDroid 13.2)
• [B]Release Date:[/B] 2026-12-19 ([ICODE]crdroid-20261219[/ICODE])
• [B]Security Patch:[/B] December 1, 2026
• [B]Device:[/B] Motorola Moto G8 Plus ([ICODE]XT2019-1[/ICODE] / [ICODE]XT2019-2[/ICODE], codename [ICODE]doha[/ICODE] / [ICODE]amogus_doha[/ICODE])
• [B]Kernel:[/B] Linux 4.14.357-openela+ ([ICODE]christiaan/android_kernel_motorola_msm-4.14[/ICODE], [ICODE]lts[/ICODE])
• [B]Build Type:[/B] [ICODE]user[/ICODE] (SELinux Enforcing, no GApps included)
• [B]Maintainer:[/B] [USER=13061592]@ishwarch[/USER]

[B]WHAT'S NEW (2026-12-19)[/B]
• [B]Hotspot, USB Tethering & VPN fixed:[/B] Restored [ICODE]vendor.ipacm[/ICODE] (eliminating tethering deadlocks & Settings ANRs) and removed strict [ICODE]rp_filter=1[/ICODE].
• [B]Snappier UI & lower RAM pressure:[/B] Tuned [ICODE]min_free_kbytes[/ICODE] (16 MB), kept [ICODE]page-cluster=0[/ICODE] for ZRAM, and dropped heavy SLAB/schedutil regressions.
• [B]Dolby Atmos HAL fixed:[/B] Added reverse binder SELinux rules to stop [ICODE]dms@2.0-service[/ICODE] crashes.
• [B]Stability & polish:[/B] Kernel IPA SSR panic guards, [ICODE]dumpstate[/ICODE] 4.14 [ICODE]ENOSYS[/ICODE] fallback, and cleaner SELinux logs.

[B]DOWNLOAD[/B]
• [URL='https://github.com/ishwar-chandra/amogus_doha_custom_rom/releases/tag/crdroid-20261219']Download crdroid-20261219 (Standard & Debloat zips, boot/dtbo/vbmeta images, sha256sums)[/URL]
• [B]Standard[/B] ([ICODE]crDroid-doha-20261219.zip[/ICODE]) — full crDroid feature set.
• [B]Debloat[/B] ([ICODE]crDroid-doha-20261219-debloat.zip[/ICODE]) — excludes Game Space, floating windows, MatLog, Twelve, Recorder, and Glimpse.
• Each variant ships matching [ICODE]boot.img[/ICODE] (contains recovery), [ICODE]dtbo.img[/ICODE], [ICODE]vbmeta.img[/ICODE], and [ICODE].sha256sum[/ICODE] ([ICODE]sha256sum -c crDroid-doha-*.sha256sum[/ICODE]).

[B]GAPPS (OPTIONAL)[/B]
• [URL='https://sourceforge.net/projects/crdroid/files/gapps/NikGapps-crdroid-official-arm64-17-20261021.zip/download']NikGapps crDroid Official arm64-17[/URL] ([URL='https://sourceforge.net/projects/crdroid/files/gapps/']latest folder[/URL]) or [URL='https://github.com/MindTheGapps/17.0.0-arm64/releases']MindTheGapps 17.0.0 arm64[/URL] (tested).
• Sideload GApps in the [B]same recovery session[/B] right after the ROM (answer Yes to "install additional packages").

[B]WORKING / TESTED[/B]
• Display (1080×2280 @ 60 Hz), DT2W, touchscreen, 47 hardware sensors, all 4 cameras, fingerprint
• RIL / Dual-SIM / VoLTE / IMS, Wi-Fi, Hotspot, USB Tethering, VPN, Bluetooth
• Speaker / wired / BT audio, Dolby Atmos (use Quick Settings "Dolby" tile), screen recording
• Quick Tap, SELinux Enforcing, OTA Updater feeds (Standard & Debloat)

[B]KNOWN ISSUES[/B]
• Play Integrity passes Basic only (4.14 kernel on Android 17); strict banking/anti-cheat apps may fail.
• DaxUI in-app toggle icon doesn't refresh live — use the Quick Settings "Dolby" tile instead.
• Report any other issues with logs (see below).

[B]INSTALLATION[/B]
[I]Requires latest stock Android 10 firmware on BOTH slots. Never restore system data via backup apps.[/I]

[B]Clean Flash (from stock / other ROM / switching Standard ↔ Debloat):[/B]
[CODE]
fastboot flash boot   crDroid-doha-*-boot.img
fastboot flash dtbo   crDroid-doha-*-dtbo.img
# Only if verification complains:
# fastboot flash vbmeta crDroid-doha-*-vbmeta.img --disable-verity --disable-verification
[/CODE]
1. Boot Recovery (Power + Vol Down) → [B]Factory reset → Format data[/B].
2. [B]Apply update → Apply from ADB[/B] → [ICODE]adb sideload crDroid-doha-*.zip[/ICODE].
3. Optional: sideload GApps in the same session, then reboot.

[B]Dirty Flash / Upgrade (same variant):[/B]
• Boot Recovery → [ICODE]adb sideload[/ICODE] new zip → re-sideload GApps in the same session → reboot.

[B]Root (Optional):[/B]
• Magisk 31.1 / APatch: patch the matching release [ICODE]boot.img[/ICODE] and run [ICODE]fastboot flash boot magisk_patched-*.img[/ICODE] (re-patch after each ROM update).

[B]CREDITS & SOURCES[/B]
• [B]Recipe & Patches:[/B] [URL='https://github.com/ishwar-chandra/amogus_doha_custom_rom']ishwar-chandra/amogus_doha_custom_rom[/URL]
• [B]Kernel:[/B] [URL='https://github.com/christiaan/android_kernel_motorola_msm-4.14']christiaan/android_kernel_motorola_msm-4.14[/URL] ([ICODE]lts[/ICODE])
• [B]Thanks:[/B] [USER=12919039]@Aldairsoraki[/USER], [USER=7198594]@Electimon[/USER], crDroid, LineageOS, AOSPA, moto-common, NikGapps / MindTheGapps.

[B]BUG REPORTS[/B]
[CODE]
adb bugreport ./br.zip
./tools/device-check.sh
./tools/bugreport-scan.py ./br.zip
[/CODE]
