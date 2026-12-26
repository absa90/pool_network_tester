#!/usr/bin/env python3
"""Mining-pool network quality tester (Python standard library only).

Measures the network path to a stratum pool (plain TCP or TLS/SSL) for a
user-chosen duration and estimates how suitable the connection is for mining.
No hashing is done, so CPU load and heat are negligible.

Works on Android (Termux), Windows and Linux with Python 3.8+.
Web UI: http://127.0.0.1:8080  (change with --port)

Designed with Claude (Claude Haiku 5.5) by Anthropic - https://claude.ai
"""
import argparse
import json
import os
import re
import shutil
import socket
import ssl
import statistics
import struct
import subprocess
import threading
import time
import urllib.request
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HOST, PORT = "127.0.0.1", 8080
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
RESULTS_FILE = os.path.join(BASE_DIR, "pool_network_results.jsonl")
MIN_MINUTES, MAX_MINUTES = 1, 60
IDLE_TIMEOUT = 180                              # s without any data from pool = dead link
TCP_INFO = getattr(socket, "TCP_INFO", None)    # Linux / Android kernels only
VERSION = "1.0"


# ---------------------------------------------------------------- helpers
def parse_pool(text):
    """Accepts 'host:port', 'stratum+tcp://host:port' or 'stratum+ssl://host:port'.
    Returns (scheme, host, port) where scheme is 'tcp' or 'ssl'."""
    raw = str(text).strip()
    scheme = "tcp"
    m = re.match(r"^([a-zA-Z+]+)://", raw)
    if m:
        proto = m.group(1).lower()
        if "ssl" in proto or "tls" in proto:
            scheme = "ssl"
        raw = raw[m.end():]
    rest = raw.split("/")[0].strip()
    host, sep, port = rest.rpartition(":")
    if not sep or not host or not port.isdigit():
        raise ValueError("پورت را هم وارد کنید، مثلاً btc.viabtc.top:3333")
    return scheme, host, int(port)


def stats(values):
    if not values:
        return None
    v = sorted(values)
    n = len(v)

    def pct(p):
        return v[min(n - 1, int(round(p / 100 * (n - 1))))]

    return {"n": n, "min": round(v[0], 1), "avg": round(sum(v) / n, 1),
            "p50": round(pct(50), 1), "p95": round(pct(95), 1), "max": round(v[-1], 1),
            "stdev": round(statistics.pstdev(v), 1) if n > 1 else 0.0}


def jitter(values):
    """Mean absolute difference between consecutive samples (ms)."""
    if len(values) < 2:
        return None
    d = [abs(b - a) for a, b in zip(values, values[1:])]
    return round(sum(d) / len(d), 1)


def public_ip():
    try:
        with urllib.request.urlopen("https://api.ipify.org?format=json", timeout=6) as r:
            return json.load(r).get("ip")
    except Exception:
        return None


def _termux_json(cmd):
    if not shutil.which(cmd[0]):
        return None
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=8).stdout
        return json.loads(out)
    except Exception:
        return None


def net_info():
    info = {}
    tel = _termux_json(["termux-telephony-deviceinfo"])
    if tel:
        info["operator"] = tel.get("network_operator_name")
        info["network_type"] = tel.get("network_type")
    wifi = _termux_json(["termux-wifi-connectioninfo"])
    if wifi:
        info["wifi_ssid"] = wifi.get("ssid")
    return info


def tcp_info(sock):
    """Kernel's view of the connection (Linux / Android). None elsewhere."""
    if TCP_INFO is None or sock is None:
        return None
    try:
        raw = sock.getsockopt(socket.IPPROTO_TCP, TCP_INFO, 256)
    except (OSError, ValueError):
        return None
    if len(raw) < 104:
        return None

    def u(off):
        return struct.unpack_from("<I", raw, off)[0]

    return {"rtt_ms": u(68) / 1000.0,       # tcpi_rtt (microseconds)
            "lost": u(32),                  # tcpi_lost
            "total_retrans": u(100)}        # tcpi_total_retrans


def open_pool_socket(ip, host, port, tls, timeout):
    """Open TCP (and TLS if requested). Returns (sock, tcp_ms, tls_ms, tls_info).
    Certificate verification is always on. Raises OSError / ssl errors."""
    t0 = time.time()
    raw = socket.create_connection((ip, port), timeout=timeout)
    tcp_ms = (time.time() - t0) * 1000
    if not tls:
        return raw, tcp_ms, None, None
    try:
        ctx = ssl.create_default_context()
        t1 = time.time()
        s = ctx.wrap_socket(raw, server_hostname=host)
        tls_ms = (time.time() - t1) * 1000
    except Exception:
        raw.close()
        raise
    info = {"version": s.version(), "cipher": (s.cipher() or ("",))[0]}
    try:
        cert = s.getpeercert() or {}
        days = (ssl.cert_time_to_seconds(cert["notAfter"]) - time.time()) / 86400
        info["cert_days_left"] = round(days, 1)
    except Exception:
        info["cert_days_left"] = None
    return s, tcp_ms, tls_ms, info


# ---------------------------------------------------------------- scoring
# (upper limit, score). Values above the last limit score 10.
BANDS = {
    "latency": [(80, 100), (120, 85), (160, 70), (220, 50), (300, 30)],
    "jitter":  [(8, 100), (20, 85), (40, 65), (80, 40), (150, 20)],
    "fail":    [(0, 100), (1, 80), (3, 55), (8, 30), (20, 10)],
    "drops":   [(0, 100), (1, 80), (3, 50), (6, 25)],          # per hour (tests >= 30 min)
    "drops_count": [(0, 100), (1, 70), (2, 40), (4, 20)],      # raw count (shorter tests)
    "retrans": [(0.5, 100), (2, 80), (5, 55), (15, 30), (40, 10)],
    "stale":   [(0.5, 100), (1, 85), (2, 70), (4, 50), (8, 30)],
    "dns":     [(30, 100), (80, 85), (150, 65), (300, 40), (600, 20)],
}
WEIGHTS = {"latency": 25, "jitter": 15, "fail": 15, "drops": 15,
           "retrans": 15, "stale": 10, "dns": 5}
LABELS = {"latency": "تأخیر TCP (میانگین)", "jitter": "نوسان تأخیر (jitter)",
          "fail": "درصد اتصال ناموفق", "drops": "قطع اتصال",
          "retrans": "بازارسال TCP در دقیقه", "stale": "برآورد ریسک stale",
          "dns": "زمان DNS (میانگین)"}
UNITS = {"latency": "ms", "jitter": "ms", "fail": "%", "drops": "/h",
         "retrans": "/min", "stale": "%", "dns": "ms"}
LEVELS = ["ناپایدار", "ضعیف", "متوسط", "خوب", "عالی"]


def band(key, value):
    if value is None:
        return None
    for limit, score in BANDS[key]:
        if value <= limit:
            return score
    return 10


def level_for(score):
    if score >= 85:
        return 4
    if score >= 70:
        return 3
    if score >= 50:
        return 2
    if score >= 30:
        return 1
    return 0


def build_result(snap, cfg):
    el = max(snap["elapsed"], 1.0)
    hours = el / 3600
    minutes = el / 60
    probes = snap["probes"]
    ok = [p["ms"] for p in probes if p["ms"] is not None]
    fail_pct = round(100 * (len(probes) - len(ok)) / len(probes), 2) if probes else None
    lat = stats(ok)
    jit = jitter(ok)

    # kernel retransmissions, counted per connection
    retr, prev, prev_conn, krtt = 0, None, None, []
    for k in snap["kern"]:
        krtt.append(k["rtt_ms"])
        if k["conn"] != prev_conn:
            prev, prev_conn = None, k["conn"]
        if prev is not None and k["total_retrans"] >= prev:
            retr += k["total_retrans"] - prev
        prev = k["total_retrans"]
    retr_pm = round(retr / minutes, 2) if snap["kern"] else None
    kstats = stats(krtt)

    times = snap["job_times"]
    gaps = [b - a for a, b in zip(times, times[1:])]
    job_int = round(statistics.mean(gaps), 1) if gaps else None
    dns = stats([d["ms"] for d in snap["dns"]])

    # Rough model: a share is stale if the pool switches job during the one-way trip.
    one_way_s = (lat["avg"] / 2000) if lat else None
    stale = round(min(100.0, 100 * one_way_s / job_int), 2) if (one_way_s and job_int) else None
    drops_ph = round(len(snap["drops"]) / hours, 2)
    long_test = el >= 1800
    drop_value = drops_ph if long_test else len(snap["drops"])
    drop_unit = "/h" if long_test else "قطع"

    values = {"latency": lat["avg"] if lat else None, "jitter": jit, "fail": fail_pct,
              "drops": drop_value, "retrans": retr_pm, "stale": stale,
              "dns": dns["avg"] if dns else None}
    params, num, den = [], 0.0, 0.0
    for key in WEIGHTS:
        v = values[key]
        if key == "drops":
            sc = band("drops" if long_test else "drops_count", v)
        else:
            sc = band(key, v)
        if sc is not None:
            num += sc * WEIGHTS[key]
            den += WEIGHTS[key]
        params.append({"key": key, "label": LABELS[key], "value": v,
                       "unit": drop_unit if key == "drops" else UNITS[key],
                       "score": sc, "weight": WEIGHTS[key]})
    score = round(num / den, 1) if den else None

    if score is None or not ok:
        verdict = "نامعلوم (پاسخی از پول دریافت نشد)"
    else:
        lvl = level_for(score)
        if fail_pct is not None and fail_pct >= 20:
            lvl = 0                      # cap: too many failed connects
        if (long_test and drops_ph >= 6) or (not long_test and len(snap["drops"]) >= 4):
            lvl = min(lvl, 2)            # cap: frequent drops
        if not times:
            lvl = min(lvl, 1)            # cap: no job ever received
        verdict = LEVELS[lvl]

    tls_hs = stats(snap["tls_hs"])
    return {
        "time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(snap["started"])),
        "label": cfg["label"],
        "protocol": "SSL/TLS" if cfg["tls"] else "TCP",
        "pool": f"{cfg['host']}:{cfg['port']}",
        "worker": cfg["user"],
        "ip": snap["ip"],
        "ip_changes": snap["ip_changes"],
        "network": snap["nets"][-1]["info"] if snap["nets"] else {},
        "duration_s": round(el),
        "probe_every_s": cfg["probe_every"],
        "stop_reason": snap["stop_reason"],
        "score": score,
        "verdict": verdict,
        "params": params,
        "details": {
            "probes": len(probes),
            "probe_failures": len(probes) - len(ok),
            "latency_ms": lat,
            "jitter_ms": jit,
            "dns_ms": dns,
            "kernel_rtt_ms": kstats,
            "retrans_total": retr,
            "jobs": len(times),
            "job_interval_s": job_int,
            "pool_difficulties": snap["diffs"],
            "tls": {"enabled": cfg["tls"], "info": snap["tls_info"], "handshake_ms": tls_hs},
            "connects": snap["connects"],
            "drops": snap["drops"],
        },
    }


# ---------------------------------------------------------------- tester
class Tester:
    def __init__(self, cfg):
        self.cfg = cfg
        self.mu = threading.Lock()
        self.send_mu = threading.Lock()
        self.stop_evt = threading.Event()
        self.logs = deque(maxlen=300)
        self.status = "running"
        self.result = None
        self.t0 = time.time()
        self.deadline = self.t0 + cfg["minutes"] * 60
        self.ip_addr = None
        self.ip = None
        self.sock = None
        self.alive = False
        self.conn_id = 0
        self.last_rx = 0.0
        self.drop_reason = None
        self.pending = {}
        self.next_id = 1
        self.finished = False
        self.stop_reason = None
        self.probes, self.kern, self.dns = [], [], []
        self.drops, self.connects = [], []
        self.job_times, self.diffs, self.nets, self.ip_changes = [], [], [], []
        self.tls_info, self.tls_hs = {}, []

    def log(self, msg):
        self.logs.append(f"{time.strftime('%H:%M:%S')}  {msg}")

    def should_continue(self):
        return not self.stop_evt.is_set() and time.time() < self.deadline

    def add_drop(self, reason):
        with self.mu:
            self.drops.append({"t": round(time.time(), 1), "reason": reason, "down_s": None})
        self.log(f"DROP: {reason}")

    def send(self, obj):
        data = (json.dumps(obj) + "\n").encode()
        with self.send_mu:
            self.sock.sendall(data)

    def call(self, method, params, timeout=15):
        with self.mu:
            mid = self.next_id
            self.next_id += 1
            entry = {"sent": time.time(), "evt": threading.Event()}
            self.pending[mid] = entry
        self.send({"id": mid, "method": method, "params": params})
        if not entry["evt"].wait(timeout):
            raise RuntimeError(f"no response to {method}")
        return entry

    def handle(self, msg):
        m = msg.get("method")
        if m == "mining.notify":
            with self.mu:
                self.job_times.append(time.time())
            self.log(f"job {msg['params'][0]}{' (clean)' if msg['params'][8] else ''}")
        elif m == "mining.set_difficulty":
            with self.mu:
                self.diffs.append(float(msg["params"][0]))
            self.log(f"pool difficulty = {msg['params'][0]}")
        elif m is None and msg.get("id") is not None:
            with self.mu:
                e = self.pending.pop(msg["id"], None)
            if e is not None:
                e["resp"] = msg
                e["rtt"] = (time.time() - e["sent"]) * 1000
                e["evt"].set()

    def reader(self, sock):
        buf = b""
        reason = "connection closed"
        while self.alive:
            try:
                chunk = sock.recv(4096)
            except socket.timeout:
                continue
            except OSError as ex:
                reason = f"socket error: {ex}"
                break
            if not chunk:
                reason = "pool closed the connection"
                break
            self.last_rx = time.time()
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                if not line.strip():
                    continue
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                self.handle(msg)
        if self.alive:
            self.drop_reason = reason
        self.alive = False

    def connect_and_serve(self):
        sock, tcp_ms, tls_ms, tinfo = open_pool_socket(
            self.ip_addr, self.cfg["host"], self.cfg["port"], self.cfg["tls"], 10)
        sock.settimeout(5)
        with self.mu:
            self.sock = sock
            self.conn_id += 1
            self.alive = True
            self.last_rx = time.time()
            self.drop_reason = None
            if tinfo:
                self.tls_info = tinfo
            if tls_ms is not None:
                self.tls_hs.append(tls_ms)
        try:
            threading.Thread(target=self.reader, args=(sock,), daemon=True).start()
            sub = self.call("mining.subscribe", ["net-tester/1.0"])
            if not sub["resp"].get("result"):
                raise RuntimeError(f"subscribe refused: {sub['resp'].get('error')}")
            auth = self.call("mining.authorize", [self.cfg["user"], self.cfg["password"]])
            if auth["resp"].get("result") is not True:
                raise RuntimeError(f"authorize refused: {auth['resp'].get('error')}")

            t_auth = time.time()
            with self.mu:
                n0 = len(self.job_times)
            while self.alive and self.should_continue() and time.time() - t_auth < 90:
                with self.mu:
                    if len(self.job_times) > n0:
                        break
                time.sleep(0.2)
            with self.mu:
                got = len(self.job_times) > n0
                first = round(self.job_times[n0] - t_auth, 2) if got else None
                self.connects.append({"t": round(time.time(), 1),
                                      "tcp_ms": round(tcp_ms, 1),
                                      "tls_ms": round(tls_ms, 1) if tls_ms is not None else None,
                                      "sub_ms": round(sub["rtt"], 1),
                                      "auth_ms": round(auth["rtt"], 1),
                                      "first_job_s": first})
                for d in reversed(self.drops):
                    if d["down_s"] is None:
                        d["down_s"] = round(time.time() - d["t"], 1)
                        break
            self.log(f"connected: tcp {tcp_ms:.0f} ms"
                     + (f", tls {tls_ms:.0f} ms" if tls_ms is not None else "")
                     + f", subscribe {sub['rtt']:.0f} ms, authorize {auth['rtt']:.0f} ms, "
                     f"first job {first} s")

            while self.alive and self.should_continue():
                if time.time() - self.last_rx > IDLE_TIMEOUT:
                    self.drop_reason = f"no data from pool for {IDLE_TIMEOUT} s"
                    self.alive = False
                    break
                time.sleep(0.5)
            if not self.should_continue():
                return
            self.add_drop(self.drop_reason or "connection closed")
        finally:
            self.alive = False
            try:
                sock.close()
            except Exception:
                pass

    def session_loop(self):
        while self.should_continue():
            try:
                self.connect_and_serve()
            except Exception as ex:
                if self.should_continue():
                    self.add_drop(f"connect/handshake failed: {ex}")
            if self.should_continue():
                time.sleep(3)

    def probe_loop(self):
        step = self.cfg["probe_every"]
        last_net = last_ip = 0.0
        while not self.finished:
            t = time.time()
            ms = tls_ms = None
            try:
                s, tcp_ms, tls_ms, _ = open_pool_socket(
                    self.ip_addr, self.cfg["host"], self.cfg["port"], self.cfg["tls"], 5)
                s.close()
                ms = tcp_ms
            except OSError:
                ms = tls_ms = None
            with self.mu:
                self.probes.append({"t": round(t, 1),
                                    "ms": round(ms, 1) if ms is not None else None,
                                    "tls_ms": round(tls_ms, 1) if tls_ms is not None else None})
                if tls_ms is not None:
                    self.tls_hs.append(tls_ms)
                sock = self.sock if self.alive else None
                conn = self.conn_id
            info = tcp_info(sock)
            if info:
                with self.mu:
                    self.kern.append({"t": round(t, 1), "conn": conn, **info})
            if t - last_net >= 60:
                last_net = t
                snap = {"t": round(t, 1), "info": net_info()}
                with self.mu:
                    self.nets.append(snap)
            if t - last_ip >= 300:
                last_ip = t
                ip = public_ip()
                if ip:
                    with self.mu:
                        if self.ip and ip != self.ip:
                            self.ip_changes.append({"t": round(t, 1), "from": self.ip, "to": ip})
                            self.log(f"public IP changed: {self.ip} -> {ip}")
                        self.ip = ip
            time.sleep(step)

    def run(self):
        try:
            self.ip = public_ip()
            self.nets.append({"t": round(time.time(), 1), "info": net_info()})
            for _ in range(3):
                t = time.time()
                self.ip_addr = socket.gethostbyname(self.cfg["host"])
                self.dns.append({"t": round(t, 1), "ms": round((time.time() - t) * 1000, 1)})
                time.sleep(0.5)
            proto = "SSL/TLS" if self.cfg["tls"] else "TCP"
            self.log(f"protocol {proto}, public IP {self.ip}, pool address {self.ip_addr}, "
                     f"test length {self.cfg['minutes']} min")
            threading.Thread(target=self.probe_loop, daemon=True).start()
            self.session_loop()
            if self.stop_reason is None:
                self.stop_reason = ("time limit reached" if time.time() >= self.deadline
                                    else "stopped by user")
        except Exception as ex:
            self.stop_reason = f"error: {ex}"
            self.log(f"ERROR: {ex}")
        finally:
            self.finish()

    def finish(self):
        self.finished = True
        self.stop_evt.set()
        with self.mu:
            snap = {"started": self.t0, "elapsed": time.time() - self.t0,
                    "stop_reason": self.stop_reason or "unknown",
                    "probes": list(self.probes), "kern": list(self.kern),
                    "dns": list(self.dns), "drops": list(self.drops),
                    "connects": list(self.connects), "job_times": list(self.job_times),
                    "diffs": list(self.diffs), "nets": list(self.nets), "ip": self.ip,
                    "ip_changes": list(self.ip_changes),
                    "tls_info": dict(self.tls_info), "tls_hs": list(self.tls_hs)}
        self.result = build_result(snap, self.cfg)
        try:
            os.makedirs(os.path.dirname(RESULTS_FILE), exist_ok=True)
            with open(RESULTS_FILE, "a", encoding="utf-8") as f:
                f.write(json.dumps(self.result, ensure_ascii=False) + "\n")
        except OSError as ex:
            self.log(f"WARN: failed to save result file: {ex}")
        self.log(f"finished: score {self.result['score']} ({self.result['verdict']})")
        self.status = "done"


# ---------------------------------------------------------------- web server
CURRENT = None
CUR_LOCK = threading.Lock()


def start_session(d):
    global CURRENT
    try:
        scheme, host, port = parse_pool(str(d.get("pool", "")))
        minutes = min(MAX_MINUTES, max(MIN_MINUTES, float(d.get("minutes", 10))))
        probe_every = min(60.0, max(1.0, float(d.get("probe_every", 5))))
    except (TypeError, ValueError) as ex:
        return {"ok": False, "error": str(ex)}
    cfg = {"host": host, "port": port, "tls": scheme == "ssl",
           "user": str(d.get("user") or "test"),
           "password": str(d.get("password") or "x"),
           "label": str(d.get("label") or "")[:60],
           "minutes": minutes, "probe_every": probe_every}
    with CUR_LOCK:
        if CURRENT is not None and CURRENT.status == "running":
            return {"ok": False, "error": "a test is already running"}
        CURRENT = Tester(cfg)
        threading.Thread(target=CURRENT.run, daemon=True).start()
    return {"ok": True, "protocol": "SSL/TLS" if cfg["tls"] else "TCP"}


def stop_session():
    t = CURRENT
    if t is not None and t.status == "running":
        t.stop_reason = t.stop_reason or "stopped by user"
        t.stop_evt.set()
        return {"ok": True}
    return {"ok": False, "error": "nothing is running"}


def status_payload():
    t = CURRENT
    if t is None:
        return {"status": "idle"}
    with t.mu:
        probes = list(t.probes)
        drops = len(t.drops)
        jobs = len(t.job_times)
        kern = t.kern[-1] if t.kern else None
        connected = t.alive
        ip = t.ip
        tls_info = dict(t.tls_info)
    ok = [p["ms"] for p in probes if p["ms"] is not None]
    recent = [p["ms"] for p in probes[-60:] if p["ms"] is not None]
    return {
        "status": t.status,
        "protocol": "SSL/TLS" if t.cfg["tls"] else "TCP",
        "elapsed": round(time.time() - t.t0),
        "limit": round(t.cfg["minutes"] * 60),
        "live": {"connected": connected, "probes": len(probes),
                 "fail_pct": round(100 * (len(probes) - len(ok)) / len(probes), 1) if probes else None,
                 "last_ms": ok[-1] if ok else None,
                 "avg60_ms": round(sum(recent) / len(recent), 1) if recent else None,
                 "drops": drops, "jobs": jobs,
                 "kernel_rtt_ms": round(kern["rtt_ms"], 1) if kern else None,
                 "retrans_total": kern["total_retrans"] if kern else None,
                 "tls_version": tls_info.get("version"),
                 "cert_days_left": tls_info.get("cert_days_left"),
                 "ip": ip},
        "series": [p["ms"] for p in probes[-200:]],
        "logs": list(t.logs),
        "result": t.result,
    }


def load_history():
    rows = []
    if os.path.exists(RESULTS_FILE):
        with open(RESULTS_FILE, encoding="utf-8") as f:
            for line in f:
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    pass
    return rows[-50:][::-1]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, code, body, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    def do_GET(self):
        if self.path == "/":
            self._send(200, PAGE.encode("utf-8"), "text/html; charset=utf-8")
        elif self.path == "/api/status":
            self._json(status_payload())
        elif self.path == "/api/history":
            self._json(load_history())
        else:
            self._json({"error": "not found"}, 404)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        try:
            data = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            return self._json({"ok": False, "error": "bad json"}, 400)
        if self.path == "/api/start":
            self._json(start_session(data))
        elif self.path == "/api/stop":
            self._json(stop_session())
        else:
            self._json({"error": "not found"}, 404)


PAGE = """<!DOCTYPE html>
<html lang="fa" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>تستر کیفیت اتصال به استخر</title>
<style>
 body{font-family:Tahoma,sans-serif;background:#0f1115;color:#e6e6e6;margin:0;padding:12px}
 h1{font-size:18px;margin:4px 0 8px} h2{font-size:15px;margin:4px 0}
 .card{background:#1a1d24;border-radius:10px;padding:12px;margin-bottom:12px}
 label{display:block;font-size:13px;margin-top:8px;color:#9aa4b2}
 input{width:100%;box-sizing:border-box;padding:8px;border-radius:6px;border:1px solid #333;background:#0f1115;color:#fff}
 .row{display:flex;gap:8px} .row>div{flex:1}
 button{padding:10px;border:0;border-radius:8px;font-size:15px;margin-top:10px;flex:1;color:#fff}
 .go{background:#2e7d32} .stop{background:#b71c1c}
 .grid{display:grid;grid-template-columns:1fr 1fr 1fr;gap:6px}
 .kpi{background:#0f1115;border-radius:8px;padding:6px;text-align:center;font-size:12px;color:#9aa4b2}
 .kpi b{display:block;font-size:17px;color:#fff;direction:ltr}
 pre{background:#0a0c10;padding:8px;border-radius:6px;max-height:240px;overflow:auto;font-size:12px;direction:ltr;text-align:left;white-space:pre-wrap}
 table{width:100%;border-collapse:collapse;font-size:12px} td,th{border-bottom:1px solid #2a2e37;padding:5px;text-align:center}
 .bar{height:8px;background:#2a2e37;border-radius:4px;overflow:hidden;min-width:60px}
 .bar div{height:100%}
 .verdict{font-size:26px;font-weight:bold;text-align:center;margin:6px 0}
 .hint{color:#9aa4b2;font-size:12px;line-height:1.8}
 .example{background:#0a0c10;border-radius:6px;padding:8px;direction:ltr;text-align:left;font-size:12px;white-space:pre-wrap}
 .footer{color:#6b7280;font-size:11px;text-align:center;line-height:1.8}
 svg{width:100%;height:100px;background:#0a0c10;border-radius:6px}
</style>
</head>
<body>
<div class="card">
 <h1>تستر کیفیت اتصال به استخر ماینینگ</h1>
 <label>آدرس استخر</label>
 <input id="pool" dir="ltr" placeholder="btc.viabtc.top:3333">
 <div class="hint">
  <b>سه حالت پشتیبانی می‌شود:</b>
  اگر پیشوند ننویسید، اتصال TCP ساده است. پورت همیشه لازم است.
  <div class="example">btc.viabtc.top:3333
stratum+tcp://btc.viabtc.top:3333
stratum+ssl://HOST:PORT  (آدرس SSL را از صفحه‌ی راهنمای همان پول بگیرید)</div>
 </div>
 <div class="row">
  <div><label>نام کاربری / ورکر</label><input id="user" dir="ltr"></div>
  <div><label>رمز</label><input id="password" dir="ltr" value="x"></div>
 </div>
 <div class="row">
  <div><label>برچسب (مثلاً MCI-VPN-FR)</label><input id="label"></div>
  <div><label>مدت تست (دقیقه، ۱ تا ۶۰)</label><input id="minutes" type="number" min="1" max="60" value="10"></div>
 </div>
 <label>فاصله‌ی نمونه‌برداری (ثانیه، ۱ تا ۶۰)</label>
 <input id="probe" type="number" min="1" max="60" value="5">
 <div class="row"><button class="go" onclick="startTest()">شروع تست</button><button class="stop" onclick="stopTest()">توقف</button></div>
 <p class="hint">پیشنهاد مدت: ۳ تا ۵ دقیقه برای بررسی سریع، ۱۰ تا ۱۵ دقیقه برای مقایسه‌ی دو شبکه، ۳۰ دقیقه یا بیشتر برای قطع‌های متناوب. تست بدون ماینینگ انجام می‌شود و بار CPU ندارد.</p>
</div>

<div class="card">
 <h2 id="state">بیکار</h2>
 <div class="grid">
  <div class="kpi">وضعیت اتصال<b id="kConn">—</b></div>
  <div class="kpi">پروتکل<b id="kProto">—</b></div>
  <div class="kpi">تأخیر آخرین نمونه<b id="kLast">—</b></div>
  <div class="kpi">میانگین ۶۰ نمونه<b id="kAvg">—</b></div>
  <div class="kpi">ناموفق (%)<b id="kFail">—</b></div>
  <div class="kpi">قطع‌ها<b id="kDrops">—</b></div>
  <div class="kpi">Job دریافتی<b id="kJobs">—</b></div>
  <div class="kpi">RTT کرنل<b id="kKern">—</b></div>
  <div class="kpi">IP<b id="kIp">—</b></div>
  <div class="kpi">نسخه‌ی TLS<b id="kTls">—</b></div>
  <div class="kpi">اعتبار گواهی (روز)<b id="kCert">—</b></div>
 </div>
 <h2 style="margin-top:10px">نمودار تأخیر TCP</h2>
 <svg id="chart" viewBox="0 0 320 100" preserveAspectRatio="none"></svg>
</div>

<div class="card">
 <h2>حکم کیفیت</h2>
 <div class="verdict" id="verdict">—</div>
 <div id="score" style="text-align:center;color:#9aa4b2">—</div>
 <table id="params"></table>
</div>

<div class="card"><h2>جزئیات نتیجه</h2><pre id="details">هنوز نتیجه‌ای نیست.</pre></div>
<div class="card"><h2>گزارش زنده</h2><pre id="logs"></pre></div>
<div class="card"><h2>تاریخچه</h2><table id="hist"></table></div>

<div class="footer">
 این ابزار با کمک Claude (مدل Claude Haiku 5.5) از Anthropic طراحی شده است · بازبینی، رفع خطا و انتشار با همکاری Gemini.<br>
 نتایج محلی در <code>pool_network_results.jsonl</code> ذخیره می‌شوند؛ پیش از انتشار عمومی بررسی حریم خصوصی کنید.
</div>

<script>
const $ = id => document.getElementById(id);
const f = (v, u) => (v === null || v === undefined) ? '—' : (v + (u || ''));

async function api(path, body) {
  const opt = body ? {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)} : {};
  const r = await fetch(path, opt);
  return r.json();
}

async function startTest() {
  const res = await api('/api/start', {
    pool: $('pool').value, user: $('user').value, password: $('password').value,
    label: $('label').value, minutes: $('minutes').value, probe_every: $('probe').value
  });
  if (!res.ok) alert(res.error);
  refresh();
}

async function stopTest() {
  await api('/api/stop', {});
  refresh();
}

function drawChart(series) {
  const svg = $('chart');
  svg.innerHTML = '';
  const W = 320, H = 100;
  const vals = series.filter(v => v !== null);
  if (!vals.length) return;
  const max = Math.max(...vals, 50) * 1.1;
  const pts = [];
  series.forEach((v, i) => {
    if (v === null) return;
    const x = (i / Math.max(series.length - 1, 1)) * W;
    const y = H - (v / max) * H;
    pts.push(x.toFixed(1) + ',' + y.toFixed(1));
  });
  const pl = document.createElementNS('http://www.w3.org/2000/svg', 'polyline');
  pl.setAttribute('points', pts.join(' '));
  pl.setAttribute('fill', 'none');
  pl.setAttribute('stroke', '#4fc3f7');
  pl.setAttribute('stroke-width', '2');
  svg.appendChild(pl);
  const t = document.createElementNS('http://www.w3.org/2000/svg', 'text');
  t.setAttribute('x', '4');
  t.setAttribute('y', '12');
  t.setAttribute('fill', '#9aa4b2');
  t.setAttribute('font-size', '11');
  t.textContent = 'max ' + Math.round(max / 1.1) + ' ms';
  svg.appendChild(t);
}

function colorFor(score) {
  if (score === null || score === undefined) return '#555';
  if (score >= 85) return '#43a047';
  if (score >= 70) return '#7cb342';
  if (score >= 50) return '#fbc02d';
  if (score >= 30) return '#f57c00';
  return '#e53935';
}

function renderResult(r) {
  $('verdict').textContent = r.verdict;
  $('verdict').style.color = colorFor(r.score);
  $('score').textContent = 'امتیاز کل: ' + (r.score === null ? '—' : r.score + ' / 100') + '   (' + r.protocol + ')';
  const t = $('params');
  t.innerHTML = '';
  const head = document.createElement('tr');
  ['پارامتر', 'مقدار', 'امتیاز', 'وزن'].forEach(h => {
    const th = document.createElement('th'); th.textContent = h; head.appendChild(th);
  });
  t.appendChild(head);
  r.params.forEach(p => {
    const row = document.createElement('tr');
    const c1 = document.createElement('td'); c1.textContent = p.label;
    const c2 = document.createElement('td'); c2.textContent = f(p.value, ' ' + p.unit);
    c2.style.direction = 'ltr';
    const c3 = document.createElement('td');
    const bar = document.createElement('div'); bar.className = 'bar';
    const fill = document.createElement('div');
    fill.style.width = (p.score === null ? 0 : p.score) + '%';
    fill.style.background = colorFor(p.score);
    bar.appendChild(fill); c3.appendChild(bar);
    const c4 = document.createElement('td'); c4.textContent = p.weight;
    row.appendChild(c1); row.appendChild(c2); row.appendChild(c3); row.appendChild(c4);
    t.appendChild(row);
  });
  const d = r.details;
  const tls = d.tls || {};
  const lines = [
    'پول: ' + r.pool + '    پروتکل: ' + r.protocol + '    ورکر: ' + r.worker + '    برچسب: ' + (r.label || '—'),
    'IP: ' + f(r.ip) + '    تغییر IP: ' + r.ip_changes.length + '    اپراتور: ' + f(r.network.operator) +
      '    نوع شبکه: ' + f(r.network.network_type) + '    Wi-Fi: ' + f(r.network.wifi_ssid),
    'مدت: ' + r.duration_s + ' ثانیه    فاصله‌ی نمونه: ' + r.probe_every_s + ' ثانیه    پایان: ' + r.stop_reason,
    'نمونه‌های TCP: ' + d.probes + '    ناموفق: ' + d.probe_failures +
      '    تأخیر: ' + (d.latency_ms ? (d.latency_ms.min + ' / ' + d.latency_ms.avg + ' / ' + d.latency_ms.p95 + ' / ' + d.latency_ms.max + ' ms (min/avg/p95/max)') : '—'),
    'RTT کرنل: ' + (d.kernel_rtt_ms ? (d.kernel_rtt_ms.avg + ' ms (avg)') : '—') + '    بازارسال کل: ' + d.retrans_total,
    'DNS: ' + (d.dns_ms ? d.dns_ms.avg + ' ms' : '—'),
    'Job: ' + d.jobs + '    فاصله‌ی متوسط job: ' + f(d.job_interval_s, ' s') +
      '    دیفیکالتی‌های پول: ' + (d.pool_difficulties.join(', ') || '—'),
    'برآورد stale: ' + f(r.params.find(p => p.key === 'stale').value, '%') + '  (مدل تقریبی از تأخیر و فاصله‌ی job)'
  ];
  if (tls.enabled) {
    lines.push('TLS: نسخه ' + f(tls.info && tls.info.version) + '    رمز: ' + f(tls.info && tls.info.cipher) +
      '    اعتبار گواهی: ' + f(tls.info && tls.info.cert_days_left, ' روز') +
      '    handshake: ' + (tls.handshake_ms ? tls.handshake_ms.avg + ' ms (avg)' : '—'));
  }
  d.connects.forEach(c => lines.push(
    '  اتصال: tcp ' + c.tcp_ms + ' ms' + (c.tls_ms !== null && c.tls_ms !== undefined ? ', tls ' + c.tls_ms + ' ms' : '') +
    ', subscribe ' + c.sub_ms + ' ms, authorize ' + c.auth_ms + ' ms, job اول ' + f(c.first_job_s, ' s')));
  d.drops.forEach(x => lines.push('  قطع: ' + x.reason + '    مدت وقفه: ' + f(x.down_s, ' s')));
  r.ip_changes.forEach(x => lines.push('  تغییر IP: ' + x.from + ' -> ' + x.to));
  $('details').textContent = lines.join('\\n');
}

let lastKey = null;
async function refresh() {
  const s = await api('/api/status');
  const names = {idle: 'بیکار', running: 'در حال اجرا', done: 'پایان یافت'};
  $('state').textContent = (names[s.status] || s.status) +
    (s.elapsed !== undefined ? ('  (' + s.elapsed + ' / ' + s.limit + ' ثانیه)') : '');
  const l = s.live || {};
  $('kConn').textContent = l.connected === undefined ? '—' : (l.connected ? 'متصل' : 'قطع');
  $('kProto').textContent = f(s.protocol);
  $('kLast').textContent = f(l.last_ms, ' ms');
  $('kAvg').textContent = f(l.avg60_ms, ' ms');
  $('kFail').textContent = f(l.fail_pct);
  $('kDrops').textContent = f(l.drops);
  $('kJobs').textContent = f(l.jobs);
  $('kKern').textContent = f(l.kernel_rtt_ms, ' ms');
  $('kIp').textContent = f(l.ip);
  $('kTls').textContent = f(l.tls_version);
  $('kCert').textContent = f(l.cert_days_left);
  drawChart(s.series || []);
  const logBox = $('logs');
  logBox.textContent = (s.logs || []).join('\\n');
  logBox.scrollTop = logBox.scrollHeight;
  if (s.result) {
    renderResult(s.result);
    const key = s.result.time + s.result.pool;
    if (s.status === 'done' && key !== lastKey) { lastKey = key; loadHistory(); }
  }
}

async function loadHistory() {
  const rows = await api('/api/history');
  const t = $('hist');
  t.innerHTML = '';
  const head = ['زمان', 'برچسب', 'پروتکل', 'حکم', 'امتیاز', 'تأخیر', 'ناموفق%', 'قطع', 'بازارسال/min', 'IP'];
  const tr = document.createElement('tr');
  head.forEach(h => { const th = document.createElement('th'); th.textContent = h; tr.appendChild(th); });
  t.appendChild(tr);
  rows.forEach(r => {
    const lat = r.details.latency_ms ? r.details.latency_ms.avg : null;
    const cells = [r.time, r.label, r.protocol, r.verdict, r.score, f(lat, ' ms'),
                   f(r.params.find(p => p.key === 'fail').value),
                   f(r.params.find(p => p.key === 'drops').value),
                   f(r.params.find(p => p.key === 'retrans').value), f(r.ip)];
    const row = document.createElement('tr');
    cells.forEach(c => {
      const td = document.createElement('td');
      td.textContent = (c === null || c === undefined) ? '—' : String(c);
      row.appendChild(td);
    });
    t.appendChild(row);
  });
}

setInterval(refresh, 2000);
refresh();
loadHistory();
</script>
</body>
</html>
"""


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Mining pool network quality tester")
    ap.add_argument("--host", default=HOST, help="web UI address (default 127.0.0.1)")
    ap.add_argument("--port", type=int, default=PORT, help="web UI port (default 8080)")
    args = ap.parse_args()
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"Pool network tester v{VERSION}")
    print(f"Open http://{args.host}:{args.port} in your browser. Ctrl+C to quit.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
