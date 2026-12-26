# REDMI K90 Ultra (`warsaw` / `M332BF`) — macOS + Xcode Handoff Kit

This directory contains everything needed to move from the verified Windows/WSL2 bootloader milestone to compiling the **XNU 12377 kernel** (with `ath12k` Wi-Fi), **arm64e iOS 26 userland**, and packing a **testable `warsaw` boot image** on macOS + Xcode.

---

## 1. Already Verified on Windows (Do NOT Redo)

| Item | Verified Value |
|---|---|
| Device | REDMI K90 Ultra (`warsaw` / `M332BF`, SM8750, 16 GB RAM, serial `75240cf7`) |
| Bootloader status | `unlocked: yes`, `current-slot: b`, `product: warsaw` |
| Prebuilt UEFI (`SILICIUM_UEFI.fd`) | `3.0 MiB`, SHA-256 `4547afafc75b5c7b72d4ae0ed1bad3170c2778e208b367e52436586fea496760` |
| Verified loader shell (`loader-shell-v2.img`) | SHA-256 `12eedd072f399be30651aace55e2090d07750ac7c46ce908359e0fab9b8d40b7` |
| Hardware boot result | Pure in-memory `fastboot boot` enumerated `xnuloader` in **14s** (`version-bootloader: a1027c61fe38-warsaw`, `version: 0.5`) and displayed **`HACKIOS K90 BOOT MENU`** on the `1280x2772` P12X panel. |
| Verified memory map | `FD_BASE=0xA7100000`, `FD_SIZE=0x300000`, `PAYLOAD_BASE=0xF0000000`, `PAYLOAD_CAP=0x03700000` (matches `warsawPkg` `MemoryMapLib.c` `XNU_Payload [0xF0000000, 0xF3800000)`). |

> **Important:** You do **not** need to rebuild Mu-Silicium on macOS. Pass the prebuilt `SILICIUM_UEFI.fd` and `dtb/warsaw-live.dtb` directly to `mkxnuimg.py` (handled automatically by `build-warsaw-macos.sh`).

---

## 2. Options for Obtaining macOS + Xcode

| Option | Pros | Cons / Notes |
|---|---|---|
| **Local Mac (Apple Silicon)** | Fastest, easiest USB `fastboot boot`, zero recurring cost | Requires physical Mac with Xcode and >= 60 GB free disk |
| **Cloud Mac** (MacStadium, AWS EC2 Mac, Scaleway Mac mini M1/M2/M4) | Dedicated macOS + Xcode, SSH access, full disk persistence | Paid hourly/monthly; transfer built `.img` back to Windows for `fastboot boot` |
| **GitHub Actions `macos-15`** | Free tier for small/quick builds or private testing | Ephemeral disk (~14-30 GB free may be tight for full IPSW + userland); slower for iterative kernel debugging |

> **SECURITY WARNING — NEVER UPLOAD PRIVATE FILES:**
> Never commit, push, or upload `fw/`, `backup/` (including `boot_b.img`, `vendor_boot_b.img`, `dtbo_b.img`, `modem_b.img`, `bluetooth_b.img`), or `fw/wifi-mac.txt` to any **public** repository, public CI artifact, or public cloud bucket! If using GitHub Actions, keep the repository strictly private or pass firmware only via encrypted local/private storage.

---

## 3. Exact Files to Transfer from Windows

Copy the following from `g:\IOS\warsaw-port\` to your Mac (keeping the same relative layout under a single directory, e.g. `~/warsaw-port/`):

```text
warsaw-port/
├── macos-handoff/
│   ├── README-MACOS.md
│   ├── check-warsaw-macos.sh
│   └── build-warsaw-macos.sh
├── patches/
│   ├── xnu-kernel-warsaw.patch
│   └── mu-silicium-warsaw.patch
├── dtb/
│   ├── warsaw-live.dtb
│   └── Panel_xiaomi_p12x_42_02_0a_dsc_cmd.xml
├── fw/
│   ├── gen80000_zap.mbn
│   ├── vpu35_4v.mbn
│   ├── wifi-mac.txt
│   ├── camera/
│   │   ├── com.qti.sensormodule.warsaw_ofilm_ovx8000_wide_i.bin
│   │   ├── com.qti.sensormodule.warsaw_sunny_ov20b40_front_i.bin
│   │   ├── com.qti.sensormodule.warsaw_sunny_ov08f10_ultra_i.bin
│   │   └── com.qti.tuned.warsaw_*_i.bin
│   ├── extracted-wifi/
│   │   ├── amss20.bin
│   │   ├── regdb.bin
│   │   ├── bd_p12x.elf
│   │   ├── bd_p11.elf
│   │   └── phy_ucode20.elf
│   └── extracted-bt/
│       ├── hmtbtfw20.tlv
│       ├── hmtbtfw20.ver
│       └── hmtnv20.bin
└── src/
    └── hackios-mu-silicium/
        └── Build/warsawPkg/RELEASE_CLANGPDB/FV/SILICIUM_UEFI.fd
```

*Optional:* `src/hackios-xnu-kernel/out/loader-shell-v2.img` if you want a local copy of the verified shell image for reference. You do **not** need to transfer `backup/` (`boot_b.img`, etc.) or `extdeps/` to the Mac for building.

---

## 4. Step-by-Step Build Instructions (on macOS)

### Step 1: Make scripts executable & check environment

```bash
cd ~/warsaw-port
chmod +x macos-handoff/*.sh
./macos-handoff/check-warsaw-macos.sh
```

Install any missing tools reported by `check-warsaw-macos.sh`:

```bash
xcode-select --install          # or install full Xcode from App Store / developer.apple.com
brew install sevenzip llvm python3 git
python3 -m pip install --user cryptography
```

> Docker is **optional** on macOS for the first kernel boot; it is only needed later for Mesa/AIR patch prep (`tools/mk-mesa.sh`) and Linux `apfs-tool`.

### Step 2: Clone sources & apply `warsaw` kernel patch

```bash
./macos-handoff/build-warsaw-macos.sh clone
./macos-handoff/build-warsaw-macos.sh patch
```

By default this creates the build workspace at `~/warsaw-port/macos-build/` (override with `BUILD_ROOT=/path/to/dir`).

### Step 3: Build the XNU 12377 kernel (with `ath12k` Wi-Fi)

```bash
./macos-handoff/build-warsaw-macos.sh kernel
```

This stages `fw-wifi`, `fw-bt`, and `fw-iris`, builds `ath12k.o` if `tools/mk-ath12k.sh` is present, runs `xnu26/build-macos.sh` with logs redirected to `out/xnu26-build.log`, and registers `xnu12377-local.bin`.

### Step 4: Download & decrypt iOS 26 IPSW (for userland)

Inside `macos-build/` (approx. 10.4 GB download; exact filenames from `docs/development.md`):

```bash
cd ~/warsaw-port/macos-build
D=hackios-xnu-kernel/out/ipsw/v57/26; mkdir -p "$D"
URL="https://updates.cdn-apple.com/2026SummerFCS/c2f9fa07-0acc-4038-99f4-d7a4b1ac9c06/iPhone18,3_26.6.2_23G90_Restore.ipsw"
python3 tools/ipsw/fetch.py 094-96558-090.dmg.aea "$D/os.dmg.aea" "$URL" 11481186987
python3 tools/ipsw/fetch.py 094-95851-092.dmg.aea "$D/systemos.dmg.aea" "$URL" 11481186987
python3 tools/ipsw/fetch.py 094-96441-094.dmg "$D/appos.dmg" "$URL" 11481186987
for n in os systemos; do
  python3 tools/ipsw/aea.py "$D/$n.dmg.aea" "$D/$n.dmg"
done
bash hackios-xnu-userland/ios26/fetch.sh
```

### Step 5: Build userland & `flashboot.apfs`

```bash
cd ~/warsaw-port
./macos-handoff/build-warsaw-macos.sh userland
```

> **Camera sensormodule note for `warsaw`:**
> `hackios-xnu-userland/userland/build.sh` historically expects `annibale` camera filenames:
> - `com.qti.sensormodule.annibale_aac_ovx8000_wide_i.bin`
> - `com.qti.sensormodule.annibale_sunny_ov20b40_front_i.bin`
>
> `warsaw` uses:
> - `com.qti.sensormodule.warsaw_ofilm_ovx8000_wide_i.bin`
> - `com.qti.sensormodule.warsaw_sunny_ov20b40_front_i.bin`
>
> For initial bring-up, `build-warsaw-macos.sh userland` stages the real `warsaw` bins into `hackios-xnu-userland/fw-camera/` and warns you clearly if a manual symlink or `userland/build.sh` patch is needed. Once camera bring-up starts, patch `userland/build.sh` and `camsensor.py` tuning references cleanly for `warsaw`.

### Step 6: Build `xnuloader` & pack boot image (using prebuilt `SILICIUM_UEFI.fd`)

```bash
./macos-handoff/build-warsaw-macos.sh loader
```

This compiles `xnuloader` with `EXTRA_CFLAGS="-DDIRECT_PHONE_PLAT -DWARSAW_PANEL"`, packs `standalone-payload.bin` (`mkstandalone.py --no-lz4`), and invokes `mkxnuimg.py` with:
- `UEFI_TARGET=warsaw`
- `UEFI_FD=$WARSAW_PORT_DIR/src/hackios-mu-silicium/Build/warsawPkg/RELEASE_CLANGPDB/FV/SILICIUM_UEFI.fd`
- `DTB=$WARSAW_PORT_DIR/dtb/warsaw-live.dtb`
- `FD_BASE=0xA7100000`, `FD_SIZE=0x300000`
- `PAYLOAD_BASE=0xF0000000`, `PAYLOAD_CAP=0x03700000`

Output: `macos-build/hackios-xnu-kernel/out/warsaw-boot-test.img`

---

## 5. Safe First Kernel `fastboot boot` Test

> **SAFETY RULE: NEVER run `fastboot flash`, `fastboot erase`, or `fastboot set_active` before verifying boot in memory with `fastboot boot`!**

If you built on a cloud Mac, transfer `warsaw-boot-test.img` back to your Windows machine first. Then with the phone connected over USB:

```bash
adb -s 75240cf7 reboot bootloader
# Wait until fastboot sees the device:
fastboot devices
fastboot -s 75240cf7 getvar unlocked
fastboot -s 75240cf7 getvar current-slot
# Confirm unlocked: yes and current-slot: b, then boot IN MEMORY ONLY:
fastboot -s 75240cf7 boot warsaw-boot-test.img
```

If anything fails or hangs, hold Power (~10-15s) to force-reboot safely back into unmodified HyperOS on slot `_b`.

---

## 6. Deferred Items to Verify On-Device After First Kernel Boot

1. **FOD target box coordinates:** `ANNIBALE_FP_FOD_{X0,Y0,X1,Y1}` in `xnu/files/bsd/sys/annibale_fp.h` still use `annibale` values; recalibrate using on-device `TEAV` readings for `1280x2772`.
2. **Wi-Fi board data file:** `warsaw` has `bd_p12x.elf` (extracted in `fw/extracted-wifi/`). Verify whether `package.py` / `ath12k` loads `bd_p12x.elf` or needs renaming to `bd_p11.elf`.
3. **Camera tuning:** `warsaw` uses Ofilm `ovx8000` wide, Sunny `ov20b40` front, and Sunny `ov08f10` ultra.
4. **Panel XML (`USE_CUSTOM_DISPLAY_DRIVER=1`):** Initial bring-up uses `SimpleFbDxe` (`USE_CUSTOM_DISPLAY_DRIVER=0`). Verify `39 11 00 90` / `39 29 00` format if switching to `DisplayDxe`.
