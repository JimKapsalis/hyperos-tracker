"""
Tracks newly released Xiaomi / HyperOS System App APK updates from
https://t.me/s/MiuiSystemUpdater (public web preview, no login/API key needed).
Zero third-party dependencies.
"""
import html
import json
import os
import re
import urllib.request
from datetime import datetime, timezone

OUTPUT_FILE = "apps.json"
TG_APPS_URL = "https://t.me/s/MiuiSystemUpdater"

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


def fetch_text(url: str, timeout: int = 25) -> str:
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def strip_tags(s: str) -> str:
    s = re.sub(r"<br\s*/?>", "\n", s, flags=re.IGNORECASE)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    return re.sub(r"[ \t]+", " ", s).strip()


def parse_apps(page_html: str) -> list:
    parts = re.split(r'(?=<div class="tgme_widget_message_wrap)', page_html)
    results = []
    for chunk in parts:
        post_m = re.search(r'data-post="([^"]+)"', chunk)
        post_url = f"https://t.me/{post_m.group(1)}" if post_m else ""
        dt_m = re.search(r'<time[^>]+datetime="([^"]+)"', chunk)
        date_str = dt_m.group(1)[:10] if dt_m else datetime.now(timezone.utc).strftime("%Y-%m-%d")

        # Extract attached APK filename & size if present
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

        # Identify app name & branch
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        headline = lines[0] if lines else apk_file
        # Strip emojis/symbols from start
        clean_headline = re.sub(r"^[^A-Za-z0-9]+", "", headline).strip()

        am = APP_NAME_RE.search(clean_headline)
        app_name = am.group(1).strip() if am else apk_file.split("_")[0].split("-")[0].replace(".apk", "").strip()
        if not app_name or len(app_name) < 2 or "launching" in app_name.lower():
            continue

        branch = am.group(2).strip() if (am and am.group(2)) else ""
        if not branch:
            if "global" in (text + apk_file).lower():
                branch = "Global"
            elif "pad" in (text + apk_file).lower():
                branch = "Pad"
            elif "china" in text.lower() or "🇨🇳" in text:
                branch = "China"
            else:
                branch = "Global"

        if "hyperos 4" in text.lower():
            os_target = "HyperOS 4"
        elif "hyperos 3.1" in text.lower():
            os_target = "HyperOS 3.1"
        elif "hyperos 3" in text.lower():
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


def load_existing() -> dict:
    if os.path.exists(OUTPUT_FILE):
        try:
            with open(OUTPUT_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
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

    added = 0
    try:
        raw = fetch_text(TG_APPS_URL)
        parsed = parse_apps(raw)
        print(f"[update_apps] Parsed {len(parsed)} APK entries from @MiuiSystemUpdater")
        for item in parsed:
            key = f"{item['appName'].lower()}|{item['version']}"
            if key not in by_key:
                by_key[key] = item
                added += 1
    except Exception as exc:
        print(f"[update_apps] WARNING — fetch failed: {exc}")

    sorted_apps = sorted(
        by_key.values(),
        key=lambda x: (x.get("date", ""), x.get("appName", "")),
        reverse=True,
    )

    store["lastUpdated"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    store["apps"] = sorted_apps[:120]

    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(store, f, indent=2, ensure_ascii=False)

    print(f"[update_apps] Done. Added {added} new APKs. Total stored: {len(store['apps'])}.")

    try:
        from build_data_js import rebuild
        rebuild()
    except Exception:
        pass


if __name__ == "__main__":
    main()
