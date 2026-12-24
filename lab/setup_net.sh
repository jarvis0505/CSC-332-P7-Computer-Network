#!/bin/sh
# usage: setup_net.sh "<ip/prefix> [<ip/prefix>]" [gateway]
# Give eth1, eth2 ... their lab addresses; the management port gets no default route.
i=1
for addr in $1; do
  ip link set "eth$i" up
  ip addr replace "$addr" dev "eth$i"
  ethtool -K "eth$i" tso off gso off gro off 2>/dev/null   # captures show real frame sizes
  i=$((i + 1))
done
while ip route del default 2>/dev/null; do :; done
[ -n "$2" ] && ip route add default via "$2"
[ "$i" -gt 2 ] && sysctl -w net.ipv4.ip_forward=1       # two lab ports = this is the router
sysctl -qw net.ipv4.conf.all.accept_redirects=0
ip -br addr; ip route
