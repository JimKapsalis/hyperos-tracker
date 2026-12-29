"""
Fetches Xiaomi, Redmi, POCO, HyperOS & Security Patch news from public RSS feeds.
Zero third-party dependencies.
"""
import html
import json
import os
import re
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

OUTPUT_FILE = "news.json"
FEEDS = [
    ("XiaomiTime", "https://xiaomitime.com/feed/"),
    ("GSMArena", "https://www.gsmarena.com/rss-news-reviews.php3"),
    ("Gizmochina", "https://www.gizmochina.com/feed/"),
]
KEYWORDS = ("hyperos", "xiaomi", "redmi", "poco", "security patch", "android 17", "android 16")


def clean_text(raw: str, max_len: int = 190) -> str:
    text = re.sub(r"<[^>]+>", " ", raw or "")
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > max_len:
        text = text[:max_len].rsplit(" ", 1)[0] + "..."
    return text


def categorize(title: str, desc: str) -> str:
    t = f"{title} {desc}".lower()
    if "security patch" in t or "security update" in t:
        return "Security"
    if "beta" in t or "4.1" in t or "pilot" in t:
        return "Beta"
    if "rollout" in t or "update" in t or "stable" in t:
        return "Rollout"
    return "News"


def load_existing() -> dict:
    if os.path.exists(OUTPUT_FILE):
        try:
            with open(OUTPUT_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return data
        except Exception:
            pass
    return {"lastUpdated": "", "articles": []}


def main():
    store = load_existing()
    by_url = {a.get("url"): a for a in store.get("articles", []) if a.get("url")}
    added = 0

    for source, url in FEEDS:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "XiaomiUpdatesHub/2.0"})
            with urllib.request.urlopen(req, timeout=18) as resp:
                root = ET.fromstring(resp.read())

            for item in root.findall(".//item"):
                title = clean_text(item.findtext("title") or "", 140)
                link = (item.findtext("link") or "").strip()
                desc = clean_text(item.findtext("description") or "", 190)
                pub = (item.findtext("pubDate") or "").strip()
                hay = f"{title} {desc}".lower()
                if not any(k in hay for k in KEYWORDS):
                    continue
                if not link or link in by_url:
                    continue
                by_url[link] = {
                    "title": title,
                    "summary": desc,
                    "source": source,
                    "publishedDate": pub[:16] if pub else datetime.now(timezone.utc).strftime("%Y-%m-%d"),
                    "url": link,
                    "category": categorize(title, desc),
                }
                added += 1
        except Exception as exc:
            print(f"[update_news] WARNING — skipping {source}: {exc}")

    store["lastUpdated"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    store["articles"] = list(by_url.values())[:24]

    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(store, f, indent=2, ensure_ascii=False)

    print(f"[update_news] Done. Added {added} new articles. Total stored: {len(store['articles'])}.")

    try:
        from build_data_js import rebuild
        rebuild()
    except Exception:
        pass


if __name__ == "__main__":
    main()
