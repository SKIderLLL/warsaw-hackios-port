# warsaw-hackios-port

HackiOS (XNU / iOS 26) porting workspace for **REDMI K90 Ultra** (`warsaw` / `M332BF`, Qualcomm `SM8750`), adapted from `annibale`.

## Status

- Pure in-memory temporary boot (`fastboot boot loader-shell-v2.img`) verified on device (`unlocked: yes`).
- USB enumerates `xnuloader` (`a1027c61fe38-warsaw`) and displays `HACKIOS K90 BOOT MENU` on the `1280×2772` panel (`p12x_42_02_0a_dsc_cmd`).
- Hardware notes and differences from `annibale` are documented in [`PORTING_NOTES.md`](PORTING_NOTES.md).

## Contents

- `PORTING_NOTES.md` — Device info, hardware verification vs `annibale`, and verified milestones.
- `BUILD_ENV.md` — Build environment setup and UEFI / `xnuloader` build steps (WSL2 Ubuntu 24.04).
- `PACKAGING.md` — Standalone `root.apfs` / `loader-shell` packaging instructions and firmware notes.
- `V78_ZERO_VM.md` — Additional porting / build notes.
- `download_ipsw.py`, `dump_readonly.py`, `fdt_panel_tool.py` — Helper scripts.
- `overlays/`, `patches/`, `macos-handoff/`, `.github/` — Porting overlays, patches, and CI workflows.

## Notes

- Device-specific firmware, backups, IPSWs, and large build artifacts are intentionally excluded from git.
- Read-only device dumping and `fastboot boot` testing do not modify device partitions.

## License

MIT — see [`LICENSE`](LICENSE).
