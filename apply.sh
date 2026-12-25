#!/bin/bash
MASTER_IP=
QNAP_IP=
QNAP_USERNAME=
QNAP_PASSWORD=
QNAP_SHARED_NAMESPACE=
QNAP_NFS_DEPLOYMENT=
APPLY_SKIP_NAMESPACES=
LDAP_ADMIN_PASSWORD=
JWA_GPU_AFFINITY=
source env.ini
# Optional: comma-separated namespaces this cluster does not run (see preserve_live_state.py).
export APPLY_SKIP_NAMESPACES
# Optional: comma-separated GPU affinity options for jupyter-web-app spawner_ui_config.yaml
# (e.g. "A5000=NVIDIA-RTX-A5000,RTXPRO=Nrtxpro6000,V100=Tesla-V100-SXM2-16GB").
export JWA_GPU_AFFINITY
# Optional: Audit (only report) or Enforce (block, default) for the Kyverno policies in cgu/security.
SECURITY_POLICY_ACTION="${SECURITY_POLICY_ACTION:-Enforce}"
if [ "$SECURITY_POLICY_ACTION" != "Enforce" ] && [ "$SECURITY_POLICY_ACTION" != "Audit" ]; then
	echo "SECURITY_POLICY_ACTION in env.ini must be Enforce or Audit"
	exit 1
fi
if [ -z "$MASTER_IP" ]; then
	echo "Please setup the environment variable MASTER_IP to be the IP address of your master in env.ini"
	exit 1
fi
if [ -z "$QNAP_IP" ]; then
	echo "Please setup the environment variable QNAP_IP,QNAP_USERNAME,QNAP_PASSWORD in env.ini"
	exit 1
fi

if [ -z "$QNAP_PASSWORD" ]; then
	echo "Please setup the environment variable QNAP_PASSWORD in env.ini"
	exit 1
fi

if [ -z "$QNAP_USERNAME" ]; then
	echo "Please setup the environment variable QNAP_USERNAME in env.ini"
	exit 1
fi

if [ -z "$QNAP_MOUNT" ]; then
  echo "Please setup the environment variable QNAP_MOUNT in env.ini"
  exit 1
fi

QNAP_MOUNT="${QNAP_MOUNT%/}"
if [ -z "$QNAP_MOUNT" ]; then
  echo "QNAP_MOUNT in env.ini is invalid"
  exit 1
fi

if [ -z "$QNAP_SHARED_NAMESPACE" ]; then
  echo "Please setup the environment variable QNAP_SHARED_NAMESPACE in env.ini"
  exit 1
fi

if [ -z "$QNAP_NFS_DEPLOYMENT" ]; then
  echo "Please setup the environment variable QNAP_NFS_DEPLOYMENT in env.ini"
  exit 1
fi

# LDAP admin password (GitHub Environments secret LDAP_ADMIN_PASSWORD); it is not in git.
if [ -z "$LDAP_ADMIN_PASSWORD" ]; then
  echo "Please setup the environment variable LDAP_ADMIN_PASSWORD in env.ini (the current production LDAP admin password)"
  exit 1
fi
# Dex substitutes $LDAP_BIND_PW into its connector config as raw JSON (no escaping), so '"', '\' and
# control characters would break Dex; refuse them here instead of crash-looping Dex later.
if [[ "$LDAP_ADMIN_PASSWORD" == *[\"\\]* || "$LDAP_ADMIN_PASSWORD" =~ [[:cntrl:]] ]]; then
  echo "LDAP_ADMIN_PASSWORD contains '\"', '\\' or a control character; Dex cannot use it. Choose another password."
  exit 1
fi
# Guard against a mistyped env.ini / GitHub Environment secret: openldap would keep running on its old
# data, but Dex logins and ltb would fail. Compare with the password the cluster already uses (Secret
# ldap-admin, else the chart's old openldap) and stop on a mismatch unless LDAP_ADMIN_PASSWORD_ROTATE=1
# (set it only after the password was changed in LDAP itself, docs/README.md LDAP steps 1-2).
check_ldap_password_unchanged() {
  local src b64 live
  for src in ldap-admin openldap; do
    b64="$(kubectl -n default get secret "$src" -o jsonpath='{.data.LDAP_ADMIN_PASSWORD}' 2>/dev/null || true)"
    [ -n "$b64" ] || continue
    live="$(printf '%s' "$b64" | base64 -d; printf x)"; live="${live%x}"
    if [ "$live" != "$LDAP_ADMIN_PASSWORD" ] && [ "${LDAP_ADMIN_PASSWORD_ROTATE:-}" != 1 ]; then
      echo "LDAP_ADMIN_PASSWORD in env.ini differs from Secret default/$src (the password LDAP is running with)."
      echo "Fix env.ini, or set LDAP_ADMIN_PASSWORD_ROTATE=1 after changing the password in LDAP itself."
      return 1
    fi
    return 0
  done
  return 0
}
check_ldap_password_unchanged || exit 1

escape_sed_replacement() {
  # Escape replacement text for sed: & and backslash, plus | because the seds below use it as delimiter.
  printf '%s' "$1" | sed -e 's/[&\\|]/\\&/g'
}

GROUPSHARE_CONTROLLER_DEPLOY="cgu/groupshare/deploy/controller-deployment.yaml"
NAMESPACE_SHARE_CONTROLLER_DEPLOY="cgu/namespace_share/deploy/controller-deployment.yaml"
GROUPSHARE_CONTROLLER_CONFIGMAP="cgu/groupshare/deploy/controller-configmap.yaml"
NAMESPACE_SHARE_CONTROLLER_CONFIGMAP="cgu/namespace_share/deploy/controller-configmap.yaml"
LDAP_BACKEND_DEPLOY="common/dex/overlays/ldap-backend/full-stack-deployment.yaml"
QNAP_IP_ESCAPED="$(escape_sed_replacement "${QNAP_IP}")"
QNAP_MOUNT_ESCAPED="$(escape_sed_replacement "${QNAP_MOUNT}")"
QNAP_SHARED_NAMESPACE_ESCAPED="$(escape_sed_replacement "${QNAP_SHARED_NAMESPACE}")"
QNAP_NFS_DEPLOYMENT_ESCAPED="$(escape_sed_replacement "${QNAP_NFS_DEPLOYMENT}")"
NAMESPACE_SHARE_NFS_PATH_ESCAPED="$(escape_sed_replacement "${QNAP_MOUNT}/_namespaces")"

# Keep groupshare controller env values synced with env.ini before applying manifests.
sed -i "/- name: NFS_NAMESPACE/{n;s|value:.*|value: ${QNAP_SHARED_NAMESPACE_ESCAPED}|;}" "${GROUPSHARE_CONTROLLER_DEPLOY}"
sed -i "/- name: NFS_DEPLOYMENT/{n;s|value:.*|value: ${QNAP_NFS_DEPLOYMENT_ESCAPED}|;}" "${GROUPSHARE_CONTROLLER_DEPLOY}"
sed -i "/- name: NFS_NAMESPACE/{n;s|value:.*|value: ${QNAP_SHARED_NAMESPACE_ESCAPED}|;}" "${NAMESPACE_SHARE_CONTROLLER_DEPLOY}"
sed -i "/- name: NFS_DEPLOYMENT/{n;s|value:.*|value: ${QNAP_NFS_DEPLOYMENT_ESCAPED}|;}" "${NAMESPACE_SHARE_CONTROLLER_DEPLOY}"

# Keep groupshare/namespace-share NFS default ConfigMaps synced with env.ini before applying manifests.
sed -i "s|namespace:.*|namespace: ${QNAP_SHARED_NAMESPACE_ESCAPED}|" "${GROUPSHARE_CONTROLLER_CONFIGMAP}"
sed -i "s|NFS_SERVER:.*|NFS_SERVER: \"${QNAP_IP_ESCAPED}\"|" "${GROUPSHARE_CONTROLLER_CONFIGMAP}"
sed -i "s|NFS_PATH:.*|NFS_PATH: \"${QNAP_MOUNT_ESCAPED}\"|" "${GROUPSHARE_CONTROLLER_CONFIGMAP}"

sed -i "s|namespace:.*|namespace: ${QNAP_SHARED_NAMESPACE_ESCAPED}|" "${NAMESPACE_SHARE_CONTROLLER_CONFIGMAP}"
sed -i "s|NFS_SERVER:.*|NFS_SERVER: \"${QNAP_IP_ESCAPED}\"|" "${NAMESPACE_SHARE_CONTROLLER_CONFIGMAP}"
sed -i "s|NFS_PATH:.*|NFS_PATH: \"${NAMESPACE_SHARE_NFS_PATH_ESCAPED}\"|" "${NAMESPACE_SHARE_CONTROLLER_CONFIGMAP}"

# Keep ldap backend groupshare NFS settings synced with env.ini before applying manifests.
sed -i "/- name: groupshare-storage/{n;n;s|server:.*|server: ${QNAP_IP_ESCAPED}|;n;s|path:.*|path: ${QNAP_MOUNT_ESCAPED}|;}" "${LDAP_BACKEND_DEPLOY}"

# Keep the Kyverno security policies (cgu/security) synced with env.ini: the only NFS server
# profile namespaces may mount, and whether violations are blocked or only reported.
sed -i "s|value: .*# QNAP_IP (apply.sh syncs this from env.ini)|value: \"${QNAP_IP_ESCAPED}\"  # QNAP_IP (apply.sh syncs this from env.ini)|" cgu/security/kubeflow-profile-volumes.yaml
sed -i "s|validationFailureAction: .*# SECURITY_POLICY_ACTION|validationFailureAction: ${SECURITY_POLICY_ACTION}  # SECURITY_POLICY_ACTION|" cgu/security/kubeflow-profile-*.yaml cgu/security/kubeflow-protect-*.yaml

# preserve_live_state.py (used below) needs PyYAML; check before touching the cluster.
if ! python3 -c 'import yaml' 2>/dev/null; then
  echo "python3 PyYAML is required (Ubuntu: apt install python3-yaml); nothing was changed."
  exit 1
fi
if ! python3 preserve_live_state.py --validate-env; then
  echo "Invalid JWA_GPU_AFFINITY in env.ini; nothing was changed."
  exit 1
fi

# GroupShare prerequisites kustomize cannot express (idempotent; existing objects are kept).
# Stop before touching the cluster when one fails: a deployment without NFS directories or webhook
# trust leaves Notebooks unable to start.
groupshare_prerequisite_failed() {
  echo "GroupShare prerequisite '$1' failed; stopped before deploying. Fix it and run apply.sh again."
  exit 1
}
QNAP_IP="${QNAP_IP}" QNAP_MOUNT="${QNAP_MOUNT}" bash cgu/groupshare/scripts/bootstrap.sh nfs || groupshare_prerequisite_failed nfs
bash cgu/groupshare/scripts/bootstrap.sh secrets || groupshare_prerequisite_failed secrets
bash cgu/groupshare/scripts/bootstrap.sh vwc || groupshare_prerequisite_failed vwc
GROUPSHARE_RC=0

# Secret "ldap-admin" (namespaces default and auth) holds the LDAP admin password from env.ini;
# openldap, openldap-ltb-passwd and Dex read it. It is not in git, so write it before the apply below
# (pods would otherwise wait in CreateContainerConfigError). Values go through files, not the command line.
write_ldap_secret() {
  local d rc=0
  d="$(umask 077; mktemp -d)"
  ( umask 077
    printf '%s' "$LDAP_ADMIN_PASSWORD" > "$d/LDAP_ADMIN_PASSWORD"
    printf '%s' "$LDAP_ADMIN_PASSWORD" > "$d/LDAP_CONFIG_ADMIN_PASSWORD" ) || rc=1
  if [ "$rc" -eq 0 ]; then
    kubectl create ns auth --dry-run=client -o yaml | kubectl apply -f - >/dev/null || rc=1
  fi
  if [ "$rc" -eq 0 ]; then
    kubectl -n default create secret generic ldap-admin --from-file="$d" --dry-run=client -o yaml | kubectl apply -f - || rc=1
  fi
  if [ "$rc" -eq 0 ]; then
    kubectl -n auth create secret generic ldap-admin --from-file=LDAP_ADMIN_PASSWORD="$d/LDAP_ADMIN_PASSWORD" --dry-run=client -o yaml | kubectl apply -f - || rc=1
  fi
  rm -rf "$d"
  return "$rc"
}
write_ldap_secret || { echo "Could not write Secret ldap-admin; stopped before deploying. Fix it and run apply.sh again."; exit 1; }

# Kyverno enforces the profile-namespace security policies in cgu/security. Install it when the
# cluster has none (an existing Kyverno, from helm or plain manifests, is left as it is), and
# keep 2 admission controllers: the policies fail closed, so with a single replica every Pod
# create in a profile namespace is rejected while it restarts.
KYVERNO_CHART_VERSION=3.3.0  # Kyverno v1.13.0
if ! kubectl get crd clusterpolicies.kyverno.io >/dev/null 2>&1; then
  helm upgrade -i kyverno kyverno --repo https://kyverno.github.io/kyverno \
    --version "$KYVERNO_CHART_VERSION" \
    --namespace kyverno --create-namespace \
    --set admissionController.replicas=2 \
    --wait --timeout 10m || { echo "Kyverno install failed; stopped before deploying."; exit 1; }
fi
KYVERNO_REPLICAS=$(kubectl -n kyverno get deploy kyverno-admission-controller -o jsonpath='{.spec.replicas}' 2>/dev/null)
if [ -n "$KYVERNO_REPLICAS" ] && [ "$KYVERNO_REPLICAS" -lt 2 ]; then
  kubectl -n kyverno scale deploy/kyverno-admission-controller --replicas=2
fi
kubectl -n kyverno rollout status deploy/kyverno-admission-controller --timeout=5m \
  || { echo "Kyverno admission controller is not ready; stopped before deploying."; exit 1; }

# The manifest's ingress Service is ClusterIP (externalIPs are patched in below). Replace an existing
# Service only when its type differs; deleting it on every run cut all users off for the whole apply.
INGRESS_TYPE=$(kubectl -n istio-system get svc istio-ingressgateway -o jsonpath='{.spec.type}' 2>/dev/null)
if [ -n "$INGRESS_TYPE" ] && [ "$INGRESS_TYPE" != "ClusterIP" ]; then
  kubectl delete svc -n istio-system istio-ingressgateway
fi
# preserve_live_state.py keeps state the running cluster owns (existing PVCs, live ConfigMaps,
# injected caBundles, aggregated rules); on a new cluster everything is applied unchanged.
# Custom resources need a few rounds until their CRDs are ready, but never retry forever:
# the ingress, NVIDIA and QNAP steps below must still run.
APPLY_RC=1
for attempt in $(seq 1 15); do
  if kustomize build ./example | python3 preserve_live_state.py | kubectl apply -f -; then
    APPLY_RC=0
    break
  fi
  echo "Retrying to apply resources ($attempt/15)"
  sleep 20
done
# Steps after the apply: run all of them even if one fails, then report every failure and exit non-zero.
POST_FAILED=()
post_step() {   # post_step <name> <command...>
  local name=$1; shift
  "$@" || { echo "apply.sh: step '$name' failed"; POST_FAILED+=("$name"); }
}
post_step ingress-externalIPs kubectl patch svc -n istio-system istio-ingressgateway -p "{\"spec\":{\"externalIPs\":[\"${MASTER_IP}\"]}}"
bash cgu/groupshare/scripts/bootstrap.sh webhook || GROUPSHARE_RC=1
# kubectl patch svc -n istio-system istio-ingressgateway -p '{"spec":{"type":"ClusterIP"}}'
# --overwrite: without it a second run fails with "already has taint".
post_step control-plane-taint kubectl taint nodes "$(hostname -s)" node-role.kubernetes.io/control-plane:NoSchedule --overwrite
post_step helm-repo-add helm repo add nvdp https://nvidia.github.io/k8s-device-plugin --force-update
post_step helm-repo-update helm repo update nvdp
VER=0.15.1
post_step nvidia-device-plugin helm upgrade -i nvdp nvdp/nvidia-device-plugin \
  --version $VER \
  --namespace nvidia-device-plugin \
  --create-namespace \
  --set compatWithCPUManager=true \
  --set gfd.enabled=true \
  --set-file config.map.default=mps.config \
  --set-file config.map.nomps=nomps.config

# qnap-config: the patch (with the QNAP password) goes through a mode-600 temp file, not the
# command line, so it does not show up in `ps`.
patch_qnap_config() {
  local f rc=0
  f="$(umask 077; mktemp)"
  printf '{"data":{"ip":"%s","username":"%s","password":"%s"}}' \
    "$(printf '%s' "$QNAP_IP" | base64 -w0)" "$(printf '%s' "$QNAP_USERNAME" | base64 -w0)" \
    "$(printf '%s' "$QNAP_PASSWORD" | base64 -w0)" > "$f" || rc=1
  [ "$rc" -eq 0 ] && { kubectl patch cm qnap-config -n kubeflow --type merge --patch-file "$f" || rc=1; }
  rm -f "$f"
  return "$rc"
}
post_step qnap-config patch_qnap_config
post_step addqnap python3 addqnap.py

# Post-deploy GroupShare / NamespaceShare verification (read-only).
post_step groupshare-check bash cgu/groupshare/scripts/check.sh env.ini
RC=0
if [ "$APPLY_RC" -ne 0 ]; then
  echo "Some resources could not be applied after 15 attempts; see the kubectl errors above."
  RC=1
fi
if [ "$GROUPSHARE_RC" -ne 0 ]; then
  echo "GroupShare webhook is not ready (see bootstrap output above); Notebook create/update is blocked until it is."
  RC=1
fi
if [ "${#POST_FAILED[@]}" -gt 0 ]; then
  echo "Steps that failed: ${POST_FAILED[*]}"
  RC=1
fi
exit "$RC"
