"""
Бот «Афиша Клайпеды».

Собирает ВСЕ события в Клайпеде и вокруг (~50 км) + автогонки по всей Литве
и готовит вечернюю сводку на завтра.

Режимы (переменная окружения MODE):
  dry-run  — только собрать и показать сводку в журнале GitHub (ничего не отправляет)
  (позже)  daily / weekly — отправка в Telegram
"""
import html
import json
import os
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import requests

TZ = ZoneInfo("Europe/Vilnius")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
HEADERS = {"User-Agent": UA, "Accept-Language": "lt,en;q=0.8"}
TIMEOUT = 40

# ---------------------------------------------------------------- города района
# (кусок названия в нижнем регистре) -> как показывать в сводке
TOWNS = [
    ("klaipėdos r", "Klaipėdos r."), ("klaipedos r", "Klaipėdos r."),
    ("klaipėd", "Klaipėda"), ("klaiped", "Klaipėda"),
    ("palang", "Palanga"), ("šventoj", "Palanga"), ("sventoj", "Palanga"),
    ("kreting", "Kretinga"), ("salant", "Kretinga"), ("darbėn", "Kretinga"),
    ("kartena", "Kretinga"),
    ("gargžd", "Gargždai"), ("gargzd", "Gargždai"), ("priekul", "Klaipėdos r."),
    ("dovil", "Klaipėdos r."), ("veiviržėn", "Klaipėdos r."), ("endriejav", "Klaipėdos r."),
    ("agluonėn", "Klaipėdos r."), ("kvietin", "Klaipėdos r."), ("drevern", "Klaipėdos r."),
    ("šilut", "Šilutė"), ("silut", "Šilutė"), ("rusn", "Šilutė"), ("kintai", "Šilutė"),
    ("švėkšn", "Šilutė"), ("vilkyč", "Šilutė"),
    ("plung", "Plungė"),
    ("neringa", "Neringa"), ("nid", "Neringa"), ("juodkrant", "Neringa"),
    ("preil", "Neringa"), ("pervalk", "Neringa"),
]
TOWN_ORDER = ["Klaipėda", "Klaipėdos r.", "Gargždai", "Palanga", "Kretinga",
              "Neringa", "Šilutė", "Plungė"]


def town_of(*texts):
    t = " ".join(x for x in texts if x).lower()
    for key, name in TOWNS:
        if key == "nid":
            if re.search(r"\bnid(a|oje|os)\b", t):
                return name
            continue
        if key in t:
            return name
    return None


# ---------------------------------------------------------------- автогонки
RACE_RE = re.compile(
    r"drift|\bralis\b|\bralio\b|rally|ralli|lenktyn|autokros|rallycross|ralio kros|"
    r"kartingo|kartodrom|time attack|\bdrag(as|o)?\b|drag race|street race|1006 km|"
    r"batcc|nemuno žied|automobilių sporto|autosport|motorsport|slalomo etapas|"
    r"automobilių slalom|pravažum|offroad|off-road", re.IGNORECASE)
NOT_RACE_RE = re.compile(r"mokym|posėd|kalendori|apdovanojim|suvažiavim", re.IGNORECASE)


def is_race(title):
    return bool(RACE_RE.search(title or "")) and not NOT_RACE_RE.search(title or "")


# ---------------------------------------------------------------- событие
@dataclass
class Event:
    title: str
    day: date
    time: str = ""            # "19:00" или ""
    venue: str = ""
    town: str = ""            # город района или "" (для гонок — любой город Литвы)
    url: str = ""
    source: str = ""
    race: bool = False
    end_day: date | None = None
    sources: list = field(default_factory=list)


stats = {}      # источник -> (кол-во событий, ошибка)


def get(url, **kw):
    r = requests.get(url, headers={**HEADERS, **kw.pop("headers", {})}, timeout=TIMEOUT, **kw)
    r.raise_for_status()
    return r


def clean(s):
    s = html.unescape(re.sub(r"<[^>]+>", " ", s or ""))
    return re.sub(r"\s+", " ", s).strip()


MONTHS_GEN = {"sausio": 1, "vasario": 2, "kovo": 3, "balandžio": 4, "gegužės": 5,
              "birželio": 6, "liepos": 7, "rugpjūčio": 8, "rugsėjo": 9, "spalio": 10,
              "lapkričio": 11, "gruodžio": 12}
MONTHS_NOM = {"sausis": 1, "vasaris": 2, "kovas": 3, "balandis": 4, "gegužė": 5,
              "birželis": 6, "liepa": 7, "rugpjūtis": 8, "rugsėjis": 9, "spalis": 10,
              "lapkritis": 11, "gruodis": 12}


def guess_year(month, today):
    """Год для даты без года: если месяц уже далеко позади — значит следующий год."""
    return today.year + 1 if month < today.month - 1 else today.year


# ================================================================ ИСТОЧНИКИ
def src_kakava(today):
    """kakava.lt — открытый API, все события Литвы."""
    out, skip = [], 0
    while skip < 4000:
        j = get("https://api.kakava.lt/api/v1/event/show",
                params={"boxOffice": "false", "skip": skip, "take": 100},
                headers={"Accept": "application/json", "Accept-Language": "lt"}).json()
        for s in j.get("shows", []):
            try:
                dt = datetime.fromisoformat(s["startDateTime"][:19])
            except Exception:  # noqa: BLE001
                continue
            title = clean(s.get("eventTitle"))
            city = (s.get("city") or {}).get("name", "")
            venue = (s.get("location") or {}).get("name", "")
            ev = Event(title=title, day=dt.date(), time=dt.strftime("%H:%M"),
                       venue=venue, town=town_of(city) or "",
                       url=f"https://kakava.lt/renginys/{s.get('eventTitleSlug')}/"
                           f"{s.get('eventShortId')}/{s.get('shortId')}",
                       source="kakava.lt", race=is_race(title))
            if ev.race and not ev.town:
                ev.venue = f"{venue}, {city}".strip(", ")
            out.append(ev)
        if not j.get("hasNextPage"):
            break
        skip += 100
    return out


def nuxt_resolve(payload):
    """Распаковка данных Nuxt (__NUXT_DATA__), в которых bilietai.lt хранит события."""
    memo = {}
    sys.setrecursionlimit(20000)

    def res(i):
        if not isinstance(i, int) or i < 0 or i >= len(payload):
            return None
        if i in memo:
            return memo[i]
        v = payload[i]
        if isinstance(v, dict):
            d = {}
            memo[i] = d
            for k, x in v.items():
                d[k] = res(x)
            return d
        if isinstance(v, list):
            if v and isinstance(v[0], str) and v[0] in (
                    "Reactive", "ShallowReactive", "Ref", "ShallowRef", "EmptyRef",
                    "EmptyShallowRef", "NuxtError"):
                r = res(v[1]) if len(v) > 1 else None
                memo[i] = r
                return r
            if v and isinstance(v[0], str) and v[0] in ("Set", "Map", "Date", "BigInt", "RegExp"):
                memo[i] = None
                return None
            lst = []
            memo[i] = lst
            lst.extend(res(x) for x in v)
            return lst
        memo[i] = v
        return v

    return res(0)


def walk(obj, seen=None):
    seen = seen if seen is not None else set()
    if id(obj) in seen:
        return
    seen.add(id(obj))
    if isinstance(obj, dict):
        yield obj
        for v in obj.values():
            yield from walk(v, seen)
    elif isinstance(obj, list):
        for v in obj:
            yield from walk(v, seen)


def src_bilietai(today):
    """bilietai.lt — страница «Renginiai Klaipėdoje» (+ Klaipėdos raj.), листаем страницы."""
    out, seen = [], set()
    for page in range(1, 25):
        url = "https://www.bilietai.lt/renginiai/renginiai-klaipedoje"
        r = get(url, params={"page": page} if page > 1 else None)
        m = re.search(r'<script[^>]*id="__NUXT_DATA__"[^>]*>(.*?)</script>', r.text, re.S)
        if not m:
            break
        data = nuxt_resolve(json.loads(m.group(1)))
        new = 0
        for d in walk(data):
            if "eventStartAt" in d and "sluggedName" in d and isinstance(d.get("id"), str):
                if d["id"] in seen:
                    continue
                seen.add(d["id"])
                new += 1
                try:
                    dt = datetime.fromisoformat(str(d["eventStartAt"]).replace("Z", "+00:00")).astimezone(TZ)
                except Exception:  # noqa: BLE001
                    continue
                venue = d.get("venue") or {}
                vname = venue.get("nameOverride") or venue.get("name") or ""
                city = venue.get("city")
                if isinstance(city, dict):
                    city = city.get("name") or city.get("title") or ""
                title = clean(d.get("name"))
                out.append(Event(title=title, day=dt.date(), time=dt.strftime("%H:%M"),
                                 venue=vname, town=town_of(str(city), vname, title) or "Klaipėda",
                                 url=f"https://www.bilietai.lt/renginiai/{d['id']}/{d['sluggedName']}",
                                 source="bilietai.lt", race=is_race(title)))
        if new == 0:
            break
    return out


def src_kulturosuostas(today):
    """kulturosuostas.lt — календарь Клайпеды, события в формате schema.org (JSON-LD)."""
    h = get("https://kulturosuostas.lt/renginiai-klaipedoje/").text
    out = []
    for block in re.findall(r'<script type="application/ld\+json">(.*?)</script>', h, re.S):
        if '"Event"' not in block:
            continue
        try:
            d = json.loads(block)
        except ValueError:
            def f(key):
                m = re.search(r'"%s"\s*:\s*"([^"]*)"' % key, block)
                return m.group(1) if m else ""
            loc = re.search(r'"location".*?"name"\s*:\s*"([^"]*)"', block, re.S)
            d = {"name": f("name"), "startDate": f("startDate"), "endDate": f("endDate"),
                 "url": f("url"), "location": {"name": loc.group(1) if loc else ""}}
        sd = d.get("startDate") or ""
        if not sd:
            continue
        try:
            if "T" in sd:
                dt = datetime.fromisoformat(sd).astimezone(TZ)
                day, tm = dt.date(), dt.strftime("%H:%M")
            else:
                day, tm = date.fromisoformat(sd[:10]), ""
        except ValueError:
            continue
        end = None
        try:
            end = date.fromisoformat((d.get("endDate") or "")[:10])
        except ValueError:
            pass
        loc = d.get("location") or {}
        venue = clean(loc.get("name") if isinstance(loc, dict) else "")
        title = clean(d.get("name"))
        out.append(Event(title=title, day=day, time=tm if tm != "00:00" else "", venue=venue,
                         town=town_of(venue) or "Klaipėda", url=d.get("url", ""),
                         source="kulturosuostas.lt", race=is_race(title), end_day=end))
    return out


def src_kulturosfabrikas(today):
    """kulturosfabrikas.lt — Klaipėdos kultūros fabrikas."""
    h = get("https://kulturosfabrikas.lt/lt/renginiai/").text
    out = []
    for item in re.findall(r'<div class="events-item">(.*?)</a>', h, re.S):
        t = re.search(r'class="h4">(.*?)</div>', item, re.S)
        dd = re.search(r'class="date[^"]*">\s*<span>(\d{1,2})</span>\s*([^\s<]+)\s+(\d{4})\s*<span>(\d{1,2}:\d{2})?',
                       item, re.S)
        u = re.search(r'href="([^"]+)"', item)
        if not (t and dd):
            continue
        mon = MONTHS_GEN.get(dd.group(2).lower())
        if not mon:
            continue
        title = clean(t.group(1))
        out.append(Event(title=title, day=date(int(dd.group(3)), mon, int(dd.group(1))),
                         time=dd.group(4) or "", venue="Kultūros fabrikas", town="Klaipėda",
                         url=u.group(1) if u else "", source="kulturosfabrikas.lt",
                         race=is_race(title)))
    return out


def src_klaipedosrajonas(today):
    """klaipedosrajonas.lt — Klaipėdos rajonas (Gargždai, Priekulė…); дата прямо в адресе."""
    h = get("https://www.klaipedosrajonas.lt/renginiai/").text
    out, seen = [], set()
    for m in re.finditer(r'<a href="(https://www\.klaipedosrajonas\.lt/renginys/[^"/]+/(\d{8})/)"(.*?)</a>',
                         h, re.S):
        url, ymd, inner = m.groups()
        if url in seen:
            continue
        seen.add(url)
        alt = re.search(r'alt="([^"]+)"', inner)
        ttl = re.search(r"<h\d[^>]*>(.*?)</h\d>", inner, re.S)
        title = clean(ttl.group(1) if ttl else (alt.group(1) if alt else url.split("/")[-3]))
        tm = re.search(r"\b(\d{1,2}:\d{2})\b", clean(inner))
        day = date(int(ymd[:4]), int(ymd[4:6]), int(ymd[6:]))
        out.append(Event(title=title, day=day, time=tm.group(1) if tm else "",
                         town=town_of(title, clean(inner)) or "Klaipėdos r.", url=url,
                         source="klaipedosrajonas.lt", race=is_race(title)))
    return out


def src_palangosks(today):
    """palangosks.lt — Palangos koncertų salė."""
    h = get("https://palangosks.lt/renginiai/").text
    out = []
    for m in re.finditer(r'class="h5">\s*(\d{4}) (\d{2}) (\d{2})\s*/\s*(\d{1,2}:\d{2})\s*</div>.*?'
                         r'class="h4">(.*?)</div>(.*?)(?=class="date-text"|$)', h, re.S):
        y, mo, d, tm, title, rest = m.groups()
        links = re.findall(r'href="([^"]+)"', rest[:3000])
        url = next((x for x in links if "palangosks.lt" in x), links[0] if links else "")
        title = clean(title)
        out.append(Event(title=title, day=date(int(y), int(mo), int(d)), time=tm,
                         venue="Palangos koncertų salė", town="Palanga", url=url,
                         source="palangosks.lt", race=is_race(title)))
    return out


def src_visit_palanga(today):
    """visit-palanga.lt — туристический сайт Паланги (WordPress API, плагин MEC)."""
    out = []
    for page in range(1, 6):
        r = requests.get("https://www.visit-palanga.lt/wp-json/wp/v2/mec-events",
                         params={"per_page": 100, "page": page}, headers=HEADERS, timeout=TIMEOUT)
        if r.status_code != 200:
            break
        items = r.json()
        if not items:
            break
        for it in items:
            md = it.get("mec_event_data") or {}
            sd = md.get("start_date") or ""
            try:
                day = date.fromisoformat(sd[:10])
            except ValueError:
                continue
            tm = ""
            st = md.get("start") or md.get("start_time") or {}
            if isinstance(st, dict) and st.get("hour") not in (None, ""):
                hh = int(st.get("hour"))
                if str(st.get("ampm", "")).upper() == "PM" and hh < 12:
                    hh += 12
                if str(st.get("ampm", "")).upper() == "AM" and hh == 12:
                    hh = 0
                tm = f"{hh:02d}:{int(st.get('minutes') or 0):02d}"
            elif isinstance(st, str) and re.match(r"\d{1,2}:\d{2}", st):
                tm = st[:5]
            if md.get("allday") in (1, "1", True):
                tm = ""
            end = None
            try:
                end = date.fromisoformat((md.get("end_date") or "")[:10])
            except ValueError:
                pass
            title = clean((it.get("title") or {}).get("rendered"))
            out.append(Event(title=title, day=day, time=tm, town="Palanga", url=it.get("link", ""),
                             source="visit-palanga.lt", race=is_race(title), end_day=end))
        if page == 1 and items:
            print("   [visit-palanga] ключи mec_event_data:", list((items[0].get("mec_event_data") or {}).keys())[:25])
    return out


def src_visitneringa(today):
    """visitneringa.com — Neringa (Nida, Juodkrantė). Даты текстом: «Gruodžio 10–12 d.»"""
    h = get("https://www.visitneringa.com/lt/renginiai/").text
    out = []
    for m in re.finditer(r'<a href="([^"]*renginiai/[^"]+\.html)"[^>]*>(.*?)</a>', h, re.S):
        url, inner = m.groups()
        dt_m = re.search(r'class="date">(.*?)</span>', inner, re.S)
        t_m = re.search(r"<h3[^>]*>(.*?)</h3>", inner, re.S)
        if not (dt_m and t_m):
            continue
        txt = clean(dt_m.group(1)).lower()
        dm = re.search(r"([a-ząčęėįšųūž]+)\s+(\d{1,2})(?:\s*[–-]\s*(?:([a-ząčęėįšųūž]+)\s+)?(\d{1,2}))?", txt)
        if not dm or dm.group(1) not in MONTHS_GEN:
            continue
        mon = MONTHS_GEN[dm.group(1)]
        y = guess_year(mon, today)
        day = date(y, mon, int(dm.group(2)))
        end = None
        if dm.group(4):
            mon2 = MONTHS_GEN.get(dm.group(3) or "", mon)
            try:
                end = date(y + (1 if mon2 < mon else 0), mon2, int(dm.group(4)))
            except ValueError:
                end = None
        tm = re.search(r"\b(\d{1,2}:\d{2})\b", txt)
        title = clean(t_m.group(1))
        if not url.startswith("http"):
            url = "https://www.visitneringa.com/" + url.lstrip("/")
        out.append(Event(title=title, day=day, time=tm.group(1) if tm else "", town="Neringa",
                         url=url, source="visitneringa.com", race=is_race(title), end_day=end))
    return out


def src_lasf(today):
    """lasf.lt — календарь Литовской федерации автоспорта (JSON внутри страниц)."""
    out, seen = [], set()
    pages = ["/lt", "/sportas/ralis", "/sportas/driftas", "/sportas/ziedas", "/sportas/krosas",
             "/sportas/dragas", "/sportas/slalomas", "/sportas/pravazumas"]
    pat = re.compile(r'\\"title\\":\\"(.*?)\\",\\"date\\":\{\\"year\\":\\"(\d{4})\\",'
                     r'\\"month\\":\\"([^"\\]+)\\",\\"day\\":\\"(\d{1,2})\\"\},\\"slug\\":\\"([^"\\]*)\\"')
    for p in pages:
        try:
            h = get("https://www.lasf.lt" + p).text
        except Exception:  # noqa: BLE001
            continue
        for title, y, mon, d, slug in pat.findall(h):
            mo = MONTHS_NOM.get(mon.lower())
            if not mo or slug in seen:
                continue
            seen.add(slug)
            title = clean(title.replace('\\\\"', '"'))
            if NOT_RACE_RE.search(title):
                continue
            out.append(Event(title=title, day=date(int(y), mo, int(d)), url="https://www.lasf.lt/lt",
                             source="lasf.lt", race=True))
    return out


SOURCES = [
    ("kakava.lt", src_kakava),
    ("bilietai.lt", src_bilietai),
    ("kulturosuostas.lt", src_kulturosuostas),
    ("kulturosfabrikas.lt", src_kulturosfabrikas),
    ("klaipedosrajonas.lt", src_klaipedosrajonas),
    ("palangosks.lt", src_palangosks),
    ("visit-palanga.lt", src_visit_palanga),
    ("visitneringa.com", src_visitneringa),
    ("lasf.lt", src_lasf),
]
# Приоритет ссылки при склейке дублей: чем раньше, тем лучше
PRIORITY = [s for s, _ in SOURCES]


# ================================================================ склейка дублей
STOP = {"ir", "su", "the", "spektaklis", "koncertas", "renginys", "klaipėda", "klaipėdoje",
        "palanga", "palangoje", "premjera", "bilietai"}


def tokens(title):
    t = re.sub(r"[^\wąčęėįšųūž]+", " ", title.lower())
    return {w for w in t.split() if len(w) > 2 and w not in STOP}


def same(a, b):
    if a.day != b.day:
        return False
    if a.time and b.time and a.time != b.time:
        return False
    ta, tb = tokens(a.title), tokens(b.title)
    if not ta or not tb:
        return False
    inter = len(ta & tb)
    return inter / min(len(ta), len(tb)) >= 0.6


def merge(events):
    events.sort(key=lambda e: PRIORITY.index(e.source) if e.source in PRIORITY else 99)
    result = []
    for e in events:
        for r in result:
            if same(r, e):
                r.sources.append(e.source)
                if not r.time and e.time:
                    r.time = e.time
                if not r.venue and e.venue:
                    r.venue = e.venue
                break
        else:
            e.sources = [e.source]
            result.append(e)
    return result


# ================================================================ сводка
WD = ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"]
MON_RU = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа",
          "сентября", "октября", "ноября", "декабря"]


def line(e, with_date=False):
    parts = []
    if with_date:
        parts.append(f"{e.day.strftime('%d.%m')} ({WD[e.day.weekday()][:2]})")
    parts.append(e.time or "весь день")
    parts.append(e.title)
    if e.venue:
        parts.append(e.venue)
    return "• " + " — ".join(parts) + (f"\n  {e.url}" if e.url else "")


def build_digest(events, target):
    regional = [e for e in events if e.town and e.day == target]
    races = [e for e in events if e.race and e.day == target]
    lines = [f"📅 Завтра, {WD[target.weekday()]} {target.day} {MON_RU[target.month - 1]}", ""]
    if not regional:
        lines.append("Событий в районе не найдено.")
    for town in TOWN_ORDER + sorted({e.town for e in regional} - set(TOWN_ORDER)):
        evs = sorted([e for e in regional if e.town == town and not e.race],
                     key=lambda e: (e.time or "99"))
        if evs:
            lines.append(f"📍 {town} ({len(evs)})")
            lines += [line(e) for e in evs]
            lines.append("")
    lines.append("🏁 Автогонки (вся Литва)")
    lines += [line(e) for e in races] or ["Завтра гонок нет."]
    return "\n".join(lines)


def build_races_month(events, today):
    until = today + timedelta(days=31)
    races = sorted([e for e in events if e.race and today < e.day <= until], key=lambda e: e.day)
    lines = [f"🏁 Автогонки на месяц вперёд (до {until.strftime('%d.%m')})", ""]
    lines += [line(e, with_date=True) for e in races] or ["Гонок не найдено."]
    future = sorted([e for e in events if e.race and e.day > until], key=lambda e: e.day)
    if future:
        lines += ["", f"Дальше в календаре: {len(future)} гонок, ближайшая "
                      f"{future[0].day.strftime('%d.%m.%Y')} — {future[0].title}"]
    return "\n".join(lines)


# ================================================================ main
def main():
    mode = os.environ.get("MODE", "dry-run")
    now = datetime.now(TZ)
    today = now.date()
    target = today + timedelta(days=1)
    if os.environ.get("TARGET_DATE"):
        target = date.fromisoformat(os.environ["TARGET_DATE"])
    print(f"Режим: {mode}. Сейчас в Вильнюсе: {now:%Y-%m-%d %H:%M}. Сводка на: {target}")

    all_events = []
    for name, fn in SOURCES:
        t0 = time.time()
        try:
            evs = fn(today)
            all_events += evs
            near = sum(1 for e in evs if e.town)
            stats[name] = (len(evs), near, sum(1 for e in evs if e.town and e.day == target),
                           sum(1 for e in evs if e.race), "")
            print(f"✅ {name}: {len(evs)} событий (в районе {near}) за {time.time() - t0:.0f} с")
        except Exception as ex:  # noqa: BLE001
            stats[name] = (0, 0, 0, 0, str(ex)[:120])
            print(f"🔴 {name}: ошибка {ex}")

    events = merge([e for e in all_events if e.town or e.race])
    digest = build_digest(events, target)
    races = build_races_month(events, today)

    print("\n" + "=" * 60 + "\n" + digest + "\n" + "=" * 60 + "\n" + races)

    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        rows = ["| Источник | Всего | В районе | На завтра | Гонок | Ошибка |", "|---|---|---|---|---|---|"]
        for n, (a, b, c, d, err) in stats.items():
            rows.append(f"| {n} | {a} | {b} | {c} | {d} | {err} |")
        dup = sum(len(e.sources) - 1 for e in events)
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(f"# Пробная сводка на {target}\n\n" + "\n".join(rows) +
                     f"\n\nСклеено дублей: {dup}\n\n```\n{digest}\n```\n\n```\n{races}\n```\n")


if __name__ == "__main__":
    main()
