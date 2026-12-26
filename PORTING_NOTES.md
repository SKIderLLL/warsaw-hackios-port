# REDMI K90 Ultra (`warsaw` / `M332BF`) HackiOS 移植调研记录

采集方式：**全程纯只读**（未写入手机任何分区、未重启、未改动设备状态）。

## 1. 设备与原厂备份清单

- 序列号：`75240cf7`
- 型号：`M332BF`（代号 `warsaw`）
- SoC：`SM8750`（`soc_id=618 / 0x26a`，`machine=SUN`，`revision=2.0`）
- RAM：16 GB（`MemTotal: 15468924 kB`）
- Android / HyperOS：`16` / `OS3.0.307.0.WHPCNXM`（Kernel `6.6.118-android15`）
- 当前槽位：`_b`（KernelSU root）
- **注意**：Android 属性 `ro.boot.flash.locked=1`、`ro.boot.vbmeta.device_state=locked`、`ro.boot.verifiedbootstate=green`（疑似被 root 模块隐藏）；首次进 LK `fastboot` 时务必先执行 `fastboot getvar unlocked` 核实真实解锁状态。

### 已提取备份（`g:\IOS\warsaw-port\backup\` & `dtb\`）

| 文件 | 大小 (B) | SHA-256 |
|---|---|---|
| `backup/boot_b.img` | 100,663,296 | `e7d16f3a1dc9a69f1d79a87609157b2548027e3fd08a05ace76ffe7dfa815337` |
| `backup/vendor_boot_b.img` | 100,663,296 | `e155bce3a04108db7cfdb49de15a4c9b1d42f1609312305b79266c73cf264711` |
| `backup/dtbo_b.img` | 25,165,824 | `3d30bbb92080a99c94456ecd72725f98ead08430e0c1b44e4e09cf1c523af3d4` |
| `dtb/warsaw-live.dtb` | 884,589 | `c77d7f327a0c431d4f7905ee3d4baf23876e0110aa3c235ed2e81fb9017f50b6` |

### 已提取固件（`g:\IOS\warsaw-port\fw\`）

- `gen80000_zap.mbn`（12,088 B）
- `vpu35_4v.mbn`（2,413,256 B）
- `wifi-mac.txt`（`5a:19:5d:71:c7:62`）
- `bluetooth_b.img`（8,388,608 B，SHA-256 `54a2fe4431032b6fd8b2d7883b93fc779f40ad1e84d2a54c2790544180db0ab1`）
- `modem_b.img`（211,812,352 B，SHA-256 `fb3c71d69c324eb8ccab43eb0541de461a6c36a09b15b0e8690b871a6f227707`）
- `camera/com.qti.sensormodule.warsaw_ofilm_ovx8000_wide_i.bin`
- `camera/com.qti.sensormodule.warsaw_sunny_ov20b40_front_i.bin`
- `camera/com.qti.sensormodule.warsaw_sunny_ov08f10_ultra_i.bin`
- `camera/com.qti.tuned.warsaw_{ofilm_ovx8000_wide,sunny_ov20b40_front,sunny_ov08f10_ultra}_i.bin`

> 挖孔与亮度实测（`dumpsys display` + `warsaw-live.dtb`）：
> - 挖孔矩形：`Rect(605, 0 - 675, 152)`（1280×2772，居中宽 70 px），四角圆角半径 `158` px。
> - 亮度：`mi,max-brightness-normal = 6750`（`0x1a5e`，与 `annibale` **完全一致**，切勿改成 `0x3fff`），`qcom,mdss-brightness-init-level = 938`（`0x3aa`）。
> - `modem_b` / `bluetooth_b` 已只读提取完成；`boot_a` 仍仅核验了 `ANDROID!` 魔数。

## 2. 硬件资源核验结论（`warsaw-live.dtb` vs `annibale`）

以下寄存器基址与保留内存**全部与 `annibale` 逐项一致**：

- 中断/定时/邮箱：GICv3 `0x16000000` / `0x16080000`、GIC ITS `0x16040000`、PDC `0xb220000`、`arch_timer`、IPCC `0x406000`
- 时钟/GPIO/PMIC：TLMM `0xf000000`、GCC `0x100000`、DISPCC `0xaf00000`、SPMI arb `0xc42d000`
- 显示控制器：MDP `0xae00000`、DSI ctrl0 `0xae94000` / phy0 `0xae95500`、ctrl1 `0xae96000` / phy1 `0xae97500`、TE=GPIO86、RST=GPIO98、BL=DCS `0x3fff`
- 串口：UART SE7 `0xa9c000`（`serial0`）、HSUART SE14 `0x898000`（`hsuart0`）
- 触摸：`spi@a88000` / `goodix@0`（`xiaomi,touch-spi`），IRQ=GPIO162，RST=GPIO161，15 MHz
- GPU / SMMU：KGSL `0x3d00000`、`kgsl-smmu@3da0000`、`apps-smmu@15000000`
- Wi-Fi / BT：`qcom,cnss-kiwi@b0000000`、`pcie@1c00000`、`bt_kiwi`
- 音频功放 / 马达 / 充电：`i2c@980000`（`tfa98xx_1@34`、`tfa98xx_2@36`）、`pmih010x@7/qcom,hv-haptics@f000`、`i2c@a94000`（`bq27z561@55`、`sc8585@6e`）
- 存储 / 远端处理器：UFSHC `0x1d84000`、Modem/ADSP/CDSP PAS、`camcc` `0xade0000`、CCI0 `0xac7b000`
- 保留内存：`splash_region` `0xfc800000 + 0x2b00000`、`ramoops` `0xa3500000 + 0x400000`、`aop_cmd_db` `0x81c60000`、`smem` `0x81d00000`、`mpss` `0x8ba00000`、`cdsp` `0x9d200000`、`adspslpi` `0x9ee00000`

### 实际差异（需在移植时修改）

1. **显示面板**：`qcom,mdss_dsi_p12x_42_02_0a_dsc_cmd`（`mi,panel-id = 0x50313258 0x42020a`）
   - 分辨率 **1280×2772**（`annibale` 为 1156×2510）
   - `display-topology = [2, 2, 1]`（双 LM，每侧 **640** 列，vs `annibale` 578 列）
   - DSC **1.2**，slice **640×12**，8 bpp compressed，2 slices/pkt，`qcom,mdss-dsi-bpp = 30`
   - 刷新率：60 / 120 / 144 / 165 Hz（`timing@0..3`），`clk = 1384000000`
   - 时序：`hfp/hbp/hpw = 408/4/2`，`vfp/vbp/vpw = 54/10/10`
   - `on-command` 位于 `timing@1`（1641 字节 → **148 条** XML 初始化指令）
   - 已生成：`dtb/Panel_xiaomi_p12x_42_02_0a_dsc_cmd.xml`（注意：需人工核对 DCS 末尾及 `phy_timings` 与 `DSIChannelId` / `DSIColorFormat` 是否需要微调）
2. **触摸坐标**：`goodix,panel-max-x = 127999`、`goodix,panel-max-y = 277199`（`goodix_cfg_group_warsaw` / `goodix_firmware_warsaw`）
3. **相机模组**：主摄换为欧菲光 `warsaw_ofilm_ovx8000_wide_i.bin`；前摄同为舜宇 `ov20b40`；超广角为 `warsaw_sunny_ov08f10_ultra_i.bin`
4. **独有外设**：`/soc/xiaomi_fan`（主动散热风扇，PWM + LDO，初期 bring-up 可忽略）

## 3. 本机（Windows）当前环境与下一步

- 已有：`git 2.55`、`python 3.13.14`、G 盘可用 ~220 GB
- 缺失：`docker`、WSL 发行版、`dtc`/`fdtoverlay`、`clang`/`llvm-objcopy`、`7z`
- 缺失源码：`hackios-xnu-kernel/`、`hackios-xnu-userland/`、`hackios-mu-silicium`

### 可在 Windows 上继续推进的工作（无需 macOS）

1. **安装 WSL2（Ubuntu）+ Docker Desktop**（或直接在 WSL2 Ubuntu 里装 `clang`、`lld`、`nasm`、`python3`、`device-tree-compiler`、`docker.io`）。
2. **克隆 `hackios-mu-silicium`（`k90-port` 分支）**，复制 `Platforms/Xiaomi/annibalePkg` 为 `warsawPkg`，替换为 `warsaw-live.dtb` + `Panel_xiaomi_p12x_42_02_0a_dsc_cmd.xml`，编出 `SILICIUM_UEFI.fd`。
3. **克隆 `hackios-xnu-kernel`（`k90-port` 分支）**，适配 `xnuloader` 帧缓冲 `1280×2772`（stride `5120`），用 clang/llvm-objcopy 打包出 `warsaw` 专属 `loader-shell.img`。
4. 先在 LK fastboot 执行 `fastboot getvar unlocked` 核实解锁状态，再用 **`fastboot boot loader-shell.img`** 纯内存临时启动，确认开机菜单能正常亮屏显示（不写手机任何分区）。

### 已验证的真机里程碑（2026-12-26）

- **真实解锁状态**：LK Fastboot 返回 `unlocked: yes`、`current-slot: b`、`product: warsaw`
- **纯内存临时启动成功**（**未写入手机任何分区**）：
  - `loader-shell-v2.img`（`FD_BASE=0xA7100000`, `FD_SIZE=0x300000`, `PAYLOAD_BASE=0xF0000000`, `PAYLOAD_CAP=0x03700000`，SHA-256：`12eedd072f399be30651aace55e2090d07750ac7c46ce908359e0fab9b8d40b7`）
  - 14 秒后 USB 成功枚举 **`xnuloader`**（`version-bootloader: a1027c61fe38-warsaw`，`build-id: a1027c61fe38526eb77758abde0b6691231ae793`，`version: 0.5`）
  - 手机屏幕**正常亮起并显示 `HACKIOS K90 BOOT MENU`**
- **关键坑记录**：`MemoryMapLib.c` 中的 `XNU_Payload` 保留区为 `[0xF0000000, 0xF3800000)`；使用 `0xEB700000` 会导致 `XnuLoader` 读不到载荷并触发 `PSCI SYSTEM_RESET` 回到 Android。已同步修正 `common/devices/warsaw.conf`。

### 仍需 macOS + Xcode 的环节

- 编译 XNU 12377 内核（含 `ath12k.o`）
- 编译 arm64e iOS 26 用户态、Metal/AIR 驱动与签名
- 如果没有实体 Mac，后期可考虑云 Mac / macOS 构建机来完成内核与用户态编译（把我们在 `warsaw` 上改好的 `MiniIOMobileFramebuffer` 与触摸坐标补丁直接带过去）。
