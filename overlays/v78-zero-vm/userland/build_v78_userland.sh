#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# Builds & stages the v78 zero-VM Apple ID / App Store / iCloud / standalone APNs
# userland binaries and dylibs into a warsaw-port hackios-xnu-userland root/ tree.
#
# Usage:
#   build_v78_userland.sh <userland-root-dir> <v78-deps-dir> [ios-rootfs-dir]
#
# Installs into <root>:
#   lib/libredwood26_store.dylib  (arm64e, /annibale/lib/...)
#   lib/libredwood26_fp.dylib     (arm64e, /annibale/lib/...)
#   bin/redwood_fpdec             (arm64e, pure C, /dev/hakios_fp client)
#   bin/redwood_anisetted         (arm64e, C++20, 127.0.0.1:6969 + fp_enroll + login_code / apple-auth v0.1.6)
#   bin/redwood_nacd              (arm64 non-PAC, C++20, 127.0.0.1:19836 + zero-VM APNs + -lcompression)
#   bin/warsaw_v78_ctl            (arm64e, pure C CLI)
#   LaunchDaemons/com.redwood.{anisetted,nacd}.plist
#   etc/inject.conf               (updated with v78 store + fp lines)
#
# Re-generates xpc/launchd.plist if [ios-rootfs-dir] and mkcache.py are supplied.

set -euo pipefail

if [ $# -lt 2 ]; then
  echo "usage: $0 <userland-root-dir> <v78-deps-dir> [ios-rootfs-dir]" >&2
  exit 2
fi

ROOT_DIR="$(cd "$1" && pwd)"
DEPS_DIR="$(cd "$2" && pwd)"
IOS_ROOTFS="${3:-}"
USR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="$USR/.build-out"
rm -rf "$OUT"
mkdir -p "$OUT" "$ROOT_DIR/bin" "$ROOT_DIR/lib" "$ROOT_DIR/LaunchDaemons" "$ROOT_DIR/etc"

SDK="$(/usr/bin/xcrun --sdk iphoneos --show-sdk-path)"
CC="$(/usr/bin/xcrun --sdk iphoneos --find clang)"
CXX="$(/usr/bin/xcrun --sdk iphoneos --find clang++)"
CODESIGN="/usr/bin/codesign"
OTOOL="/usr/bin/otool"
IOS_MIN="${IOS_MIN:-26.0}"

echo "=== Building warsaw-port v78 zero-VM userland (iOS ${IOS_MIN}) ==="

# 1. arm64e libredwood26_fp.dylib (installd / FileProvider / DocumentManager)
"$CC" -arch arm64e -isysroot "$SDK" "-miphoneos-version-min=${IOS_MIN}" \
  -Os -dynamiclib -Wall -Wextra -Werror -Wno-error=unused-function \
  -install_name /annibale/lib/libredwood26_fp.dylib \
  -lobjc \
  "$USR/inject_fp26.c" -o "$OUT/libredwood26_fp.dylib"
"$CODESIGN" -f -s - "$OUT/libredwood26_fp.dylib"
"$CODESIGN" -v "$OUT/libredwood26_fp.dylib"
! "$OTOOL" -L "$OUT/libredwood26_fp.dylib" | grep -q "PrivateFrameworks"
echo "  [1/6] libredwood26_fp.dylib OK"

# 2. arm64e libredwood26_store.dylib (App Store Variant B + w58l + GSA/iCloud + APNs P12)
"$CC" -arch arm64e -isysroot "$SDK" "-miphoneos-version-min=${IOS_MIN}" \
  -Os -fobjc-arc -fblocks -dynamiclib -Wall -Wextra -Werror -Wno-error=unused-function \
  -install_name /annibale/lib/libredwood26_store.dylib \
  -I"$USR" \
  -framework Foundation -framework CoreFoundation -framework Security -lobjc \
  "$USR/inject_store26.m" -o "$OUT/libredwood26_store.dylib"
"$CODESIGN" -f -s - "$OUT/libredwood26_store.dylib"
"$CODESIGN" -v "$OUT/libredwood26_store.dylib"
! "$OTOOL" -L "$OUT/libredwood26_store.dylib" | grep -q "PrivateFrameworks"
echo "  [2/6] libredwood26_store.dylib OK"

# 3. arm64e redwood_fpdec (pure C FairPlay /dev/hakios_fp page-table registrar)
"$CC" -arch arm64e -isysroot "$SDK" "-miphoneos-version-min=${IOS_MIN}" \
  -Os -Wall -Wextra -Werror -Wno-error=unused-function \
  -I"$USR" \
  "$USR/redwood_fpdec.c" -o "$OUT/redwood_fpdec"
"$CODESIGN" -f -s - "$OUT/redwood_fpdec"
"$CODESIGN" -v "$OUT/redwood_fpdec"
! "$OTOOL" -L "$OUT/redwood_fpdec" | grep -q "PrivateFrameworks"
echo "  [3/6] redwood_fpdec OK"

# 4. arm64e warsaw_v78_ctl (pure C controller CLI)
"$CC" -arch arm64e -isysroot "$SDK" "-miphoneos-version-min=${IOS_MIN}" \
  -Os -Wall -Wextra -Werror -Wno-error=unused-function \
  -I"$USR" \
  "$USR/warsaw_v78_ctl.c" -o "$OUT/warsaw_v78_ctl"
"$CODESIGN" -f -s - "$OUT/warsaw_v78_ctl"
"$CODESIGN" -v "$OUT/warsaw_v78_ctl"
echo "  [4/6] warsaw_v78_ctl OK"

# 5. arm64e redwood_anisetted (Anisette v3 / apple-auth v0.1.6 + login_code + zero-VM fp_enroll + kqueue fpdec)
"$CXX" -arch arm64e -isysroot "$SDK" "-miphoneos-version-min=${IOS_MIN}" \
  -std=c++20 -Os -fobjc-arc -Wall -Wextra -Werror -Wno-error=unused-function \
  -DRW_FPDEC_BIN_DEFAULT='"/annibale/bin/redwood_fpdec"' \
  -I"$USR" \
  -I"$DEPS_DIR/apple-auth/include" \
  -I"$DEPS_DIR/arm64e/aa_inc" \
  -I"$DEPS_DIR/mbedtls/include" \
  "$USR/redwood_anisetted.mm" \
  "$USR/redwood_fp_enroll.cpp" \
  "$DEPS_DIR/arm64e/libapple_auth_adi_arm64e.a" \
  "$DEPS_DIR/arm64e/libmbedcrypto_arm64e.a" \
  -framework Foundation -framework Security \
  -o "$OUT/redwood_anisetted"
"$CODESIGN" -f -s - "$OUT/redwood_anisetted"
"$CODESIGN" -v "$OUT/redwood_anisetted"
! "$OTOOL" -L "$OUT/redwood_anisetted" | grep -q "PrivateFrameworks"
echo "  [5/6] redwood_anisetted OK (apple-auth v0.1.6 + login_code)"

# 6. pure arm64 (non-PAC) redwood_nacd (zero-VM Unicorn W^X NAC + APNs auto-minter + -lcompression)
NAC_IOSSTORE_CPP="$DEPS_DIR/arm64/iOSStore/app/src/main/cpp"
"$CXX" -target "arm64-apple-ios${IOS_MIN}" -isysroot "$SDK" \
  -std=c++20 -O2 -fobjc-arc -Wall -Wextra -Werror -Wno-deprecated-declarations -Wno-error=unused-function \
  -I"$USR" \
  -I"$NAC_IOSSTORE_CPP" \
  -isystem "$DEPS_DIR/arm64/include" \
  "$USR/redwood_nacd.mm" \
  "$DEPS_DIR/arm64/lib/libipa_nac_ios.a" \
  "$DEPS_DIR/arm64/lib/libunicorn_arm64.a" \
  -framework Foundation -framework Security -lz -lpthread -lcompression \
  -o "$OUT/redwood_nacd"
"$CODESIGN" -f -s - --entitlements "$USR/redwood_nacd.entitlements" "$OUT/redwood_nacd"
"$CODESIGN" -v "$OUT/redwood_nacd"
file "$OUT/redwood_nacd" | grep -q "arm64"
! file "$OUT/redwood_nacd" | grep -q "arm64e"
! "$OTOOL" -L "$OUT/redwood_nacd" | grep -q "PrivateFrameworks"
nm "$OUT/redwood_nacd" | grep -F "ipatool_jit_write_protect" >/dev/null
echo "  [6/6] redwood_nacd OK (strict W^X + dynamic-codesigning + -lcompression)"

# Stage binaries, dylibs, and LaunchDaemons into root/
install -m 0755 "$OUT/libredwood26_fp.dylib" "$ROOT_DIR/lib/libredwood26_fp.dylib"
install -m 0755 "$OUT/libredwood26_store.dylib" "$ROOT_DIR/lib/libredwood26_store.dylib"
install -m 0755 "$OUT/redwood_fpdec" "$ROOT_DIR/bin/redwood_fpdec"
install -m 0755 "$OUT/warsaw_v78_ctl" "$ROOT_DIR/bin/warsaw_v78_ctl"
install -m 0755 "$OUT/redwood_anisetted" "$ROOT_DIR/bin/redwood_anisetted"
install -m 0755 "$OUT/redwood_nacd" "$ROOT_DIR/bin/redwood_nacd"
install -m 0644 "$USR/com.redwood.anisetted.plist" "$ROOT_DIR/LaunchDaemons/com.redwood.anisetted.plist"
install -m 0644 "$USR/com.redwood.nacd.plist" "$ROOT_DIR/LaunchDaemons/com.redwood.nacd.plist"

# Update root/etc/inject.conf (one library per line; init.c joins lines with ';').
python3 - "$ROOT_DIR/etc/inject.conf" <<'PYINJECT'
import pathlib, sys

ic_path = pathlib.Path(sys.argv[1])
lines = []
if ic_path.is_file():
    for raw in ic_path.read_text(encoding="utf-8").splitlines():
        s = raw.strip()
        if not s:
            continue
        # Drop legacy stub store/fairplay lines replaced by v78 zero-VM stack.
        if (
            "libannibale-store.dylib" in s
            or "libannibale-fairplay.dylib" in s
            or "libredwood26_store.dylib" in s
            or "libredwood26_fp.dylib" in s
        ):
            continue
        lines.append(s)

fp_line = (
    "/annibale/lib/libredwood26_fp.dylib fileproviderd LocalStorageFileProvider "
    "runningboardd SharingUIService SharingViewService QuickLookUIExtension Preview "
    "VoiceMemos com.apple.MobileInstallationHelperService installd installcoordinationd "
    "com.apple.DocumentManager.Service"
)
store_line = (
    "/annibale/lib/libredwood26_store.dylib Weather WeatherWidget weatherd "
    "AppStore appstored amsaccountsd amsengagementd storekitd itunesstored "
    "jetpackassetd accountsd appleaccountd akd mobileactivationd Maps Preferences "
    "passd itunescloudd amsondevicestoraged adprivacyd promotedcontentd absd "
    "installd installcoordinationd cdpd cloudd bird cloudphotod dataaccessd "
    "calaccessd com.apple.sbd ProtectedCloudKeySyncing apsd ind familycircled "
    "syncdefaultsd gamed icloudmailagent mstreamd"
)

lines.append(fp_line)
lines.append(store_line)
out = "\n".join(lines) + "\n"
assert len(out.encode("utf-8")) < 4096, f"inject.conf exceeds kernel 4096 B buffer: {len(out.encode('utf-8'))}"
ic_path.write_text(out, encoding="utf-8")
print(f"Updated {ic_path} ({len(out.encode('utf-8'))} B, {len(lines)} entries)")
PYINJECT

# Rebuild launchd cache if apple launchd.plist and mkcache.py exist next to root/.
APPLE_LAUNCHD="${IOS_ROOTFS}/System/Library/xpc/launchd.plist"
MKCACHE="$(dirname "$ROOT_DIR")/mkcache.py"
if [ -n "$IOS_ROOTFS" ] && [ -f "$APPLE_LAUNCHD" ] && [ -f "$MKCACHE" ]; then
  python3 "$MKCACHE" "$APPLE_LAUNCHD" "$ROOT_DIR/LaunchDaemons" "$ROOT_DIR/xpc/launchd.plist"
fi

rm -rf "$OUT"
echo "=== warsaw-port v78 zero-VM userland staged into $ROOT_DIR ==="
