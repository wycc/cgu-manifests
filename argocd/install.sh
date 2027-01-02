#!/bin/bash
# One command from "Argo CD installed" to "CGU Kubeflow running" on the simulation cluster.
# Run from the host that reaches the VMs (kubectl context = the sim cluster):
#   bash argocd/install.sh            # set up, wait and report each layer, then add the test login (sim-seed.sh)
#   bash argocd/install.sh --no-wait  # set up and return (no test login)
#   bash argocd/install.sh --no-seed  # wait as usual but do not add the test login
# Idempotent: safe to run again on a cluster that is already deployed.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WAIT=1; SEED=1
for a in "$@"; do
  case "$a" in
    --no-wait) WAIT=0 ;;
    --no-seed) SEED=0 ;;
    *) echo "unknown option: $a (use --no-wait, --no-seed)" >&2; exit 2 ;;
  esac
done
log() { printf '[%s] %s\n' "$(date +%H:%M:%S)" "$*"; }

command -v jq >/dev/null || { echo "jq is required" >&2; exit 1; }

# 1. only the simulation cluster
ctx="$(kubectl config current-context)"
server="$(kubectl config view --minify -o jsonpath='{.clusters[0].cluster.server}')"
log "cluster: $ctx ($server)"
case "$server" in
  *192.168.123.*) ;;
  *) echo "refusing: $server is not the simulation cluster (192.168.123.0/24)" >&2; exit 1 ;;
esac
kubectl -n argocd get deploy argocd-server >/dev/null || { echo "Argo CD is not installed in namespace argocd" >&2; exit 1; }

# 2. host firewall (root, done once by hand): warn only, this script never uses sudo
if systemctl is-active --quiet cgu-sim-egress-guard.service 2>/dev/null; then
  log "egress guard active"
else
  log "WARNING: egress guard not active; run once: sudo bash $HERE/host-egress-guard.sh"
fi

# 3. NFS server on k8s-master standing in for the QNAP
log "simulation NFS (sim-nfs.sh)"
bash "$HERE/sim-nfs.sh" >/dev/null

# 4. Argo CD settings: ignore rules + Application health (makes the root app's waves wait)
log "argocd-cm: ignore rules and Application health check"
kubectl -n argocd patch cm argocd-cm --type merge --patch-file "$HERE/argocd-cm-patch.yaml" >/dev/null

# 4b. LDAP admin password Secret ldap-admin (not in git; from argocd/.sim-ldap-admin-password),
#     needed before cgu-02-auth (openldap, openldap-ltb-passwd, Dex)
log "LDAP admin Secret (sim-ldap-secret.sh)"
bash "$HERE/sim-ldap-secret.sh" >/dev/null

# 5. the root Application; it syncs argocd/out from git, wave by wave
log "root Application cgu-root"
kubectl apply -f "$HERE/root-app.yaml" >/dev/null

[ "$WAIT" = 1 ] || { log "done (not waiting)"; exit 0; }

# 6. wait: report each Application as it turns Healthy
# Every Application in out/ (written by gen.py: `kind:` and `metadata:` start a line, `name:` is indented by 2).
app_names() {
  awk 'FNR==1 {app=0; meta=0}
       /^kind: / {app = ($2 == "Application")}
       /^[^ ]/ {meta = ($1 == "metadata:")}
       app && meta && /^  name: / {print $2}' "$HERE"/out/*.yaml
}
# Prints "ok" (Synced/Healthy), "prune <objects>" (Healthy, and OutOfSync only because of objects that were
# removed from git: prune is off, so that never becomes Synced by itself), "refresh" (a refresh was requested and
# is not done, so the status is old) or "wait" (anything else).
app_state() {
  kubectl -n argocd get application "$1" -o json 2>/dev/null | jq -r '
    [.status.resources[]? | select(.status == "OutOfSync")] as $out
    | if .metadata.annotations["argocd.argoproj.io/refresh"] then "refresh"
      elif .status.health.status != "Healthy" then "wait"
      elif .status.sync.status == "Synced" then "ok"
      elif .status.sync.status == "OutOfSync" and ($out | length) > 0 and ($out | all(.requiresPruning == true))
      then "prune " + ($out | map(.kind + " " + (if (.namespace // "") == "" then "" else .namespace + "/" end) + .name) | join(", "))
      else "wait" end' 2>/dev/null || true
}
# "refresh" as above, "busy" while the root app syncs (or has never synced), else "idle"
root_state() {
  kubectl -n argocd get application cgu-root -o json 2>/dev/null | jq -r '
    if .metadata.annotations["argocd.argoproj.io/refresh"] then "refresh"
    elif (.status.operationState.phase // "Running") == "Running" then "busy" else "idle" end' 2>/dev/null || true
}
apps="$(app_names)"
[ "$(wc -w <<<"$apps")" = "$(grep -lx 'kind: Application' "$HERE"/out/*.yaml | wc -l)" ] && [ -n "$apps" ] \
  || { echo "cannot read the Application names from $HERE/out/*.yaml; run gen.py again" >&2; exit 1; }
# Right after a push the Applications still show the result for the old commit, so Synced/Healthy means nothing
# yet. A hard refresh makes Argo CD read git again; it removes the annotation when the comparison is done.
refresh_all() {
  for a in cgu-root $apps; do   # an Application that the root app has not created yet is skipped
    kubectl -n argocd annotate application "$a" argocd.argoproj.io/refresh=hard --overwrite >/dev/null 2>&1 || true
  done
}
start=$(date +%s); declare -A done_at=() leftover=()
confirming=0
refresh_all
while :; do
  waiting=""; refreshing=""; leftover=()
  # the root app creates and updates the others: nothing is final while its sync is running
  case "$(root_state)" in idle) ;; refresh) refreshing=" cgu-root" ;; *) waiting=" cgu-root" ;; esac
  for a in $apps; do
    st="$(app_state "$a")"
    case "$st" in
      ok) [ -n "${done_at[$a]:-}" ] || { done_at[$a]=$(( $(date +%s) - start )); log "$a Healthy (+${done_at[$a]}s)"; } ;;
      "prune "*)
        leftover[$a]="${st#prune }"
        [ -n "${done_at[$a]:-}" ] || { done_at[$a]=$(( $(date +%s) - start ))
          log "$a Healthy (+${done_at[$a]}s), still OutOfSync: only objects removed from git are left"; } ;;
      refresh) refreshing="$refreshing $a" ;;
      *) waiting="$waiting $a"
         [ -z "${done_at[$a]:-}" ] || { unset "done_at[$a]"; log "$a is changing again"; } ;;
    esac
  done
  [ -z "$waiting" ] || confirming=0
  if [ -z "$waiting$refreshing" ]; then
    [ "$confirming" = 1 ] && break
    confirming=1; refresh_all      # all done: compare everything with git once more before saying so
  fi
  if [ $(( $(date +%s) - start )) -gt 3600 ]; then
    log "still not Synced/Healthy after 60 min:$waiting$refreshing"; kubectl -n argocd get applications; exit 1
  fi
  sleep 10
done
if [ "${#leftover[@]}" -eq 0 ]; then
  log "all layers Synced/Healthy in $(( $(date +%s) - start ))s"
else
  log "all layers Healthy in $(( $(date +%s) - start ))s, but these stay OutOfSync until old objects are deleted by hand:"
  for a in $apps; do
    [ -n "${leftover[$a]:-}" ] && log "NOTICE: $a: waiting for pruning: ${leftover[$a]}"
  done
  log "NOTICE: Argo CD does not delete them (prune is off); check and delete them as in argocd/README.md section 7"
fi

# 7. the root app may still show OutOfSync from a comparison made while the last layer was changing:
#    a hard refresh makes Argo CD compare again
kubectl -n argocd annotate application cgu-root argocd.argoproj.io/refresh=hard --overwrite >/dev/null
for _ in $(seq 1 30); do
  sleep 5
  st="$(kubectl -n argocd get application cgu-root -o jsonpath='{.status.sync.status}/{.status.health.status}' 2>/dev/null || true)"
  [ "$st" = "Synced/Healthy" ] && break
done
[ "$st" = "Synced/Healthy" ] && log "cgu-root $st" || log "WARNING: cgu-root still ${st:-unknown} after the refresh (the layers themselves are Healthy)"

# 8. test data: LDAP login `user` for Kubeflow
if [ "$SEED" = 1 ]; then
  log "test login (sim-seed.sh)"
  bash "$HERE/sim-seed.sh"
fi
log "done"
