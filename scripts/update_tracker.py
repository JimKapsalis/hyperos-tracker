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
OUTPUT_FILE = ROOT_DIR / "devices.json"
BUNDLE_FILE = ROOT_DIR / "data" / "bundle.js"

RSS_URL = "https://xmfirmwareupdater.com/releases.xml"
YML_URL = (
    "https://raw.githubusercontent.com/XiaomiFirmwareUpdater/"
    "miui-updates-tracker/master/data/latest.yml"
)
UPDATES_RSS_URL = "https://xiaomitime.com/category/updates/feed/"
# Official Xiaomi OTA query endpoints (Updater-KMP style metadata check)
XIAOMI_OTA_ENDPOINTS = (
    "https://update.intl.miui.com/updates/miotaV3.php",
    "https://update.miui.com/updates/miotaV3.php",
)

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

REGION_MAP = {
    "MI": "Global",
    "EU": "EEA",
    "IN": "India",
    "TR": "Turkey",
    "CN": "China",
    "RU": "Russia",
    "ID": "Indonesia",
    "TW": "Taiwan",
    "JP": "Japan",
    "KR": "Korea",
    "LM": "Latin America",
    "ZA": "South Africa",
    "DC": "China",
    "VF": "EEA",
    "OR": "EEA",
    "TI": "EEA",
    "HG": "EEA",
    "MX": "Latin America",
    "CL": "Latin America",
}

REGION_SUFFIX_RE = re.compile(
    r"\s*(?:"
    r"\((?:Global|EEA|India|Turkey|China|Russia|Indonesia|Taiwan|Japan|Korea|Latin America|South Africa|EEA Global|India Global|Russia Global|Turkey Global|Indonesia Global|Taiwan Global|Japan Global)\)"
    r"|\b(?:EEA Global|India Global|Russia Global|Turkey Global|Indonesia Global|Taiwan Global|Japan Global|Global|EEA|India|Turkey|China|Russia|Indonesia|Taiwan|Japan|Korea)"
    r")\s*$",
    re.IGNORECASE,
)

# Matches HyperOS (OS1/2/3/4/5) and MIUI (V12/13/14/etc.) build strings
HYPEROS_BUILD_RE = re.compile(r"\b(OS(\d+)\.(\d+)\.(\d+)\.(\d+)\.([A-Z]{3})([A-Z]{2})[A-Z0-9]{2})\b")
MIUI_BUILD_RE = re.compile(r"\b(V(\d+)\.(\d+)\.(\d+)\.(\d+)\.([A-Z]{3})([A-Z]{2})[A-Z0-9]{2})\b")
ANY_BUILD_RE = re.compile(r"\b((?:OS|V)\d+\.\d+\.\d+\.\d+\.[A-Z0-9]{7})\b")
TAG_RE = re.compile(r"<[^>]+>")
MAX_DEVICES = 2500


def detect_brand(name: str) -> str:
    upper = name.upper()
    if "POCO" in upper:
        return "POCO"
    if "REDMI" in upper:
        return "Redmi"
    return "Xiaomi"


def detect_os_tag(build: str) -> str:
    m = HYPEROS_BUILD_RE.search(build)
    if m:
        major = int(m.group(2))
        minor = int(m.group(3))
        patch = int(m.group(4))
        if major == 4 and (minor >= 1 or patch >= 100):
            return "HyperOS 4.1"
        if major >= 1:
            return f"HyperOS {major}" + (f".{minor}" if minor > 0 else "")
    m_miui = MIUI_BUILD_RE.search(build)
    if m_miui:
        # Xiaomi numbered early HyperOS 1.0 builds as V816.0.x.0.*
        if m_miui.group(2) == "816":
            return "HyperOS 1"
        return f"MIUI {m_miui.group(2)}"
    if build.startswith("OS"):
        return "HyperOS"
    return "MIUI"


def detect_region(build: str, raw_name: str = "") -> str:
    for rx in (HYPEROS_BUILD_RE, MIUI_BUILD_RE):
        m = rx.search(build)
        if m:
            code = m.group(7)
            if code in REGION_MAP:
                return REGION_MAP[code]

    lower = raw_name.lower()
    for region in ("EEA", "India", "Turkey", "China", "Russia", "Indonesia", "Taiwan", "Japan", "Global"):
        if region.lower() in lower:
            return region
    return "Global"


def detect_status(build: str, branch: str = "", is_pilot_hint: bool = False) -> str:
    b_lower = (branch or "").lower()
    m = HYPEROS_BUILD_RE.search(build)
    if m:
        major = int(m.group(2))
        minor = int(m.group(3))
        patch = int(m.group(4))
        rev = int(m.group(5))
        if major == 4 and patch >= 100:
            return "4.1 Beta"
        if (patch == 0 and rev > 0) or is_pilot_hint:
            return "Mi Pilot"
        if "pilot" in b_lower:
            return "Mi Pilot"
        if any(k in b_lower for k in ("beta", "weekly", "dev")):
            return "Beta"
        if major == 4 and minor >= 1:
            return "Stable"
        return "Stable"

    if is_pilot_hint or "pilot" in b_lower:
        return "Mi Pilot"
    if any(k in b_lower for k in ("beta", "weekly", "dev")):
        return "Beta"
    return "Stable"


def clean_device_name(raw_name: str) -> str:
    name = re.sub(r"\b(?:HyperOS|MIUI)\b", "", raw_name or "", flags=re.IGNORECASE).strip(" -–|:")
    for _ in range(2):
        cleaned = REGION_SUFFIX_RE.sub("", name).strip(" -–|:")
        if cleaned and cleaned != name:
            name = cleaned
        else:
            break
    return re.sub(r"\s+", " ", name).strip()


def normalize_date(raw_date: str) -> str:
    text = (raw_date or "").strip()
    if not text:
        return datetime.now(timezone.utc).strftime("%Y-%m-%d")

    iso_match = re.match(r"^(\d{4}-\d{2}-\d{2})", text)
    if iso_match:
        return iso_match.group(1)

    try:
        dt = email.utils.parsedate_to_datetime(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).strftime("%Y-%m-%d")
    except Exception:
        return text[:10]


def fetch_url(url: str, timeout: int = 25) -> bytes:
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


def normalize_xiaomi_download_url(url: str) -> str:
    u = (url or "").strip()
    if not u:
        return ""
    # Prefer official Xiaomi CDN mirrors (cdnorg/ultimateota/superota) cleanly as-is
    return u


def load_existing() -> dict:
    if OUTPUT_FILE.exists():
        try:
            with OUTPUT_FILE.open("r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, list):
                    return {"lastUpdated": "", "devices": data}
                if isinstance(data, dict) and isinstance(data.get("devices"), list):
                    return data
        except Exception as e:
            print(f"Warning: could not parse existing {OUTPUT_FILE.name}: {e}")
    return {"lastUpdated": "", "devices": []}


def parse_simple_yml_entries(yml_text: str) -> list:
    entries = []
    current = None
    for raw_line in yml_text.splitlines():
        if not raw_line.strip() or raw_line.lstrip().startswith("#"):
            continue
        if raw_line.startswith("- "):
            if current:
                entries.append(current)
            current = {}
            line = raw_line[2:].strip()
        elif current is not None and raw_line.startswith("  "):
            line = raw_line.strip()
        else:
            continue

        if ":" not in line:
            continue
        key, val = line.split(":", 1)
        key = key.strip()
        val = val.strip().strip("'\"")
        current[key] = val

    if current:
        entries.append(current)
    return entries


def fetch_yml_builds() -> tuple:
    """Fetch ALL Xiaomi/Redmi/POCO builds (HyperOS 4.1/4/3/2/1 + MIUI) from XiaomiFirmwareUpdater catalog."""
    raw = fetch_url(YML_URL, timeout=30).decode("utf-8", errors="replace")
    entries = parse_simple_yml_entries(raw)
    by_build = {}
    code_to_device = {}

    for entry in entries:
        version = entry.get("version", "").strip()
        m_any = ANY_BUILD_RE.search(version)
        if not m_any:
            continue

        build = m_any.group(1)
        raw_name = entry.get("name", "")
        device_name = clean_device_name(raw_name) or raw_name
        if not device_name:
            continue

        m_code = re.search(r"(?:OS|V)\d+\.\d+\.\d+\.\d+\.([A-Z]{3})[A-Z0-9]{4}", build)
        if m_code:
            code_to_device.setdefault(m_code.group(1), device_name)

        branch = entry.get("branch", "Stable")
        method = entry.get("method", "Recovery")
        date = normalize_date(entry.get("date", ""))
        link = normalize_xiaomi_download_url(entry.get("link", ""))
        size = entry.get("size", "").strip()
        md5 = entry.get("md5", "").strip()
        android = entry.get("android", "").strip()
        codename = entry.get("codename", "").strip()

        record = {
            "device": device_name,
            "brand": detect_brand(device_name),
            "region": detect_region(build, raw_name),
            "os": detect_os_tag(build),
            "android": android,
            "build": build,
            "status": detect_status(build, branch),
            "method": method,
            "size": size,
            "md5": md5,
            "codename": codename,
            "date": date,
            "url": link,
        }

        prev = by_build.get(build)
        if prev is None:
            by_build[build] = record
        else:
            # Prefer Recovery OTA over Fastboot when both exist for the same build, or newer date
            if record["date"] > prev["date"] or (
                record["date"] == prev["date"]
                and method == "Recovery"
                and prev.get("method") != "Recovery"
            ):
                by_build[build] = record

    return list(by_build.values()), code_to_device


def fetch_rss_builds() -> list:
    """Fetch freshest real-time releases across ALL OS versions from XiaomiFirmwareUpdater RSS."""
    xml_data = fetch_url(RSS_URL, timeout=20)
    root = parse_xml_lenient(xml_data)
    items = []

    for item in root.findall(".//item"):
        title = (item.findtext("title") or "").strip()
        pub_date = (item.findtext("pubDate") or "").strip()
        link = (item.findtext("link") or "").strip()

        m_any = ANY_BUILD_RE.search(title)
        if not m_any:
            continue

        build = m_any.group(1)
        raw_device = title.split(build)[0].strip(" -–|:")
        device_name = clean_device_name(raw_device) or title
        is_pilot = any(
            k in f"{title} {link}".lower()
            for k in ("mi pilot", "pilot", "stable beta", "/beta/")
        )
        branch = "Beta" if is_pilot else "Stable"

        items.append(
            {
                "device": device_name,
                "brand": detect_brand(device_name),
                "region": detect_region(build, raw_device),
                "os": detect_os_tag(build),
                "android": "",
                "build": build,
                "status": detect_status(build, branch, is_pilot),
                "method": "Recovery",
                "size": "",
                "md5": "",
                "codename": "",
                "date": normalize_date(pub_date),
                "url": link,
            }
        )
    return items


def fetch_pilot_updates_rss(code_to_device: dict) -> list:
    """Extract newly announced Mi Pilot, Beta, and security patch builds across HyperOS 1–4.1."""
    xml_data = fetch_url(UPDATES_RSS_URL, timeout=20)
    root = parse_xml_lenient(xml_data)
    items = []

    for item in root.findall(".//item"):
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        pub_date = normalize_date(item.findtext("pubDate") or "")
        body = (
            (item.findtext("description") or "")
            + "\n"
            + (item.findtext("{http://purl.org/rss/1.0/modules/content/}encoded") or "")
        )
        plain = html.unescape(TAG_RE.sub(" ", f"{title}\n{body}"))
        is_pilot_article = bool(
            re.search(r"(?i)mi pilot|pilot release|stable beta|beta tester|hyperos 4\.1 beta", plain)
        )

        seen = set()
        for m in ANY_BUILD_RE.finditer(plain):
            build = m.group(1)
            if build in seen:
                continue
            seen.add(build)
            m_code = re.search(r"(?:OS|V)\d+\.\d+\.\d+\.\d+\.([A-Z]{3})[A-Z0-9]{4}", build)
            if not m_code:
                continue
            device_name = code_to_device.get(m_code.group(1))
            if not device_name:
                continue

            items.append(
                {
                    "device": device_name,
                    "brand": detect_brand(device_name),
                    "region": detect_region(build, device_name),
                    "os": detect_os_tag(build),
                    "android": "",
                    "build": build,
                    "status": detect_status(build, "Mi Pilot" if is_pilot_article else "Stable", is_pilot_article),
                    "method": "OTA",
                    "size": "",
                    "md5": "",
                    "codename": "",
                    "date": pub_date,
                    "url": link,
                }
            )
    return items


def check_official_xiaomi_ota_servers() -> list:
    """
    Lightweight Updater-KMP style probe against Xiaomi's official miotaV3 endpoints
    for unauthenticated public ROM metadata; safely returns [] if encrypted/auth-gated.
    """
    results = []
    # Tracked public codename/version probes (only unencrypted public v1 fallback)
    probe_targets = [
        ("dada_global", "OS3.0.1.0.WOCMIXM", "16", "Global"),
        ("houji_global", "OS2.0.1.0.VNCMIXM", "15", "Global"),
    ]
    for codename, current_ver, android_ver, region in probe_targets:
        payload = json.dumps(
            {
                "d": codename,
                "v": current_ver,
                "c": android_ver,
                "f": "1",
                "l": "en_US",
                "r": "GL" if region == "Global" else "CN",
                "b": "F",
            }
        ).encode("utf-8")
        for endpoint in XIAOMI_OTA_ENDPOINTS[:1]:
            try:
                form = urllib.parse.urlencode({"q": payload.decode("utf-8"), "t": "", "s": "1"}).encode("utf-8")
                req = urllib.request.Request(
                    endpoint,
                    data=form,
                    headers={"User-Agent": "Dalvik/2.1.0 (Linux; U; Android 16; Xiaomi)"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=5) as resp:
                    raw = resp.read().decode("utf-8", errors="ignore")
                if raw.startswith("{"):
                    data = json.loads(raw)
                    latest = data.get("LatestRom") or data.get("CurrentRom") or {}
                    ver = latest.get("version", "")
                    filename = latest.get("filename", "")
                    if ver and ANY_BUILD_RE.search(ver) and filename:
                        dl = f"https://ultimateota.d.miui.com/{ver}/{filename}"
                        results.append(
                            {
                                "device": codename,
                                "brand": "Xiaomi",
                                "region": detect_region(ver, region),
                                "os": detect_os_tag(ver),
                                "android": str(latest.get("codebase", android_ver)),
                                "build": ver,
                                "status": detect_status(ver, "Stable"),
                                "method": "OTA",
                                "size": str(latest.get("filesize", "")),
                                "md5": str(latest.get("md5", "")),
                                "codename": codename,
                                "date": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
                                "url": dl,
                            }
                        )
            except Exception:
                # Encrypted miotaV3 responses require Mi Account auth; fallback cleanly to XFU catalog
                pass
    return results


def merge_record(existing: dict, incoming: dict) -> bool:
    changed = False
    if incoming["date"] > existing.get("date", ""):
        existing["date"] = incoming["date"]
        changed = True

    if existing.get("status") in ("Mi Pilot", "Beta") and incoming.get("status") == "Stable":
        existing["status"] = "Stable"
        changed = True

    for field in ("size", "md5", "android", "codename", "os", "method"):
        if incoming.get(field) and not existing.get(field):
            existing[field] = incoming[field]
            changed = True

    inc_url = incoming.get("url", "")
    cur_url = existing.get("url", "")
    if inc_url and inc_url != cur_url:
        # Prefer direct Xiaomi official CDN links (cdnorg/ultimateota/superota/bigota) or XFU firmware pages
        is_inc_official = any(h in inc_url for h in ("d.miui.com/", "xmfirmwareupdater.com/firmware/"))
        is_cur_official = any(h in cur_url for h in ("d.miui.com/", "xmfirmwareupdater.com/firmware/"))
        if not cur_url or (is_inc_official and not is_cur_official):
            existing["url"] = inc_url
            changed = True

    return changed


def write_static_bundle():
    """Write data/bundle.js so index.html works seamlessly even over file:// or static preview."""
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
    store = load_existing()
    existing_by_build = {}

    for d in store.get("devices", []):
        build = (d.get("build") or "").strip()
        if not build or not ANY_BUILD_RE.search(build):
            continue
        d["device"] = clean_device_name(d.get("device", "")) or d.get("device", "")
        d["date"] = normalize_date(d.get("date", ""))
        d["os"] = detect_os_tag(build)
        d.setdefault("android", "")
        d.setdefault("method", "Recovery")
        d.setdefault("size", "")
        d.setdefault("md5", "")
        d.setdefault("codename", "")
        existing_by_build[build] = d

    initial_snapshot = json.dumps(
        sorted(existing_by_build.values(), key=lambda x: (x.get("date", ""), x.get("build", "")), reverse=True)[:MAX_DEVICES],
        sort_keys=True,
        ensure_ascii=False,
    )

    fetched = []
    code_to_device = {}

    try:
        yml_items, code_to_device = fetch_yml_builds()
        print(f"Fetched {len(yml_items)} builds across all OS versions from XiaomiFirmwareUpdater catalog.")
        fetched.extend(yml_items)
    except Exception as e:
        print(f"Catalog fetch failed: {e}")

    try:
        rss_items = fetch_rss_builds()
        print(f"Fetched {len(rss_items)} recent builds from XiaomiFirmwareUpdater RSS.")
        fetched.extend(rss_items)
    except Exception as e:
        print(f"RSS fetch failed: {e}")

    try:
        pilot_items = fetch_pilot_updates_rss(code_to_device)
        print(f"Fetched {len(pilot_items)} builds from XiaomiTime Updates/Mi Pilot RSS.")
        fetched.extend(pilot_items)
    except Exception as e:
        print(f"Updates RSS fetch failed: {e}")

    try:
        ota_items = check_official_xiaomi_ota_servers()
        if ota_items:
            print(f"Fetched {len(ota_items)} direct builds from Xiaomi OTA servers.")
            fetched.extend(ota_items)
    except Exception as e:
        print(f"Direct OTA probe skipped: {e}")

    added = 0
    updated = 0
    for item in fetched:
        build = item["build"]
        prev = existing_by_build.get(build)
        if prev is None:
            existing_by_build[build] = item
            added += 1
        elif merge_record(prev, item):
            updated += 1

    merged = sorted(
        existing_by_build.values(),
        key=lambda d: (d.get("date", ""), d.get("build", "")),
        reverse=True,
    )[:MAX_DEVICES]

    final_snapshot = json.dumps(merged, sort_keys=True, ensure_ascii=False)
    changed = (final_snapshot != initial_snapshot) or (not OUTPUT_FILE.exists()) or force

    if not changed:
        print(f"No new OS updates detected (total tracked: {len(merged)}). Skipping write.")
        if not BUNDLE_FILE.exists():
            write_static_bundle()
        return

    payload = {
        "lastUpdated": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "devices": merged,
    }

    with OUTPUT_FILE.open("w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)
        f.write("\n")

    write_static_bundle()

    os_counts = {}
    for d in merged:
        os_counts[d["os"]] = os_counts.get(d["os"], 0) + 1
    print(f"Sync complete. Added: {added}, Updated: {updated}, Total saved: {len(merged)}.")
    print(f"OS breakdown: {os_counts}")


if __name__ == "__main__":
    main()
