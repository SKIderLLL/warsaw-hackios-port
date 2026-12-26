#!/usr/bin/env python3
"""Download iOS 26.6.2 (23G90) IPSW disk images via Windows proxy 127.0.0.1:7890
and decrypt os.dmg.aea / systemos.dmg.aea in WSL2 using liblzfse1 + aea.py.
Supports resume for unencrypted/stored members.
"""
import os
import subprocess
import sys
import time
import urllib.request

URL = "https://updates.cdn-apple.com/2026SummerFCS/c2f9fa07-0acc-4038-99f4-d7a4b1ac9c06/iPhone18,3_26.6.2_23G90_Restore.ipsw"
SIZE = 11481186987
PROXY = "http://127.0.0.1:7890"
TOOLS = r"g:\IOS\hackios-redmi-k90-annibale-0.3.4\tools\ipsw"
OUT_DIR = r"g:\IOS\warsaw-port\ipsw"
os.makedirs(OUT_DIR, exist_ok=True)

env = os.environ.copy()
env["HTTP_PROXY"] = PROXY
env["HTTPS_PROXY"] = PROXY
env["http_proxy"] = PROXY
env["https_proxy"] = PROXY

# Ensure proxy works for Apple CDN
print(f"Testing proxy {PROXY} ...", flush=True)
opener = urllib.request.build_opener(urllib.request.ProxyHandler({"http": PROXY, "https": PROXY}))
req = urllib.request.Request(URL, headers={"Range": "bytes=0-15"})
with opener.open(req, timeout=20) as r:
    print(f"Proxy OK: HTTP {r.status}, got {len(r.read())} bytes", flush=True)

members = [
    ("094-96558-090.dmg.aea", "os.dmg.aea", "os.dmg"),
    ("094-95851-092.dmg.aea", "systemos.dmg.aea", "systemos.dmg"),
    ("094-96441-094.dmg", "appos.dmg", None),
]

for member, raw_name, dmg_name in members:
    raw_path = os.path.join(OUT_DIR, raw_name)
    dmg_path = os.path.join(OUT_DIR, dmg_name) if dmg_name else raw_path
    if dmg_name and os.path.exists(dmg_path) and os.path.getsize(dmg_path) > 1024 * 1024 * 100:
        print(f"SKIP {dmg_name} (already exists, {os.path.getsize(dmg_path)} bytes)", flush=True)
        continue
    print(f"\n=== FETCH {member} -> {raw_name} ===", flush=True)
    t0 = time.time()
    proc = subprocess.run(
        [sys.executable, os.path.join(TOOLS, "fetch.py"), member, raw_path, URL, str(SIZE)],
        env=env,
    )
    if proc.returncode != 0:
        raise SystemExit(f"fetch.py failed for {member} (rc={proc.returncode})")
    dt = time.time() - t0
    sz = os.path.getsize(raw_path)
    print(f"DONE {raw_name}: {sz} bytes in {dt:.1f}s ({sz / 1048576 / max(dt, 0.1):.1f} MB/s)", flush=True)

    if dmg_name:
        print(f"=== DECRYPT {raw_name} -> {dmg_name} ===", flush=True)
        # Fetch archive key on Windows (uses 127.0.0.1:7890)
        key_py = sys.executable
        check_crypto = subprocess.run([key_py, "-c", "import cryptography"], capture_output=True)
        if check_crypto.returncode != 0:
            venv_py = r"g:\IOS\warsaw-port\.venv-uefi\Scripts\python.exe"
            if os.path.exists(venv_py):
                key_py = venv_py
        key = subprocess.run(
            [key_py, os.path.join(TOOLS, "aea-key.py"), raw_path],
            env=env,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        print(f"Got archive key ({len(key)} chars)", flush=True)
        # Decrypt inside WSL2 using liblzfse1 + python3-cryptography
        wsl_src = f"/mnt/g/IOS/warsaw-port/ipsw/{raw_name}"
        wsl_dst = f"/mnt/g/IOS/warsaw-port/ipsw/{dmg_name}"
        wsl_tools = "/mnt/g/IOS/hackios-redmi-k90-annibale-0.3.4/tools/ipsw"
        py_cmd = (
            f"import base64, sys; from pathlib import Path; "
            f"sys.path.insert(0, '{wsl_tools}'); import aea; "
            f"n = aea.decrypt(Path('{wsl_src}'), Path('{wsl_dst}'), base64.b64decode('{key}')); "
            f"print(f'DECRYPTED {dmg_name}: {{n}} bytes')"
        )
        t1 = time.time()
        subprocess.run(
            ["wsl", "-d", "Ubuntu-24.04", "-u", "root", "--", "python3", "-c", py_cmd],
            check=True,
        )
        print(f"Decrypted {dmg_name} in {time.time() - t1:.1f}s", flush=True)
        # Remove .aea after verified decrypt to save ~10 GB
        if os.path.exists(dmg_path) and os.path.getsize(dmg_path) > 1024 * 1024 * 100:
            os.remove(raw_path)
            print(f"Removed {raw_name} to save disk space", flush=True)

print("\n=== ALL IPSW IMAGES READY ===", flush=True)
for f in sorted(os.listdir(OUT_DIR)):
    p = os.path.join(OUT_DIR, f)
    print(f"  {f}: {os.path.getsize(p)} bytes", flush=True)
