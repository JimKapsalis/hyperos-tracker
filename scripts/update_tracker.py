import email.utils
import json
import re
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

BUILD_RE = re.compile(r"(OS4\.\d+\.\d+\.\d+\.[A-Z0-9]+)")
REGION_CODE_RE = re.compile(r"OS4\.\d+\.\d+\.\d+\.[A-Z]{3}([A-Z]{2})[A-Z0-9]{2}")
MAX_DEVICES = 500


def detect_brand(name: str) -> str:
    upper = name.upper()
    if "POCO" in upper:
        return "POCO"
    if "REDMI" in upper:
        return "Redmi"
    return "Xiaomi"


def detect_region(build: str, raw_name: str = "") -> str:
    match = REGION_CODE_RE.search(build)
    if match:
        code = match.group(1)
        if code in REGION_MAP:
            return REGION_MAP[code]

    lower = raw_name.lower()
    for region in ("EEA", "India", "Turkey", "China", "Russia", "Indonesia", "Taiwan", "Japan", "Global"):
        if region.lower() in lower:
            return region
    return "Global"


def detect_status(build: str, branch: str = "") -> str:
    b_lower = branch.lower()
    if "OS4.0.100." in build:
        return "4.1 Beta"
    if build.startswith("OS4.1."):
        return "4.1 Beta" if ("beta" in b_lower or "pilot" in b_lower or "weekly" in b_lower) else "4.1 Stable"
    if "beta" in b_lower or "pilot" in b_lower or "weekly" in b_lower:
        return "Beta"
    return "Stable"


def clean_device_name(raw_name: str) -> str:
    name = raw_name.replace("HyperOS", "").strip(" -–|:")
    # Repeatedly strip trailing region labels (e.g. "Redmi Note 14 Pro+ 5G EEA" -> "Redmi Note 14 Pro+ 5G")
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
    root = ET.fromstring(xml_data)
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
        branch = "Beta" if "/beta/" in link.lower() or "beta" in title.lower() else "Stable"

        items.append(
            {
                "device": device_name,
                "brand": detect_brand(device_name),
                "region": detect_region(build, raw_device),
                "build": build,
                "status": detect_status(build, branch),
                "date": normalize_date(pub_date),
                "url": link,
            }
        )
    return items


def parse_simple_yml_entries(yml_text: str) -> list:
    """Parse flat list-of-mappings YAML without external dependencies."""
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


def fetch_yml_builds() -> list:
    raw = fetch_url(YML_URL, timeout=30).decode("utf-8", errors="replace")
    entries = parse_simple_yml_entries(raw)
    by_build = {}

    for entry in entries:
        version = entry.get("version", "")
        build_match = BUILD_RE.search(version)
        if not build_match:
            continue

        build = build_match.group(1)
        raw_name = entry.get("name", "")
        device_name = clean_device_name(raw_name) or raw_name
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
            # Prefer Recovery OTA entries and newer dates for identical build strings
            if record["date"] > prev["date"] or (
                record["date"] == prev["date"] and method == "Recovery" and prev.get("_method") != "Recovery"
            ):
                by_build[build] = record

    results = []
    for rec in by_build.values():
        rec.pop("_method", None)
        results.append(rec)
    return results


def main():
    store = load_existing()
    existing_by_build = {}

    for d in store.get("devices", []):
        build = (d.get("build") or "").strip()
        if not build or not BUILD_RE.search(build):
            continue
        d["device"] = clean_device_name(d.get("device", "")) or d.get("device", "")
        d["date"] = normalize_date(d.get("date", ""))
        existing_by_build[build] = d

    initial_count = len(existing_by_build)
    fetched = []

    try:
        yml_items = fetch_yml_builds()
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

    added = 0
    for item in fetched:
        build = item["build"]
        prev = existing_by_build.get(build)
        if prev is None:
            existing_by_build[build] = item
            added += 1
        else:
            # Keep fresher date and prefer human-readable firmware page link when available
            if item["date"] > prev.get("date", ""):
                prev["date"] = item["date"]
            if item.get("url") and (
                not prev.get("url") or "xmfirmwareupdater.com/firmware/" in item["url"]
            ):
                prev["url"] = item["url"]
            if item.get("device") and len(item["device"]) < len(prev.get("device", "")):
                prev["device"] = item["device"]

    merged = sorted(
        existing_by_build.values(),
        key=lambda d: (d.get("date", ""), d.get("build", "")),
        reverse=True,
    )[:MAX_DEVICES]

    payload = {
        "lastUpdated": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "devices": merged,
    }

    with OUTPUT_FILE.open("w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)
        f.write("\n")

    print(
        f"Sync complete. Existing: {initial_count}, Added: {added}, Total saved: {len(merged)}."
    )


if __name__ == "__main__":
    main()
