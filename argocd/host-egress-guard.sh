#!/bin/bash
# Block the simulation VMs (libvirt network k8s-net, 192.168.123.0/24) from reaching production
# networks, as a last line of defence behind the kustomize patches in sim-patches.yaml.
# Run once on the host:  sudo bash argocd/host-egress-guard.sh
# Remove:                sudo systemctl disable --now cgu-sim-egress-guard && sudo rm /etc/nftables-cgu-sim-guard.nft /etc/systemd/system/cgu-sim-egress-guard.service
set -euo pipefail

# Production networks to block: argocd/.egress-block, one IPv4 CIDR per line, # for comments. Not in git.
# Without a valid list nothing is installed or changed. The list is copied into the nft file below, so
# the service does not need .egress-block at boot.
LIST="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/.egress-block"
[ -r "$LIST" ] || { echo "missing $LIST: list the production networks to block, one CIDR per line" >&2; exit 1; }
BLOCK="$(python3 -c '
import ipaddress, sys
nets = [l.split("#")[0].strip() for l in open(sys.argv[1])]
nets = [ipaddress.IPv4Network(n) for n in nets if n]
sim = ipaddress.IPv4Network("192.168.123.0/24")
if not nets:
    sys.exit("no networks listed in " + sys.argv[1])
if any(n.overlaps(sim) for n in nets):
    sys.exit("a listed network overlaps the simulation network " + str(sim))
print(", ".join(map(str, ipaddress.collapse_addresses(nets))))
' "$LIST")" || exit 1

cat >/etc/nftables-cgu-sim-guard.nft <<EOF
# Own table, so firewalld / libvirt reloads do not remove it. A drop in any forward base chain is final.
table inet cgu_sim_guard
delete table inet cgu_sim_guard
table inet cgu_sim_guard {
  chain forward {
    type filter hook forward priority -200; policy accept;
    ip saddr 192.168.123.0/24 ip daddr { $BLOCK } counter reject with icmpx admin-prohibited
  }
}
EOF

cat >/etc/systemd/system/cgu-sim-egress-guard.service <<'EOF'
[Unit]
Description=Block CGU simulation VMs (192.168.123.0/24) from production networks
After=network-pre.target
Before=libvirtd.service virtnetworkd.service

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/sbin/nft -f /etc/nftables-cgu-sim-guard.nft
ExecStop=/usr/sbin/nft delete table inet cgu_sim_guard

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable --now cgu-sim-egress-guard.service
systemctl restart cgu-sim-egress-guard.service
nft list table inet cgu_sim_guard
nft list table inet cgu_sim_guard | grep -qF "${BLOCK%%,*}" || { echo "ERROR: the block rule is not loaded" >&2; exit 1; }
echo "Guard active. Test from a VM: ssh k8s-master 'nc -zvw3 <address in a blocked network> 2049'  (should be refused)"
