# -*- coding: utf-8 -*-
"""Дозор — ловит волны Roblox раньше 100k онлайна.

Раз в час: чарты Roblox (explore-api) + поиск по словам шаблонов -> молодые игры -> ряд онлайна
(state/state.json) -> три сигнала в Telegram:
  HOT     — игра моложе 10 дней, 8k+ онлайна, растёт ×2 за сутки (или найдена уже такой)
  SEED    — моложе 10 дней, 2k+ и ×2 за сутки (или ×1.5 за 6 ч)
  SPROUT  — моложе 4 дней, 800+ и ×2 (самый ранний, самый шумный)
  FAMILY  — 3+ новых игр с одним шаблоном названия (Steal a *, * For Animals, Throw *) и у одной 1.5k+

Запуск:  python dozor.py run          — боевой прогон (нужны TG_TOKEN, TG_CHAT; без них печатает)
         python dozor.py run --dry    — ничего не отправлять
         python dozor.py replay <tracker.sqlite>  — прогнать детектор по чужой истории (проверка порогов)
Только стандартная библиотека. Проверка сертификатов НЕ отключается.
"""
import sys, os, re, json, time, uuid, html, sqlite3, urllib.request, urllib.parse
from datetime import datetime, timedelta, timezone
import tizzy

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8"))
if os.environ.get("DOZOR_QUERIES"):
    CFG["queries_per_run"] = int(os.environ["DOZOR_QUERIES"])
if os.environ.get("DOZOR_BUDGET"):
    CFG["budget_s"] = int(os.environ["DOZOR_BUDGET"])
STATE_PATH = os.path.join(HERE, "state", "state.json")
UA = {"User-Agent": "Mozilla/5.0 (dozor)"}
SID = str(uuid.uuid4())
RANK = {"SPROUT": 1, "SEED": 2, "HOT": 3}


# ---------------------------------------------------------------- сеть
START = time.time()


def http(url, post=None, tries=3):
    data = json.dumps(post).encode() if post is not None else None
    req = urllib.request.Request(url, data=data, headers=dict(UA, **{"Content-Type": "application/json"}))
    for i in range(tries):
        if time.time() - START > CFG.get("budget_s", 480) and "telegram" not in url:
            print("  ! бюджет времени вышел, пропуск " + url[:60], file=sys.stderr, flush=True)
            return None
        try:
            return json.loads(urllib.request.urlopen(req, timeout=20).read().decode())
        except Exception as e:
            code = getattr(e, "code", 0)
            if code in (400, 403, 404, 422) or i == tries - 1:
                print("  ! %s -> %s" % (("telegram" if "api.telegram.org" in url else url[:90]), e), file=sys.stderr)
                return None
            time.sleep(15 if code == 429 else 2 * (i + 1))


def charts(country, device, deep):
    """Чарты одной страны/устройства: get-sorts с пагинацией (+ при deep — страницы внутри сорта). Не режется."""
    out, token = {}, None
    for _ in range(10):
        u = "https://apis.roblox.com/explore-api/v1/get-sorts?sessionId=%s&device=%s&country=%s" % (SID, device, country)
        if token:
            u += "&sortsPageToken=" + urllib.parse.quote(token)
        r = http(u)
        if not r:
            break
        for s in r.get("sorts", []):
            if s.get("contentType") != "Games":
                continue
            games = list(s.get("games") or [])
            if deep:
                tk = None
                for _p in range(CFG["sort_pages"]):
                    cu = ("https://apis.roblox.com/explore-api/v1/get-sort-content?sessionId=%s&sortId=%s&device=%s&country=%s"
                          % (SID, s["sortId"], device, country))
                    if tk:
                        cu += "&pageToken=" + urllib.parse.quote(tk)
                    cr = http(cu, tries=1)
                    if not cr:
                        break
                    games += cr.get("games", [])
                    tk = cr.get("nextPageToken")
                    if not tk:
                        break
            for g in games:
                if g.get("universeId"):
                    out.setdefault(g["universeId"], dict(name=g.get("name"), place=g.get("rootPlaceId"),
                                                        playing=g.get("playerCount") or 0,
                                                        via="chart:%s:%s" % (country, s["sortId"])))
        token = r.get("nextSortsPageToken")
        if not token:
            break
    return out


def sorts_games():
    """Мировые чарты + чарты по странам: у каждой страны свои «растущие», вместе — в 2,3 раза больше игр, чем без страны."""
    out = {}
    for device in CFG["devices"]:
        for u, v in charts("all", device, deep=True).items():
            out.setdefault(u, v)
    n_world = len(out)
    for c in CFG.get("countries", []):
        for u, v in charts(c, "phone", deep=False).items():
            out.setdefault(u, v)
    print("чарты: мир %d, со странами %d" % (n_world, len(out)), file=sys.stderr, flush=True)
    return out, n_world


def search_games(st):
    """omni-search пускает ~1 запрос в 30 с (x-ratelimit-limit 1;w=60 с облачного адреса). Берём N слов за прогон по кругу
    (курсор в state), пейсим 31 с, при 429 ждём окно и повторяем один раз."""
    out = {}
    qs, n = CFG["queries"], CFG.get("queries_per_run", 0)
    if n <= 0:
        return out
    cur = st["meta"].get("qcur", 0) % len(qs)
    batch = [qs[(cur + i) % len(qs)] for i in range(min(n, len(qs)))]
    st["meta"]["qcur"] = (cur + len(batch)) % len(qs)
    gap = CFG.get("search_gap_s", 31)
    fails = 0
    for q in batch:
        r = None
        for attempt in (1, 2):
            r = http("https://apis.roblox.com/search-api/omni-search?searchQuery=%s&sessionId=%s&pageType=all"
                     % (urllib.parse.quote(q), SID), tries=1)
            if r is not None:
                break
            time.sleep(gap)
        if r is None:
            fails += 1
            if fails >= 2:
                print("  ! поиск недоступен, остановлен на %r" % q, file=sys.stderr, flush=True)
                break
            continue
        fails = 0
        for grp in r.get("searchResults", []):
            for c in grp.get("contents", []):
                if c.get("contentType") == "Game" and not c.get("isSponsored") and c.get("universeId"):
                    out.setdefault(c["universeId"], dict(name=c.get("name"), place=c.get("rootPlaceId"),
                                                         playing=c.get("playerCount") or 0, via="search:" + q))
        print("  поиск %r: всего найдено %d" % (q, len(out)), file=sys.stderr, flush=True)
        time.sleep(gap)
    return out


def live(ids):
    """games API: онлайн, дата создания, создатель. Принимает universeId. 4 потока по 50 id."""
    from concurrent.futures import ThreadPoolExecutor
    ids = list(ids)
    chunks = [ids[i:i + 50] for i in range(0, len(ids), 50)]
    res = {}

    def one(ch):
        return http("https://games.roblox.com/v1/games?universeIds=" + ",".join(map(str, ch)))

    with ThreadPoolExecutor(4) as ex:
        for r in ex.map(one, chunks):
            for g in (r or {}).get("data", []):
                res[g["id"]] = g
    return res


# ---------------------------------------------------------------- состояние
def load_state():
    try:
        return json.load(open(STATE_PATH, encoding="utf-8"))
    except Exception:
        return {"games": {}, "families": {}, "meta": {}}


def save_state(st):
    os.makedirs(os.path.dirname(STATE_PATH), exist_ok=True)
    json.dump(st, open(STATE_PATH, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def parse(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(timezone.utc).replace(tzinfo=None)


def add_point(g, now, playing):
    s = g.setdefault("s", [])
    if s and (now - parse(s[-1][0])).total_seconds() < 20 * 60:
        s[-1] = [iso(now), playing]
    else:
        s.append([iso(now), playing])
    cut = now - timedelta(hours=CFG["keep_hours"])
    g["s"] = [p for p in s if parse(p[0]) >= cut]


def prune(st, now):
    keep = {}
    for u, g in st["games"].items():
        age = (now - parse(g["created"])).total_seconds() / 86400
        last = (g.get("s") or [[None, 0]])[-1]
        seen_h = (now - parse(g["seen"])).total_seconds() / 3600
        if age <= CFG["track_max_age_days"] and seen_h < 72 and (age <= 3 or max(p[1] for p in g.get("s", [[0, 0]])) >= 300):
            keep[u] = g
    st["games"] = keep


# ---------------------------------------------------------------- шаблон названия
STOP = set("a an the of to in on at for and or my your with by is be x vs from".split())
GENERIC = set("simulator tycoon update new roblox game games tower obby beta alpha testing test early access".split())


def tokens(name):
    n = re.sub(r"\[[^\]]*\]|\([^)]*\)|\{[^}]*\}", " ", name or "")
    return re.findall(r"[a-z0-9+']+", n.lower())


def keys(name):
    t = tokens(name)
    out = set()
    if len(t) >= 2:
        for k in ("p:" + " ".join(t[:2]), "s:" + " ".join(t[-2:])):
            words = k[2:].split()
            sig = [w for w in words if w not in STOP and w not in GENERIC]
            if sig and not all(w.isdigit() for w in sig):
                out.add(k)
    return out


# ---------------------------------------------------------------- детектор
def at_hours_ago(g, now, hours, lo=0.75, hi=1.3):
    best, bd = None, 9e9
    for ts, p in g.get("s", []):
        h = (now - parse(ts)).total_seconds() / 3600
        if hours * lo <= h <= hours * hi and abs(h - hours) < bd:
            best, bd = p, abs(h - hours)
    return best


def detect(st, now):
    """Чистая функция над состоянием. Возвращает список тревог и помечает их в state."""
    D = CFG["detect"]
    alerts = []
    for u, g in st["games"].items():
        s = g.get("s") or []
        if not s:
            continue
        age = (now - parse(g["created"])).total_seconds() / 86400
        p = s[-1][1]
        p24, p6 = at_hours_ago(g, now, 24), at_hours_ago(g, now, 6)
        g24 = (p / p24) if p24 and p24 > 0 else None
        g6 = (p / p6) if p6 and p6 > 0 else None
        found_big = (now - parse(g["first"])).total_seconds() < 4 * 3600
        tier = None
        if age <= D["hot_age"] and p >= D["hot_min"] and ((g24 or 0) >= D["growth24"] or found_big):
            tier = "HOT"
        elif age <= D["seed_age"] and p >= D["seed_min"] and (
                (g24 or 0) >= D["growth24"] or (g6 or 0) >= D["growth6"]
                or (found_big and p / max(age, 1.0) >= D["found_velocity"])):
            tier = "SEED"
        elif age <= D["sprout_age"] and p >= D["sprout_min"] and (g24 or 0) >= D["growth24"]:
            tier = "SPROUT"
        if tier and RANK[tier] > RANK.get(g.get("alert", ""), 0):
            g["alert"] = tier
            alerts.append(dict(kind=tier, u=u, g=g, age=age, p=p, g24=g24, g6=g6))
    # CLIMB — страховка: проспали выход, ловим на подъёме 10k -> 100k (и ракеты ×2 за 48 ч)
    C = CFG["climb"]
    for u, g in st["games"].items():
        s = g.get("s") or []
        if not s:
            continue
        age = (now - parse(g["created"])).total_seconds() / 86400
        p = s[-1][1]
        if age > C["age"] or p < C["milestones"][0]:
            continue
        mile = max(m for m in C["milestones"] if m <= p)
        p48 = at_hours_ago(g, now, 48)
        rocket = bool(p48 and p48 > 0 and p / p48 >= C["rocket"] and p < C["rocket_max"])
        new_mile = mile > g.get("mile", 0)
        if new_mile and mile == C["milestones"][0]:
            # самый низкий порог — шумный: только на разгоне или при первом появлении, и не у старых
            moving = bool(p48 and p48 > 0 and p / p48 >= C["gate_low"])
            fresh = (now - parse(g["first"])).total_seconds() < 4 * 3600
            if age > C["age_low"] or not (moving or fresh):
                new_mile = False
        new_rocket = rocket and not g.get("rocket")
        if g.get("alert") and mile < C["milestones"][-1]:
            # уже ловили HOT/SEED — CLIMB только страховка для проспанных; повтор — лишь на 100k
            g["mile"] = max(mile, g.get("mile", 0))
            new_mile = new_rocket = False
        if new_mile or new_rocket:
            g["mile"] = max(mile, g.get("mile", 0))
            if rocket:
                g["rocket"] = 1
            alerts.append(dict(kind="CLIMB", u=u, g=g, age=age, p=p, mile=mile, rocket=rocket,
                               g48=(p / p48) if p48 else None))
    # семьи
    fam = {}
    for u, g in st["games"].items():
        s = g.get("s") or []
        age = (now - parse(g["created"])).total_seconds() / 86400
        if not s or age > CFG["family"]["age"] or s[-1][1] < CFG["family"]["min_each"]:
            continue
        for k in keys(g["name"]):
            fam.setdefault(k, []).append((s[-1][1], u, g))
    for k, lst in fam.items():
        creators = {x[2].get("creator") for x in lst}
        lst.sort(key=lambda x: -x[0])
        if len(lst) < CFG["family"]["min_n"] or len(creators) < 2 or lst[0][0] < CFG["family"]["min_leader"]:
            continue
        prev = st["families"].get(k, {})
        if prev and len(lst) < 2 * prev.get("n", 0) and (now - parse(prev["ts"])).total_seconds() < 3 * 86400:
            continue
        st["families"][k] = dict(n=len(lst), ts=iso(now))
        alerts.append(dict(kind="FAMILY", key=k, lst=lst))
    return alerts


# ---------------------------------------------------------------- Telegram
def fmt(a, now):
    e = html.escape
    if a["kind"] == "FAMILY":
        lst = a["lst"]
        key = a["key"][2:]
        head = "🌊 <b>СЕМЬЯ «%s»</b>: %d новых игр (≤14 дн), у лидера %s" % (
            e(("%s…" if a["key"][0] == "p" else "…%s") % key), len(lst), "{:,}".format(lst[0][0]))
        rows = []
        for p, u, g in lst[:6]:
            age = (now - parse(g["created"])).total_seconds() / 86400
            rows.append('• <a href="https://www.roblox.com/games/%s">%s</a> — %s, %.0f дн' % (g["place"], e(g["name"][:48]), "{:,}".format(p), age))
        return head + "\n" + "\n".join(rows) + "\n\nНовая семья — окно, пока копий мало."
    g = a["g"]
    if a["kind"] == "CLIMB":
        head = "🚀 <b>РАКЕТА</b>" if a["rocket"] else "📈 <b>КЛАЙМБ %dk</b>" % (a["mile"] // 1000)
        gr = (" · ×%.1f за 48 ч" % a["g48"]) if a["g48"] else ""
        return '%s <a href="https://www.roblox.com/games/%s">%s</a>\n%s онлайн · %.1f дн%s\nещё не 100k — окно клона открыто, считаем дни.' % (
            head, g["place"], e(g["name"][:60]), "{:,}".format(a["p"]), a["age"], gr)
    icon = {"HOT": "🔥 <b>HOT</b>", "SEED": "🌱 <b>SEED</b>", "SPROUT": "🌿 <b>SPROUT</b>"}[a["kind"]]
    gr = ""
    if a["g24"]:
        gr += " · ×%.1f за сутки" % a["g24"]
    if a["g6"]:
        gr += " · ×%.1f за 6 ч" % a["g6"]
    fam = [k for k in keys(g["name"])]
    sp = tizzy.spine(g["name"])
    spl = ("\nмеханика «%s» × новая тема «%s» (метод 5 Tizzy)" % (e(sp[0]), e(sp[1]))) if sp else ""
    return '%s <a href="https://www.roblox.com/games/%s">%s</a>\n%s онлайн · %.1f дн%s\nшаблон: %s%s' % (
        icon, g["place"], e(g["name"][:60]), "{:,}".format(a["p"]), a["age"], gr, e(", ".join(k[2:] for k in fam) or "—"), spl)


def tg(text):
    tok, chat = os.environ.get("TG_TOKEN"), os.environ.get("TG_CHAT")
    if not tok or not chat:
        print("[нет TG_TOKEN/TG_CHAT] " + re.sub(r"<[^>]+>", "", text))
        return False
    r = http("https://api.telegram.org/bot%s/sendMessage" % tok,
             post=dict(chat_id=chat, text=text, parse_mode="HTML", disable_web_page_preview=True))
    ok = bool(r and r.get("ok"))
    print("  telegram: %s" % ("доставлено, message_id=%s" % r["result"]["message_id"] if ok else "НЕ отправлено"), file=sys.stderr, flush=True)
    return ok


# ---------------------------------------------------------------- прогон
def run(dry=False):
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    st = load_state()
    last = st["meta"].get("last_run")
    if last and (now - parse(last)).total_seconds() > CFG.get("gap_alert_h", 3) * 3600 and not dry:
        tg("⚠️ Дозор: был простой %.1f ч (прошлый прогон %s UTC). Тревоги за это время могли быть пропущены — см. чарты вручную." % (
            (now - parse(last)).total_seconds() / 3600, last[:16].replace("T", " ")))
    st["meta"]["last_run"] = iso(now)
    found, n_sort = sorts_games()
    for u, v in search_games(st).items():
        found.setdefault(u, v)
    try:
        for u, v in tizzy.candidates(st, now).items():
            found.setdefault(u, v)
    except Exception as ex:
        print("  ! RoTerminal-кандидаты: %s" % ex, file=sys.stderr)
    print("кандидатов: %d (из чартов %d)" % (len(found), n_sort), file=sys.stderr)
    if n_sort < 30:
        last = st["meta"].get("broken_alert")
        if not last or (now - parse(last)).total_seconds() > 6 * 3600:
            st["meta"]["broken_alert"] = iso(now)
            if not dry:
                tg("⚠️ Дозор: чарты Roblox вернули %d игр (ждали 200+). Сбор сломан или нас режут." % n_sort)
        save_state(st)
        return 1
    # новые кандидаты — только с онлайном >= min_lookup по чарту (мельче не интересно), уже отслеживаемые — всегда
    lo = CFG.get("min_lookup", 300)
    need = [u for u, v in found.items() if str(u) not in st["games"] and (v.get("playing") or 0) >= lo] + [int(u) for u in st["games"]]
    print("запрос деталей: %d игр из %d" % (len(set(need)), len(found)), file=sys.stderr, flush=True)
    meta = live(sorted(set(need)))
    for u, m in meta.items():
        k = str(u)
        g = st["games"].get(k)
        if not g:
            if not m.get("created"):
                continue
            g = st["games"][k] = dict(name=m["name"], place=m.get("rootPlaceId"), created=m["created"],
                                      creator=(m.get("creator") or {}).get("id"), first=iso(now))
        g["name"] = m["name"]
        g["seen"] = iso(now)
        add_point(g, now, m.get("playing") or 0)
    prune(st, now)
    alerts = detect(st, now)
    if st["meta"].get("baseline") != CFG.get("baseline_version", 1):
        # первый прогон: то, что уже есть в чартах, шлём сводками по видам (не сотней пингов) — выбираете сами
        print("первый прогон: %d тревог — сводки" % len(alerts), file=sys.stderr)
        st["meta"]["baseline"] = CFG.get("baseline_version", 1)
        if not dry:
            tg("🛰 Дозор запущен. Слежу за %d играми. Ниже — всё, что уже сейчас подходит под правила (сводки по видам). Дальше — по одному." % len(st["games"]))
        by = {}
        for a in alerts:
            by.setdefault(a["kind"], []).append(a)
        for kind in ("HOT", "SEED", "SPROUT", "CLIMB", "FAMILY"):
            items = by.get(kind, [])
            if not items:
                continue
            if kind != "FAMILY":
                items.sort(key=lambda a: -a["p"])
            chunk, size = ["<b>%s — сейчас %d</b>" % (kind, len(items))], 0
            for a in items:
                if kind == "FAMILY":
                    line = "🌊 %s (n=%d, лидер %s)" % (html.escape(a["key"][2:]), len(a["lst"]), "{:,}".format(a["lst"][0][0]))
                else:
                    line = '• <a href="https://www.roblox.com/games/%s">%s</a> — %s, %.0f дн' % (
                        a["g"]["place"], html.escape(a["g"]["name"][:40]), "{:,}".format(a["p"]), a["age"])
                if size + len(line) > 3500:
                    if not dry:
                        tg("\n".join(chunk)); time.sleep(1)
                    chunk, size = ["<b>%s (продолжение)</b>" % kind], 0
                chunk.append(line); size += len(line)
            if dry:
                print(re.sub(r"<[^>]+>", "", "\n".join(chunk)))
            else:
                tg("\n".join(chunk)); time.sleep(1)
        alerts = []
    alerts.sort(key=lambda a: -(RANK.get(a["kind"], 4)))
    sent = 0
    for a in alerts:
        text = fmt(a, now)
        if dry:
            print(re.sub(r"<[^>]+>", "", text) + "\n")
        elif tg(text):
            sent += 1
        time.sleep(0.5)
    # методы из видео Tizzy (темы, жанры, itch.io) — раз в сутки, отдельный сбой не валит прогон
    try:
        tizzy.daily(st, now, dry=dry)
    except Exception as ex:
        print("  ! методы Tizzy: %s" % ex, file=sys.stderr)
    # пульс раз в сутки
    day = now.strftime("%Y-%m-%d")
    if now.hour >= 6 and st["meta"].get("pulse") != day:
        young = sum(1 for g in st["games"].values() if (now - parse(g["created"])).days <= 10)
        st["meta"]["pulse"] = day
        if not dry:
            tg("✅ Дозор жив: слежу за %d играми (%d моложе 10 дн), чарт-игр в этом прогоне %d." % (len(st["games"]), young, n_sort))
    save_state(st)
    print("тревог: %d, отправлено: %d" % (len(alerts), sent), file=sys.stderr)
    return 0


# ---------------------------------------------------------------- проверка на истории
def replay(dbpath):
    """Дневные пики чужой базы -> по одному «прогону» в сутки. Показывает, когда сработал бы Дозор и сколько дней до 100k."""
    P = parse
    c = sqlite3.connect(dbpath)
    games = {u: (n, cr) for u, n, cr in c.execute("select universe_id,name,created_at from games where created_at>='2026-10-25'")}
    days = collections_days = {}
    series = {}
    for u, day, pk in c.execute("select universe_id,day,peak_playing from daily order by universe_id,day"):
        if u in games:
            series.setdefault(u, []).append((day, pk or 0))
            days[day] = 1
    st = {"games": {}, "families": {}, "meta": {}}
    fired, reach = [], {}
    for day in sorted(days):
        now = datetime.fromisoformat(day) + timedelta(hours=12)
        for u, ser in series.items():
            d = dict(ser).get(day)
            if d is None:
                continue
            n, cr = games[u]
            g = st["games"].setdefault(str(u), dict(name=n, place=u, created=cr, creator=u, first=iso(now)))
            g["seen"] = iso(now)
            add_point(g, now, d)
            reach[u] = max(reach.get(u, 0), d)
        for a in detect(st, now):
            fired.append((day, a))
    print("тревог за период: %d" % len(fired))
    first100 = {}
    for u, ser in series.items():
        for day, pk in ser:
            if pk >= 100000:
                first100[u] = day
                break
    for day, a in fired:
        if a["kind"] == "FAMILY":
            print("%s FAMILY %-24s n=%d лидер %d" % (day, a["key"], len(a["lst"]), a["lst"][0][0]))
        else:
            u = int(a["u"])
            lead = ""
            if u in first100:
                lead = "  -> 100k через %d дн" % (datetime.fromisoformat(first100[u]) - datetime.fromisoformat(day)).days
            print("%s %-6s %-34s возр %4.1f онлайн %6d x%s пик %d%s" % (
                day, a["kind"], a["g"]["name"][:34], a["age"], a["p"], ("%.1f" % a["g24"]) if a.get("g24") else "-", reach[u], lead))


def push_state():
    """Состояние -> ветка state одним коммитом. После каждого круга, чтобы падение не стоило больше одного круга."""
    import subprocess
    repo, tok = os.environ.get("GITHUB_REPOSITORY"), os.environ.get("GITHUB_TOKEN")
    if not repo or not tok:
        return
    d = os.path.dirname(STATE_PATH)
    run_ = lambda *a: subprocess.run(a, cwd=d, check=True, capture_output=True, text=True)
    try:
        import shutil
        shutil.rmtree(os.path.join(d, ".git"), ignore_errors=True)
        run_("git", "init", "-q", "-b", "state")
        run_("git", "remote", "add", "origin", "https://x-access-token:%s@github.com/%s.git" % (tok, repo))
        run_("git", "add", "-A")
        run_("git", "-c", "user.name=dozor", "-c", "user.email=dozor@users.noreply.github.com", "commit", "-qm", "state " + iso(datetime.now(timezone.utc)))
        run_("git", "push", "-q", "-f", "origin", "state")
        print("  state -> ветка state сохранён", file=sys.stderr, flush=True)
    except Exception as e:
        print("  ! сохранение state не удалось: %s" % getattr(e, "stderr", e), file=sys.stderr, flush=True)


def loop(total_min, every_min):
    """Долгий режим: круг каждые every_min минут, пока не выйдет total_min. Каждый круг изолирован: упал — следующий всё равно пойдёт."""
    global START
    import traceback
    end = time.time() + total_min * 60
    n = 0
    while True:
        t0 = time.time()
        START = t0
        n += 1
        print("=== круг %d, %s UTC" % (n, datetime.now(timezone.utc).strftime("%H:%M:%S")), file=sys.stderr, flush=True)
        try:
            run()
        except Exception:
            traceback.print_exc()
        push_state()
        nxt = t0 + every_min * 60
        if nxt + 150 > end:
            break
        time.sleep(max(0, nxt - time.time()))
    print("цепочка: время вышло, %d кругов" % n, file=sys.stderr, flush=True)


tizzy.setup(http=http, tg=tg, cfg=CFG["tizzy"], cfg_root=CFG, iso=iso, parse=parse, tokens=tokens)

if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "methods":
        # проверка новых методов отдельно от Roblox: python dozor.py methods [--send]; состояние не сохраняется
        _now = datetime.now(timezone.utc).replace(tzinfo=None)
        _st = load_state()
        _st["meta"].pop("rt", None)
        print("кандидатов RoTerminal:", len(tizzy.candidates(_st, _now)))
        tizzy.daily(_st, _now, dry="--send" not in sys.argv, force=True)
    elif len(sys.argv) >= 2 and sys.argv[1] == "replay":
        replay(sys.argv[2])
    elif len(sys.argv) >= 2 and sys.argv[1] == "loop":
        loop(int(sys.argv[2]), int(sys.argv[3]))
    else:
        sys.exit(run(dry="--dry" in sys.argv))
