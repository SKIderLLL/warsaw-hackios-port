#!/usr/bin/env bash
# Pre-flight environment & asset checker for REDMI K90 Ultra (warsaw) macOS + Xcode builds.
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WARSAW_PORT_DIR="${WARSAW_PORT_DIR:-$(cd "$SCRIPT_DIR/.." && pwd)}"

EXPECTED_UEFI_SHA256="4547afafc75b5c7b72d4ae0ed1bad3170c2778e208b367e52436586fea496760"
UEFI_FD="${UEFI_FD:-$WARSAW_PORT_DIR/src/hackios-mu-silicium/Build/warsawPkg/RELEASE_CLANGPDB/FV/SILICIUM_UEFI.fd}"

MISSING=0
WARNINGS=0

ok()   { printf '[OK]      %s\n' "$1"; }
warn() { printf '[WARN]    %s\n' "$1"; WARNINGS=$((WARNINGS + 1)); }
fail() { printf '[MISSING] %s\n' "$1"; MISSING=$((MISSING + 1)); }

sha256_file() {
  if command -v shasum >/dev/null 2>&1; then
    shasum -a 256 "$1" | awk '{print tolower($1)}'
  elif command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$1" | awk '{print tolower($1)}'
  else
    echo ""
  fi
}

echo "=== warsaw macOS Build Pre-flight Check ==="
echo "WARSAW_PORT_DIR: $WARSAW_PORT_DIR"
echo

# 1. Host OS
OS_NAME="$(uname -s)"
if [[ "$OS_NAME" == "Darwin" ]]; then
  ok "Host OS is macOS (Darwin $(uname -r), $(uname -m))"
else
  fail "Host OS is '$OS_NAME', expected 'Darwin' (macOS). XNU 12377 + arm64e iOS 26 userland require macOS + Xcode."
fi

# 2. Xcode toolchain
if command -v xcode-select >/dev/null 2>&1 && XCODE_PATH="$(xcode-select -p 2>/dev/null)"; then
  ok "xcode-select path: $XCODE_PATH"
else
  fail "Xcode Command Line Tools not configured. Fix: xcode-select --install (or install Xcode and run sudo xcode-select -s /Applications/Xcode.app)"
fi

if command -v xcodebuild >/dev/null 2>&1 && XCODE_VER="$(xcodebuild -version 2>/dev/null | tr '\n' ' ')"; then
  ok "xcodebuild: $XCODE_VER"
else
  fail "xcodebuild not available. Full Xcode is required (not only Command Line Tools). Install Xcode from the App Store or developer.apple.com."
fi

# 3. Homebrew / CLI tools
if command -v 7z >/dev/null 2>&1 || command -v 7zz >/dev/null 2>&1; then
  ok "7-Zip found ($(command -v 7zz || command -v 7z))"
else
  fail "sevenzip (7z/7zz) missing. Fix: brew install sevenzip"
fi

if command -v llvm-objcopy >/dev/null 2>&1 || [[ -x /opt/homebrew/opt/llvm/bin/llvm-objcopy ]] || [[ -x /usr/local/opt/llvm/bin/llvm-objcopy ]]; then
  ok "Homebrew LLVM found"
else
  fail "Homebrew llvm missing (needed for llvm-objcopy / lld). Fix: brew install llvm"
fi

if command -v python3 >/dev/null 2>&1; then
  PY_VER="$(python3 --version 2>&1)"
  ok "python3 found ($PY_VER)"
  if python3 -c "import cryptography" >/dev/null 2>&1; then
    ok "Python package 'cryptography' available"
  else
    fail "Python package 'cryptography' missing (needed for IPSW AEA decryption). Fix: python3 -m pip install --user cryptography"
  fi
else
  fail "python3 missing. Fix: brew install python3"
fi

if command -v git >/dev/null 2>&1; then
  ok "git found ($(git --version))"
else
  fail "git missing. Fix: brew install git"
fi

# 4. Docker (optional for initial kernel boot; required later for Mesa/AIR & Linux apfs-tool)
if command -v docker >/dev/null 2>&1; then
  if docker info >/dev/null 2>&1; then
    ok "Docker available and daemon running (optional: needed for Mesa/AIR & Linux apfs-tool)"
  else
    warn "Docker CLI installed but daemon not running (optional: start Docker Desktop before Mesa/AIR build)"
  fi
else
  warn "Docker not installed (optional for initial kernel boot; needed later for Mesa/AIR patch prep & Linux apfs-tool)"
fi

echo
echo "--- Checking warsaw artifacts & firmware ---"

# 5. Patch files
for p in "patches/xnu-kernel-warsaw.patch" "patches/mu-silicium-warsaw.patch"; do
  if [[ -s "$WARSAW_PORT_DIR/$p" ]]; then
    ok "Patch present: $p"
  else
    fail "Patch missing or empty: $WARSAW_PORT_DIR/$p"
  fi
done

# 6. DTB
if [[ -s "$WARSAW_PORT_DIR/dtb/warsaw-live.dtb" ]]; then
  ok "DTB present: dtb/warsaw-live.dtb"
else
  fail "DTB missing: $WARSAW_PORT_DIR/dtb/warsaw-live.dtb"
fi

# 7. Verified prebuilt SILICIUM_UEFI.fd
if [[ -s "$UEFI_FD" ]]; then
  ACTUAL_SHA="$(sha256_file "$UEFI_FD")"
  if [[ -z "$ACTUAL_SHA" ]]; then
    warn "UEFI FD present ($UEFI_FD), but shasum/sha256sum not found to verify hash"
  elif [[ "$ACTUAL_SHA" == "$EXPECTED_UEFI_SHA256" ]]; then
    ok "SILICIUM_UEFI.fd matches verified SHA-256 ($EXPECTED_UEFI_SHA256)"
  else
    warn "SILICIUM_UEFI.fd SHA-256 mismatch! Got $ACTUAL_SHA, expected $EXPECTED_UEFI_SHA256"
  fi
else
  fail "Prebuilt SILICIUM_UEFI.fd missing: $UEFI_FD (transfer from Windows or set UEFI_FD=/path/to/SILICIUM_UEFI.fd)"
fi

# 8. Required warsaw firmware files
REQ_FW=(
  "fw/gen80000_zap.mbn"
  "fw/vpu35_4v.mbn"
  "fw/camera/com.qti.sensormodule.warsaw_ofilm_ovx8000_wide_i.bin"
  "fw/camera/com.qti.sensormodule.warsaw_sunny_ov20b40_front_i.bin"
  "fw/extracted-wifi/amss20.bin"
  "fw/extracted-wifi/regdb.bin"
  "fw/extracted-wifi/phy_ucode20.elf"
)
for f in "${REQ_FW[@]}"; do
  if [[ -s "$WARSAW_PORT_DIR/$f" ]]; then
    ok "Firmware present: $f"
  else
    fail "Firmware missing: $WARSAW_PORT_DIR/$f"
  fi
done

if [[ -s "$WARSAW_PORT_DIR/fw/extracted-wifi/bd_p12x.elf" ]]; then
  ok "Wi-Fi board data present: fw/extracted-wifi/bd_p12x.elf"
elif [[ -s "$WARSAW_PORT_DIR/fw/extracted-wifi/bd_p11.elf" ]]; then
  warn "bd_p12x.elf missing, found fallback fw/extracted-wifi/bd_p11.elf"
else
  fail "Wi-Fi board data missing: fw/extracted-wifi/bd_p12x.elf (and bd_p11.elf)"
fi

# Optional Bluetooth firmware
for f in "fw/extracted-bt/hmtbtfw20.tlv" "fw/extracted-bt/hmtbtfw20.ver" "fw/extracted-bt/hmtnv20.bin"; do
  if [[ -s "$WARSAW_PORT_DIR/$f" ]]; then
    ok "BT firmware (optional) present: $f"
  else
    warn "BT firmware (optional) missing: $WARSAW_PORT_DIR/$f"
  fi
done

echo
echo "=== Summary: $MISSING missing, $WARNINGS warning(s) ==="
if [[ "$MISSING" -gt 0 ]]; then
  echo "Fix the [MISSING] items above before running build-warsaw-macos.sh."
  exit 1
fi
echo "Environment and warsaw assets look ready!"
