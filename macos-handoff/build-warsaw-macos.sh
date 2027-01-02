#!/usr/bin/env bash
# Turn-key macOS + Xcode build driver for REDMI K90 Ultra (warsaw / M332BF).
# Uses the verified prebuilt Windows/WSL2 SILICIUM_UEFI.fd and warsaw-live.dtb so
# Mu-Silicium does NOT need to be rebuilt on macOS.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WARSAW_PORT_DIR="${WARSAW_PORT_DIR:-$(cd "$SCRIPT_DIR/.." && pwd)}"
BUILD_ROOT="${BUILD_ROOT:-$WARSAW_PORT_DIR/macos-build}"

# Verified warsaw memory map & build flags (matching common/devices/warsaw.conf)
export UEFI_TARGET="${UEFI_TARGET:-warsaw}"
export FD_BASE="${FD_BASE:-0xA7100000}"
export FD_SIZE="${FD_SIZE:-0x300000}"
export PAYLOAD_BASE="${PAYLOAD_BASE:-0xF0000000}"
export PAYLOAD_CAP="${PAYLOAD_CAP:-0x03700000}"
export EXTRA_CFLAGS="${EXTRA_CFLAGS:--DDIRECT_PHONE_PLAT -DWARSAW_PANEL}"
export UEFI_FD="${UEFI_FD:-$WARSAW_PORT_DIR/src/hackios-mu-silicium/Build/warsawPkg/RELEASE_CLANGPDB/FV/SILICIUM_UEFI.fd}"
export DTB="${DTB:-$WARSAW_PORT_DIR/dtb/warsaw-live.dtb}"

KERNEL_PATCH="$WARSAW_PORT_DIR/patches/xnu-kernel-warsaw.patch"
KERNEL_DIR="$BUILD_ROOT/hackios-xnu-kernel"
USERLAND_DIR="$BUILD_ROOT/hackios-xnu-userland"

REPO_MAIN_URL="${REPO_MAIN_URL:-https://github.com/iola1999/hackios-redmi-k90-annibale.git}"

# Ensure Homebrew LLVM is visible on PATH when present (Apple Silicon & Intel)
for llvm_bin in /opt/homebrew/opt/llvm/bin /usr/local/opt/llvm/bin; do
  if [[ -d "$llvm_bin" ]]; then
    export PATH="$llvm_bin:$PATH"
  fi
done

usage() {
  cat <<EOF
Usage: $(basename "$0") [subcommand]

Subcommands:
  check      Run check-warsaw-macos.sh pre-flight checks
  clone      Clone hackios-redmi-k90-annibale (+ submodules) into \$BUILD_ROOT
  patch      Apply patches/xnu-kernel-warsaw.patch to hackios-xnu-kernel
  kernel     Stage firmware, build ath12k.o (if present), compile XNU 12377 kernel
  userland   Stage GPU/camera fw, build userland baseline & flashboot.apfs
  loader     Build xnuloader (WARSAW_PANEL) & pack warsaw-boot-test.img with prebuilt FD
  all        Run check, clone, patch, kernel, userland, loader

Environment overrides:
  WARSAW_PORT_DIR   (default: $WARSAW_PORT_DIR)
  BUILD_ROOT        (default: $BUILD_ROOT)
  UEFI_FD           (default: $UEFI_FD)
  DTB               (default: $DTB)
  PAYLOAD_BASE      (default: $PAYLOAD_BASE)
  PAYLOAD_CAP       (default: $PAYLOAD_CAP)
  FD_BASE           (default: $FD_BASE)
  FD_SIZE           (default: $FD_SIZE)
  EXTRA_CFLAGS      (default: $EXTRA_CFLAGS)
  LOADER_VERSION    (optional override for xnuloader version string)
EOF
}

cmd_check() {
  bash "$SCRIPT_DIR/check-warsaw-macos.sh"
}

cmd_clone() {
  if [[ -d "$BUILD_ROOT/.git" ]]; then
    echo "[INFO] Workspace already cloned at $BUILD_ROOT (skipping clone)."
  else
    mkdir -p "$(dirname "$BUILD_ROOT")"
    echo "[STEP] Cloning $REPO_MAIN_URL with submodules -> $BUILD_ROOT"
    git clone --recurse-submodules "$REPO_MAIN_URL" "$BUILD_ROOT"
  fi
  echo "[OK] Source tree ready at $BUILD_ROOT"
}

cmd_patch() {
  if [[ ! -d "$KERNEL_DIR/.git" ]]; then
    echo "[ERROR] Kernel repo not found at $KERNEL_DIR. Run '$(basename "$0") clone' first." >&2
    exit 1
  fi
  if [[ ! -s "$KERNEL_PATCH" ]]; then
    echo "[ERROR] Patch missing: $KERNEL_PATCH" >&2
    exit 1
  fi

  if git -C "$KERNEL_DIR" apply --reverse --check "$KERNEL_PATCH" >/dev/null 2>&1; then
    echo "[OK] xnu-kernel-warsaw.patch is already applied in $KERNEL_DIR"
  else
    echo "[STEP] Checking and applying $KERNEL_PATCH"
    git -C "$KERNEL_DIR" apply --check "$KERNEL_PATCH"
    git -C "$KERNEL_DIR" apply "$KERNEL_PATCH"
    echo "[OK] Applied xnu-kernel-warsaw.patch"
  fi

  # Additional kernel overlays (HUD, direct-overlay, adreno8_preempt=1, v0.3.15 perf)
  for extra_patch in \
    "$WARSAW_PORT_DIR/patches/gpu2/warsaw-hud.patch" \
    "$WARSAW_PORT_DIR/patches/gpu2/warsaw-direct-overlay.patch" \
    "$WARSAW_PORT_DIR/patches/warsaw-preempt.patch" \
    "$WARSAW_PORT_DIR/patches/warsaw-v0315-perf.patch"; do
    if [[ ! -s "$extra_patch" ]]; then
      echo "[WARN] Extra patch not found, skipping: $extra_patch"
      continue
    fi
    pname="$(basename "$extra_patch")"
    if git -C "$KERNEL_DIR" apply --reverse --check "$extra_patch" >/dev/null 2>&1; then
      echo "[OK] $pname already applied"
    else
      echo "[STEP] Applying $pname"
      git -C "$KERNEL_DIR" apply --check "$extra_patch"
      git -C "$KERNEL_DIR" apply "$extra_patch"
      echo "[OK] Applied $pname"
    fi
  done
}

stage_kernel_firmware() {
  echo "[STEP] Staging warsaw Wi-Fi, BT, and Iris firmware into $KERNEL_DIR/out/"
  mkdir -p "$KERNEL_DIR/out/fw-wifi" "$KERNEL_DIR/out/fw-bt" "$KERNEL_DIR/out/fw-iris"

  cp -f "$WARSAW_PORT_DIR/fw/vpu35_4v.mbn" "$KERNEL_DIR/out/fw-iris/"
  cp -f "$WARSAW_PORT_DIR/fw/extracted-wifi/amss20.bin" "$KERNEL_DIR/out/fw-wifi/"
  cp -f "$WARSAW_PORT_DIR/fw/extracted-wifi/regdb.bin" "$KERNEL_DIR/out/fw-wifi/"
  cp -f "$WARSAW_PORT_DIR/fw/extracted-wifi/phy_ucode20.elf" "$KERNEL_DIR/out/fw-wifi/"

  if [[ -s "$WARSAW_PORT_DIR/fw/extracted-wifi/bd_p12x.elf" ]]; then
    cp -f "$WARSAW_PORT_DIR/fw/extracted-wifi/bd_p12x.elf" "$KERNEL_DIR/out/fw-wifi/"
  fi
  if [[ -s "$WARSAW_PORT_DIR/fw/extracted-wifi/bd_p11.elf" ]]; then
    cp -f "$WARSAW_PORT_DIR/fw/extracted-wifi/bd_p11.elf" "$KERNEL_DIR/out/fw-wifi/"
  fi

  for f in hmtbtfw20.tlv hmtbtfw20.ver hmtnv20.bin; do
    if [[ -s "$WARSAW_PORT_DIR/fw/extracted-bt/$f" ]]; then
      cp -f "$WARSAW_PORT_DIR/fw/extracted-bt/$f" "$KERNEL_DIR/out/fw-bt/"
    fi
  done
}

cmd_kernel() {
  if [[ ! -d "$KERNEL_DIR" ]]; then
    echo "[ERROR] Kernel repo not found at $KERNEL_DIR. Run 'clone' and 'patch' first." >&2
    exit 1
  fi
  stage_kernel_firmware

  if [[ -x "$KERNEL_DIR/tools/mk-ath12k.sh" ]]; then
    echo "[STEP] Building ath12k.o Wi-Fi driver"
    (cd "$KERNEL_DIR" && bash tools/mk-ath12k.sh)
  else
    echo "[WARN] tools/mk-ath12k.sh not found; kernel build will omit Wi-Fi if ath12k.o is missing."
  fi

  echo "[STEP] Building XNU 12377 kernel (logging to $KERNEL_DIR/out/xnu26-build.log)"
  (
    source "$KERNEL_DIR/xnu26/env-macos.sh"
    mkdir -p "$XNU26_ROOT/out"
    bash "$XNU26_ROOT/xnu26/build-macos.sh" > "$XNU26_ROOT/out/xnu26-build.log" 2>&1
  )

  if [[ -f "$BUILD_ROOT/tools/k90auto/register-kernel.py" ]]; then
    echo "[STEP] Registering kernel as xnu12377-local.bin"
    (cd "$BUILD_ROOT" && python3 tools/k90auto/register-kernel.py 12377-local)
  fi
  echo "[OK] Kernel build complete."
}

cmd_userland() {
  if [[ ! -d "$USERLAND_DIR/userland" ]]; then
    echo "[ERROR] Userland repo not found at $USERLAND_DIR. Run 'clone' first." >&2
    exit 1
  fi

  echo "[STEP] Staging warsaw GPU and camera firmware into $USERLAND_DIR"
  mkdir -p "$USERLAND_DIR/fw-gpu" "$USERLAND_DIR/fw-camera"
  cp -f "$WARSAW_PORT_DIR/fw/gen80000_zap.mbn" "$USERLAND_DIR/fw-gpu/"
  cp -f "$WARSAW_PORT_DIR/fw/camera/com.qti.sensormodule.warsaw_ofilm_ovx8000_wide_i.bin" "$USERLAND_DIR/fw-camera/"
  cp -f "$WARSAW_PORT_DIR/fw/camera/com.qti.sensormodule.warsaw_sunny_ov20b40_front_i.bin" "$USERLAND_DIR/fw-camera/"

  # Explicit warning for warsaw vs annibale sensormodule filenames expected by userland/build.sh
  if grep -q "annibale_aac_ovx8000_wide_i.bin" "$USERLAND_DIR/userland/build.sh" 2>/dev/null; then
    echo
    echo "[NOTE] userland/build.sh currently references annibale camera sensormodule filenames:"
    echo "         com.qti.sensormodule.annibale_aac_ovx8000_wide_i.bin"
    echo "         com.qti.sensormodule.annibale_sunny_ov20b40_front_i.bin"
    echo "       To build with warsaw camera modules, either patch userland/build.sh or run:"
    echo "         (cd '$USERLAND_DIR/fw-camera' && \\"
    echo "           ln -sf com.qti.sensormodule.warsaw_ofilm_ovx8000_wide_i.bin com.qti.sensormodule.annibale_aac_ovx8000_wide_i.bin && \\"
    echo "           ln -sf com.qti.sensormodule.warsaw_sunny_ov20b40_front_i.bin com.qti.sensormodule.annibale_sunny_ov20b40_front_i.bin)"
    echo "       (Do this only after verifying you intend temporary bring-up symlinks.)"
    echo
  fi

  if [[ ! -d "$USERLAND_DIR/ios26/rootfs" ]]; then
    echo "[ERROR] Extracted IPSW files not found in $USERLAND_DIR/ios26/rootfs." >&2
    echo "        Follow README-MACOS.md Step 4 to download & decrypt IPSW and run ios26/fetch.sh." >&2
    exit 1
  fi

  echo "[STEP] Building userland baseline (COMPILE_ONLY=1)"
  (cd "$USERLAND_DIR/userland" && IOS=../ios26 COMPILE_ONLY=1 bash build.sh)

  echo "[STEP] Building flashboot.apfs"
  (cd "$USERLAND_DIR/userland" && FLASHBOOT=1 FLASHBOOT_ONLY=1 CRYPTEXES=flash bash build.sh)

  echo "[OK] Userland baseline and flashboot.apfs complete."
}

cmd_loader() {
  if [[ ! -d "$KERNEL_DIR/xnuloader" ]]; then
    echo "[ERROR] xnuloader not found at $KERNEL_DIR/xnuloader. Run 'clone' and 'patch' first." >&2
    exit 1
  fi
  if [[ ! -s "$UEFI_FD" ]]; then
    echo "[ERROR] Prebuilt SILICIUM_UEFI.fd not found at $UEFI_FD" >&2
    exit 1
  fi
  if [[ ! -s "$DTB" ]]; then
    echo "[ERROR] DTB not found at $DTB" >&2
    exit 1
  fi

  BUILD_ID="${BUILD_ID:-$(git -C "$KERNEL_DIR" rev-parse HEAD)}"
  echo "[STEP] Building xnuloader (EXTRA_CFLAGS='$EXTRA_CFLAGS', BUILD_ID=$BUILD_ID)"
  (cd "$KERNEL_DIR" && EXTRA_CFLAGS="$EXTRA_CFLAGS" BUILD_ID="$BUILD_ID" bash xnuloader/build.sh)

  KERNEL_BIN="$KERNEL_DIR/out/xnu12377-local.bin"
  ROOT_APFS="$KERNEL_DIR/out/ios26-resume/bbmetal-device/root.apfs"
  FLASHBOOT_APFS="$USERLAND_DIR/userland/flashboot.apfs"
  PAYLOAD_OUT="$KERNEL_DIR/out/standalone-payload.bin"
  IMG_OUT="$KERNEL_DIR/out/warsaw-boot-test.img"

  if [[ -s "$KERNEL_BIN" && -s "$ROOT_APFS" && -s "$FLASHBOOT_APFS" ]]; then
    echo "[STEP] Packing standalone payload -> $PAYLOAD_OUT"
    python3 "$KERNEL_DIR/xnuloader/mkstandalone.py" --no-lz4 \
      --kernel "$KERNEL_BIN" \
      --ramdisk "$ROOT_APFS" \
      --boot-image "$FLASHBOOT_APFS" \
      -o "$PAYLOAD_OUT"
  elif [[ -s "$KERNEL_DIR/out/loader-payload.bin" ]]; then
    echo "[WARN] Full kernel/root.apfs/flashboot.apfs not all present; reusing loader-payload.bin"
    PAYLOAD_OUT="$KERNEL_DIR/out/loader-payload.bin"
  else
    echo "[ERROR] Missing standalone inputs ($KERNEL_BIN, $ROOT_APFS, $FLASHBOOT_APFS)." >&2
    echo "        Run kernel/userland/package steps first, or build shell payload manually." >&2
    exit 1
  fi

  echo "[STEP] Packing $IMG_OUT using prebuilt SILICIUM_UEFI.fd & warsaw-live.dtb"
  echo "       UEFI_TARGET=$UEFI_TARGET FD_BASE=$FD_BASE FD_SIZE=$FD_SIZE PAYLOAD_BASE=$PAYLOAD_BASE PAYLOAD_CAP=$PAYLOAD_CAP"
  (
    cd "$KERNEL_DIR"
    UEFI_TARGET="$UEFI_TARGET" \
    UEFI_FD="$UEFI_FD" \
    DTB="$DTB" \
    FD_BASE="$FD_BASE" \
    FD_SIZE="$FD_SIZE" \
    PAYLOAD_BASE="$PAYLOAD_BASE" \
    PAYLOAD_CAP="$PAYLOAD_CAP" \
    python3 mkxnuimg.py -p "$PAYLOAD_OUT" -o "$IMG_OUT"
  )

  echo
  echo "[OK] Built: $IMG_OUT"
  echo "Safe first test (IN MEMORY ONLY — do NOT flash!):"
  echo "  adb -s 75240cf7 reboot bootloader"
  echo "  fastboot -s 75240cf7 getvar unlocked"
  echo "  fastboot -s 75240cf7 boot '$IMG_OUT'"
}

cmd="${1:-all}"
case "$cmd" in
  check)    cmd_check ;;
  clone)    cmd_clone ;;
  patch)    cmd_patch ;;
  kernel)   cmd_kernel ;;
  userland) cmd_userland ;;
  loader)   cmd_loader ;;
  all)
    cmd_check
    cmd_clone
    cmd_patch
    cmd_kernel
    cmd_userland
    cmd_loader
    ;;
  -h|--help|help) usage ;;
  *)
    echo "[ERROR] Unknown subcommand: $cmd" >&2
    usage
    exit 1
    ;;
esac
