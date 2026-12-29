import json
import os
import re
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

RSS_URL = "https://xmfirmwareupdater.com/releases.xml"
OUTPUT_FILE = "devices.json"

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
}

def detect_brand(name: str) -> str:
    upper = name.upper()
    if "POCO" in upper:
        return "POCO"
    if "REDMI" in upper:
        return "Redmi"
    return "Xiaomi"

def detect_region(build: str) -> str:
    match = re.search(r"OS4\.\d+\.\d+\.\d+\.[A-Z]{3}([A-Z]{2})XM", build)
    if match:
        return REGION_MAP.get(match.group(1), "Global")
    return "Global"

def detect_status(build: str) -> str:
    if "OS4.0.100." in build:
        return "4.1 Beta"
    return "Stable"

def load_existing() -> dict:
    if os.path.exists(OUTPUT_FILE):
        try:
            with open(OUTPUT_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, list):
                    return {"lastUpdated": "", "devices": data}
                return data
        except Exception:
            pass
    return {"lastUpdated": "", "devices": []}

def fetch_builds() -> list:
    req = urllib.request.Request(RSS_URL, headers={"User-Agent": "HyperOS4-Tracker/1.0"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        xml_data = resp.read()

    root = ET.fromstring(xml_data)
    new_items = []
    for item in root.findall(".//item"):
        title = (item.findtext("title") or "").strip()
        pub_date = (item.findtext("pubDate") or "").strip()
        link = (item.findtext("link") or "").strip()

        build_match = re.search(r"(OS4\.\d+\.\d+\.\d+\.[A-Z0-9]+)", title)
        if not build_match:
            continue

        build = build_match.group(1)
        device_name = title.split(build)[0].replace("HyperOS", "").strip(" -–|:")
        if not device_name:
            device_name = title

        new_items.append({
            "device": device_name,
            "brand": detect_brand(device_name),
            "region": detect_region(build),
            "build": build,
            "status": detect_status(build),
            "date": pub_date[:16] if pub_date else datetime.now(timezone.utc).strftime("%Y-%m-%d"),
            "url": link,
        })
    return new_items

def main():
    store = load_existing()
    existing = store.get("devices", [])
    seen = {d.get("build") for d in existing if d.get("build")}

    try:
        fetched = fetch_builds()
    except Exception as e:
        print(f"Fetch failed: {e}")
        fetched = []

    added = 0
    for item in fetched:
        if item["build"] not in seen:
            existing.insert(0, item)
            seen.add(item["build"])
            added += 1

    store["lastUpdated"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    store["devices"] = existing[:350]

    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(store, f, indent=2, ensure_ascii=False)

    print(f"Sync complete. Added {added} new HyperOS 4 builds.")

if __name__ == "__main__":
    main()
