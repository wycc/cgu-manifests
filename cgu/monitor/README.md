# cgu/monitor：節點資源監控與計費（v71）

這個目錄部署 `node-resource-monitor-v71`：讀取 Node、Pod、Namespace 和 Kubeflow Profile，依每個使用者 namespace **申請**的
CPU / GPU（requests，不是實際用量）計算用量與費用，提供給 Prometheus 和 AI_Centre_Admin 前端使用。

舊版 v53（`markjiang10/cgu-monitor:v53`、`prom.py`）已於 2026-11-20 停用，檔案也已從 repo 移除。
`kubectl apply` 不會刪掉叢集上的舊物件，還在跑 v53 的叢集請照 [v71/README.md](v71/README.md) 的「移除 v53」處理。

## 看哪份文件

| 想知道 | 文件 |
|---|---|
| 檔案說明、部署、改費率、累積費用、移除 v53 | [v71/README.md](v71/README.md) |
| 指標清單與設計 | [v71/README_v2.md](v71/README_v2.md) |
| 與 v53 的數值比對 | [v71/validation_v71.md](v71/validation_v71.md) |

## 部署方式

| 環境 | 方式 |
|---|---|
| 正式 | `apply.sh` 執行 `kustomize build ./example`，其中包含 `../cgu/monitor`，再經過 `preserve_live_state.py`。只更新 monitor 時照 [v71/README.md](v71/README.md) 做，不必跑整個 `apply.sh` |
| 模擬 | Argo CD 第 7 層 `cgu-07-cgu`（`argocd/gen.py`） |

模擬環境的差別：

- `argocd/sim-patches.yaml` 會刪掉 ServiceMonitor `node-resource-monitor-v71` 和 PrometheusRule `cgu-monitor-v2-rules`，因為模擬叢集沒有
  Prometheus Operator 的 CRD。exporter 照常執行，但沒有 Prometheus 抓取，累積費用也沒有歷史可以接續。
- 費率 ConfigMap `node-resource-monitor-config`、`node-resource-monitor-config-v71` 的 `data` 設為忽略差異，
  網頁上改過的費率不會被 Argo CD 蓋掉。

程式 `prom_v2.py` 由 ConfigMap 掛載，映像檔 `docker.io/cguaicadmin/cgu-monitor-v71` 只裝套件，由人工建置，
不在 `.github/workflows/images.yml` 的建置清單裡。

## 檢查是否正常（唯讀）

```bash
kubectl -n cgu get deploy,pod -l app=node-resource-monitor-v71
# 透過 API server proxy 直接看指標，不必開 NodePort（30071）
kubectl get --raw "/api/v1/namespaces/cgu/services/prom-app-v71:metrics/proxy/metrics" | grep -E '^(node_|cgu_)' | head
# 有 Prometheus Operator 的叢集才有
kubectl -n cgu get servicemonitor node-resource-monitor-v71
kubectl -n cgu get prometheusrule cgu-monitor-v2-rules
```
