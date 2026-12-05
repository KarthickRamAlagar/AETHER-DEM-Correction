"""API response-time evidence: first call (cache miss) against repeated calls (cache hit).
Read-only: only sends GET requests. Writes evidence/performance/<stamp>/ (CSV, JSON, Markdown).

Run with the app running (python scripts/start_all.py), from the project root:
    uv run python -I etl/perf/api_response_times.py
Options:
    --gateway http://127.0.0.1:3100   gateway (cache lives here)
    --api     http://127.0.0.1:8000   FastAPI directly (no gateway cache)
    --repeat  20                      warm calls per endpoint
    --paths   extra.txt               one path per line to add (e.g. /api/sdg/meta)
Method (stated in the thesis):
  cold   = first request to a URL carrying a fresh random query value (so no cache entry exists)
  warm   = the same URL repeated --repeat times (cache hit when the gateway caches that route)
  direct = the same path sent to FastAPI on :8000 (no gateway), cold and warm, for comparison
Times are wall-clock milliseconds from request start to the full body read, on this computer.
"""
import argparse, json, os, platform, statistics as st, sys, time, uuid, urllib.request, urllib.error

DEFAULT_PATHS = [
    "/api/datasets", "/api/model/info", "/api/model/metrics", "/api/dem/available-years", "/api/dem/comparison/2022",
    "/api/sdg/meta", "/api/sdg/summary", "/api/sdg/districts", "/api/sdg/yearly",
]

def get(url, timeout=120):
    t = time.perf_counter()
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"Accept": "application/json"}), timeout=timeout) as r:
            body = r.read(); code = r.status; xc = r.headers.get("X-Cache") or r.headers.get("x-cache") or ""
    except urllib.error.HTTPError as e:
        body = e.read(); code = e.code; xc = ""
    except Exception as e:
        return None, 0, str(e)[:60], 0
    return (time.perf_counter() - t) * 1000, code, xc, len(body)

def discover(api):
    """Add GET routes without path parameters from FastAPI's /openapi.json (sdg, model, dem, eda, datasets)."""
    try:
        spec = json.load(urllib.request.urlopen(api + "/openapi.json", timeout=20))
    except Exception:
        return []
    out = []
    for p, ops in spec.get("paths", {}).items():
        g = ops.get("get")
        if not g or "{" in p: continue
        if any(x.get("required") for x in g.get("parameters", [])): continue
        if any(p.startswith(s) for s in ("/api/sdg", "/api/model", "/api/dem", "/api/eda", "/api/datasets")) and "tle" not in p:
            out.append(p)
    return out

def measure(base, path, repeat):
    q = f"?_t={uuid.uuid4().hex[:10]}"
    c, code, xc, size = get(base + path + q)
    if c is None or code >= 400: return dict(path=path, ok=False, code=code, note=xc)
    w = [get(base + path + q)[0] for _ in range(repeat)]
    w = [x for x in w if x is not None]
    return dict(path=path, ok=True, code=code, kb=round(size/1024, 1), cold_ms=round(c, 1), warm_median_ms=round(st.median(w), 1),
                warm_p95_ms=round(sorted(w)[max(0, int(len(w)*0.95)-1)], 1), speedup=round(c/max(st.median(w), 0.01), 1), x_cache=xc)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--gateway", default="http://127.0.0.1:3100"); ap.add_argument("--api", default="http://127.0.0.1:8000")
    ap.add_argument("--repeat", type=int, default=20); ap.add_argument("--paths", default="")
    a = ap.parse_args()
    paths = list(DEFAULT_PATHS)
    if a.paths and os.path.exists(a.paths): paths += [l.strip() for l in open(a.paths) if l.strip()]
    paths += [p for p in discover(a.api) if p not in paths]
    seen = []; [seen.append(p) for p in paths if p not in seen]; paths = seen
    print(f"{len(paths)} paths; repeat {a.repeat}")
    rows = []
    for p in paths:
        g = measure(a.gateway, p, a.repeat); d = measure(a.api, p, a.repeat)
        if not g["ok"] and not d["ok"]: print(f"  skip {p} (gateway {g['code']}, api {d['code']})"); continue
        rows.append(dict(path=p, **{f"gw_{k}": v for k, v in g.items() if k != "path"}, **{f"api_{k}": v for k, v in d.items() if k != "path"}))
        print(f"  {p:42s} gateway cold {g.get('cold_ms','-')} ms -> warm {g.get('warm_median_ms','-')} ms | direct cold {d.get('cold_ms','-')} -> warm {d.get('warm_median_ms','-')}")
    if not rows: sys.exit("No endpoint answered. Is the app running (scripts/start_all.py)?")
    out = os.path.join("evidence", "performance", time.strftime("%Y%m%d_%H%M")); os.makedirs(out, exist_ok=True)
    import csv
    keys = sorted({k for r in rows for k in r}, key=lambda k: (k != "path", k))
    with open(os.path.join(out, "response_times.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=keys); w.writeheader(); w.writerows(rows)
    env = dict(python=platform.python_version(), os=platform.platform(), cpu=platform.processor(), when=time.strftime("%Y-%m-%d %H:%M:%S"),
               gateway=a.gateway, api=a.api, repeat=a.repeat)
    json.dump(dict(env=env, rows=rows), open(os.path.join(out, "response_times.json"), "w"), indent=1)
    ok = [r for r in rows if r.get("gw_ok")]
    md = ["# API response times", f"Measured {env['when']} on {env['os']}.", "", "| Path | Size (KB) | Gateway first (ms) | Gateway repeat median (ms) | Gateway p95 (ms) | Speed-up | FastAPI direct first (ms) | FastAPI direct repeat (ms) |", "|---|---|---|---|---|---|---|---|"]
    for r in ok: md.append(f"| {r['path']} | {r.get('gw_kb','')} | {r['gw_cold_ms']} | {r['gw_warm_median_ms']} | {r['gw_warm_p95_ms']} | {r['gw_speedup']}x | {r.get('api_cold_ms','-')} | {r.get('api_warm_median_ms','-')} |")
    if ok:
        md += ["", f"Median speed-up across {len(ok)} endpoints: {st.median([r['gw_speedup'] for r in ok])}x. Median first call {st.median([r['gw_cold_ms'] for r in ok])} ms, median repeat call {st.median([r['gw_warm_median_ms'] for r in ok])} ms."]
    open(os.path.join(out, "response_times.md"), "w").write("\n".join(md))
    print("\n".join(md[-3:])); print("written:", out)

if __name__ == "__main__":
    main()