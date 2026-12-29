import email.utils
import html
import json
import re
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
OUTPUT_FILE = ROOT_DIR / "news.json"
BUNDLE_FILE = ROOT_DIR / "data" / "bundle.js"

FEEDS = [
    ("XiaomiTime Updates", "https://xiaomitime.com/category/updates/feed/"),
    ("XiaomiTime", "https://xiaomitime.com/feed/"),
    ("XiaomiUI", "https://xiaomiui.net/feed/"),
    ("Gizmochina", "https://www.gizmochina.com/feed/"),
    ("GSMArena", "https://www.gsmarena.com/rss-news-reviews.php3"),
    ("Android Authority", "https://www.androidauthority.com/feed/"),
]

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

ECOSYSTEM_KEYWORDS = ("hyperos", "xiaomi", "redmi", "poco")
SOFTWARE_KEYWORDS = ("hyperos", "mi pilot", "android 17", "update", "rollout", "os4", "beta", "patch", "firmware")
NON_PHONE_APPLIANCES = ("refrigerator", "body composition scale", "washing machine", "air conditioner", "rice cooker", "vacuum", "dishwasher", "toothbrush", "hair dryer")
MAX_ARTICLES = 18

TAG_RE = re.compile(r"<[^>]+>")
SCRIPT_STYLE_RE = re.compile(r"<(script|style)[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
WP_FOOTER_RE = re.compile(r"\bThe post\b.*?\bappeared first on\b.*$", re.IGNORECASE)
SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")


def clean_text(raw: str, max_len: int = 190, max_sentences: int = 2) -> str:
    text = SCRIPT_STYLE_RE.sub(" ", raw or "")
    text = TAG_RE.sub(" ", text)
    text = html.unescape(text)
    text = WP_FOOTER_RE.sub("", text)
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return ""

    if max_sentences > 0:
        sentences = SENTENCE_SPLIT_RE.split(text)
        text = " ".join(sentences[:max_sentences]).strip()

    if len(text) > max_len:
        text = text[:max_len].rsplit(" ", 1)[0].rstrip(" ,;:-") + "..."
    return text


def normalize_url(url: str) -> str:
    raw = (url or "").strip()
    if not raw:
        return ""
    parsed = urllib.parse.urlsplit(raw)
    clean_query = urllib.parse.urlencode(
        [
            (k, v)
            for k, v in urllib.parse.parse_qsl(parsed.query)
            if not k.lower().startswith("utm_")
        ]
    )
    return urllib.parse.urlunsplit(
        (
            parsed.scheme.lower(),
            parsed.netloc.lower(),
            parsed.path.rstrip("/"),
            clean_query,
            "",
        )
    )


def normalize_title_key(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()


def parse_pub_date(raw_date: str) -> tuple:
    text = (raw_date or "").strip()
    if text:
        try:
            dt = email.utils.parsedate_to_datetime(text)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            dt_utc = dt.astimezone(timezone.utc)
            return dt_utc.timestamp(), dt_utc.strftime("%Y-%m-%d")
        except Exception:
            pass
        iso_match = re.match(r"^(\d{4}-\d{2}-\d{2})", text)
        if iso_match:
            try:
                dt_utc = datetime.strptime(iso_match.group(1), "%Y-%m-%d").replace(tzinfo=timezone.utc)
                return dt_utc.timestamp(), iso_match.group(1)
            except Exception:
                pass
    now = datetime.now(timezone.utc)
    return now.timestamp(), now.strftime("%Y-%m-%d")


def is_relevant(title: str, summary: str) -> bool:
    haystack = f"{title} {summary}".lower()
    has_software = any(k in haystack for k in SOFTWARE_KEYWORDS)
    if any(a in haystack for a in NON_PHONE_APPLIANCES) and not has_software:
        return False
    if any(k in haystack for k in ECOSYSTEM_KEYWORDS):
        return True
    if "android 17" in haystack and any(k in haystack for k in ("update", "rollout", "release", "beta")):
        return True
    return False


def categorize(title: str, summary: str) -> str:
    t = f"{title} {summary}".lower()
    if any(k in t for k in ("mi pilot", "pilot", "beta", "4.1", "internal test")):
        return "Beta"
    if any(k in t for k in ("rollout", "rolling out", "update", "stable", "os4", "hyperos 4", "android 17", "security")):
        return "Rollout"
    return "News"


def load_existing_articles() -> list:
    if OUTPUT_FILE.exists():
        try:
            with OUTPUT_FILE.open("r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict) and isinstance(data.get("articles"), list):
                    return data["articles"]
        except Exception:
            pass
    return []


def parse_xml_lenient(xml_bytes: bytes) -> ET.Element:
    text = xml_bytes.decode("utf-8", errors="replace").lstrip("\ufeff \t\r\n")
    for closing_tag in ("</rss>", "</feed>"):
        idx = text.rfind(closing_tag)
        if idx != -1:
            text = text[: idx + len(closing_tag)]
            break
    return ET.fromstring(text.encode("utf-8"))


def fetch_feed(source: str, url: str) -> list:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=15) as resp:
        xml_bytes = resp.read()

    root = parse_xml_lenient(xml_bytes)
    items = root.findall(".//item")
    if not items:
        items = root.findall(".//{http://www.w3.org/2005/Atom}entry")

    parsed = []
    for item in items:
        title_raw = (
            item.findtext("title")
            or item.findtext("{http://www.w3.org/2005/Atom}title")
            or ""
        )
        link = (item.findtext("link") or "").strip()
        if not link:
            link_el = item.find("{http://www.w3.org/2005/Atom}link")
            if link_el is not None:
                link = (link_el.attrib.get("href") or "").strip()

        desc_raw = (
            item.findtext("description")
            or item.findtext("{http://www.w3.org/2005/Atom}summary")
            or item.findtext("{http://purl.org/rss/1.0/modules/content/}encoded")
            or ""
        )
        pub_raw = (
            item.findtext("pubDate")
            or item.findtext("{http://www.w3.org/2005/Atom}updated")
            or item.findtext("{http://www.w3.org/2005/Atom}published")
            or ""
        )

        title = clean_text(title_raw, max_len=140, max_sentences=0)
        summary = clean_text(desc_raw, max_len=190, max_sentences=2)
        if not title or not link:
            continue
        if not is_relevant(title, summary):
            continue

        ts, pub_date = parse_pub_date(pub_raw)
        clean_source = "XiaomiTime" if source == "XiaomiTime Updates" else source
        parsed.append(
            {
                "_ts": ts,
                "title": title,
                "summary": summary or f"Latest HyperOS and Xiaomi ecosystem coverage from {clean_source}.",
                "source": clean_source,
                "publishedDate": pub_date,
                "url": link,
                "category": categorize(title, summary),
            }
        )
    return parsed


def write_static_bundle():
    BUNDLE_FILE.parent.mkdir(parents=True, exist_ok=True)
    bundle = {}
    for key, fname in (("devices", "devices.json"), ("apps", "apps.json"), ("news", "news.json")):
        p = ROOT_DIR / fname
        if p.exists():
            try:
                bundle[key] = json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                bundle[key] = {}
        else:
            bundle[key] = {}
    js = "window.__XIAOMI_HUB_DATA__ = " + json.dumps(bundle, ensure_ascii=False, separators=(",", ":")) + ";\n"
    BUNDLE_FILE.write_text(js, encoding="utf-8")


def main():
    force = "--force" in sys.argv
    existing_articles = load_existing_articles()
    collected = []
    seen_urls = set()
    seen_titles = set()

    for source, url in FEEDS:
        try:
            feed_items = fetch_feed(source, url)
            print(f"{source}: matched {len(feed_items)} relevant articles.")
            for article in feed_items:
                norm_url = normalize_url(article["url"])
                norm_title = normalize_title_key(article["title"])
                if not norm_url or norm_url in seen_urls or norm_title in seen_titles:
                    continue
                seen_urls.add(norm_url)
                seen_titles.add(norm_title)
                collected.append(article)
        except Exception as e:
            print(f"Skipping {source}: {e}")

    collected.sort(key=lambda a: a["_ts"], reverse=True)
    final_articles = []
    for a in collected[:MAX_ARTICLES]:
        a.pop("_ts", None)
        final_articles.append(a)

    if not final_articles:
        final_articles = existing_articles[:MAX_ARTICLES]
        print("Warning: no fresh articles fetched; preserved existing articles.")

    old_snap = json.dumps(existing_articles, sort_keys=True, ensure_ascii=False)
    new_snap = json.dumps(final_articles, sort_keys=True, ensure_ascii=False)
    if old_snap == new_snap and OUTPUT_FILE.exists() and not force:
        print(f"No new HyperOS news articles detected ({len(final_articles)} cached). Skipping write.")
        if not BUNDLE_FILE.exists():
            write_static_bundle()
        return

    payload = {
        "lastUpdated": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "articles": final_articles,
    }

    with OUTPUT_FILE.open("w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)
        f.write("\n")

    write_static_bundle()
    print(f"Saved {len(payload['articles'])} HyperOS news articles.")


if __name__ == "__main__":
    main()
