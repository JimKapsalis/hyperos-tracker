"""
Fetches Xiaomi, Redmi, POCO, HyperOS & Security Patch news from public RSS feeds.
Zero third-party dependencies.
"""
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
OUTPUT_FILE = ROOT_DIR / "news.json"

FEEDS = [
    ("XiaomiTime", "https://xiaomitime.com/category/updates/feed/"),
    ("XiaomiTime", "https://xiaomitime.com/feed/"),
    ("XiaomiUI", "https://xiaomiui.net/feed/"),
    ("GSMArena", "https://www.gsmarena.com/rss-news-reviews.php3"),
    ("Gizmochina", "https://www.gizmochina.com/feed/"),
]
KEYWORDS = ("hyperos", "xiaomi", "redmi", "poco", "security patch", "android 17", "android 16")
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def clean_text(raw: str, max_len: int = 190) -> str:
    text = re.sub(r"<[^>]+>", " ", raw or "")
    text = html.unescape(text)
    text = re.sub(r"\bThe post\b.*?\bappeared first on\b.*$", "", text, flags=re.I)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > max_len:
        text = text[:max_len].rsplit(" ", 1)[0] + "..."
    return text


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


def parse_xml_lenient(xml_bytes: bytes) -> ET.Element:
    text = xml_bytes.decode("utf-8", errors="replace").lstrip("\ufeff \t\r\n")
    for closing in ("</rss>", "</feed>"):
        idx = text.rfind(closing)
        if idx != -1:
            text = text[: idx + len(closing)]
            break
    return ET.fromstring(text.encode("utf-8"))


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
    if OUTPUT_FILE.exists():
        try:
            data = json.loads(OUTPUT_FILE.read_text(encoding="utf-8"))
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
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=15) as resp:
                root = parse_xml_lenient(resp.read())

            for item in root.findall(".//item"):
                title = clean_text(item.findtext("title") or "", 140)
                link = (item.findtext("link") or "").strip()
                desc = clean_text(item.findtext("description") or "", 190)
                pub = normalize_date(item.findtext("pubDate") or "")
                hay = f"{title} {desc}".lower()
                if not any(k in hay for k in KEYWORDS):
                    continue
                if not link or link in by_url:
                    continue
                by_url[link] = {
                    "title": title,
                    "summary": desc,
                    "source": source,
                    "publishedDate": pub,
                    "url": link,
                    "category": categorize(title, desc),
                }
                added += 1
        except Exception as exc:
            print(f"[update_news] WARNING — skipping {source}: {exc}")

    sorted_articles = sorted(
        by_url.values(),
        key=lambda a: a.get("publishedDate", ""),
        reverse=True,
    )

    store["lastUpdated"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    store["articles"] = sorted_articles[:24]

    OUTPUT_FILE.write_text(json.dumps(store, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"[update_news] Done. Added {added} new articles. Total stored: {len(store['articles'])}.")

    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from build_data_js import rebuild
        rebuild()
    except Exception:
        pass


if __name__ == "__main__":
    main()
