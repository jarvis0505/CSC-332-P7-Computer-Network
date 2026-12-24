"""Generate Cisco IOS configuration for every campus device from campus.json."""
import argparse
import ipaddress
import json
import pathlib
import sys

from .vlsm import PlanError, format_table, plan


def load(path):
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    links = data["links"]
    subnets = plan(data["block"], data["vlans"], [links["r1_r2"]])
    return data, {s.vlan: s for s in subnets}, subnets


def wildcard(net):
    return str(net.hostmask)


def header(name):
    return [f"hostname {name}", "no ip domain-lookup", "service password-encryption"]


def subinterfaces(trunk, vlans, by_vlan, acl_for=()):
    """Router-on-a-stick: one 802.1Q subinterface per VLAN."""
    out = [f"interface {trunk}", " no shutdown", " exit"]
    for v in vlans:
        s = by_vlan[v]
        out += [f"interface {trunk}.{v}", f" description {s.name}",
                f" encapsulation dot1Q {v}", f" ip address {s.gateway} {s.network.netmask}"]
        if v in acl_for:
            out.append(" ip access-group CAMPUS-GUARD in")
        out.append(" exit")
    return out


def dhcp(vlans, by_vlan, data):
    out = []
    for v in vlans:
        net = by_vlan[v].network
        fixed = [ipaddress.ip_address(int(net.network_address) + s["host"])
                 for s in data["servers"] if s["vlan"] == v]
        last = max(fixed, default=by_vlan[v].gateway)
        out.append(f"ip dhcp excluded-address {by_vlan[v].gateway} {last}")
    for v in vlans:
        s = by_vlan[v]
        out += [f"ip dhcp pool {s.name.upper()}", f" network {s.network.network_address} {s.network.netmask}",
                f" default-router {s.gateway}", f" dns-server {server_ip(data, by_vlan, 'dns')}", " exit"]
    return out


def server_ip(data, by_vlan, role):
    s = next(x for x in data["servers"] if x["role"] == role)
    return by_vlan[s["vlan"]].network.network_address + s["host"]


def ospf(networks, passive, default=False):
    out = ["router ospf 1"] + [f" passive-interface {p}" for p in passive]
    out += [f" network {n.network_address} {wildcard(n)} area 0" for n in networks]
    if default:
        out.append(" default-information originate")
    return out + [" exit"]


def router_a(data, by_vlan):
    link = ipaddress.ip_network(data["links"]["r1_r2"])
    isp = ipaddress.ip_network(data["links"]["isp"])
    block = ipaddress.ip_network(data["block"])
    vlans, t = data["buildings"]["A"], data["ports"]["router_trunk"]
    up, peer = data["ports"]["router_isp"], data["ports"]["router_peer"]
    c = header("R1") + subinterfaces(t, vlans, by_vlan)
    for v in vlans:
        c += [f"interface {t}.{v}", " ip nat inside", " exit"]
    c += [f"interface {peer}", " description Link to R2", f" ip address {link[1]} {link.netmask}",
          " ip nat inside", " no shutdown", " exit",
          f"interface {up}", " description Link to ISP", f" ip address {isp[2]} {isp.netmask}",
          " ip nat outside", " no shutdown", " exit"]
    c += dhcp(vlans, by_vlan, data)
    c += ospf([by_vlan[v].network for v in vlans] + [link], [f"{t}.{v}" for v in vlans], default=True)
    c += [f"access-list 1 permit {block.network_address} {wildcard(block)}",
          f"ip nat inside source list 1 interface {up} overload",
          f"ip route 0.0.0.0 0.0.0.0 {isp[1]}"]
    return c


def guard_rules(data, by_vlan):
    """ACL lines in order: every restricted -> protected pair is denied, the rest allowed."""
    rules = []
    for src in data["acl"]["restricted"]:
        for dst in data["acl"]["protected"]:
            a, b = by_vlan[src].network, by_vlan[dst].network
            rules.append(f"deny ip {a.network_address} {wildcard(a)} {b.network_address} {wildcard(b)}")
    return rules + ["permit ip any any"]


def router_b(data, by_vlan):
    link = ipaddress.ip_network(data["links"]["r1_r2"])
    vlans, t = data["buildings"]["B"], data["ports"]["router_trunk"]
    c = header("R2") + ["ip access-list extended CAMPUS-GUARD"]
    c += [" " + rule for rule in guard_rules(data, by_vlan)] + [" exit"]
    c += subinterfaces(t, vlans, by_vlan, acl_for=data["acl"]["restricted"])
    c += [f"interface {data['ports']['router_peer']}", " description Link to R1",
          f" ip address {link[2]} {link.netmask}", " no shutdown", " exit"]
    c += dhcp(vlans, by_vlan, data)
    c += ospf([by_vlan[v].network for v in vlans] + [link], [f"{t}.{v}" for v in vlans])
    return c


def router_isp(data):
    isp = ipaddress.ip_network(data["links"]["isp"])
    inet = ipaddress.ip_interface(data["links"]["internet_loopback"])
    return header("ISP") + [f"interface {data['ports']['router_isp']}", " description Link to campus R1",
                            f" ip address {isp[1]} {isp.netmask}", " no shutdown", " exit",
                            "interface Loopback0", " description Simulated Internet host",
                            f" ip address {inet.ip} {inet.netmask}", " exit"]


def switch(name, building, data, by_vlan, role):
    """role: 'core' or 'access'. The core is made STP root for its VLANs."""
    vlans = data["buildings"][building]
    p = data["ports"]
    allowed = ",".join(str(v) for v in vlans)
    c = header(name)
    for v in vlans:
        c += [f"vlan {v}", f" name {by_vlan[v].name}", " exit"]
    c.append("spanning-tree mode pvst")
    if role == "core":
        c += [f"spanning-tree vlan {allowed} priority 4096"]
    trunks = list(p["core_access_trunks"][building]) + ([p["core_uplink"]] if role == "core" else [])
    for t in trunks:
        c += [f"interface {t}", " switchport mode trunk", f" switchport trunk allowed vlan {allowed}",
              " no shutdown", " exit"]
    if role == "access":
        for port, v in p["access"][building].items():
            c += [f"interface {port}", " switchport mode access", f" switchport access vlan {v}",
                  " spanning-tree portfast", " no shutdown", " exit"]
    return c


def endpoints(data, by_vlan):
    """Settings that are typed into servers, PCs and the access point."""
    dns = server_ip(data, by_vlan, "dns")
    out = ["# Servers (static addressing)"]
    for s in data["servers"]:
        n = by_vlan[s["vlan"]]
        ip = n.network.network_address + s["host"]
        out.append(f"{s['name']}: ip {ip} mask {n.network.netmask} gateway {n.gateway} dns {dns} role {s['role']}")
    out += ["", "# DNS A records"]
    out += [f"{s['fqdn']} -> {by_vlan[s['vlan']].network.network_address + s['host']}" for s in data["servers"]]
    out += ["", "# Clients: DHCP on Staff-PC, Student-PC, Lab-PC and Wifi-Tablet",
            f"# Access point: SSID {data['wifi']['ssid']}, WPA2-PSK, bridged to VLAN {data['wifi']['vlan']}"]
    return out


def build_all(path):
    data, by_vlan, subnets = load(path)
    files = {
        "R1.cfg": router_a(data, by_vlan), "R2.cfg": router_b(data, by_vlan), "ISP.cfg": router_isp(data),
        "CoreA.cfg": switch("CoreA", "A", data, by_vlan, "core"),
        "AccessA.cfg": switch("AccessA", "A", data, by_vlan, "access"),
        "CoreB.cfg": switch("CoreB", "B", data, by_vlan, "core"),
        "AccessB.cfg": switch("AccessB", "B", data, by_vlan, "access"),
        "endpoints.txt": endpoints(data, by_vlan),
    }
    return subnets, files


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input", required=True, help="campus JSON file")
    ap.add_argument("--out", required=True, help="output directory")
    a = ap.parse_args(argv)
    try:
        subnets, files = build_all(a.input)
    except (PlanError, KeyError, StopIteration, ValueError, OSError) as e:
        print(f"error: {e!r}", file=sys.stderr)
        return 1
    out = pathlib.Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    for name, lines in files.items():
        body = lines if name.endswith(".txt") else ["enable", "configure terminal", *lines, "end", "write memory"]
        (out / name).write_text("\n".join(body) + "\n", encoding="utf-8")
    table = format_table(subnets)
    (out / "vlsm_plan.txt").write_text(table + "\n", encoding="utf-8")
    print(table)
    print(f"\nWrote {len(files) + 1} files to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
