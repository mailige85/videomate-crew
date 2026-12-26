#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# Build a fully static ffmpeg CLI for Android arm64-v8a (bionic, API 24).
#
# Why this exists
#   * the app re-encodes video to burn a watermark (needs libx264 + freetype)
#   * yt-dlp needs ffmpeg to merge video+audio streams
#   * Android 10+ refuses execve() from an app's writable data dir, so the
#     binary is shipped inside the APK as lib/arm64-v8a/libffmpeg.so, where
#     exec is allowed; tools/patch-elf-tls-align.py fixes bionic's 64-byte TLS
#     alignment requirement for static arm64 executables.
#
# Version notes
#   ffmpeg 5.1.4 is the newest release whose drawtext filter needs only
#   libfreetype. From 6.0 on, drawtext hard-requires libharfbuzz (<hb.h> is
#   included unconditionally) - extra cross-build, no benefit for plain text.
#
# Output: .ffmpeg-build/build/ffmpeg-android-arm64
#         copied to app/libs/android-v8/libffmpeg.so
# Needs:  Linux x86_64, curl/tar/xz/bzip2, make, pkg-config, ~7 GB free, 15-40 min
# ---------------------------------------------------------------------------
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WORK="${WORK_DIR:-$ROOT/.ffmpeg-build}"
NDK="$WORK/android-ndk-r25b"
FFMPEG_VER=5.1.4
FREETYPE_VER=2.13.2
API=24
ABI=aarch64-linux-android
NDK_URL="https://dl.google.com/android/repository/android-ndk-r25b-linux.zip"

mkdir -p "$WORK" && cd "$WORK"

# ── 1. NDK ──────────────────────────────────────────────────────────────────
if [ ! -d "$NDK" ]; then
  echo "== downloading NDK r25b (~500 MB) =="
  [ -f ndk.zip ] || curl -fL --retry 3 -o ndk.zip "$NDK_URL"
  unzip -q -o ndk.zip
fi
TC="$NDK/toolchains/llvm/prebuilt/linux-x86_64"
export CC="$TC/bin/${ABI}${API}-clang"
export CXX="$TC/bin/${ABI}${API}-clang++"
export AR="$TC/bin/llvm-ar"
export NM="$TC/bin/llvm-nm"
export RANLIB="$TC/bin/llvm-ranlib"
export STRIP="$TC/bin/llvm-strip"
SYSROOT="$TC/sysroot"

# ── 2. sources ──────────────────────────────────────────────────────────────
mkdir -p src && cd src
[ -f ffmpeg.tar.gz ] || curl -fL --retry 3 -o ffmpeg.tar.gz \
  "https://github.com/FFmpeg/FFmpeg/archive/refs/tags/n${FFMPEG_VER}.tar.gz"
[ -f x264.tar.gz ] || curl -fL --retry 3 -o x264.tar.gz \
  "https://github.com/mirror/x264/archive/refs/heads/stable.tar.gz"
# official dist tarball: the GitHub archive lacks src/dlg, so make tries to run
# `git submodule` and fails
[ -f freetype.tar.xz ] || curl -fL --retry 3 -o freetype.tar.xz \
  "https://download.savannah.gnu.org/releases/freetype/freetype-${FREETYPE_VER}.tar.xz"
[ -d "FFmpeg-n${FFMPEG_VER}" ] || tar xf ffmpeg.tar.gz
[ -d x264-stable ] || { tar xf x264.tar.gz && mv x264-stable x264; }
[ -d "freetype-${FREETYPE_VER}" ] || tar xmf freetype.tar.xz
cd "$WORK"

BUILD="$WORK/build"
PREFIX="$BUILD/deps"
BIN="$BUILD/fakebin"
mkdir -p "$PREFIX" "$BIN"
ln -sf "$CC" "$BIN/${ABI}-gcc"
ln -sf "$CXX" "$BIN/${ABI}-g++"
ln -sf "$AR" "$BIN/${ABI}-ar"
ln -sf "$RANLIB" "$BIN/${ABI}-ranlib"
ln -sf "$STRIP" "$BIN/${ABI}-strip"
ln -sf "$NM" "$BIN/${ABI}-nm"
ln -sf "$TC/bin/llvm-strings" "$BIN/${ABI}-strings"
ln -sf "$TC/bin/llvm-objcopy" "$BIN/${ABI}-objcopy"
ln -sf "$TC/bin/llvm-objdump" "$BIN/${ABI}-objdump"
export PATH="$BIN:$PATH"
export PKG_CONFIG=/bin/false          # host pkg-config must not leak in here

# ── 3. x264 (H.264 encoder for the watermark re-encode) ─────────────────────
if [ ! -f "$PREFIX/lib/libx264.a" ]; then
  echo "== building x264 =="
  cd "$WORK/src/x264"
  ./configure --prefix="$PREFIX" --host="$ABI" --cross-prefix="$BIN/${ABI}-" \
    --enable-static --enable-pic --disable-cli --disable-opencl \
    --extra-cflags="-fPIC -O2 --sysroot=$SYSROOT" \
    --extra-ldflags="--sysroot=$SYSROOT" > "$BUILD/x264.log" 2>&1 \
    || { tail -40 "$BUILD/x264.log"; exit 1; }
  make -j"$(nproc)" >> "$BUILD/x264.log" 2>&1 || { tail -40 "$BUILD/x264.log"; exit 1; }
  make install >> "$BUILD/x264.log" 2>&1
fi

# ── 4. freetype (drawtext font rasteriser) ──────────────────────────────────
if [ ! -f "$PREFIX/lib/libfreetype.a" ]; then
  echo "== building freetype =="
  cd "$WORK/src/freetype-${FREETYPE_VER}"
  ./configure --prefix="$PREFIX" --host="$ABI" --enable-static --disable-shared \
    --without-harfbuzz --without-brotli --without-bzip2 --without-png --without-zlib \
    CFLAGS="-fPIC -O2 --sysroot=$SYSROOT" LDFLAGS="--sysroot=$SYSROOT" \
    > "$BUILD/freetype.log" 2>&1 || { tail -40 "$BUILD/freetype.log"; exit 1; }
  make -j"$(nproc)" >> "$BUILD/freetype.log" 2>&1 || { tail -40 "$BUILD/freetype.log"; exit 1; }
  make install >> "$BUILD/freetype.log" 2>&1
fi

# ── 5. ffmpeg ───────────────────────────────────────────────────────────────
echo "== configuring ffmpeg $FFMPEG_VER =="
export PKG_CONFIG=/usr/bin/pkg-config
export PKG_CONFIG_PATH="$PREFIX/lib/pkgconfig:$PREFIX/share/pkgconfig"
cd "$WORK/src/FFmpeg-n${FFMPEG_VER}"
("./configure" \
  --prefix="$BUILD/out" \
  --target-os=android --arch=aarch64 --cpu=armv8-a \
  --enable-cross-compile --sysroot="$SYSROOT" \
  --cc="$CC" --cxx="$CXX" --ar="$AR" --ranlib="$RANLIB" --strip="$STRIP" --nm="$NM" \
  --enable-static --disable-shared --enable-pic \
  --disable-doc --disable-htmlpages --disable-manpages --disable-symver \
  --disable-ffplay --disable-ffprobe --disable-debug \
  --enable-gpl --enable-libx264 --enable-libfreetype --pkg-config-flags=--static \
  --extra-cflags="-I$PREFIX/include -O2 -fPIC" \
  --extra-ldflags="-L$PREFIX/lib -static -no-pie") > "$BUILD/ffmpeg-conf.log" 2>&1 \
  || { tail -60 "$BUILD/ffmpeg-conf.log"; exit 1; }
grep -E "^Enabled libx264|^Enabled libfreetype" "$BUILD/ffmpeg-conf.log" || true

echo "== building ffmpeg (the long part) =="
make -j"$(nproc)" > "$BUILD/ffmpeg-build.log" 2>&1 \
  || { tail -60 "$BUILD/ffmpeg-build.log"; exit 1; }

cp -f ffmpeg "$BUILD/ffmpeg-android-arm64"
"$STRIP" "$BUILD/ffmpeg-android-arm64"

# bionic: static arm64 executables need PT_TLS alignment >= 64
python3 "$ROOT/tools/patch-elf-tls-align.py" "$BUILD/ffmpeg-android-arm64"

"$TC/bin/llvm-readelf" -h "$BUILD/ffmpeg-android-arm64" | grep -E "Class|Machine|Type"
"$TC/bin/llvm-readelf" -l "$BUILD/ffmpeg-android-arm64" | grep -i "TLS"
ls -lh "$BUILD/ffmpeg-android-arm64"

# ── 6. drop it where buildozer picks it up ──────────────────────────────────
mkdir -p "$ROOT/app/libs/android-v8"
cp -f "$BUILD/ffmpeg-android-arm64" "$ROOT/app/libs/android-v8/libffmpeg.so"
echo "== done: app/libs/android-v8/libffmpeg.so =="
