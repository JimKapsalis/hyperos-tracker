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
BUNDLE_FILE = ROOT_DIR / "data" / "bundle.js"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

# Verified APKMirror RSS feeds for Xiaomi / HyperOS system apps
APKMIRROR_FEEDS = [
    ("All Xiaomi Inc.", "https://www.apkmirror.com/apk/xiaomi-inc/feed/", ""),
    ("Xiaomi Publisher", "https://www.apkmirror.com/apk/xiaomi/feed/", ""),
    ("System Launcher", "https://www.apkmirror.com/apk/xiaomi-inc/miui-launcher/feed/", "com.miui.home"),
    ("POCO Launcher", "https://www.apkmirror.com/apk/xiaomi-inc/poco-launcher/feed/", "com.mi.android.globallauncher"),
    ("System UI Plugin", "https://www.apkmirror.com/apk/xiaomi-inc/systemui-controls/feed/", "miui.systemui.plugin"),
    ("Security", "https://www.apkmirror.com/apk/xiaomi-inc/miui-security/feed/", "com.miui.securitycenter"),
    ("Gallery", "https://www.apkmirror.com/apk/xiaomi-inc/miui-gallery/feed/", "com.miui.gallery"),
    ("File Manager", "https://www.apkmirror.com/apk/xiaomi-inc/file-manager/feed/", "com.mi.android.globalFileexplorer"),
    ("App Vault", "https://www.apkmirror.com/apk/xiaomi-inc/app-vault/feed/", "com.mi.globalminusscreen"),
    ("Mi Settings", "https://www.apkmirror.com/apk/xiaomi-inc/mi-settings/feed/", "com.xiaomi.misettings"),
    ("Interconnect", "https://www.apkmirror.com/apk/xiaomi-inc/mi-connect-service/feed/", "com.xiaomi.mi_connect_service"),
    ("Mi AI Engine", "https://www.apkmirror.com/apk/xiaomi-inc/mi-ai-engine/feed/", "com.xiaomi.aicr"),
    ("Wallpaper", "https://www.apkmirror.com/apk/xiaomi-inc/wallpaper/feed/", "com.miui.miwallpaper"),
    ("Always-On Display", "https://www.apkmirror.com/apk/xiaomi-inc/always-on-mode/feed/", "com.miui.aod"),
    ("Xiaomi Community", "https://www.apkmirror.com/apk/xiaomi-inc/mi-community/feed/", "com.mi.global.bbs"),
    ("Weather", "https://www.apkmirror.com/apk/xiaomi-inc/miui-weather/feed/", "com.miui.weather2"),
    ("Notes", "https://www.apkmirror.com/apk/xiaomi-inc/miui-notes/feed/", "com.miui.notes"),
    ("Calendar", "https://www.apkmirror.com/apk/xiaomi-inc/mi-calendar/feed/", "com.xiaomi.calendar"),
    ("Calculator", "https://www.apkmirror.com/apk/xiaomi-inc/miui-calculator/feed/", "com.miui.calculator"),
    ("Cleaner", "https://www.apkmirror.com/apk/xiaomi-inc/miui-cleaner/feed/", "com.miui.cleanmaster"),
    ("GetApps", "https://www.apkmirror.com/apk/xiaomi-inc/getapps/feed/", "com.xiaomi.mipicks"),
]

# Public Telegram web preview feeds (works cleanly on GitHub Actions Linux runners; fails softly if blocked locally)
TELEGRAM_CHANNELS = [
    ("HyperOS Firmware TG", "https://t.me/s/hyperosfirmware"),
    ("HyperOS App Updates TG", "https://t.me/s/HyperOSAppUpdates"),
    ("MIUI System Updates TG", "https://t.me/s/MIUISystemUpdates"),
]

KNOWN_PACKAGES = {
    "launcher": "com.miui.home",
    "system launcher": "com.miui.home",
    "poco launcher": "com.mi.android.globallauncher",
    "system ui": "miui.systemui.plugin",
    "systemui": "miui.systemui.plugin",
    "control center": "miui.systemui.plugin",
    "security": "com.miui.securitycenter",
    "gallery editor": "com.miui.mediaeditor",
    "gallery": "com.miui.gallery",
    "file manager": "com.mi.android.globalFileexplorer",
    "app vault": "com.mi.globalminusscreen",
    "mi settings": "com.xiaomi.misettings",
    "settings": "com.xiaomi.misettings",
    "interconnect": "com.xiaomi.mi_connect_service",
    "mi connect": "com.xiaomi.mi_connect_service",
    "mi ai engine": "com.xiaomi.aicr",
    "hyperai": "com.xiaomi.aicr",
    "mi ai translate": "com.xiaomi.aiasst.service",
    "wallpaper": "com.miui.miwallpaper",
    "always-on": "com.miui.aod",
    "always on": "com.miui.aod",
    "community": "com.mi.global.bbs",
    "weather": "com.miui.weather2",
    "notes": "com.miui.notes",
    "calendar": "com.xiaomi.calendar",
    "clock": "com.android.deskclock",
    "calculator": "com.miui.calculator",
    "cleaner": "com.miui.cleanmaster",
    "getapps": "com.xiaomi.mipicks",
    "scanner": "com.xiaomi.scanner",
    "music": "com.miui.player",
    "rear display": "com.xiaomi.subscreencenter",
    "earphones": "com.mi.earphone",
    "themes": "com.android.thememanager",
    "recorder": "com.android.soundrecorder",
    "screen recorder": "com.miui.screenrecorder",
}

MAX_APPS = 400
TAG_RE = re.compile(r"<[^>]+>")


def fetch_url(url: str, timeout: int = 12) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def parse_xml_lenient(xml_bytes: bytes) -> ET.Element:
    text = xml_bytes.decode("utf-8", errors="replace").lstrip("\ufeff \t\r\n")
    for closing_tag in ("</rss>", "</feed>"):
        idx = text.rfind(closing_tag)
        if idx != -1:
            text = text[: idx + len(closing_tag)]
            break
    return ET.fromstring(text.encode("utf-8"))


def normalize_date(raw_date: str) -> str:
    text = (raw_date or "").strip()
    if not text:
        return datetime.now(timezone.utc).strftime("%Y-%m-%d")
    iso_m = re.match(r"^(\d{4}-\d{2}-\d{2})", text)
    if iso_m:
        return iso_m.group(1)
    try:
        dt = email.utils.parsedate_to_datetime(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).strftime("%Y-%m-%d")
    except Exception:
        return text[:10]


def infer_package(app_name: str, default_pkg: str = "") -> str:
    if default_pkg:
        return default_pkg
    lower = app_name.lower()
    for key, pkg in KNOWN_PACKAGES.items():
        if key in lower:
            return pkg
    return ""


def detect_branch(text: str) -> str:
    upper = text.upper()
    if "ALPHA" in upper:
        return "Alpha"
    if "BETA" in upper or "DEV" in upper:
        return "Beta"
    if "CHINA" in upper or ".CN" in upper or "-CN" in upper:
        return "China"
    if "GLOBAL" in upper or ".GL" in upper:
        return "Global"
    return "Release"


def parse_apkmirror_title(raw_title: str) -> tuple:
    """Split 'Xiaomi Calendar 18.0.2.8 by Xiaomi Inc.' into (appName, version)."""
    title = html.unescape(raw_title or "").strip()
    title = re.sub(r"\s+by\s+Xiaomi.*$", "", title, flags=re.IGNORECASE).strip()

    # Find version token (e.g., RELEASE-6.01..., ALPHA-..., 18.0.2.8, 16-4.0-4-20261202)
    m = re.search(
        r"\s+((?:RELEASE|ALPHA|BETA|DEV|V)?[-_]?\d+(?:[.\-_][A-Za-z0-9]+)+(?:\s*\([^)]+\))?)$",
        title,
        re.IGNORECASE,
    )
    if m:
        version = m.group(1).strip()
        app_name = title[: m.start()].strip(" -–|:")
        if app_name:
            return app_name, version

    # Fallback: split on first digit sequence
    m2 = re.search(r"\s+(\d[\w.\-+()]*.*)$", title)
    if m2:
        return title[: m2.start()].strip(" -–|:"), m2.group(1).strip()

    return title, ""


def fetch_apkmirror_feed(feed_tuple: tuple) -> list:
    label, url, default_pkg = feed_tuple
    items = []
    try:
        root = parse_xml_lenient(fetch_url(url, timeout=12))
        for item in root.findall(".//item"):
            raw_title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            pub_date = normalize_date(item.findtext("pubDate") or "")
            if not raw_title or not link:
                continue

            app_name, version = parse_apkmirror_title(raw_title)
            if not app_name or not version:
                continue

            items.append(
                {
                    "appName": app_name,
                    "packageName": infer_package(app_name, default_pkg),
                    "version": version,
                    "branch": detect_branch(f"{app_name} {version}"),
                    "size": "",
                    "date": pub_date,
                    "downloadUrl": link,
                    "source": "APKMirror",
                }
            )
    except Exception as e:
        print(f"Skipping APKMirror ({label}): {e}")
    return items


def fetch_telegram_channel(channel_tuple: tuple) -> list:
    source_name, url = channel_tuple
    items = []
    try:
        page = fetch_url(url, timeout=12).decode("utf-8", errors="replace")
        # Split Telegram web preview message blocks
        blocks = page.split("tgme_widget_message_wrap")
        for block in blocks[1:]:
            text_m = re.search(
                r'class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>',
                block,
                re.DOTALL,
            )
            if not text_m:
                continue
            raw_msg = text_m.group(1)
            raw_msg = re.sub(r"<br\s*/?>", "\n", raw_msg, flags=re.IGNORECASE)
            plain = html.unescape(TAG_RE.sub("", raw_msg)).strip()

            # Must look like an APK / system app update post
            if not re.search(r"(?i)(?:version|package|\.apk|launcher|security|gallery|plugin|vault|wallpaper|scanner|interconnect|ai engine|rear display|settings|file manager)", plain):
                continue

            date_m = re.search(r'datetime="(\d{4}-\d{2}-\d{2})', block)
            date_str = date_m.group(1) if date_m else datetime.now(timezone.utc).strftime("%Y-%m-%d")

            post_link_m = re.search(r'class="tgme_widget_message_date"[^>]*href="([^"]+)"', block)
            dl_link = post_link_m.group(1) if post_link_m else url

            lines = [ln.strip(" •|:-#") for ln in plain.splitlines() if ln.strip()]
            if not lines:
                continue

            app_name = re.sub(r"(?i)\b(?:new update|hyperos|miui|system app|apk)\b", "", lines[0]).strip(" -–|:")
            if not app_name or len(app_name) > 70:
                continue

            ver_m = re.search(r"(?i)(?:version|ver|v)[\s:]*([A-Za-z0-9.\-_]+)", plain)
            if not ver_m:
                ver_m = re.search(r"\b((?:RELEASE|ALPHA|BETA)?[-_]?\d+\.\d+(?:[.\-_][A-Za-z0-9]+)+)\b", plain)
            if not ver_m:
                continue
            version = ver_m.group(1).strip()

            pkg_m = re.search(r"\b((?:com|miui|cn|org)\.[a-zA-Z0-9_]+(?:\.[a-zA-Z0-9_]+)+)\b", plain)
            pkg = pkg_m.group(1) if pkg_m else infer_package(app_name)

            size_m = re.search(r"\b(\d+(?:\.\d+)?\s*(?:MB|KB|GB))\b", plain, re.IGNORECASE)
            size_str = size_m.group(1).upper() if size_m else ""

            items.append(
                {
                    "appName": app_name,
                    "packageName": pkg,
                    "version": version,
                    "branch": detect_branch(plain),
                    "size": size_str,
                    "date": date_str,
                    "downloadUrl": dl_link,
                    "source": source_name,
                }
            )
    except Exception as e:
        print(f"Skipping {source_name}: {e}")
    return items


def load_existing() -> list:
    if OUTPUT_FILE.exists():
        try:
            data = json.loads(OUTPUT_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("apps"), list):
                return data["apps"]
        except Exception:
            pass
    return []


def dedupe_key(item: dict) -> tuple:
    app_norm = re.sub(r"[^a-z0-9]+", "", (item.get("appName") or "").lower())
    ver_norm = re.sub(r"\s+", "", (item.get("version") or "").lower())
    return app_norm, ver_norm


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
    existing_apps = load_existing()
    by_key = {}
    for item in existing_apps:
        k = dedupe_key(item)
        if k[0] and k[1]:
            by_key[k] = item

    initial_snapshot = json.dumps(
        sorted(by_key.values(), key=lambda x: (x.get("date", ""), x.get("appName", ""), x.get("version", "")), reverse=True)[:MAX_APPS],
        sort_keys=True,
        ensure_ascii=False,
    )

    fetched = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        apk_futs = [pool.submit(fetch_apkmirror_feed, f) for f in APKMIRROR_FEEDS]
        tg_futs = [pool.submit(fetch_telegram_channel, c) for c in TELEGRAM_CHANNELS]
        for fut in apk_futs + tg_futs:
            fetched.extend(fut.result())

    added = 0
    for item in fetched:
        k = dedupe_key(item)
        if not k[0] or not k[1]:
            continue
        prev = by_key.get(k)
        if prev is None:
            by_key[k] = item
            added += 1
        else:
            if item["date"] > prev.get("date", ""):
                prev["date"] = item["date"]
            if item.get("packageName") and not prev.get("packageName"):
                prev["packageName"] = item["packageName"]
            if item.get("size") and not prev.get("size"):
                prev["size"] = item["size"]

    merged = sorted(
        by_key.values(),
        key=lambda x: (x.get("date", ""), x.get("appName", ""), x.get("version", "")),
        reverse=True,
    )[:MAX_APPS]

    final_snapshot = json.dumps(merged, sort_keys=True, ensure_ascii=False)
    changed = (final_snapshot != initial_snapshot) or (not OUTPUT_FILE.exists()) or force

    if not changed:
        print(f"No new system app APKs detected (total tracked: {len(merged)}). Skipping write.")
        if not BUNDLE_FILE.exists():
            write_static_bundle()
        return

    payload = {
        "lastUpdated": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "apps": merged,
    }

    with OUTPUT_FILE.open("w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)
        f.write("\n")

    write_static_bundle()
    print(f"System apps sync complete. Added: {added}, Total saved: {len(merged)}.")


if __name__ == "__main__":
    main()
