#!/bin/bash
# Dry-run dev/fabric_influx_test.ipynb: a real InfluxDB 2.7.10 plus three network namespaces on a bridge.
# Run from the repo root (see dev/README.md):
#   docker run --rm --privileged -v "$PWD":/src:ro -v "$PWD/dev/nbharness":/h:ro influxdb:2.7.10 bash /h/run_influx.sh
set -e
apt-get update -qq >/dev/null && apt-get install -y -qq python3 python3-pandas iproute2 procps iptables >/dev/null
printf '#!/bin/sh\nexec "$@"\n' > /usr/local/bin/sudo && chmod +x /usr/local/bin/sudo
sysctl -qw net.ipv6.conf.all.disable_ipv6=0

# The "VMs": namespaces nsa, nsb, nsc on bridge br0. InfluxDB listens in the root namespace on br0's address,
# reached by name over IPv6 only, as the FABRIC VMs reach it through NAT64.
ip link add br0 type bridge
ip addr add 10.99.0.254/24 dev br0
ip addr add fd00:99::254/64 dev br0 nodad
ip link set br0 up
i=0
for n in a b c; do
  i=$((i + 1))
  ip netns add ns$n
  ip link add veth-ns$n type veth peer name br-ns$n
  ip link set veth-ns$n netns ns$n
  ip link set br-ns$n master br0 up
  ip netns exec ns$n sysctl -qw net.ipv6.conf.all.disable_ipv6=0
  ip netns exec ns$n ip link set lo up
  ip netns exec ns$n ip addr add 10.99.0.$i/24 dev veth-ns$n
  ip netns exec ns$n ip addr add fd00:99::$i/64 dev veth-ns$n nodad
  ip netns exec ns$n ip link set veth-ns$n up
done
echo "fd00:99::254 influx.test" >> /etc/hosts

mkdir -p /work /tmp/influx
influxd --bolt-path /tmp/influx/bolt --engine-path /tmp/influx/engine --http-bind-address :8086 \
  --log-level error > /tmp/influxd.log 2>&1 &
for _ in $(seq 60); do influx ping --host http://localhost:8086 >/dev/null 2>&1 && break; sleep 0.5; done
H="--host http://localhost:8086"
influx setup $H -u admin -p admin-password -o testorg -b owl_test_raw -r 168h -t operator-token -f >/dev/null
influx bucket create $H -t operator-token -o testorg -n owl_test_1m -r 168h >/dev/null
ids=$(influx bucket list $H -t operator-token -o testorg --json |
      python3 -c 'import json,sys; b={x["name"]: x["id"] for x in json.load(sys.stdin)}; print(b["owl_test_raw"], b["owl_test_1m"])')
set -- $ids
influx auth create $H -t operator-token -o testorg --write-bucket $1 --write-bucket $2 --json |
  python3 -c 'import json,sys; print(json.load(sys.stdin)["token"])' > /work/write-token
influx auth create $H -t operator-token -o testorg --read-bucket $1 --read-bucket $2 --json |
  python3 -c 'import json,sys; print(json.load(sys.stdin)["token"])' > /work/read-token

export PYTHONDONTWRITEBYTECODE=1
python3 /h/influx.py /src/dev/fabric_influx_test.ipynb
