"""
Tracks newly released Xiaomi / HyperOS System App APK updates from:
  1. https://t.me/s/MiuiSystemUpdater (Telegram live feed — works seamlessly on GitHub Actions)
  2. Verified APKMirror Xiaomi system app RSS feeds (always available fallback/enrichment)
Zero third-party dependencies.
"""
import concurrent.futures
import email.utils
import html
import json
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
OUTPUT_FILE = ROOT_DIR / "apps.json"
TG_APPS_URL = "https://t.me/s/MiuiSystemUpdater"

APKMIRROR_FEEDS = [
    ("Xiaomi Inc.", "https://www.apkmirror.com/apk/xiaomi-inc/feed/"),
    ("System Launcher", "https://www.apkmirror.com/apk/xiaomi-inc/miui-launcher/feed/"),
    ("POCO Launcher", "https://www.apkmirror.com/apk/xiaomi-inc/poco-launcher/feed/"),
    ("System UI Plugin", "https://www.apkmirror.com/apk/xiaomi-inc/systemui-controls/feed/"),
    ("Security", "https://www.apkmirror.com/apk/xiaomi-inc/miui-security/feed/"),
    ("Gallery", "https://www.apkmirror.com/apk/xiaomi-inc/miui-gallery/feed/"),
    ("File Manager", "https://www.apkmirror.com/apk/xiaomi-inc/file-manager/feed/"),
    ("App Vault", "https://www.apkmirror.com/apk/xiaomi-inc/app-vault/feed/"),
    ("Mi Settings", "https://www.apkmirror.com/apk/xiaomi-inc/mi-settings/feed/"),
    ("Interconnect", "https://www.apkmirror.com/apk/xiaomi-inc/mi-connect-service/feed/"),
    ("Mi AI Engine", "https://www.apkmirror.com/apk/xiaomi-inc/mi-ai-engine/feed/"),
    ("Wallpaper", "https://www.apkmirror.com/apk/xiaomi-inc/wallpaper/feed/"),
    ("Always-On Display", "https://www.apkmirror.com/apk/xiaomi-inc/always-on-mode/feed/"),
    ("Xiaomi Community", "https://www.apkmirror.com/apk/xiaomi-inc/mi-community/feed/"),
]

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}

APP_NAME_RE = re.compile(
    r"^(?:HyperOS(?:\s+[0-9.]+)?\s+)?(.+?)\s+Update(?:\s*\[(Global|China|India|EEA|Pad)\])?",
    re.IGNORECASE,
)


def fetch_text(url: str, timeout: int = 15) -> str:
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def strip_tags(s: str) -> str:
    s = re.sub(r"<br\s*/?>", "\n", s, flags=re.IGNORECASE)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    return re.sub(r"[ \t]+", " ", s).strip()


def normalize_date(raw: str) -> str:
    text = (raw or "").strip()
    m = re.match(r"^(\d{4}-\d{2}-\d{2})", text)
    if m:
        return m.group(1)
    try:
        dt = email.utils.parsedate_to_datetime(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).strftime("%Y-%m-%d")
    except Exception:
        return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def parse_tg_apps(page_html: str) -> list:
    parts = re.split(r'(?=<div class="tgme_widget_message_wrap)', page_html)
    results = []
    for chunk in parts:
        post_m = re.search(r'data-post="([^"]+)"', chunk)
        post_url = f"https://t.me/{post_m.group(1)}" if post_m else ""
        dt_m = re.search(r'<time[^>]+datetime="([^"]+)"', chunk)
        date_str = dt_m.group(1)[:10] if dt_m else datetime.now(timezone.utc).strftime("%Y-%m-%d")

        doc_title_m = re.search(r'tgme_widget_message_document_title[^>]*>([^<]+)', chunk)
        doc_size_m = re.search(r'tgme_widget_message_document_extra[^>]*>([^<]+)', chunk)
        apk_file = html.unescape(doc_title_m.group(1)).strip() if doc_title_m else ""
        size = html.unescape(doc_size_m.group(1)).strip() if doc_size_m else ""

        txt_m = re.search(
            r'<div class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>',
            chunk,
            flags=re.DOTALL,
        )
        text = strip_tags(txt_m.group(1)) if txt_m else ""
        if ".apk" not in apk_file.lower() and "update" not in text.lower():
            continue

        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        headline = lines[0] if lines else apk_file
        clean_headline = re.sub(r"^[^A-Za-z0-9]+", "", headline).strip()

        am = APP_NAME_RE.search(clean_headline)
        app_name = am.group(1).strip() if am else apk_file.split("_")[0].split("-")[0].replace(".apk", "").strip()
        if not app_name or len(app_name) < 2 or "launching" in app_name.lower():
            continue

        branch = am.group(2).strip() if (am and am.group(2)) else ""
        if not branch:
            low = (text + apk_file).lower()
            if "global" in low:
                branch = "Global"
            elif "pad" in low:
                branch = "Pad"
            elif "china" in low:
                branch = "China"
            else:
                branch = "Global"

        low_t = text.lower()
        if "hyperos 4" in low_t:
            os_target = "HyperOS 4"
        elif "hyperos 3.1" in low_t:
            os_target = "HyperOS 3.1"
        elif "hyperos 3" in low_t:
            os_target = "HyperOS 3"
        else:
            os_target = "HyperOS"

        ver_m = re.search(r"(?:Version:\s*|v)((?:RELEASE-|DEV-)?[0-9][A-Za-z0-9._-]+)", text, re.I)
        if ver_m:
            version = ver_m.group(1).rstrip(".")
        elif apk_file:
            fm = re.search(r"((?:RELEASE-|DEV-|V)?\d[A-Za-z0-9._-]+)\.apk", apk_file, re.I)
            version = fm.group(1) if fm else apk_file.replace(".apk", "")
        else:
            continue

        results.append({
            "appName": app_name,
            "version": version,
            "fileName": apk_file,
            "osTarget": os_target,
            "branch": branch,
            "size": size,
            "date": date_str,
            "url": post_url,
            "source": "@MiuiSystemUpdater",
        })
    return results


def fetch_apkmirror_feed(item_tuple: tuple) -> list:
    label, url = item_tuple
    items = []
    try:
        raw = fetch_text(url, timeout=12).lstrip("\ufeff \t\r\n")
        idx = raw.rfind("</rss>")
        if idx != -1:
            raw = raw[: idx + 6]
        root = ET.fromstring(raw.encode("utf-8"))
        for item in root.findall(".//item"):
            raw_title = html.unescape((item.findtext("title") or "").strip())
            link = (item.findtext("link") or "").strip()
            pub_date = normalize_date(item.findtext("pubDate") or "")
            cleaned = re.sub(r"\s+by\s+Xiaomi.*$", "", raw_title, flags=re.I).strip()
            m = re.search(r"\s+((?:RELEASE|ALPHA|BETA|DEV|V)?[-_]?\d+(?:[.\-_][A-Za-z0-9]+)+(?:\s*\([^)]+\))?)$", cleaned, re.I)
            if not m:
                continue
            app_name = cleaned[: m.start()].strip(" -–|:")
            version = m.group(1).strip()
            if not app_name or not version:
                continue
            up = version.upper()
            branch = "Alpha" if "ALPHA" in up else ("Beta" if "BETA" in up else "Global")
            items.append({
                "appName": app_name,
                "version": version,
                "fileName": "",
                "osTarget": "HyperOS 4" if pub_date >= "2026-10-01" else "HyperOS",
                "branch": branch,
                "size": "",
                "date": pub_date,
                "url": link,
                "source": "APKMirror",
            })
    except Exception:
        pass
    return items


def load_existing() -> dict:
    if OUTPUT_FILE.exists():
        try:
            data = json.loads(OUTPUT_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {"lastUpdated": "", "apps": []}


def main():
    store = load_existing()
    by_key = {}
    for a in store.get("apps", []):
        key = f"{a.get('appName', '').lower()}|{a.get('version', '')}"
        by_key[key] = a

    collected = []
    try:
        raw = fetch_text(TG_APPS_URL)
        parsed = parse_tg_apps(raw)
        print(f"[update_apps] Parsed {len(parsed)} APK entries from @MiuiSystemUpdater")
        collected.extend(parsed)
    except Exception as exc:
        print(f"[update_apps] WARNING — Telegram fetch failed: {exc}")

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        for res in pool.map(fetch_apkmirror_feed, APKMIRROR_FEEDS):
            collected.extend(res)

    added = 0
    for item in collected:
        key = f"{item['appName'].lower()}|{item['version']}"
        if key not in by_key:
            by_key[key] = item
            added += 1

    sorted_apps = sorted(
        by_key.values(),
        key=lambda x: (x.get("date", ""), x.get("appName", "")),
        reverse=True,
    )

    store["lastUpdated"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    store["apps"] = sorted_apps[:150]

    OUTPUT_FILE.write_text(json.dumps(store, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"[update_apps] Done. Added {added} new APKs. Total stored: {len(store['apps'])}.")

    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from build_data_js import rebuild
        rebuild()
    except Exception:
        pass


if __name__ == "__main__":
    main()
