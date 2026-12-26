# Warsaw (`REDMI K90 Ultra`) Build Environment Guide

Status captured on this Windows host (read-only checks; no phone access, no reboot, no changes to `g:\IOS\warsaw-port\src\`).

## 1. Host Status (Verified)

| Item | Status |
|---|---|
| OS | Microsoft Windows 11 Pro (`10.0.26300`, 64-bit) |
| CPU / Virt | AMD Ryzen 5 5600 (6C/12T), `VirtualizationFirmwareEnabled: True`, VBS Running, hypervisor detected |
| Privileges | **Non-admin** (`IsAdmin: False`) — WSL2/optional features & machine-wide MSIs need UAC/admin |
| Disk Free | `C:` **28.2 GB**, `D:` 90.5 GB, `G:` **219.4 GB** (keep WSL2 vhdx, submodules, builds on **`G:`**) |
| Installed | `git` 2.55.0, `python`/`python3` 3.13.14, `pip` 26.1.2, `winget` v1.30.320, `cmake`, `ninja`, `dotnet` SDK 8.0.428, `adb`/`fastboot` (PlatformTools), `gh`, **VS 2022 BuildTools** (`MSVC 14.44.35207` w/ `nmake.exe`, Windows Kits 10 & 8.1) |
| Pre-staged Python venv | `g:\IOS\warsaw-port\.venv-uefi` (from `src\hackios-mu-silicium\pip-requirements.txt`, user-scope, does not modify global Python) |
| Missing | `docker`, WSL2 distro (`C:\WINDOWS\system32\wsl.exe` stub only; `C:\Program Files\WSL\wsl.exe` absent), `clang`, `lld` (`ld.lld`/`lld-link`), `llvm-objcopy`, `aarch64-linux-gnu-gcc`, `nasm`, GNU `make`, `dtc`/`fdtoverlay`, `7z` |

Notes on existing toolchains:
- `VS 2022 BuildTools\VC\Tools\Llvm` only contains `clang-format.exe` and `clang-tidy.exe` (no `clang`, `lld`, or `llvm-objcopy`).
- `g:\IOS\warsaw-port\src\hackios-mu-silicium` already has `Platforms/Xiaomi/warsawPkg` and `Resources/Configs/warsaw.toml` (`FD_BASE=0xA7100000`, `FD_SIZE=0x300000`, `requires_kernel_header = true`, `header_version = 4`).
- `Mu-Silicium` submodules `Binaries/` and `Mu_Basecore/BaseTools/Bin/` are currently empty (6 submodules still need `git submodule update --init --recursive`).
- `g:\IOS\warsaw-port\src\hackios-xnu-kernel` (`k90-port`) is cloned with `common/devices/warsaw.conf` (`LOADER_CFLAGS="-DDIRECT_PHONE_PLAT -DWARSAW_PANEL"`) and `xnuloader/loader_06_usb_entry.inc` (`1280×2772`, stride `5120`).
- `warsaw.toml` matches `annibale.toml` (`header_version = 4`, `FD_BASE=0xA7100000`, `FD_SIZE=0x300000`).

---

## 2. Recommended Path: WSL2 Ubuntu 24.04 on `G:` (Native, No Docker Required for UEFI/Loader)

`Mu-Silicium` (`Building.md`) recommends Linux, and `annibale-uefi-build.md` builds both `SILICIUM_UEFI.fd` and `xnuloader` with Linux `clang`/`lld`/`nasm`/`python3`. Installing packages **natively inside WSL2 Ubuntu 24.04** avoids Docker Desktop overhead and licensing/storage issues (Docker is only needed later for `hackios-dev` Mesa/QEMU/apfs-tool cross-builds).

### Step 2.1 — Enable WSL2 (Requires Admin PowerShell + possible reboot)

Run in an **Administrator PowerShell**:

```powershell
wsl --install --no-distribution
```

If Windows asks for a reboot, reboot once. Then confirm WSL2 works:

```powershell
wsl --status
```

### Step 2.2 — Install Ubuntu 24.04 onto `G:` (keep `C:` free)

```powershell
New-Item -ItemType Directory -Force G:\wsl\ubuntu-24.04
wsl --install -d Ubuntu-24.04 --location G:\wsl\ubuntu-24.04
```

(If your `wsl.exe` build does not support `--location`, export/import or move the distro to `G:\wsl\ubuntu-24.04` after install.)

### Step 2.3 — Install Build Dependencies inside Ubuntu 24.04

Matches `hackios-redmi-k90-annibale-0.3.4/docker/Dockerfile` (without the amd64/theos/QEMU extras):

```bash
sudo apt-get update && sudo apt-get install -y --no-install-recommends \
  ca-certificates curl git python3 python3-pip python3-venv \
  clang lld llvm gcc g++ make cmake ninja-build pkg-config \
  binutils gcc-aarch64-linux-gnu device-tree-compiler \
  p7zip-full lz4 unzip xz-utils cpio file bsdextrautils \
  nasm acpica-tools uuid-dev python3-ply \
  libzstd-dev zlib1g-dev

pip3 install --break-system-packages -q \
  edk2-pytool-extensions edk2-pytool-library \
  antlr4-python3-runtime==4.13.2 regex==2026.9.29 \
  pefile~=2024.8.26 pillow coloredlogs
```

*(Optional, CN mirror: prepend `-i https://pypi.tuna.tsinghua.edu.cn/simple` to `pip3 install`.)*

---

## 3. Alternative Path: Native Windows (No Reboot / No WSL2)

Possible for `SILICIUM_UEFI.fd` (VS 2022 BuildTools + Python 3.13 + `.venv-uefi` are already ready), though **not recommended** for `xnuloader/build.sh` (POSIX shell script expecting `clang`, `llvm-objcopy`, GNU `make`).

If you want to attempt native Windows UEFI builds via `winget`:

```powershell
winget install --id LLVM.LLVM --exact
winget install --id NASM.NASM --exact
winget install --id 7zip.7zip --exact
winget install --id GnuWin32.Make --exact
```

Then activate the pre-staged venv and add LLVM, NASM, and GnuWin32\bin to `PATH`:

```powershell
& g:\IOS\warsaw-port\.venv-uefi\Scripts\Activate.ps1
```

---

## 4. Build Commands (Inside WSL2 Ubuntu 24.04)

### 4.1 — Build `SILICIUM_UEFI.fd` for `warsaw`

```bash
cd /mnt/g/IOS/warsaw-port/src/hackios-mu-silicium

# Ensure submodules (Binaries, Mu_Basecore, etc.) are initialized
git submodule update --init --recursive

# Link Qualcomm SM8750 DXE binaries (warsawPkg intentionally reuses Binaries/annibale/...)
ln -sfn dodge Binaries/annibale

# Replace NuGet/Mono nasm dependency with system nasm (idempotent)
bash /mnt/g/IOS/hackios-redmi-k90-annibale-0.3.4/tools/fixup-mu-nasm.sh "$PWD"

# Build UEFI FD (CLANGPDB)
export CLANGPDB_AARCH64_PREFIX=aarch64-linux-gnu-
python3 build_uefi.py -d warsaw
```

Expected output:
`Build/warsawPkg/RELEASE_CLANGPDB/FV/SILICIUM_UEFI.fd` (3 MiB, `FD_BASE=0xA7100000`, `FD_SIZE=0x300000`).

### 4.2 — Build `xnuloader` (`loader-phone.efi`) + Pack `loader-shell.img`

`g:\IOS\warsaw-port\src\hackios-xnu-kernel` is already cloned with `common/devices/warsaw.conf` (`-DDIRECT_PHONE_PLAT -DWARSAW_PANEL` -> `1280×2772`, stride `5120`):

```bash
cd /mnt/g/IOS/warsaw-port/src/hackios-xnu-kernel

BUILD_ID="$(git log -1 --format=%H -- xnuloader)"
EXTRA_CFLAGS="-DDIRECT_PHONE_PLAT -DWARSAW_PANEL" BUILD_ID="$BUILD_ID" xnuloader/build.sh

python3 xnuloader/mkpayload.py -o out/loader-payload.bin \
  loader.efi=xnuloader/loader-phone.efi --identity v57 --usb

UEFI_TARGET=warsaw FD_BASE=0xA7100000 FD_SIZE=0x300000 \
  PAYLOAD_BASE=0xF0000000 PAYLOAD_CAP=0x03700000 \
  python3 mkxnuimg.py -p out/loader-payload.bin -o out/loader-shell.img
```

*(Note: verify `mkxnuimg.py` picks up `Mu-Silicium` path and `warsaw.dtb`; adjust symlink or `MU_DIR` env var if it expects `hackios-xnu-kernel/Mu-Silicium`.)*

### 4.3 — Safe First Boot Test (From Windows Host PowerShell)

Never flash `boot_a` before verifying in-memory boot:

```powershell
fastboot getvar unlocked
fastboot boot G:\IOS\warsaw-port\src\hackios-xnu-kernel\out\loader-shell.img
```

---

## 5. What Still Needs macOS + Xcode

- XNU 12377 kernel compilation (including `ath12k.o`)
- arm64e iOS 26 userland, Metal/AIR shaders, and signing
- `ios26/fetch.sh` (`hdiutil`)
