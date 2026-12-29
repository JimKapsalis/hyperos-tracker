"""
Fetches Xiaomi, Redmi, and POCO HyperOS 3 / 4 / 4.1 updates AND security patch updates
from verified public feeds, normalizing every model name & codename against
XiaomiFirmwareUpdater's canonical official OTA mapping (latest.yml), classifying exact
testing stage (Testing Finished / Finishing Testing / Mi Pilot Testing / Internal Testing),
and tracking monthly security patch rollouts (Jan 2027, Dec 2026, Nov 2026, Oct 2026, etc.).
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
OUTPUT_FILE = ROOT_DIR / "devices.json"

TG_MIUI_DOWNLOAD = "https://t.me/s/miui_download"
TG_XM_TRACKER = "https://t.me/s/MIUIUpdatesTracker"
LATEST_YML_URL = "https://raw.githubusercontent.com/XiaomiFirmwareUpdater/miui-updates-tracker/master/data/latest.yml"
XFU_RSS_URL = "https://xmfirmwareupdater.com/releases.xml"
XIAOMITIME_UPDATES_URL = "https://xiaomitime.com/category/updates/feed/"
XIAOMIUI_HYPEROS_URL = "https://xiaomiui.net/category/hyperos/feed/"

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

REGION_SUFFIX_RE = re.compile(
    r"\s*(?:"
    r"\((?:Global|EEA|Europe|India|Turkey|China|Russia|Indonesia|Taiwan|Japan|EEA Global|India Global|Russia Global|Turkey Global|Indonesia Global|Taiwan Global|Japan Global)\)"
    r"|\b(?:EEA Global|India Global|Russia Global|Turkey Global|Indonesia Global|Taiwan Global|Japan Global|Global|EEA|Europe|India|Turkey|China|Russia|Indonesia|Taiwan|Japan)"
    r")\s*$",
    re.IGNORECASE,
)

BUILD_RE = re.compile(r"\b(OS[34]\.\d+\.\d+(?:\.\d+)+\.[A-Z0-9]+(?:\.PRE)?)\b")
CODE_RE = re.compile(r"OS\d+\.\d+\.\d+(?:\.\d+)+\.([A-Z]{3})([A-Z]{2})[A-Z0-9]{2}")
PATCH_RE = re.compile(
    r"(?:security\s+(?:patch|update)\s+(?:level\s+)?(?:to|updated to|for)?\s*|"
    r"\b)((?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
    r"\s+20\d{2})(?:\s+security\s+(?:patch|update))?",
    re.IGNORECASE,
)


def fetch_text(url: str, timeout: int = 20) -> str:
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def parse_xml_lenient(xml_text: str) -> ET.Element:
    text = xml_text.lstrip("\ufeff \t\r\n")
    for closing in ("</rss>", "</feed>"):
        idx = text.rfind(closing)
        if idx != -1:
            text = text[: idx + len(closing)]
            break
    return ET.fromstring(text.encode("utf-8"))


def strip_tags(s: str) -> str:
    s = re.sub(r"<br\s*/?>", "\n", s, flags=re.IGNORECASE)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    return re.sub(r"[ \t]+", " ", s).strip()


def clean_device_name(raw_name: str) -> str:
    name = (raw_name or "").replace("HyperOS", "").strip(" -–|:")
    for _ in range(2):
        cleaned = REGION_SUFFIX_RE.sub("", name).strip(" -–|:")
        if cleaned and cleaned != name:
            name = cleaned
        else:
            break
    name = re.sub(r"\s+", " ", name).strip()
    name = re.sub(r"\bREDMI\b", "Redmi", name)
    name = re.sub(r"^MIX Flip\b", "Xiaomi MIX Flip", name)
    name = re.sub(r"\bMIX FLIP\b", "MIX Flip", name)
    return name


def normalize_date(raw_date: str) -> str:
    text = (raw_date or "").strip()
    if not text:
        return datetime.now(timezone.utc).strftime("%Y-%m-%d")
    m = re.match(r"^(\d{4}-\d{2}-\d{2})", text)
    if m:
        return m.group(1)
    try:
        dt = email.utils.parsedate_to_datetime(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).strftime("%Y-%m-%d")
    except Exception:
        return text[:10]


def normalize_patch(raw: str) -> str:
    if not raw:
        return ""
    parts = raw.strip().split()
    if len(parts) == 2:
        return f"{parts[0][:3].capitalize()} {parts[1]}"
    return raw.strip()


def extract_security_patch(text: str) -> str:
    if not text or not re.search(r"security\s+(?:patch|update)", text, re.IGNORECASE):
        return ""
    m = PATCH_RE.search(text)
    return normalize_patch(m.group(1)) if m else ""


def detect_os(build: str) -> str:
    if build.startswith("OS4.0.100.") or build.startswith("OS4.1."):
        return "HyperOS 4.1"
    if build.startswith("OS4."):
        return "HyperOS 4"
    if build.startswith("OS3."):
        return "HyperOS 3"
    return ""


def detect_brand(device: str) -> str:
    upper = (device or "").strip().upper()
    if upper.startswith("POCO"):
        return "POCO"
    if upper.startswith("REDMI"):
        return "Redmi"
    if upper.startswith("XIAOMI") or upper.startswith("MI ") or upper.startswith("MIX "):
        return "Xiaomi"
    if "POCO" in upper:
        return "POCO"
    if "REDMI" in upper:
        return "Redmi"
    return "Xiaomi"


def detect_region(build: str, text: str = "") -> str:
    m = CODE_RE.search(build)
    if m and m.group(2) in REGION_MAP:
        return REGION_MAP[m.group(2)]
    t = text.lower()
    for label in ("EEA", "Europe", "Global", "India", "China", "Russia", "Indonesia", "Turkey", "Taiwan", "Japan"):
        if label.lower() in t:
            return "EEA" if label == "Europe" else label
    return "Global"


def extract_build_code(build: str) -> tuple:
    m = CODE_RE.search(build or "")
    if not m:
        return "", ""
    return m.group(1), REGION_MAP.get(m.group(2), "Global")


def compute_testing_stage(build: str, status: str, has_fastboot: bool = False) -> str:
    """
    Determine factual testing stage from Xiaomi's build version, branch, and Fastboot availability:
      - OS4.0.100.* / .PRE / Internal Test -> 'Internal Testing'
      - Mi Pilot / OS4.0.0.[1-9]+ -> 'Mi Pilot Testing'
      - Stable + Fastboot published -> 'Testing Finished' (full public release)
      - Stable + Recovery-only -> 'Finishing Testing' (staged / partial public rollout)
    """
    st = (status or "Stable").lower()
    if "internal" in st or ".pre" in (build or "").lower() or "OS4.0.100." in (build or ""):
        return "Internal Testing"
    if "pilot" in st or "beta" in st or re.match(r"^OS[34]\.0\.0\.[1-9]", build or ""):
        return "Mi Pilot Testing"
    if has_fastboot:
        return "Testing Finished"
    return "Finishing Testing"


def extract_tg_blocks(page_html: str) -> list:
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


def parse_latest_yml(yml_text: str) -> tuple:
    """
    Parse XiaomiFirmwareUpdater/miui-updates-tracker/data/latest.yml.
    Tracks whether each build has Recovery, Fastboot, or both so Testing Finished vs Finishing Testing is exact.
    """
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

    by_build = {}
    methods_by_build = {}
    canon_region = {}
    canon_code = {}

    for e in entries:
        build = e.get("version", "")
        raw_name = e.get("name", "")
        device = clean_device_name(raw_name)
        codename = e.get("codename", "")
        region = detect_region(build, raw_name)
        dev_code, _ = extract_build_code(build)

        if dev_code and device:
            canon_region[(dev_code, region)] = (device, codename)
            canon_code.setdefault(dev_code, (device, codename))

        os_ver = detect_os(build)
        if not os_ver or not device:
            continue

        branch = e.get("branch", "")
        method = e.get("method", "Recovery")
        methods_by_build.setdefault(build, set()).add(method)

        if "OS4.0.100." in build:
            status = "Internal Test"
        elif "beta" in branch.lower() or "pilot" in branch.lower() or re.match(r"^OS[34]\.0\.0\.[1-9]", build):
            status = "Mi Pilot"
        else:
            status = "Stable"

        rec = {
            "device": device,
            "codename": codename,
            "brand": detect_brand(device),
            "os": os_ver,
            "android": str(e.get("android", "")) or ("17" if "4" in os_ver else "16"),
            "region": region,
            "build": build,
            "status": status,
            "type": method,
            "size": e.get("size", ""),
            "md5": e.get("md5", ""),
            "securityPatch": "",
            "isSecurityPatch": False,
            "date": normalize_date(e.get("date", "")),
            "changelog": "",
            "url": e.get("link", ""),
            "source": "XiaomiFirmwareUpdater",
        }

        prev = by_build.get(build)
        if prev is None or rec["date"] > prev["date"] or (
            rec["date"] == prev["date"] and method == "Recovery" and prev.get("type") != "Recovery"
        ):
            by_build[build] = rec

    for build, rec in by_build.items():
        mset = methods_by_build.get(build, set())
        has_fb = "Fastboot" in mset
        if len(mset) == 2:
            rec["type"] = "Recovery + Fastboot"
        rec["hasFastboot"] = has_fb
        rec["testingStage"] = compute_testing_stage(build, rec["status"], has_fb)

    return list(by_build.values()), canon_region, canon_code


def apply_canonical_model(record: dict, canon_region: dict, canon_code: dict) -> dict:
    build = record.get("build", "")
    dev_code, build_region = extract_build_code(build)
    if build_region:
        record["region"] = build_region
    if dev_code:
        match = canon_region.get((dev_code, record["region"])) or canon_code.get(dev_code)
        if match:
            canon_name, canon_cn = match
            record["device"] = canon_name
            if canon_cn:
                record["codename"] = canon_cn
    record["device"] = clean_device_name(record.get("device", ""))
    record["brand"] = detect_brand(record["device"])

    # Normalize status & testingStage accurately
    if "OS4.0.100." in build or ".PRE" in build.upper():
        record["status"] = "Internal Test"
    elif re.match(r"^OS[34]\.0\.0\.[1-9]", build):
        record["status"] = "Mi Pilot"

    has_fb = bool(record.get("hasFastboot")) or ("fastboot" in (record.get("type") or "").lower())
    record["hasFastboot"] = has_fb
    record["testingStage"] = compute_testing_stage(build, record.get("status", "Stable"), has_fb)
    return record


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
        device = re.sub(r"^(HyperOS Updates Download.*?|New update available!?)\s*", "", header.split(build)[0], flags=re.I)
        device = clean_device_name(device)
        if not device or len(device) < 3:
            continue

        codename_m = re.search(r"#([a-z0-9_]+(?:_(?:global|eea_global|in_global|id_global|ru_global|tr_global|tw_global|jp_global))?)", text, re.I)
        codename = codename_m.group(1) if codename_m else ""
        android_m = re.search(r"\(Android\s*([0-9.]+)\)", text, re.I)
        android_ver = android_m.group(1) if android_m else ("17" if "4" in os_ver else "16")
        sec_patch = extract_security_patch(text)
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
            "hasFastboot": False,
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
        raw_dev = dev_m.group(1).strip() if dev_m else ""
        device = clean_device_name(raw_dev)
        if not device:
            continue

        cn_m = re.search(r"Codename:\s*#?([a-z0-9_]+)", text, re.I)
        codename = cn_m.group(1) if cn_m else ""
        type_m = re.search(r"Type:\s*([^\n]+)", text)
        rom_type_raw = type_m.group(1).strip() if type_m else "Recovery"
        is_fb = "fastboot" in rom_type_raw.lower()
        rom_type = "Fastboot" if is_fb else "Recovery"
        status = "Mi Pilot" if ("beta" in rom_type_raw.lower() or "pilot" in rom_type_raw.lower()) else "Stable"
        size_m = re.search(r"Size:\s*([0-9.]+\s*(?:GB|MB))", text, re.I)
        size = size_m.group(1) if size_m else ""
        sec_patch = extract_security_patch(text)
        md5_m = re.search(r"MD5:\s*([a-f0-9]{32})", text, re.I)
        md5 = md5_m.group(1) if md5_m else ""
        dl_url = next((u for u in block["urls"] if "miui.com" in u or "xmfirmwareupdater.com" in u or "aliyuncs.com" in u), block["post_url"])

        results.append({
            "device": device,
            "codename": codename,
            "brand": detect_brand(device),
            "os": os_ver,
            "android": "17" if "4" in os_ver else "16",
            "region": detect_region(build, raw_dev),
            "build": build,
            "status": status,
            "type": rom_type,
            "hasFastboot": is_fb,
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


def parse_xfu_rss(xml_text: str) -> list:
    root = parse_xml_lenient(xml_text)
    results = []
    for item in root.findall(".//item"):
        title = (item.findtext("title") or "").strip()
        pub_date = normalize_date(item.findtext("pubDate") or "")
        link = (item.findtext("link") or "").strip()
        bm = BUILD_RE.search(title)
        if not bm:
            continue
        build = bm.group(1)
        os_ver = detect_os(build)
        if not os_ver:
            continue
        raw_dev = title.split(build)[0].strip(" -–|:")
        device = clean_device_name(raw_dev) or raw_dev
        status = "Internal Test" if "OS4.0.100." in build else ("Mi Pilot" if "/beta/" in link.lower() else "Stable")
        results.append({
            "device": device,
            "codename": "",
            "brand": detect_brand(device),
            "os": os_ver,
            "android": "17" if "4" in os_ver else "16",
            "region": detect_region(build, raw_dev),
            "build": build,
            "status": status,
            "type": "Recovery",
            "hasFastboot": False,
            "size": "",
            "securityPatch": "",
            "isSecurityPatch": False,
            "date": pub_date,
            "changelog": "",
            "url": link,
            "source": "XiaomiFirmwareUpdater RSS",
        })
    return results


def parse_rss_security_and_builds(xml_text: str, source_label: str, canon_region: dict, canon_code: dict) -> list:
    root = parse_xml_lenient(xml_text)
    results = []
    for item in root.findall(".//item"):
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        pub_date = normalize_date(item.findtext("pubDate") or "")
        body = (
            (item.findtext("description") or "")
            + "\n"
            + (item.findtext("{http://purl.org/rss/1.0/modules/content/}encoded") or "")
        )
        plain = strip_tags(f"{title}\n{body}")
        sec_patch = extract_security_patch(plain)
        is_pilot = bool(re.search(r"(?i)mi pilot|pilot release|stable beta|beta tester|hyperos 4\.1 beta", plain))

        seen = set()
        for m in BUILD_RE.finditer(plain):
            build = m.group(1)
            if build in seen:
                continue
            seen.add(build)
            os_ver = detect_os(build)
            if not os_ver:
                continue
            dev_code, region = extract_build_code(build)
            info = canon_region.get((dev_code, region)) or canon_code.get(dev_code)
            if not info:
                continue
            device, codename = info
            if "OS4.0.100." in build:
                status = "Internal Test"
            elif is_pilot or re.match(r"^OS[34]\.0\.0\.[1-9]", build):
                status = "Mi Pilot"
            else:
                status = "Stable"

            results.append({
                "device": device,
                "codename": codename,
                "brand": detect_brand(device),
                "os": os_ver,
                "android": "17" if "4" in os_ver else "16",
                "region": region,
                "build": build,
                "status": status,
                "type": "Recovery",
                "hasFastboot": False,
                "size": "",
                "securityPatch": sec_patch,
                "isSecurityPatch": bool(sec_patch),
                "date": pub_date,
                "changelog": (f"Updated security patch to {sec_patch}") if sec_patch else "",
                "url": link,
                "source": source_label,
            })
    return results


def merge_record(existing: dict, incoming: dict) -> dict:
    for key in ("codename", "size", "md5", "securityPatch", "changelog", "url"):
        if not existing.get(key) and incoming.get(key):
            existing[key] = incoming[key]
    if incoming.get("date", "") > existing.get("date", ""):
        existing["date"] = incoming["date"]
    if incoming.get("hasFastboot"):
        existing["hasFastboot"] = True
        if existing.get("type") == "Recovery":
            existing["type"] = "Recovery + Fastboot"
    if existing.get("status") == "Mi Pilot" and incoming.get("status") == "Stable":
        existing["status"] = "Stable"
    if incoming.get("isSecurityPatch") or incoming.get("securityPatch"):
        existing["isSecurityPatch"] = True
        if incoming.get("securityPatch"):
            existing["securityPatch"] = incoming["securityPatch"]
    if incoming.get("url") and "miui.com" in incoming["url"] and "miui.com" not in (existing.get("url") or ""):
        existing["url"] = incoming["url"]
    existing["testingStage"] = compute_testing_stage(
        existing.get("build", ""),
        existing.get("status", "Stable"),
        bool(existing.get("hasFastboot")),
    )
    return existing


def build_patch_tracker(devices: list) -> list:
    """Summarize live monthly security patch counts (Jan 2027, Dec 2026, Nov 2026, Oct 2026, Sep 2026)."""
    counts = {}
    latest_date = {}
    for d in devices:
        p = (d.get("securityPatch") or "").strip()
        if not p:
            continue
        counts[p] = counts.get(p, 0) + 1
        dt = d.get("date", "")
        if dt > latest_date.get(p, ""):
            latest_date[p] = dt

    months = ["Jan 2027", "Dec 2026", "Nov 2026", "Oct 2026", "Sep 2026"]
    summary = []
    for m in months:
        cnt = counts.get(m, 0)
        if m == "Jan 2027":
            state = "Rolling Out" if cnt > 0 else "Expected Early Jan 2027"
        else:
            state = "Rolling Out" if cnt > 0 else "Completed"
        summary.append({
            "month": m,
            "count": cnt,
            "status": state,
            "latestDate": latest_date.get(m, ""),
        })
    return summary


def load_existing() -> dict:
    if OUTPUT_FILE.exists():
        try:
            data = json.loads(OUTPUT_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
            if isinstance(data, list):
                return {"lastUpdated": "", "devices": data}
        except Exception as exc:
            print(f"[update_tracker] Warning reading {OUTPUT_FILE.name}: {exc}")
    return {"lastUpdated": "", "devices": []}


def main():
    store = load_existing()
    canon_region = {}
    canon_code = {}
    collected = []

    try:
        raw_yml = fetch_text(LATEST_YML_URL, timeout=30)
        yml_items, canon_region, canon_code = parse_latest_yml(raw_yml)
        print(f"[update_tracker] latest.yml (GitHub): parsed {len(yml_items)} canonical HyperOS 3/4/4.1 entries")
        collected.extend(yml_items)
    except Exception as exc:
        print(f"[update_tracker] WARNING — latest.yml failed: {exc}")

    by_key = {}
    for d in store.get("devices", []):
        build = (d.get("build") or "").strip()
        if not build or not (detect_os(build) or d.get("isSecurityPatch")):
            continue
        if build == "Security Patch" and not d.get("codename"):
            continue
        d = apply_canonical_model(d, canon_region, canon_code)
        key = build if build != "Security Patch" else f"PATCH|{d.get('device', '')}|{d.get('region', '')}|{d.get('securityPatch', '')}"
        by_key[key] = d

    for label, url, parser in [
        ("xmfirmwareupdater.com RSS", XFU_RSS_URL, parse_xfu_rss),
        ("t.me/s/miui_download", TG_MIUI_DOWNLOAD, parse_miui_download),
        ("t.me/s/MIUIUpdatesTracker", TG_XM_TRACKER, parse_xm_tracker_tg),
    ]:
        try:
            raw = fetch_text(url, timeout=18)
            parsed = parser(raw)
            print(f"[update_tracker] {label}: parsed {len(parsed)} HyperOS 3/4/4.1 entries")
            collected.extend(parsed)
        except Exception as exc:
            print(f"[update_tracker] WARNING — {label} failed: {exc}")

    for label, url in [
        ("XiaomiTime Updates", XIAOMITIME_UPDATES_URL),
        ("XiaomiUI HyperOS", XIAOMIUI_HYPEROS_URL),
    ]:
        try:
            raw_rss = fetch_text(url, timeout=18)
            items = parse_rss_security_and_builds(raw_rss, label, canon_region, canon_code)
            print(f"[update_tracker] {label} RSS: parsed {len(items)} HyperOS/security patch entries")
            collected.extend(items)
        except Exception as exc:
            print(f"[update_tracker] WARNING — {label} failed: {exc}")

    added = 0
    for item in collected:
        item = apply_canonical_model(item, canon_region, canon_code)
        build = item["build"]
        key = build if build != "Security Patch" else f"PATCH|{item['device']}|{item['region']}|{item.get('securityPatch', '')}"
        if key in by_key:
            by_key[key] = merge_record(by_key[key], item)
        else:
            by_key[key] = item
            added += 1

    os_rank = {"HyperOS 4.1": 3, "HyperOS 4": 2, "HyperOS 3": 1}
    merged = sorted(
        by_key.values(),
        key=lambda x: (x.get("date", ""), os_rank.get(x.get("os", ""), 0), x.get("build", "")),
        reverse=True,
    )

    store["lastUpdated"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    store["devices"] = merged[:850]
    store["patchTracker"] = build_patch_tracker(store["devices"])

    OUTPUT_FILE.write_text(json.dumps(store, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    stages = {}
    for x in store["devices"]:
        st = x.get("testingStage", "Unknown")
        stages[st] = stages.get(st, 0) + 1
    print(f"[update_tracker] Done. Added {added}. Total: {len(store['devices'])}. Stages: {stages}")
    print(f"[update_tracker] Patch summary: {[(p['month'], p['count'], p['status']) for p in store['patchTracker']]}")

    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from build_data_js import rebuild
        rebuild()
    except Exception:
        pass


if __name__ == "__main__":
    main()
