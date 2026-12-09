#!/usr/bin/env python3
"""Health-check the JSON-API sites in tvbox.json and drop the dead ones.

Sorted order is deliberately NOT recomputed here: GitHub runners sit in a US datacenter,
so their latency numbers say nothing about how fast a site feels from mainland China.
The ordering is curated locally (see status.baseline); this job only removes sites that
stop responding, so the playlist stays usable over time.
"""
import json
import os
import ssl
import sys
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CFG = os.path.join(ROOT, "tvbox.json")

UA = ("Mozilla/5.0 (Linux; Android 14; MiTV-MFTR0) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")
CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE
TIMEOUT = float(os.environ.get("PROBE_TIMEOUT", "10"))
MISS_LIMIT = int(os.environ.get("MISS_LIMIT", "3"))


def idna(url):
    p = urllib.parse.urlsplit(url)
    if not p.hostname:
        return url
    try:
        host = p.hostname.encode("idna").decode()
    except Exception:  # noqa: BLE001
        return url
    netloc = host + (":%d" % p.port if p.port else "")
    return urllib.parse.urlunsplit((p.scheme, netloc, p.path, p.query, p.fragment))


def probe(api):
    base = api.rstrip("/")
    url = base + ("&ac=list" if "?" in base else "?ac=list")
    t0 = time.time()
    try:
        req = urllib.request.Request(idna(url), headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=TIMEOUT, context=CTX) as resp:
            body = resp.read(400000)
        dt = time.time() - t0
        data = json.loads(body.decode("utf-8", "replace"))
        return dt, len(data.get("class") or [])
    except Exception:  # noqa: BLE001
        return None, 0


def main():
    cfg = json.load(open(CFG, encoding="utf-8"))
    sites = cfg.get("sites") or []
    misses = cfg.get("status", {}).get("misses", {})
    alive, dropped = [], []

    for s in sites:
        if s.get("type") != 1:
            alive.append(s)
            continue
        name = s.get("name", s.get("key"))
        lat, ncls = probe(s["api"])
        if lat is None:
            misses[name] = misses.get(name, 0) + 1
            if misses[name] >= MISS_LIMIT:
                dropped.append(name)
                print(f"DROP  {name} (missed {misses[name]}x in a row)")
            else:
                alive.append(s)
                print(f"miss  {name} ({misses[name]}/{MISS_LIMIT})")
        else:
            misses.pop(name, None)
            alive.append(s)
            print(f"OK    {name:<10} {lat:5.2f}s  {ncls:>3} 类")

    cfg["sites"] = alive
    cfg["lastUpdated"] = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())
    st = cfg.setdefault("status", {})
    st["misses"] = misses
    st["alive"] = sum(1 for s in alive if s.get("type") == 1)
    st["droppedThisRun"] = dropped
    json.dump(cfg, open(CFG, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print(f"\nwrote {CFG}: {st['alive']} json sites alive, dropped {len(dropped)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
