#!/usr/bin/env python3
"""Re-check every JSON-API site in tvbox.json, drop the dead ones, and re-sort by speed.

Runs inside GitHub Actions (or locally). Only touches `sites` entries with type == 1,
so the spider-backed (netdisk) entries stay exactly as configured.
"""
import json
import os
import re
import ssl
import statistics
import sys
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CFG = os.path.join(ROOT, "tvbox.json")
UPSTREAM = os.path.join(ROOT, "upstream.txt")

UA = ("Mozilla/5.0 (Linux; Android 14; MiTV-MFTR0) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")
CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE
TIMEOUT = int(os.environ.get("PROBE_TIMEOUT", "12"))
ROUNDS = int(os.environ.get("PROBE_ROUNDS", "2"))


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


def fetch(url, timeout=TIMEOUT, limit=600000):
    req = urllib.request.Request(idna(url), headers={"User-Agent": UA})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=timeout, context=CTX) as resp:
        body = resp.read(limit)
    return time.time() - t0, body


def list_probe(api):
    base = api.rstrip("/")
    url = base + ("&ac=list" if "?" in base else "?ac=list")
    times, classes = [], 0
    for _ in range(ROUNDS):
        try:
            dt, body = fetch(url, limit=300000)
            data = json.loads(body.decode("utf-8", "replace"))
            classes = max(classes, len(data.get("class") or []))
            times.append(dt)
        except Exception:  # noqa: BLE001
            pass
    if not times:
        return None, 0
    return statistics.median(times), classes


def sample_stream(api):
    """pull one real m3u8 and measure how fast the first segment loads"""
    base = api.rstrip("/")
    for page in (1, 2):
        url = base + ("&ac=detail&pg=%d" % page if "?" in base else "?ac=detail&pg=%d" % page)
        try:
            _, body = fetch(url, limit=900000)
            data = json.loads(body.decode("utf-8", "replace"))
        except Exception:  # noqa: BLE001
            return None
        for item in (data.get("list") or [])[:15]:
            for chunk in (item.get("vod_play_url") or "").split("#"):
                parts = chunk.split("$")
                if len(parts) < 2:
                    continue
                link = parts[-1].strip()
                if not link.startswith("http") or ".m3u8" not in link:
                    continue
                try:
                    t0 = time.time()
                    _, head = fetch(link, timeout=15, limit=800)
                    ttfb = time.time() - t0
                    txt = head.decode("utf-8", "replace")
                    seg = None
                    for ln in txt.splitlines():
                        ln = ln.strip()
                        if ln and not ln.startswith("#"):
                            seg = urllib.parse.urljoin(link, ln)
                            break
                    if not seg:
                        return ttfb
                    t1 = time.time()
                    req = urllib.request.Request(idna(seg), headers={"User-Agent": UA})
                    with urllib.request.urlopen(req, timeout=20, context=CTX) as r2:
                        data2 = r2.read(1500000)
                    mbps = len(data2) / max(time.time() - t1, 0.05) / 1e6
                    return {"ttfb": ttfb, "mbps": mbps}
                except Exception:  # noqa: BLE001
                    continue
    return None


def main():
    cfg = json.load(open(CFG, encoding="utf-8"))
    sites = cfg.get("sites") or []
    json_sites = [s for s in sites if s.get("type") == 1]
    keep = [s for s in sites if s.get("type") != 1]
    print(f"json-api sites: {len(json_sites)}  keep-as-is: {len(keep)}")

    scored, dead = [], []
    for s in json_sites:
        name = s.get("name", s.get("key"))
        lat, classes = list_probe(s["api"])
        if lat is None:
            dead.append(name)
            print(f"  DEAD  {name}")
            continue
        stream = sample_stream(s["api"]) or {}
        ttfb = stream.get("ttfb") if isinstance(stream, dict) else stream
        mbps = stream.get("mbps") if isinstance(stream, dict) else None
        score = 100.0 / max(lat, 0.05)
        if ttfb:
            score += 40.0 / max(ttfb, 0.05)
        if mbps:
            score += min(mbps, 20.0) * 4.0
        scored.append((score, lat, ttfb, mbps, classes, s))
        print(f"  OK    {name:<10} lat={lat:.2f}s ttfb={ttfb} mbps={mbps} classes={classes}")

    scored.sort(key=lambda x: -x[0])
    ordered = []
    for score, lat, ttfb, mbps, classes, s in scored:
        item = dict(s)
        item["name"] = f"{s.get('name', s.get('key'))}"
        ordered.append(item)

    cfg["sites"] = ordered + keep
    cfg["lastUpdated"] = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())
    cfg["status"] = {
        "alive": len(ordered),
        "dead": dead,
        "ranking": [{"name": s.get("name"), "latency": round(lat, 3),
                     "mbps": None if mbps is None else round(mbps, 2)}
                    for _, lat, ttfb, mbps, _, s in scored],
    }
    json.dump(cfg, open(CFG, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print(f"\nwrote {CFG}: {len(ordered)} alive, {len(dead)} dead")

    if os.path.exists(UPSTREAM):
        extra = [ln.strip() for ln in open(UPSTREAM, encoding="utf-8")
                 if ln.strip() and not ln.strip().startswith("#")]
        if extra:
            print("upstream.txt entries:", len(extra))


if __name__ == "__main__":
    sys.exit(main())
