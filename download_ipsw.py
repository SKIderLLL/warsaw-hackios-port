#!/usr/bin/env python3
"""Download iOS 26.6.2 (23G90) IPSW disk images directly from Apple CDN
using parallel HTTP Range requests (fast & resilient), then decrypt
os.dmg.aea / systemos.dmg.aea inside WSL2 with liblzfse1 + aea.py.
Falls back to proxy 127.0.0.1:7890 only for aea-key.py if direct fails.
"""
import concurrent.futures
import os
import struct
import subprocess
import sys
import threading
import time
import urllib.request

URL = "https://updates.cdn-apple.com/2026SummerFCS/c2f9fa07-0acc-4038-99f4-d7a4b1ac9c06/iPhone18,3_26.6.2_23G90_Restore.ipsw"
SIZE = 11481186987
PROXY = "http://127.0.0.1:7890"
TOOLS = r"g:\IOS\hackios-redmi-k90-annibale-0.3.4\tools\ipsw"
OUT_DIR = r"g:\IOS\warsaw-port\ipsw"
THREADS = 6
CHUNK_SIZE = 8 * 1024 * 1024  # 8 MiB
os.makedirs(OUT_DIR, exist_ok=True)

direct_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
proxy_opener = urllib.request.build_opener(urllib.request.ProxyHandler({"http": PROXY, "https": PROXY}))


def http_range(start: int, end: int, timeout: int = 30, allow_proxy_fallback: bool = True) -> bytes:
    expected = end - start + 1
    last_err = None
    openers = [direct_opener, direct_opener] + ([proxy_opener] if allow_proxy_fallback else [])
    for op in openers:
        try:
            req = urllib.request.Request(URL, headers={"Range": f"bytes={start}-{end}"})
            with op.open(req, timeout=timeout) as r:
                data = r.read()
            if len(data) != expected:
                raise IOError(f"short read {len(data)} != {expected}")
            return data
        except Exception as e:
            last_err = e
            time.sleep(1)
    raise last_err


def zip64_directory():
    tail = http_range(SIZE - 65536, SIZE - 1)
    at = tail.rfind(b"PK\x06\x06")
    cd_size, cd_offset = struct.unpack("<QQ", tail[at + 40 : at + 56])
    cd = http_range(cd_offset, cd_offset + cd_size - 1)
    out = {}
    p = 0
    while p < len(cd) and cd[p : p + 4] == b"PK\x01\x02":
        (method,) = struct.unpack("<H", cd[p + 10 : p + 12])
        csize, usize, nl, el, cl = struct.unpack("<IIHHH", cd[p + 20 : p + 34])
        (offset,) = struct.unpack("<I", cd[p + 42 : p + 46])
        name = cd[p + 46 : p + 46 + nl].decode()
        extra = cd[p + 46 + nl : p + 46 + nl + el]
        q = 0
        while q + 4 <= len(extra):
            tag, length = struct.unpack("<HH", extra[q : q + 4])
            if tag == 1:
                vals = list(struct.unpack("<" + "Q" * (length // 8), extra[q + 4 : q + 4 + (length // 8) * 8]))
                if usize == 0xFFFFFFFF:
                    usize = vals.pop(0)
                if csize == 0xFFFFFFFF:
                    csize = vals.pop(0)
                if offset == 0xFFFFFFFF:
                    offset = vals.pop(0)
            q += 4 + length
        out[name] = (method, csize, usize, offset)
        p += 46 + nl + el + cl
    return out


def download_stored_parallel(data_off: int, total: int, out_path: str):
    """Parallel HTTP Range download for uncompressed (method=0) ZIP64 members."""
    if os.path.exists(out_path) and os.path.getsize(out_path) == total:
        # Check if done marker exists
        if os.path.exists(out_path + ".done"):
            print(f"ALREADY COMPLETE: {out_path} ({total} bytes)", flush=True)
            return

    part_path = out_path + ".part"
    if not os.path.exists(part_path) or os.path.getsize(part_path) != total:
        with open(part_path, "wb") as f:
            f.truncate(total)

    chunks = []
    pos = 0
    while pos < total:
        end = min(pos + CHUNK_SIZE - 1, total - 1)
        chunks.append((pos, end))
        pos = end + 1

    # Track completed chunks in a small bitmap file for clean resume
    state_path = out_path + ".chunks"
    done_set = set()
    if os.path.exists(state_path):
        with open(state_path, "r") as sf:
            for line in sf:
                line = line.strip()
                if line.isdigit():
                    done_set.add(int(line))

    todo = [(i, s, e) for i, (s, e) in enumerate(chunks) if i not in done_set]
    lock = threading.Lock()
    done_bytes = sum(e - s + 1 for i, (s, e) in enumerate(chunks) if i in done_set)
    t0 = time.time()
    last_print = [t0]
    start_bytes = done_bytes

    print(
        f"  total={total/1048576:.1f} MiB, chunks={len(chunks)}, pending={len(todo)}, threads={THREADS}",
        flush=True,
    )

    def fetch_one(item):
        nonlocal done_bytes
        idx, s, e = item
        for attempt in range(1, 12):
            try:
                buf = http_range(data_off + s, data_off + e, timeout=45)
                with open(part_path, "r+b") as f:
                    f.seek(s)
                    f.write(buf)
                with lock:
                    done_bytes += len(buf)
                    with open(state_path, "a") as sf:
                        sf.write(f"{idx}\n")
                    now = time.time()
                    if now - last_print[0] >= 5.0 or done_bytes == total:
                        elapsed = max(now - t0, 0.1)
                        speed = (done_bytes - start_bytes) / 1048576 / elapsed
                        pct = done_bytes * 100.0 / total
                        print(
                            f"  progress: {done_bytes/1048576:.1f}/{total/1048576:.1f} MiB ({pct:.1f}%)  avg={speed:.2f} MB/s",
                            flush=True,
                        )
                        last_print[0] = now
                return
            except Exception as exc:
                if attempt == 12:
                    raise
                print(f"  chunk {idx} retry {attempt}/12: {exc}", flush=True)
                time.sleep(min(2 * attempt, 10))

    with concurrent.futures.ThreadPoolExecutor(max_workers=THREADS) as ex:
        futs = [ex.submit(fetch_one, item) for item in todo]
        for fut in concurrent.futures.as_completed(futs):
            fut.result()

    os.replace(part_path, out_path)
    with open(out_path + ".done", "w") as df:
        df.write(str(total) + "\n")
    if os.path.exists(state_path):
        os.remove(state_path)
    dt = max(time.time() - t0, 0.1)
    print(f"DONE {os.path.basename(out_path)}: {total} bytes in {dt:.1f}s ({(total-start_bytes)/1048576/dt:.2f} MB/s)", flush=True)


def get_archive_key(aea_path: str) -> str:
    key_py = sys.executable
    if subprocess.run([key_py, "-c", "import cryptography"], capture_output=True).returncode != 0:
        venv_py = r"g:\IOS\warsaw-port\.venv-uefi\Scripts\python.exe"
        if os.path.exists(venv_py):
            key_py = venv_py
    # Try direct first, then proxy
    for label, use_proxy in [("direct", False), ("proxy", True)]:
        e = os.environ.copy()
        if use_proxy:
            e["HTTP_PROXY"] = e["HTTPS_PROXY"] = e["http_proxy"] = e["https_proxy"] = PROXY
        else:
            for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
                e.pop(k, None)
        p = subprocess.run([key_py, os.path.join(TOOLS, "aea-key.py"), aea_path], env=e, capture_output=True, text=True)
        if p.returncode == 0 and p.stdout.strip():
            print(f"Got archive key via {label} ({len(p.stdout.strip())} chars)", flush=True)
            return p.stdout.strip()
        print(f"aea-key.py ({label}) failed: {p.stderr.strip()}", flush=True)
    raise SystemExit(f"Failed to fetch AEA key for {aea_path}")


def main():
    print("Reading IPSW ZIP64 directory (direct Apple CDN) ...", flush=True)
    zf = zip64_directory()
    members = [
        ("094-96558-090.dmg.aea", "os.dmg.aea", "os.dmg"),
        ("094-95851-092.dmg.aea", "systemos.dmg.aea", "systemos.dmg"),
        ("094-96441-094.dmg", "appos.dmg", None),
    ]
    for member, raw_name, dmg_name in members:
        raw_path = os.path.join(OUT_DIR, raw_name)
        dmg_path = os.path.join(OUT_DIR, dmg_name) if dmg_name else raw_path
        if dmg_name and os.path.exists(dmg_path) and os.path.exists(dmg_path + ".done"):
            print(f"SKIP {dmg_name} (already decrypted)", flush=True)
            continue

        method, csize, usize, offset = zf[member]
        if method != 0:
            raise SystemExit(f"{member}: expected stored (method=0), got {method}")
        hdr = http_range(offset, offset + 29)
        nl, el = struct.unpack("<HH", hdr[26:30])
        data_off = offset + 30 + nl + el
        print(f"\n=== DOWNLOAD {member} -> {raw_name} ({usize/1048576:.1f} MiB) ===", flush=True)
        download_stored_parallel(data_off, usize, raw_path)

        if dmg_name:
            print(f"=== DECRYPT {raw_name} -> {dmg_name} (WSL2 liblzfse1) ===", flush=True)
            key = get_archive_key(raw_path)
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
            subprocess.run(["wsl", "-d", "Ubuntu-24.04", "-u", "root", "--", "python3", "-c", py_cmd], check=True)
            print(f"Decrypted {dmg_name} in {time.time() - t1:.1f}s", flush=True)
            if os.path.exists(dmg_path) and os.path.getsize(dmg_path) > 100 * 1048576:
                with open(dmg_path + ".done", "w") as df:
                    df.write(str(os.path.getsize(dmg_path)) + "\n")
                os.remove(raw_path)
                if os.path.exists(raw_path + ".done"):
                    os.remove(raw_path + ".done")
                print(f"Removed {raw_name} to save disk space", flush=True)

    print("\n=== ALL IPSW IMAGES READY ===", flush=True)
    for f in sorted(os.listdir(OUT_DIR)):
        if f.endswith(".dmg"):
            print(f"  {f}: {os.path.getsize(os.path.join(OUT_DIR, f))} bytes", flush=True)


if __name__ == "__main__":
    main()
