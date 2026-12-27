import os
import urllib.request
import urllib.parse
import socket
import ssl
import time
import json
import base64
import statistics
import concurrent.futures
from collections import defaultdict

# Источники по категориям
SOURCES = {
    "all": [
        "https://githubusercontent.com",
        "https://githubusercontent.com",
        "https://githubusercontent.com",
        "https://githubusercontent.com",
        "https://githubusercontent.com"
    ],
    "ru_white": [
        "https://githubusercontent.com",
        "https://githubusercontent.com"
    ]
}

COUNTRIES = {
    "DE": "🇩🇪 Германия", "NL": "🇳🇱 Нидерланды", "FI": "🇫🇮 Финляндия",
    "SE": "🇸🇪 Швеция", "US": "🇺🇸 США", "GB": "🇬🇧 Великобритания",
    "FR": "🇫🇷 Франция", "PL": "🇵🇱 Польша", "LV": "🇱🇻 Латвия",
    "LT": "🇱🇹 Литва", "EE": "🇪🇪 Эстония", "TR": "🇹🇷 Турция",
    "KZ": "🇰🇿 Казахстан", "JP": "🇯🇵 Япония", "SG": "🇸🇬 Сингапур",
    "CA": "🇨🇦 Канада", "CH": "🇨🇭 Швейцария", "AT": "🇦🇹 Австрия",
    "CZ": "🇨🇿 Чехия", "NO": "🇳🇴 Норвегия", "IT": "🇮🇹 Италия",
    "ES": "🇪🇸 Испания", "RO": "🇷🇴 Румыния", "BG": "🇧🇬 Болгария",
    "UA": "🇺🇦 Украина", "HK": "🇭🇰 Гонконг", "KR": "🇰🇷 Южная Корея",
    "AE": "🇦🇪 ОАЭ", "IN": "🇮🇳 Индия", "BR": "🇧🇷 Бразилия"
}

def fetch_lines(url):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read().decode("utf-8", errors="ignore").strip()
            if "vless://" not in raw:
                try:
                    raw = base64.b64decode(raw + "==").decode("utf-8", errors="ignore")
                except Exception:
                    pass
            return [line.strip() for line in raw.splitlines() if line.strip().startswith("vless://")]
    except Exception:
        return []

def measure_real_ping(link):
    """Делает 3 реальных замера (TCP + проверка TLS-рукопожатия) и возвращает медианный пинг."""
    try:
        parsed = urllib.parse.urlparse(link)
        host = parsed.hostname
        port = parsed.port or 443
        query = urllib.parse.parse_qs(parsed.query)
        security = query.get("security", [""])[0].lower()
        sni = query.get("sni", [host])[0]

        if not host:
            return None

        ip = socket.gethostbyname(host)
        pings = []

        # Делаем 3 замера для точного среднего/медианного пинга
        for attempt in range(3):
            t0 = time.perf_counter()
            sock = socket.create_connection((ip, port), timeout=2.5)
            # Если используется TLS или Reality — проверяем реальное TLS-рукопожатие на первой попытке
            if attempt == 0 and security in ("tls", "reality") and sni:
                ctx = ssl.create_default_context()
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE
                with ctx.wrap_socket(sock, server_hostname=sni) as ssock:
                    pass
            else:
                sock.close()
            ms = int((time.perf_counter() - t0) * 1000)
            pings.append(ms)

        real_ms = int(statistics.median(pings))
        is_reality = (security == "reality")
        return (real_ms, ip, link, is_reality)
    except Exception:
        return None

def get_countries_batch(ips):
    ip_to_country = {}
    unique_ips = list(set(ips))
    for i in range(0, len(unique_ips), 100):
        chunk = unique_ips[i:i+100]
        try:
            data = json.dumps(chunk).encode("utf-8")
            req = urllib.request.Request(
                "http://ip-api.com",
                data=data,
                headers={"Content-Type": "application/json"}
            )
            with urllib.request.urlopen(req, timeout=15) as resp:
                results = json.loads(resp.read().decode("utf-8"))
                for item in results:
                    if item.get("status") != "success":
                        continue
                    code = item.get("countryCode", "")
                    name = COUNTRIES.get(code)
                    if not name:
                        eng_name = item.get("country", "Неизвестно")
                        name = f"🌍 {eng_name}" if code else "🌐 Другая страна"
                    ip_to_country[item["query"]] = name
        except Exception:
            pass
    return ip_to_country

def build_diverse_30(items, ip_map, filename):
    """Отбирает ровно 30 самых быстрых серверов равномерно из разных стран и пишет в файл."""
    items_sorted = sorted(items, key=lambda x: x[0])
    by_country = defaultdict(list)

    for ping_ms, ip, link, _ in items_sorted:
        country_label = ip_map.get(ip, "🌐 Другая страна")
        base_link = link.split("#")[0]
        by_country[country_label].append((ping_ms, base_link))

    final_links = []
    country_counts = defaultdict(int)
    countries_list = list(by_country.keys())

    while len(final_links) < 30 and any(by_country.values()):
        for c in countries_list:
            if by_country[c] and len(final_links) < 30:
                ping_ms, base_link = by_country[c].pop(0)
                country_counts[c] += 1
                num = country_counts[c]
                tag = urllib.parse.quote(f"{c} #{num} ({ping_ms}ms)")
                final_links.append(f"{base_link}#{tag}")

    with open(filename, "w", encoding="utf-8") as f:
        f.write("\n".join(final_links))
    print(f"[{filename}] Сохранено {len(final_links)} серверов из {len(country_counts)} стран.")

def main():
    os.makedirs("subs", exist_ok=True)

    # 1. Собираем общий пул и пул под белые списки РФ
    all_raw = set()
    for src in SOURCES["all"]:
        all_raw.update(fetch_lines(src))

    ru_raw = set()
    for src in SOURCES["ru_white"]:
        ru_raw.update(fetch_lines(src))

    print(f"Всего VLESS-ссылок на проверку: {len(all_raw)}")

    # Проверяем пинг и TLS в 80 потоков
    alive_all = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=80) as executor:
        for res in executor.map(measure_real_ping, all_raw):
            if res:
                alive_all.append(res)
                if len(alive_all) >= 350:  # Набираем 350 живых с валидным TLS
                    break

    alive_ru = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=80) as executor:
        for res in executor.map(measure_real_ping, ru_raw):
            if res:
                alive_ru.append(res)
                if len(alive_ru) >= 200:
                    break

    all_ips = [x[1] for x in alive_all] + [x[1] for x in alive_ru]
    ip_map = get_countries_batch(all_ips)

    # Генерируем 3 отдельных файла подписок по 30 серверов разных стран
    build_diverse_30(alive_all, ip_map, "subs/all_30.txt")

    alive_reality = [x for x in alive_all if x[3]]
    build_diverse_30(alive_reality, ip_map, "subs/reality_30.txt")

    build_diverse_30(alive_ru, ip_map, "subs/ru_white_30.txt")

if __name__ == "__main__":
    main()
