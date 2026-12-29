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

[SIZE=4][B]Credits & Sources[/B][/SIZE]
[LIST]
[*][B]Sources:[/B] [URL='https://github.com/ishwar-chandra/amogus_doha_custom_rom']Build Recipe & Patches[/URL] • [URL='https://github.com/ishwar-chandra/android_kernel_motorola_msm-4.14']Kernel (4.14 erofs)[/URL]
[*][B]Thanks:[/B] [USER=12919039]@Aldairsoraki[/USER], [USER=7198594]@Electimon[/USER], christiaan (4.14 [ICODE]lts[/ICODE] kernel base), crDroid, LineageOS, AOSPA, moto-common, and NikGapps.
[/LIST]
