#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# macOS 15 / Xcode reproducible dependency builder for warsaw-port v78 zero-VM
# Apple ID / App Store / iCloud / standalone APNs stack.
#
# Builds:
#   - $OUT_DIR/arm64e/libmbedcrypto_arm64e.a    (MbedTLS v3.6.2 / 107ea89)
#   - $OUT_DIR/arm64e/libapple_auth_adi_arm64e.a (apple-auth v0.1.6 / e8d4002, MIT)
#   - $OUT_DIR/arm64/lib/libunicorn_arm64.a     (Unicorn 2.1.1, strict W^X, GPL-2.0+)
#   - $OUT_DIR/arm64/lib/libipa_nac_ios.a       (WindySha/iOSStore NAC subset, MIT)
#
# Zero Apple proprietary binaries are downloaded, stored, or linked.

set -euo pipefail

APPLE_AUTH_SHA="e8d4002c6eb51944d5aa05b0f45d035205939e0b"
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
  cmake --build "$MBED_BUILD" --target mbedcrypto mbedx509 -j "$JOBS"
  /usr/bin/libtool -static -o "$OUT_DIR/arm64e/libmbedcrypto_arm64e.a" \
    "$MBED_BUILD/library/libmbedcrypto.a" \
    "$MBED_BUILD/library/libmbedx509.a"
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
# Always expose include directory + static export.h for <apple_auth/*.hpp>
mkdir -p "$OUT_DIR/arm64e/aa_inc/apple_auth"
if [ -d "$AA_SRC/include" ]; then
  cp -rf "$AA_SRC/include/"* "$OUT_DIR/arm64e/aa_inc/" 2>/dev/null || true
fi
cat > "$OUT_DIR/arm64e/aa_inc/apple_auth/export.h" <<'EXPORT_EOF'
#ifndef APPLE_AUTH_EXPORT_H
#define APPLE_AUTH_EXPORT_H
#define APPLE_AUTH_EXPORT
#define APPLE_AUTH_NO_EXPORT
#ifndef APPLE_AUTH_DEPRECATED
#  define APPLE_AUTH_DEPRECATED __attribute__((__deprecated__))
#endif
#ifndef APPLE_AUTH_DEPRECATED_EXPORT
#  define APPLE_AUTH_DEPRECATED_EXPORT APPLE_AUTH_EXPORT APPLE_AUTH_DEPRECATED
#endif
#ifndef APPLE_AUTH_DEPRECATED_NO_EXPORT
#  define APPLE_AUTH_DEPRECATED_NO_EXPORT APPLE_AUTH_NO_EXPORT APPLE_AUTH_DEPRECATED
#endif
#endif
EXPORT_EOF
ln -sfn "$AA_SRC" "$OUT_DIR/apple-auth"

if [ ! -s "$OUT_DIR/arm64e/libapple_auth_adi_arm64e.a" ] || [ "${FORCE_REBUILD:-0}" = "1" ]; then
  rm -rf "$AA_BUILD" "$OUT_DIR/arm64e/aa_obj"
  mkdir -p "$OUT_DIR/arm64e/aa_obj"
  # Exact static core + store source list from apple-auth v0.1.6 CMakeLists.txt
  # (avoids pulling client/appstore/archive/testflight targets that need curl/nlohmann_json).
  AA_SRCS=(
    src/adi/core.cpp
    src/adi/key_derivation.cpp
    src/adi/file_key/mutation.cpp
    src/adi/state.cpp
    src/adi/otp.cpp
    src/adi/mac.cpp
    src/adi/android.cpp
    src/adi/ios.cpp
    src/adi/parameters.cpp
    src/adi/provisioning.cpp
    src/adi/provisioning/mixer.cpp
    src/adi/provisioning/seed.cpp
    src/api/c_api.cpp
    src/crypto/crypto.cpp
    src/crypto/session_crypto.cpp
    src/crypto/srp.cpp
    src/sap/session.cpp
    src/sap/certificate.cpp
    src/store/core.cpp
  )
  AA_OBJS=()
  for rel in "${AA_SRCS[@]}"; do
    s="$AA_SRC/$rel"
    test -f "$s" || { echo "ERROR: missing apple-auth source $s" >&2; exit 1; }
    obj="$OUT_DIR/arm64e/aa_obj/${rel//\//_}.o"
    AA_OBJS+=("$obj")
    "$CXX" -target "arm64e-apple-ios${IOS_MIN}" -isysroot "$SDK" \
      -std=c++20 -O2 -DAPPLE_AUTH_STATIC_DEFINE \
      -I"$OUT_DIR/arm64e/aa_inc" -I"$AA_SRC/include" -I"$AA_SRC/src" -I"$MBED_SRC/include" \
      -c "$s" -o "$obj"
  done
  test "${#AA_OBJS[@]}" -gt 0 || { echo "ERROR: no apple-auth C++ sources found under $AA_SRC" >&2; exit 1; }
  rm -f "$OUT_DIR/arm64e/libapple_auth_adi_arm64e.a"
  "$AR" rcs "$OUT_DIR/arm64e/libapple_auth_adi_arm64e.a" "${AA_OBJS[@]}"
  "$RANLIB" "$OUT_DIR/arm64e/libapple_auth_adi_arm64e.a"
fi
"$LIPO" -info "$OUT_DIR/arm64e/libapple_auth_adi_arm64e.a" | grep -q "arm64e"

echo "==> [4/4] Building Unicorn 2.1.1 (pure arm64 non-PAC strict W^X) + iOSStore NAC subset..."
UC_SRC="$STAGE_DIR/unicorn-2.1.1"
UC_BUILD="$STAGE_DIR/unicorn-build-arm64"
# Unicorn 2.1.1 iOS arm64 strict W^X patch (no MAP_JIT, no SPRR on Qualcomm Oryon):
# 1. alloc_code_gen_buffer() allocates PROT_WRITE | PROT_READ (never RWX).
# 2. Unwrap HAVE_PTHREAD_JIT_PROTECT guard around tb_exec_unlock() in tb_gen_code().
# 3. Implement tb_exec_is_locked()/tb_exec_change() via mprotect(RW <-> RX) in
#    translate-all.c, tracking uc->current_executable without SPRR registers.
python3 - "$UC_SRC" <<'PYWX'
import pathlib, sys
root = pathlib.Path(sys.argv[1])
tb_gen = root / "qemu/accel/tcg/translate-all.c"
txt = tb_gen.read_text(encoding="utf-8")
marker = "ipatool_jit_write_protect"
if marker not in txt:
    old_prot = "int prot = PROT_WRITE | PROT_READ | PROT_EXEC;"
    assert txt.count(old_prot) == 1, f"expected 1 alloc_code_gen_buffer prot line, got {txt.count(old_prot)}"
    txt = txt.replace(old_prot, "int prot = PROT_WRITE | PROT_READ; /* RW_IOS_STRICT_WX_PATCHED */", 1)

    old_unlock = (
        "#ifdef HAVE_PTHREAD_JIT_PROTECT\n"
        "    tb_exec_unlock(cpu->uc);\n"
        "#endif"
    )
    assert txt.count(old_unlock) == 1, f"expected 1 HAVE_PTHREAD_JIT_PROTECT tb_exec_unlock guard, got {txt.count(old_unlock)}"
    txt = txt.replace(old_unlock, "    tb_exec_unlock(cpu->uc); /* RW_IOS_STRICT_WX_PATCHED */", 1)

    old_tb_fn = (
        "#if defined(__APPLE__) && defined(HAVE_PTHREAD_JIT_PROTECT) && defined(HAVE_SPRR) && (defined(__arm__) || defined(__aarch64__))\n"
        "static bool tb_exec_is_locked(struct uc_struct *uc)\n"
    )
    assert txt.count(old_tb_fn) == 1, f"expected 1 tb_exec_is_locked block, got {txt.count(old_tb_fn)}"
    new_tb_fn = (
        "void ipatool_jit_write_protect(struct uc_struct *uc, int enabled);\n"
        "#if defined(__ENVIRONMENT_IPHONE_OS_VERSION_MIN_REQUIRED__) && (defined(__arm__) || defined(__aarch64__))\n"
        "void ipatool_jit_write_protect(struct uc_struct *uc, int enabled)\n"
        "{\n"
        "    TCGContext *ctx = uc->tcg_ctx;\n"
        "    if (ctx && ctx->initial_buffer &&\n"
        "        mprotect(ctx->initial_buffer, ctx->initial_buffer_size,\n"
        "                 PROT_READ | (enabled ? PROT_EXEC : PROT_WRITE)) != 0) {\n"
        "        perror(\"protect Unicorn translation buffer\");\n"
        "        abort();\n"
        "    }\n"
        "}\n"
        "static bool tb_exec_is_locked(struct uc_struct *uc)\n"
        "{\n"
        "    return uc->current_executable;\n"
        "}\n"
        "static void tb_exec_change(struct uc_struct *uc, bool executable)\n"
        "{\n"
        "    if (uc->current_executable != executable) {\n"
        "        ipatool_jit_write_protect(uc, executable);\n"
        "        uc->current_executable = executable;\n"
        "    }\n"
        "}\n"
        "#elif defined(__APPLE__) && defined(HAVE_PTHREAD_JIT_PROTECT) && defined(HAVE_SPRR) && (defined(__arm__) || defined(__aarch64__))\n"
        "static bool tb_exec_is_locked(struct uc_struct *uc)\n"
    )
    txt = txt.replace(old_tb_fn, new_tb_fn, 1)
    assert "PROT_WRITE | PROT_READ | PROT_EXEC" not in txt, "leftover RWX prot in translate-all.c"
    tb_gen.write_text(txt, encoding="utf-8")
    print("  [ok]   patched Unicorn 2.1.1 translate-all.c for iOS arm64 strict W^X (mprotect RW<->RX)")
else:
    print("  [skip] Unicorn 2.1.1 translate-all.c strict W^X already patched")
PYWX

if [ ! -s "$OUT_DIR/arm64/lib/libunicorn_arm64.a" ] || ! nm "$OUT_DIR/arm64/lib/libunicorn_arm64.a" 2>/dev/null | grep -F "ipatool_jit_write_protect" >/dev/null || [ "${FORCE_REBUILD:-0}" = "1" ]; then
  rm -rf "$UC_BUILD"
  UC_CC="$CC"
  UC_CXX="$CXX"
  UC_WRAP_DIR=""
  if [ "$(uname -m)" = "x86_64" ]; then
    # On Intel x86_64 macOS hosts, Unicorn 2.1.1's CMakeLists.txt invokes qemu/configure
    # without --cpu=aarch64 or the iOS target triple/sysroot, causing configure to pick
    # host x86_64 flags (-m64 -mcx16 -arch x86_64) and miss CONFIG_INT128.
    python3 - "$UC_SRC/CMakeLists.txt" <<'PYUCCMAKE'
import pathlib, sys
p = pathlib.Path(sys.argv[1])
txt = p.read_text(encoding="utf-8")
marker = "# RW_IOS_CROSS_ARM64"
if marker not in txt:
    t1 = "    elseif(ANDROID_ABI)"
    r1 = (
        f"    elseif(CMAKE_SYSTEM_NAME STREQUAL \"iOS\") {marker}\n"
        "        set(UNICORN_TARGET_ARCH \"aarch64\")\n"
        "        set(UNICORN_CFLAGS \"\")\n"
        + t1
    )
    assert txt.count(t1) == 1, f"expected 1 ANDROID_ABI branch, got {txt.count(t1)}"
    txt = txt.replace(t1, r1, 1)

    t2 = "        --cc=${CMAKE_C_COMPILER}\n"
    r2 = "        --cc=${CMAKE_C_COMPILER}\n        --cpu=aarch64\n"
    assert txt.count(t2) == 1, f"expected 1 qemu/configure --cc line, got {txt.count(t2)}"
    txt = txt.replace(t2, r2, 1)

    p.write_text(txt, encoding="utf-8")
    print("  [ok]   patched Unicorn 2.1.1 CMakeLists.txt for x86_64->iOS arm64 cross-compile")
else:
    print("  [skip] Unicorn 2.1.1 CMakeLists.txt x86_64->iOS arm64 already patched")
PYUCCMAKE
    UC_WRAP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/uc-ios-cc.XXXXXX")"
    cat > "$UC_WRAP_DIR/cc" <<EOF
#!/usr/bin/env bash
exec "$CC" -target "arm64-apple-ios${IOS_MIN}" -isysroot "$SDK" "\$@"
EOF
    cat > "$UC_WRAP_DIR/cxx" <<EOF
#!/usr/bin/env bash
exec "$CXX" -target "arm64-apple-ios${IOS_MIN}" -isysroot "$SDK" "\$@"
EOF
    chmod +x "$UC_WRAP_DIR/cc" "$UC_WRAP_DIR/cxx"
    UC_CC="$UC_WRAP_DIR/cc"
    UC_CXX="$UC_WRAP_DIR/cxx"
  fi
  cmake -S "$UC_SRC" -B "$UC_BUILD" -G Ninja \
    -DCMAKE_SYSTEM_NAME=iOS \
    -DCMAKE_OSX_ARCHITECTURES=arm64 \
    -DCMAKE_OSX_SYSROOT="$SDK" \
    -DCMAKE_OSX_DEPLOYMENT_TARGET="$IOS_MIN" \
    -DCMAKE_C_COMPILER="$UC_CC" \
    -DCMAKE_CXX_COMPILER="$UC_CXX" \
    -DCMAKE_AR="$AR" \
    -DCMAKE_RANLIB="$RANLIB" \
    -DCMAKE_C_FLAGS="-target arm64-apple-ios${IOS_MIN} -O2" \
    -DCMAKE_CXX_FLAGS="-target arm64-apple-ios${IOS_MIN} -O2" \
    -DUNICORN_ARCH="aarch64" \
    -DBUILD_SHARED_LIBS=OFF \
    -DUNICORN_BUILD_TESTS=OFF \
    -DUNICORN_INSTALL=OFF
  cmake --build "$UC_BUILD" --target unicorn -j "$JOBS"
  if [ -n "$UC_WRAP_DIR" ]; then
    rm -rf "$UC_WRAP_DIR"
  fi
  UC_ARCHIVES=()
  for a in "$UC_BUILD"/libunicorn-static.a "$UC_BUILD"/libunicorn-common.a "$UC_BUILD"/libaarch64-softmmu.a; do
    if [ -s "$a" ]; then
      UC_ARCHIVES+=("$a")
    fi
  done
  if [ "${#UC_ARCHIVES[@]}" -gt 0 ]; then
    /usr/bin/libtool -static -o "$OUT_DIR/arm64/lib/libunicorn_arm64.a" "${UC_ARCHIVES[@]}"
  elif [ -s "$UC_BUILD/libunicorn.a" ]; then
    cp -f "$UC_BUILD/libunicorn.a" "$OUT_DIR/arm64/lib/libunicorn_arm64.a"
  else
    echo "ERROR: Unicorn static archives not found under $UC_BUILD" >&2
    ls -la "$UC_BUILD" >&2
    exit 1
  fi
  test "$(wc -c < "$OUT_DIR/arm64/lib/libunicorn_arm64.a")" -gt 1048576 || {
    echo "ERROR: libunicorn_arm64.a is unexpectedly small ($(wc -c < "$OUT_DIR/arm64/lib/libunicorn_arm64.a") B)" >&2
    exit 1
  }
  nm "$OUT_DIR/arm64/lib/libunicorn_arm64.a" | grep -F "ipatool_jit_write_protect" >/dev/null || {
    echo "ERROR: libunicorn_arm64.a missing ipatool_jit_write_protect strict W^X toggle" >&2
    exit 1
  }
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
