# `warsaw` (REDMI K90 Ultra, M332BF) Source Porting Changes

Scoped strictly to `warsaw`; `annibale` remains unmodified and buildable.

## 1. Cloned Repositories (`g:\IOS\warsaw-port\src\`)

- `hackios-mu-silicium/` (`branch: k90-port`, `--depth 1`, no submodules fetched yet)
  - URL: `https://github.com/iola1999/hackios-mu-silicium.git`
  - Required submodules for `warsawPkg/DeviceBuild.py` (`--setup` / `--update`):
    `Binaries`, `Common/Mu`, `Common/Mu_OEM_Sample`, `Mu_Basecore`, `Silicium-ACPI`,
    `Silicon/Silicium/OpensslPkg/Library/OpensslLib/openssl`
- `hackios-xnu-kernel/` (`branch: k90-port`, `--depth 1`)
  - URL: `https://github.com/iola1999/hackios-xnu-kernel.git`

## 2. `Panel_xiaomi_p12x_42_02_0a_dsc_cmd.xml` vs `Panel_xiaomi_p11_42_0d_0a_dsc_cmd.xml`

| Field | `annibale` (P11) | `warsaw` (P12X) | Notes |
|---|---|---|---|
| `HorizontalActive × VerticalActive` | `1156 × 2510` | `1280 × 2772` | From `warsaw-live.dtb` `timing@1` |
| `HFP / HBP / HSW` | `64 / 64 / 32` | `408 / 4 / 2` | From `warsaw-live.dtb` |
| `VFP / VBP / VSW` | `64 / 64 / 32` | `54 / 10 / 10` | From `warsaw-live.dtb` |
| `InterfaceType / ColorFormat` | `9 / 3` | `9 / 3` | Identical |
| `DSIBitClockFrequency` | `1205000000` | `1384000000` | From `warsaw-live.dtb` |
| `DSIChannelId / DSIVirtualId` | `2 / 0` | `2 / 0` | Identical |
| `DSIColorFormat / DSITrafficMode / DSILanes` | `36 / 1 / 4` | `36 / 1 / 4` | Identical |
| `DSIRefreshRate` | `0x3c0000` (60 Hz) | `0x780000` (120 Hz) | `timing@1` is 120 Hz |
| `DSITEvSyncStartPos / InitVal` | `2510 / 2510` | `2772 / 2772` | Matches height |
| `DSIDSC*` (Major/Minor/Scr/Profile) | `1 / 2 / 0 / 0x0` | `1 / 2 / 0 / 0x0` | Identical (DSC 1.2) |
| `DSIDSCSliceWidth × Height` | `578 × 10` | `640 × 12` | Dual LM: `640 + 640` |
| `DSIControllerMapping` | `00` | `00` | Identical |
| `<DSIInitSequence>` packet types | All `0x39` | All `0x39` (148 cmds, 1641 B raw, 0 trailing) | Verified against `warsaw-live.dtb` |

**XML caveats for later `USE_CUSTOM_DISPLAY_DRIVER=1` bring-up:**
- `warsaw.dsc` keeps `USE_CUSTOM_DISPLAY_DRIVER = 0` (`SimpleFbDxe`, same as `annibale.dsc`), so the panel XML is bundled in FV but not executed on the initial `SimpleFbDxe` boot.
- In `<DSIInitSequence>`, vendor DT `timing@1` stores `11 00` (`ln=2, delay=90`) and `29 00` (`ln=2, delay=0`), emitted as `39 11 00 90` and `39 29 00` (vs P11's `39 11 120` and `39 29`). Verify on-device if switching to `DisplayDxe`.
- `<PanelName>` is `Panel_xiaomi_p12x_42_02_0a_dsc_cmd` (vs P11's `xiaomi p11 42 0d 0a`).

## 3. `hackios-mu-silicium` Changes

- Added `Platforms/Xiaomi/warsawPkg/` (copied from `annibalePkg/`):
  - Renamed `annibale.{dec,dsc,fdf}` → `warsaw.{dec,dsc,fdf}`.
  - `DeviceBuild.py`: updated package/platform/scope names to `warsawPkg`/`warsaw`.
  - `warsaw.dsc`: updated `PLATFORM_NAME`, `PLATFORM_GUID`, `OUTPUT_DIRECTORY`, `FLASH_DEFINITION`, SMBIOS strings (`REDMI K90 Ultra` / `warsaw` / `M332BF`), `PcdFrameBufferWidth|1280`, `PcdFrameBufferHeight|2772`, `MemoryMapLib`/`ConfigurationMapLib` paths.
  - `warsaw.fdf`: updated `FvNameGuid` and FDT path to `warsawPkg/FdtBlob/sm8750-xiaomi-warsaw.dtb`.
  - `Include/APRIORI.inc` & `Include/DXE.inc`: kept `Binaries/annibale/...` references intentionally so existing `Device-Binaries` are reused.
  - `Include/RAW.inc`: kept `Binaries/annibale/...` entries intact; updated final panel XML entry to `Panel_xiaomi_p12x_42_02_0a_dsc_cmd.xml` (fresh GUID).
  - `FdtBlob/sm8750-xiaomi-warsaw.dtb` & `Resources/DTBs/warsaw.dtb`: copied from `g:\IOS\warsaw-port\dtb\warsaw-live.dtb` (`884,589` bytes, SHA-256 `c77d7f327a0c431d4f7905ee3d4baf23876e0110aa3c235ed2e81fb9017f50b6`).
  - `RawFiles/Panel_xiaomi_p12x_42_02_0a_dsc_cmd.xml`: copied from `g:\IOS\warsaw-port\dtb\Panel_xiaomi_p12x_42_02_0a_dsc_cmd.xml`.
  - `FdtBlob/Source.txt`: updated provenance metadata.
- Added `Resources/Configs/warsaw.toml` (copied from `annibale.toml`; identical `FD_BASE=0xA7100000`, `FD_SIZE=0x300000`, `header_version=4`).

## 4. `hackios-xnu-kernel` Changes

### Applied (minimal, `annibale`-safe)
- Added `common/devices/warsaw.conf`:
  - `NAME="REDMI K90 Ultra (warsaw)"`, `UEFI_TARGET=warsaw`, `FD_BASE=0xA7100000`, `FD_SIZE=0x300000`, `PAYLOAD_BASE=0xEB700000`, `PAYLOAD_CAP=0x08000000`.
  - `LOADER_CFLAGS="-DDIRECT_PHONE_PLAT -DWARSAW_PANEL"`.
- Edited `xnuloader/loader_06_usb_entry.inc`:
  - Guarded GOP-less fallback dimensions with `#ifdef WARSAW_PANEL` → `1280 × 2772`, `stride = 1280 * 4` (`5120`); default stays `1156 × 2510`.
- Edited `xnuloader/loader_06a_screen_ui.inc`:
  - Guarded top pill label with `#ifdef WARSAW_PANEL` → `"USB Fastboot  -  warsaw"`.
- Edited `xnu/files/iokit/Kernel/MiniFramebufferDCS.inc`:
  - Verified `DCS_PANEL_MAX = 0x1a5eu` (`6750`) matches `warsaw` `mi,max-brightness-normal = 6750` (do NOT raise to `0x3fff`, which is HBM). Guarded `DCS_TEST_LEVEL = 0x3aau` (`938`) under `#ifdef WARSAW_PANEL`.
- Edited `xnu/files/iokit/Kernel/MiniFramebufferIsland.h`:
  - Guarded `FB_ISLAND_HOLE_PANEL_WIDTH/HEIGHT` (`1280u × 2772u`) and measured `dumpsys display` cutout `Rect(605, 0 - 675, 152)` under `#ifdef WARSAW_PANEL`.
- Edited `xnu/files/bsd/sys/annibale_fp.h`:
  - Guarded `ANNIBALE_FP_PANEL_W/H` (`1280u × 2772u`) under `#ifdef WARSAW_PANEL` (FOD box coordinates still pending on-device `TEAV` calibration).

### Verified Dynamic (No Code Edit Needed)
- `xnu/files/iokit/Kernel/MiniFramebufferDpuScale.inc`: reads `dst_w[0]`, `dst_w[1]`, `dst_h` dynamically from boot DPU registers (`640+640 × 2772` on `warsaw`).
- `xnu/files/bsd/dev/annibale/annibale_goodix.c`: queries `max_x`/`max_y` dynamically from the Goodix chip description and normalizes to `0..65535`.
- `mkxnuimg.py`: already fully parameterized via env vars.

### Remaining / Deferred for On-Device Verification
1. **FOD target box calibration**: `ANNIBALE_FP_FOD_{X0,Y0,X1,Y1}` in `xnu/files/bsd/sys/annibale_fp.h` still holds `annibale` coordinates.
2. **`xnuloader/test_boot_safety.py`**: unit test still uses hardcoded `1156 × 2510` buffer (optional).
3. **Camera tuning / `assemble.py`**: `warsaw` uses `warsaw_ofilm_ovx8000_wide_i.bin`, `warsaw_sunny_ov20b40_front_i.bin`, and `warsaw_sunny_ov08f10_ultra_i.bin`.
