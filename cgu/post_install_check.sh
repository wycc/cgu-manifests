#!/bin/bash
# Read-only check for a problem that does not show in the Pod status. Used by apply.sh; safe to run by hand.
#
#   bash cgu/post_install_check.sh sidecars   # Deployments whose Pods lack the Istio sidecar
#
# Namespaces in APPLY_SKIP_NAMESPACES (env.ini, exported by apply.sh) are left out.
# Exit code 0 = checked and fine; 1 = a problem was found, or the check itself could not be done.
set -u
APPLY_SKIP_NAMESPACES="${APPLY_SKIP_NAMESPACES:-}"

log() { echo "[post-install-check] $*"; }

# Prints "<namespace> <deployment>" for every Deployment that should have a sidecar but has a Pod without one.
# Profile namespaces are left out: what runs there belongs to the users.
missing_sidecars() {
  local f rc=0
  f="$(mktemp)" || return 1
  kubectl get namespaces,deployments,pods -A -o json > "$f" && python3 - "$f" <<'PY' || rc=1
import json, os, sys

skip = {n.strip() for n in os.environ.get("APPLY_SKIP_NAMESPACES", "").split(",")}
items = json.load(open(sys.argv[1]))["items"]
KEY = "sidecar.istio.io/inject"

def labels(meta):
    return meta.get("labels") or {}

def wanted(template):
    meta = template.get("metadata") or {}
    value = labels(meta).get(KEY, (meta.get("annotations") or {}).get(KEY, "true"))   # the label wins, as in Istio
    return str(value).lower() not in ("false", "n", "no", "off") and not template["spec"].get("hostNetwork")

namespaces = {i["metadata"]["name"] for i in items if i["kind"] == "Namespace"
              and labels(i["metadata"]).get("istio-injection") == "enabled"
              and labels(i["metadata"]).get("app.kubernetes.io/part-of") != "kubeflow-profile"} - skip
pods = [i for i in items if i["kind"] == "Pod" and not i["metadata"].get("deletionTimestamp")
        and i.get("status", {}).get("phase") not in ("Succeeded", "Failed")]
for d in items:
    if d["kind"] != "Deployment" or d["metadata"]["namespace"] not in namespaces or not wanted(d["spec"]["template"]):
        continue
    selector = (d["spec"]["selector"].get("matchLabels") or {}).items()
    for p in pods:
        if p["metadata"]["namespace"] == d["metadata"]["namespace"] and selector and selector <= labels(p["metadata"]).items():
            spec = p["spec"]
            if not any(c["name"] == "istio-proxy" for c in spec["containers"] + (spec.get("initContainers") or [])):
                print(d["metadata"]["namespace"], d["metadata"]["name"])
                break
PY
  rm -f "$f"
  return "$rc"
}

# Waits for the rollouts of the Deployments in $1: about $2 seconds together, plus up to 10 s for each one left then
# (a slow API server needs a few seconds just to say that a rollout is finished).
# The ones that did not finish, or could not be read, are left in UNFINISHED, one "<namespace> <deployment>" per line.
wait_rollouts() {
  local ns name rc=0 end=$((SECONDS + $2))
  UNFINISHED=""
  while read -r ns name; do
    kubectl -n "$ns" rollout status "deploy/$name" --timeout="$((end - SECONDS > 10 ? end - SECONDS : 10))s" </dev/null \
      || { rc=1; UNFINISHED+="$ns $name"$'\n'; }
  done <<<"$1"
  return "$rc"
}

# On a new cluster the injector's webhook is created before the platform's Deployments (sortOptions in
# example/kustomization.yaml) and Pods are refused until istiod answers, so none should lack its sidecar. With another
# object order (an overlay around example/ without those sortOptions) they start without one and stay that way.
check_sidecars() {
  local list stuck rest ns name
  UNFINISHED=""
  list="$(missing_sidecars)" || { log "cannot check the sidecars (kubectl or python3 failed)"; return 1; }
  if [ -n "$list" ]; then   # an old Pod without a sidecar may just be waiting for its replacement
    wait_rollouts "$list" 120
    list="$(missing_sidecars)" || { log "cannot check the sidecars (kubectl or python3 failed)"; return 1; }
  fi
  [ -n "$list" ] || { log "sidecars: ok"; return 0; }
  log "Deployments with a Pod without the Istio sidecar; pages such as /jupyter/ and /volumes/ may hang."
  log "Running apply.sh again does not fix this."
  stuck="$(grep -xF -- "${UNFINISHED%$'\n'}" <<<"$list")"
  rest="$(grep -vxF -- "${UNFINISHED%$'\n'}" <<<"$list")"
  if [ -n "$rest" ]; then
    log "Restart these when a short interruption is acceptable:"
    while read -r ns name; do echo "  kubectl -n $ns rollout restart deploy/$name"; done <<<"$rest"
  fi
  if [ -n "$stuck" ]; then
    log "The rollout of these did not finish or could not be read (see the kubectl output above). Find out why, then"
    log "run this check again; a restart helps only if their newest Pod lacks the sidecar too:"
    while read -r ns name; do echo "  $ns/$name"; done <<<"$stuck"
  fi
  return 1
}

case "${1:-} ${2:-}" in
  "sidecars ") check_sidecars ;;
  *) echo "usage: $0 sidecars" >&2; exit 2 ;;
esac
