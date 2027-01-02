#!/usr/bin/env python3
"""Apply the v78 zero-VM Apple ID / App Store / iCloud / standalone APNs
kernel overlay to an already-prepared xnu-12377.121.6 source tree (after
xnu26/apply.sh and before xnu26/build-macos.sh).

Idempotent: safe to re-run on the same XNU tree.
Credit: GIT-LINCC/nx789j-hakios-ios26 (v78 milestone).
"""

from __future__ import annotations

import pathlib
import shutil
import sys


OVERLAY_DIR = pathlib.Path(__file__).resolve().parent
ADDED_DIR = OVERLAY_DIR / "added"


def replace_once(path: pathlib.Path, old: str, new: str, marker: str, label: str) -> None:
    text = path.read_text(encoding="utf-8")
    if marker in text:
        print(f"  [skip] {label} (already applied)")
        return
    if old not in text:
        raise RuntimeError(f"anchor not found for {label} in {path}")
    count = text.count(old)
    if count != 1:
        raise RuntimeError(f"expected 1 match for {label} in {path}, got {count}")
    path.write_text(text.replace(old, new, 1), encoding="utf-8")
    print(f"  [ok]   {label}")


def copy_added(xnu_src: pathlib.Path, kernel_repo: pathlib.Path | None) -> None:
    for src in sorted(ADDED_DIR.rglob("*")):
        if not src.is_file():
            continue
        rel = src.relative_to(ADDED_DIR)
        dst = xnu_src / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        print(f"  [copy] {rel.as_posix()}")
        # Keep xnu/files/ in sync so build-macos.sh does not overwrite our merged kern_minimac.c.
        if kernel_repo is not None and rel.as_posix().startswith("bsd/kern/"):
            kdst = kernel_repo / "xnu" / "files" / rel
            kdst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, kdst)
            print(f"  [sync] xnu/files/{rel.as_posix()}")


def patch_bsd_conf_files(xnu_src: pathlib.Path) -> None:
    replace_once(
        xnu_src / "bsd/conf/files",
        "bsd/dev/annibale/annibale_fp.c\t\tstandard\n",
        "bsd/dev/annibale/annibale_fp.c\t\tstandard\n"
        "bsd/dev/hakios_fairplay.c\t\tstandard\n",
        "bsd/dev/hakios_fairplay.c",
        "bsd/conf/files: register hakios_fairplay.c",
    )


def patch_bsd_init(xnu_src: pathlib.Path) -> None:
    replace_once(
        xnu_src / "bsd/kern/bsd_init.c",
        "\t\tannibale_fp_init();              /* /dev/annibale-fp (boot-arg mesa=1) */\n",
        "\t\tannibale_fp_init();              /* /dev/annibale-fp (boot-arg mesa=1) */\n"
        "\t\t{\n"
        "\t\t\textern void hakios_fairplay_init(void);\n"
        "\t\t\thakios_fairplay_init();  /* v78: /dev/hakios_fp apple_protect_pager */\n"
        "\t\t}\n",
        "hakios_fairplay_init()",
        "bsd/kern/bsd_init.c: init /dev/hakios_fp",
    )


def patch_vm_apple_protect(xnu_src: pathlib.Path) -> None:
    replace_once(
        xnu_src / "osfmk/vm/vm_apple_protect.c",
        "\t\t\tretval = KERN_ABORTED;\n",
        "\t\t\tretval = (ret == KERN_MEMORY_ERROR) ? KERN_MEMORY_ERROR : KERN_ABORTED;\n",
        "retval = (ret == KERN_MEMORY_ERROR) ? KERN_MEMORY_ERROR : KERN_ABORTED;",
        "osfmk/vm/vm_apple_protect.c: fatal KERN_MEMORY_ERROR -> SIGBUS",
    )


def patch_miniamfi_entitlements(xnu_src: pathlib.Path, kernel_repo: pathlib.Path | None = None) -> None:
    p = xnu_src / "libkern/amfi/miniamfi_entitlements.cpp"
    text = p.read_text(encoding="utf-8")
    changed = False
    if "#include <sys/errno.h>" not in text:
        inc_old = "#include <string.h>\n"
        if text.count(inc_old) != 1:
            raise RuntimeError("anchor not found for #include <sys/errno.h>")
        text = text.replace(inc_old, "#include <sys/errno.h>\n#include <string.h>\n", 1)
        changed = True
        print("  [ok]   libkern/amfi/miniamfi_entitlements.cpp: add #include <sys/errno.h>")

    if "miniamfi_copy_teamid" in text:
        print("  [skip] libkern/amfi/miniamfi_entitlements.cpp: miniamfi_copy_teamid (already applied)")
    else:
        decl_old = 'bool miniamfi_entitlement_present(struct proc *proc, const char *name);\n'
        decl_new = (
            'bool miniamfi_entitlement_present(struct proc *proc, const char *name);\n'
            'int miniamfi_copy_teamid(struct proc *proc, char *out_buf, size_t out_size);\n'
            'bool rw_minimac_extract_teamid(const char *team_ent, const char *app_id_ent,\n'
            '    char *out_buf, size_t out_size);\n'
        )
        if text.count(decl_old) != 1:
            raise RuntimeError("anchor not found for miniamfi_copy_teamid decl")
        text = text.replace(decl_old, decl_new, 1)

        impl = """
/*
 * Fallback TeamIdentifier resolution for third-party App Store binaries whose
 * CodeDirectory carries teamOffset == 0 (e.g. offline ldid fallback).
 */
int
miniamfi_copy_teamid(struct proc *proc, char *out_buf, size_t out_size)
{
\tif (proc == NULL || out_buf == NULL || out_size < 2) {
\t\treturn EINVAL;
\t}
\tout_buf[0] = '\\0';

\tOSDictionary *dict = copy_entitlements(proc);
\tif (dict == NULL) {
\t\treturn ENOENT;
\t}

\tconst char *team_str = NULL;
\tconst char *appid_str = NULL;
\tif (const OSString *s = OSDynamicCast(OSString, dict->getObject("com.apple.developer.team-identifier"))) {
\t\tteam_str = s->getCStringNoCopy();
\t}
\tif (const OSString *s = OSDynamicCast(OSString, dict->getObject("application-identifier"))) {
\t\tappid_str = s->getCStringNoCopy();
\t}

\tbool ok = rw_minimac_extract_teamid(team_str, appid_str, out_buf, out_size);
\tdict->release();
\treturn ok ? 0 : ENOENT;
}
"""
        text = text + impl
        changed = True
        print("  [ok]   libkern/amfi/miniamfi_entitlements.cpp: add miniamfi_copy_teamid")

    if changed:
        p.write_text(text, encoding="utf-8")

    # Keep xnu/files/ in sync so build-macos.sh does not overwrite miniamfi_entitlements.cpp.
    if kernel_repo is not None:
        mirror = kernel_repo / "xnu/files/libkern/amfi/miniamfi_entitlements.cpp"
        if mirror.parent.is_dir():
            shutil.copy2(p, mirror)
            print("  [sync] xnu/files/libkern/amfi/miniamfi_entitlements.cpp")


def patch_kern_proc(xnu_src: pathlib.Path) -> None:
    p = xnu_src / "bsd/kern/kern_proc.c"
    text = p.read_text(encoding="utf-8")
    new_marker = "retflags &= ~CS_DEBUGGED;"
    old_block = (
        "\t\t{\n"
        "\t\t\textern bool rw_minimac_is_app_store_hidden(proc_t p);\n"
        "\t\t\tif (pt == current_proc() && rw_minimac_is_app_store_hidden(pt)) {\n"
        "\t\t\t\tretflags |= (CS_HARD | CS_KILL | CS_RESTRICT | CS_ENFORCEMENT | CS_REQUIRE_LV | CS_ENTITLEMENTS_VALIDATED);\n"
        "\t\t\t}\n"
        "\t\t}\n"
        "\t\tif (uaddr != USER_ADDR_NULL) {\n"
        "\t\t\terror = copyout(&retflags, uaddr, sizeof(uint32_t));\n"
        "\t\t}\n"
    )
    new_block = (
        "\t\t{\n"
        "\t\t\textern bool rw_minimac_is_app_store_hidden(proc_t p);\n"
        "\t\t\textern bool rw_minimac_jb_diag_active(void);\n"
        "\t\t\tif (pt == current_proc() && rw_minimac_is_app_store_hidden(pt)) {\n"
        "\t\t\t\tretflags |= (CS_VALID | CS_HARD | CS_KILL | CS_RESTRICT | CS_ENFORCEMENT | CS_REQUIRE_LV | CS_ENTITLEMENTS_VALIDATED);\n"
        "\t\t\t\tretflags &= ~CS_DEBUGGED;\n"
        "\t\t\t}\n"
        "\t\t\tif (rw_minimac_jb_diag_active()) {\n"
        "\t\t\t\textern void rw_minimac_jb_diag_csops(proc_t p, uint32_t ops, uint32_t flags);\n"
        "\t\t\t\trw_minimac_jb_diag_csops(current_proc(), ops, retflags);\n"
        "\t\t\t}\n"
        "\t\t}\n"
        "\t\tif (uaddr != USER_ADDR_NULL) {\n"
        "\t\t\terror = copyout(&retflags, uaddr, sizeof(uint32_t));\n"
        "\t\t}\n"
    )
    if new_marker in text:
        print("  [skip] bsd/kern/kern_proc.c: CS_OPS_STATUS stock parity (already applied)")
    elif old_block in text:
        replace_once(
            p,
            old_block,
            new_block,
            new_marker,
            "bsd/kern/kern_proc.c: CS_OPS_STATUS stock parity (upgrade)",
        )
    else:
        replace_once(
            p,
            "\t\tif (uaddr != USER_ADDR_NULL) {\n"
            "\t\t\terror = copyout(&retflags, uaddr, sizeof(uint32_t));\n"
            "\t\t}\n",
            new_block,
            new_marker,
            "bsd/kern/kern_proc.c: CS_OPS_STATUS stock parity",
        )
    replace_once(
        p,
        "\t\tidentity = ops == CS_OPS_TEAMID ? csproc_get_teamid(pt) : cs_identity_get(pt);\n"
        "\t\tproc_unlock(pt);\n"
        "\n"
        "\t\tif (identity == NULL) {\n",
        "\t\tuint32_t rw_csflags = proc_getcsflags(pt);\n"
        "\t\tidentity = ops == CS_OPS_TEAMID ? csproc_get_teamid(pt) : cs_identity_get(pt);\n"
        "\t\tproc_unlock(pt);\n"
        "\n"
        "\t\tchar rw_synth_teamid[CS_MAX_TEAMID_LEN];\n"
        "\t\tif (ops == CS_OPS_TEAMID && identity == NULL && (rw_csflags & CS_PLATFORM_BINARY) == 0) {\n"
        "\t\t\textern int miniamfi_copy_teamid(struct proc *proc, char *out_buf, size_t out_size);\n"
        "\t\t\tif (miniamfi_copy_teamid(pt, rw_synth_teamid, sizeof(rw_synth_teamid)) == 0 &&\n"
        "\t\t\t    rw_synth_teamid[0] != '\\0') {\n"
        "\t\t\t\tidentity = rw_synth_teamid;\n"
        "\t\t\t}\n"
        "\t\t}\n"
        "\t\tif (identity == NULL) {\n",
        "miniamfi_copy_teamid",
        "bsd/kern/kern_proc.c: CS_OPS_TEAMID entitlement fallback",
    )


def patch_vfs_lookup(xnu_src: pathlib.Path) -> None:
    p = xnu_src / "bsd/vfs/vfs_lookup.c"
    text = p.read_text(encoding="utf-8")
    changed = False

    hide_marker = "rw_minimac_should_hide_jb_path"
    diag_k1_marker = "rw_minimac_jb_diag_namei(vfs_context_proc(cnp->cn_context), cnp->cn_pnbuf, 1);"
    insert = (
        "\t/* v78: hide jailbreak/bootstrap paths from App Store third-party apps */\n"
        "\tif (ndp->ni_pathlen >= 3 && cnp->cn_pnbuf[0] == '/') {\n"
        "\t\tchar _jb_c1 = cnp->cn_pnbuf[1];\n"
        "\t\tbool _jb_cand = (_jb_c1 == 'v' || _jb_c1 == 'p' || _jb_c1 == 'j' || _jb_c1 == 'A' ||\n"
        "\t\t    _jb_c1 == 'L' || _jb_c1 == 'b' || _jb_c1 == 's' || _jb_c1 == 'e' || _jb_c1 == 'r' ||\n"
        "\t\t    _jb_c1 == 'a' || _jb_c1 == '.' || _jb_c1 == '/' ||\n"
        "\t\t    (_jb_c1 == 'S' && ndp->ni_pathlen >= 42 && cnp->cn_pnbuf[16] == 'L'));\n"
        "\t\tif (_jb_cand) {\n"
        "\t\t\textern bool rw_minimac_should_hide_jb_path(proc_t p, const char *path);\n"
        "\t\t\tif (rw_minimac_should_hide_jb_path(vfs_context_proc(cnp->cn_context), cnp->cn_pnbuf)) {\n"
        "\t\t\t\textern bool rw_minimac_jb_diag_active(void);\n"
        "\t\t\t\tif (rw_minimac_jb_diag_active()) {\n"
        "\t\t\t\t\textern void rw_minimac_jb_diag_namei(proc_t p, const char *path, int kind);\n"
        "\t\t\t\t\trw_minimac_jb_diag_namei(vfs_context_proc(cnp->cn_context), cnp->cn_pnbuf, 1);\n"
        "\t\t\t\t}\n"
        "\t\t\t\terror = ENOENT;\n"
        "\t\t\t\tgoto error_out;\n"
        "\t\t\t}\n"
        "\t\t}\n"
        "\t}\n\n"
    )
    if hide_marker in text:
        print("  [skip] bsd/vfs/vfs_lookup.c: hide jb paths (already applied)")
        if diag_k1_marker in text:
            print("  [skip] bsd/vfs/vfs_lookup.c: jb_diag namei kind=1 (already applied)")
        else:
            old_enoent = (
                "\t\t\tif (rw_minimac_should_hide_jb_path(vfs_context_proc(cnp->cn_context), cnp->cn_pnbuf)) {\n"
                "\t\t\t\terror = ENOENT;\n"
                "\t\t\t\tgoto error_out;\n"
                "\t\t\t}\n"
            )
            new_enoent = (
                "\t\t\tif (rw_minimac_should_hide_jb_path(vfs_context_proc(cnp->cn_context), cnp->cn_pnbuf)) {\n"
                "\t\t\t\textern bool rw_minimac_jb_diag_active(void);\n"
                "\t\t\t\tif (rw_minimac_jb_diag_active()) {\n"
                "\t\t\t\t\textern void rw_minimac_jb_diag_namei(proc_t p, const char *path, int kind);\n"
                "\t\t\t\t\trw_minimac_jb_diag_namei(vfs_context_proc(cnp->cn_context), cnp->cn_pnbuf, 1);\n"
                "\t\t\t\t}\n"
                "\t\t\t\terror = ENOENT;\n"
                "\t\t\t\tgoto error_out;\n"
                "\t\t\t}\n"
            )
            if text.count(old_enoent) == 1:
                text = text.replace(old_enoent, new_enoent, 1)
                changed = True
                print("  [ok]   bsd/vfs/vfs_lookup.c: jb_diag namei kind=1 (upgrade)")
            else:
                print(
                    "  [warn] bsd/vfs/vfs_lookup.c: jb_diag namei kind=1 upgrade anchor not matched "
                    f"(count={text.count(old_enoent)}), skipping"
                )
    else:
        anchor_exact = "\tndp->ni_pathlen = (u_int)bytes_copied;\n\tbytes_copied = 0;\n"
        if text.count(anchor_exact) == 1:
            text = text.replace(anchor_exact, anchor_exact + "\n" + insert, 1)
            changed = True
            print("  [ok]   bsd/vfs/vfs_lookup.c: hide jb & /annibale management paths + jb_diag kind=1 (namei exact anchor)")
        elif text.count("\tif (ndp->ni_pathlen >= MAXPATHLEN) {") == 1:
            text = text.replace(
                "\tif (ndp->ni_pathlen >= MAXPATHLEN) {",
                insert + "\tif (ndp->ni_pathlen >= MAXPATHLEN) {",
                1,
            )
            changed = True
            print("  [ok]   bsd/vfs/vfs_lookup.c: hide jb & /annibale management paths + jb_diag kind=1")
        else:
            raise RuntimeError("anchor not found in bsd/vfs/vfs_lookup.c")

    # Optional jb_diag hook kind=2 (found path, right after volfs_vp = NULLVP; before return 0;)
    diag_k2_marker = "rw_minimac_jb_diag_namei(vfs_context_proc(cnp->cn_context), cnp->cn_pnbuf, 2);"
    if diag_k2_marker in text:
        print("  [skip] bsd/vfs/vfs_lookup.c: jb_diag namei kind=2 (already applied)")
    else:
        old_k2 = (
            "\t\t\t\tvolfs_vp = NULLVP;\n"
            "\t\t\t}\n"
            "\n"
            "\t\t\treturn 0;\n"
            "\t\t}\n"
        )
        new_k2 = (
            "\t\t\t\tvolfs_vp = NULLVP;\n"
            "\t\t\t}\n"
            "\n"
            "\t\t\tif (cnp->cn_pnbuf != NULL && cnp->cn_pnbuf[0] == '/') {\n"
            "\t\t\t\textern bool rw_minimac_jb_diag_active(void);\n"
            "\t\t\t\tif (rw_minimac_jb_diag_active()) {\n"
            "\t\t\t\t\textern void rw_minimac_jb_diag_namei(proc_t p, const char *path, int kind);\n"
            "\t\t\t\t\trw_minimac_jb_diag_namei(vfs_context_proc(cnp->cn_context), cnp->cn_pnbuf, 2);\n"
            "\t\t\t\t}\n"
            "\t\t\t}\n"
            "\t\t\treturn 0;\n"
            "\t\t}\n"
        )
        if text.count(old_k2) == 1:
            text = text.replace(old_k2, new_k2, 1)
            changed = True
            print("  [ok]   bsd/vfs/vfs_lookup.c: jb_diag namei kind=2 (found path)")
        else:
            print(
                "  [warn] bsd/vfs/vfs_lookup.c: optional jb_diag namei kind=2 anchor not matched "
                f"(count={text.count(old_k2)}), skipping"
            )

    # Optional jb_diag hook kind=0 (error/miss exit, right before freeing cnp->cn_pnbuf)
    diag_k0_marker = "rw_minimac_jb_diag_namei(vfs_context_proc(cnp->cn_context), cnp->cn_pnbuf, 0);"
    if diag_k0_marker in text:
        print("  [skip] bsd/vfs/vfs_lookup.c: jb_diag namei kind=0 (already applied)")
    else:
        old_k0 = (
            "\t\tvolfs_vp = NULLVP;\n"
            "\t}\n"
            "\n"
            "\tif ((cnp->cn_flags & HASBUF)) {\n"
            "\t\tcnp->cn_flags &= ~HASBUF;\n"
            "\t\tnamei_free(cnp->cn_pnbuf, cnp->cn_pnlen);\n"
        )
        new_k0 = (
            "\t\tvolfs_vp = NULLVP;\n"
            "\t}\n"
            "\n"
            "\tif (cnp->cn_pnbuf != NULL && cnp->cn_pnbuf[0] == '/') {\n"
            "\t\textern bool rw_minimac_jb_diag_active(void);\n"
            "\t\tif (rw_minimac_jb_diag_active()) {\n"
            "\t\t\textern void rw_minimac_jb_diag_namei(proc_t p, const char *path, int kind);\n"
            "\t\t\trw_minimac_jb_diag_namei(vfs_context_proc(cnp->cn_context), cnp->cn_pnbuf, 0);\n"
            "\t\t}\n"
            "\t}\n"
            "\tif ((cnp->cn_flags & HASBUF)) {\n"
            "\t\tcnp->cn_flags &= ~HASBUF;\n"
            "\t\tnamei_free(cnp->cn_pnbuf, cnp->cn_pnlen);\n"
        )
        if text.count(old_k0) == 1:
            text = text.replace(old_k0, new_k0, 1)
            changed = True
            print("  [ok]   bsd/vfs/vfs_lookup.c: jb_diag namei kind=0 (error/miss exit)")
        else:
            print(
                "  [warn] bsd/vfs/vfs_lookup.c: optional jb_diag namei kind=0 anchor not matched "
                f"(count={text.count(old_k0)}), skipping"
            )

    if changed:
        p.write_text(text, encoding="utf-8")


def patch_vfs_syscalls(xnu_src: pathlib.Path) -> None:
    p = xnu_src / "bsd/vfs/vfs_syscalls.c"
    text = p.read_text(encoding="utf-8")
    changed = False
    if "rw_minimac_should_hide_mount" not in text:
        old1 = (
            "\tif (fstp->sfsp && fstp->count < fstp->maxcount) {\n"
            "#if CONFIG_MACF\n"
            "\t\terror = mac_mount_check_stat(ctx, mp);\n"
        )
        new1 = (
            "\t{\n"
            "\t\textern bool rw_minimac_should_hide_mount(proc_t p, const char *mnton, const char *mntfrom, const char *fstype);\n"
            "\t\tif (rw_minimac_should_hide_mount(vfs_context_proc(ctx),\n"
            "\t\t    mp->mnt_vfsstat.f_mntonname, mp->mnt_vfsstat.f_mntfromname, mp->mnt_vfsstat.f_fstypename)) {\n"
            "\t\t\treturn VFS_RETURNED;\n"
            "\t\t}\n"
            "\t}\n"
            + old1
        )
        if text.count(old1) != 1:
            raise RuntimeError("anchor 1 (getfsstat) not found in bsd/vfs/vfs_syscalls.c")
        text = text.replace(old1, new1, 1)

        old2 = (
            "\tif (fstp->sfsp && fstp->count < fstp->maxcount) {\n"
            "#if CONFIG_MACF\n"
            "\t\terror = mac_mount_check_stat(vfs_context_current(), mp);\n"
        )
        new2 = (
            "\t{\n"
            "\t\textern bool rw_minimac_should_hide_mount(proc_t p, const char *mnton, const char *mntfrom, const char *fstype);\n"
            "\t\tif (rw_minimac_should_hide_mount(vfs_context_proc(vfs_context_current()),\n"
            "\t\t    mp->mnt_vfsstat.f_mntonname, mp->mnt_vfsstat.f_mntfromname, mp->mnt_vfsstat.f_fstypename)) {\n"
            "\t\t\treturn VFS_RETURNED;\n"
            "\t\t}\n"
            "\t}\n"
            + old2
        )
        if text.count(old2) != 1:
            raise RuntimeError("anchor 2 (getfsstat64) not found in bsd/vfs/vfs_syscalls.c")
        text = text.replace(old2, new2, 1)
        changed = True
        print("  [ok]   bsd/vfs/vfs_syscalls.c: hide overlay mounts in getfsstat/getfsstat64")
    else:
        print("  [skip] bsd/vfs/vfs_syscalls.c: hide overlay mounts (already applied)")

    if "stock iOS APFS root/var volume identity" not in text:
        old_sfs = (
            "\tvfs_getfstypename(mp, sfs->f_fstypename, MFSTYPENAMELEN);\n"
            "\tstrlcpy(&sfs->f_mntonname[0], &vsfs->f_mntonname[0], MAXPATHLEN);\n"
            "\tstrlcpy(&sfs->f_mntfromname[0], &vsfs->f_mntfromname[0], MAXPATHLEN);\n"
        )
        new_sfs = old_sfs + (
            "\t/* v78: report stock iOS APFS root/var volume identity & flags to App Store apps */\n"
            "\t{\n"
            "\t\textern bool rw_minimac_is_app_store_hidden(proc_t p);\n"
            "\t\tif (rw_minimac_is_app_store_hidden(current_proc())) {\n"
            "\t\t\tif (strcmp(sfs->f_mntonname, \"/\") == 0) {\n"
            "\t\t\t\tstrlcpy(sfs->f_fstypename, \"apfs\", MFSTYPENAMELEN);\n"
            "\t\t\t\tstrlcpy(sfs->f_mntfromname, \"/dev/disk1s1s1\", MAXPATHLEN);\n"
            "\t\t\t} else if (strcmp(sfs->f_mntonname, \"/private/var\") == 0) {\n"
            "\t\t\t\tstrlcpy(sfs->f_fstypename, \"apfs\", MFSTYPENAMELEN);\n"
            "\t\t\t\tstrlcpy(sfs->f_mntfromname, \"/dev/disk1s2\", MAXPATHLEN);\n"
            "\t\t\t\tsfs->f_flags |= (MNT_NOSUID | MNT_NODEV);\n"
            "\t\t\t}\n"
            "\t\t}\n"
            "\t}\n"
        )
        if text.count(old_sfs) != 1:
            raise RuntimeError("anchor 3 (statfs64 identity) not found in bsd/vfs/vfs_syscalls.c")
        text = text.replace(old_sfs, new_sfs, 1)
        changed = True
        print("  [ok]   bsd/vfs/vfs_syscalls.c: App Store APFS identity parity")
    else:
        print("  [skip] bsd/vfs/vfs_syscalls.c: APFS identity parity (already applied)")

    if 'strlcpy(sfs.f_fstypename, "apfs", MFSNAMELEN);' not in text:
        old_sfs2 = (
            "\t\tsfs.f_ffree = (user64_long_t)sfsp->f_ffree;\n"
            "\t\tsfs.f_fsid = sfsp->f_fsid;\n"
            "\t\tsfs.f_owner = sfsp->f_owner;\n"
            "\t\tvfs_getfstypename(mp, sfs.f_fstypename, MFSNAMELEN);\n"
            "\t\tstrlcpy(&sfs.f_mntonname[0], &sfsp->f_mntonname[0], MNAMELEN);\n"
            "\t\tstrlcpy(&sfs.f_mntfromname[0], &sfsp->f_mntfromname[0], MNAMELEN);\n"
        )
        new_sfs2 = old_sfs2 + (
            "\t\t{\n"
            "\t\t\textern bool rw_minimac_is_app_store_hidden(proc_t p);\n"
            "\t\t\tif (rw_minimac_is_app_store_hidden(current_proc())) {\n"
            "\t\t\t\tif (strcmp(sfs.f_mntonname, \"/\") == 0) {\n"
            "\t\t\t\t\tstrlcpy(sfs.f_fstypename, \"apfs\", MFSNAMELEN);\n"
            "\t\t\t\t\tstrlcpy(sfs.f_mntfromname, \"/dev/disk1s1s1\", MNAMELEN);\n"
            "\t\t\t\t} else if (strcmp(sfs.f_mntonname, \"/private/var\") == 0) {\n"
            "\t\t\t\t\tstrlcpy(sfs.f_fstypename, \"apfs\", MFSNAMELEN);\n"
            "\t\t\t\t\tstrlcpy(sfs.f_mntfromname, \"/dev/disk1s2\", MNAMELEN);\n"
            "\t\t\t\t\tsfs.f_flags |= (MNT_NOSUID | MNT_NODEV);\n"
            "\t\t\t\t}\n"
            "\t\t\t}\n"
            "\t\t}\n"
        )
        if text.count(old_sfs2) != 1:
            raise RuntimeError("anchor 4 (statfs/MFSNAMELEN identity) not found in bsd/vfs/vfs_syscalls.c")
        text = text.replace(old_sfs2, new_sfs2, 1)
        changed = True
        print("  [ok]   bsd/vfs/vfs_syscalls.c: App Store APFS identity parity (MFSNAMELEN)")
    else:
        print("  [skip] bsd/vfs/vfs_syscalls.c: APFS identity parity MFSNAMELEN (already applied)")

    if changed:
        p.write_text(text, encoding="utf-8")


def patch_kern_mib(xnu_src: pathlib.Path) -> None:
    replace_once(
        xnu_src / "bsd/kern/kern_mib.c",
        "\t\t{\n"
        "\t\t\tcpufamily = cpuid_get_cpufamily();\n"
        "\t\t}\n",
        "\t\t{\n"
        "\t\t\tcpufamily = cpuid_get_cpufamily();\n"
        "\t\t}\n"
        "\t\t{\n"
        "\t\t\textern bool rw_minimac_is_app_store_hidden(proc_t p);\n"
        "\t\t\tif (cpufamily == 0 && rw_minimac_is_app_store_hidden(req->p)) {\n"
        "\t\t\t\tcpufamily = (int)CPUFAMILY_ARM_TILOS;\n"
        "\t\t\t}\n"
        "\t\t}\n",
        "CPUFAMILY_ARM_TILOS",
        "bsd/kern/kern_mib.c: hw.cpufamily fallback parity",
    )


def patch_sysctl_parity(xnu_src: pathlib.Path) -> None:
    replace_once(
        xnu_src / "bsd/vm/vm_unix.c",
        'SYSCTL_INT(_kern, OID_AUTO, secure_kernel, CTLFLAG_RD | CTLFLAG_LOCKED, &kern_secure_kernel, 0, "");\n',
        "static int\n"
        "sysctl_kern_secure_kernel SYSCTL_HANDLER_ARGS\n"
        "{\n"
        "\textern bool rw_minimac_is_app_store_hidden(proc_t p);\n"
        "\tint val = kern_secure_kernel;\n"
        "\tif (rw_minimac_is_app_store_hidden(req->p)) {\n"
        "\t\tval = 1;\n"
        "\t}\n"
        "\treturn sysctl_handle_int(oidp, &val, 0, req);\n"
        "}\n"
        "SYSCTL_PROC(_kern, OID_AUTO, secure_kernel,\n"
        "    CTLTYPE_INT | CTLFLAG_RD | CTLFLAG_LOCKED,\n"
        '    NULL, 0, sysctl_kern_secure_kernel, "I", "");\n',
        "sysctl_kern_secure_kernel",
        "bsd/vm/vm_unix.c: kern.secure_kernel parity",
    )

    p_sys = xnu_src / "bsd/kern/kern_sysctl.c"
    replace_once(
        p_sys,
        "SYSCTL_STRING(_kern, KERN_OSRELEASE, osrelease,\n"
        "    CTLFLAG_RD | CTLFLAG_KERN | CTLFLAG_LOCKED,\n"
        '    osrelease, 0, "");\n',
        "static int\n"
        "sysctl_kern_osrelease_parity SYSCTL_HANDLER_ARGS\n"
        "{\n"
        "\textern bool rw_minimac_is_app_store_hidden(proc_t p);\n"
        '\tconst char *s = rw_minimac_is_app_store_hidden(req->p) ? "25.6.0" : osrelease;\n'
        "\treturn sysctl_handle_string(oidp, (void *)(uintptr_t)s, 0, req);\n"
        "}\n"
        "SYSCTL_PROC(_kern, KERN_OSRELEASE, osrelease,\n"
        "    CTLTYPE_STRING | CTLFLAG_RD | CTLFLAG_KERN | CTLFLAG_LOCKED,\n"
        '    NULL, 0, sysctl_kern_osrelease_parity, "A", "");\n',
        "sysctl_kern_osrelease_parity",
        "bsd/kern/kern_sysctl.c: kern.osrelease parity",
    )
    replace_once(
        p_sys,
        "SYSCTL_STRING(_kern, KERN_VERSION, version,\n"
        "    CTLFLAG_RD | CTLFLAG_KERN | CTLFLAG_LOCKED,\n"
        '    version, 0, "");\n',
        "static int\n"
        "sysctl_kern_version_parity SYSCTL_HANDLER_ARGS\n"
        "{\n"
        "\textern bool rw_minimac_is_app_store_hidden(proc_t p);\n"
        "\tstatic const char stock_ver[] =\n"
        '\t    "Darwin Kernel Version 25.6.0: Thu Jun 11 20:00:00 PDT 2026; root:xnu-12377.121.6~1/RELEASE_ARM64_T8150";\n'
        "\tconst char *s = rw_minimac_is_app_store_hidden(req->p) ? stock_ver : version;\n"
        "\treturn sysctl_handle_string(oidp, (void *)(uintptr_t)s, 0, req);\n"
        "}\n"
        "SYSCTL_PROC(_kern, KERN_VERSION, version,\n"
        "    CTLTYPE_STRING | CTLFLAG_RD | CTLFLAG_KERN | CTLFLAG_LOCKED,\n"
        '    NULL, 0, sysctl_kern_version_parity, "A", "");\n',
        "sysctl_kern_version_parity",
        "bsd/kern/kern_sysctl.c: kern.version parity",
    )
    replace_once(
        p_sys,
        "SYSCTL_STRING(_kern, OID_AUTO, osbuildconfig,\n"
        "    CTLFLAG_RD | CTLFLAG_KERN | CTLFLAG_LOCKED | CTLFLAG_MASKED,\n"
        '    &osbuild_config[0], 0, "");\n',
        "static int\n"
        "sysctl_kern_osbuildconfig_parity SYSCTL_HANDLER_ARGS\n"
        "{\n"
        "\textern bool rw_minimac_is_app_store_hidden(proc_t p);\n"
        '\tconst char *s = rw_minimac_is_app_store_hidden(req->p) ? "release" : &osbuild_config[0];\n'
        "\treturn sysctl_handle_string(oidp, (void *)(uintptr_t)s, 0, req);\n"
        "}\n"
        "SYSCTL_PROC(_kern, OID_AUTO, osbuildconfig,\n"
        "    CTLTYPE_STRING | CTLFLAG_RD | CTLFLAG_KERN | CTLFLAG_LOCKED | CTLFLAG_MASKED,\n"
        '    NULL, 0, sysctl_kern_osbuildconfig_parity, "A", "");\n',
        "sysctl_kern_osbuildconfig_parity",
        "bsd/kern/kern_sysctl.c: kern.osbuildconfig parity",
    )
    replace_once(
        p_sys,
        "sysctl_osvariant_status(__unused struct sysctl_oid *oidp, void *arg1, int arg2, struct sysctl_req *req)\n"
        "{\n"
        "\tif (req->newptr != 0) {\n",
        "sysctl_osvariant_status(__unused struct sysctl_oid *oidp, void *arg1, int arg2, struct sysctl_req *req)\n"
        "{\n"
        "\textern bool rw_minimac_is_app_store_hidden(proc_t p);\n"
        "\tif (req->newptr == 0 && rw_minimac_is_app_store_hidden(req->p)) { /* osvariant_status_parity */\n"
        "\t\tuint64_t val = *(uint64_t *)arg1;\n"
        "\t\tval = (val & ~0xffULL) | 0xaaULL;\n"
        "\t\treturn sysctl_handle_quad(oidp, &val, 0, req);\n"
        "\t}\n"
        "\tif (req->newptr != 0) {\n",
        "osvariant_status_parity",
        "bsd/kern/kern_sysctl.c: kern.osvariant_status parity",
    )

    replace_once(
        xnu_src / "bsd/dev/arm64/sysctl.c",
        "\tif (brand_string != NULL) {\n"
        "\t\treturn SYSCTL_OUT(req, brand_string, brand_string_len);\n"
        "\t}\n",
        "\t{\n"
        "\t\textern bool rw_minimac_is_app_store_hidden(proc_t p);\n"
        "\t\tif (rw_minimac_is_app_store_hidden(req->p)) {\n"
        '\t\t\tstatic const char stock_brand[] = "Apple processor";\n'
        "\t\t\treturn SYSCTL_OUT(req, stock_brand, sizeof(stock_brand));\n"
        "\t\t}\n"
        "\t}\n"
        "\tif (brand_string != NULL) {\n"
        "\t\treturn SYSCTL_OUT(req, brand_string, brand_string_len);\n"
        "\t}\n",
        "stock_brand",
        "bsd/dev/arm64/sysctl.c: machdep.cpu.brand_string parity",
    )


def main() -> int:
    if len(sys.argv) < 2 or len(sys.argv) > 3:
        print(f"usage: {sys.argv[0]} <xnu-12377-src-dir> [hackios-xnu-kernel-dir]", file=sys.stderr)
        return 2
    xnu_src = pathlib.Path(sys.argv[1]).resolve()
    kernel_repo = pathlib.Path(sys.argv[2]).resolve() if len(sys.argv) == 3 else None
    if not (xnu_src / "bsd/conf/files").is_file():
        print(f"error: {xnu_src} does not look like an xnu-12377 source tree", file=sys.stderr)
        return 2

    print(f"=== Applying v78 zero-VM kernel overlay to {xnu_src} ===")
    copy_added(xnu_src, kernel_repo)
    patch_bsd_conf_files(xnu_src)
    patch_bsd_init(xnu_src)
    patch_vm_apple_protect(xnu_src)
    patch_miniamfi_entitlements(xnu_src, kernel_repo)
    patch_kern_proc(xnu_src)
    patch_vfs_lookup(xnu_src)
    patch_vfs_syscalls(xnu_src)
    patch_kern_mib(xnu_src)
    patch_sysctl_parity(xnu_src)
    print("=== v78 zero-VM kernel overlay applied cleanly ===")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
