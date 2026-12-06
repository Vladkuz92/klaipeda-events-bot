"""
Проверка источников для бота «Афиша Клайпеды».

Скрипт НИЧЕГО не публикует. Он обходит все сайты из списка и пишет отчёт:
открывается ли сайт, есть ли на нём события с датами, есть ли API/RSS.
Отчёт видно в логе GitHub Actions и в «Summary» запуска.
"""
import os
import re
import time
from datetime import date

import feedparser
import requests

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
HEADERS = {"User-Agent": UA, "Accept-Language": "lt,en;q=0.8"}
TIMEOUT = 30

DATE_RE = re.compile(
    r"\b(20\d\d[-./]\d{1,2}[-./]\d{1,2})\b"          # 2026-12-15, 2026.12.15
    r"|\b(\d{1,2}[./]\d{1,2}[./]20\d\d)\b"            # 15.12.2026
    r"|\b(\d{1,2}\s+(?:sausio|vasario|kovo|balandžio|gegužės|birželio|liepos|"
    r"rugpjūčio|rugsėjo|spalio|lapkričio|gruodžio)\b)",  # 15 gruodžio
    re.IGNORECASE)
API_RE = re.compile(r"https?://[^\"'\s<>]*(?:api|graphql|json)[^\"'\s<>]*", re.IGNORECASE)
TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)

results = []  # (группа, название, статус, комментарий)


def fetch(url):
    try:
        r = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
        return r
    except Exception as e:  # noqa: BLE001
        print(f"   ошибка: {e}")
        return None


def page_check(group, name, url, link_pattern=None, keywords=None):
    """Открыть HTML-страницу и посчитать даты/ссылки на события."""
    print(f"\n=== {name} — {url}")
    r = fetch(url)
    if r is None:
        results.append((group, name, "🔴", "не открылся (ошибка соединения)"))
        return
    html = r.text
    title = TITLE_RE.search(html)
    title = re.sub(r"\s+", " ", title.group(1)).strip()[:80] if title else "-"
    dates = DATE_RE.findall(html)
    n_dates = len(dates)
    n_links = len(set(re.findall(link_pattern, html))) if link_pattern else 0
    apis = sorted(set(API_RE.findall(html)))[:8]
    kw = {k: html.lower().count(k.lower()) for k in (keywords or [])}
    wp = "api.w.org" in r.headers.get("Link", "") or "/wp-content/" in html

    print(f"   HTTP {r.status_code}, размер {len(html)} символов, title: {title}")
    print(f"   найдено дат: {n_dates}, ссылок на события: {n_links}, WordPress: {wp}")
    if kw:
        print(f"   ключевые слова: {kw}")
    if dates[:5]:
        print("   примеры дат:", [next(x for x in d if x) for d in dates[:5]])
    if apis:
        print("   похожие на API адреса:")
        for a in apis:
            print("     ", a)

    if r.status_code != 200:
        status, note = "🔴", f"HTTP {r.status_code}"
    elif n_links >= 3 or n_dates >= 5:
        status, note = "✅", f"дат {n_dates}, ссылок на события {n_links}"
    elif len(html) < 5000 or n_dates == 0:
        status, note = "🟡", f"мало данных в HTML (дат {n_dates}) — вероятно, грузится скриптом"
    else:
        status, note = "🟡", f"дат {n_dates}, ссылок {n_links}"
    if apis:
        note += f"; API-адресов: {len(apis)}"
    if wp:
        note += "; WordPress"
    results.append((group, name, status, note))


def wp_types(group, name, base):
    """Список типов записей WordPress (ищем тип для событий)."""
    url = base.rstrip("/") + "/wp-json/wp/v2/types"
    print(f"\n=== {name} — {url}")
    r = fetch(url)
    if r is None or r.status_code != 200:
        code = r.status_code if r is not None else "ошибка"
        print(f"   WordPress API недоступен ({code})")
        results.append((group, name + " (WP API)", "🔴", f"WP API недоступен ({code})"))
        return []
    try:
        data = r.json()
    except ValueError:
        results.append((group, name + " (WP API)", "🔴", "ответ не JSON"))
        return []
    types = {k: v.get("rest_base") for k, v in data.items()}
    print("   типы:", types)
    ev = [rb for k, rb in types.items()
          if any(w in k.lower() for w in ("event", "rengin", "tribe", "mec"))]
    results.append((group, name + " (WP API)", "✅" if ev else "🟡",
                    f"типы событий: {ev or 'нет'}"))
    return ev


def wp_events(group, name, base, rest_base, date_path=None):
    """Прочитать события через WordPress API."""
    url = f"{base.rstrip('/')}/wp-json/wp/v2/{rest_base}?per_page=50"
    print(f"\n=== {name} — {url}")
    r = fetch(url)
    if r is None or r.status_code != 200:
        code = r.status_code if r is not None else "ошибка"
        results.append((group, name, "🔴", f"HTTP {code}"))
        return
    try:
        items = r.json()
    except ValueError:
        results.append((group, name, "🔴", "ответ не JSON"))
        return
    today = date.today().isoformat()
    upcoming = 0
    for it in items[:50]:
        title = re.sub(r"<[^>]+>", "", it.get("title", {}).get("rendered", ""))
        start = None
        if date_path:
            cur = it
            for key in date_path:
                cur = cur.get(key) if isinstance(cur, dict) else None
            start = cur
        if start and str(start) >= today:
            upcoming += 1
        print(f"   - {start or '(дата не в API)'} | {title[:70]} | {it.get('link')}")
    has_dates = date_path is not None and upcoming > 0
    results.append((group, name, "✅" if has_dates else "🟡",
                    f"записей {len(items)}, предстоящих с датой {upcoming}"
                    + ("" if has_dates else " — дату брать со страницы события")))


def feed_check(group, name, url):
    print(f"\n=== {name} — {url}")
    try:
        r = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
        f = feedparser.parse(r.content)
    except Exception as e:  # noqa: BLE001
        results.append((group, name, "🔴", f"ошибка: {e}"))
        return
    n = len(f.entries)
    for e in f.entries[:8]:
        print(f"   - {e.get('published', '')[:16]} | {e.get('title', '')[:80]}")
    results.append((group, name, "✅" if n else "🔴", f"записей в ленте: {n}"))


def main():
    # ---------- События: Клайпеда ----------
    g = "Клайпеда"
    page_check(g, "kulturosuostas.lt", "https://kulturosuostas.lt/renginiai-klaipedoje/",
               r'href="(https?://kulturosuostas\.lt/renginiai-visi/[^"]+)"')
    page_check(g, "kulturosfabrikas.lt", "https://kulturosfabrikas.lt/renginiai/",
               r'href="(https?://kulturosfabrikas\.lt/renginiai/[^"]+)"')
    page_check(g, "klaipedon.lt (страница)", "https://klaipedon.lt/renginiai/",
               r'href="(https?://klaipedon\.lt/renginiai/[^"]+)"')
    wp_events(g, "klaipedon.lt (API)", "https://klaipedon.lt", "renginiai")
    page_check(g, "klaipedatravel.lt", "https://klaipedatravel.lt/renginiai/",
               r'href="([^"]*renginiai/[^"]+)"')

    # ---------- События: Паланга, Неринга, район ----------
    g = "Паланга / район"
    page_check(g, "palangosks.lt", "https://palangosks.lt/renginiai/",
               r'href="(https?://(?:www\.)?(?:kakava|bilietai|manobilietas|medusa|shownet)\.lt[^"]+)"')
    wp_events(g, "visit-palanga.lt (API)", "https://www.visit-palanga.lt", "mec-events",
              date_path=["mec_event_data", "start_date"])
    page_check(g, "visitneringa.com", "https://www.visitneringa.com/lt/renginiai/",
               r'href="([^"]*renginiai/[^"]+)"')
    page_check(g, "siluteinfo.lt", "https://siluteinfo.lt/renginiai/",
               r'href="([^"]*renginiai/[^"]+)"')
    for ev in wp_types(g, "siluteinfo.lt", "https://siluteinfo.lt"):
        wp_events(g, f"siluteinfo.lt ({ev})", "https://siluteinfo.lt", ev)
    page_check(g, "klaipedosrajonas.lt", "https://www.klaipedosrajonas.lt/",
               r'href="([^"]*rengin[^"]+)"')
    for ev in wp_types(g, "klaipedosrajonas.lt", "https://www.klaipedosrajonas.lt"):
        wp_events(g, f"klaipedosrajonas.lt ({ev})", "https://www.klaipedosrajonas.lt", ev)

    # ---------- Билетные сайты и агрегаторы ----------
    g = "Билеты / агрегаторы"
    towns = ["Klaipėd", "Palang", "Kreting", "Gargžd", "Šilut", "Plung", "Nid", "Juodkrant"]
    page_check(g, "bilietai.lt", "https://www.bilietai.lt/lit/renginiai/",
               r'href="([^"]*/renginiai/[A-Z0-9]{6,}[^"]*)"', towns)
    page_check(g, "kakava.lt", "https://kakava.lt/renginiai",
               r'href="([^"]*/renginys/[^"]+)"', towns)
    page_check(g, "tiketa.lt", "https://www.tiketa.lt/LT/",
               r'href="([^"]*/LT/[^"]+)"', towns)
    page_check(g, "bilietupasaulis.lt", "https://www.bilietupasaulis.lt/lit/renginiai",
               r'href="([^"]*renginiai/[^"]+)"', towns)
    page_check(g, "pickvibe.lt (Клайпеда)", "https://pickvibe.lt/renginiai-klaipedoje",
               r'href="([^"]*/e/[^"]+)"', towns)
    page_check(g, "pickvibe.lt (Плунге, площадка)",
               "https://pickvibe.lt/en/places/plunges-kulturos-centras-4999/events?page=1",
               r'href="([^"]*/e/[^"]+)"', towns)
    page_check(g, "manobilietas.lt", "https://www.manobilietas.lt/", None, towns)
    page_check(g, "tv3.lt/gaires/renginiai", "https://www.tv3.lt/gaires/renginiai", None, towns)

    # ---------- Автогонки ----------
    g = "Автогонки"
    page_check(g, "lasf.lt", "https://www.lasf.lt/", None,
               ["kalendor", "ralis", "drift", "kros"])
    page_check(g, "lasf.lt/kalendorius", "https://www.lasf.lt/kalendorius", None,
               ["ralis", "drift", "kros"])
    feed_check(g, "driftas.eu (RSS)", "https://driftas.eu/feed/")
    page_check(g, "driftas.eu (события)", "https://driftas.eu/renginiai/",
               r'href="(https?://driftas\.eu/[^"]+)"')
    feed_check(g, "askvilkyciai.lt (RSS)", "https://askvilkyciai.lt/feed/")
    feed_check(g, "batcc.eu (RSS)", "https://batcc.eu/feed/")
    page_check(g, "batcc.eu", "https://batcc.eu/", None, ["Nemuno", "Kaunas", "2027"])
    page_check(g, "nemunoziedas.lt (renginiai)", "https://nemunoziedas.lt/renginiai", None,
               ["2027", "lenktyn", "drift"])
    page_check(g, "lkf.lt (картинг)", "https://www.lkf.lt/", None, ["kalendor", "etapas"])

    # ---------- Итоговый отчёт ----------
    lines = ["# Проверка источников — итог", "",
             "| Группа | Источник | Статус | Комментарий |", "|---|---|---|---|"]
    for grp, name, st, note in results:
        lines.append(f"| {grp} | {name} | {st} | {note} |")
    report = "\n".join(lines)
    print("\n\n" + report)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(report + "\n")
    with open("report.md", "w", encoding="utf-8") as fh:
        fh.write(report + "\n")


if __name__ == "__main__":
    started = time.time()
    main()
    print(f"\nГотово за {time.time() - started:.0f} с")
