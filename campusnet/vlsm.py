"""VLSM planner: largest subnet first, with checks for capacity and overlap."""
import ipaddress
from dataclasses import dataclass


class PlanError(ValueError):
    """The request is invalid or does not fit in the address block."""


@dataclass(frozen=True)
class Subnet:
    name: str
    vlan: int
    hosts: int                      # requested hosts, gateway not included
    network: ipaddress.IPv4Network

    @property
    def gateway(self):
        return self.network.network_address + 1

    @property
    def last_usable(self):
        return self.network.broadcast_address - 1

    @property
    def capacity(self):
        return self.network.num_addresses - 2


def prefix_for(hosts):
    """Longest prefix whose usable addresses hold `hosts` plus one gateway."""
    if isinstance(hosts, bool) or not isinstance(hosts, int) or hosts < 1:
        raise PlanError(f"host count must be a positive integer, got {hosts!r}")
    needed = hosts + 1 + 2          # gateway, network address, broadcast address
    host_bits = (needed - 1).bit_length()
    if host_bits > 32:
        raise PlanError(f"{hosts} hosts cannot fit in IPv4")
    return 32 - host_bits


def plan(block, demands, reserved=()):
    """Allocate subnets for [{name, vlan, hosts}] inside `block`.

    `reserved` holds networks (router links) that must not be reused.
    """
    block = ipaddress.ip_network(block)
    reserved = [ipaddress.ip_network(r) for r in reserved]
    for r in reserved:
        if not r.subnet_of(block):
            raise PlanError(f"reserved network {r} is outside {block}")
    if len({d["vlan"] for d in demands}) != len(demands):
        raise PlanError("duplicate VLAN ID")
    for d in demands:
        if not 2 <= d["vlan"] <= 1001:
            raise PlanError(f"VLAN ID {d['vlan']} is outside 2-1001")

    cursor = int(block.network_address)
    end = int(block.broadcast_address)
    result = []
    for d in sorted(demands, key=lambda x: (-x["hosts"], x["vlan"])):
        prefix = prefix_for(d["hosts"])
        size = 1 << (32 - prefix)
        while True:
            start = (cursor + size - 1) // size * size      # align to the block size
            if start + size - 1 > end:
                raise PlanError(f"{d['name']} (/{prefix}) does not fit in {block}")
            net = ipaddress.ip_network((start, prefix))
            clash = next((r for r in reserved if r.overlaps(net)), None)
            if clash is None:
                break
            cursor = int(clash.broadcast_address) + 1
        cursor = start + size
        result.append(Subnet(d["name"], d["vlan"], d["hosts"], net))
    return result


def format_table(subnets):
    head = ("VLAN", "Name", "Hosts", "Network", "Mask", "Usable range", "Broadcast", "Gateway")
    rows = [head] + [
        (str(s.vlan), s.name, str(s.hosts), str(s.network), str(s.network.netmask),
         f"{s.gateway} - {s.last_usable}", str(s.network.broadcast_address), str(s.gateway))
        for s in subnets]
    widths = [max(len(r[i]) for r in rows) for i in range(len(head))]
    return "\n".join("  ".join(c.ljust(w) for c, w in zip(r, widths)).rstrip() for r in rows)
