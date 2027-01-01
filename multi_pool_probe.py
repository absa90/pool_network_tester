#!/usr/bin/env python3
"""Run the pool network tester against many pools from one machine.

Intended for a cloud server (Ubuntu 24.04) between the farm and the pools.
For every pool line it runs:
  - DNS resolution and an ICMP ping summary (optional mtr report)
  - a timed stratum session with pool_network_tester.py (TCP or SSL)
and writes one CSV (for comparison) and one JSON report (full details).

Requires pool_network_tester.py in the same folder.
Pools file: one pool per line, fields separated by '|':
    label | address | [worker] | [password]
Lines starting with '#' are ignored.

Example:
    python3 multi_pool_probe.py pools.txt --minutes 3
"""
import argparse
import csv
import datetime
import json
import os
import re
import shutil
import socket
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import pool_network_tester as pnt  # noqa: E402


def read_pools(path):
    pools = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = [p.strip() for p in line.split("|")]
            pools.append({
                "label": parts[0],
                "address": parts[1] if len(parts) > 1 else "",
                "user": parts[2] if len(parts) > 2 and parts[2] else None,
                "password": parts[3] if len(parts) > 3 and parts[3] else None,
            })
    return pools


def ping_summary(ip, count):
    if not shutil.which("ping"):
        return None
    try:
        out = subprocess.run(["ping", "-c", str(count), "-i", "0.2", "-W", "2", ip],
                             capture_output=True, text=True, timeout=count * 2 + 15).stdout
    except (subprocess.TimeoutExpired, OSError):
        return None
    res = {}
    loss = re.search(r"([\d.]+)% packet loss", out)
    res["loss_pct"] = float(loss.group(1)) if loss else None
    rtt = re.search(r"= ([\d.]+)/([\d.]+)/([\d.]+)/([\d.]+)", out)
    if rtt:
        res.update(min=float(rtt.group(1)), avg=float(rtt.group(2)),
                   max=float(rtt.group(3)), mdev=float(rtt.group(4)))
    return res


def mtr_report(ip, count=20):
    if not shutil.which("mtr"):
        return None
    try:
        out = subprocess.run(["mtr", "-rwc", str(count), ip],
                             capture_output=True, text=True, timeout=count * 2 + 30).stdout
    except (subprocess.TimeoutExpired, OSError):
        return None
    return "\n".join(out.splitlines()[:60])


def flat(entry):
    r = entry.get("tester") or {}
    det = r.get("details", {})
    lat = det.get("latency_ms") or {}
    ping = entry.get("ping") or {}
    kern = det.get("kernel_rtt_ms") or {}
    tls = det.get("tls") or {}
    tls_info = tls.get("info") or {}
    tls_hs = tls.get("handshake_ms") or {}
    params = {p["key"]: p["value"] for p in r.get("params", [])}
    diffs = det.get("pool_difficulties") or []
    return {
        "label": entry["label"],
        "address": entry["address"],
        "ip": entry.get("ip"),
        "protocol": r.get("protocol"),
        "verdict": r.get("verdict", entry.get("error", "")),
        "score": r.get("score"),
        "tcp_avg_ms": lat.get("avg"),
        "tcp_p95_ms": lat.get("p95"),
        "fail_pct": params.get("fail"),
        "drops": params.get("drops"),
        "retrans_per_min": params.get("retrans"),
        "kernel_rtt_avg_ms": kern.get("avg"),
        "tls_handshake_avg_ms": tls_hs.get("avg"),
        "cert_days_left": tls_info.get("cert_days_left"),
        "ping_avg_ms": ping.get("avg"),
        "ping_loss_pct": ping.get("loss_pct"),
        "jobs": det.get("jobs"),
        "pool_difficulty": diffs[-1] if diffs else None,
    }


def main():
    ap = argparse.ArgumentParser(description="Pool network tester for many pools from one server")
    ap.add_argument("pools_file", help="text file with one pool per line")
    ap.add_argument("--minutes", type=float, default=3.0, help="test length per pool (1-60)")
    ap.add_argument("--probe-every", type=float, default=5.0, help="seconds between TCP probes")
    ap.add_argument("--user", default="test.worker", help="default worker name")
    ap.add_argument("--password", default="x", help="default worker password")
    ap.add_argument("--ping-count", type=int, default=30, help="ICMP packets per pool")
    ap.add_argument("--mtr", action="store_true", help="also save an mtr route report (needs mtr)")
    ap.add_argument("--outdir", default=os.path.join(HERE, "reports"), help="where to save reports")
    args = ap.parse_args()

    minutes = min(60.0, max(1.0, args.minutes))
    os.makedirs(args.outdir, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    json_path = os.path.join(args.outdir, f"pools-{stamp}.json")
    csv_path = os.path.join(args.outdir, f"pools-{stamp}.csv")

    entries = []

    def save():
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(entries, f, ensure_ascii=False, indent=2)
        rows = [flat(e) for e in entries]
        if rows:
            with open(csv_path, "w", encoding="utf-8", newline="") as f:
                w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
                w.writeheader()
                w.writerows(rows)

    for p in read_pools(args.pools_file):
        print(f"== {p['label']}: {p['address']}", flush=True)
        entry = {"label": p["label"], "address": p["address"]}
        entries.append(entry)
        try:
            scheme, host, port = pnt.parse_pool(p["address"])
        except ValueError as ex:
            entry["error"] = f"bad address: {ex}"
            save()
            continue
        try:
            ip = socket.gethostbyname(host)
        except OSError as ex:
            entry["error"] = f"DNS failed: {ex}"
            save()
            continue
        entry["ip"] = ip
        entry["ping"] = ping_summary(ip, args.ping_count)
        if args.mtr:
            entry["mtr"] = mtr_report(ip)

        cfg = {"host": host, "port": port, "tls": scheme == "ssl",
               "user": p["user"] or args.user, "password": p["password"] or args.password,
               "label": p["label"][:60], "minutes": minutes, "probe_every": args.probe_every}
        tester = pnt.Tester(cfg)
        tester.run()
        entry["tester"] = tester.result
        save()
        if tester.result:
            print(f"   verdict: {tester.result['verdict']} (score {tester.result['score']})", flush=True)

    save()
    print(f"\nJSON: {json_path}\nCSV:  {csv_path}", flush=True)
    for e in entries:
        row = flat(e)
        print(f"{row['label']:<20} {row['verdict']:<20} tcp_avg={row['tcp_avg_ms']} "
              f"fail%={row['fail_pct']} drops={row['drops']} ping={row['ping_avg_ms']}", flush=True)


if __name__ == "__main__":
    main()
