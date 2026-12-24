"""Check saved `show running-config` files against the campus plan."""
import argparse
import ipaddress
import pathlib
import sys

from .generate import guard_rules, load


def parse(text):
    """Return ({interface: [commands]}, [global commands]) from IOS text."""
    interfaces, globals_, current = {}, [], None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line == "!":
            current = None if line == "!" else current
            continue
        if line.lower().startswith("interface "):
            current = line.split(None, 1)[1]
            interfaces.setdefault(current, [])
        elif current is not None and raw[:1].isspace():
            if line != "exit":
                interfaces[current].append(line)
        else:
            current = None
            globals_.append(line)
    return interfaces, globals_


def check_router(name, text, data, by_vlan):
    ifs, glob = parse(text)
    problems = []
    trunk = data["ports"]["router_trunk"]
    building = "A" if name == "R1" else "B"
    for v in data["buildings"][building]:
        s, ifname = by_vlan[v], f"{trunk}.{v}"
        cmds = ifs.get(ifname)
        if cmds is None:
            problems.append(f"{name}: missing subinterface {ifname}")
            continue
        if f"encapsulation dot1Q {v}" not in cmds:
            problems.append(f"{name}: {ifname} is not tagged for VLAN {v}")
        want = f"ip address {s.gateway} {s.network.netmask}"
        if want not in cmds:
            problems.append(f"{name}: {ifname} should have '{want}'")
        guarded = any(c.startswith("ip access-group CAMPUS-GUARD in") for c in cmds)
        if v in data["acl"]["restricted"] and not guarded:
            problems.append(f"{name}: {ifname} has no CAMPUS-GUARD ACL, VLAN {v} can reach protected VLANs")
        pool = f"network {s.network.network_address} {s.network.netmask}"
        if pool not in glob:
            problems.append(f"{name}: no DHCP pool for VLAN {v}")
    if not any(g.startswith("router ospf") for g in glob):
        problems.append(f"{name}: OSPF is not configured")
    if name == "R1" and not any("ip nat inside source" in g and "overload" in g for g in glob):
        problems.append("R1: PAT (overload) is missing")
    if name == "R2":
        rules = [g for g in glob if g.startswith(("deny ", "permit "))]
        if rules != guard_rules(data, by_vlan):         # rule order matters: first match wins
            problems.append(f"R2: CAMPUS-GUARD rules differ from the plan: {rules}")
    addresses = []
    for ifname, cmds in ifs.items():
        for c in cmds:
            part = c.split()
            if part[:2] == ["ip", "address"] and len(part) == 4:
                net = ipaddress.ip_interface(f"{part[2]}/{part[3]}").network
                for other, onet in addresses:
                    if net.overlaps(onet):
                        problems.append(f"{name}: {ifname} overlaps {other}")
                addresses.append((ifname, net))
    return problems


def check_switch(name, text, data):
    ifs, _ = parse(text)
    problems = []
    building, core = name[-1], name.startswith("Core")
    vlans = set(data["buildings"][building])
    trunks = list(data["ports"]["core_access_trunks"][building])
    if core:
        trunks.append(data["ports"]["core_uplink"])
    for t in trunks:
        cmds = ifs.get(t, [])
        if "switchport mode trunk" not in cmds:
            problems.append(f"{name}: {t} should be a trunk")
        allowed = next((c.rsplit(None, 1)[1] for c in cmds if "trunk allowed vlan" in c), None)
        if allowed is not None and set(map(int, allowed.split(","))) != vlans:
            problems.append(f"{name}: {t} allows VLANs {allowed}, expected {sorted(vlans)}")
    if not core:
        for port, v in data["ports"]["access"][building].items():
            if f"switchport access vlan {v}" not in ifs.get(port, []):
                problems.append(f"{name}: {port} should be in VLAN {v}")
    return problems


def check_dir(campus, directory):
    data, by_vlan, _ = load(campus)
    problems, seen = [], 0
    for name in ("R1", "R2", "CoreA", "AccessA", "CoreB", "AccessB"):
        f = pathlib.Path(directory) / f"{name}.cfg"
        if not f.exists():
            problems.append(f"{name}: file {f.name} not found")
            continue
        seen += 1
        text = f.read_text(encoding="utf-8", errors="replace")
        problems += (check_router(name, text, data, by_vlan) if name.startswith("R")
                     else check_switch(name, text, data))
    return seen, problems


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input", required=True)
    ap.add_argument("--dir", required=True, help="folder with R1.cfg, R2.cfg, CoreA.cfg ...")
    a = ap.parse_args(argv)
    seen, problems = check_dir(a.input, a.dir)
    for p in problems:
        print("FAIL", p)
    print(f"{seen} files checked, {len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
