import html
import json
import re
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

FEEDS = [
    ("XiaomiTime", "https://xiaomitime.com/feed/"),
    ("GSMArena", "https://www.gsmarena.com/rss-news-reviews.php3"),
    ("Gizmochina", "https://www.gizmochina.com/feed/"),
]

KEYWORDS = ("hyperos", "xiaomi", "redmi", "poco", "android 17")
OUTPUT_FILE = "news.json"

def clean_text(raw: str, max_len: int = 180) -> str:
    text = re.sub(r"<[^>]+>", " ", raw or "")
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > max_len:
        text = text[:max_len].rsplit(" ", 1)[0] + "..."
    return text

def categorize(title: str) -> str:
    t = title.lower()
    if "beta" in t or "4.1" in t or "pilot" in t:
        return "Beta"
    if "rollout" in t or "update" in t or "stable" in t:
        return "Rollout"
    return "News"

def main():
    articles = []
    seen_urls = set()

    for source, url in FEEDS:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "HyperOS4-NewsBot/1.0"})
            with urllib.request.urlopen(req, timeout=15) as resp:
                root = ET.fromstring(resp.read())

            for item in root.findall(".//item"):
                title = clean_text(item.findtext("title") or "", 140)
                link = (item.findtext("link") or "").strip()
                desc = clean_text(item.findtext("description") or "", 180)
                pub = (item.findtext("pubDate") or "").strip()

                haystack = f"{title} {desc}".lower()
                if not any(k in haystack for k in KEYWORDS):
                    continue
                if not link or link in seen_urls:
                    continue

                seen_urls.add(link)
                articles.append({
                    "title": title,
                    "summary": desc,
                    "source": source,
                    "publishedDate": pub[:16] if pub else datetime.now(timezone.utc).strftime("%Y-%m-%d"),
                    "url": link,
                    "category": categorize(title),
                })
        except Exception as e:
            print(f"Skipping {source}: {e}")

    payload = {
        "lastUpdated": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "articles": articles[:18],
    }

    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)

    print(f"Saved {len(payload['articles'])} HyperOS news articles.")

if __name__ == "__main__":
    main()
