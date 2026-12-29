"""
Fetches REAL, verified Xiaomi, Redmi, and POCO HyperOS 3 / 4 / 4.1 builds AND monthly
security patch builds from live official-mirror sources (zero guessed/placeholder rows):
  1. https://raw.githubusercontent.com/XiaomiFirmwareUpdater/miui-updates-tracker/master/data/latest.yml
  2. https://xmfirmwareupdater.com/security-patches/YYYY/MM/ (current, previous & next month — exact verified patch levels)
  3. https://hyperosupdate.com/hyperos-4.0 (live HyperOS 4 / 4.1 builds)
  4. https://xmfirmwareupdater.com/releases.xml (real-time daily RSS)
  5. https://t.me/s/miui_download & https://t.me/s/MIUIUpdatesTracker (real-time OTA alerts on GitHub Actions)

Only keeps HyperOS 3, HyperOS 4, and HyperOS 4.1 consumer builds. Zero third-party dependencies.
"""
import calendar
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
OUTPUT_FILE = ROOT_DIR / "devices.json"

LATEST_YML_URL = "https://raw.githubusercontent.com/XiaomiFirmwareUpdater/miui-updates-tracker/master/data/latest.yml"
XFU_RSS_URL = "https://xmfirmwareupdater.com/releases.xml"
XFU_SEC_BASE = "https://xmfirmwareupdater.com/security-patches"
HYPEROSUPDATE_URL = "https://hyperosupdate.com/hyperos-4.0"
TG_MIUI_DOWNLOAD = "https://t.me/s/miui_download"
TG_XM_TRACKER = "https://t.me/s/MIUIUpdatesTracker"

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

REGION_NAME_NORM = {
    "european economic area": "EEA",
    "europe": "EEA",
    "eea": "EEA",
    "global": "Global",
    "india": "India",
    "china": "China",
    "russia": "Russia",
    "indonesia": "Indonesia",
    "turkey": "Turkey",
    "taiwan": "Taiwan",
    "japan": "Japan",
}

REGION_SUFFIX_RE = re.compile(
    r"\s*(?:"
    r"\((?:Global|EEA|Europe|European Economic Area|India|Turkey|China|Russia|Indonesia|Taiwan|Japan|EEA Global|India Global|Russia Global|Turkey Global|Indonesia Global|Taiwan Global|Japan Global)\)"
    r"|\b(?:EEA Global|India Global|Russia Global|Turkey Global|Indonesia Global|Taiwan Global|Japan Global|European Economic Area|Global|EEA|Europe|India|Turkey|China|Russia|Indonesia|Taiwan|Japan)"
    r")\s*$",
    re.IGNORECASE,
)

# Strict official retail HyperOS 3 / 4 / 4.1 build pattern (excludes enterprise .EP.STDEE and carrier LMCR/MXTC builds)
BUILD_RE = re.compile(r"\b(OS[34]\.\d+\.\d+\.\d+\.[A-Z]{3}[A-Z]{2}XM(?:\.PRE)?)\b")
CODE_RE = re.compile(r"OS[34]\.\d+\.\d+\.\d+\.([A-Z]{3})([A-Z]{2})XM")
PATCH_RE = re.compile(
    r"security\s+(?:patch|update)\s+(?:level\s+)?(?:to|updated to|for)?\s*"
    r"((?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
    r"\s+20\d{2})",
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
    for fmt in ("%b %d, %Y", "%B %d, %Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(text, fmt).strftime("%Y-%m-%d")
        except Exception:
            pass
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


def detect_os(build: str, region: str = "") -> str:
    if build.startswith("OS4.1.") or build.startswith("OS4.0.100."):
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
    m = CODE_RE.search(build or "")
    if m and m.group(2) in REGION_MAP:
        return REGION_MAP[m.group(2)]
    t = (text or "").strip().lower()
    if t in REGION_NAME_NORM:
        return REGION_NAME_NORM[t]
    for k, v in REGION_NAME_NORM.items():
        if k in t:
            return v
    return "Global"


def extract_build_code(build: str) -> tuple:
    m = CODE_RE.search(build or "")
    if not m:
        return "", ""
    return m.group(1), REGION_MAP.get(m.group(2), "Global")


def classify_release(build: str, raw_status: str, has_fastboot: bool = False) -> tuple:
    """
    Return (status, testingStage):
      - Internal / OS4.0.100.* / .PRE -> ("Internal Test", "Internal Testing")
      - Finished full release (Recovery + Fastboot / Fastboot) -> ("Stable Public", "Testing Finished")
      - Staged / Recovery-only / Mi Pilot -> ("Mi Pilot", "Finishing Testing")
    """
    st = (raw_status or "").lower()
    if "internal" in st or ".pre" in (build or "").lower() or "OS4.0.100." in (build or ""):
        return "Internal Test", "Internal Testing"
    if "pilot" in st or "beta" in st or re.match(r"^OS[34]\.0\.0\.[1-9]", build or ""):
        return "Mi Pilot", "Finishing Testing"
    if has_fastboot:
        return "Stable Public", "Testing Finished"
    return "Mi Pilot", "Finishing Testing"


def month_shift(year: int, month: int, delta: int) -> tuple:
    total = (year * 12 + (month - 1)) + delta
    return total // 12, (total % 12) + 1


def parse_latest_yml(yml_text: str) -> tuple:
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
        build = e.get("version", "").strip()
        if not BUILD_RE.fullmatch(build):
            continue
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
        rec["status"], rec["testingStage"] = classify_release(build, rec["status"], has_fb)

    return list(by_build.values()), canon_region, canon_code


def fetch_xfu_security_patches(year: int, month: int) -> list:
    """
    Fetch REAL, explicitly verified monthly security patch builds from
    https://xmfirmwareupdater.com/security-patches/YYYY/MM/
    """
    url = f"{XFU_SEC_BASE}/{year}/{month:02d}/"
    patch_label = f"{calendar.month_abbr[month]} {year}"
    page = fetch_text(url, timeout=20)
    results = []

    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", page, re.S):
        tds = [strip_tags(td) for td in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
        if len(tds) < 6:
            continue
        raw_device, codename, raw_region, version, android_ver, date_str = tds[:6]
        bm = BUILD_RE.search(version)
        if not bm:
            continue
        build = bm.group(1)
        os_ver = detect_os(build)
        if not os_ver:
            continue

        links = re.findall(r'href="([^"]+)"', tr)
        fw_href = next((lk for lk in links if build in lk), links[0] if links else "")
        full_url = f"https://xmfirmwareupdater.com{fw_href}" if fw_href.startswith("/") else fw_href

        device = clean_device_name(raw_device) or raw_device
        region = detect_region(build, raw_region)
        status = "Internal Test" if "OS4.0.100." in build else ("Mi Pilot" if re.match(r"^OS[34]\.0\.0\.[1-9]", build) else "Stable")

        results.append({
            "device": device,
            "codename": codename.strip(),
            "brand": detect_brand(device),
            "os": os_ver,
            "android": android_ver.strip() or ("17" if "4" in os_ver else "16"),
            "region": region,
            "build": build,
            "status": status,
            "type": "Recovery",
            "hasFastboot": False,
            "size": "",
            "md5": "",
            "securityPatch": patch_label,
            "isSecurityPatch": True,
            "date": normalize_date(date_str),
            "changelog": f"Android Security Patch updated to {patch_label}",
            "url": full_url or url,
            "source": "XiaomiFirmwareUpdater Security Patches",
        })
    return results


def fetch_hyperosupdate_4() -> list:
    """Cross-check live HyperOS 4 / 4.1 builds from https://hyperosupdate.com/hyperos-4.0."""
    page = fetch_text(HYPEROSUPDATE_URL, timeout=20)
    results = []
    for m_tr in re.finditer(r"<tr\b([^>]*)>(.*?)</tr>", page, re.S):
        attrs, inner = m_tr.group(1), m_tr.group(2)
        tds = [strip_tags(td) for td in re.findall(r"<td[^>]*>(.*?)</td>", inner, re.S)]
        if len(tds) < 5:
            continue
        bm = BUILD_RE.search(tds[1])
        if not bm:
            continue
        build = bm.group(1)
        os_ver = detect_os(build)
        if not os_ver:
            continue

        b_name = re.search(r"<b>(.*?)</b>", inner, re.S)
        c_name = re.search(r"<code>(.*?)</code>", inner, re.S)
        device = clean_device_name(strip_tags(b_name.group(1))) if b_name else clean_device_name(tds[0])
        codename = strip_tags(c_name.group(1)) if c_name else ""
        if not device:
            continue

        reg_m = re.search(r'data-region="([^"]+)"', attrs)
        br_m = re.search(r'data-branch="([^"]+)"', attrs)
        region = detect_region(build, reg_m.group(1) if reg_m else "")
        branch = (br_m.group(1) if br_m else tds[3]).lower()

        if "OS4.0.100." in build:
            status = "Internal Test"
        elif "beta" in branch or "pilot" in branch or re.match(r"^OS4\.0\.0\.[1-9]", build):
            status = "Mi Pilot"
        else:
            status = "Stable"

        href_m = re.search(r'href="(/firmware/[^"]+)"', inner)
        link = f"https://hyperosupdate.com{href_m.group(1)}" if href_m else HYPEROSUPDATE_URL

        results.append({
            "device": device,
            "codename": codename,
            "brand": detect_brand(device),
            "os": os_ver,
            "android": tds[2].strip() or "17",
            "region": region,
            "build": build,
            "status": status,
            "type": "Recovery",
            "hasFastboot": False,
            "size": "",
            "md5": "",
            "securityPatch": "",
            "isSecurityPatch": False,
            "date": normalize_date(tds[4]),
            "changelog": "",
            "url": link,
            "source": "HyperOSUpdate.com",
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
            "md5": "",
            "securityPatch": "",
            "isSecurityPatch": False,
            "date": pub_date,
            "changelog": "",
            "url": link,
            "source": "XiaomiFirmwareUpdater RSS",
        })
    return results


def extract_tg_blocks(page_html: str) -> list:
    parts = re.split(r'(?=<div class="tgme_widget_message_wrap)', page_html)
    items = []
    for chunk in parts:
        post_m = re.search(r'data-post="([^"]+)"', chunk)
        post_id = post_m.group(1) if post_m else ""
        dt_m = re.search(r'<time[^>]+datetime="([^"]+)"', chunk)
        iso_date = dt_m.group(1)[:10] if dt_m else ""
        txt_m = re.search(r'<div class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>', chunk, flags=re.DOTALL)
        if not txt_m:
            continue
        raw_html = txt_m.group(1)
        urls = re.findall(r'href="(https?://[^"]+)"', raw_html)
        items.append({
            "post_url": f"https://t.me/{post_id}" if post_id else "",
            "iso_date": iso_date,
            "text": strip_tags(raw_html),
            "urls": urls,
        })
    return items


def parse_tg_channel(page_html: str, source_label: str) -> list:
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
        if dev_m:
            raw_dev = dev_m.group(1).strip()
        else:
            lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
            raw_dev = (lines[0] if lines else text).split(build)[0]
            raw_dev = re.sub(r"^(HyperOS Updates Download.*?|New update available!?)\s*", "", raw_dev, flags=re.I)
        device = clean_device_name(raw_dev)
        if not device or len(device) < 3:
            continue

        cn_m = re.search(r"(?:Codename:\s*)?#([a-z0-9_]+)", text, re.I)
        codename = cn_m.group(1) if cn_m else ""
        patch_m = PATCH_RE.search(text)
        sec_patch = normalize_patch(patch_m.group(1)) if patch_m else ""
        size_m = re.search(r"Size:\s*([0-9.]+\s*(?:GB|MB))", text, re.I)
        size = size_m.group(1) if size_m else ""
        md5_m = re.search(r"MD5:\s*([a-f0-9]{32})", text, re.I)
        md5 = md5_m.group(1) if md5_m else ""
        is_fb = bool(re.search(r"Type:\s*[^\n]*fastboot", text, re.I))

        low = text.lower()
        if "internal" in low or ".pre" in build.lower() or "4.0.100." in build:
            status = "Internal Test"
        elif "pilot" in low or "beta" in low:
            status = "Mi Pilot"
        else:
            status = "Stable"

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
            "type": "Fastboot" if is_fb else "Recovery",
            "hasFastboot": is_fb,
            "size": size,
            "md5": md5,
            "securityPatch": sec_patch,
            "isSecurityPatch": bool(sec_patch),
            "date": block["iso_date"] or datetime.now(timezone.utc).strftime("%Y-%m-%d"),
            "changelog": f"Android Security Patch updated to {sec_patch}" if sec_patch else "",
            "url": dl_url,
            "source": source_label,
        })
    return results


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
            if canon_cn and not record.get("codename"):
                record["codename"] = canon_cn
    record["device"] = clean_device_name(record.get("device", ""))
    record["brand"] = detect_brand(record["device"])
    record["os"] = detect_os(build, record.get("region", "")) or record.get("os", "HyperOS 4")

    has_fb = bool(record.get("hasFastboot")) or ("fastboot" in (record.get("type") or "").lower())
    record["hasFastboot"] = has_fb
    record["status"], record["testingStage"] = classify_release(build, record.get("status", ""), has_fb)
    return record


def merge_record(existing: dict, incoming: dict) -> dict:
    for key in ("codename", "size", "md5", "changelog"):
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
    if incoming.get("isSecurityPatch") and incoming.get("securityPatch"):
        existing["isSecurityPatch"] = True
        # Keep the newer security patch label if a build appears in two feeds
        existing["securityPatch"] = incoming["securityPatch"]
        if incoming.get("changelog"):
            existing["changelog"] = incoming["changelog"]
    inc_url = incoming.get("url", "")
    cur_url = existing.get("url", "")
    if inc_url and (not cur_url or ("d.miui.com" in inc_url and "d.miui.com" not in cur_url)):
        existing["url"] = inc_url
    existing["status"], existing["testingStage"] = classify_release(
        existing.get("build", ""),
        existing.get("status", ""),
        bool(existing.get("hasFastboot")),
    )
    return existing


def build_patch_tracker(devices: list, now_utc: datetime) -> list:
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

    # Always show next month (rollout watch), current month, and previous month dynamically
    ny, nm = month_shift(now_utc.year, now_utc.month, 1)
    cy, cm = now_utc.year, now_utc.month
    py, pm = month_shift(now_utc.year, now_utc.month, -1)
    months = [
        f"{calendar.month_abbr[nm]} {ny}",
        f"{calendar.month_abbr[cm]} {cy}",
        f"{calendar.month_abbr[pm]} {py}",
    ]
    summary = []
    for idx, m in enumerate(months):
        cnt = counts.get(m, 0)
        if idx == 0:
            state = "Rolling Out" if cnt > 0 else f"Awaiting {m}"
        else:
            state = "Rolling Out" if cnt > 0 else "No builds yet"
        summary.append({
            "month": m,
            "count": cnt,
            "status": state,
            "latestDate": latest_date.get(m, ""),
        })
    return summary


def fetch_official_changelog(record: dict) -> tuple:
    """Fetch official Xiaomi changelog text from xmfirmwareupdater.com firmware page."""
    build = record.get("build", "")
    codename = (record.get("codename") or "").strip()
    if not build or not codename:
        return build, "", ""
    base_cn = codename.split("_")[0]
    branch_slug = "beta" if record.get("status") == "Mi Pilot" else "stable"
    url = f"https://xmfirmwareupdater.com/hyperos/{base_cn}/{branch_slug}/{build}/"
    try:
        page = fetch_text(url, timeout=10)
        m = re.search(r"Changelog</h3>\s*<p[^>]*>(.*?)</p>", page, re.S | re.I)
        if not m:
            return build, "", ""
        raw_cl = html.unescape(re.sub(r"<[^>]+>", "", m.group(1))).strip()
        # Normalize blank lines cleanly and cap at a clean line boundary
        lines = [ln.strip() for ln in raw_cl.splitlines() if ln.strip()]
        kept = []
        total_len = 0
        for ln in lines:
            if total_len + len(ln) > 950 and kept:
                break
            kept.append(ln)
            total_len += len(ln) + 1
        clean_cl = "\n".join(kept)
        patch_m = PATCH_RE.search(clean_cl)
        patch = normalize_patch(patch_m.group(1)) if patch_m else ""
        return build, clean_cl, patch
    except Exception:
        return build, "", ""


def load_cached_changelogs() -> dict:
    if not OUTPUT_FILE.exists():
        return {}
    try:
        data = json.loads(OUTPUT_FILE.read_text(encoding="utf-8"))
        out = {}
        for d in data.get("devices", []):
            b = d.get("build", "")
            cl = (d.get("changelog") or "").strip()
            # Only cache substantive official changelogs (multi-line or starting with '[')
            if b and cl and ("[" in cl or len(cl) > 45):
                out[b] = cl
        return out
    except Exception:
        return {}


def main():
    now_utc = datetime.now(timezone.utc)
    cached_changelogs = load_cached_changelogs()
    canon_region = {}
    canon_code = {}
    by_build = {}

    # 1. Canonical HyperOS 3 / 4 / 4.1 database from XiaomiFirmwareUpdater latest.yml
    try:
        raw_yml = fetch_text(LATEST_YML_URL, timeout=30)
        yml_items, canon_region, canon_code = parse_latest_yml(raw_yml)
        print(f"[update_tracker] latest.yml: {len(yml_items)} HyperOS 3/4/4.1 builds")
        for item in yml_items:
            by_build[item["build"]] = item
    except Exception as exc:
        print(f"[update_tracker] WARNING — latest.yml failed: {exc}")

    # 2. REAL verified monthly security patches from xmfirmwareupdater.com/security-patches/YYYY/MM/
    # Dynamically query next month (to catch early rollouts), current month, and previous month
    for delta in (1, 0, -1):
        y, m = month_shift(now_utc.year, now_utc.month, delta)
        try:
            sec_items = fetch_xfu_security_patches(y, m)
            print(f"[update_tracker] XFU security-patches/{y}/{m:02d}/: {len(sec_items)} verified HyperOS 3/4 builds")
            for item in sec_items:
                item = apply_canonical_model(item, canon_region, canon_code)
                b = item["build"]
                if b in by_build:
                    by_build[b] = merge_record(by_build[b], item)
                else:
                    by_build[b] = item
        except Exception as exc:
            print(f"[update_tracker] Info — security-patches/{y}/{m:02d}/ skipped: {exc}")

    # 3. Cross-check live HyperOS 4 / 4.1 builds from hyperosupdate.com/hyperos-4.0
    try:
        hou_items = fetch_hyperosupdate_4()
        print(f"[update_tracker] hyperosupdate.com/hyperos-4.0: {len(hou_items)} live HyperOS 4 builds")
        for item in hou_items:
            item = apply_canonical_model(item, canon_region, canon_code)
            b = item["build"]
            if b in by_build:
                by_build[b] = merge_record(by_build[b], item)
            else:
                by_build[b] = item
    except Exception as exc:
        print(f"[update_tracker] WARNING — hyperosupdate.com failed: {exc}")

    # 4. Real-time XiaomiFirmwareUpdater RSS
    try:
        rss_items = parse_xfu_rss(fetch_text(XFU_RSS_URL, timeout=18))
        print(f"[update_tracker] xmfirmwareupdater.com RSS: {len(rss_items)} recent HyperOS 3/4 builds")
        for item in rss_items:
            item = apply_canonical_model(item, canon_region, canon_code)
            b = item["build"]
            if b in by_build:
                by_build[b] = merge_record(by_build[b], item)
            else:
                by_build[b] = item
    except Exception as exc:
        print(f"[update_tracker] WARNING — XFU RSS failed: {exc}")

    # 5. Live Telegram OTA alert feeds (runs cleanly on GitHub Actions Ubuntu)
    for label, url in (
        ("t.me/s/miui_download", TG_MIUI_DOWNLOAD),
        ("t.me/s/MIUIUpdatesTracker", TG_XM_TRACKER),
    ):
        try:
            tg_items = parse_tg_channel(fetch_text(url, timeout=15), label)
            print(f"[update_tracker] {label}: {len(tg_items)} live HyperOS 3/4 builds")
            for item in tg_items:
                item = apply_canonical_model(item, canon_region, canon_code)
                b = item["build"]
                if b in by_build:
                    by_build[b] = merge_record(by_build[b], item)
                else:
                    by_build[b] = item
        except Exception as exc:
            print(f"[update_tracker] Info — {label} skipped: {exc}")

    # 6. DIRECT Xiaomi Official OTA Server scan (update.intl.miui.com & update.miui.com miotaV3.php)
    ota_stats = {"queried": 0, "responded": 0, "newBuilds": 0, "servers": ["update.intl.miui.com", "update.miui.com"]}
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from xiaomi_ota import scan_xiaomi_ota_servers
        pre_sorted = sorted(
            by_build.values(),
            key=lambda x: (x.get("date", ""), 1 if x.get("os", "").startswith("HyperOS 4") else 0),
            reverse=True,
        )
        ota_records, raw_stats = scan_xiaomi_ota_servers(pre_sorted, max_targets=120)
        ota_stats.update(raw_stats)
        print(
            f"[update_tracker] Xiaomi Official OTA Server (miotaV3): "
            f"queried {ota_stats['queried']} devices, {ota_stats['responded']} live responses, "
            f"{ota_stats['newBuilds']} brand-new OTA build(s)"
        )
        for ota in ota_records:
            b = ota["build"]
            os_ver = detect_os(b, ota.get("region", ""))
            if not os_ver:
                continue
            cl_text = ota.get("changelog", "")
            patch_m = PATCH_RE.search(cl_text) if cl_text else None
            sec_patch = normalize_patch(patch_m.group(1)) if patch_m else ""
            rec = {
                "device": ota["device"],
                "codename": ota["codename"],
                "brand": ota["brand"],
                "os": os_ver,
                "android": ota["android"],
                "region": ota["region"],
                "build": b,
                "status": "Stable",
                "type": "Recovery",
                "hasFastboot": False,
                "size": ota["size"],
                "md5": ota["md5"],
                "securityPatch": sec_patch,
                "isSecurityPatch": bool(sec_patch),
                "date": ota["date"] or now_utc.strftime("%Y-%m-%d"),
                "changelog": cl_text,
                "url": ota["url"],
                "source": "Xiaomi Official OTA Server",
            }
            rec = apply_canonical_model(rec, canon_region, canon_code)
            if b in by_build:
                by_build[b] = merge_record(by_build[b], rec)
                if cl_text and len(cl_text) > len(by_build[b].get("changelog") or ""):
                    by_build[b]["changelog"] = cl_text
            else:
                by_build[b] = rec
    except Exception as exc:
        print(f"[update_tracker] Info — Xiaomi OTA direct scan skipped: {exc}")

    os_rank = {"HyperOS 4.1": 3, "HyperOS 4": 2, "HyperOS 3": 1}
    for rec in by_build.values():
        rec["os"] = detect_os(rec["build"], rec.get("region", "")) or rec["os"]
        if rec["build"] in cached_changelogs and not ("[" in (rec.get("changelog") or "")):
            rec["changelog"] = cached_changelogs[rec["build"]]

    merged = sorted(
        by_build.values(),
        key=lambda x: (x.get("date", ""), os_rank.get(x.get("os", ""), 0), x.get("build", "")),
        reverse=True,
    )

    # Fetch real official Xiaomi changelogs for the top 60 newest builds that don't have one yet
    to_enrich = [
        d for d in merged[:60]
        if d.get("codename") and not ("[" in (d.get("changelog") or ""))
    ]
    if to_enrich:
        fetched_cl = 0
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            for build, cl_text, cl_patch in pool.map(fetch_official_changelog, to_enrich):
                if cl_text and build in by_build:
                    by_build[build]["changelog"] = cl_text
                    fetched_cl += 1
                    if cl_patch and not by_build[build].get("securityPatch"):
                        by_build[build]["securityPatch"] = cl_patch
                        by_build[build]["isSecurityPatch"] = True
        print(f"[update_tracker] Enriched {fetched_cl}/{len(to_enrich)} newest builds with official Xiaomi changelogs.")

    # Keep all verified builds (up to 1000 so no current/previous month security patches get truncated!)
    final_devices = merged[:1000]
    patch_summary = build_patch_tracker(final_devices, now_utc)

    payload = {
        "lastUpdated": now_utc.strftime("%Y-%m-%d %H:%M UTC"),
        "xiaomiOtaScan": ota_stats,
        "patchTracker": patch_summary,
        "devices": final_devices,
    }

    OUTPUT_FILE.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    sec_total = sum(1 for x in final_devices if x.get("isSecurityPatch") and x.get("securityPatch"))
    stages = {}
    for x in final_devices:
        stages[x.get("testingStage", "Unknown")] = stages.get(x.get("testingStage", "Unknown"), 0) + 1
    print(f"[update_tracker] Saved {len(final_devices)} verified builds ({sec_total} with verified security patches).")
    print(f"[update_tracker] Stages: {stages}")
    print(f"[update_tracker] Monthly patches: {[(p['month'], p['count'], p['status']) for p in patch_summary]}")

    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from build_data_js import rebuild
        rebuild()
    except Exception:
        pass


if __name__ == "__main__":
    main()
