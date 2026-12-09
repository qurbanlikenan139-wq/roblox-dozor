# -*- coding: utf-8 -*-
"""Разовая разведка из облака: чарты по странам и автодополнение. Ничего не пишет."""
import json, time, uuid, urllib.request, urllib.error, urllib.parse
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36",
      "Accept": "application/json", "Referer": "https://www.roblox.com/"}
def get(url):
    try:
        return json.loads(urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=25).read().decode())
    except urllib.error.HTTPError as e:
        print("   HTTP", e.code, url[:90], flush=True)
    except Exception as e:
        print("   ERR", e, flush=True)
sid = str(uuid.uuid4())
print("== автодополнение (тело)")
for q in ("steal", "throw", "for"):
    r = get("https://apis.roblox.com/games-autocomplete/v1/get-suggestion/" + q)
    print(q, json.dumps(r, ensure_ascii=False)[:500])
print("== чарты по странам: сколько игр и сколько НОВЫХ относительно country=all")
def universe(country, device="phone"):
    out, token = {}, None
    for _ in range(10):
        u = "https://apis.roblox.com/explore-api/v1/get-sorts?sessionId=%s&device=%s&country=%s" % (sid, device, country)
        if token: u += "&sortsPageToken=" + urllib.parse.quote(token)
        r = get(u)
        if not r: break
        for s in r.get("sorts", []):
            if s.get("contentType") == "Games":
                for g in s.get("games") or []:
                    out[g["universeId"]] = (g.get("name"), g.get("playerCount") or 0)
        token = r.get("nextSortsPageToken")
        if not token: break
    return out
base = universe("all")
print("all:", len(base), "мин онлайн", min(v[1] for v in base.values()))
seen = dict(base)
for c in ("us", "br", "tr", "ru", "ph", "id", "de", "fr", "mx", "in", "th", "vn", "pl", "es", "gb", "kr", "jp", "az"):
    u = universe(c)
    new = {k: v for k, v in u.items() if k not in seen}
    seen.update(u)
    low = sorted(new.values(), key=lambda v: -v[1])[:3]
    print("%-3s игр %4d, новых %3d, мин онлайн %5s  %s" % (c, len(u), len(new), min([v[1] for v in u.values()] or [0]), low))
    time.sleep(0.3)
print("итого уникальных:", len(seen))
