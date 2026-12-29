"""
Fetches Xiaomi, Redmi, POCO HyperOS software update news, changelogs,
security patch details, and "What's new" feature highlights from public RSS feeds.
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
    ("XiaomiUI", "https://xiaomiui.net/category/hyperos/feed/"),
    ("XiaomiTime", "https://xiaomitime.com/feed/"),
    ("XiaomiUI", "https://xiaomiui.net/feed/"),
    ("GSMArena", "https://www.gsmarena.com/rss-news-reviews.php3"),
    ("Gizmochina", "https://www.gizmochina.com/feed/"),
]

ECOSYSTEM_KEYWORDS = ("hyperos", "xiaomi", "redmi", "poco", "miui")
UPDATE_KEYWORDS = (
    "hyperos",
    "update",
    "rollout",
    "changelog",
    "security patch",
    "security update",
    "beta",
    "mi pilot",
    "android 17",
    "android 16",
    "os4",
    "os3",
    "eol",
    "eos",
    "bug",
    "fix",
    "feature",
    "firmware",
    "ota",
    "system app",
    "launcher",
    "updater",
)
EXCLUDED_KEYWORDS = (
    "harmonyos",
    "one ui",
    "coloros",
    "oxygenos",
    "refrigerator",
    "body composition scale",
    "wireless mic",
    "power bank",
    "smart speaker",
    "vacuum",
    "air fryer",
    "washing machine",
    "could reach 1000 usd",
    "runs macos",
)

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def clean_text(raw: str, max_len: int = 210) -> str:
    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw or "", flags=re.I | re.S)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    text = re.sub(r"\bThe post\b.*?\bappeared first on\b.*$", "", text, flags=re.I)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > max_len:
        text = text[:max_len].rsplit(" ", 1)[0].rstrip(" ,;:-") + "..."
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


def is_update_article(title: str, desc: str) -> bool:
    hay = f"{title} {desc}".lower()
    if any(ex in hay for ex in EXCLUDED_KEYWORDS):
        return False
    has_brand = any(k in hay for k in ECOSYSTEM_KEYWORDS)
    has_update = any(k in hay for k in UPDATE_KEYWORDS)
    return has_brand and has_update


def categorize(title: str, desc: str) -> str:
    t = f"{title} {desc}".lower()
    if "changelog" in t or "what's new" in t or "new features" in t or "soft light glass" in t:
        return "Changelog"
    if "security patch" in t or "security update" in t or "rce" in t or "cve" in t:
        return "Security"
    if "beta" in t or "4.1" in t or "pilot" in t or "testing" in t:
        return "Beta"
    if "rollout" in t or "update" in t or "stable" in t or "eol" in t or "eos" in t:
        return "Rollout"
    return "Update"


def extract_highlights(content_html: str, desc_html: str) -> list:
    """Extract 2–3 concise 'What this update brings' bullet points from article HTML."""
    highlights = []
    seen = set()

    # 1. Prefer substantive <li> changelog / feature items
    for raw_li in re.findall(r"<li[^>]*>(.*?)</li>", content_html or "", flags=re.I | re.S):
        txt = clean_text(raw_li, 175)
        if len(txt) < 35:
            continue
        # Skip plain device name lists or boilerplate navigation items
        if txt.count(" ") < 5:
            continue
        if re.match(r"^(?:Table of Contents|Related|Read also|Source|Image|Credit)", txt, re.I):
            continue
        key = txt.lower()[:45]
        if key not in seen:
            seen.add(key)
            highlights.append(txt)
        if len(highlights) >= 3:
            return highlights

    # 2. Fallback to informative <h2> / <h3> section headings describing what's included
    for raw_h in re.findall(r"<h[23][^>]*>(.*?)</h[23]>", content_html or "", flags=re.I | re.S):
        txt = clean_text(raw_h, 130)
        if len(txt) < 18 or len(txt) > 120:
            continue
        if re.search(r"(?i)table of contents|full list|30 second|conclusion|faq|comments|leave a reply", txt):
            continue
        txt = re.sub(r"^\d+\.\s*", "", txt)
        key = txt.lower()[:40]
        if key not in seen:
            seen.add(key)
            highlights.append(txt)
        if len(highlights) >= 3:
            return highlights

    return highlights


def main():
    by_url = {}
    seen_titles = set()

    for source, url in FEEDS:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=15) as resp:
                root = parse_xml_lenient(resp.read())

            for item in root.findall(".//item"):
                title = clean_text(item.findtext("title") or "", 145)
                link = (item.findtext("link") or "").strip()
                desc_raw = item.findtext("description") or ""
                content_raw = item.findtext("{http://purl.org/rss/1.0/modules/content/}encoded") or ""
                desc = clean_text(desc_raw, 210)
                pub = normalize_date(item.findtext("pubDate") or "")

                if not title or not link:
                    continue
                if pub < "2026-01-01":
                    continue
                if not is_update_article(title, desc):
                    continue

                norm_title = re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()
                if link in by_url or norm_title in seen_titles:
                    continue

                highlights = extract_highlights(content_raw, desc_raw)
                seen_titles.add(norm_title)
                by_url[link] = {
                    "title": title,
                    "summary": desc,
                    "highlights": highlights,
                    "source": source,
                    "publishedDate": pub,
                    "url": link,
                    "category": categorize(title, desc),
                }
        except Exception as exc:
            print(f"[update_news] WARNING — skipping {source}: {exc}")

    sorted_articles = sorted(
        by_url.values(),
        key=lambda a: (a.get("publishedDate", ""), 1 if a.get("highlights") else 0),
        reverse=True,
    )

    payload = {
        "lastUpdated": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "articles": sorted_articles[:20],
    }

    OUTPUT_FILE.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    with_hl = sum(1 for a in payload["articles"] if a.get("highlights"))
    print(f"[update_news] Done. Saved {len(payload['articles'])} update-focused articles ({with_hl} with What's New highlights).")

    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from build_data_js import rebuild
        rebuild()
    except Exception:
        pass


if __name__ == "__main__":
    main()
