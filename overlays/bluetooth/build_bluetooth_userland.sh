#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# Builds & stages Bluetooth userland support (bluetool XPC shim, patched 23G90
# bluetoothd, LaunchDaemons, and updated xpc/launchd.plist) into a warsaw-port
# hackios-xnu-userland root/ tree.
#
# Usage:
#   build_bluetooth_userland.sh <userland-dir> <ios-rootfs-dir>
#
# Installs into <userland-dir>/root:
#   bin/bluetool                          (arm64e, com.apple.BlueTool XPC shim)
#   bin/bluetoothd                        (patched stock 23G90 bluetoothd, original entitlements kept)
#   LaunchDaemons/com.apple.BlueTool.plist
#   LaunchDaemons/com.apple.bluetoothd.plist
#   LaunchDaemons/com.apple.bluetoothuserd.plist (if present & enabled)
#   xpc/launchd.plist                     (rebuilt via mkcache.py)

set -euo pipefail

if [ $# -lt 2 ]; then
  echo "usage: $0 <userland-dir> <ios-rootfs-dir>" >&2
  exit 2
fi

USERLAND_DIR="$(cd "$1" && pwd)"
IOS_ROOTFS="$(cd "$2" && pwd)"
ROOT_DIR="$USERLAND_DIR/root"
OVL_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [ ! -d "$ROOT_DIR" ]; then
  echo "build_bluetooth_userland.sh: root/ not found at $ROOT_DIR" >&2
  exit 1
fi

SDK="$(/usr/bin/xcrun --sdk iphoneos --show-sdk-path)"
CC="$(/usr/bin/xcrun --sdk iphoneos --find clang)"
CODESIGN="/usr/bin/codesign"
IOS_MIN="${IOS_MIN:-26.0}"

mkdir -p "$ROOT_DIR/bin" "$ROOT_DIR/LaunchDaemons"

echo "=== Building & staging warsaw-port Bluetooth userland (iOS ${IOS_MIN}) ==="

# 1. Compile arm64e /annibale/bin/bluetool (exact flags from upstream k90auto/package.py)
BLUETOOL_SRC="$USERLAND_DIR/src/services/bluetool.c"
if [ ! -f "$BLUETOOL_SRC" ]; then
  echo "build_bluetooth_userland.sh: missing $BLUETOOL_SRC" >&2
  exit 1
fi
"$CC" -arch arm64e -isysroot "$SDK" "-miphoneos-version-min=${IOS_MIN}" \
  -Os -Wall -Wextra -Werror -fblocks \
  "$BLUETOOL_SRC" -o "$ROOT_DIR/bin/bluetool"
"$CODESIGN" -f -s - "$ROOT_DIR/bin/bluetool"
"$CODESIGN" -v "$ROOT_DIR/bin/bluetool"
chmod 0755 "$ROOT_DIR/bin/bluetool"
echo "  [1/3] bluetool OK"

# 2. Patch stock 23G90 bluetoothd in place (keeps original entitlements & cdhash)
python3 "$OVL_DIR/patch_bluetoothd.py" \
  "$IOS_ROOTFS/usr/sbin/bluetoothd" \
  "$ROOT_DIR/bin/bluetoothd" \
  --mkcommcenter "$USERLAND_DIR/mkcommcenter.py"
echo "  [2/3] bluetoothd patched OK"

# 3. Stage rewritten LaunchDaemons and rebuild xpc/launchd.plist
python3 "$OVL_DIR/stage_bluetooth_plists.py" "$USERLAND_DIR" "$IOS_ROOTFS"
echo "  [3/3] LaunchDaemons & launchd.plist OK"
