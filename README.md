# CSC-332 P7: Campus network design and automation

Group 3, Section A: Ali Shan (F2024-0505) and Shahmir Ali (F2024-0292).

Two parts:

1. **Campus automation.** Reads host counts, plans VLSM subnets, writes the Cisco
   configuration for every router and switch, and checks saved running configurations.
2. **Campus Probe.** A TCP client and server that measure reachability and round-trip
   time across a routed network, with optional TLS.

## Set-up

Python 3.10 or newer. The planner, client and server use the standard library only.

    python -m venv .venv
    .venv\Scripts\activate            (Linux: source .venv/bin/activate)
    pip install -r requirements.txt   (certificates and graphs only)

Run every command below from this folder.

## Campus automation

    python -m campusnet.generate --input config/campus.json --out generated
    python -m campusnet.check    --input config/campus.json --dir generated

Edit `hosts` in `config/campus.json` to try another plan. A plan that does not fit in
172.16.0.0/20 is refused and no file is written.

To check a live device, save its `show running-config` text as `R1.cfg`, `R2.cfg`,
`CoreA.cfg`, `AccessA.cfg`, `CoreB.cfg` and `AccessB.cfg` in one folder and pass that
folder to `--dir`. The exit code is 1 if a problem is found.

`packet-tracer/campus.pkt` opens in Cisco Packet Tracer 9.0.1.

## Campus Probe

    copy config\probe.example.ini config\probe.ini      (then set your own addresses)
    python -m campusnet.make_cert --ip <server address> --out certs
    python -m campusnet.server --config config/probe.ini            (add --tls for TLS)
    python -m campusnet.client --config config/probe.ini --clients 5 --count 100

Copy only `certs/server.crt` to the client. `server.key` stays on the server and is
never committed. Useful client options: `--tls`, `--label`, `--run`, `--raw file.csv`
and `--summary file.csv`.

To try it on one computer, set `server = 127.0.0.1` and use `--ip 127.0.0.1`.

## Tests

    python -m unittest discover -s tests

20 tests cover the planner, the generator, the checker, message framing, bad input,
overload, timeouts and TLS.

## Three-machine lab

`lab/vmlab.py` starts a client, a Linux router and a server in QEMU on two subnets.
`lab/setup_net.sh` sets the addresses. `lab/run_experiments.py` runs a measurement group:

    python lab/run_experiments.py load --runs 3 --out ../experiments
    python lab/negative_tests.py 10.1.3.66 5050
    python ../experiments/make_graphs.py

On two real laptops, give the router VM two bridged adapters, set the addresses from
`lab/lab.json` and run the client and server by hand.

## Files

| Path | Purpose |
|---|---|
| `campusnet/vlsm.py` | Subnet planner |
| `campusnet/generate.py` | IOS configuration generator |
| `campusnet/check.py` | Running-config checker |
| `campusnet/protocol.py` | Campus Probe message format and framing |
| `campusnet/server.py`, `client.py` | Probe programs |
| `campusnet/settings.py`, `make_cert.py` | INI reader, test certificate |
| `lab/` | Virtual lab and experiment scripts |
| `tests/` | Automated tests |
