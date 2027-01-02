#!/bin/bash
# Offline tests for apply.sh on new / interrupted / existing clusters: GroupShare CA order, Kyverno,
# pullimage and the Istio sidecar check; and for a missing, unreadable, unfilled or broken env.ini (also
# qnap.sh, addqnap.py, check.sh). No cluster needed: kubectl, helm, kustomize and mount are stub functions, and
# apply.sh runs in a temporary copy of the files it touches.   Usage: bash cgu/test_post_install.sh
set -u
REPO="$(cd "$(dirname "$0")/.." && pwd)"
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
export S="$TMP/state"
FAILED=0

mkdir -p "$TMP/repo"
( cd "$REPO" && cp --parents apply.sh cgu/post_install_check.sh cgu/groupshare/scripts/bootstrap.sh \
    cgu/groupshare/deploy/*.yaml cgu/namespace_share/deploy/*.yaml cgu/security/*.yaml cgu/daemonset_watcher/deployment.yaml \
    common/dex/overlays/ldap-backend/full-stack-deployment.yaml common/kubeflow-namespace/base/namespace.yaml "$TMP/repo" )
# Not under test, and they would call the real kubectl / NFS server.
printf 'import sys\nif "--validate-env" not in sys.argv: sys.stdout.write(sys.stdin.read())\n' > "$TMP/repo/preserve_live_state.py"
: > "$TMP/repo/addqnap.py"; echo 'exit 0' > "$TMP/repo/cgu/groupshare/scripts/check.sh"
cat > "$TMP/repo/env.ini" <<'I'
MASTER_IP=192.0.2.1
QNAP_IP=192.0.2.2
QNAP_USERNAME=u
QNAP_PASSWORD=p
QNAP_MOUNT=/share
QNAP_SHARED_NAMESPACE=kf-storage
QNAP_NFS_DEPLOYMENT=nfs
LDAP_ADMIN_PASSWORD=x
I

objects() {   # one platform Deployment, one that opts out, one owned by a user; sidecar only when $S/injected exists
  python3 - "$([ -e "$S/injected" ] && echo 1)" <<'PY'
import json, os, sys
ns = lambda n, **l: {"kind": "Namespace", "metadata": {"name": n, "labels": {k.replace("_", "-"): v for k, v in l.items()}}}
def pod(n, name, spec, phase="Running", **meta):
    return {"kind": "Pod", "metadata": {"namespace": n, "name": name + "-x", "labels": {"app": name}, **meta}, "spec": spec, "status": {"phase": phase}}
def app(n, name, sidecar, tl={}, ts={}, **ann):
    c = [{"name": "main"}] + ([{"name": "istio-proxy"}] if sidecar else [])
    t = {"metadata": {"labels": {"app": name, **tl}, "annotations": {k.replace("_", "/"): v for k, v in ann.items()}}, "spec": {"containers": c[:1], **ts}}
    return [{"kind": "Deployment", "metadata": {"namespace": n, "name": name}, "spec": {"selector": {"matchLabels": {"app": name}}, "template": t}},
            {"kind": "Pod", "metadata": {"namespace": n, "name": name + "-1", "labels": {"app": name}}, "spec": {"containers": c}, "status": {"phase": "Running"}}]
user = ns("alice", istio_injection="enabled"); user["metadata"]["labels"]["app.kubernetes.io/part-of"] = "kubeflow-profile"
# Shares one of its two selector labels with a Pod that opted out.
twolabels = app("kubeflow", "twolabels", True); twolabels[0]["spec"]["selector"]["matchLabels"]["tier"] = "web"; twolabels[1]["metadata"]["labels"]["tier"] = "web"
print(json.dumps({"items": [ns("kubeflow", istio_injection="enabled"), ns("istio-system", istio_injection="disabled"), user,
  *app("kubeflow", "jupyter", bool(sys.argv[1])), *app("kubeflow", "volumes", bool(sys.argv[1])),
  *app("kubeflow", "optlabel", False, tl={"sidecar.istio.io/inject": "false"}), *app("kubeflow", "labelwins", False, tl={"sidecar.istio.io/inject": "false"}, **{"sidecar.istio.io_inject": "true"}), *app("kubeflow", "hostnet", False, ts={"hostNetwork": True}),
  *app("kubeflow", "finished", True), pod("kubeflow", "finished", {"containers": [{"name": "main"}]}, phase="Failed"),
  *app("kubeflow", "leaving", True), pod("kubeflow", "leaving", {"containers": [{"name": "main"}]}, deletionTimestamp="2026-01-01T00:00:00Z"),
  *app("kubeflow", "native", True)[:1], pod("kubeflow", "native", {"containers": [{"name": "main"}], "initContainers": [{"name": "istio-proxy"}]}),
  *app("kubeflow", "samelabel", True), pod("alice", "samelabel", {"containers": [{"name": "main"}]}), *app("kubeflow", "katib", False, **{"sidecar.istio.io_inject": "false"}),
  *app("kubeflow", "twopods", True), pod("kubeflow", "twopods", {"containers": [{"name": "main"}]} if os.path.exists(os.environ["S"] + "/second-pod-bad") else {"containers": [{"name": "istio-proxy"}]}),
  pod("kubeflow", "other", {"containers": [{"name": "main"}]}, labels={"app": "other", "tier": "web"}),
  *twolabels, *app("istio-system", "istiod", False), *app("alice", "own", False)]}))
PY
}
kubectl() {
  echo "kubectl $*" >> "$S/calls"
  local a=" $* "
  case "$a" in
    *" get namespace kubeflow "*)
      [ -e "$S/ns-error" ] && { echo "Error from server (Forbidden): no" >&2; return 1; }
      [ -e "$S/ns" ] || { echo 'Error from server (NotFound): namespaces "kubeflow" not found' >&2; return 1; } ;;
    *" get namespaces,deployments,pods "*) [ -e "$S/list-error" ] && return 1; [ -e "$S/second-list-error" ] && [ -e "$S/listed" ] && return 1; touch "$S/listed"; objects ;;
    *" get secret groupshare-webhook-trust "*allow-direct-injection*) [ -e "$S/annotated" ] && echo true ;;
    *" get secret groupshare-webhook-ca-2026 "*tls*) [ -e "$S/ca-unreadable" ] || echo Y2E= ;;
    *" annotate secret groupshare-webhook-trust "*) [ -e "$S/annotate-fails" ] && return 1; touch "$S/annotated" ;;
    *" get secret groupshare-webhook-"*) [ -e "$S/${a##* get secret }" ] 2>/dev/null || ls "$S" | grep -qx "$(sed 's/.* get secret \([^ ]*\) .*/\1/' <<<"$a")" ;;
    *" get secret "*) return 1 ;;
    *" create secret "*"--dry-run"*|*" create ns "*) echo "kind: X" ;;
    *" create secret "*) touch "$S/$(sed 's/.* create secret [a-z]* \([^ ]*\) .*/\1/' <<<"$a")" ;;
    *" apply -f - "*) grep -q "from-kustomize" && { [ -e "$S/main-apply-fails" ] && return 1; echo "MAIN-APPLY" >> "$S/calls"; touch "$S/ns"; }; return 0 ;;
    *" apply -f "*"kubeflow-namespace/base/namespace.yaml "*) [ -e "$S/ns-apply-fails" ] && return 1; touch "$S/ns" ;;
    *" kyverno-admission-controller "*|*" deploy/kyverno-admission-controller "*) [ -e "$S/kyverno-api-down" ] && { echo "The connection to the server was refused" >&2; return 1; }
      [ -e "$S/no-kyverno" ] && { echo 'Error from server (NotFound): deployments.apps "kyverno-admission-controller" not found' >&2; return 1; }; echo 2 ;;
    *" get validatingwebhookconfiguration "*) [ -e "$S/webhook-fails" ] && return 1; echo caBundle ;;
    *" get crd prometheusrules"*) return 1 ;;
    *" rollout status deploy/jupyter "*)
      [ -e "$S/rollout-slow" ] && { command sleep 3; return 1; }
      [ -e "$S/rollout-late" ] && { touch "$S/injected"; return 1; }
      [ -e "$S/rollout-fails" ] && return 1
      if [ -e "$S/rolling" ]; then touch "$S/injected"; fi ;;
    *" rollout status deploy/volumes "*) [ ! -e "$S/volumes-stuck" ] ;;
    *" -n pullimage get deploy pullimage -o jsonpath={.spec.replicas} "*)
      [ -e "$S/pullimage-api-down" ] && { echo "The connection to the server was refused" >&2; return 1; }
      [ -e "$S/pullimage-no-host" ] && { echo 'dial tcp: lookup api: no such host (server not found)' >&2; return 1; }
      [ -e "$S/pullimage-forbidden" ] && { echo 'Error from server (Forbidden): deployments.apps "pullimage" is forbidden' >&2; return 1; }
      [ -e "$S/kubectl-warns" ] && echo "E0101 memcache.go:265] couldn't get resource list for metrics.k8s.io/v1beta1" >&2
      [ -e "$S/pullimage-0" ] && { echo -n 0; return 0; }
      [ -e "$S/pullimage-1" ] && { echo -n 1; return 0; }
      echo 'Error from server (NotFound): deployments.apps "pullimage" not found' >&2; return 1 ;;
  esac
}
helm() { :; }; mount() { mkdir -p "${@: -1}/_namespaces"; }; umount() { rm -rf "$1/_namespaces"; }
kustomize() { echo "from-kustomize: 1"; }; sleep() { :; }; showmount() { :; }
export -f kubectl objects helm mount umount kustomize sleep showmount

scenario() { NAME=$1; shift; rm -rf "$S"; mkdir -p "$S"; for f in "$@"; do touch "$S/$f"; done; }
apply() { ( cd "$TMP/repo" && bash apply.sh ) > "$S/out" 2>&1; RC=$?; }
check() { ( cd "$TMP/repo" && bash cgu/post_install_check.sh "$@" ) > "$S/out" 2>&1; RC=$?; }
ok() { if "${@:2}"; then echo "ok    $NAME: $1"; else echo "FAIL  $NAME: $1"; FAILED=1; sed 's/^/      | /' "$S/out" | tail -15; fi; }
rc_is() { [ "$RC" -eq "$1" ]; }
said() { grep -qF -- "$1" "$S/out"; }
line() { grep -qxF -- "$1" "$S/out"; }
called() { grep -qE -- "$1" "$S/calls"; }
not() { ! "$@"; }
before() { local a b; a=$(grep -nE -m1 -- "$1" "$S/calls" | cut -d: -f1); b=$(grep -nE -m1 -- "$2" "$S/calls" | cut -d: -f1); [ -n "$a" ] && [ -n "$b" ] && [ "$a" -lt "$b" ]; }
EXISTING="ns groupshare-webhook-ca-2026 groupshare-webhook-trust annotated"

scenario "new cluster, Pods without a sidecar"; apply
ok "namespace before CA" before 'kubeflow-namespace/base/namespace.yaml' 'create secret tls groupshare-webhook-ca'
ok "CA and trust before the main apply" before 'create secret generic groupshare-webhook-trust' MAIN-APPLY
ok "reports the missing sidecars, restarts nothing" eval "rc_is 1 && not called 'rollout restart'"

scenario "new cluster, everything fine" injected; apply; ok "exit 0" rc_is 0; ok "applies" called MAIN-APPLY

scenario "existing cluster, Pods without a sidecar" $EXISTING; apply
ok "exit 1" rc_is 1
ok "restarts nothing" not called 'rollout restart'
ok "says first that the manifests are applied" eval '[ "$(grep -n -m1 "All manifests are applied" "$S/out" | cut -d: -f1)" -lt "$(grep -n -m1 "without the Istio sidecar" "$S/out" | cut -d: -f1)" ]'
ok "says that a rerun does not help" said 'Running apply.sh again does not fix this'
ok "prints the restart command" said 'kubectl -n kubeflow rollout restart deploy/jupyter'
ok "names the failed step" said 'Steps that failed: istio-sidecar-check'

scenario "existing cluster" $EXISTING injected; apply
ok "exit 0" rc_is 0
ok "restarts nothing" not called 'rollout restart'
ok "does not touch the namespace or the Secrets" not called 'kubeflow-namespace|create secret (tls|generic groupshare)|annotate secret'

scenario "namespace lookup fails" ns-error; apply
ok "exit 1" rc_is 1
ok "stops before the main apply" not called 'MAIN-APPLY|kubeflow-namespace'

scenario "a rollout is already replacing the old Pod" $EXISTING rolling; check sidecars
ok "exit 0" rc_is 0; ok "no restart advice" not said 'rollout restart'
scenario "one rollout is stuck, another Deployment lacks its sidecar" $EXISTING rollout-fails; check sidecars
ok "exit 1" rc_is 1; ok "reports the stuck one" eval "said 'did not finish' && line '  kubeflow/jupyter'"; ok "waits about 2 minutes at most" called 'rollout status deploy/jupyter --timeout=(120|11[0-9])s'
ok "advises a restart of the other one only" eval "said 'rollout restart deploy/volumes' && not said 'rollout restart deploy/jupyter' && not said '  kubeflow/volumes'"
scenario "every rollout is stuck" $EXISTING rollout-fails volumes-stuck; check sidecars
ok "exit 1" rc_is 1; ok "lists each on its own line, and says what they lack" eval "line '  kubeflow/jupyter' && line '  kubeflow/volumes' && said 'without the Istio sidecar'"
ok "no restart command, no ok" eval "not said 'rollout restart' && not said 'sidecars: ok'"
scenario "the first rollout uses a part of the time" $EXISTING rollout-slow; check sidecars
ok "the others get only the rest" called 'rollout status deploy/volumes --timeout=11[0-8]s'
scenario "only the second Pod lacks its sidecar" $EXISTING injected second-pod-bad; check sidecars
ok "exit 1" rc_is 1; ok "names it" said 'rollout restart deploy/twopods'
scenario "a rollout finishes just after the deadline" $EXISTING rollout-late; check sidecars
ok "exit 0" rc_is 0; ok "says ok" said 'sidecars: ok'
scenario "second sidecar list not readable" $EXISTING second-list-error; check sidecars
ok "exit 1" rc_is 1; ok "says cannot check" eval "said 'cannot check' && not said 'sidecars: ok'"
scenario "main apply always fails" $EXISTING injected main-apply-fails; apply
ok "exit 1" rc_is 1; ok "does not claim that the manifests are applied" eval "said 'after 15 attempts' && not said 'manifests'"
scenario "webhook and another step fail" $EXISTING webhook-fails; apply
ok "exit 1" rc_is 1; ok "names both" said 'Steps that failed: groupshare-webhook istio-sidecar-check'
scenario "GroupShare webhook not ready" $EXISTING injected webhook-fails; apply
ok "exit 1" rc_is 1; ok "says what it blocks" said 'The GroupShare webhook step failed'; ok "is in the list of failed steps" said 'Steps that failed: groupshare-webhook'
scenario "Kyverno lookup fails (API error)" $EXISTING injected kyverno-api-down; apply
ok "exit 1" rc_is 1; ok "does not advise an uninstall" not said 'uninstall kyverno'; ok "stops before the main apply" not called MAIN-APPLY
scenario "namespace cannot be created" ns-apply-fails; apply
ok "exit 1" rc_is 1; ok "stops before the main apply" not called MAIN-APPLY
scenario "trust Secret left without its annotation" injected ns groupshare-webhook-ca-2026 groupshare-webhook-trust; apply
ok "exit 0" rc_is 0; ok "annotates it" called 'annotate secret groupshare-webhook-trust'
scenario "annotation fails" annotate-fails; apply
ok "exit 1" rc_is 1; ok "stops before the main apply" not called MAIN-APPLY
scenario "CA not readable" ca-unreadable; apply
ok "exit 1" rc_is 1; ok "creates no empty trust Secret" not called 'create secret generic groupshare-webhook-trust'
scenario "Kyverno install was interrupted" no-kyverno; apply
ok "exit 1" rc_is 1; ok "tells how to repair" said 'uninstall kyverno --no-hooks'; ok "stops at once" not called 'MAIN-APPLY|rollout status deploy/kyverno'
scenario "skipped namespaces"; export APPLY_SKIP_NAMESPACES="other, kubeflow"
check sidecars; ok "exit 0" rc_is 0; unset APPLY_SKIP_NAMESPACES

UNTOUCHED='MAIN-APPLY| (create|apply|patch|annotate|delete|scale|taint|label) '
scenario "pullimage was scaled to 0" $EXISTING injected pullimage-0; apply
ok "exit 1" rc_is 1; ok "changes nothing" not called "$UNTOUCHED"; ok "says how to go on" eval "said 'APPLY_SKIP_NAMESPACES=pullimage' && said 'Do not just scale it up'"
scenario "pullimage was scaled to 0, kubectl also prints a warning" $EXISTING injected pullimage-0 kubectl-warns; apply
ok "exit 1" rc_is 1; ok "changes nothing" not called "$UNTOUCHED"
scenario "pullimage was scaled to 0, the setting is misspelled" $EXISTING injected pullimage-0
cp "$TMP/repo/env.ini" "$TMP/env.keep"; echo 'APPLY_SKIP_NAMESPACES=pull-image' >> "$TMP/repo/env.ini"; apply; cp "$TMP/env.keep" "$TMP/repo/env.ini"
ok "exit 1" rc_is 1; ok "changes nothing" not called "$UNTOUCHED"
PULL="$TMP/repo/cgu/daemonset_watcher/deployment.yaml"; cp "$PULL" "$TMP/pull.keep"
for v in V1.0.0 V1.0.1; do sed -i "s#/pullimage:.*#/pullimage:$v#" "$PULL"
scenario "pullimage is started on purpose, the repo has $v" $EXISTING injected pullimage-0; APPLY_START_PULLIMAGE=1 apply
if [ $v = V1.0.0 ]; then ok "exit 1" rc_is 1; ok "changes nothing" not called "$UNTOUCHED"; ok "says why" said 'still has the faulty V1.0.0'
else ok "exit 0" rc_is 0; ok "applies" called MAIN-APPLY; fi; done; cp "$TMP/pull.keep" "$PULL"
for setting in APPLY_SKIP_NAMESPACES=pullimage-old 'APPLY_SKIP_NAMESPACES="pull image"' APPLY_START_PULLIMAGE=0; do scenario "pullimage was scaled to 0, $setting" $EXISTING injected pullimage-0
cp "$TMP/repo/env.ini" "$TMP/env.keep"; echo "$setting" >> "$TMP/repo/env.ini"; apply; cp "$TMP/env.keep" "$TMP/repo/env.ini"
ok "exit 1" rc_is 1; ok "changes nothing, says why" eval '! called "$UNTOUCHED" && said "is scaled to 0 on this cluster"'; done
scenario "pullimage lookup: no such host" $EXISTING injected pullimage-no-host; apply; ok "exit 1" rc_is 1; ok "changes nothing" not called "$UNTOUCHED"
scenario "pullimage lookup is forbidden" $EXISTING injected pullimage-forbidden; apply
ok "exit 1" rc_is 1; ok "changes nothing" not called "$UNTOUCHED"
scenario "pullimage was scaled to 0 and is skipped" $EXISTING injected pullimage-0
cp "$TMP/repo/env.ini" "$TMP/env.keep"; echo 'APPLY_SKIP_NAMESPACES="other, pullimage"' >> "$TMP/repo/env.ini"; apply; cp "$TMP/env.keep" "$TMP/repo/env.ini"
ok "exit 0" rc_is 0; ok "applies" called MAIN-APPLY
scenario "pullimage is skipped, env.ini has Windows line ends" $EXISTING injected pullimage-0
cp "$TMP/repo/env.ini" "$TMP/env.keep"; printf 'APPLY_SKIP_NAMESPACES=pullimage\r\n' >> "$TMP/repo/env.ini"; apply; cp "$TMP/env.keep" "$TMP/repo/env.ini"
ok "exit 1" rc_is 1; ok "changes nothing, says why" eval '[ ! -e "$S/calls" ] && said "Windows (CRLF) line endings"'
scenario "pullimage is running" $EXISTING injected pullimage-1; apply; ok "exit 0" rc_is 0; ok "applies" called MAIN-APPLY
scenario "pullimage lookup fails (API error)" $EXISTING injected pullimage-api-down; apply
ok "exit 1" rc_is 1; ok "changes nothing" not called "$UNTOUCHED"

# env.ini missing / a directory / not readable / still the template / CRLF / a syntax error: every script that reads it stops before its first
# kubectl call. In its own directory, with the real addqnap.py and check.sh. addqnap.py runs without PATH: it starts
# kubectl through sh, which may not know the stub function and would find the real one.
ENVT="$TMP/envtest"; mkdir -p "$ENVT"; cp "$REPO"/{apply.sh,qnap.sh,addqnap.py,cgu/groupshare/scripts/check.sh} "$ENVT"
PY="$(command -v python3)"
run() {   # run <script>; as if an earlier shell had exported the QNAP address
  ( cd "$ENVT" && export QNAP_IP=192.0.2.9 QNAP_MOUNT=/old QNAP_SHARED_NAMESPACE=old
    case "$1" in *.py) PATH=/nonexistent "$PY" "$1" ;; *) bash "$1" ;; esac ) > "$S/out" 2>&1; RC=$?
}
stops() { [ "$RC" -ne 0 ] && [ ! -e "$S/calls" ] && ! grep -q Traceback "$S/out"; }
for script in apply.sh qnap.sh addqnap.py check.sh; do
  rm -rf "$ENVT/env.ini"
  scenario "$script, no env.ini"; run $script; ok "stops before kubectl" stops; ok "says what to do" said 'cp env.ini.example env.ini && chmod 600 env.ini'
  mkdir "$ENVT/env.ini"
  scenario "$script, env.ini is a directory"; run $script; ok "stops before kubectl" stops
  rmdir "$ENVT/env.ini"; cp "$TMP/repo/env.ini" "$ENVT/env.ini"
  if [ "$(id -u)" -ne 0 ]; then   # root can read everything
    chmod 000 "$ENVT/env.ini"; scenario "$script, env.ini is not readable"; run $script; ok "stops before kubectl" stops; chmod 600 "$ENVT/env.ini"
  fi
  cp "$REPO/env.ini.example" "$ENVT/env.ini"
  scenario "$script, env.ini is the unfilled template"; run $script; ok "stops before kubectl" stops; ok "names a missing setting" grep -qE 'MASTER_IP|QNAP_IP' "$S/out"
done
# addqnap.py is not in this list: it strips each value, and it does not run env.ini as shell.
for script in apply.sh qnap.sh check.sh; do
  for from in "$TMP/repo/env.ini" "$REPO/env.ini.example"; do
    sed 's/$/\r/' "$from" > "$ENVT/env.ini"
    scenario "$script, ${from##*/} with Windows line ends"; run $script; ok "stops before kubectl" stops; ok "says why" said 'CRLF'
  done
  ( cd "$ENVT" && cp "$TMP/repo/env.ini" env.ini && sed -i 's/$/\r/' env.ini && eval "$(bash $script | grep -o "sed -i .*")" )
  ok "the printed command repairs the file" cmp -s "$TMP/repo/env.ini" "$ENVT/env.ini"
  echo "QNAP_MOUNT='/share" >> "$ENVT/env.ini"
  scenario "$script, a quote in env.ini is not closed"; run $script; ok "stops before kubectl" stops
done
sed 's/^QNAP_PASSWORD=.*/QNAP_PASSWORD=/' "$TMP/repo/env.ini" > "$ENVT/env.ini"
scenario "qnap.sh, no QNAP password"; run qnap.sh; ok "stops before kubectl" stops
cp "$TMP/repo/env.ini" "$ENVT/env.ini"; : > "$ENVT/addqnap.py"
scenario "qnap.sh, env.ini is filled in"; run qnap.sh; ok "exit 0" rc_is 0; ok "writes qnap-config" called 'patch cm qnap-config'
scenario "check.sh, env.ini is filled in"; run check.sh; ok "checks the namespace from env.ini" called '-n kf-storage get cm groupshare-nfs-defaults'
mkdir "$TMP/inpath"; echo 'QNAP_SHARED_NAMESPACE=wrong' > "$TMP/inpath/env.ini"
scenario "check.sh, another env.ini in PATH"; PATH="$TMP/inpath:$PATH" run check.sh; ok "reads the one in the current directory" called '-n kf-storage get cm groupshare-nfs-defaults'

# The Argo CD Job runs the same steps as "bootstrap.sh secrets" from its own copy of the commands.
python3 - "$REPO/argocd/bootstrap/groupshare-ca/job.yaml" > "$TMP/job.sh" <<'PY'
import sys, yaml
job = next(d for d in yaml.safe_load_all(open(sys.argv[1])) if d["kind"] == "Job")
print(job["spec"]["template"]["spec"]["containers"][0]["args"][0].replace("$(cat /var/run/secrets/kubernetes.io/serviceaccount/namespace)", "kubeflow"))
PY
job() { ( cd "$TMP" && bash -ec "$(cat "$TMP/job.sh")" ) > "$S/out" 2>&1; RC=$?; }
scenario "Argo CD Job, new cluster"; job
ok "exit 0" rc_is 0; ok "CA, trust, annotation" eval "before 'create secret tls' 'create secret generic' && before 'create secret generic' 'annotate secret'"
scenario "Argo CD Job, trust Secret without its annotation" groupshare-webhook-ca-2026 groupshare-webhook-trust; job
ok "exit 0" rc_is 0; ok "only annotates it" eval "called 'annotate secret groupshare-webhook-trust' && not called 'create secret'"
scenario "Argo CD Job, CA not readable" ca-unreadable; job
ok "exit 1" rc_is 1; ok "creates no empty trust Secret" not called 'create secret generic'

scenario "sidecar list not readable" list-error; check sidecars
ok "exit 1" rc_is 1; ok "says cannot check" said 'cannot check'

[ "$FAILED" -eq 0 ] && echo "ALL PASSED" || echo "SOME TESTS FAILED"
exit "$FAILED"
