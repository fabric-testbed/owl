#!/bin/bash
set -e
apt-get update -qq >/dev/null && apt-get install -y -qq iproute2 procps ethtool util-linux >/dev/null
pip install -q pandas 2>/dev/null
printf '#!/bin/sh\nexec "$@"\n' > /usr/local/bin/sudo && chmod +x /usr/local/bin/sudo
ip netns add nsa; ip netns add nsb
ip link add veth-nsa type veth peer name veth-nsb
ip link set veth-nsa netns nsa; ip link set veth-nsb netns nsb
for n in a b; do
  i=$([ $n = a ] && echo 1 || echo 2)
  ip netns exec ns$n sysctl -qw net.ipv6.conf.all.disable_ipv6=0
  ip netns exec ns$n ip link set lo up
  ip netns exec ns$n ip addr add 10.99.0.$i/24 dev veth-ns$n
  ip netns exec ns$n ip addr add fd00:99::$i/64 dev veth-ns$n nodad
  ip netns exec ns$n ip link set veth-ns$n up
done
mkdir -p /work
export PYTHONDONTWRITEBYTECODE=1
python3 /h/${HARNESS:-harness.py} /src/${NOTEBOOK:-dev/fabric_two_node_test.ipynb}
ls -la /work
