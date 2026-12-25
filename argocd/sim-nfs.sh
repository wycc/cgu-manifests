#!/bin/bash
# NFS server on k8s-master standing in for the production QNAP (192.168.123.11:/srv/nfs/shared).
# Run from the host (no sudo on the host):  bash argocd/sim-nfs.sh
# Same layout bootstrap.sh nfs creates on the QNAP: <share> and <share>/_namespaces, mode 777.
set -euo pipefail
ssh -o BatchMode=yes k8s-master 'sudo bash -s' <<'EOF'
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
if ! dpkg -s nfs-kernel-server >/dev/null 2>&1; then
  apt-get -o DPkg::Lock::Timeout=600 update -qq
  apt-get -o DPkg::Lock::Timeout=600 install -y -qq nfs-kernel-server >/dev/null
fi
mkdir -p /srv/nfs/shared/_namespaces /srv/nfs/shared/_namespaces/kubeflow-user-example-com
chmod 777 /srv/nfs/shared /srv/nfs/shared/_namespaces /srv/nfs/shared/_namespaces/kubeflow-user-example-com
mkdir -p /etc/exports.d
echo '/srv/nfs/shared 192.168.123.0/24(rw,sync,no_subtree_check,no_root_squash)' >/etc/exports.d/cgu-sim.exports
exportfs -ra
systemctl enable --now nfs-server >/dev/null
exportfs -v
EOF
for h in k8s-worker1 k8s-worker2; do
  ssh -o BatchMode=yes "$h" 'dpkg -s nfs-common >/dev/null 2>&1 && echo "$(hostname): nfs-common ok" || echo "$(hostname): nfs-common MISSING"'
done
