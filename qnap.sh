#!/bin/bash

if [ ! -e env.ini ]; then
	echo "env.ini not found in $PWD; nothing was changed. Run this in the cgu-manifests directory."
	echo "New cluster: cp env.ini.example env.ini && chmod 600 env.ini, then fill in the values of this cluster."
	echo "Existing cluster: put back its own env.ini (docs/multi-cluster-install.md)."
	exit 1
fi
if [ -d env.ini ] || [ ! -r env.ini ]; then
	echo "$PWD/env.ini is a directory or not readable by $(id -un); nothing was changed."
	exit 1
fi
# A Windows editor ends lines with CR LF, and the CR would become part of every IP and password.
if grep -q $'\r$' env.ini; then
	echo "env.ini has Windows (CRLF) line endings; nothing was changed. Fix: sed -i --follow-symlinks 's/\r\$//' env.ini"
	exit 1
fi
# With "./": a bare "source env.ini" looks in PATH before the current directory.
source ./env.ini || { echo "env.ini cannot be read as shell settings (see the error above); nothing was changed."; exit 1; }

if [ -z "${QNAP_IP}" ] || [ -z "${QNAP_MOUNT}" ]; then
	echo "QNAP_IP or QNAP_MOUNT is not defined in env.ini"
	exit 1
fi
# Otherwise qnap-config would be overwritten with an empty login.
if [ -z "${QNAP_USERNAME}" ] || [ -z "${QNAP_PASSWORD}" ]; then
	echo "QNAP_USERNAME or QNAP_PASSWORD is not defined in env.ini"
	exit 1
fi

QNAP_IP_64=`echo -n ${QNAP_IP} | base64`
QNAP_USERNAME_64=`echo -n ${QNAP_USERNAME} | base64`
QNAP_PASSWORD_64=`echo -n ${QNAP_PASSWORD} | base64`

kubectl patch cm qnap-config -n kubeflow -p "{\"data\":{\"ip\":\"${QNAP_IP_64}\",\"username\":\"${QNAP_USERNAME_64}\",\"password\":\"${QNAP_PASSWORD_64}\"}}"

python3 addqnap.py

