"""Run one experiment group on the VM lab and store the client's CSV files.

    python lab/run_experiments.py load|loss|delay|tls --runs 3 --out ../experiments

netem runs on the router: loss is applied in both directions (each direction
drops p %), delay is added in one direction so it adds directly to the RTT.
Conditions are interleaved (run 1 of each, then run 2 ...) so that a slow
period on the host does not affect one condition only.
"""
import argparse
import csv
import io
import pathlib

from vmlab import console

GROUPS = {   # label: (netem settings, client options)
    "load": {f"clients_{n}": ("", f"--clients {n}") for n in (1, 5, 10, 20)},
    "loss": {f"loss_{p}": (f"loss {p}%" if p else "", "") for p in (0, 5, 10)},
    "delay": {f"delay_{d}": (f"delay {d}ms" if d else "", "") for d in (0, 50, 100)},
    "tls": {f"{m}_{d}ms": (f"delay {d}ms" if d else "", ("--tls " if m == "tls" else "") + "--count 10 --clients 5")
            for d in (0, 50) for m in ("plain", "tls")},
}


def netem(group, setting):
    cmds = ["tc qdisc del dev eth1 root 2>/dev/null", "tc qdisc del dev eth2 root 2>/dev/null"]
    if setting:
        cmds.append(f"tc qdisc add dev eth2 root netem {setting} limit 5000")
        if group == "loss":
            cmds.append(f"tc qdisc add dev eth1 root netem {setting} limit 5000")
    console("router", "; ".join(cmds) + "; true")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("group", choices=GROUPS)
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    files = [f"{a.group}_{kind}.csv" for kind in ("raw", "summary")]
    console("client", "cd /root; rm -f " + " ".join(files))
    for run in range(1, a.runs + 1):
        for label, (setting, options) in GROUPS[a.group].items():
            netem(a.group, setting)
            retrans = "nstat -az TcpRetransSegs | awk '/Retrans/{print $2}'"
            before = [int(console(v, retrans)[1].split()[-1]) for v in ("client", "server")]
            _, out = console("client", "cd /root; python3 -m campusnet.client --config config/probe.ini "
                             f"--label {label} --run {run} --raw {files[0]} --summary {files[1]} {options}", 300)
            after = [int(console(v, retrans)[1].split()[-1]) for v in ("client", "server")]
            line = out.strip().splitlines()[-1]
            print(line, f"tcp_retransmissions={sum(after) - sum(before)}", flush=True)
            with open(pathlib.Path(a.out) / f"{a.group}_retransmissions.csv", "a", newline="") as f:
                if f.tell() == 0:
                    f.write("label,run,client_retrans,server_retrans\n")
                f.write(f"{label},{run},{after[0] - before[0]},{after[1] - before[1]}\n")
    netem(a.group, "")
    for name in files:
        text = console("client", f"cat /root/{name}")[1].strip() + "\n"
        rows = list(csv.reader(io.StringIO(text)))
        assert all(len(r) == len(rows[0]) for r in rows), f"bad copy of {name}"
        (pathlib.Path(a.out) / name).write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
