"""Live negative tests against the running probe server (over the router)."""
import socket, sys
host, port = sys.argv[1], int(sys.argv[2])
def talk(label, data, pieces=None):
    with socket.create_connection((host, port), 5) as s:
        for p in pieces or [data]: s.sendall(p)
        s.settimeout(1); got = b""; closed = False
        try:
            while True:
                b = s.recv(4096)
                if not b: closed = True; break
                got += b
        except socket.timeout: pass
        print(f"{label:34} -> {got!r}  server closed: {closed}")
talk("valid", b"PING 7\n")
talk("wrong verb, then valid", b"HELLO\nPING 8\n")
talk("letters as id", b"PING abc\n")
talk("11-digit id", b"PING 12345678901\n")
talk("lower case", b"ping 1\n")
talk("two messages in one segment", b"PING 1\nPING 2\n")
talk("one message in two segments", None, [b"PI", b"NG 9\n"])
talk("200-byte line", b"A"*200 + b"\n")
talk("binary bytes", bytes(range(128, 160)) + b"\n")
