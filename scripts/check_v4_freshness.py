#!/usr/bin/env python3
"""A5 — Off-VM Dead-Man Watchdog (Read-Only, Zero VM Load, Zero Binance Keys).

Fetches public GitHub Pages status files for V4 10B and checks freshness & halt health:
  - v4_switch.json updated_utc  > MAX_AGE_MIN (default 95 min)
  - v4_live.json   generated_utc > MAX_AGE_MIN (default 95 min)
  - real_pnl.json  generated     > MAX_PNL_MIN (default 110 min)
  - v4_halt.json   status != "OK" or rule_sha256_ok != True

If any check fails, prints exact diagnostics, optionally notifies Telegram (if TELEGRAM_BOT_TOKEN
and TELEGRAM_CHAT_ID env vars are set; never sends in --dry-run mode), and exits non-zero so
GitHub Actions also sends an email alert.
"""
from __future__ import annotations

import os
import sys
import json
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone

BASE = os.environ.get("V4_PAGES_BASE", "https://btctree.github.io/btc-power/").rstrip("/") + "/"
MAX_AGE_MIN = float(os.environ.get("V4_MAX_AGE_MIN", "95"))
MAX_PNL_MIN = float(os.environ.get("V4_MAX_PNL_MIN", "110"))
DRY_RUN = ("--dry-run" in sys.argv) or (os.environ.get("WATCHDOG_DRY_RUN") == "1")


def fetch_json(name: str) -> dict:
    url = f"{BASE}{name}?nc={int(time.time())}"
    req = urllib.request.Request(url, headers={"User-Agent": "v4-offvm-watchdog/1.0"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))


def parse_utc(s: str) -> datetime:
    s = str(s or "").strip().replace(" UTC", "").replace("Z", "")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(s, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    raise ValueError(f"Unparseable UTC timestamp: {s!r}")


def tg_send(msg: str) -> bool:
    tok = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if DRY_RUN or not tok or not chat:
        print("[WATCHDOG DRY/NO-TG]", msg)
        return True
    data = urllib.parse.urlencode({"chat_id": chat, "text": msg, "parse_mode": "HTML"}).encode("utf-8")
    req = urllib.request.Request(f"https://api.telegram.org/bot{tok}/sendMessage", data=data)
    with urllib.request.urlopen(req, timeout=15) as resp:
        return resp.status == 200


def main() -> int:
    now = datetime.now(timezone.utc)
    issues: list[str] = []
    summary: dict[str, object] = {"checked_utc": now.strftime("%Y-%m-%d %H:%M:%S UTC")}

    try:
        sw = fetch_json("v4_switch.json")
        sw_age = (now - parse_utc(sw.get("updated_utc", ""))).total_seconds() / 60.0
        summary["v4_switch_age_min"] = round(sw_age, 1)
        summary["mode"] = sw.get("mode")
        summary["model_pos"] = sw.get("model_pos")
        if sw_age > MAX_AGE_MIN:
            issues.append(f"v4_switch.json stale ({sw_age:.0f}m > {MAX_AGE_MIN:.0f}m)")
    except Exception as exc:
        issues.append(f"v4_switch.json fetch failed: {exc}")

    try:
        lv = fetch_json("v4_live.json")
        lv_age = (now - parse_utc(lv.get("generated_utc", ""))).total_seconds() / 60.0
        summary["v4_live_age_min"] = round(lv_age, 1)
        if lv_age > MAX_AGE_MIN:
            issues.append(f"v4_live.json stale ({lv_age:.0f}m > {MAX_AGE_MIN:.0f}m)")
    except Exception as exc:
        issues.append(f"v4_live.json fetch failed: {exc}")

    try:
        rp = fetch_json("real_pnl.json")
        rp_age = (now - parse_utc(rp.get("generated", ""))).total_seconds() / 60.0
        summary["real_pnl_age_min"] = round(rp_age, 1)
        if rp_age > MAX_PNL_MIN:
            issues.append(f"real_pnl.json stale ({rp_age:.0f}m > {MAX_PNL_MIN:.0f}m)")
    except Exception as exc:
        issues.append(f"real_pnl.json fetch failed: {exc}")

    try:
        hl = fetch_json("v4_halt.json")
        summary["halt_status"] = hl.get("status")
        summary["rule_sha256_ok"] = hl.get("rule_sha256_ok")
        if hl.get("status") != "OK" or not hl.get("rule_sha256_ok"):
            issues.append(f"v4_halt.json alert: status={hl.get('status')}, sha_ok={hl.get('rule_sha256_ok')}")
    except Exception as exc:
        issues.append(f"v4_halt.json fetch failed: {exc}")

    print(json.dumps(summary, indent=2))
    if issues:
        alert = (
            "🚨 <b>Off-VM Watchdog Alert (btc-bot)</b>\n"
            + "\n".join(f"• {x}" for x in issues)
            + f"\nChecked: {summary['checked_utc']}\n"
            "<i>Check Oracle VM btc-bot and Binance resting stop. Read-only monitor.</i>"
        )
        tg_send(alert)
        return 1
    print("[WATCHDOG OK] All V4 feeds fresh and halt status OK.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
