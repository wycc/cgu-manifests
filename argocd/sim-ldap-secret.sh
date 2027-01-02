#!/bin/bash
# Secret "ldap-admin" (LDAP admin password) on the simulation cluster; production gets it from apply.sh.
# Run from the host (install.sh runs it before the root Application):  bash argocd/sim-ldap-secret.sh
#
# The password is read from argocd/.sim-ldap-admin-password (gitignored, mode 600). When that file is
# missing or empty it is filled once from the cluster: Secret default/ldap-admin, else the chart's
# old Secret default/openldap that git used to create. Never invent a new password here: the existing
# LDAP data (cn=admin and cn=config) and the ldap_backend image still use the old one.
# A trailing newline / CR in the file is ignored. When the file and an existing ldap-admin / openldap
# Secret disagree the script stops (LDAP_ADMIN_PASSWORD_ROTATE=1 overrides, after changing LDAP itself).
# The password must not contain '"', '\' or control characters: Dex substitutes $LDAP_BIND_PW into its
# connector config as raw JSON, without escaping.
#
# Writes (idempotent): default/ldap-admin (LDAP_ADMIN_PASSWORD, LDAP_CONFIG_ADMIN_PASSWORD) and
# auth/ldap-admin (LDAP_ADMIN_PASSWORD). They carry no app.kubernetes.io/instance label, so Argo CD
# does not track them. Once cgu-02-auth has synced the revision without the old Secrets openldap /
# openldap-ltb-passwd (Argo CD lists them as requiresPruning), it removes their tracking label so the
# app does not stay OutOfSync (prune is off); they are left in place and can be deleted by hand later.
# Before that revision reaches Argo CD the label is kept, so run this script again after the push.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
FILE="$HERE/.sim-ldap-admin-password"

server="$(kubectl config view --minify -o jsonpath='{.clusters[0].cluster.server}')"
case "$server" in
  *192.168.123.*) ;;
  *) echo "refusing: $server is not the simulation cluster (192.168.123.0/24)" >&2; exit 1 ;;
esac

# LDAP_ADMIN_PASSWORD of an existing Secret (ldap-admin first, then the chart's old openldap); empty if none.
# The extra "x" keeps trailing newlines of the value intact through $(...).
live_pw() {
  local src b64
  for src in ldap-admin openldap; do
    b64="$(kubectl -n default get secret "$src" -o jsonpath='{.data.LDAP_ADMIN_PASSWORD}' 2>/dev/null || true)"
    if [ -n "$b64" ]; then
      LIVE_SRC="$src"
      LIVE_PW="$(printf '%s' "$b64" | base64 -d; printf x)"; LIVE_PW="${LIVE_PW%x}"
      return 0
    fi
  done
  LIVE_SRC=""; LIVE_PW=""
}

umask 077
live_pw
if [ ! -s "$FILE" ]; then
  if [ -z "$LIVE_PW" ]; then
    rm -f "$FILE"
    echo "no LDAP admin password: write the simulation's current LDAP admin password to $FILE and run again" >&2
    echo "(argocd/README.md section 9: restore the file from your private backup)" >&2
    exit 1
  fi
  printf '%s' "$LIVE_PW" > "$FILE"
  echo "created $FILE from Secret default/$LIVE_SRC"
fi
chmod 600 "$FILE"

pw="$(cat "$FILE")"   # drops trailing newlines
pw="${pw%$'\r'}"
if [ -z "$pw" ]; then
  echo "$FILE is empty" >&2; exit 1
fi
if [[ "$pw" == *[\"\\]* || "$pw" =~ [[:cntrl:]] ]]; then
  echo "$FILE: the password contains '\"', '\\' or a control character; Dex cannot use it (raw JSON substitution)" >&2
  exit 1
fi
if [ -n "$LIVE_SRC" ] && [ "$pw" != "$LIVE_PW" ] && [ "${LDAP_ADMIN_PASSWORD_ROTATE:-}" != 1 ]; then
  echo "$FILE differs from Secret default/$LIVE_SRC (the password LDAP is running with); not changed." >&2
  echo "Fix the file, or set LDAP_ADMIN_PASSWORD_ROTATE=1 after changing the password in LDAP itself." >&2
  exit 1
fi

d="$(mktemp -d)"
trap 'rm -rf "$d"' EXIT
printf '%s' "$pw" > "$d/LDAP_ADMIN_PASSWORD"
printf '%s' "$pw" > "$d/LDAP_CONFIG_ADMIN_PASSWORD"

kubectl create ns auth --dry-run=client -o yaml | kubectl apply -f - >/dev/null
kubectl -n default create secret generic ldap-admin --from-file="$d" --dry-run=client -o yaml | kubectl apply -f -
kubectl -n auth create secret generic ldap-admin --from-file=LDAP_ADMIN_PASSWORD="$d/LDAP_ADMIN_PASSWORD" \
  --dry-run=client -o yaml | kubectl apply -f -

# Old git-managed Secrets: stop Argo CD tracking (non-destructive), but only once the revision Argo CD
# deploys no longer contains them; otherwise Argo CD would see them as Missing and stay OutOfSync.
app_json="$(kubectl -n argocd get application cgu-02-auth -o json 2>/dev/null || true)"
for s in openldap openldap-ltb-passwd; do
  kubectl -n default get secret "$s" >/dev/null 2>&1 || continue
  [ -n "$(kubectl -n default get secret "$s" -o jsonpath='{.metadata.labels.app\.kubernetes\.io/instance}')" ] || continue
  prune="$(printf '%s' "$app_json" | jq -r --arg n "$s" \
    '[.status.resources[]? | select(.kind=="Secret" and .namespace=="default" and .name==$n) | .requiresPruning] | first // false' 2>/dev/null || echo false)"
  if [ "$prune" = true ]; then
    kubectl -n default label secret "$s" app.kubernetes.io/instance- >/dev/null || true
    echo "secret/$s: Argo CD tracking label removed (no longer in git; delete by hand when unused)"
  else
    echo "secret/$s: still in the revision cgu-02-auth deploys; tracking label kept (run this script again after that revision drops it)"
  fi
done
