#!/usr/bin/env bash
# 部署 GPU 監控器。預設只比對差異，加 --apply 才會套用。
#   GPU_MONITOR_EXTERNAL_IP=<對外 IP> ./deploy.sh [--apply]
set -euo pipefail
cd "$(dirname "$0")"

: "${GPU_MONITOR_EXTERNAL_IP:?請設定 GPU_MONITOR_EXTERNAL_IP（監控頁的對外 IP，不要寫進 Git）}"
[[ $GPU_MONITOR_EXTERNAL_IP =~ ^[0-9]+(\.[0-9]+){3}$ ]] || { echo "IP 格式不正確" >&2; exit 2; }
case "${1:-}" in ''|--apply) ;; *) echo "用法: $0 [--apply]" >&2; exit 2;; esac

echo "目標叢集 context: $(kubectl config current-context)" >&2
out=$(mktemp); trap 'rm -f "$out"' EXIT
kubectl kustomize . | sed "s/__GPU_MONITOR_EXTERNAL_IP__/$GPU_MONITOR_EXTERNAL_IP/" > "$out"

rc=0; kubectl diff -f "$out" || rc=$?
[ "$rc" -le 1 ] || { echo "比對失敗" >&2; exit "$rc"; }
if [ "$rc" -eq 0 ]; then echo "與叢集一致，沒有差異"; fi
[ "${1:-}" = --apply ] || exit 0

if [ "$rc" -eq 1 ]; then kubectl apply -f "$out"; fi
# ConfigMap 以 subPath 掛載，內容更新後要重啟 pod 才會生效。
# 沒有差異時也重啟：上次可能已套用、但重啟失敗，pod 仍在用舊設定。
kubectl -n monitoring rollout restart deploy/gpu-monitor-backend deploy/gpu-monitor-frontend
kubectl -n monitoring rollout status deploy/gpu-monitor-backend --timeout=180s
kubectl -n monitoring rollout status deploy/gpu-monitor-frontend --timeout=180s
