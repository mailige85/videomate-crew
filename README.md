# VideoMate Crew 3.1 — Android video downloader (Kivy / buildozer)

A small Android app that downloads video/audio with [yt-dlp](https://github.com/yt-dlp/yt-dlp),
optionally burns a text watermark with a bundled static **ffmpeg**, and can queue
several URLs.

This is a repaired copy of [khuram3818/videomate-crew](https://github.com/khuram3818/videomate-crew):
the upstream repo builds nothing (its CI reports success while producing no APK)
and the watermark path can never work, because no ffmpeg is shipped.

## What was broken upstream

| Problem | Consequence | Fix here |
|---|---|---|
| `buildozer android debug \| tee build.log` | pipe hides buildozer's exit code, step always "succeeds" | `set -o pipefail`, `if-no-files-found: error` |
| No ffmpeg in `assets/`, no packaging rule | `FFMPEG` is empty, watermark silently skipped | static ffmpeg built for arm64 and shipped in `lib/arm64-v8a/libffmpeg.so` |
| `drawtext` without `fontfile=` | ffmpeg fails (no fontconfig on Android) | bundled `assets/font.ttf`, explicit `fontfile=` |
| "Best quality" uses `bestvideo+bestaudio` | needs a merge, fails with no ffmpeg | falls back to a single-file selector when ffmpeg is missing |
| `ffpyplayer` in requirements | unused, heavy, flaky p4a recipe | removed |
| `MANAGE_EXTERNAL_STORAGE` declared, never granted | writes to `/sdcard/Download` fail silently | writes to public Download when writable, else app external files dir; real path shown in UI |
| no README / icon / version | unclear how to build or install | this README, `app/icon.png`, version 3.1 |

## Build

### CI (recommended)

Push to `main` or run *Actions → Build VideoMate Crew APK → Run workflow*.
The APK is uploaded as the `VideoMateCrew-apk` artifact **and** attached to a
`build-<n>` release, which gives a stable download link:

```
https://github.com/<you>/videomate-crew/releases/latest/download/videomatecrew-3.1-arm64-v8a_*.apk
```

First run takes ~30–45 min (Android SDK/NDK download); later runs reuse
`~/.buildozer` and take ~10 min.

### Local (Linux only)

```bash
pip install buildozer
cd app && buildozer -v android debug   # -> app/bin/*.apk
```

## Regenerating the bundled ffmpeg

`app/libs/android-v8/libffmpeg.so` is a fully static AArch64 binary built from
ffmpeg 5.1.4 + x264 + freetype with the NDK (drawtext enabled):

```bash
tools/build-ffmpeg-android.sh        # needs NDK r25b in ./android-ndk-r25b
```

or run the `Build static ffmpeg (arm64)` workflow, which uploads the same file.

## Install / use

1. Copy the APK to the phone, allow "install unknown apps", open it.
2. Paste a URL → **Fetch** → pick quality → **Download now** (or **+ Queue**).
3. Files land in `/sdcard/Download/VideoMate`, or in
   `/sdcard/Android/data/com.videomate.videomatecrew/files/Download` when the
   public folder is not writable (Android 11+ without "all files access").
4. The header shows `✅ ffmpeg (bundled)` when watermarking is available;
   if it shows `⚠ no ffmpeg` the app still downloads, just without the watermark.

## Known limits

- Debug-signed APK (fine for personal install, not for Play Store).
- YouTube increasingly wants a JS runtime / PO tokens; yt-dlp in-app may hit
  "sign in to confirm you're not a bot" on some videos. That is a yt-dlp issue,
  not an app bug — exporting cookies is not implemented here.
- Only `arm64-v8a` is built.
- Watermark re-encodes with libx264 `ultrafast`, so long videos take a while.

## License

Upstream ships no license. This copy keeps the same status: personal use.
yt-dlp (Unlicense), ffmpeg (GPL, built with `--enable-gpl`), Kivy (MIT) keep
their own licenses — the ffmpeg binary is GPL because of x264.
