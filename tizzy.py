# -*- coding: utf-8 -*-
"""Методы поиска из видео Tizzy RBLX «5 Ways to Steal Viral Roblox Game Ideas (Before They Blow Up)», подстроенные под Дозор.

Что в видео -> что здесь:
  1. Search volume (ключ с большим поиском, не бренд; жанры внутри ключа; пустой жанр = дыра)
        -> trend_alerts(): RoTerminal /trends. Слово, у которого новых игр за 30 дн стало ×1.3+, онлайн 20k+, и это не бренд
           (один лидер держит < 90 % онлайна). Для лучших трёх — какие жанры в теме есть, а каких нет (/games/screen?theme=).
  2. itch.io (прототипы Steam-разработчиков, ловить до Steam и до Roblox)
        -> itch_digest(): раз в сутки «new & popular» одного жанра (жанры по кругу), для 6 новых названий — есть ли такое в Roblox.
  3. Top themes -> то же, что п.1 (слова-темы), жанры темы — тем же вызовом.
  4. Низкая конкуренция + растущий спрос (PvE shooter: 771 игра, растёт)
        -> genre_alerts(): RoTerminal /genres. Жанр/поджанр растёт быстрее медианы при малом числе игр.
  5. Доказанная механика на новую прогрессию (+1 Spider Arm -> Steal with spider arms)
        -> spine(): метка в тревогах «механика × тема»; плюс candidates(): RoTerminal screen/rising кормит Дозор молодыми
           растущими играми, которых нет в чартах Roblox.

Лимит RoTerminal без ключа — 50 вызовов в сутки на адрес. Тратим <= cfg.rt_daily, при отказе молчим 2 ч.
Только стандартная библиотека. Проверка сертификатов НЕ отключается.
"""
import re, html, time, urllib.request, urllib.parse
from datetime import datetime, timedelta

RT = "https://roterminal.co/api/v1"
_H = {}


def setup(**kw):
    """http, tg, cfg (раздел tizzy), iso, parse, tokens — из dozor.py (чтобы не импортировать его циклом)."""
    _H.update(kw)


def _c():
    return _H["cfg"]


# ---------------------------------------------------------------- RoTerminal
def rt(st, now, path):
    """GET к API RoTerminal с суточным бюджетом. None — нет данных (отказ, лимит, бюджет)."""
    c, m = _c(), st["meta"]
    q = m.setdefault("rt", {})
    day = now.strftime("%Y-%m-%d")
    if q.get("day") != day:
        q.update(day=day, n=0)
    if q.get("dead_until") and now < _H["parse"](q["dead_until"]):
        return None
    if q["n"] >= c["rt_daily"]:
        return None
    q["n"] += 1
    r = _H["http"](RT + path, tries=1)
    if not r or "data" not in r:
        q["dead_until"] = _H["iso"](now + timedelta(hours=2))
        return None
    return r["data"]


def candidates(st, now):
    """Молодые растущие игры по RoTerminal -> в общий список кандидатов Дозора (раньше, чем они дойдут до чартов Roblox)."""
    c, m = _c(), st["meta"]
    last = m.get("rt_cand")
    if last and (now - _H["parse"](last)).total_seconds() < c["cand_every_h"] * 3600:
        return {}
    out = {}
    for path in c["cand_calls"]:
        d = rt(st, now, path)
        if d is None:
            break
        for g in d.get("games", []):
            if g.get("id"):
                out.setdefault(g["id"], dict(name=g.get("name"), place=None, playing=g.get("playing_now") or 0, via="rt"))
    if out:
        m["rt_cand"] = _H["iso"](now)
    print("RoTerminal: кандидатов %d" % len(out), flush=True)
    return out


# ---------------------------------------------------------------- метод 5: механика × тема
def spine(name):
    """«+1 Spider Arm» -> («+1», «spider arm»): доказанная механика + новая тема. None, если названия такого вида нет."""
    t = _H["tokens"](name)
    if len(t) >= 2 and t[0] in _c()["mechanics"]:
        return t[0], " ".join(t[1:4])
    return None


# ---------------------------------------------------------------- методы 1, 3, 4: темы и жанры
def _fmt_k(n):
    return "{:,}".format(int(n or 0)).replace(",", " ")


def trend_alerts(st, now, genres):
    """Темы с растущим числом новых игр. genres — список жанров RoTerminal (для «пустых» жанров темы)."""
    c, m = _c(), st["meta"]
    d = rt(st, now, "/trends?limit=25")
    if d is None:
        return None
    seen = m.setdefault("tz_seen", {})
    cands = []
    for t in d.get("trends", []):
        w = t["word"]
        lw = w.lower()
        new, prev = t.get("new_games_last_30_days") or 0, t.get("new_games_30_days_before") or 0
        growth = new / max(prev, 1)
        big = t.get("biggest_game") or {}
        now_p = t.get("playing_now") or 0
        share = (big.get("playing_now") or 0) / max(now_p, 1)
        if lw in c["skip_words"] or new < c["trend_min_new"] or growth < c["trend_growth"] \
                or now_p < c["trend_min_playing"] or share > c["trend_max_share"]:
            continue
        if seen.get(lw) and (now - _H["parse"](seen[lw])).days < 14:
            continue
        cands.append((growth * now_p, t, growth, share))
    cands.sort(key=lambda x: -x[0])
    msgs = []
    for _, t, growth, share in cands[:c["trend_top"]]:
        w, lw = t["word"], t["word"].lower()
        seen[lw] = _H["iso"](now)
        big = t.get("biggest_game") or {}
        head = "🧭 <b>ТЕМА «%s»</b>: новых игр за 30 дн %s (было %s, ×%.1f), онлайн в теме %s, лидер %s %s (%.0f %%)" % (
            html.escape(w), _fmt_k(t["new_games_last_30_days"]), _fmt_k(t["new_games_30_days_before"]), growth,
            _fmt_k(t["playing_now"]), html.escape(big.get("name", "?")[:40]), _fmt_k(big.get("playing_now")), share * 100)
        sc = rt(st, now, "/games/screen?theme=%s&limit=25&sort=playing" % urllib.parse.quote(w))
        body = ""
        if sc and sc.get("games") is not None:
            cnt = {}
            for g in sc["games"]:
                cnt[g.get("genre")] = cnt.get(g.get("genre"), 0) + 1
            have = ", ".join("%s %d" % (k, v) for k, v in sorted(cnt.items(), key=lambda x: -x[1]) if k)
            empty = [g for g in genres if g not in cnt][:8]
            body = "\nВ теме (топ-%s Roblox): %s" % (_fmt_k(sc.get("of")), have or "почти нет")
            if empty:
                body += "\nПусто: " + ", ".join(empty) + "\n→ дыра «%s × жанр»: сыграй лидера, придумай твист." % w
        msgs.append(head + body)
    return msgs


def genre_alerts(st, now, gdata):
    """Жанр или поджанр растёт быстрее остальных при малом числе игр (метод «низкая конкуренция, высокий спрос»)."""
    c, m = _c(), st["meta"]
    seen = m.setdefault("tz_genre", {})
    gs = gdata.get("genres", [])
    ch = sorted(g.get("change_24h") or 0 for g in gs)
    if not ch:
        return []
    med = ch[len(ch) // 2]
    msgs = []

    def fresh(key):
        return not (seen.get(key) and (now - _H["parse"](seen[key])).days < 7)

    for g in gs:
        n = g.get("games") or 0
        if n and n <= c["genre_max_games"] and (g.get("change_24h") or 0) >= med + c["genre_lead"] \
                and (g.get("playing_now") or 0) >= c["genre_min_playing"] and fresh("g:" + g["name"]):
            seen["g:" + g["name"]] = _H["iso"](now)
            msgs.append("🕳 <b>ЖАНР «%s»</b>: онлайн %s (%+.0f %% за сутки при медиане %+.0f %%), игр в жанре всего %d. Спрос растёт, места мало — смотри, чего нет внутри." % (
                html.escape(g["name"]), _fmt_k(g["playing_now"]), g["change_24h"], med, n))
        for s in g.get("subgenres", []):
            if (s.get("change_24h") or 0) >= med + c["sub_lead"] and (s.get("playing_now") or 0) >= c["sub_min_playing"] \
                    and s["name"] != g["name"] and fresh("s:" + s["name"]):
                seen["s:" + s["name"]] = _H["iso"](now)
                msgs.append("🕳 <b>ПОДЖАНР «%s»</b> (в %s): онлайн %s, %+.0f %% за сутки при медиане жанров %+.0f %%." % (
                    html.escape(s["name"]), html.escape(g["name"]), _fmt_k(s["playing_now"]), s["change_24h"], med))
    return msgs


# ---------------------------------------------------------------- метод 2: itch.io
def _get_text(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (dozor)"})
    try:
        return urllib.request.urlopen(req, timeout=20).read().decode("utf-8", "replace")
    except Exception as e:
        print("  ! %s -> %s" % (url[:80], e), flush=True)
        return None


def itch_list(genre):
    page = _get_text("https://itch.io/games/new-and-popular/genre-%s" % genre)
    out = []
    if not page:
        return out
    for chunk in re.split(r'(?=<div[^>]*\bclass="game_cell )', page)[1:]:
        gid = re.search(r'data-game_id="(\d+)"', chunk)
        ti = re.search(r'<a([^>]*class="title game_link"[^>]*)>([^<]+)<', chunk)
        href = re.search(r'href="([^"]+)"', ti.group(1)) if ti else None
        tx = re.search(r'class="game_text">([^<]*)<', chunk)
        if gid and ti and href:
            out.append(dict(id=gid.group(1), url=href.group(1), title=html.unescape(ti.group(2)).strip(),
                            text=html.unescape(tx.group(1)).strip() if tx else ""))
    return out


def roblox_has(title):
    """Есть ли в Roblox игра с таким названием. (строка-вердикт, найдено ли). Поиск Roblox ~1 запрос в 30 с."""
    q = " ".join(_H["tokens"](title)[:5])
    if not q:
        return "—", False
    r = _H["http"]("https://apis.roblox.com/search-api/omni-search?searchQuery=%s&sessionId=dozor&pageType=all" % urllib.parse.quote(q), tries=1)
    if r is None:
        return "не проверено", False
    sig = {w for w in _H["tokens"](title) if len(w) > 2}
    best = None
    need = len(sig) if len(sig) <= 2 else -(-len(sig) * 7 // 10)  # короткое название — совпасть должно целиком
    for grp in r.get("searchResults", []):
        for g in grp.get("contents", []):
            if g.get("contentType") != "Game" or g.get("isSponsored"):
                continue
            ov = len(sig & set(_H["tokens"](g.get("name", ""))))
            if sig and ov >= max(1, need) and (best is None or (g.get("playerCount") or 0) > best[1]):
                best = (g.get("name", "?"), g.get("playerCount") or 0)
    if best:
        return "в Roblox уже есть: %s (%s онлайн)" % (best[0][:40], _fmt_k(best[1])), True
    return "в Roblox такого нет", False


def itch_digest(st, now):
    c, m = _c(), st["meta"]
    genres = c["itch_genres"]
    genre = genres[now.timetuple().tm_yday % len(genres)]
    seen = set(m.get("itch_seen", []))
    games = [g for g in itch_list(genre) if g["id"] not in seen][:c["itch_take"]]
    if not games:
        return None
    lines = []
    for g in games:
        verdict, _ = roblox_has(g["title"])
        lines.append('• <a href="%s">%s</a> — %s\n   %s' % (html.escape(g["url"]), html.escape(g["title"][:60]), html.escape(verdict), html.escape(g["text"][:110])))
        time.sleep(_H["cfg_root"].get("search_gap_s", 31))
    m["itch_seen"] = (list(seen) + [g["id"] for g in games])[-400:]
    return "🎮 <b>itch.io · %s · new &amp; popular</b> (прототипы до Steam и Roblox)\n%s\n\nМетод Tizzy: берём ядро и фантазию, упаковку и размах меняем." % (genre, "\n".join(lines))


# ---------------------------------------------------------------- ежедневный проход
def daily(st, now, dry=False, force=False):
    c, m = _c(), st["meta"]
    day = now.strftime("%Y-%m-%d")
    send = (lambda t: print(re.sub(r"<[^>]+>", "", t) + "\n")) if dry else _H["tg"]
    if force or (now.hour >= c["daily_hour"] and m.get("tz_day") != day):
        gdata = rt(st, now, "/genres")
        if gdata is not None:
            genres = [g["name"] for g in gdata.get("genres", [])]
            tm = trend_alerts(st, now, genres)
            if tm is not None:
                m["tz_day"] = day
                for t in tm + genre_alerts(st, now, gdata):
                    send(t)
                    time.sleep(0.5)
                print("методы: темы/жанры отправлены (%d)" % len(tm), flush=True)
    if force or (now.hour >= c["daily_hour"] + 1 and m.get("itch_day") != day):
        m["itch_day"] = day
        t = itch_digest(st, now)
        if t:
            send(t)
