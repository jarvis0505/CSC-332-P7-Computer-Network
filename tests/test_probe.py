import os
import socket
import ssl
import tempfile
import threading
import time
import unittest

from campusnet import client, make_cert
from campusnet.protocol import (ERR_BUSY, ERR_SYNTAX, ERR_TOO_LONG, MAX_LINE, LineBuffer, LineTooLong,
                                parse_pong, reply_to)
from campusnet.server import ProbeServer


class ProtocolTests(unittest.TestCase):
    def test_replies(self):
        self.assertEqual(reply_to(b"PING 42"), b"PONG 42\n")
        for bad in (b"", b"ping 42", b"PING", b"PING  42", b"PING -1", b"PING 42\r", b"PING 12345678901",
                    b"\xff\xfe", "PING ٤".encode()):
            self.assertEqual(reply_to(bad), ERR_SYNTAX, bad)

    def test_parse_pong(self):
        self.assertEqual(parse_pong(b"PONG 7"), 7)
        self.assertIsNone(parse_pong(b"ERR 01"))

    def test_partial_and_joined_lines(self):
        b = LineBuffer()
        b.feed(b"PING")
        self.assertIsNone(b.next_line())
        b.feed(b" 1\nPING 2\nPI")
        self.assertEqual([b.next_line(), b.next_line(), b.next_line()], [b"PING 1", b"PING 2", None])

    def test_line_limit(self):
        b = LineBuffer()
        b.feed(b"a" * (MAX_LINE - 1) + b"\n")           # exactly 128 bytes is allowed
        self.assertEqual(len(b.next_line()), MAX_LINE - 1)
        for data in (b"a" * MAX_LINE + b"\n", b"a" * MAX_LINE):
            b = LineBuffer()
            b.feed(data)
            with self.assertRaises(LineTooLong):
                b.next_line()


class ServerTests(unittest.TestCase):
    def start(self, **kw):
        srv = ProbeServer("127.0.0.1", 0, **kw)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.stop)
        return srv

    def connect(self, srv):
        s = socket.create_connection(srv.address, timeout=3)
        self.addCleanup(s.close)
        return s

    @staticmethod
    def read(s, n):
        data = b""
        while len(data) < n and (part := s.recv(n - len(data))):
            data += part
        return data

    def test_bad_syntax_keeps_connection(self):
        s = self.connect(self.start())
        s.sendall(b"HELLO\nPING 5\n")
        self.assertEqual(self.read(s, 14), b"ERR 01\nPONG 5\n")

    def test_oversized_line_closes_but_server_survives(self):
        srv = self.start()
        s = self.connect(srv)
        s.sendall(b"x" * 200)
        self.assertEqual(self.read(s, 7), ERR_TOO_LONG)
        s2 = self.connect(srv)
        s2.sendall(b"PING 1\n")
        self.assertEqual(self.read(s2, 7), b"PONG 1\n")

    def test_random_bytes_do_not_crash(self):
        srv = self.start()
        for _ in range(20):
            s = self.connect(srv)
            s.sendall(os.urandom(500))
            s.close()
        self.assertEqual(client.measure(*srv.address, 1, 5, 2)[1]["ok"], 5)

    def test_busy_server_refuses(self):
        srv = self.start(workers=1)
        a = self.connect(srv)
        a.sendall(b"PING 1\n")
        self.read(a, 7)
        self.assertEqual(self.read(self.connect(srv), 7), ERR_BUSY)
        a.sendall(b"PING 2\n")
        self.assertEqual(self.read(a, 7), b"PONG 2\n")

    def test_twenty_clients(self):
        srv = self.start(workers=20)
        _, s = client.measure(*srv.address, 20, 50, 2)
        self.assertEqual((s["ok"], s["connect_failures"]), (1000, 0))

    def test_connection_failure_is_reported_separately(self):
        with socket.socket() as tmp:
            tmp.bind(("127.0.0.1", 0))
            port = tmp.getsockname()[1]
        rows, s = client.measure("127.0.0.1", port, 1, 3, 1)
        self.assertEqual((rows, s["connect_failures"], s["timeouts"]), ([], 1, 0))

    def test_timeout_then_late_pong(self):
        """A slow server: probe 1 times out, its late PONG must not match probe 2."""
        lst = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(lst.close)

        def slow():
            c, _ = lst.accept()
            with c:
                c.recv(100)
                time.sleep(0.4)
                c.sendall(b"PONG 1\n")
                c.recv(100)
                c.sendall(b"PONG 2\n")
                time.sleep(0.2)
        threading.Thread(target=slow, daemon=True).start()
        rows, _ = client.measure(*lst.getsockname(), 1, 2, 0.3)
        self.assertEqual([r[2] for r in rows], ["timeout", "ok"])

    def test_tls(self):
        with tempfile.TemporaryDirectory() as d:
            make_cert.main(["--ip", "127.0.0.1", "--out", d])
            sctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            sctx.load_cert_chain(f"{d}/server.crt", f"{d}/server.key")
            srv = self.start(tls=sctx)
            good = ssl.create_default_context(cafile=f"{d}/server.crt")
            self.assertEqual(client.measure(*srv.address, 2, 10, 2, 0, good)[1]["ok"], 20)
            untrusted = ssl.create_default_context()
            self.assertEqual(client.measure(*srv.address, 1, 1, 2, 0, untrusted)[1]["connect_failures"], 1)


if __name__ == "__main__":
    unittest.main()
