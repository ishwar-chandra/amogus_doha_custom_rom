# doha OTA feed

In-repo OTA feeds for crDroid 13 (`amogus_doha`), published by `tools/gcp-build.sh ota`
and promoted from `test` to `debloat` by `tools/gcp-build.sh promote`.

- `debloat/doha.json`, `debloat/doha_changelog.txt` — debloat build feed (EROFS + NikGapps)
- `vanilla/doha.json`, `vanilla/doha_changelog.txt` — vanilla build feed (EROFS, no GApps)
- `test/doha.json`, `test/doha_changelog.txt` — maintainer test feed (created on demand)
