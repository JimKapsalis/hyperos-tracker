"""
Fetches Xiaomi, Redmi, and POCO HyperOS 3 / 4 / 4.1 updates AND security patch updates
from verified public feeds that reflect Xiaomi's update servers in near real time:
  1. https://t.me/s/miui_download        (HyperOS Updates Download - includes internal/PRE/4.1 & changelogs)
  2. https://t.me/s/MIUIUpdatesTracker   (Official XiaomiFirmwareUpdater live OTA alerts + MD5/Size/Security Patch)
  3. https://raw.githubusercontent.com/XiaomiFirmwareUpdater/miui-updates-tracker/master/data/latest.yml

Drops HyperOS 2 / HyperOS 1 / MIUI automatically. Zero third-party dependencies.
"""
import html
import json
import os
import re
import urllib.request
from datetime import datetime, timezone

OUTPUT_FILE = "devices.json"
TG_MIUI_DOWNLOAD = "https://t.me/s/miui_download"
TG_XM_TRACKER = "https://t.me/s/MIUIUpdatesTracker"
LATEST_YML_URL = "https://raw.githubusercontent.com/XiaomiFirmwareUpdater/miui-updates-tracker/master/data/latest.yml"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}

REGION_MAP = {
    "MI": "Global",
    "EU": "EEA",
    "IN": "India",
    "CN": "China",
    "RU": "Russia",
    "ID": "Indonesia",
    "TR": "Turkey",
    "TW": "Taiwan",
    "JP": "Japan",
}

BUILD_RE = re.compile(r"\b(OS[34]\.\d+\.\d+(?:\.\d+)+\.[A-Z0-9]+(?:\.PRE)?)\b")
PATCH_RE = re.compile(
    r"security\s+patch\s+(?:level\s+)?(?:to|updated to)?\s*"
    r"((?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
    r"\s+20\d{2})",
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


def normalize_patch(raw: str) -> str:
    if not raw:
        return ""
    parts = raw.strip().split()
    if len(parts) == 2:
        month = parts[0][:3].capitalize()
        return f"{month} {parts[1]}"
    return raw.strip()


def detect_os(build: str) -> str:
    if build.startswith("OS4.0.100.") or build.startswith("OS4.1."):
        return "HyperOS 4.1"
    if build.startswith("OS4."):
        return "HyperOS 4"
    if build.startswith("OS3."):
        return "HyperOS 3"
    return ""


def detect_brand(device: str) -> str:
    upper = device.upper()
    if "POCO" in upper and "REDMI" not in upper and "XIAOMI" not in upper:
        return "POCO"
    if "REDMI" in upper and "XIAOMI" not in upper:
        if "POCO" in upper:
            return "POCO"
        return "Redmi"
    if "POCO" in upper and upper.startswith("POCO"):
        return "POCO"
    if "REDMI" in upper and upper.startswith("REDMI"):
        return "Redmi"
    return "Xiaomi"


def detect_region(build: str, text: str = "") -> str:
    m = re.search(r"OS[34]\.\d+\.\d+(?:\.\d+)+\.[A-Z]{3}([A-Z]{2})XM", build)
    if m and m.group(1) in REGION_MAP:
        return REGION_MAP[m.group(1)]
    t = text.lower()
    for label in ("EEA", "Europe", "Global", "India", "China", "Russia", "Indonesia", "Turkey", "Taiwan", "Japan"):
        if label.lower() in t:
            return "EEA" if label == "Europe" else label
    return "Global"


def extract_tg_blocks(page_html: str) -> list:
    # Split on each Telegram web preview message wrapper
    parts = re.split(r'(?=<div class="tgme_widget_message_wrap)', page_html)
    items = []
    for chunk in parts:
        post_m = re.search(r'data-post="([^"]+)"', chunk)
        post_id = post_m.group(1) if post_m else ""
        dt_m = re.search(r'<time[^>]+datetime="([^"]+)"', chunk)
        iso_date = dt_m.group(1)[:10] if dt_m else ""
        txt_m = re.search(
            r'<div class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>',
            chunk,
            flags=re.DOTALL,
        )
        if not txt_m:
            continue
        raw_html = txt_m.group(1)
        urls = re.findall(r'href="(https?://[^"]+)"', raw_html)
        text = strip_tags(raw_html)
        items.append({
            "post_url": f"https://t.me/{post_id}" if post_id else "",
            "iso_date": iso_date,
            "text": text,
            "urls": urls,
        })
    return items


def parse_miui_download(page_html: str) -> list:
    results = []
    for block in extract_tg_blocks(page_html):
        text = block["text"]
        bm = BUILD_RE.search(text)
        if not bm:
            continue
        build = bm.group(1)
        os_ver = detect_os(build)
        if not os_ver:
            continue

        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        header = lines[0] if lines else text
        # Typical format: "Xiaomi 13T - EEA - OS4.0.2.0.XMFEUXM (Android 17)"
        device = header.split(build)[0]
        device = re.sub(r"\s*-\s*(Global|EEA|Europe|India|China|Russia|Indonesia|Turkey|Taiwan|Japan)\s*-?\s*$", "", device, flags=re.I)
        device = re.sub(r"^(HyperOS Updates Download.*?|New update available!?)\s*", "", device, flags=re.I).strip(" -–|:•")
        if not device or len(device) < 3:
            continue

        codename_m = re.search(r"📱\s*#([a-z0-9_]+)|#([a-z0-9_]+_(?:global|eea_global|in_global|id_global|ru_global|tr_global|tw_global|jp_global))", text, re.I)
        codename = (codename_m.group(1) or codename_m.group(2)) if codename_m else ""

        android_m = re.search(r"\(Android\s*([0-9.]+)\)", text, re.I)
        android_ver = android_m.group(1) if android_m else ("17" if "4" in os_ver else "16")

        patch_m = PATCH_RE.search(text)
        sec_patch = normalize_patch(patch_m.group(1)) if patch_m else ""

        date_m = re.search(r"(20\d{2})[/\-](\d{2})[/\-](\d{2})", text)
        date_str = f"{date_m.group(1)}-{date_m.group(2)}-{date_m.group(3)}" if date_m else (block["iso_date"] or datetime.now(timezone.utc).strftime("%Y-%m-%d"))

        low = text.lower()
        if "internal" in low or ".pre" in build.lower() or "4.0.100." in build:
            status = "Internal Test"
        elif "pilot" in low or "beta" in low:
            status = "Mi Pilot"
        else:
            status = "Stable"

        dl_url = next((u for u in block["urls"] if "miui.com" in u or "d.miui.com" in u or "aliyuncs.com" in u or "xiaomitime.com" in u), block["post_url"])

        results.append({
            "device": device,
            "codename": codename,
            "brand": detect_brand(device),
            "os": os_ver,
            "android": android_ver,
            "region": detect_region(build, header),
            "build": build,
            "status": status,
            "type": "Recovery",
            "size": "",
            "securityPatch": sec_patch,
            "isSecurityPatch": bool(sec_patch),
            "date": date_str,
            "changelog": ("Updated security patch to " + sec_patch) if sec_patch else "",
            "url": dl_url,
            "source": "XiaomiTime Server Watch",
        })
    return results


def parse_xm_tracker_tg(page_html: str) -> list:
    results = []
    for block in extract_tg_blocks(page_html):
        text = block["text"]
        bm = BUILD_RE.search(text)
        if not bm:
            continue
        build = bm.group(1)
        os_ver = detect_os(build)
        if not os_ver:
            continue

        dev_m = re.search(r"Device:\s*([^\n]+)", text)
        device = dev_m.group(1).strip() if dev_m else ""
        if not device:
            continue
        device = re.sub(r"\s+(Global|EEA|Europe|India|China|Russia|Indonesia|Turkey|Taiwan|Japan)$", "", device, flags=re.I).strip()

        cn_m = re.search(r"Codename:\s*#?([a-z0-9_]+)", text, re.I)
        codename = cn_m.group(1) if cn_m else ""

        type_m = re.search(r"Type:\s*([^\n]+)", text)
        rom_type_raw = type_m.group(1).strip() if type_m else "Recovery"
        rom_type = "Fastboot" if "fastboot" in rom_type_raw.lower() else "Recovery"

        low_t = rom_type_raw.lower()
        if "beta" in low_t or "pilot" in low_t:
            status = "Mi Pilot"
        else:
            status = "Stable"

        size_m = re.search(r"Size:\s*([0-9.]+\s*(?:GB|MB))", text, re.I)
        size = size_m.group(1) if size_m else ""

        patch_m = PATCH_RE.search(text)
        sec_patch = normalize_patch(patch_m.group(1)) if patch_m else ""

        md5_m = re.search(r"MD5:\s*([a-f0-9]{32})", text, re.I)
        md5 = md5_m.group(1) if md5_m else ""

        dl_url = next((u for u in block["urls"] if "miui.com" in u or "xmfirmwareupdater.com" in u or "aliyuncs.com" in u), block["post_url"])

        results.append({
            "device": device,
            "codename": codename,
            "brand": detect_brand(device),
            "os": os_ver,
            "android": "17" if "4" in os_ver else "16",
            "region": detect_region(build, dev_m.group(1) if dev_m else ""),
            "build": build,
            "status": status,
            "type": rom_type,
            "size": size,
            "md5": md5,
            "securityPatch": sec_patch,
            "isSecurityPatch": bool(sec_patch),
            "date": block["iso_date"] or datetime.now(timezone.utc).strftime("%Y-%m-%d"),
            "changelog": ("Updated security patch to " + sec_patch) if sec_patch else "",
            "url": dl_url,
            "source": "XiaomiFirmwareUpdater",
        })
    return results


def parse_latest_yml(yml_text: str) -> list:
    """Zero-dependency parser for XiaomiFirmwareUpdater/miui-updates-tracker/data/latest.yml."""
    entries = []
    cur = {}
    for raw_line in yml_text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("- "):
            if cur:
                entries.append(cur)
                cur = {}
            line = line[2:].strip()
        if ":" in line:
            k, v = line.split(":", 1)
            cur[k.strip()] = v.strip().strip("\"'")
    if cur:
        entries.append(cur)

    results = []
    for e in entries:
        build = e.get("version", "")
        os_ver = detect_os(build)
        if not os_ver:
            continue
        raw_name = e.get("name", "")
        if not raw_name:
            continue
        device = re.sub(r"\s+(Global|EEA|Europe|India|China|Russia|Indonesia|Turkey|Taiwan|Japan)$", "", raw_name, flags=re.I).strip()
        branch = e.get("branch", "")
        status = "Mi Pilot" if ("beta" in branch.lower() or "pilot" in branch.lower()) else "Stable"
        results.append({
            "device": device,
            "codename": e.get("codename", ""),
            "brand": detect_brand(device),
            "os": os_ver,
            "android": str(e.get("android", "")) or ("17" if "4" in os_ver else "16"),
            "region": detect_region(build, raw_name),
            "build": build,
            "status": status,
            "type": e.get("method", "Recovery"),
            "size": e.get("size", ""),
            "md5": e.get("md5", ""),
            "securityPatch": "",
            "isSecurityPatch": False,
            "date": e.get("date", "")[:10],
            "changelog": "",
            "url": e.get("link", ""),
            "source": "miui-updates-tracker (GitHub)",
        })
    return results


def merge_record(existing: dict, incoming: dict) -> dict:
    """Enrich existing record with non-empty fields from incoming record."""
    for key in ("codename", "size", "md5", "securityPatch", "changelog", "url", "date"):
        if not existing.get(key) and incoming.get(key):
            existing[key] = incoming[key]
    if incoming.get("isSecurityPatch"):
        existing["isSecurityPatch"] = True
    # Prefer direct Xiaomi CDN link over Telegram link if available
    if incoming.get("url") and "miui.com" in incoming["url"] and "miui.com" not in (existing.get("url") or ""):
        existing["url"] = incoming["url"]
    return existing


def load_existing() -> dict:
    if os.path.exists(OUTPUT_FILE):
        try:
            with open(OUTPUT_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return data
                if isinstance(data, list):
                    return {"lastUpdated": "", "devices": data}
        except Exception as exc:
            print(f"[update_tracker] Warning reading {OUTPUT_FILE}: {exc}")
    return {"lastUpdated": "", "devices": []}


def main():
    store = load_existing()
    by_key = {}
    for d in store.get("devices", []):
        build = d.get("build", "")
        if not build or not (detect_os(build) or d.get("isSecurityPatch")):
            continue
        key = f"{build}|{d.get('device', '')}|{d.get('region', '')}"
        by_key[key] = d

    collected = []
    sources = [
        ("t.me/s/miui_download", TG_MIUI_DOWNLOAD, parse_miui_download),
        ("t.me/s/MIUIUpdatesTracker", TG_XM_TRACKER, parse_xm_tracker_tg),
        ("latest.yml (GitHub)", LATEST_YML_URL, parse_latest_yml),
    ]

    for label, url, parser in sources:
        try:
            raw = fetch_text(url)
            parsed = parser(raw)
            print(f"[update_tracker] {label}: parsed {len(parsed)} HyperOS 3/4/4.1 entries")
            collected.extend(parsed)
        except Exception as exc:
            print(f"[update_tracker] WARNING — {label} failed: {exc}")

    added = 0
    for item in collected:
        key = f"{item['build']}|{item['device']}|{item['region']}"
        if key in by_key:
            by_key[key] = merge_record(by_key[key], item)
        else:
            by_key[key] = item
            added += 1

    # Sort newest date first, then HyperOS 4.1 -> 4 -> 3
    os_rank = {"HyperOS 4.1": 3, "HyperOS 4": 2, "HyperOS 3": 1}
    merged = sorted(
        by_key.values(),
        key=lambda x: (x.get("date", ""), os_rank.get(x.get("os", ""), 0), x.get("build", "")),
        reverse=True,
    )

    store["lastUpdated"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    store["devices"] = merged[:600]

    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(store, f, indent=2, ensure_ascii=False)

    print(f"[update_tracker] Done. Added {added} new builds. Total stored: {len(store['devices'])}.")

    try:
        from build_data_js import rebuild
        rebuild()
    except Exception:
        pass


if __name__ == "__main__":
    main()
