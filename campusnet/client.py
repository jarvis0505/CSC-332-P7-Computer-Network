"""Probe client: N parallel clients, each sending PINGs and timing the PONGs."""
import argparse
import csv
import logging
import math
import os
import socket
import ssl
import statistics
import sys
import threading
import time

from . import settings
from .protocol import LineBuffer, LineTooLong, make_ping, parse_pong

log = logging.getLogger("client")


def wait_pong(sock, buf, request_id, timeout):
    """Return True when PONG <request_id> arrives in time. Late PONGs are skipped."""
    deadline = time.monotonic() + timeout
    while True:
        line = buf.next_line()
        if line is not None:
            got = parse_pong(line)
            if got == request_id:
                return True
            if got is None:
                raise ConnectionError(f"server said {line[:40]!r}")
            continue
        left = deadline - time.monotonic()
        if left <= 0:
            return False
        sock.settimeout(left)
        try:
            data = sock.recv(4096)
        except socket.timeout:
            return False
        if not data:
            raise ConnectionError("server closed the connection")
        buf.feed(data)


def run_client(cid, host, port, count, timeout, interval, tls, rows, connects):
    """One client. Appends (client, id, status, rtt_ms) and (client, status, ms)."""
    t0 = time.monotonic()
    sock = None
    try:
        sock = socket.create_connection((host, port), timeout=max(timeout, 10))
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        if tls:
            sock = tls.wrap_socket(sock, server_hostname=host)
    except OSError as e:                        # ssl.SSLError is an OSError too
        log.error("client %d: connection failed: %s", cid, e)
        connects.append((cid, "failed", ""))
        if sock:
            sock.close()
        return
    connects.append((cid, "ok", round((time.monotonic() - t0) * 1000, 3)))
    buf = LineBuffer()
    with sock:
        for i in range(1, count + 1):
            start = time.monotonic()
            try:
                sock.settimeout(timeout)
                sock.sendall(make_ping(i))
                ok = wait_pong(sock, buf, i, timeout)
            except (OSError, LineTooLong) as e:
                log.error("client %d: probe %d: %s", cid, i, e)
                rows.append((cid, i, "error", ""))
                return
            rtt = (time.monotonic() - start) * 1000
            rows.append((cid, i, "ok", round(rtt, 3)) if ok else (cid, i, "timeout", ""))
            if interval:
                time.sleep(interval)


def p95(values):
    """95th percentile, nearest-rank method."""
    s = sorted(values)
    return s[math.ceil(0.95 * len(s)) - 1]


def summarise(rows, connects, clients, count, seconds):
    good = [r[3] for r in rows if r[2] == "ok"]
    conn = [c[2] for c in connects if c[1] == "ok"]
    return {
        "clients": clients, "sent": clients * count, "ok": len(good),
        "timeouts": sum(r[2] == "timeout" for r in rows),
        "connect_failures": sum(c[1] == "failed" for c in connects),
        "success_pct": round(100 * len(good) / (clients * count), 2),
        "mean_ms": round(statistics.fmean(good), 3) if good else "",
        "p95_ms": round(p95(good), 3) if good else "",
        "connect_ms": round(statistics.fmean(conn), 3) if conn else "",
        "replies_per_s": round(len(good) / seconds, 2),
    }


def measure(host, port, clients, count, timeout, interval=0.0, tls=None):
    rows, connects = [], []
    threads = [threading.Thread(target=run_client,
                                args=(c, host, port, count, timeout, interval, tls, rows, connects))
               for c in range(1, clients + 1)]
    t0 = time.monotonic()
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return rows, summarise(rows, connects, clients, count, time.monotonic() - t0)


def append_csv(path, header, rows):
    new = not os.path.exists(path)
    with open(path, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new:
            w.writerow(header)
        w.writerows(rows)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--config", required=True)
    ap.add_argument("--tls", action="store_true")
    ap.add_argument("--clients", type=int, default=1)
    ap.add_argument("--count", type=int, default=100)
    ap.add_argument("--label", default="run", help="condition name written to the CSV files")
    ap.add_argument("--run", type=int, default=1, help="repeat number")
    ap.add_argument("--raw", help="append every probe to this CSV")
    ap.add_argument("--summary", help="append the run summary to this CSV")
    a = ap.parse_args(argv)
    if a.clients < 1 or a.count < 1:
        ap.error("--clients and --count must be at least 1")
    logging.basicConfig(level="INFO", format="%(asctime)s %(levelname)s %(message)s")
    cfg = settings.read(a.config, "client")
    ctx = ssl.create_default_context(cafile=cfg["ca"]) if a.tls else None
    rows, s = measure(cfg["server"], cfg.getint("tls_port" if a.tls else "port"), a.clients, a.count,
                      cfg.getfloat("timeout"), cfg.getfloat("interval"), ctx)
    if a.raw:
        append_csv(a.raw, ["label", "run", "client", "id", "status", "rtt_ms"],
                   [(a.label, a.run, *r) for r in rows])
    if a.summary:
        append_csv(a.summary, ["label", "run", *s], [(a.label, a.run, *s.values())])
    print(f"{a.label} run {a.run}: " + "  ".join(f"{k}={v}" for k, v in s.items()))
    return 0 if s["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
