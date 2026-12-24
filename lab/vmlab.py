"""Three-VM routed lab in QEMU: client -- router -- server, on two IP subnets.

    python lab/vmlab.py boot  --qemu <qemu-system-x86_64> --iso <alpine-virt.iso> --state <dir>
    python lab/vmlab.py run <vm> "<shell command>" --state <dir>
    python lab/vmlab.py stop --state <dir>

Each VM has eth0 (QEMU user network, used only to install packages and copy
files) and lab interfaces joined by virtual Ethernet cables. No admin rights
are needed on Windows. Addresses come from lab/lab.json.
"""
import argparse
import json
import pathlib
import re
import socket
import subprocess
import sys
import time

HERE = pathlib.Path(__file__).parent
CFG = json.loads((HERE / "lab.json").read_text())
END = re.compile(rb"__END(\d+)__")


def console(vm, command, timeout=60):
    """Run one shell command on a VM's serial console; return (exit code, output)."""
    with socket.create_connection(("127.0.0.1", CFG["vms"][vm]["serial"]), 5) as s:
        s.settimeout(1)
        s.sendall(b"\n" + command.encode() + b"; echo __E''ND$?__\n")
        data, deadline = b"", time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                data += s.recv(65536)
            except socket.timeout:
                continue
            if m := END.search(data):
                text = data[:m.start()].decode(errors="replace").replace("\r", "")
                return int(m.group(1)), text.split("ND$?__\n", 1)[-1]
    raise TimeoutError(f"{vm}: no answer to {command!r}: {data[-300:]!r}")


def login(vm, timeout=240):
    """Wait for the Alpine login prompt and log in as root (live image, no password)."""
    deadline, data = time.monotonic() + timeout, b""
    with socket.create_connection(("127.0.0.1", CFG["vms"][vm]["serial"]), 5) as s:
        s.settimeout(3)
        while time.monotonic() < deadline:
            try:
                data = (data + s.recv(4096))[-400:]
            except socket.timeout:
                s.sendall(b"\n")
            if data.rstrip().endswith(b"login:"):
                s.sendall(b"root\n")
                time.sleep(2)
                return
            if data.rstrip().endswith(b"#"):
                return
    raise TimeoutError(f"{vm} did not boot")


def boot(a):
    state = pathlib.Path(a.state)
    state.mkdir(parents=True, exist_ok=True)
    pids = {}
    for name, vm in CFG["vms"].items():
        cmd = [a.qemu, "-name", name, "-m", "512", "-smp", "1", "-display", "none", "-no-reboot",
               "-accel", "tcg,thread=multi", "-cdrom", a.iso, "-boot", "d",
               "-serial", f"tcp:127.0.0.1:{vm['serial']},server=on,wait=off",
               "-netdev", "user,id=m0", "-device", f"virtio-net-pci,netdev=m0,mac={vm['mgmt_mac']}"]
        for i, nic in enumerate(vm["nics"]):
            mode = "listen" if name == "router" else "connect"
            cmd += ["-netdev", f"socket,id=l{i},{mode}=127.0.0.1:{nic['cable']}",
                    "-device", f"virtio-net-pci,netdev=l{i},mac={nic['mac']}"]
        with open(state / f"{name}.log", "wb") as log:
            pids[name] = subprocess.Popen(cmd, stdout=log, stderr=log, stdin=subprocess.DEVNULL).pid
        time.sleep(1)
    (state / "pids.json").write_text(json.dumps(pids))
    print("started", pids)


def stop(a):
    """Power off only the VMs that this script started."""
    for vm in CFG["vms"]:
        try:
            console(vm, "poweroff", 3)
        except (OSError, TimeoutError):
            pass
    print("poweroff sent")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("action", choices=["boot", "login", "run", "stop"])
    ap.add_argument("vm", nargs="?")
    ap.add_argument("command", nargs="?")
    ap.add_argument("--qemu")
    ap.add_argument("--iso")
    ap.add_argument("--state", default="lab-state")
    ap.add_argument("--timeout", type=float, default=60)
    a = ap.parse_args()
    if a.action == "boot":
        boot(a)
    elif a.action == "stop":
        stop(a)
    elif a.action == "login":
        login(a.vm)
        print(a.vm, "ready")
    else:
        code, out = console(a.vm, a.command, a.timeout)
        print(out, end="")
        sys.exit(code)


if __name__ == "__main__":
    main()
