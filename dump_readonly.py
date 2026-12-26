import hashlib
import os
import subprocess
import sys

SERIAL = "75240cf7"
BACKUP_DIR = r"g:\IOS\warsaw-port\backup"
DTB_DIR = r"g:\IOS\warsaw-port\dtb"
os.makedirs(BACKUP_DIR, exist_ok=True)
os.makedirs(DTB_DIR, exist_ok=True)


def stream_remote(remote_cmd: str, out_path: str) -> None:
    tmp_path = out_path + ".part"
    h = hashlib.sha256()
    total = 0
    proc = subprocess.Popen(
        ["adb", "-s", SERIAL, "exec-out", "su", "-c", remote_cmd],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        with open(tmp_path, "wb") as f:
            while True:
                chunk = proc.stdout.read(1024 * 1024)
                if not chunk:
                    break
                f.write(chunk)
                h.update(chunk)
                total += len(chunk)
        stderr = proc.stderr.read().decode("utf-8", errors="replace").strip()
        rc = proc.wait()
        if rc != 0 or total == 0:
            raise RuntimeError(f"failed rc={rc} bytes={total} stderr={stderr}")
        os.replace(tmp_path, out_path)
        print(f"OK {os.path.basename(out_path)}: {total} bytes  sha256={h.hexdigest()}")
    except Exception:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise


def main() -> None:
    # Check magic of boot_b, vendor_boot_b, dtbo_b, and fdt
    targets = [
        ("dd if=/dev/block/by-name/boot_b bs=1048576 2>/dev/null", os.path.join(BACKUP_DIR, "boot_b.img"), b"ANDROID!"),
        ("dd if=/dev/block/by-name/vendor_boot_b bs=1048576 2>/dev/null", os.path.join(BACKUP_DIR, "vendor_boot_b.img"), b"VNDRBOOT"),
        ("dd if=/dev/block/by-name/dtbo_b bs=1048576 2>/dev/null", os.path.join(BACKUP_DIR, "dtbo_b.img"), b"\xd7\xb7\xab\x1e"),
        ("cat /sys/firmware/fdt", os.path.join(DTB_DIR, "warsaw-live.dtb"), b"\xd0\x0d\xfe\xed"),
    ]
    # Also check slot A boot header without dumping full 96MB yet
    chk = subprocess.run(
        ["adb", "-s", SERIAL, "shell", "su -c 'dd if=/dev/block/by-name/boot_a bs=4 count=2 2>/dev/null | od -An -tx1'"],
        capture_output=True, text=True
    )
    print("boot_a magic:", chk.stdout.strip())

    for cmd, path, magic in targets:
        stream_remote(cmd, path)
        with open(path, "rb") as f:
            head = f.read(len(magic))
        if head != magic:
            print(f"WARN {os.path.basename(path)} magic mismatch: got {head!r}, expected {magic!r}")
        else:
            print(f"  magic OK: {magic!r}")


if __name__ == "__main__":
    main()
