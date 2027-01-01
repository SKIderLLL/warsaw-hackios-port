#!/usr/bin/env python3
"""Stage com.apple.BlueTool and com.apple.bluetoothd LaunchDaemons for warsaw-port.

Reuses userland/mkjobs.py to normalize stock 23G90 plists (including FeatureFlag
conditionals), then applies the exact upstream hackios-redmi-k90-annibale
overrides so launchd starts our bluetool XPC shim on demand and launches the
patched /annibale/bin/bluetoothd over the H4:POSIX transport.
"""

import argparse
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import tempfile

STARTUP_TRIGGERS = (
    "RunAtLoad",
    "KeepAlive",
    "StartInterval",
    "StartCalendarInterval",
    "WatchPaths",
    "QueueDirectories",
    "StartOnMount",
    "LaunchEvents",
)


def rewrite_bluetool(job: dict) -> dict:
    for key in STARTUP_TRIGGERS:
        job.pop(key, None)
    job["ProgramArguments"] = ["/annibale/bin/bluetool"]
    job.pop("Program", None)
    job["UserName"] = "root"
    job["StandardOutPath"] = "/dev/console"
    job["StandardErrorPath"] = "/dev/console"
    return job


def rewrite_bluetoothd(job: dict) -> dict:
    for key in STARTUP_TRIGGERS:
        job.pop(key, None)
    job["ProgramArguments"] = ["/annibale/bin/bluetoothd"]
    job.pop("Program", None)
    job["KeepAlive"] = False
    job["RunAtLoad"] = True
    job["StandardOutPath"] = "/dev/console"
    job["StandardErrorPath"] = "/dev/console"
    env = job.setdefault("EnvironmentVariables", {})
    env.setdefault("BT_HCI_TRANSPORT", "H4:POSIX")
    env.setdefault("BT_CHIP", "ACI BT")
    env.setdefault("OS_ACTIVITY_DT_MODE", "YES")
    return job


def rewrite_optional_on_demand(job: dict) -> dict:
    for key in STARTUP_TRIGGERS:
        job.pop(key, None)
    job["StandardOutPath"] = "/dev/console"
    job["StandardErrorPath"] = "/dev/console"
    return job


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("userland_dir", type=Path, help="Path to hackios-xnu-userland/userland")
    parser.add_argument("ios_rootfs", type=Path, help="Path to extracted iOS 26.6.2 (23G90) rootfs")
    args = parser.parse_args(argv[1:])

    userland_dir = args.userland_dir.resolve()
    ios_rootfs = args.ios_rootfs.resolve()
    daemons_src = ios_rootfs / "System/Library/LaunchDaemons"
    root_dir = userland_dir / "root"
    daemons_dst = root_dir / "LaunchDaemons"
    mkjobs = userland_dir / "mkjobs.py"
    mkcache = userland_dir / "mkcache.py"

    for required in (daemons_src, daemons_dst, mkjobs):
        if not required.exists():
            raise SystemExit(f"stage_bluetooth_plists.py: missing {required}")

    required_labels = ["com.apple.BlueTool", "com.apple.bluetoothd"]
    optional_labels = []
    if (daemons_src / "com.apple.bluetoothuserd.plist").is_file():
        optional_labels.append("com.apple.bluetoothuserd")

    for label in required_labels:
        if not (daemons_src / f"{label}.plist").is_file():
            raise SystemExit(f"stage_bluetooth_plists.py: missing stock plist {daemons_src / (label + '.plist')}")

    all_labels = required_labels + optional_labels
    with tempfile.TemporaryDirectory(prefix="bt-plists-") as tmp:
        tmp_dir = Path(tmp)
        env = dict(os.environ)
        allow = set(env.get("ALLOW", "").split())
        allow.update({"bluetooth", "BTServer"})
        env["ALLOW"] = " ".join(sorted(allow))
        subprocess.run(
            [sys.executable, str(mkjobs), str(ios_rootfs), str(tmp_dir), *all_labels],
            env=env,
            check=True,
        )

        for label in all_labels:
            src_plist = tmp_dir / f"{label}.plist"
            job = plistlib.loads(src_plist.read_bytes())
            if label == "com.apple.BlueTool":
                job = rewrite_bluetool(job)
            elif label == "com.apple.bluetoothd":
                job = rewrite_bluetoothd(job)
            else:
                if job.get("Disabled") is True or not job.get("MachServices"):
                    print(f"stage_bluetooth_plists.py: skipped optional {label} (disabled or no MachServices)")
                    continue
                job = rewrite_optional_on_demand(job)
            out_path = daemons_dst / f"{label}.plist"
            out_path.write_bytes(plistlib.dumps(job, fmt=plistlib.FMT_BINARY))
            print(f"stage_bluetooth_plists.py: staged {out_path}")

    apple_launchd = ios_rootfs / "System/Library/xpc/launchd.plist"
    out_launchd = root_dir / "xpc/launchd.plist"
    if apple_launchd.is_file() and mkcache.is_file():
        out_launchd.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([sys.executable, str(mkcache), str(apple_launchd), str(daemons_dst), str(out_launchd)], check=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
