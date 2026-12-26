#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# macOS 15 / Xcode reproducible dependency builder for warsaw-port v78 zero-VM
# Apple ID / App Store / iCloud / standalone APNs stack.
#
# Builds:
#   - $OUT_DIR/arm64e/libmbedcrypto_arm64e.a    (MbedTLS v3.6.2 / 107ea89)
#   - $OUT_DIR/arm64e/libapple_auth_adi_arm64e.a (apple-auth v0.1.3 / 98c862f, MIT)
#   - $OUT_DIR/arm64/lib/libunicorn_arm64.a     (Unicorn 2.1.1, strict W^X, GPL-2.0+)
#   - $OUT_DIR/arm64/lib/libipa_nac_ios.a       (WindySha/iOSStore NAC subset, MIT)
#
# Zero Apple proprietary binaries are downloaded, stored, or linked.

set -euo pipefail

APPLE_AUTH_SHA="98c862f"
MBEDTLS_SHA="107ea89"
UNICORN_SHA="d568885d64c89db5b9a722f0c1bef05aa92f84ca"   # v2.1.1
IOSSTORE_SHA="9883225cbacb7af257477d009eaa2ef1dda2abba"

OUT_DIR="${OUT_DIR:-${PWD}/v78-deps}"
STAGE_DIR="${STAGE_DIR:-${OUT_DIR}/src}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
IOS_MIN="${IOS_MIN:-26.0}"
JOBS="${JOBS:-$(sysctl -n hw.ncpu 2>/dev/null || echo 4)}"

SDK="$(/usr/bin/xcrun --sdk iphoneos --show-sdk-path)"
CC="$(/usr/bin/xcrun --sdk iphoneos --find clang)"
CXX="$(/usr/bin/xcrun --sdk iphoneos --find clang++)"
AR="$(/usr/bin/xcrun --sdk iphoneos --find ar)"
RANLIB="$(/usr/bin/xcrun --sdk iphoneos --find ranlib)"
LIPO="$(/usr/bin/xcrun --sdk iphoneos --find lipo)"

mkdir -p "$OUT_DIR/arm64e/aa_inc" "$OUT_DIR/arm64/lib" "$OUT_DIR/arm64/include" "$OUT_DIR/arm64/obj/ipa_nac" "$STAGE_DIR"

clone_pinned() {
  local name="$1" url="$2" sha="$3"
  local dir="$STAGE_DIR/$name"
  if [ ! -d "$dir/.git" ]; then
    git clone --filter=blob:none "$url" "$dir"
  fi
  if ! git -C "$dir" cat-file -e "${sha}^{commit}" 2>/dev/null; then
    git -C "$dir" fetch --depth=1 origin "$sha" 2>/dev/null || git -C "$dir" fetch origin
  fi
  git -C "$dir" checkout --force "$sha"
  if [ -f "$dir/.gitmodules" ]; then
    git -C "$dir" submodule update --init --recursive --depth=1
  fi
}

echo "==> [1/4] Fetching pinned upstream dependencies..."
clone_pinned "mbedtls" "https://github.com/Mbed-TLS/mbedtls.git" "$MBEDTLS_SHA"
clone_pinned "apple-auth" "https://github.com/apple-auth/apple-auth.git" "$APPLE_AUTH_SHA"
clone_pinned "unicorn-2.1.1" "https://github.com/unicorn-engine/unicorn.git" "$UNICORN_SHA"
clone_pinned "iOSStore" "https://github.com/WindySha/iOSStore.git" "$IOSSTORE_SHA"

echo "==> [2/4] Building MbedTLS 3.6.2 (arm64e iOS ${IOS_MIN})..."
MBED_SRC="$STAGE_DIR/mbedtls"
MBED_BUILD="$STAGE_DIR/mbedtls-build-arm64e"
if [ ! -s "$OUT_DIR/arm64e/libmbedcrypto_arm64e.a" ] || [ "${FORCE_REBUILD:-0}" = "1" ]; then
  rm -rf "$MBED_BUILD"
  cmake -S "$MBED_SRC" -B "$MBED_BUILD" -G Ninja \
    -DCMAKE_SYSTEM_NAME=iOS \
    -DCMAKE_OSX_SYSROOT="$SDK" \
    -DCMAKE_OSX_ARCHITECTURES=arm64e \
    -DCMAKE_OSX_DEPLOYMENT_TARGET="$IOS_MIN" \
    -DCMAKE_C_COMPILER="$CC" \
    -DCMAKE_C_FLAGS="-target arm64e-apple-ios${IOS_MIN} -O2" \
    -DENABLE_TESTING=OFF \
    -DENABLE_PROGRAMS=OFF \
    -DUSE_STATIC_MBEDTLS_LIBRARY=ON \
    -DUSE_SHARED_MBEDTLS_LIBRARY=OFF \
    -DMBEDTLS_FATAL_WARNINGS=OFF
  cmake --build "$MBED_BUILD" --target mbedcrypto -j "$JOBS"
  cp -f "$MBED_BUILD/library/libmbedcrypto.a" "$OUT_DIR/arm64e/libmbedcrypto_arm64e.a"
fi
ln -sfn "$MBED_SRC" "$OUT_DIR/mbedtls"
"$LIPO" -info "$OUT_DIR/arm64e/libmbedcrypto_arm64e.a" | grep -q "arm64e"

echo "==> [3/4] Building apple-auth ADI core (arm64e iOS ${IOS_MIN})..."
AA_SRC="$STAGE_DIR/apple-auth"
AA_BUILD="$STAGE_DIR/apple-auth-build-arm64e"
AA_PATCH="$SCRIPT_DIR/apple-auth-store-v1-md.patch"
if [ -f "$AA_PATCH" ]; then
  if git -C "$AA_SRC" apply --reverse --check "$AA_PATCH" 2>/dev/null; then
    echo "  [skip] apple-auth-store-v1-md.patch (already applied)"
  else
    git -C "$AA_SRC" apply "$AA_PATCH"
    echo "  [ok]   applied apple-auth-store-v1-md.patch"
  fi
fi
if [ ! -s "$OUT_DIR/arm64e/libapple_auth_adi_arm64e.a" ] || [ "${FORCE_REBUILD:-0}" = "1" ]; then
  rm -rf "$AA_BUILD" "$OUT_DIR/arm64e/aa_obj"
  mkdir -p "$OUT_DIR/arm64e/aa_obj"
  # Locate ADI core C++ sources directly (avoids pulling optional CLI/Swift/Python targets).
  if [ -d "$AA_SRC/src" ]; then
    mapfile_list=$(find "$AA_SRC/src" -maxdepth 3 -name '*.cpp' ! -name '*test*' ! -name '*main*' ! -name '*cli*' ! -name '*server*' ! -name '*daemon*' | sort)
  else
    mapfile_list=""
  fi
  if [ -f "$AA_SRC/CMakeLists.txt" ] && [ -z "$mapfile_list" ]; then
    cmake -S "$AA_SRC" -B "$AA_BUILD" -G Ninja \
      -DCMAKE_SYSTEM_NAME=iOS \
      -DCMAKE_OSX_SYSROOT="$SDK" \
      -DCMAKE_OSX_ARCHITECTURES=arm64e \
      -DCMAKE_OSX_DEPLOYMENT_TARGET="$IOS_MIN" \
      -DCMAKE_C_COMPILER="$CC" \
      -DCMAKE_CXX_COMPILER="$CXX" \
      -DCMAKE_CXX_FLAGS="-target arm64e-apple-ios${IOS_MIN} -std=c++20 -O2" \
      -DMBEDTLS_INCLUDE_DIR="$MBED_SRC/include" \
      -DBUILD_TESTING=OFF
    cmake --build "$AA_BUILD" -j "$JOBS"
    AA_LIB="$(find "$AA_BUILD" -name '*apple_auth*.a' | head -n 1)"
    test -n "$AA_LIB"
    cp -f "$AA_LIB" "$OUT_DIR/arm64e/libapple_auth_adi_arm64e.a"
  else
    # Compile apple-auth ADI core sources directly against MbedTLS headers.
    AA_OBJS=()
    for s in $mapfile_list; do
      obj="$OUT_DIR/arm64e/aa_obj/$(echo "${s#$AA_SRC/}" | tr '/' '_').o"
      AA_OBJS+=("$obj")
      "$CXX" -target "arm64e-apple-ios${IOS_MIN}" -isysroot "$SDK" \
        -std=c++20 -O2 \
        -I"$AA_SRC/include" -I"$AA_SRC/src" -I"$MBED_SRC/include" \
        -c "$s" -o "$obj"
    done
    test "${#AA_OBJS[@]}" -gt 0 || { echo "ERROR: no apple-auth C++ sources found under $AA_SRC" >&2; exit 1; }
    rm -f "$OUT_DIR/arm64e/libapple_auth_adi_arm64e.a"
    "$AR" rcs "$OUT_DIR/arm64e/libapple_auth_adi_arm64e.a" "${AA_OBJS[@]}"
    "$RANLIB" "$OUT_DIR/arm64e/libapple_auth_adi_arm64e.a"
  fi
fi
# Expose include directory for <apple_auth/*.hpp>
ln -sfn "$AA_SRC" "$OUT_DIR/apple-auth"
if [ -d "$AA_SRC/include" ]; then
  cp -rf "$AA_SRC/include/"* "$OUT_DIR/arm64e/aa_inc/" 2>/dev/null || true
fi
"$LIPO" -info "$OUT_DIR/arm64e/libapple_auth_adi_arm64e.a" | grep -q "arm64e"

echo "==> [4/4] Building Unicorn 2.1.1 (pure arm64 non-PAC strict W^X) + iOSStore NAC subset..."
UC_SRC="$STAGE_DIR/unicorn-2.1.1"
UC_BUILD="$STAGE_DIR/unicorn-build-arm64"
python3 - "$UC_SRC" <<'PYWX'
import pathlib, sys
root = pathlib.Path(sys.argv[1])
tb_gen = root / "qemu/accel/tcg/translate-all.c"
txt = tb_gen.read_text(encoding="utf-8")
if "RW_IOS_STRICT_WX_PATCHED" not in txt:
    assert "MAP_PRIVATE | MAP_ANONYMOUS" in txt, "unexpected Unicorn translate-all.c layout"
    txt = txt.replace(
        "PROT_READ | PROT_WRITE | PROT_EXEC",
        "PROT_READ | PROT_WRITE /* RW_IOS_STRICT_WX_PATCHED */",
    )
    tb_gen.write_text(txt, encoding="utf-8")
PYWX

if [ ! -s "$OUT_DIR/arm64/lib/libunicorn_arm64.a" ] || [ "${FORCE_REBUILD:-0}" = "1" ]; then
  rm -rf "$UC_BUILD"
  cmake -S "$UC_SRC" -B "$UC_BUILD" -G Ninja \
    -DCMAKE_SYSTEM_NAME=iOS \
    -DCMAKE_OSX_ARCHITECTURES=arm64 \
    -DCMAKE_OSX_SYSROOT="$SDK" \
    -DCMAKE_OSX_DEPLOYMENT_TARGET="$IOS_MIN" \
    -DCMAKE_C_COMPILER="$CC" \
    -DCMAKE_CXX_COMPILER="$CXX" \
    -DCMAKE_AR="$AR" \
    -DCMAKE_RANLIB="$RANLIB" \
    -DCMAKE_C_FLAGS="-target arm64-apple-ios${IOS_MIN} -O2" \
    -DCMAKE_CXX_FLAGS="-target arm64-apple-ios${IOS_MIN} -O2" \
    -DUNICORN_ARCH="aarch64" \
    -DBUILD_SHARED_LIBS=OFF \
    -DUNICORN_BUILD_TESTS=OFF \
    -DUNICORN_INSTALL=OFF
  cmake --build "$UC_BUILD" --target unicorn-static -j "$JOBS"
  cp -f "$UC_BUILD/libunicorn.a" "$OUT_DIR/arm64/lib/libunicorn_arm64.a"
fi
cp -rf "$UC_SRC/include/unicorn" "$OUT_DIR/arm64/include/"
"$LIPO" -info "$OUT_DIR/arm64/lib/libunicorn_arm64.a" | grep -q "architecture: arm64$"

IOSSTORE_CPP="$STAGE_DIR/iOSStore/app/src/main/cpp"
SRCS=(
  assets/apfs.cpp assets/decmpfs.cpp assets/dyld_cache.cpp assets/dyld_export.cpp
  assets/lzbitmap.cpp assets/lzfse.cpp assets/sap_aea.cpp assets/sap_archive.cpp
  assets/sap_remote.cpp assets/sap_system_os.cpp
  core/bytes.cpp core/compress.cpp core/crypto.cpp core/crypto_aes.cpp
  core/crypto_p256.cpp core/crypto_rsa.cpp core/der.cpp core/error.cpp
  core/fmt.cpp core/fs.cpp core/http.cpp core/io.cpp core/json.cpp
  core/log.cpp core/operation.cpp core/strings.cpp core/timeutil.cpp
  core/url.cpp core/zip.cpp
  emu/unicorn_engine.cpp
  sap/arm64_compat.cpp sap/machfixups.cpp sap/machimage.cpp
  sap/sap_images.cpp sap/sap_machine.cpp sap/sap_prelinked.cpp
  sap/sap_shims.cpp sap/sap_util.cpp
)
if [ ! -s "$OUT_DIR/arm64/lib/libipa_nac_ios.a" ] || [ "${FORCE_REBUILD:-0}" = "1" ]; then
  OBJS=()
  for rel in "${SRCS[@]}"; do
    obj="$OUT_DIR/arm64/obj/ipa_nac/${rel//\//_}"
    obj="${obj%.cpp}.o"
    OBJS+=("$obj")
    "$CXX" -target "arm64-apple-ios${IOS_MIN}" -isysroot "$SDK" \
      -std=c++20 -O2 -I"$IOSSTORE_CPP" -isystem "$OUT_DIR/arm64/include" \
      -c "$IOSSTORE_CPP/$rel" -o "$obj"
  done
  rm -f "$OUT_DIR/arm64/lib/libipa_nac_ios.a"
  "$AR" rcs "$OUT_DIR/arm64/lib/libipa_nac_ios.a" "${OBJS[@]}"
  "$RANLIB" "$OUT_DIR/arm64/lib/libipa_nac_ios.a"
fi
"$LIPO" -info "$OUT_DIR/arm64/lib/libipa_nac_ios.a" | grep -q "architecture: arm64$"
ln -sfn "$STAGE_DIR/iOSStore" "$OUT_DIR/arm64/iOSStore"

echo "DONE: v78 zero-VM deps built under $OUT_DIR"
ls -lh \
  "$OUT_DIR/arm64e/libmbedcrypto_arm64e.a" \
  "$OUT_DIR/arm64e/libapple_auth_adi_arm64e.a" \
  "$OUT_DIR/arm64/lib/libunicorn_arm64.a" \
  "$OUT_DIR/arm64/lib/libipa_nac_ios.a"
