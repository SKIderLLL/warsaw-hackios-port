# warsaw 显示与性能调优文档（亮屏 GPU 99%、滑屏帧率、`fb_direct=1` + 硬件 HUD）

本文记录 REDMI K90 Ultra（`warsaw`，SM8750，Adreno 830，iOS 26.6.2 / XNU 12377）从 `nm8` 到 `nm19` 的三项显示与性能问题排查、根因、补丁实现、二分实验数据与后续收尾事项。

---

## 1. 总览与修改清单

| 问题 | 现象 | 根因 | 修复文件 / 配置 | 状态 |
| :--- | :--- | :--- | :--- | :--- |
| 亮屏 GPU 99% 尖峰 | 点按电源键亮屏后 GPU 占用飙至 99% 并持续 ~3s | `MercuryPosterExtension` 动态壁纸未限帧 | [mercury-fps-cap.patch](file:///g:/IOS/warsaw-port/overlays/nativemetal/mercury-fps-cap.patch)（限 30 Hz `CADisplayLink`）+ [build-warsaw-userland.yml](file:///g:/IOS/warsaw-port/.github/workflows/build-warsaw-userland.yml) | 已合入 `root-nm9.apfs` 并真机验证 |
| 滑屏 ~70 FPS | 反复滑屏 CPU ~40%、GPU ~50%、FPS ~70 | 窗口服务器强制同步提交（`sWsInlineCommit` / `sWsSyncCaw`）+ 缺少 GPU governor 提频参数 | [annibale-backend.patch](file:///g:/IOS/warsaw-port/overlays/nativemetal/annibale-backend.patch) 回退强制同步提交 + boot-args `adreno8_governor=1 adreno8_hurry_speed=14` | 已在 `nm9` 真机验证（峰值 ~96 FPS） |
| 静止 CPU 高且抖动、GPU 0% | 停手静止 5s CPU 反而升高并大幅波动，GPU 0% | 1) `fb_direct=1` 在 `fb_overlay=1` 时被禁用；2) `MiniFramebufferDpuScale.inc` 禁止放大且存在无符号下溢 Bug；3) 每帧执行 `12.65 MB` CPU `dc civac` + 行哈希；4) 开启硬件叠加后 SM8750 DPU 12.0 在单管道高度 `>114` 行时卡死 | [warsaw-direct-overlay.patch](file:///g:/IOS/warsaw-port/patches/gpu2/warsaw-direct-overlay.patch)（`v11`，25444 bytes，`CRLF=0`）+ [build-warsaw-macos.yml](file:///g:/IOS/warsaw-port/.github/workflows/build-warsaw-macos.yml) | 已在 `nm19`（`NO_WIFI=1`）真机通过 `1543` swaps，**待肉眼确认显示效果与补回 `ath12k.o`** |

---

## 2. 架构与修复细节

### 2.1 `MiniFramebufferDpuScale.inc`：修复 QSEED3LITE 放大与无符号下溢
`warsaw` 的逻辑分辨率为 `1206×2622`，物理面板为 `1280×2772`（约 `1.06×` **放大**）。此前内核存在两处 Bug，导致即使在 `fb_overlay=0` 时 `fb_direct=1` 和 `drawDpuScaled()` 也在 `warsaw` 上静默失效：

1. `src_w < dst_w || src_h < dst_h` 直接返回 `false`，拒绝放大。现放宽为支持最高 `4×` 放大或 `4×` 缩小。
2. `init_x0 = (int64_t)(step_h - FLIP_QSEED3_PHASE_UNIT) / 2` 先做 `uint32_t` 减法再强转，放大时 `step_h < FLIP_QSEED3_PHASE_UNIT` 会下溢回绕为约 `+4.29e9`。现先将操作数转为 `int64_t` 再相减，并将 `init_x1` 归一化到 `[-0.5, +0.5)`，确保左右两半 `603+603 → 640+640` 对称。

### 2.2 跳过直显帧的 `12.65 MB` CPU Cache 维护
在 `MiniIOSurface.h`、`AnnibaleGPU.cpp`、`MiniFramebufferPacing.inc`、`MiniIOMobileFramebuffer.cpp` 中增加 `syncForCpu` 参数与 `MiniIOSurfaceSyncCpu()`：
- 当帧走直显路径（`will_direct` 为真）时，调用 `MiniIOSurfaceDrawn(surface, ms, false)`，跳过 per-frame `12.65 MB` `dc civac`。
- 若 `showDirect()` 临时回退到 CPU 拷贝路径，再补调 `MiniIOSurfaceSyncCpu(surfaces[0])`，保证像素一致性。

### 2.3 `MiniFramebufferDirect.inc`：灵动岛 + 分段 `dma0+dma1` 硬件 HUD
最终方案保持灵动岛双管道（`vig2` / `vig3`，各 `200×114`，`0x7fe00000`）完全不变，将原版 `440×150` 竖屏性能 HUD 按行对半拆分为两段硬件 DMA 叠加层，挂在 `lm1` stage 7/8（可通过 boot-arg `fb_direct_overlay=0` 关闭）：

```mermaid
flowchart LR
    S["IOSurface 1206x2622"] --> V0["vig0 + vig1 (QSEED3LITE 640+640x2772)"]
    I["Island 400x114 @ 0x7fe00000"] --> V2["vig2 (200x114 @ 440,46)"]
    I --> V3["vig3 (200x114 @ 640,46)"]
    H["HUD 440x150 @ 0x7fe40000 / 0x7ff00000"] --> D0["dma0 (440x75 @ 816,174, lm1 stage 7)"]
    H --> D1["dma1 (440x75 @ 816,249, lm1 stage 8)"]
    V0 --> LM["LM0 + LM1 (CTL0)"]
    V2 --> LM
    V3 --> LM
    D0 --> LM
    D1 --> LM
    LM --> DSI["INTF1 / Panel 1280x2772"]
```

关键实现参数：
- **IOVA 布局**：与灵动岛共享同一 L2 页表槽（`l2[0x1ff]`）：
  - `FBD_IOVA_ISLAND = 0x7fe00000`（`182400` B，灵动岛）
  - `FBD_IOVA_OVERLAY_0 = 0x7fe40000`、`FBD_IOVA_OVERLAY_1 = 0x7ff00000`（双缓冲 ping-pong，每槽 `<= 0x60000`）
- **256 字节对齐 stride**：`stride = (w * 4 + 255) & ~255`（`440` px → `1792` B），使下半段 `dma1` 起始地址偏移 `75 * 1792 = 134400 (0x20d00)` 满足 256 字节对齐要求。
- **SM8750 DPU 12.0 映射**：
  - `CTL_FETCH_ACTIVE` / `CTL_PIPE_ACTIVE`：`DMA0` = `bit 0`，`DMA1` = `bit 1`
  - `LM` `SRC_SEL`：`FBD_SEL_DMA_ONLY(n) = 0xc000 | n`（`dma0=0xc000`，`dma1=0xc001`）
  - `CTL_FLUSH`：`flipPipe[4].flush | flipPipe[5].flush | dimFlush[1] | FLIP_CTL_FLUSH_CTL = 0x21880`
- **稳定性**：`overlayUpdateDirect()` 使用 `fbd.islandY0 + fbd.islandH` 固定计算 `y0=174`，防止 `islandMask()` 清空 `fIsland.h` 后坐标跳变；`fbd_leave()` 和 `fbd_quiesce()` 均负责干净摘除 `dma0+dma1`。
- **回退策略**：横屏旋转 HUD 或多图层场景自动退回 CPU 路径，切回单图层竖屏时自动重新挂载 `dma0+dma1`。

---

## 3. 卡死根因二分实验记录（`nm13` → `nm19`）

早期尝试单管道 `dma0`（`440×150`）或扩展 `vig3`（`616×278`）时，均在首批 1–2 个 swap 后出现相同卡死特征：`fsr=0`（无 SMMU fault）、`dsi=0`、`tear` 继续递增，但 `flush=0x20003` 永不清零、`intf_frames=N`、`mdp=N+1`。

通过 `fb_direct_ovtest` 开关完成的精确二分矩阵如下：

| 构建 / 参数 | 叠加管道 | 区域 `w×h@y` | `stride` / 缓冲 | 缓存 / 属性 | 结果 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `nm13` | `dma0` | `440×150@174` | `1792` / `272 KiB` | `cached=1` | **卡死**（`swap 2` 后） |
| `nm14` / `nm15` | `vig3` | `616×278@46` | `2496` / `688 KiB` | `0x7fc/7fd00000` | **卡死**（`nm15` `intf_frames=4152`, `flush=0x20003`） |
| `nm16` (`ovtest=0`) | `vig3` | `616×278@46` | `2496` / `688 KiB` | `0x7fe40000`, 单次 flush, 含 HUD | **卡死**（`intf=4216 mdp=4217`） |
| `nm16-t1` (`ovtest=1`) | `vig3`（不改写） | `200×114@46` | `1600` / `178 KiB` | 仅跑软件 HUD 渲染 | **通过**（988 swaps） |
| `nm16-t2` (`ovtest=2`) | `vig3` | `616×278@46` | `2496` / `688 KiB` | 纯透明零，无 HUD 像素 | **卡死**（`intf=5058 mdp=5059`） |
| `nm17-10` (`ovtest=10`) | `vig3`（原样重写） | `200×114@46` | `1600` / `178 KiB` | `fbd_flip()` 后重写 flush | **通过**（825 swaps） |
| `nm17-11` (`ovtest=11`) | `vig3` | `200×114@46` | `1600` / `192 KiB` | 新缓冲区 `0x7fe40000` | **通过**（1044 swaps） |
| `nm17-12` (`ovtest=12`) | `vig3` | `400×114@46` | `1600` / `192 KiB` | 仅宽 `200→400` | **通过**（166 swaps） |
| `nm17-14` (`ovtest=14`) | `vig3` | `200×278@46` | `832` / `240 KiB` | `y=46..324` | **卡死**（`intf=5710 mdp=5711`） |
| `nm17-15` (`ovtest=15`) | `vig3` | `616×278@46` | `2496` / `688 KiB` | `cached=0` | **卡死**（`intf=4300 mdp=4301`） |
| `nm18-20` (`ovtest=20`) | `vig3` | `616×114@46` | `2496` / `288 KiB` | 排除大小与 stride | **通过**（1095 swaps） |
| `nm18-21` (`ovtest=21`) | `vig3` | `200×114@200` | `832` / `96 KiB` | `y=200..314`，排除 `y` 坐标 | **通过**（503 swaps） |
| `nm18-22` (`ovtest=22`) | `vig3` | `200×140@46` | `832` / `128 KiB` | `y=46..186`，锁定高度 | **卡死**（`intf=4122 mdp=4123`） |
| `nm18-25` (`ovtest=25`) | `vig3` | `200×278@46` | `832` / `240 KiB` | `CDP_CNTL=0` | **卡死**（`intf=4043 mdp=4044`） |
| **`nm19` (`v11`)** | **`dma0+dma1`** | **`440×(75+75)@174`** | **`1792` / `272 KiB`** | **每段 `75` 行 ≤ `114`** | **通过（1543 swaps，零 stall）** |

**结论**：在当前 `DPU 12.0` + `fbd_island_pipe()` 配置下，卡死与 HUD 像素、IOVA、双 flush、缓冲区大小、stride、`cached` 属性、`CDP_CNTL` 和起始 `y` 坐标均无关；唯一触发条件是**单叠加管道高度 `h > 114`（疑似 `128` 行阈值）**。将 `440×150` HUD 拆分为两段 `75` 行（`dma0+dma1`）即可完全避开。

---

## 4. `tl: v` 合成耗时对比（真机实测，`swap >= 3`）

数据均由对应实时日志中 `tl: v <swap> ready ... shown <t0> done <t1>` 的 `done - shown`（微秒）统计：

| 日志 | 路径 | 样本数 `n` | `min` (µs) | `p50` (µs) | `p95` (µs) | `max` (µs) | `avg` (µs) |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| `nm9-live-clean.log` | CPU 拷贝（`fb_overlay=1`） | 2250 | 223 | 4338 | 5103 | 12772 | 3787.3 |
| `nm13b-live.log` | 直显（`fb_overlay=0`） | 94 | 9 | 12 | 21 | 28 | 13.3 |
| `nm16-t1-live.log` | 直显 + 软件 HUD（不改写 `vig3`） | 988 | 9 | 18 | 4380 | 6962 | 932.6 |
| `nm18-20-live.log` | 直显 + `vig3` `616×114@46` | 1095 | 9 | 16 | 4127 | 8489 | 959.6 |
| `nm18-21-live.log` | 直显 + `vig3` `200×114@200` | 503 | 9 | 103 | 2444 | 8580 | 659.6 |
| **`nm19-post.log`** | **直显 + `dma0+dma1` `440×150` HUD** | **1543** | **8** | **11** | **4258** | **5271** | **436.2** |

说明：
- **`nm19` 的 `p50` 较 `nm9` 从 `4338 µs` 降至 `11 µs`（降低约 394×），均值从 `3787.3 µs` 降至 `436.2 µs`（降低约 8.7×）。**
- `nm19` 中 `p95=4258 µs` 是 120 Hz 连续刷帧时在 `flip_target()` 等待上一帧 vsync latch 的正常节奏（单帧周期 `8333 µs`）。
- `nm19-post.log` 连续直显统计：`361 + 248 + 52 + 52 + 185 + 350 + 227 = 1475` 帧直显、**0 次回退**、`fsr=0`、无 stall。

---

## 5. 当前产物校验信息

- 补丁：[warsaw-direct-overlay.patch](file:///g:/IOS/warsaw-port/patches/gpu2/warsaw-direct-overlay.patch)（`25444` bytes，`CRLF=0`，`git apply --check` 通过）
- `nm19` 内核 SHA256（`NO_WIFI=1` 临时迭代版）：`f04d1f272a6251c19e3ca400fd121c09bcc3bf3e298884e830862b1ce7ea3e86`
- `nm19` payload：`standalone-payload-nm19.bin`（`55541608` bytes，SHA256 `c6464a05beb924febca1e2488a1841eba10571eb285bc0d9cbf96dae57a81b5f`）
- `nm19` 启动镜像：`warsaw-ios-boot-nm19.img`（`39786496` bytes）
- 底座 userland：`root-nm9.apfs`
  - `libannibale-sb26.dylib`（30 Hz 壁纸限帧）：`0c682064693aa0298c5af464b8279de7d4b95c19532fc16c08edda804cd0c49b`
  - `libNativeMetalA830.dylib`（异步提交）：`e41f901c5673e2b3b2b726833926657c59fcba4323ce78106b5221f136b28478`

---

## 6. 待办事项

1. **真机人工验收 `nm19`**：
   - 确认灵动岛与右上角 `440×150` HUD 正常显示、上下两半（`y=174..248` 与 `249..323`）无缝对齐、数据实时刷新。
   - 记录停手静止 5–10s 后的 HUD CPU%、GPU%、温度（对比此前静止抖动与 96.5°C 降频）。
   - 记录反复滑屏时 HUD 上的实际 FPS（对比 `nm9` ~96 FPS 峰值）。
2. **最终带 Wi-Fi 构建**：
   - `nm10`–`nm19` 均为 `NO_WIFI=1` 快速测试内核，**最终交付内核必须包含 `ath12k.o`**（本地构建或按需走 GitHub Actions 工作流）。
   - 确认无误后可按需移除临时诊断函数 `fbd_dump_stall()`，重新生成补丁并复核 `CRLF=0`。
3. **版本提交**：当前工作区变更尚未 commit / push（`.github/workflows/build-warsaw-macos.yml`、`.github/workflows/build-warsaw-userland.yml`、`overlays/nativemetal/annibale-backend.patch`、`overlays/nativemetal/mercury-fps-cap.patch`、`patches/gpu2/warsaw-direct-overlay.patch` 与本文档）。
