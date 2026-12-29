"""
Direct Xiaomi Official OTA Server Scanner (miotaV3.php) using pure-Python AES-128-CBC.
Queries Xiaomi's production OTA endpoints directly:
  - Global / EEA / IN / RU / ID / TR / TW / JP: https://update.intl.miui.com/updates/miotaV3.php
  - China: https://update.miui.com/updates/miotaV3.php
Zero third-party dependencies.
"""
import base64
import concurrent.futures
import json
import re
import urllib.parse
import urllib.request
from datetime import datetime, timezone

INTL_ENDPOINT = "https://update.intl.miui.com/updates/miotaV3.php"
CN_ENDPOINT = "https://update.miui.com/updates/miotaV3.php"

MIUI_KEY = b"miuiotavalided11"
MIUI_IV = b"0102030405060708"

SBOX = [
    0x63,0x7C,0x77,0x7B,0xF2,0x6B,0x6F,0xC5,0x30,0x01,0x67,0x2B,0xFE,0xD7,0xAB,0x76,
    0xCA,0x82,0xC9,0x7D,0xFA,0x59,0x47,0xF0,0xAD,0xD4,0xA2,0xAF,0x9C,0xA4,0x72,0xC0,
    0xB7,0xFD,0x93,0x26,0x36,0x3F,0xF7,0xCC,0x34,0xA5,0xE5,0xF1,0x71,0xD8,0x31,0x15,
    0x04,0xC7,0x23,0xC3,0x18,0x96,0x05,0x9A,0x07,0x12,0x80,0xE2,0xEB,0x27,0xB2,0x75,
    0x09,0x83,0x2C,0x1A,0x1B,0x6E,0x5A,0xA0,0x52,0x3B,0xD6,0xB3,0x29,0xE3,0x2F,0x84,
    0x53,0xD1,0x00,0xED,0x20,0xFC,0xB1,0x5B,0x6A,0xCB,0xBE,0x39,0x4A,0x4C,0x58,0xCF,
    0xD0,0xEF,0xAA,0xFB,0x43,0x4D,0x33,0x85,0x45,0xF9,0x02,0x7F,0x50,0x3C,0x9F,0xA8,
    0x51,0xA3,0x40,0x8F,0x92,0x9D,0x38,0xF5,0xBC,0xB6,0xDA,0x21,0x10,0xFF,0xF3,0xD2,
    0xCD,0x0C,0x13,0xEC,0x5F,0x97,0x44,0x17,0xC4,0xA7,0x7E,0x3D,0x64,0x5D,0x19,0x73,
    0x60,0x81,0x4F,0xDC,0x22,0x2A,0x90,0x88,0x46,0xEE,0xB8,0x14,0xDE,0x5E,0x0B,0xDB,
    0xE0,0x32,0x3A,0x0A,0x49,0x06,0x24,0x5C,0xC2,0xD3,0xAC,0x62,0x91,0x95,0xE4,0x79,
    0xE7,0xC8,0x37,0x6D,0x8D,0xD5,0x4E,0xA9,0x6C,0x56,0xF4,0xEA,0x65,0x7A,0xAE,0x08,
    0xBA,0x78,0x25,0x2E,0x1C,0xA6,0xB4,0xC6,0xE8,0xDD,0x74,0x1F,0x4B,0xBD,0x8B,0x8A,
    0x70,0x3E,0xB5,0x66,0x48,0x03,0xF6,0x0E,0x61,0x35,0x57,0xB9,0x86,0xC1,0x1D,0x9E,
    0xE1,0xF8,0x98,0x11,0x69,0xD9,0x8E,0x94,0x9B,0x1E,0x87,0xE9,0xCE,0x55,0x28,0xDF,
    0x8C,0xA1,0x89,0x0D,0xBF,0xE6,0x42,0x68,0x41,0x99,0x2D,0x0F,0xB0,0x54,0xBB,0x16,
]
INV_SBOX = [0] * 256
for _i, _v in enumerate(SBOX):
    INV_SBOX[_v] = _i
RCON = [0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36]


def _xtime(a: int) -> int:
    return ((a << 1) ^ 0x1B) & 0xFF if (a & 0x80) else (a << 1)


def _mul(a: int, b: int) -> int:
    p = 0
    for _ in range(8):
        if b & 1:
            p ^= a
        a = _xtime(a)
        b >>= 1
    return p


_M2 = tuple(_mul(i, 2) for i in range(256))
_M3 = tuple(_mul(i, 3) for i in range(256))
_M9 = tuple(_mul(i, 9) for i in range(256))
_M11 = tuple(_mul(i, 11) for i in range(256))
_M13 = tuple(_mul(i, 13) for i in range(256))
_M14 = tuple(_mul(i, 14) for i in range(256))


def _expand_key(key: bytes):
    w = [list(key[i:i + 4]) for i in range(0, 16, 4)]
    for i in range(4, 44):
        temp = w[i - 1][:]
        if i % 4 == 0:
            temp = [SBOX[temp[1]] ^ RCON[i // 4 - 1], SBOX[temp[2]], SBOX[temp[3]], SBOX[temp[0]]]
        w.append([w[i - 4][j] ^ temp[j] for j in range(4)])
    return tuple(tuple(sum(w[i:i + 4], [])) for i in range(0, 44, 4))


_ROUND_KEYS = _expand_key(MIUI_KEY)
_SBOX = tuple(SBOX)
_INV_SBOX = tuple(INV_SBOX)


def _enc_block(blk: bytes) -> bytes:
    rk = _ROUND_KEYS
    sb = _SBOX
    m2, m3 = _M2, _M3
    k = rk[0]
    s0,s1,s2,s3,s4,s5,s6,s7,s8,s9,s10,s11,s12,s13,s14,s15 = (
        blk[0]^k[0], blk[1]^k[1], blk[2]^k[2], blk[3]^k[3],
        blk[4]^k[4], blk[5]^k[5], blk[6]^k[6], blk[7]^k[7],
        blk[8]^k[8], blk[9]^k[9], blk[10]^k[10], blk[11]^k[11],
        blk[12]^k[12], blk[13]^k[13], blk[14]^k[14], blk[15]^k[15],
    )
    for r in range(1, 10):
        t0,t1,t2,t3 = sb[s0], sb[s5], sb[s10], sb[s15]
        t4,t5,t6,t7 = sb[s4], sb[s9], sb[s14], sb[s3]
        t8,t9,t10,t11 = sb[s8], sb[s13], sb[s2], sb[s7]
        t12,t13,t14,t15 = sb[s12], sb[s1], sb[s6], sb[s11]
        k = rk[r]
        s0 = m2[t0]^m3[t1]^t2^t3^k[0]
        s1 = t0^m2[t1]^m3[t2]^t3^k[1]
        s2 = t0^t1^m2[t2]^m3[t3]^k[2]
        s3 = m3[t0]^t1^t2^m2[t3]^k[3]
        s4 = m2[t4]^m3[t5]^t6^t7^k[4]
        s5 = t4^m2[t5]^m3[t6]^t7^k[5]
        s6 = t4^t5^m2[t6]^m3[t7]^k[6]
        s7 = m3[t4]^t5^t6^m2[t7]^k[7]
        s8 = m2[t8]^m3[t9]^t10^t11^k[8]
        s9 = t8^m2[t9]^m3[t10]^t11^k[9]
        s10 = t8^t9^m2[t10]^m3[t11]^k[10]
        s11 = m3[t8]^t9^t10^m2[t11]^k[11]
        s12 = m2[t12]^m3[t13]^t14^t15^k[12]
        s13 = t12^m2[t13]^m3[t14]^t15^k[13]
        s14 = t12^t13^m2[t14]^m3[t15]^k[14]
        s15 = m3[t12]^t13^t14^m2[t15]^k[15]
    k = rk[10]
    return bytes((
        sb[s0]^k[0], sb[s5]^k[1], sb[s10]^k[2], sb[s15]^k[3],
        sb[s4]^k[4], sb[s9]^k[5], sb[s14]^k[6], sb[s3]^k[7],
        sb[s8]^k[8], sb[s13]^k[9], sb[s2]^k[10], sb[s7]^k[11],
        sb[s12]^k[12], sb[s1]^k[13], sb[s6]^k[14], sb[s11]^k[15],
    ))


def _dec_block(blk: bytes) -> bytes:
    rk = _ROUND_KEYS
    isb = _INV_SBOX
    m9, m11, m13, m14 = _M9, _M11, _M13, _M14
    k = rk[10]
    s0,s1,s2,s3,s4,s5,s6,s7,s8,s9,s10,s11,s12,s13,s14,s15 = (
        blk[0]^k[0], blk[1]^k[1], blk[2]^k[2], blk[3]^k[3],
        blk[4]^k[4], blk[5]^k[5], blk[6]^k[6], blk[7]^k[7],
        blk[8]^k[8], blk[9]^k[9], blk[10]^k[10], blk[11]^k[11],
        blk[12]^k[12], blk[13]^k[13], blk[14]^k[14], blk[15]^k[15],
    )
    for r in range(9, 0, -1):
        k = rk[r]
        t0,t1,t2,t3 = isb[s0]^k[0], isb[s13]^k[1], isb[s10]^k[2], isb[s7]^k[3]
        t4,t5,t6,t7 = isb[s4]^k[4], isb[s1]^k[5], isb[s14]^k[6], isb[s11]^k[7]
        t8,t9,t10,t11 = isb[s8]^k[8], isb[s5]^k[9], isb[s2]^k[10], isb[s15]^k[11]
        t12,t13,t14,t15 = isb[s12]^k[12], isb[s9]^k[13], isb[s6]^k[14], isb[s3]^k[15]
        s0 = m14[t0]^m11[t1]^m13[t2]^m9[t3]
        s1 = m9[t0]^m14[t1]^m11[t2]^m13[t3]
        s2 = m13[t0]^m9[t1]^m14[t2]^m11[t3]
        s3 = m11[t0]^m13[t1]^m9[t2]^m14[t3]
        s4 = m14[t4]^m11[t5]^m13[t6]^m9[t7]
        s5 = m9[t4]^m14[t5]^m11[t6]^m13[t7]
        s6 = m13[t4]^m9[t5]^m14[t6]^m11[t7]
        s7 = m11[t4]^m13[t5]^m9[t6]^m14[t7]
        s8 = m14[t8]^m11[t9]^m13[t10]^m9[t11]
        s9 = m9[t8]^m14[t9]^m11[t10]^m13[t11]
        s10 = m13[t8]^m9[t9]^m14[t10]^m11[t11]
        s11 = m11[t8]^m13[t9]^m9[t10]^m14[t11]
        s12 = m14[t12]^m11[t13]^m13[t14]^m9[t15]
        s13 = m9[t12]^m14[t13]^m11[t14]^m13[t15]
        s14 = m13[t12]^m9[t13]^m14[t14]^m11[t15]
        s15 = m11[t12]^m13[t13]^m9[t14]^m14[t15]
    k = rk[0]
    return bytes((
        isb[s0]^k[0], isb[s13]^k[1], isb[s10]^k[2], isb[s7]^k[3],
        isb[s4]^k[4], isb[s1]^k[5], isb[s14]^k[6], isb[s11]^k[7],
        isb[s8]^k[8], isb[s5]^k[9], isb[s2]^k[10], isb[s15]^k[11],
        isb[s12]^k[12], isb[s9]^k[13], isb[s6]^k[14], isb[s3]^k[15],
    ))


def aes_cbc_encrypt(data: bytes) -> bytes:
    pad = 16 - (len(data) % 16)
    data += bytes([pad]) * pad
    out = bytearray()
    prev = MIUI_IV
    for i in range(0, len(data), 16):
        c = _enc_block(bytes(a ^ b for a, b in zip(data[i:i + 16], prev)))
        out.extend(c)
        prev = c
    return bytes(out)


def aes_cbc_decrypt(data: bytes) -> bytes:
    out = bytearray()
    prev = MIUI_IV
    for i in range(0, len(data), 16):
        c = data[i:i + 16]
        p = _dec_block(c)
        out.extend(a ^ b for a, b in zip(p, prev))
        prev = c
    if out and 1 <= out[-1] <= 16:
        return bytes(out[:-out[-1]])
    return bytes(out)


def format_xiaomi_changelog(cl_obj) -> str:
    if not isinstance(cl_obj, dict):
        return ""
    lines = []
    total_len = 0
    for section, body in cl_obj.items():
        header = f"[{section}]"
        txt_list = body.get("txt", []) if isinstance(body, dict) else []
        if not txt_list:
            continue
        if total_len + len(header) > 950 and lines:
            break
        lines.append(header)
        total_len += len(header) + 1
        for item in txt_list:
            line = str(item).strip()
            if not line:
                continue
            if total_len + len(line) > 950 and len(lines) > 1:
                break
            lines.append(line)
            total_len += len(line) + 1
    return "\n".join(lines)


def query_single_device(target: dict) -> list:
    """Query Xiaomi's official miotaV3 server for one (codename, version, region) tuple."""
    codename = (target.get("codename") or "").strip()
    version = (target.get("build") or "").strip()
    region = target.get("region", "Global")
    android = str(target.get("android") or "17").split(".")[0]
    if not codename or not version or not version.startswith(("OS3.", "OS4.")):
        return []

    is_cn = (region == "China")
    endpoint = CN_ENDPOINT if is_cn else INTL_ENDPOINT
    os_prefix = "OS4" if version.startswith("OS4.") else "OS3"

    payload = {
        "id": "",
        "c": android,
        "d": codename,
        "f": "1",
        "ov": os_prefix,
        "l": "zh_CN" if is_cn else "en_US",
        "r": "CN" if is_cn else "GL",
        "v": version,
        "options": {"zone": "1" if is_cn else "2", "cv": version, "previewPlan": "0", "sv": 3},
    }
    raw_json = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    enc_q = base64.b64encode(aes_cbc_encrypt(raw_json)).decode("ascii")
    form = urllib.parse.urlencode({"q": enc_q, "t": "", "s": "1"}).encode("utf-8")

    req = urllib.request.Request(
        endpoint,
        data=form,
        headers={
            "User-Agent": f"Dalvik/2.1.0 (Linux; U; Android {android}; Xiaomi)",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            resp_b64 = resp.read().decode("utf-8", errors="ignore").strip()
        if not resp_b64:
            return []
        decrypted = aes_cbc_decrypt(base64.b64decode(resp_b64)).decode("utf-8", errors="replace")
        data = json.loads(decrypted)
    except Exception:
        return []

    mirrors = data.get("MirrorList") or []
    mirror = next((m for m in mirrors if m.startswith("https://")), "https://ultimateota.d.miui.com")

    found = []
    seen_ver = set()
    for rom_key in ("LatestRom", "CurrentRom"):
        rom = data.get(rom_key)
        if not isinstance(rom, dict):
            continue
        ver = (rom.get("version") or "").strip()
        if not ver or ver in seen_ver or not re.match(r"^OS[34]\.\d+\.\d+\.\d+\.[A-Z]{5}XM$", ver):
            continue
        seen_ver.add(ver)

        fname = (rom.get("filename") or "").split("?")[0].strip()
        dl_url = f"{mirror.rstrip('/')}/{ver}/{fname}" if fname else ""
        size_raw = str(rom.get("filesize") or "").strip()
        if size_raw.endswith("G") and not size_raw.endswith("GB"):
            size_raw = size_raw[:-1] + " GB"
        elif size_raw.endswith("M") and not size_raw.endswith("MB"):
            size_raw = size_raw[:-1] + " MB"

        cl_text = format_xiaomi_changelog(rom.get("changelog"))
        found.append({
            "device": target.get("device", ""),
            "codename": rom.get("device") or codename,
            "brand": target.get("brand", "Xiaomi"),
            "region": region,
            "build": ver,
            "android": str(rom.get("codebase") or target.get("android") or ""),
            "size": size_raw,
            "md5": str(rom.get("md5") or "").strip(),
            "changelog": cl_text,
            "url": dl_url,
            "date": datetime.now(timezone.utc).strftime("%Y-%m-%d") if ver != version else target.get("date", ""),
            "source": "Xiaomi Official OTA Server",
            "isNewFromOta": ver != version,
        })
    return found


def scan_xiaomi_ota_servers(devices: list, max_targets: int = 80) -> tuple:
    """
    Scan Xiaomi's official miotaV3 OTA servers directly across up to `max_targets`
    unique (codename, region) devices (prioritizing newest HyperOS 4 & 3 builds).
    Returns (ota_records, stats_dict).
    """
    targets = []
    seen_cn = set()
    for d in devices:
        cn = (d.get("codename") or "").strip()
        reg = d.get("region", "")
        if not cn or (cn, reg) in seen_cn:
            continue
        seen_cn.add((cn, reg))
        targets.append(d)
        if len(targets) >= max_targets:
            break

    records = []
    responded = 0
    new_builds = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
        for res in pool.map(query_single_device, targets):
            if res:
                responded += 1
                for item in res:
                    if item.get("isNewFromOta"):
                        new_builds += 1
                    records.append(item)

    return records, {"queried": len(targets), "responded": responded, "newBuilds": new_builds}
