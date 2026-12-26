# `warsaw` (`REDMI K90 Ultra`) `root.apfs` / 独立启动打包环境核对

核对时间：2026-12-26（WSL2 `Ubuntu-24.04`）。

## 1. WSL2 打包依赖状态（✅ 全部就绪，无需额外安装）

| 工具 / 库 | 实测版本 / 路径 | 状态 |
|---|---|---|
| `python3` | `Python 3.12.3` | ✅ |
| `cryptography` | `41.0.7` | ✅ |
| `liblzfse1` | `/lib/x86_64-linux-gnu/liblzfse.so.1` | ✅ |
| `7z` | `/usr/bin/7z` (`7-Zip 23.01 (x64)`) | ✅（注：命令名是 `7z`，无 `7zz`） |
| `lz4` | `/usr/bin/lz4` (`v1.9.4`) | ✅ |

`mkstandalone.py --test`：`PASS`。

## 2. `tools/release/assemble.py` 与 `warsaw` 固件参数核对

- **`assemble.py`** 本身不硬编码机型相机文件名，而是直接按发布包 `local-files.plist` 里的 `r["module"]` / `r["tuned"]` / `r["name"]` 取文件。
- **硬编码位置在 `build-release.py`**（构建 `annibale` 发布配方时）：
  - Wi-Fi 板级文件写死 `bd_p11.elf`；`warsaw` 的 `modem_b.img` 中同时含 `bd_p11.elf`（88,788 B）和 **`bd_p12x.elf`**（88,792 B，`warsaw` 实际板级数据，建议优先用 `bd_p12x.elf`）。
  - 相机文件写死 `annibale_sunny_ov20b40_front_i.bin` 与 `annibale_aac_ovx8000_wide_i.bin`；`warsaw` 为 `warsaw_sunny_ov20b40_front_i.bin` 与 `warsaw_ofilm_ovx8000_wide_i.bin`（另有 `warsaw_sunny_ov08f10_ultra_i.bin`）。
- **`wifi-mac.txt`**：已通过 `xnuloader/wifi_mac.py:read_factory_mac()` 校验（`5a:19:5d:71:c7:62`）。
- **相机工具实测（`g:\IOS\warsaw-port\fw\camera\`）**：
  - `camtuning.py`：前摄 mode 4（`camera-ov20b40.isp`, 40 KB）与主摄 mode 24（`camera-ovx8000.isp`, 29 KB）**均已成功生成**。
  - `camsensor.py --profile`：报 `unverified annibale sensor module`，原因是 `tools/camsensor_profile.py` 写死了 `annibale` 的 `FRONT_SOURCE_SHA256` 和 `BACK_SOURCE_SHA256` 白名单；后续只需校验 `warsaw` 的 V5.2.1 mode 4/24 结构后补上 `warsaw` 哈希即可。

## 3. 已有本地构建产物

- `SILICIUM_UEFI.fd`（3.0 MiB）：`src/hackios-mu-silicium/Build/warsawPkg/RELEASE_CLANGPDB/FV/SILICIUM_UEFI.fd`
- `loader-phone.efi`（158 KB）：`src/hackios-xnu-kernel/xnuloader/loader-phone.efi`
- `loader-shell.img` / `loader-shell-v2.img`（2.1 MiB）：`src/hackios-xnu-kernel/out/`

## 4. 等 GitHub Actions 产出 `xnu12377-local.bin` 与 `loader-phone.efi` 后的合包命令

在 WSL2 `Ubuntu-24.04` 中执行（假设产物放在 `out/ci/`，且已准备好 `root.apfs` 和 `flashboot.apfs`）：

```bash
K=/mnt/g/IOS/warsaw-port/src/hackios-xnu-kernel
FW=/mnt/g/IOS/warsaw-port/fw
OUT=/mnt/g/IOS/warsaw-port/out

# 1. 替换/放入 CI 编出的 loader-phone.efi（如需）
# cp "$OUT/ci/loader-phone.efi" "$K/xnuloader/loader-phone.efi"

# 2. 合成独立启动 payload（带 warsaw 实机 Wi-Fi MAC，跳过 lz4 因为 reseal-loader-img.py 吃未压缩 payload）
python3 "$K/xnuloader/mkstandalone.py" --no-lz4 \
  --kernel "$OUT/ci/xnu12377-local.bin" \
  --ramdisk "$OUT/root.apfs" \
  --boot-image "$OUT/flashboot.apfs" \
  --wifi-mac-file "$FW/wifi-mac.txt" \
  -o "$OUT/standalone-payload.bin"

# 3. 用 warsaw 自己的 loader-shell.img 封装成待测试 boot-warsaw-test.img
python3 "$K/tools/reseal-loader-img.py" \
  "$K/out/loader-shell-v2.img" \
  "$OUT/standalone-payload.bin" \
  -o "$OUT/boot-warsaw-test.img"
```

> 封装完成后先用 `fastboot getvar unlocked` 确认解锁状态，再以 `fastboot boot G:\IOS\warsaw-port\out\boot-warsaw-test.img` 纯内存临时启动测试（不写入任何分区）。
