# `warsaw-port` 全栈 100% 零虚拟机 Apple ID / App Store / iCloud / 独立 APNs（`v78` 移植）

> 参考与致谢：本模块基于 [GIT-LINCC/nx789j-hakios-ios26](https://github.com/GIT-LINCC/nx789j-hakios-ios26)（`v78` 里程碑，保留原文件 SPDX 许可证头与版权声明）整理并适配至 `warsaw-port`（REDMI K90 Ultra / `M332BF` / `SM8750`）。

## 一、移植内容总览

### 1. 内核层：`overlays/v78-zero-vm/kernel/`

| 文件 | 作用 |
| :--- | :--- |
| `added/bsd/dev/HakiosFairPlayCore.h` | 纯整数（`FP_ARITH=0`）、零分配热路径 AES-128 / MD5 / AES-128-CBC 4 KB 按页解密核心与 512 切片句柄表 |
| `added/bsd/dev/hakios_fairplay.c` | `/dev/hakios_fp`（仅 root `0600`）+ `text_crypter_create_hook_set` + 只读统计 `sysctl hw.nx789j_fp_stats` + 引导参数开关 `hakios_fp_pager=0` |
| `added/bsd/kern/MiniSandboxPolicyCore.h` | 原厂 App Store 沙盒策略与 `/var/jb`、`/redwood`、**`/annibale` 管理目录**隐藏逻辑（保留 `/annibale/lib` 供 Metal/VT/Audio 使用） |
| `added/bsd/kern/kern_minimac.c` | **与 `warsaw-port` 原版无损合并**：完整保留容器标签、沙盒扩展生命周期、`miniamfi_blob_entitlements_init`（XML+DER v1）、`CS_DEBUGGED` 与 AMFI `0x66` 约束校验；新增 `CS_VALIDATION_CATEGORY_APP_STORE` 分类、`miniamfi_app_no_platform=1`、`hakios_hide_jb_apps=1` 与全部 `rw_minimac_*` 钩子 |
| `apply_kernel_v78.py` | 幂等 Python 补丁器：注册 `hakios_fairplay.c`、在 `bsd_init.c` 调用 `hakios_fairplay_init()`、修复 `vm_apple_protect.c` `KERN_MEMORY_ERROR -> SIGBUS`、补齐 `miniamfi_copy_teamid` + `kern_proc.c` `CS_OPS_TEAMID`/`CS_OPS_STATUS`、在 `vfs_lookup.c`/`vfs_syscalls.c`/`vm_unix.c`/`kern_sysctl.c`/`bsd/dev/arm64/sysctl.c` 注入仅限 `APP_STORE` 类别的隔离与原厂信息对齐；并同步更新 `xnu/files/bsd/kern/` 防止 `build-macos.sh` 覆盖合并后的 `kern_minimac.c` |

### 2. 用户态层：`overlays/v78-zero-vm/userland/`

| 文件 | 架构 | 作用 |
| :--- | :---: | :--- |
| `redwood_anisetted.mm` + `redwood_anisette_util.h` + `redwood_fp_enroll.{h,cpp}` + `redwood_fp_enroll_assets.h` | `arm64e` | 阶段 A：端侧纯软件 Anisette（`127.0.0.1:6969`）+ 纯 C++20 零虚拟机 FairPlay 机器授权与 `SC Info.sidb` 凭证解包（`POST /v1/fairplay/auto_enroll`，内置 5 台授权上限保护）+ 开机自动 `redwood_fpdec --scan-installed`；通过 `-DRW_FPDEC_BIN_DEFAULT='"/annibale/bin/redwood_fpdec"'` 指向 `warsaw-port` 路径 |
| `redwood_fpdec.{h,c}` | `arm64e` | 纯 C `/dev/hakios_fp` 按页透明解密注册客户端（零改盘、保留原版 `cryptid=1` 与苹果官方 CMS 签名；无驱动时自动回退离线解密） |
| `redwood_nacd.mm` + `rw_apns_crypto.h` | 纯 `arm64` | 阶段 B + C：零虚拟机端侧 NAC 守护进程（`127.0.0.1:19836`，自动以 `0644 root:wheel` 托管 `nac_signer.conf`，180 s 空闲释放 Unicorn 内存）+ 零虚拟机独立 APNs 证书自动签发与 30 天续签（`albert.apple.com` + RFC 7292 `PBE-SHA1-3DES` PKCS#12 + `SecPKCS12Import` 自检 + 自动重启 `apsd`） |
| `inject_store26.m` | `arm64e` | App Store Variant B 改写 + `w58l` `Code=505` 冷自举恢复 + GSA 4-tuple 与 `*.icloud.com`/`cloudd` 全链路身份对齐 + 设置页退登兼容 + `apsd` 内存加载 `apns_identity.p12`（零 PrivateFrameworks 静态链接） |
| `inject_fp26.c` | `arm64e` | `installd` `finalizeInstallationWithError:`（80% 进度动画同步触发内核注册）+ FileProvider/DocumentManager 兼容 |
| `warsaw_v78_ctl.c` | `arm64e` | 适配 `warsaw-port` 的独立纯 C 控制 CLI（无 NX789J 相机/指纹硬件依赖） |
| `com.redwood.anisetted.plist` / `com.redwood.nacd.plist` | plist | 指向 `/annibale/bin/...`，共享 `/private/var/hakios_sapd/anisette_url.txt` `PathState` 开关；`anisetted` `48/32 MiB`，`nacd` `192/128 MiB` Jetsam 上限 |
| `build_v78_deps_macos.sh` | macOS CI | 在 `macos-15` 上可复现编译 `MbedTLS v3.6.2`、`apple-auth v0.1.3`（`arm64e`）、`Unicorn 2.1.1`（纯 `arm64` 严格 W^X）与 `WindySha/iOSStore` NAC 子集 |
| `build_v78_userland.sh` | macOS CI | 编译签名上述 6 个二进制/dylib，安装至 `root/{bin,lib,LaunchDaemons}/`，更新 `root/etc/inject.conf`（移除旧版 `libannibale-store.dylib`/`libannibale-fairplay.dylib` 占位条目）并重生成 `root/xpc/launchd.plist` |

## 二、与 `NX789J` 的关键差异处理

1. **目录前缀**：`warsaw-port` 的用户态 RAM 盘挂载于 `/annibale`（而非 `/redwood`），所有 `install_name`、plist 启动路径、`RW_FPDEC_BIN_DEFAULT` 和 `inject.conf` 均已适配为 `/annibale/...`；`/private/var/hakios_sapd/`、`/private/var/hakios/fairplay/` 与 `/dev/hakios_fp` 保持完全一致。
2. **非 PAC 内核（`BCM2837`）**：`warsaw-port` 的 `xnu-12377` 以 `MACHINE=BCM2837`（无 `HAS_APPLE_PAC`）构建，已经同时支持 `arm64e`（明文指针）和纯 `arm64` 可执行文件，因此**无需**移植 `NX789J` 的 `HAS_STD_PAC` `locore.s` 补丁。
3. **`inject.conf` 缓冲区上限**：`hackios-xnu-kernel` `kern.exec_inject` 上限为 `4096 B`（`init.c` 将换行符转为 `;`），`build_v78_userland.sh` 内置断言校验总长度严格 `< 4096 B`。
4. **独立 CLI**：`warsaw_v78_ctl.c` 移除了 `redwood_bio_ctl.c` 对 `/dev/redwood-fp` 和前置相机的依赖，仅保留 `status`、`anisette`、`test-anisette`、`store-compat`、`apns-token`。

## 三、CI 构建与开关

两个 GitHub Actions 工作流均已默认开启 `enable_v78_zero_vm: true`：
- `.github/workflows/build-warsaw-macos.yml`：构建 XNU 12377 内核前自动运行 `overlays/v78-zero-vm/kernel/apply_kernel_v78.py`
- `.github/workflows/build-warsaw-userland.yml`：在 `root/` 基线构建完成后自动缓存并编译 `v78-deps`（`apple-auth` + `mbedtls` + `unicorn` + `iOSStore`），随后运行 `build_v78_userland.sh` 注入并重建 `xpc/launchd.plist`

## 四、真机启用与验收命令（进入 iOS 26 后）

```sh
# 1. 检查内核设备 /dev/hakios_fp、二进制与动态库就绪状态
/annibale/bin/warsaw_v78_ctl status

# 2. 开启端侧 Anisette (:6969) 与零虚拟机 NAC/APNs (:19836)
/annibale/bin/warsaw_v78_ctl anisette local
/annibale/bin/warsaw_v78_ctl test-anisette

# 3. 设置中直接登录个人 Apple ID，打开 App Store 下载任意免费应用
#    首次无凭证会自动调用 /v1/fairplay/auto_enroll 生成 0600 .cred 并注册到 /dev/hakios_fp
sysctl hw.nx789j_fp_stats
/annibale/bin/redwood_fpdec --kernel-status

# 4. 查看零虚拟机 APNs 签发状态（开机约 8–15 s 自动签发 1 年期证书并重启 apsd）
/annibale/bin/redwood_nacd --apns-status

# 5. （可选）按需开启高规格设备能力上报（解决大型游戏“此 App 与此设备不兼容”）
/annibale/bin/warsaw_v78_ctl store-compat on
```

## 五、首次 macOS 15 CI 跑通前待核对项

1. **`apple-auth v0.1.3`（`98c862f`）源码目录结构**：`build_v78_deps_macos.sh` 已支持按 `src/*.cpp` 或 `CMakeLists.txt` 两种模式编译，首次 CI 时留意 `v78-deps-build.log` 确认 `<apple_auth/core.hpp>` 与 `<apple_auth/store_core.hpp>` 均编译链接通过。
2. **XNU `12377.121.6` 补丁锚点**：首次 CI 时查看 `out/v78-kernel-overlay.log`，确认 `apply_kernel_v78.py` 对 `vfs_lookup.c`、`vfs_syscalls.c`、`kern_proc.c`、`vm_apple_protect.c`、`kern_sysctl.c` 全部输出 `[ok]`。
3. **iCloud / APNs 系统 LaunchDaemons**：打包 `root/LaunchDaemons/` 时确保包含 `com.apple.apsd`、`com.apple.akd`、`com.apple.accountsd`、`com.apple.cloudd`、`com.apple.bird`、`com.apple.cloudphotod`、`com.apple.SecureBackupDaemon`、`com.apple.ckdiscretionaryd`（若使用 `REST=1` 则默认已全部纳入）。
4. **隐私与合规**：严禁将 `apns_identity.p12`、`adi.pb`、`.cred`、Apple ID 凭证或日志中的敏感 Token 提交至仓库；本仓库与构建产物均不含任何 Apple 私有二进制。
