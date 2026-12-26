# 使用 GitHub Actions 私有仓库 (`macos-15`) 编译 `warsaw` 内核与 Loader

本工作流**不需要实体 Mac**，也不需要上传任何私密固件（`fw/`、`backup/`、`wifi-mac.txt` 均已被 `.gitignore` 严格忽略）。

## 1. 创建私有仓库并推送（首次一次性）

> **安全提醒**：请务必创建 **Private（私有）** 仓库，且不要强制添加 `fw/`、`backup/` 或 `extdeps/`。

在 GitHub 网页新建一个 **Private** 空仓库（例如 `warsaw-hackios-port`），然后在 Windows PowerShell 执行：

```powershell
cd G:\IOS\warsaw-port
# 确认没有误加入 fw/ 或 backup/
git status
git ls-files | Select-String "fw/|backup/|extdeps/"   # 应当没有任何输出

git remote add origin https://github.com/<你的用户名>/warsaw-hackios-port.git
git push -u origin main
```

（如果想用命令行创建私有仓库，也可先 `gh auth login` 再执行 `gh repo create warsaw-hackios-port --private --source=. --push`。）

## 2. 手动触发 macOS 编译

1. 打开你的私有仓库 → **Actions** → 左侧选择 **Build warsaw XNU Kernel & Loader (macOS)**。
2. 点击 **Run workflow**：
   - 第一次建议先选 **`loader-only`**（1～2 分钟，验证工作流与环境；几乎不耗免费额度）。
   - 然后再选 **`loader-and-kernel`**（可按需勾选 `no_wifi=true` 加速首次冒烟测试，不编 `ath12k.o`）。
3. 免费账号每月有 2,000 分钟私有仓库额度，macOS Runner 消耗倍率为 **10×**（实际约 **200 分钟/月**）。本工作流默认只在**手动点击 Run workflow** 时触发，不会在普通 commit 时浪费额度。

## 3. 下载产物回 Windows 并在本地打包测试镜像

工作流完成后，在 **Artifacts** 里下载 `warsaw-macos-...` 压缩包，解压得到：
- `loader-phone.efi` / `loader-payload.bin`
- `xnu12377-local.bin`（或 `mach.development.*`）
- `xnu26-build.log` 等构建日志（若编译失败，可直接查看日志最后报错）

回到 Windows / WSL2，用我们已经验证亮屏的 `SILICIUM_UEFI.fd` 和 `PAYLOAD_BASE=0xF0000000 PAYLOAD_CAP=0x03700000` 打包测试镜像，**先用 `fastboot boot` 纯内存临时启动测试，不要直接刷分区**。

## 4. 说明与限制

- 当前 workflow 聚焦构建 **XNU 12377 内核 + `warsaw` `xnuloader`**（无需下载 10.4 GB 的 IPSW，节省大量 Runner 时间与磁盘空间）。
- iOS 26 `arm64e` 用户态（`userland/`）与 Mesa/AIR 驱动（需 Docker）体积较大、耗时较长，后续等内核在 `warsaw` 真机上跑通启动日志后，再决定是否按 [macos-handoff/README-MACOS.md](../macos-handoff/README-MACOS.md) 在云 Mac 或分步 CI 中构建。
