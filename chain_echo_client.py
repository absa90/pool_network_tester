#!/usr/bin/env python3
"""Farm -> cloud server leg tester (standard library only).

Keeps one TCP connection to chain_echo_server.py and sends a numbered line every
--interval seconds. Each reply is matched by its number, so it measures real
application-level round trips, not only the TCP handshake. Reports RTT, jitter,
loss, loss bursts, drops and reconnects.

Example (run on the farm PC or a Linux box on the farm LAN):
    python3 chain_echo_client.py 203.0.113.50 9000 --minutes 10
"""
import argparse
import json
import socket
import statistics
import time


def stats(values):
    if not values:
        return None
    v = sorted(values)
    n = len(v)

    def pct(p):
        return v[min(n - 1, int(round(p / 100 * (n - 1))))]

    return {"n": n, "min": round(v[0], 2), "avg": round(sum(v) / n, 2), "p50": round(pct(50), 2),
            "p95": round(pct(95), 2), "max": round(v[-1], 2),
            "stdev": round(statistics.pstdev(v), 2) if n > 1 else 0.0}


def ping_once(sock, state, seq, timeout):
    """Send 'seq' and wait for the same number back. Returns RTT in ms or None on timeout."""
    t0 = time.perf_counter()
    sock.sendall(f"{seq}\n".encode())
    deadline = t0 + timeout
    want = str(seq).encode()
    while True:
        while b"\n" in state["buf"]:
            line, state["buf"] = state["buf"].split(b"\n", 1)
            if line.strip() == want:
                return (time.perf_counter() - t0) * 1000
            # late replies for older numbers are ignored
        remaining = deadline - time.perf_counter()
        if remaining <= 0:
            return None
        sock.settimeout(remaining)
        try:
            chunk = sock.recv(1024)
        except socket.timeout:
            return None
        if not chunk:
            raise ConnectionError("server closed the connection")
        state["buf"] += chunk


def verdict(loss_pct, p95, drops):
    if loss_pct is None:
        return "نامعلوم"
    if drops == 0 and loss_pct < 0.5 and p95 is not None and p95 < 120:
        return "عالی"
    if loss_pct < 2 and p95 is not None and p95 < 200 and drops <= 2:
        return "خوب"
    if loss_pct < 5 and drops <= 5:
        return "متوسط"
    return "ضعیف"


def main():
    ap = argparse.ArgumentParser(description="Farm -> server round-trip tester")
    ap.add_argument("host", help="cloud server address")
    ap.add_argument("port", type=int, help="echo server port (default 9000)")
    ap.add_argument("--minutes", type=float, default=5.0, help="test length in minutes")
    ap.add_argument("--interval", type=float, default=0.2, help="seconds between probes")
    ap.add_argument("--timeout", type=float, default=1.0, help="seconds to wait for a reply")
    ap.add_argument("--out", default="", help="save the JSON summary to this file")
    args = ap.parse_args()

    end = time.time() + args.minutes * 60
    sock = None
    state = {"buf": b""}
    seq = sent = received = lost = 0
    rtts, bursts = [], []
    burst = 0
    drops = conn_fail = connects = 0
    t_start = time.time()

    print(f"testing {args.host}:{args.port} for {args.minutes} min, every {args.interval}s", flush=True)
    while time.time() < end:
        if sock is None:
            try:
                sock = socket.create_connection((args.host, args.port), timeout=5)
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                state["buf"] = b""
                connects += 1
                print(f"connected (#{connects})", flush=True)
            except OSError as ex:
                conn_fail += 1
                print(f"connect failed: {ex}", flush=True)
                time.sleep(1)
                continue

        seq += 1
        sent += 1
        step_start = time.perf_counter()
        rtt = None
        try:
            rtt = ping_once(sock, state, seq, args.timeout)
        except OSError as ex:
            drops += 1
            print(f"drop: {ex}", flush=True)
            try:
                sock.close()
            except OSError:
                pass
            sock = None

        if rtt is None:
            lost += 1
            burst += 1
        else:
            received += 1
            rtts.append(rtt)
            if burst:
                bursts.append(burst)
                burst = 0

        rest = args.interval - (time.perf_counter() - step_start)
        if rest > 0:
            time.sleep(rest)

    if burst:
        bursts.append(burst)
    if sock is not None:
        try:
            sock.close()
        except OSError:
            pass

    jit = None
    if len(rtts) > 1:
        jit = round(sum(abs(y - x) for x, y in zip(rtts, rtts[1:])) / (len(rtts) - 1), 2)
    loss_pct = round(100 * lost / sent, 2) if sent else None
    lat = stats(rtts)
    result = {
        "host": args.host,
        "port": args.port,
        "duration_s": round(time.time() - t_start),
        "interval_s": args.interval,
        "sent": sent,
        "received": received,
        "lost": lost,
        "loss_pct": loss_pct,
        "rtt_ms": lat,
        "jitter_ms": jit,
        "loss_bursts": len(bursts),
        "max_loss_burst": max(bursts) if bursts else 0,
        "connections": connects,
        "drops": drops,
        "connect_failures": conn_fail,
        "verdict": verdict(loss_pct, lat["p95"] if lat else None, drops),
    }
    text = json.dumps(result, ensure_ascii=False, indent=2)
    print(text, flush=True)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(text + "\n")


if __name__ == "__main__":
    main()
