#!/usr/bin/env python3
"""Health-check every JSON-API site in tvbox.json, drop dead ones, re-rank by response time.

Deliberately cheap: one category-list request per site, hard timeout, no stream sampling,
so the whole job finishes in well under a minute inside GitHub Actions.
"""
import json
import os
import statistics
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
    """single request, return (latency, class_count) or (None, 0)"""
    base = api.rstrip("/")
    url = base + ("&ac=list" if "?" in base else "?ac=list")
    t0 = time.time()
    try:
        req = urllib.request.Request(idna(url), headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=TIMEOUT, context=CTX) as resp:
            body = resp.read(400000)
        dt = time.time() - t0
        data = json.loads(body.decode("utf-8", "replace"))
        classes = data.get("class") or []
        return dt, len(classes)
    except Exception:  # noqa: BLE001
        return None, 0


def main():
    cfg = json.load(open(CFG, encoding="utf-8"))
    sites = cfg.get("sites") or []
    json_sites = [s for s in sites if s.get("type") == 1]
    keep = [s for s in sites if s.get("type") != 1]

    scored, dead = [], []
    for s in json_sites:
        name = s.get("name", s.get("key"))
        lat, ncls = probe(s["api"])
        if lat is None:
            dead.append(name)
            print(f"DEAD  {name}")
            continue
        # faster is better; a site with real categories breaks ties
        score = 100.0 / max(lat, 0.05) + ncls * 0.5
        scored.append((score, lat, ncls, s))
        print(f"OK    {name:<10} {lat:5.2f}s  {ncls:>3} 类  score={score:.1f}")

    scored.sort(key=lambda x: -x[0])
    ordered = [x[3] for x in scored]

    cfg["sites"] = ordered + keep
    cfg["lastUpdated"] = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())
    cfg["status"] = {
        "alive": len(ordered),
        "dead": dead,
        "ranking": [{"name": s.get("name"), "latency": round(lat, 3), "classes": ncls}
                    for _, lat, ncls, s in scored],
    }
    json.dump(cfg, open(CFG, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print(f"\nwrote {CFG}: {len(ordered)} alive, {len(dead)} dead")
    return 0


if __name__ == "__main__":
    sys.exit(main())
