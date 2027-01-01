#!/usr/bin/env python3
"""Prepare the 23G90 bluetoothd binary used by warsaw-port's root image.

Mirrors hackios-redmi-k90-annibale/tools/k90auto/package_bluetooth.py:
At boot with defaultPoweredState=off, stock 23G90 bluetoothd still calls its
power-on and power-off methods back to back, which leaves Settings observing a
transient Powered=1 and can stall the Bluetooth page across relaunches. NOP
those two startup calls and rehash the original code signature pages in place
so all Apple entitlements remain intact.
"""

import argparse
import hashlib
import importlib.util
from pathlib import Path
import sys

SOURCE_SHA256 = "a2a6065394e66cb91d637d6a480e1e07d8d3ed92f558ebbc4279bf8556517941"
NOP_ARM64 = bytes.fromhex("1f2003d5")
PATCHES = (
    (0x581208, bytes.fromhex("92000094")),
    (0x581210, bytes.fromhex("82010094")),
)


def load_signature_tools(mkcommcenter_path: Path):
    spec = importlib.util.spec_from_file_location("mkcommcenter", mkcommcenter_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load mkcommcenter module from {mkcommcenter_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def patch_bluetoothd_bytes(data: bytes, mkcommcenter_path: Path) -> tuple[bytes, dict]:
    """Return patched bluetoothd bytes and its refreshed signature record."""
    digest = hashlib.sha256(data).hexdigest()
    if digest != SOURCE_SHA256:
        raise ValueError(
            f"unsupported bluetoothd SHA-256 {digest}; "
            f"the startup patch targets 23G90 {SOURCE_SHA256}"
        )
    patched = bytearray(data)
    for offset, expected in PATCHES:
        actual = bytes(data[offset:offset + len(expected)])
        if actual != expected:
            raise ValueError(
                f"bluetoothd patch at {offset:#x} expected {expected.hex()}, "
                f"found {actual.hex()}"
            )
        patched[offset:offset + len(expected)] = NOP_ARM64

    macho = load_signature_tools(mkcommcenter_path)
    layout = macho.parse_macho(data)
    macho.rehash_codesig(patched, layout, [{"patch_offset": offset} for offset, _ in PATCHES])
    sig = macho.parse_code_signature(bytes(patched), layout)
    return bytes(patched), sig


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Stock 23G90 usr/sbin/bluetoothd")
    parser.add_argument("dest", type=Path, help="Output path (root/bin/bluetoothd)")
    parser.add_argument("--mkcommcenter", type=Path, required=True, help="Path to userland/mkcommcenter.py")
    args = parser.parse_args(argv[1:])

    if not args.source.is_file():
        raise SystemExit(f"patch_bluetoothd.py: source not found: {args.source}")
    if not args.mkcommcenter.is_file():
        raise SystemExit(f"patch_bluetoothd.py: mkcommcenter.py not found: {args.mkcommcenter}")

    patched, sig = patch_bluetoothd_bytes(args.source.read_bytes(), args.mkcommcenter)
    args.dest.parent.mkdir(parents=True, exist_ok=True)
    args.dest.write_bytes(patched)
    args.dest.chmod(0o755)
    print(
        f"patch_bluetoothd.py: wrote {args.dest} ({len(patched)} B, "
        f"id={sig.get('identifier', '?')}, cdhash={sig.get('cdhash', '?')})"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
