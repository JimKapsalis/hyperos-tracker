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

RSS_URL = "https://xmfirmwareupdater.com/releases.xml"
YML_URL = (
    "https://raw.githubusercontent.com/XiaomiFirmwareUpdater/"
    "miui-updates-tracker/master/data/latest.yml"
)
PILOT_FEED_URL = "https://xiaomitime.com/category/updates/feed/"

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
}

REGION_SUFFIX_RE = re.compile(
    r"\s*(?:"
    r"\((?:Global|EEA|India|Turkey|China|Russia|Indonesia|Taiwan|Japan|Korea|Latin America|South Africa|EEA Global|India Global|Russia Global|Turkey Global|Indonesia Global|Taiwan Global|Japan Global)\)"
    r"|\b(?:EEA Global|India Global|Russia Global|Turkey Global|Indonesia Global|Taiwan Global|Japan Global|Global|EEA|India|Turkey|China|Russia|Indonesia|Taiwan|Japan|Korea)"
    r")\s*$",
    re.IGNORECASE,
)

BUILD_RE = re.compile(r"(OS4\.(\d+)\.(\d+)\.(\d+)\.([A-Z]{3})([A-Z]{2})[A-Z0-9]{2})")
TAG_RE = re.compile(r"<[^>]+>")
MAX_DEVICES = 500


def detect_brand(name: str) -> str:
    upper = name.upper()
    if "POCO" in upper:
        return "POCO"
    if "REDMI" in upper:
        return "Redmi"
    return "Xiaomi"


def detect_region(build: str, raw_name: str = "") -> str:
    match = BUILD_RE.search(build)
    if match:
        code = match.group(6)
        if code in REGION_MAP:
            return REGION_MAP[code]

    lower = raw_name.lower()
    for region in ("EEA", "India", "Turkey", "China", "Russia", "Indonesia", "Taiwan", "Japan", "Global"):
        if region.lower() in lower:
            return region
    return "Global"


def detect_status(build: str, branch: str = "", is_pilot_hint: bool = False) -> str:
    b_lower = branch.lower()
    match = BUILD_RE.search(build)
    minor = int(match.group(2)) if match else 0
    patch = int(match.group(3)) if match else 0
    rev = int(match.group(4)) if match else 0

    if patch >= 100:
        return "Mi Pilot (4.1)"
    if (patch == 0 and rev > 0) or is_pilot_hint:
        return "Mi Pilot"
    if any(k in b_lower for k in ("pilot", "beta", "weekly")):
        return "Mi Pilot"
    if minor >= 1:
        return "4.1 Stable"
    return "Stable"


def clean_device_name(raw_name: str) -> str:
    name = raw_name.replace("HyperOS", "").strip(" -–|:")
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


def fetch_rss_builds() -> list:
    xml_data = fetch_url(RSS_URL, timeout=20)
    root = parse_xml_lenient(xml_data)
    items = []

    for item in root.findall(".//item"):
        title = (item.findtext("title") or "").strip()
        pub_date = (item.findtext("pubDate") or "").strip()
        link = (item.findtext("link") or "").strip()

        build_match = BUILD_RE.search(title)
        if not build_match:
            continue

        build = build_match.group(1)
        raw_device = title.split(build)[0].strip(" -–|:")
        device_name = clean_device_name(raw_device) or title
        is_pilot = any(
            k in f"{title} {link}".lower()
            for k in ("mi pilot", "pilot", "stable beta", "/beta/", "beta")
        )

        items.append(
            {
                "device": device_name,
                "brand": detect_brand(device_name),
                "region": detect_region(build, raw_device),
                "build": build,
                "status": detect_status(build, "Beta" if is_pilot else "Stable", is_pilot),
                "date": normalize_date(pub_date),
                "url": link,
            }
        )
    return items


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
    """Return (hyperos4_builds, device_code_to_name_map)."""
    raw = fetch_url(YML_URL, timeout=30).decode("utf-8", errors="replace")
    entries = parse_simple_yml_entries(raw)
    by_build = {}
    code_to_device = {}

    for entry in entries:
        version = entry.get("version", "")
        raw_name = entry.get("name", "")
        device_name = clean_device_name(raw_name) or raw_name

        # Build a 3-letter device-code lookup across all builds (e.g. XOC -> Xiaomi 15)
        code_match = re.search(r"OS\d+\.\d+\.\d+\.\d+\.([A-Z]{3})[A-Z]{4}", version)
        if code_match and device_name:
            code_to_device.setdefault(code_match.group(1), device_name)

        build_match = BUILD_RE.search(version)
        if not build_match:
            continue

        build = build_match.group(1)
        code_to_device[build_match.group(5)] = device_name
        branch = entry.get("branch", "Stable")
        method = entry.get("method", "")
        date = normalize_date(entry.get("date", ""))
        link = entry.get("link", "").strip()

        record = {
            "device": device_name,
            "brand": detect_brand(device_name),
            "region": detect_region(build, raw_name),
            "build": build,
            "status": detect_status(build, branch),
            "date": date,
            "url": link,
            "_method": method,
        }

        prev = by_build.get(build)
        if prev is None:
            by_build[build] = record
        else:
            if record["date"] > prev["date"] or (
                record["date"] == prev["date"]
                and method == "Recovery"
                and prev.get("_method") != "Recovery"
            ):
                by_build[build] = record

    results = []
    for rec in by_build.values():
        rec.pop("_method", None)
        results.append(rec)
    return results, code_to_device


def fetch_pilot_feed_builds(code_to_device: dict) -> list:
    """Extract newly announced Mi Pilot & Stable HyperOS 4 builds from XiaomiTime updates RSS."""
    xml_data = fetch_url(PILOT_FEED_URL, timeout=20)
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

        seen_in_article = set()
        for m in BUILD_RE.finditer(plain):
            build = m.group(1)
            if build in seen_in_article:
                continue
            seen_in_article.add(build)
            dev_code = m.group(5)
            device_name = code_to_device.get(dev_code)
            if not device_name:
                # Only ingest builds whose device model can be cleanly resolved
                continue

            status = detect_status(build, "Mi Pilot" if is_pilot_article else "Stable", is_pilot_article)
            items.append(
                {
                    "device": device_name,
                    "brand": detect_brand(device_name),
                    "region": detect_region(build, device_name),
                    "build": build,
                    "status": status,
                    "date": pub_date,
                    "url": link,
                }
            )
    return items


def merge_record(existing: dict, incoming: dict) -> bool:
    """Merge incoming info into existing build record. Returns True if anything changed."""
    changed = False
    if incoming["date"] > existing.get("date", ""):
        existing["date"] = incoming["date"]
        changed = True

    # Upgrade Mi Pilot -> Stable if the exact same build goes public Stable
    if "Pilot" in existing.get("status", "") and incoming.get("status") in ("Stable", "4.1 Stable"):
        existing["status"] = incoming["status"]
        changed = True

    # Prefer official firmware / OTA download links over news article links
    inc_url = incoming.get("url", "")
    cur_url = existing.get("url", "")
    if inc_url and inc_url != cur_url:
        if not cur_url or (
            "xmfirmwareupdater.com/firmware/" in inc_url
            and "xmfirmwareupdater.com/firmware/" not in cur_url
        ) or (
            "miui.com/" in inc_url and "xiaomitime.com" in cur_url
        ):
            existing["url"] = inc_url
            changed = True

    return changed


def main():
    force = "--force" in sys.argv
    store = load_existing()
    existing_devices = store.get("devices", [])
    existing_by_build = {}

    for d in existing_devices:
        build = (d.get("build") or "").strip()
        if not build or not BUILD_RE.search(build):
            continue
        d["device"] = clean_device_name(d.get("device", "")) or d.get("device", "")
        d["date"] = normalize_date(d.get("date", ""))
        # Normalize legacy "4.1 Beta" label to "Mi Pilot (4.1)"
        if d.get("status") == "4.1 Beta":
            d["status"] = "Mi Pilot (4.1)"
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
        print(f"Fetched {len(yml_items)} HyperOS 4 builds from XiaomiFirmwareUpdater catalog.")
        fetched.extend(yml_items)
    except Exception as e:
        print(f"Catalog fetch failed: {e}")

    try:
        rss_items = fetch_rss_builds()
        print(f"Fetched {len(rss_items)} HyperOS 4 builds from XiaomiFirmwareUpdater RSS.")
        fetched.extend(rss_items)
    except Exception as e:
        print(f"RSS fetch failed: {e}")

    try:
        pilot_items = fetch_pilot_feed_builds(code_to_device)
        print(f"Fetched {len(pilot_items)} HyperOS 4 builds from Mi Pilot/Updates RSS.")
        fetched.extend(pilot_items)
    except Exception as e:
        print(f"Mi Pilot RSS fetch failed: {e}")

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
        print(
            f"No new Stable or Mi Pilot builds detected (total tracked: {len(merged)}). Skipping write."
        )
        return

    payload = {
        "lastUpdated": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "devices": merged,
    }

    with OUTPUT_FILE.open("w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)
        f.write("\n")

    pilot_count = sum(1 for d in merged if "Pilot" in d.get("status", "") or "Beta" in d.get("status", ""))
    stable_count = len(merged) - pilot_count
    print(
        f"Sync complete. Added: {added}, Updated: {updated}, Total saved: {len(merged)} "
        f"(Stable: {stable_count}, Mi Pilot: {pilot_count})."
    )


if __name__ == "__main__":
    main()
