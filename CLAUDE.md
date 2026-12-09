# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this repository is

A build recipe, not an Android source tree. It holds a `repo` manifest, 30
patch files, and a script that syncs the upstream sources, applies the
patches, and builds an unofficial ROM for the Motorola Moto G8 Plus (`doha`,
device name `amogus_doha`, Snapdragon 665/trinket, 4.14 kernel, LineageOS
24.0 base).

- `crdroid-android-17` is the **crDroid 13.2** (Android 17) integration
  branch, built from crDroid's manifest branch `17.0`.
  `performance-tuning` is the daily-work branch; merges go
  `performance-tuning` -> `crdroid-android-17` after device testing. A local
  checkout may instead be on `work`, which currently tracks `origin/work` at
  the same commit as `origin/performance-tuning`.
- `lineage-24.0` is the LineageOS 24.0 (Android 17) build of the same device
  work; `ext4-system-53` is an older experiment. There is no `main`; do not
  merge crDroid work back into the LineageOS lines.
- `README.md` is the authoritative design record: install/update steps,
  known issues, and one section per fix explaining why it exists. `AGENTS.md`
  is a longer mechanics reference; `docs/` holds `GUIDE.md` (procedures),
  `TODO.md`, `BUGREPORT.md`, `OPTIMIZATION.md`, `XDA.md`, and a `README.md`
  index.
- `CHANGELOG.md` holds one section per published build; `tools/gcp-build.sh
  release` matches the heading date to fill the GitHub release notes, so a
  release needs its section there, not only in `README.md`.
- The Android sources are never committed here. Even the device trees and
  vendor blobs are third-party (Aldair402, moto-common); the deliverable is
  the patch set that makes them build and boot on Android 17.

## Building

Docker build (needs ~350 GB disk and ~100 GB RAM+swap). The container is only
a toolchain: `build.sh` replaces the image's entrypoint, so the LineageOS
patches that image would normally apply never run.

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

Or directly on a host with `repo` and the AOSP build deps:

```sh
./build.sh ~/android/crdroid-17.0               # sync + patch + build
SKIP_SYNC=1 ./build.sh ~/android/crdroid-17.0   # skip init/sync; patch checks still run
```

`build.sh` is the only build entry point. It takes one positional
`SOURCE_DIR` (default `./crdroid`; missing paths are created, there is no
option parser). It (1) `repo init`/`repo sync` against this clone's
committed manifest, (2) resets each patched project and applies `patches/`,
(3) creates the empty `kernel-headers` file, (4) runs
`breakfast amogus_doha userdebug` and `mka bacon`, (5) gates the Launcher3
APK with `aapt2` (`widget_internal_focus_bg`) and rejects leaked
`ADB_KEY` files, then copies the zip plus `boot`, `dtbo` and `vbmeta` images
and `.sha256sum` to the zip directory.

Environment variables (pass as `-e NAME=value` under Docker):

| Variable | Default | Effect |
|---|---|---|
| `SKIP_SYNC` | off | Only literal `1` skips sync and the dirty-`default.xml` check |
| `JOBS` | `nproc` | `mka -j` |
| `SYNC_JOBS` | `4` | `repo sync -j`; higher values hit Google HTTP 429 |
| `REPO_DEPTH` | unset | `repo init --depth`; needs servers to serve every pin |
| `MANIFEST_URL` / `MANIFEST_BRANCH` | this clone / current branch | `repo init` source |
| `VARIANT` | `userdebug` | `breakfast` variant; behaviorally same as `user` |
| `DEV_BUILD` | `0` | `1` skips dexpreopt/R8 and trims debug info; adds `-dev`; never release |
| `ZIP_DIR` | `<source parent>/zips` | Shared by all variants — images are suffixed |
| `DEBLOAT` | `0` | `1` drops optional crDroid extras, adds `-debloat` |
| `OTA_CHANNEL` | from `DEBLOAT` | `standard`/`debloat`/`test` feed; `test` needs `DEBLOAT=0` |
| `SKIN_THROTTLE_C` | `40` | Whole °C thermal threshold, rendered ×1000 |
| `READAHEAD_KB` | `128` | `read_ahead_kb`, rendered into two patches |
| `CCACHE_SIZE` | `50G` | ccache limit |
| `ADB_KEY` | unset | Test-only `adbkey.pub` (must start `QAAAA`); never distribute |
| `FORCE_INSTALLCLEAN` | `0` | Force `mka installclean` even if no stale AudioFX APK is staged |

Only `DEV_BUILD`, `DEBLOAT`, `OTA_CHANNEL`, `SKIN_THROTTLE_C` and `READAHEAD_KB` are
validated.

Artifacts land as `<name>.zip`, `<name>-boot.img`, `<name>-dtbo.img`,
`<name>-vbmeta.img`, `<name>.sha256sum`. `<name>` is
`crDroidAndroid-17.0-<date>-amogus_doha-v13.2` plus `-debloat`/`-dev`/`-adbkey`.

There is **no test suite, linter, or CI**. Correctness is verified by
building and flashing to real hardware; see "Status" in `README.md`. A failed
compile or bootloop is the feedback loop. Cheap checks:

```sh
bash -n build.sh
bash -n tools/<changed-script>.sh
python3 -m py_compile tools/logfmt.py
python3 -c 'import xml.dom.minidom as m; m.parse("snippets/doha.xml")'
# from a pristine checkout of the matching pinned project, not this root:
git -C <project> apply --check --whitespace=nowarn patches/<project-path>.patch
```

## How the pieces fit

`default.xml` — crDroid's own manifest (`crdroidandroid/android`, branch
`17.0`) with our remotes added; it ends with three last-wins includes:
`snippets/crdroid.xml` (64 crDroid forks), `snippets/lineage.xml` (158
LineageOS projects), then `snippets/doha.xml`. Do not add a second `github`
remote: crDroid's uses `fetch=".."`, which this repo spells out as
`https://github.com/` because `repo` is initialized from a local path.

`snippets/` — `crdroid.xml` and `lineage.xml` are copied from crDroid
verbatim; keep them that way so rebases are a plain re-copy. `snippets/doha.xml`
is ours: 28 `local::doha` projects (27 SHA-pinned, kernel on `beta`) for the
device trees, vendor blobs, HALs and the AOSPA `device/qcom/*` and
`vendor/qcom/common`. It starts
with two `<remove-project>` entries for the crDroid projects whose path doha
takes over:

- `platform/external/fastrpc` — doha uses AOSPA's fastrpc at that path.
- `LineageOS/android_vendor_qcom_opensource_data-ipa-cfg-mgr` at
  `vendor/qcom/opensource/data-ipa-cfg-mgr-legacy-um` — doha's IPACM comes
  from moto-common's `.../data-ipa-cfg-mgr-legacy`. With both, Soong stops on
  `ipacm` and `IPACM_cfg.xml` being in two namespaces. Removed by `name`
  **and** `path`: the same project name backs the
  `hardware/qcom-caf/*/data-ipa-cfg-mgr` entries other devices use.

`patches/<project path>.patch` — one patch per upstream project. The filename
is the project's **path** in the manifest (e.g.
`patches/packages/modules/Connectivity.patch`), and diff paths are relative
to that project's root. Patches are `git diff` output applied with
`git apply --whitespace=nowarn`. crDroid replaces ~64 core projects with its
own forks (including `system/core`, `hardware/interfaces`,
`packages/modules/Connectivity`, `device/lineage/sepolicy` and
`vendor/lineage`), so a patch targeting one must be rebased on crDroid's
version of the file, not LineageOS's.

Patch caveats:

- `patches/vendor/motorola/amogus.patch` and
  `patches/device/motorola/amogus_doha.patch` are binary — regenerate with
  `git diff --binary`.
- `patches/system/zygote.patch` carries a prose preamble before the diff;
  plain `git diff` drops that rationale.
- `patches/device/qcom/common.patch` empties 11 files to the empty blob
  rather than deleting them.

`build.sh` — sync/apply/build driver. Behaviours that matter when editing
patches:

- It is idempotent. `$SRC/.repo/doha-patches` records each project's rendered
  patch blob and resulting worktree tree; unchanged projects keep their
  timestamps and are not rebuilt. Removed/renamed patches are reverted.
- `reset_project()` runs `git reset --hard && git clean -fd` before applying.
  Untracked files in a patched project are deleted, so **new files must be
  part of the patch** (`git add -N` them before diffing). Hand edits to a
  patched project are wiped on the next run — change the patch, not the tree.
- It refuses a dirty `default.xml` (snippets are not gated), because
  `repo init` reads only committed files.

Placeholders rendered when patches are applied: `@SKIN_THROTTLE_MC@` →
`SKIN_THROTTLE_C * 1000`, `@DEBLOAT@` → 0/1, `@READAHEAD_KB@` →
`READAHEAD_KB`, `@UPDATER_CHANNEL@` → `standard`/`debloat`/`test`. The
rendered blob is what the stamp compares, so changing any of them re-applies
the affected patches.

`build.sh` also generates `vendor/extra/product.mk` for `ADB_KEY` test builds
and deletes it otherwise; that directory is not in the manifest and must not
be committed. crDroid's `vendor/lineage/config/common.mk` inherits it first,
so the mechanism works unchanged. Never distribute an `-adbkey` build.

`tools/` — host-side scripts, stdlib Python only:

- `gcp-build.sh create|setup|gh-check|build|state|logs|verify|release|ota|finish|auto-finish|fetch|delete|promote`
  drives a remote build and the OTA feed; discovers the gcloud project/VM
  (`NAME`/`ZONE` override). `logs [--full]` formats the tail or streams raw.
- `gcp-build-both.sh` builds both variants on one VM.
- `flash.sh` (set discovery via `.sha256sum`, checksum verify, both-slot
  flash + sideload), `device-check.sh`, `perf-audit.sh`,
  `perf-multitask.sh`, `bugreport-scan.py`, `logfmt.py`, `app-trace.sh`,
  `dexopt-all.sh`, `gms-trim.sh`, `drive-backup.sh`, `integrity-setup.sh`.
  `device-check.sh` and `perf-audit.sh` exit with the FAIL count, so WARN and
  SKIP are not passes; `bugreport-scan.py` always exits 0 and is never a gate.

`docs/` is not build input; it records procedures and on-device evidence.
`gcp-out/`, `bugreports/`, `lineage/` and `tools/.gms-trim.state` are
gitignored artifact/state dirs.

## Changing a fix

1. Sync once (or `SKIP_SYNC=1` if a tree exists) and edit the files inside
   the corresponding project under the source directory.
2. Regenerate that project's patch from its root, e.g.
   `git -C frameworks/base diff > patches/frameworks/base.patch`.
   The patch must apply cleanly to the current revision — `build.sh` resets
   to it before applying. For a new file, `git add -N` it first. For
   `vendor/motorola/amogus`, use `diff --binary`.
3. Update the matching section in `README.md`. Every fix there names its
   patch file(s) and the symptom it addresses; an undocumented patch is a
   maintenance hazard.
4. Commit the patch (and any `default.xml`/snippet change) before building.

Kernel work lives in our fork
`ishwar-chandra/android_kernel_motorola_msm-4.14`. Branch `beta` carries the
4.14.357 baseline plus the kernel fixes; `snippets/doha.xml` pins that
branch. Commit and push kernel changes there, then run a syncing build.
`patches/kernel/motorola/msm-4.14.patch` is the exception: it holds the IPA
SSR guards and watchdog configs until the same commits land on `beta`. Do not
keep a fix in both places; delete the kit patch once `beta` carries it.

## Gotchas

- `device/motorola/amogus_doha/kernel-headers` must be an empty **file**,
  created at build time, not committed. A directory shadows bionic's headers
  and breaks the compile. Real headers come from
  `PRODUCT_VENDOR_KERNEL_HEADERS`.
- `build.sh` refuses to run with a dirty `default.xml`; commit first or set
  `SKIP_SYNC=1`. An uncommitted `snippets/doha.xml` silently does nothing.
- Run `mka bacon` only. Adding `target-files-package` races bacon's cleanup
  of the staging dir.
- crDroid's `bacon` **moves** the OTA zip to `crDroidAndroid-<version>.zip`
  and deletes the target-files intermediates, so
  `out/target/product/amogus_doha/` has no `lineage_<device>-ota.zip` and no
  `IMAGES/` directory afterwards. Images come from `PRODUCT_OUT`.
  `build.sh` handles this; don't reintroduce LineageOS's
  `-samefile`/`IMAGES` logic.
- crDroid version numbers and the Android version differ: branch `17.0` is
  crDroid **13.2**, and the zip is
  `crDroidAndroid-17.0-<date>-amogus_doha-v13.2.zip`.
- Removing a package from `PRODUCT_PACKAGES` does not shrink fixed
  partitions. `build.sh` runs `mka installclean` while a stale AudioFX APK
  is staged; `FORCE_INSTALLCLEAN=1` forces it. A module-level clean does not
  fix a stale Launcher3 `resources.arsc` — delete `out/`.
- `repo sync` (without `SKIP_SYNC=1`) overwrites local changes in every
  project, patched or not. An interrupted sync can leave a project with every
  file staged as deleted; find them with
  `repo forall -c 'git diff --cached --quiet || echo $REPO_PATH'` and
  `git -C <project> checkout -f HEAD -- .`.
- The released build is `userdebug`, unsigned (AOSP test keys), no GApps.
  crDroid sets `PRODUCT_NOT_DEBUGGABLE_IN_USERDEBUG`, so both `userdebug` and
  `user` report `ro.build.type=user`/`ro.debuggable=0`; there is no `adb root`
  or shell `dmesg`, and pstore is read from recovery. It also no longer
  carries the docker-lineage-cicd SafetyNet patch: crDroid's `system/core`
  spoofs SafetyNet itself (`SPOOF_SAFETYNET=1` in `init/Android.bp`). That
  spoof does not make Play Integrity pass on doha; the vendor keymaster
  refuses attestation (`-10003`). See the README section "Play Integrity" and
  `tools/integrity-setup.sh`. Never ship or commit a keybox.
- `vendor/extra/` exists only for `ADB_KEY` builds, is `rm -rf`'d every run,
  and must never be committed. Without `ADB_KEY`, stale key files in `out/`
  fail the build by design.

## Commit convention

Commit subjects are lowercase, use an area prefix and imperative mood, no
period (`build.sh:`, `kernel:`, `device:`, `tools:`, `docs:`, `sepolicy:`,
`snippets:`), optionally ending with a tracking issue such as
`(doha_android#49)`; that suffix appears in only a small minority of commits.
Merge commits follow
`Merge <branch> into <branch>: <summary> (doha_android#N)`.
