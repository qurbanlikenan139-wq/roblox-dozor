# -*- coding: utf-8 -*-
"""Разовая разведка из облака: что Roblox отдаёт с адреса GitHub Actions (поиск, чарты, глубина). Ничего не пишет."""
import sys, json, time, uuid, urllib.request, urllib.error, urllib.parse

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36",
      "Accept": "application/json", "Referer": "https://www.roblox.com/"}


def get(url, tag, headers=None):
    t = time.time()
    req = urllib.request.Request(url, headers=dict(UA, **(headers or {})))
    try:
        r = urllib.request.urlopen(req, timeout=25)
        body = r.read().decode()
        print("%-34s %s %5.1fs %6d B" % (tag, r.status, time.time() - t, len(body)), flush=True)
        return json.loads(body)
    except urllib.error.HTTPError as e:
        h = {k: v for k, v in e.headers.items() if k.lower() in ("retry-after", "x-ratelimit-remaining", "x-ratelimit-reset", "x-ratelimit-limit")}
        print("%-34s HTTP %s %5.1fs %s" % (tag, e.code, time.time() - t, h), flush=True)
    except Exception as e:
        print("%-34s ERR %s" % (tag, e), flush=True)
    return None


sid = str(uuid.uuid4())
print("== omni-search, один за другим, с паузой 10 с")
for q in ("steal a", "throw", "for animals"):
    r = get("https://apis.roblox.com/search-api/omni-search?searchQuery=%s&sessionId=%s&pageType=all" % (urllib.parse.quote(q), sid), "omni '%s'" % q)
    if r:
        n = sum(1 for g in r.get("searchResults", []) for c in g.get("contents", []) if c.get("contentType") == "Game")
        print("   игр в ответе:", n)
    time.sleep(10)
print("== omni-search, sessionId=n как в niche.py")
get("https://apis.roblox.com/search-api/omni-search?searchQuery=snipe&sessionId=n&pageType=all", "omni snipe sid=n")
print("== старый поиск games/list")
get("https://games.roblox.com/v1/games/list?model.keyword=steal%20a&model.maxRows=40", "games/list keyword")
print("== автодополнение")
get("https://apis.roblox.com/games-autocomplete/v1/get-suggestion/steal", "games-autocomplete")
print("== чарты: имена и глубина")
r = get("https://apis.roblox.com/explore-api/v1/get-sorts?sessionId=%s&device=computer&country=all" % sid, "get-sorts")
names = []
for s in (r or {}).get("sorts", []):
    if s.get("contentType") == "Games":
        names.append((s["sortId"], len(s.get("games") or [])))
print("   сортов (стр.1):", len(names), names[:40])
for sort in ("up-and-coming", "top-trending"):
    tk, tot = None, 0
    for page in range(1, 13):
        u = "https://apis.roblox.com/explore-api/v1/get-sort-content?sessionId=%s&sortId=%s&device=computer&country=all" % (sid, sort)
        if tk:
            u += "&pageToken=" + urllib.parse.quote(tk)
        c = get(u, "%s p%d" % (sort, page))
        if not c:
            break
        g = c.get("games", [])
        tot += len(g)
        lo = min([x.get("playerCount") or 0 for x in g] or [0])
        print("   страница %d: +%d игр, минимум онлайна %d, всего %d" % (page, len(g), lo, tot))
        tk = c.get("nextPageToken")
        if not tk:
            break
        time.sleep(0.5)
