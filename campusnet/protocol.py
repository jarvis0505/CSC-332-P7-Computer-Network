"""Campus Probe Protocol (CPP/1): newline-framed UTF-8 text over TCP.

    request   PING <id>\n        id = 1 to 10 decimal digits
    reply     PONG <id>\n
    errors    ERR 01\n  invalid syntax, connection stays open
              ERR 02\n  line longer than 128 bytes, connection closes
              ERR 03\n  server busy, connection closes
"""
import re

MAX_LINE = 128                      # bytes, newline included
ERR_SYNTAX, ERR_TOO_LONG, ERR_BUSY = b"ERR 01\n", b"ERR 02\n", b"ERR 03\n"
_PING = re.compile(rb"PING ([0-9]{1,10})")
_PONG = re.compile(rb"PONG ([0-9]{1,10})")


class LineTooLong(Exception):
    pass


class LineBuffer:
    """Rebuild lines from a TCP byte stream, whatever sizes recv() returns."""

    def __init__(self):
        self._buf = bytearray()

    def feed(self, data):
        self._buf += data

    def next_line(self):
        """One line without its newline, or None if it is not complete yet."""
        end = self._buf.find(b"\n")
        if end + 1 > MAX_LINE or (end < 0 and len(self._buf) >= MAX_LINE):
            raise LineTooLong
        if end < 0:
            return None
        line = bytes(self._buf[:end])
        del self._buf[:end + 1]
        return line


def make_ping(request_id):
    return b"PING %d\n" % request_id


def reply_to(line):
    """Server logic: the reply for one received line."""
    m = _PING.fullmatch(line)
    return b"PONG " + m.group(1) + b"\n" if m else ERR_SYNTAX


def parse_pong(line):
    """The request ID in a PONG line, or None for anything else."""
    m = _PONG.fullmatch(line)
    return int(m.group(1)) if m else None
