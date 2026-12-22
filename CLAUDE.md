# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this repository is

A build recipe, not an Android source tree. It holds a `repo` manifest, 32
patch files under `patches/`, and scripts that sync upstream sources, apply the
patches, and build an unofficial **crDroid 13.2** (Android 17) ROM for the
Motorola Moto G8 Plus (`doha`, in-tree device `amogus_doha`, Snapdragon 665 /
trinket, 4.14 kernel, LineageOS 24.0 base).

- Branches on `origin`: `crdroid-android-17` (integration), `erofs` (current,
  EROFS `/system` + `/vendor`, NikGapps baking, 3 variants), `ext4-system-53`
  (older), `lineage-24.0` (Lineage base). There is no `main`/`master`; never
  merge crDroid work into the LineageOS line.
- `README.md` is the design record (install, known issues, one section per
  fix); `AGENTS.md` is the mechanics reference; `docs/` holds procedures and
  on-device evidence (`GUIDE.md`, `OPTIMIZATION.md`, `BUGREPORT.md`, `TODO.md`,
  `XDA.md`, `REMAINING_LOCAL_PATCHES.md`). Code is authoritative when prose
  disagrees; docs still reference the pre-consolidation tool names.
- `CHANGELOG.md` has one section per published build; `tools/cloud.sh release`
  matches the heading date to fill GitHub release notes, so a release needs its
  section there.
- Android sources are never committed here; even device trees and vendor blobs
  are third-party (Aldair402, moto-common). The deliverable is the patch set.

## Building

Docker (needs ~350 GB disk, ~100 GB RAM+swap). The container is only a
toolchain: `build.sh` replaces the image entrypoint, so the image's own
LineageOS patches never run.

```sh
docker run --rm -it \
  --user "$(id -u):$(id -g)" -e HOME=/tmp \
  -v "$PWD:/manifest:ro" \
  -v ~/android/crdroid-17.0:/src \
  -v ~/android/ccache/doha:/ccache -e CCACHE_DIR=/ccache \
  -v ~/doha/zips:/zips -e ZIP_DIR=/zips \
  --entrypoint /manifest/build.sh \
  lineageos4microg/docker-lineage-cicd:latest /src
```

Native host with `repo` and AOSP build deps:

```sh
./build.sh ~/android/crdroid-17.0               # sync + patch + build
SKIP_SYNC=1 ./build.sh ~/android/crdroid-17.0   # skip init/sync
./build.sh --release ~/android/crdroid-17.0     # user release variant
```

`build.sh` is the only build entry point. Positional `SOURCE_DIR` (default
`./crdroid`, missing dirs created), accepts only `--release` / `--test` before
it. It (1) `repo init`/`repo sync` against this clone's current branch, (2)
resets each patched project and applies `patches/` with placeholders rendered,
(3) creates the empty `kernel-headers` file, (4) when `WITH_GAPPS=1` bakes
NikGapps into `vendor/nikgapps/` via `tools/studio.py --extract-nikgapps`, (5)
runs `breakfast` + `mka bacon`, (6) gates Launcher3 APK with `aapt2`
(`widget_internal_focus_bg`) and rejects leaked `ADB_KEY` files, (7) copies
zip + `boot`/`dtbo`/`vbmeta` `.img` and `.sha256sum` to `ZIP_DIR`.

Environment variables (pass as `-e NAME=value` under Docker):

| Variable | Default | Effect |
|---|---|---|
| `SKIP_SYNC` | off | Only literal `1` skips sync and the dirty-manifest gate |
| `JOBS` | `nproc` | `mka -j` |
| `SYNC_JOBS` | `4` | `repo sync -j`; higher hits Google HTTP 429 |
| `REPO_DEPTH` | unset | `repo init --depth`; needs servers to serve every pin |
| `MANIFEST_URL` / `MANIFEST_BRANCH` | this clone / current branch | `repo init` source |
| `OTA_BRANCH` | `MANIFEST_BRANCH` / current branch | branch baked into Updater feed URLs |
| `VARIANT` | variant-dependent | `breakfast` variant; `userdebug` only for test/dev/adbkey |
| `DEV_BUILD` | `0` | `1` skips dexpreopt/R8, trims debug info; adds `-dev`; never release |
| `ZIP_DIR` | `<source parent>/zips` | Shared by all variants — images are suffixed |
| `VANILLA` | `0` | `1` sets `WITH_GAPPS=0` (no GApps); adds `-vanilla`; channel `vanilla` |
| `WITH_GAPPS` | `1` (0 when `VANILLA=1`) | `1` bakes official crDroid NikGapps |
| `DEBLOAT` | `0` | `1` drops optional crDroid extras, adds `-debloat`; needs `WITH_GAPPS=1` |
| `OTA_CHANNEL` | from variant | `vanilla`/`debloat`/`vanilla`/`test` feed |
| `SKIN_THROTTLE_C` | `45` | Whole °C thermal threshold, rendered ×1000 |
| `READAHEAD_KB` | `128` | `read_ahead_kb`, rendered into two patches |
| `CCACHE_SIZE` | `50G` | ccache limit |
| `ADB_KEY` | unset | Test-only `adbkey.pub` (must start `QAAAA`); never distribute |
| `FORCE_INSTALLCLEAN` | `0` | Force `mka installclean` even if no stale AudioFX APK or variant change |

Only `DEV_BUILD`, `VANILLA`, `WITH_GAPPS`, `DEBLOAT`, `OTA_CHANNEL`,
`SKIN_THROTTLE_C`, `READAHEAD_KB` are validated. Variants: `standard`
(NikGapps), `debloat` (NikGapps + debloat), `vanilla` (no GApps).

Artifacts land as `<name>.zip`, `<name>-boot.img`, `<name>-dtbo.img`,
`<name>-vbmeta.img`, `<name>.sha256sum`; `<name>` is `crDroid-doha-<date>` plus
`-vanilla`/`-debloat`/`-dev`/`-adbkey`.

There is **no test suite, linter, or CI**. Correctness is verified by building
and flashing to real hardware; a failed compile or bootloop is the feedback
loop. Cheap checks:

```sh
bash -n build.sh
bash -n tools/cloud.sh tools/device.sh
python3 -m py_compile tools/studio.py
python3 tools/studio.py --check-patches
python3 -c 'import xml.dom.minidom as m; m.parse("snippets/doha.xml")'
# from a pristine checkout of the matching pinned project, not this root:
git -C <project> apply --check --whitespace=nowarn patches/<project-path>.patch
```

## How the pieces fit

`default.xml` — crDroid's manifest (`crdroidandroid/android`, branch `17.0`)
with our remotes added; ends with last-wins includes: `snippets/crdroid.xml`
(64 crDroid forks), `snippets/lineage.xml` (158 LineageOS projects), then
`snippets/doha.xml`. Do not add a second `github` remote: crDroid's uses
`fetch=".."`, spelled out here as `https://github.com/` because `repo` inits
from a local path.

`snippets/` — `crdroid.xml` and `lineage.xml` are copied verbatim from crDroid;
keep them so rebases are a re-copy. `snippets/doha.xml` is ours: 28
`local::doha` projects (27 SHA-pinned, kernel on `erofs`) for device trees,
vendor blobs, HALs and AOSPA `device/qcom/*` + `vendor/qcom/common`. Starts
with two `<remove-project>` entries:

- `platform/external/fastrpc` — doha uses AOSPA's fastrpc at that path.
- `LineageOS/android_vendor_qcom_opensource_data-ipa-cfg-mgr` at
  `vendor/qcom/opensource/data-ipa-cfg-mgr-legacy-um` — doha's IPACM comes from
  moto-common's `data-ipa-cfg-mgr-legacy`. Removed by `name` **and** `path`:
  the same name backs `hardware/qcom-caf/*/data-ipa-cfg-mgr` entries other
  devices use.

`patches/<project path>.patch` — one patch per upstream project, applied in
that project's root. crDroid replaces ~64 core projects with forks (`system/core`,
`hardware/interfaces`, `packages/modules/Connectivity`,
`device/lineage/sepolicy`, `vendor/lineage`, `frameworks/base`,
`packages/apps/*`), so rebase patches on crDroid's version. Patch caveats:

- `patches/vendor/motorola/amogus.patch` and
  `patches/device/motorola/amogus_doha.patch` are binary — regenerate with
  `git diff --binary`.
- `patches/system/zygote.patch` carries a prose preamble before the diff;
  plain `git diff` drops that rationale.
- `patches/device/qcom/common.patch` empties 11 files to the empty blob rather
  than deleting them.
- `patches/art.patch` targets `art` (`dexopt_chroot_setup`), and
  `patches/device/motorola/amogus.patch` carries the EROFS fstab/image config.

`build.sh` — sync/apply/build driver:

- Idempotent. `$SRC/.repo/doha-patches` records each project's rendered patch
  blob and resulting worktree tree; unchanged projects keep timestamps and are
  not rebuilt. Removed/renamed patches are reverted.
- `reset_project()` runs `git reset --hard && git clean -fd` before applying.
  Untracked files are deleted, so **new files must be in the patch** (`git add
  -N` before diffing). Hand edits to a patched project are wiped next run —
  change the patch, not the tree.
- Refuses a dirty `default.xml` **or `snippets/`** when syncing, because
  `repo init` reads only committed files.
- Placeholders rendered at apply time: `@SKIN_THROTTLE_MC@`,
  `@DEBLOAT@`, `@WITH_GAPPS@`, `@READAHEAD_KB@`, `@UPDATER_CHANNEL@`,
  `@OTA_BRANCH@`. The rendered blob is what the stamp compares, so changing
  any re-applies the affected patches.
- `vendor/extra/product.mk` is generated only for `ADB_KEY` builds and deleted
  otherwise; never commit `vendor/extra/`. crDroid's
  `vendor/lineage/config/common.mk` inherits it. Never distribute `-adbkey`.

`tools/` — host-side scripts, stdlib Python only:

- `tools/studio.py` — interactive TUI (no args) plus embedded CLI utilities:
  `--check-patches` (audit hunk header line counts), `--logfmt`, `--bugreport`,
  `--extract-nikgapps` (download/verify official crDroid NikGapps into
  `vendor/nikgapps/`).
- `tools/cloud.sh` — GCP VM lifecycle + remote build + release + OTA + Drive
  backup. Subcommands: `create|setup|ssh|att|stop|delete`, `build|pipeline|
  logs [--full]|pipeline-logs|state|verify|fetch|validate|build-both`,
  `gh-check|gh-set|release|ota|promote|finish`, `backup-auth|backup|restore|
  backup-status|backup-reset`. Prefix `--release`/`--test` (e.g.
  `tools/cloud.sh --test build`) or set env (`BRANCH`, `TAG`, `ONLY_VARIANT`,
  `RESUME`, `SKIP_STD`/`SKIP_DEBLOAT`/`SKIP_VANILLA`, `NO_DELETE`,
  `NO_RELEASE`, `NO_OTA`, `AUTO_FINISH`, `BACKUP=0`). `pipeline` builds all
  three variants in a VM-side tmux session, releases, writes OTA feeds, backs
  up and self-deletes. A VM-side `/tmp/doha-build.lock` + busy guard prevents
  concurrent runs; `stop`/`pipeline-stop` kill the full pipeline.
- `tools/device.sh` — unified on-device toolkit: `flash [DIR]`,
  `check [--verbose]`, `perf`, `multitask`, `gms-trim`, `integrity`, `trace`,
  `dexopt`. `check`/`perf` exit with FAIL count (WARN/SKIP are not passes).
  `bugreport` scanner always exits 0 and is never a gate.

`ota/` — in-repo OTA feeds: `standard/doha.json`, `debloat/doha.json`,
`vanilla/` (populated by pipeline). `gcp-out/`, `bugreports/`,
`lineage/`, `tools/.gms-trim.state` are gitignored.

## Changing a fix

1. Sync once (or `SKIP_SYNC=1` if a tree exists) and edit files inside the
   project under the source directory.
2. Regenerate that project's patch from its root, e.g.
   `git -C frameworks/base diff > patches/frameworks/base.patch`. Must apply
   cleanly to the pinned revision; `git add -N` new files; use `--binary` for
   `vendor/motorola/amogus` and `device/motorola/amogus_doha`.
3. Update the matching section in `README.md` (every fix names its patch and
   symptom; an undocumented patch is a maintenance hazard) and add a release
   section in `CHANGELOG.md` for published builds.
4. Commit the patch (and any manifest change) before building.

Kernel work lives in fork `ishwar-chandra/android_kernel_motorola_msm-4.14`,
branch `erofs` (pinned in `snippets/doha.xml`). Push kernel commits there and
run a syncing build. `patches/kernel/motorola/msm-4.14.patch` currently carries
IPA SSR guards and watchdog configs until those commits land on `beta`; never
keep a fix in both places — delete the kit patch once `beta` carries it.

## Gotchas

- `device/motorola/amogus_doha/kernel-headers` must be an empty **file**
  created at build time, not committed. A directory shadows bionic headers.
  Real headers come from `PRODUCT_VENDOR_KERNEL_HEADERS`.
- `build.sh` refuses to sync with dirty `default.xml` or `snippets/`; commit
  first or set `SKIP_SYNC=1`.
- Run `mka bacon` only. `target-files-package` races bacon's cleanup of staging.
- crDroid's `bacon` **moves** the OTA zip to `crDroidAndroid-<version>.zip` and
  deletes target-files intermediates: no `lineage_<device>-ota.zip`, no
  `IMAGES/`. Images come from `PRODUCT_OUT`. Version numbers differ: branch
  `17.0` is crDroid **13.2**; zip is `crDroid-doha-<date>.zip`.
- Removing a package from `PRODUCT_PACKAGES` does not shrink fixed partitions.
  `build.sh` runs `mka installclean` when a stale AudioFX APK is staged or the
  variant flavor (`${DEBLOAT}_${WITH_GAPPS}`) changes; `FORCE_INSTALLCLEAN=1` forces
  it. A stale Launcher3 `resources.arsc` needs `rm -rf out/`.
- `repo sync` overwrites local changes in every project. Interrupted syncs can
  leave every file staged as deleted; find them with
  `repo forall -c 'git diff --cached --quiet || echo $REPO_PATH'` and restore
  with `git -C <project> checkout -f HEAD -- .`.
- Released builds are unsigned AOSP test keys, no GApps unless NikGapps baked.
  crDroid sets `PRODUCT_NOT_DEBUGGABLE_IN_USERDEBUG`, so `userdebug`/`user`
  both report `ro.build.type=user`/`ro.debuggable=0`; no `adb root`, no shell
  `dmesg`, pstore read from recovery. Play Integrity fails on doha (vendor
  keymaster refuses attestation `-10003`); never ship or commit a keybox.
- `vendor/extra/` exists only for `ADB_KEY` builds, is `rm -rf`'d each run, and
  must never be committed.
- The EROFS branch ships `/system` + `/vendor` EROFS and removes the separate
  `/system_ext`/`/product` partition layout (`patches/device/motorola/amogus.patch`
  and `patches/art.patch`); keep mount paths in mind when editing those.

## Commit convention

Lowercase area prefix + imperative mood, no period (`build.sh:`, `kernel:`,
`device:`, `tools:`, `docs:`, `sepolicy:`, `snippets:`), optionally ending with
a tracking issue such as `(doha_android#49)`. Merge commits:
`Merge <branch> into <branch>: <summary> (doha_android#N)`.
