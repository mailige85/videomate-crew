[app]
title           = VideoMate Crew
package.name    = videomatecrew
package.domain  = com.videomate
source.dir      = .
source.include_exts = py,png,jpg,kv,atlas,so,ttf
version         = 3.1

# ── Requirements ──────────────────────────────────────────────────────────────
# ffpyplayer removed: it was unused and pulled a second ffmpeg build.
# android + pyjnius provide mActivity / getExternalFilesDir / getAssets.
requirements = python3,kivy==2.3.2,yt-dlp==2026.12.12,certifi,requests,urllib3,android,pyjnius

# ── Android ───────────────────────────────────────────────────────────────────
android.permissions = INTERNET, READ_EXTERNAL_STORAGE, WRITE_EXTERNAL_STORAGE

android.api       = 33
android.minapi    = 24
android.ndk       = 25b
android.ndk_api   = 24
android.archs     = arm64-v8a

android.release_artifact = apk
android.accept_sdk_license = True

# Static ffmpeg CLI (drawtext + libx264 + freetype) built by tools/build-ffmpeg-android.sh.
# Shipped in lib/arm64-v8a/ so Android extracts it as an executable file; the app's
# writable data dir is exec-blocked on Android 10+.
android.add_libs_arm64_v8a = libs/android-v8/libffmpeg.so

# TTF used by drawtext (Android has no fontconfig)
android.add_assets = assets/font.ttf:font.ttf

# Entrypoint / theme
android.entrypoint = org.kivy.android.PythonActivity
android.apptheme   = @android:style/Theme.NoTitleBar

# ── Orientation ───────────────────────────────────────────────────────────────
orientation = portrait
fullscreen  = 0

# ── Icon ──────────────────────────────────────────────────────────────────────
icon.filename    = %(source.dir)s/icon.png
presplash.color  = #0D0D0D

[buildozer]
log_level    = 2
warn_on_root = 1
