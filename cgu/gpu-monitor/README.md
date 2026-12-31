# gpu-monitor

Kubernetes GPU 監控頁（namespace `monitoring`）：前端是 nginx，後端是 FastAPI，GPU 使用率來自 Prometheus 的 DCGM 指標。
與 `cgu/monitor`（`node-resource-monitor`）是不同的元件。

這些檔案由 2026-12-24 正式叢集上實際運作的設定匯出。映像檔的原始碼不在這個 repo。

| 檔案 | 內容 |
|---|---|
| `rbac.yaml`、`ingress.yaml` | ServiceAccount 與 ClusterRole、Ingress |
| `backend.yaml`、`frontend.yaml` | Deployment、Service、ConfigMap |
| `backend-source/*.py` | 覆蓋後端映像檔內的同名檔案（ConfigMap `gpu-monitor-backend-source-overrides`） |
| `deploy.sh` | 比對或套用 |

## 部署

```bash
export GPU_MONITOR_EXTERNAL_IP=<對外 IP>
./deploy.sh           # 只比對差異，不改叢集
./deploy.sh --apply   # 套用並重啟（沒有差異也會重啟，失敗時可直接重跑）
```

- **請用 `deploy.sh`，不要直接 `kubectl apply -k`。** 這個 repo 是公開的，所以對外 IP 只放佔位符 `__GPU_MONITOR_EXTERNAL_IP__`；直接套用時，前端 Service 會因為 IP 不合法被拒絕，其他物件仍會被套用。
- 沒有列入 `example/kustomization.yaml`，`apply.sh` 不會部署它，要自己執行 `deploy.sh`。設定（節點名稱、資源量）來自單一叢集，裝到其他叢集前請先檢查。
- namespace `monitoring` 要事先存在（`kubectl create namespace monitoring`）。這裡刻意不管理它：該 namespace 可能還有其他監控元件，由這組檔案管理的話，移除監控器時會連同 namespace 內的所有東西一起刪掉。

## 不要隨意改掉的設定

- **查詢 pod 時略過 `pullimage`**（`backend-source/k8s_client.py`）：該 namespace 曾堆積數萬個 pod，一次查詢約 100 MB，後端因此一直重啟，頁面顯示 502。
- **同一時間只抓一份資料、`CACHE_TTL=30`**（`backend-source/gpu_service.py`、`backend.yaml`）：否則快取過期時，每個請求各抓一次，多人同時使用會超過記憶體上限。
  - `CACHE_TTL` 只管使用者的請求。後端另有背景刷新（`ENABLE_BACKGROUND_REFRESH`，預設開；`BACKGROUND_REFRESH_INTERVAL`，預設 8 秒），會略過快取重新抓取；是否啟動由映像檔內的 `main.py` 決定。要減輕 API server 的負擔應調整這個間隔，不是調高 `CACHE_TTL`。
- **K8s API 逾時**（`K8S_CONNECT_TIMEOUT` 3 秒、`K8S_READ_TIMEOUT` 15 秒，`backend-source/config.py`）：抓取期間其他請求都在等，沒有逾時的話一次卡住會拖住所有人。
- **後端 liveness 放寬**（timeout 10 秒、失敗 6 次）。
- **前端不排到 `r740-2`**（`frontend.yaml`）：該節點 MTU 是 9000，其他節點是 1500，較大的回應會被丟掉，頁面時好時壞。節點 MTU 統一後可以移除。

## 已知事項

- Prometheus 失效時，使用率、溫度等欄位會沿用最後的資料，最久一小時（`GPU_METRICS_AVERAGE_WINDOW_SECONDS`），之後變成空白。
- 畫面上的 GPU 編號只是依 pod 順序排的，不是 `nvidia-smi` 的編號。
- 後端使用 `:latest` 加 `imagePullPolicy: IfNotPresent`，不同節點可能跑到不同版本，建議改成固定 tag。
- `gpu-monitor-reader` 有 `pods/exec` 權限。現行的 `backend-source` 改由 Prometheus 取得資料，可能已不需要，移除前請先確認映像檔內其他程式沒有使用。
- ConfigMap `gpu-monitor-backend-config` 沒有被後端 Deployment 引用，實際設定以 `backend.yaml` 的 `env` 為準。
