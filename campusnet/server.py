"""Probe server: TCP, a bounded thread pool, optional TLS."""
import argparse
import logging
import socket
import ssl
import threading
from concurrent.futures import ThreadPoolExecutor

from . import settings
from .protocol import ERR_BUSY, ERR_TOO_LONG, LineBuffer, LineTooLong, reply_to

log = logging.getLogger("server")


class ProbeServer:
    def __init__(self, host, port, workers=16, idle_timeout=30.0, tls=None):
        self.idle_timeout, self.tls = idle_timeout, tls
        self.pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="probe")
        self.slots = threading.BoundedSemaphore(workers)    # one slot per worker
        self.stopping = threading.Event()
        self.sock = socket.create_server((host, port), backlog=64)
        self.sock.settimeout(0.5)                           # lets the loop see stop()
        self.address = self.sock.getsockname()

    def serve_forever(self):
        log.info("listening on %s:%d tls=%s", *self.address[:2], bool(self.tls))
        while not self.stopping.is_set():
            try:
                conn, peer = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            if not self.slots.acquire(blocking=False):
                log.warning("busy, refusing %s:%d", *peer[:2])
                self._refuse(conn)
                continue
            self.pool.submit(self._run, conn, peer)

    def _refuse(self, conn):
        with conn:
            try:
                conn.settimeout(1)
                if not self.tls:            # a TLS client expects a handshake, not text
                    conn.sendall(ERR_BUSY)
            except OSError:
                pass

    def _run(self, conn, peer):
        try:
            conn.settimeout(self.idle_timeout)
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            if self.tls:                    # handshake here so it never blocks accept()
                conn = self.tls.wrap_socket(conn, server_side=True)
            log.info("open %s:%d", *peer[:2])
            self._talk(conn, peer)
        except (OSError, ssl.SSLError) as e:
            log.info("lost %s:%d (%s)", *peer[:2], e)
        except Exception:                   # one bad client must never stop the server
            log.exception("handler failed for %s:%d", *peer[:2])
        finally:
            conn.close()
            self.slots.release()

    def _talk(self, conn, peer):
        buf = LineBuffer()
        while not self.stopping.is_set():
            data = conn.recv(4096)
            if not data:
                log.info("closed %s:%d", *peer[:2])
                return
            buf.feed(data)
            try:
                while (line := buf.next_line()) is not None:
                    conn.sendall(reply_to(line))
            except LineTooLong:
                log.warning("oversized line from %s:%d", *peer[:2])
                conn.sendall(ERR_TOO_LONG)
                return

    def stop(self):
        self.stopping.set()
        self.sock.close()
        self.pool.shutdown(wait=False, cancel_futures=True)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--config", required=True)
    ap.add_argument("--tls", action="store_true")
    a = ap.parse_args(argv)
    cfg = settings.read(a.config, "server")
    logging.basicConfig(level=cfg.get("log_level", "INFO"), format="%(asctime)s %(levelname)s %(message)s")
    ctx = None
    if a.tls:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(cfg["cert"], cfg["key"])
    srv = ProbeServer(cfg["bind"], cfg.getint("tls_port" if a.tls else "port"),
                      cfg.getint("workers"), cfg.getfloat("idle_timeout"), ctx)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.stop()


if __name__ == "__main__":
    main()
