#!/usr/bin/env python3
"""Збирає орбітальні елементи угруповання «Рассвет» і веде архів історії.

Джерела:
  * CelesTrak GP (поточні елементи)   https://celestrak.org/NORAD/elements/gp.php
  * CelesTrak SATCAT (запуски, сходи) https://celestrak.org/satcat/records.php
  * Space-Track gp_history (необов'язково, для заповнення історії з дня запуску)

Запуск:
  python scripts/update.py              # звичайне оновлення
  python scripts/update.py --backfill   # + історія зі Space-Track (потрібні
                                        #   SPACETRACK_USER і SPACETRACK_PASS)
Тільки стандартна бібліотека Python 3.9+.
"""
import json, os, sys, time, urllib.parse, urllib.request, http.cookiejar
from datetime import datetime, timezone
from pathlib import Path

NAME = os.environ.get("CONSTELLATION_NAME", "RASSVET")
ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
UA = {"User-Agent": "rassvet-tracker (GitHub Actions; unofficial hobby project)"}
NOW = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def get(url, opener=None, data=None):
    req = urllib.request.Request(url, data=data, headers=UA)
    for attempt in range(3):
        try:
            with (opener.open if opener else urllib.request.urlopen)(req, timeout=60) as r:
                return r.read().decode("utf-8")
        except Exception as e:  # noqa: BLE001
            code = getattr(e, "code", None)
            if code in (403, 404):  # CelesTrak: «дані ще не оновилися» або нічого не знайдено
                print(f"  {url} -> HTTP {code}, пропускаю")
                return None
            print(f"  спроба {attempt + 1}: {e}")
            time.sleep(10 * (attempt + 1))
    return None


def load(name, default):
    p = DATA / name
    return json.loads(p.read_text("utf-8")) if p.exists() else default


def save(name, obj, compact=False):
    text = json.dumps(obj, ensure_ascii=False, separators=(",", ":") if compact else None, indent=None if compact else 0)
    (DATA / name).write_text(text + "\n", "utf-8")


def add_history(hist, norad, epoch, n, e, i):
    rows = hist["sats"].setdefault(str(norad), [])
    epoch = epoch[:19]
    if any(r[0] == epoch for r in rows):
        return False
    rows.append([epoch, n, e, i])
    rows.sort(key=lambda r: r[0])
    return True


def backfill(hist, norads):
    user, pwd = os.environ.get("SPACETRACK_USER"), os.environ.get("SPACETRACK_PASS")
    if not (user and pwd):
        print("Space-Track: немає SPACETRACK_USER / SPACETRACK_PASS, пропускаю історію")
        return 0
    jar = http.cookiejar.CookieJar()
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    login = get("https://www.space-track.org/ajaxauth/login", op,
                urllib.parse.urlencode({"identity": user, "password": pwd}).encode())
    if login is None or "Failed" in login:
        print("Space-Track: не вдалося увійти")
        return 0
    added = 0
    for k in range(0, len(norads), 20):  # невеликими пачками, щоб не перевищити ліміти
        ids = ",".join(str(x) for x in norads[k:k + 20])
        url = ("https://www.space-track.org/basicspacedata/query/class/gp_history/"
               f"NORAD_CAT_ID/{ids}/orderby/EPOCH%20asc/format/json")
        txt = get(url, op)
        for r in json.loads(txt or "[]"):
            added += add_history(hist, int(r["NORAD_CAT_ID"]), r["EPOCH"], float(r["MEAN_MOTION"]),
                                 float(r["ECCENTRICITY"]), float(r["INCLINATION"]))
        time.sleep(15)
    print(f"Space-Track: додано {added} історичних наборів")
    return added


def main():
    DATA.mkdir(exist_ok=True)
    hist = load("history.json", {"fields": ["epoch", "n", "e", "i"], "sats": {}})
    changed = False

    txt = get(f"https://celestrak.org/satcat/records.php?NAME={NAME}&FORMAT=json")
    if txt and txt.strip().startswith("["):
        sc = json.loads(txt)
        keep = ["OBJECT_NAME", "OBJECT_ID", "NORAD_CAT_ID", "OBJECT_TYPE", "OPS_STATUS_CODE", "LAUNCH_DATE", "DECAY_DATE"]
        sc = [{k: r.get(k) for k in keep} for r in sc if r.get("OBJECT_TYPE") == "PAY"]
        if sc != load("satcat.json", {}).get("satcat"):
            save("satcat.json", {"updated": NOW, "satcat": sc})
            changed = True
        print(f"SATCAT: {len(sc)} апаратів")

    txt = get(f"https://celestrak.org/NORAD/elements/gp.php?NAME={NAME}&FORMAT=json")
    if txt and txt.strip().startswith("["):
        gp = json.loads(txt)
        old = load("elements.json", {}).get("gp", [])
        merged = {g["NORAD_CAT_ID"]: g for g in old}
        new = 0
        for g in gp:
            merged[g["NORAD_CAT_ID"]] = g
            new += add_history(hist, g["NORAD_CAT_ID"], g["EPOCH"], g["MEAN_MOTION"], g["ECCENTRICITY"], g["INCLINATION"])
        decayed = {r["NORAD_CAT_ID"] for r in load("satcat.json", {}).get("satcat", []) if r.get("DECAY_DATE")}
        elems = sorted((g for k, g in merged.items() if k not in decayed), key=lambda g: g["NORAD_CAT_ID"])
        if new or elems != old:
            save("elements.json", {"updated": NOW, "source": "CelesTrak GP", "gp": elems})
            changed = True
        print(f"GP: {len(gp)} наборів, нових в архіві: {new}")

    if "--backfill" in sys.argv:
        ids = sorted({r["NORAD_CAT_ID"] for r in load("satcat.json", {}).get("satcat", [])})
        changed |= backfill(hist, ids) > 0

    if changed:
        hist["updated"] = NOW
        save("history.json", hist, compact=True)
    print("Зміни є" if changed else "Без змін")


if __name__ == "__main__":
    main()
