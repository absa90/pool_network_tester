#!/usr/bin/env python3
"""Echo server for measuring the farm -> cloud server leg (standard library only).

Run this on the cloud server (Ubuntu 24.04 or any Linux). Clients send bytes and
get exactly the same bytes back. Use --allow to accept only your farm's public IP(s).

Example:
    python3 chain_echo_server.py --port 9000 --allow 203.0.113.10
"""
import argparse
import socket
import threading
import time


def handle(conn, addr, allow):
    ip, port = addr[0], addr[1]
    if allow and ip not in allow:
        print(f"{time.strftime('%F %T')} refused {ip}:{port} (not in --allow)", flush=True)
        conn.close()
        return
    print(f"{time.strftime('%F %T')} connect {ip}:{port}", flush=True)
    try:
        conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        conn.settimeout(900)
        while True:
            data = conn.recv(4096)
            if not data:
                break
            conn.sendall(data)
    except OSError as ex:
        print(f"{time.strftime('%F %T')} {ip}:{port} closed: {ex}", flush=True)
    finally:
        try:
            conn.close()
        except OSError:
            pass


def main():
    ap = argparse.ArgumentParser(description="TCP echo server for the farm->server leg")
    ap.add_argument("--host", default="0.0.0.0", help="listen address (default 0.0.0.0)")
    ap.add_argument("--port", type=int, default=9000, help="listen port (default 9000)")
    ap.add_argument("--allow", action="append", default=[],
                    help="allowed client IP (repeat the option for several IPs)")
    args = ap.parse_args()

    if not args.allow:
        print("WARNING: no --allow given. Any IP can use this echo service.", flush=True)

    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((args.host, args.port))
    srv.listen(64)
    print(f"echo server listening on {args.host}:{args.port}", flush=True)

    allow = set(args.allow)
    try:
        while True:
            conn, addr = srv.accept()
            threading.Thread(target=handle, args=(conn, addr, allow), daemon=True).start()
    except KeyboardInterrupt:
        print("stopped", flush=True)


if __name__ == "__main__":
    main()
