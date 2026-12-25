#!/bin/bash
# Test data for the simulation cluster: LDAP login `user` (mail user@example.com, so it owns Profile
# kubeflow-user-example-com) and ou=Groups, which Dex's groupSearch needs.
# Run from the host after the layers are Healthy (install.sh does this):  bash argocd/sim-seed.sh
# The password is kept in argocd/.sim-user-password (mode 600, git-ignored); it is made on first run.
# Safe to re-run: existing entries are kept, and the stored password is set again if it no longer works.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PWFILE="$HERE/.sim-user-password"
NS=default
CTR=openldap-stack-ha
BASE=dc=example,dc=org
USER_DN="cn=user,ou=users,$BASE"

server="$(kubectl config view --minify -o jsonpath='{.clusters[0].cluster.server}')"
case "$server" in
  *192.168.123.*) ;;
  *) echo "refusing: $server is not the simulation cluster (192.168.123.0/24)" >&2; exit 1 ;;
esac

if [ ! -s "$PWFILE" ]; then
  (umask 077; openssl rand -base64 12 | tr -d '/+=\n' | cut -c1-12 >"$PWFILE")
  echo "new password written to $PWFILE"
fi
chmod 600 "$PWFILE"
PW="$(tr -d '\n' <"$PWFILE")"

kubectl -n "$NS" rollout status statefulset/openldap --timeout=600s >/dev/null
ex() { kubectl -n "$NS" exec -i "$1" -c "$CTR" -- "${@:2}"; }
# admin password from the pod itself, not from git
ADMIN_PW="$(ex openldap-0 printenv LDAP_ADMIN_PASSWORD)"
ADMIN_DN="cn=$(ex openldap-0 sh -c 'echo "${LDAP_ADMIN_USERNAME:-admin}"'),$BASE"
ldap() { ex openldap-0 "$@" -x -H ldap://localhost:1389 -D "$ADMIN_DN" -w "$ADMIN_PW"; }
exists() { ldap ldapsearch -b "$1" -s base -LLL dn >/dev/null 2>&1; }

if exists "ou=Groups,$BASE"; then echo "ou=Groups: kept"; else
  printf 'dn: ou=Groups,%s\nobjectClass: organizationalUnit\nou: Groups\n' "$BASE" | ldap ldapadd >/dev/null
  echo "ou=Groups: created"
fi

HASH="$(ex openldap-0 slappasswd -s "$PW")"
if exists "$USER_DN"; then
  if ex openldap-0 ldapwhoami -x -H ldap://localhost:1389 -D "$USER_DN" -w "$PW" >/dev/null 2>&1; then
    echo "user: kept"
  else
    printf 'dn: %s\nchangetype: modify\nreplace: userPassword\nuserPassword: %s\n' "$USER_DN" "$HASH" | ldap ldapmodify >/dev/null
    echo "user: password reset to the one in $PWFILE"
  fi
else
  printf 'dn: %s\nobjectClass: inetOrgPerson\ncn: user\nsn: SimUser\nmail: user@example.com\nuserPassword: %s\n' \
    "$USER_DN" "$HASH" | ldap ldapadd >/dev/null
  echo "user: created"
fi

# every replica must accept the login (multi-master replication)
replicas="$(kubectl -n "$NS" get statefulset openldap -o jsonpath='{.spec.replicas}')"
for i in $(seq 0 $((replicas - 1))); do
  for try in $(seq 1 30); do
    ex "openldap-$i" ldapwhoami -x -H ldap://localhost:1389 -D "$USER_DN" -w "$PW" >/dev/null 2>&1 && break
    [ "$try" = 30 ] && { echo "openldap-$i does not accept the login" >&2; exit 1; }
    sleep 2
  done
  echo "openldap-$i: login ok"
done
echo "Kubeflow login: user / (password in $PWFILE)"
