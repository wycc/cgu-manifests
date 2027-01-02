# notebook-external-access-controller

這個 controller 管理 Kubeflow Notebook 的**對外存取**：監看 `Notebook` 與其 StatefulSet，並替 Notebook 建立／更新 Service；
同時以 validating webhook 檢查 Notebook 的建立與修改，只有 `--admin-users` 列出的帳號可以略過限制（推測）。
程式是閉源映像 `cguaicadmin/notebook-external-access-controller:V1.1.1`，原始碼不在這個 repo，以下行為只根據 YAML 與 Pod log 描述。
具體要開放哪種對外方式（例如 NodePort）、webhook 擋什麼條件，YAML 看不出來。

## 目錄內容

| 路徑 | 內容 |
|---|---|
| `kustomization.yaml` | 只引用 `default/`（開頭 TODO 是 Kubeflow 範本留下的） |
| `default/` | 統一設 `namespace: cgu`、`namePrefix: notebook-external-access-`，組合下面四個目錄 |
| `manager/` | `Deployment/controller-manager`（加前綴後為 `notebook-external-access-controller-manager`），映像 tag 在 `manager/kustomization.yaml` 的 `images` |
| `rbac/` | ClusterRole 與 ClusterRoleBinding（綁到 `cgu` 的 `default` ServiceAccount） |
| `webhook/` | `ValidatingWebhookConfiguration` 與 `Service`（443 → 9443） |
| `certmanager/` | webhook 的 TLS 憑證 `Certificate` |
| `check-runtime.sh` | 唯讀檢查腳本 |
| `cleanup-runtime.sh` | **刪除**腳本（見下方警告） |

## 實際產生的資源（namespace `cgu`）

| 種類 | 名稱 |
|---|---|
| Deployment | `notebook-external-access-controller-manager`（label `control-plane=notebook-external-access-controller`） |
| Service | `notebook-external-access-notebook-webhook-service` |
| ClusterRole / Binding | `notebook-external-access-notebook-external-access-controller-manager-role` / `-rolebinding` |
| Certificate | `notebook-external-access-notebook-serving-cert` → Secret `webhook-server-cert`，由 ClusterIssuer `kubeflow-self-signing-issuer` 簽發 |
| ValidatingWebhookConfiguration | `notebook-external-access-notebook-validating-webhook-configuration`（cert-manager 以 `inject-ca-from` 注入 CA） |

## 設定

全部寫在 `manager/manager.yaml` 的 args，沒有 env、ConfigMap 或額外 Secret：

| 參數 | 值 |
|---|---|
| `--metrics-bind-address` | `127.0.0.1:8080`（只在 Pod 內可讀） |
| `--health-probe-bind-address` | `:8081`（`/healthz`、`/readyz`） |
| `--leader-elect` | 開啟，lease 在 `cgu` namespace |
| `--admin-users` | `kubernetes-admin`、`system:serviceaccount:ldap:backend-service-account`、`system:serviceaccount:kubeflow:jupyter-web-app-service-account` |

Webhook 規則：`kubeflow.org/v1beta1` `notebooks` 的 CREATE、UPDATE，路徑 `/validate-kubeflow-org-v1beta1-notebook`，`failurePolicy: Fail`。

RBAC：`notebooks` get/list/watch/update/patch（含 status、finalizers）；`services`、`configmaps` 完整讀寫刪；
`statefulsets` 讀取與 update/patch；`leases` 完整讀寫；`events` create/patch。

## 部署方式

| 環境 | 方式 |
|---|---|
| 正式環境 | `apply.sh` → `kustomize build ./example`（`example/kustomization.yaml` 列有 `../cgu/notebook-external-access-controller`） |
| 模擬環境 | Argo CD 第 7 層 `cgu`（`argocd/gen.py` LAYERS → `argocd/out/07-cgu.yaml`），沒有額外 sim patch |

需要 cert-manager 與 `kubeflow-self-signing-issuer`（第 0 層）先就緒。映像不在 `images.yml` 的 CI 建置清單內，升版要手動改 `manager/kustomization.yaml` 與 `manager.yaml` 兩處 tag。

## 確認狀態

```bash
bash cgu/notebook-external-access-controller/check-runtime.sh
```

`check-runtime.sh` 只做 `kubectl get/describe/logs`：檢查 Deployment 至少 1 個 ready、Pod、Service、ClusterRole/Binding、webhook、Certificate 是否存在，
不 ready 時印出 Pod describe 與 log；全部存在回傳 0，否則列出缺少項目並回傳 1。可用 `NAMESPACE`、`SELECTOR`、`CM_PREFIX` 環境變數覆寫。

手動檢查：

```bash
kubectl -n cgu get deploy,pod,svc -l control-plane=notebook-external-access-controller
kubectl -n cgu get certificate notebook-external-access-notebook-serving-cert   # READY 應為 True
kubectl get validatingwebhookconfiguration notebook-external-access-notebook-validating-webhook-configuration
kubectl -n cgu logs deploy/notebook-external-access-controller-manager --tail=50
```

正常的 log 會看到 `Serving webhook server {"port": 9443}`、取得 leader lease，並啟動 `external-access`、`notebook`、`statefulset` 三個 controller。

## ⚠ cleanup-runtime.sh 是破壞性操作

它會 `kubectl delete -k` 整個元件（含 webhook 與憑證），強制刪除（`--grace-period=0 --force`）符合 selector 的 Pod，再刪除帶 label 或以 `notebook-external-access-` 開頭的 ConfigMap。
設 `DELETE_NAMESPACE=true` 會**刪掉整個 `cgu` namespace**，同時帶走同 namespace 的 `cgu/monitor` 等其他元件。模擬環境中 Argo CD 會再把資源同步回來。

## 注意事項

- **`failurePolicy: Fail`**：controller Pod 掛掉、憑證失效或 Service 不通時，全叢集的 Notebook 都無法建立或修改（包含從 Jupyter 網頁停止／啟動）。
- **使用 `default` ServiceAccount**：ClusterRole 綁在 `cgu` namespace 的 `default` SA，之後任何放進 `cgu` 而沒指定 SA 的 Pod 都會拿到這些權限（含全叢集 Service、ConfigMap 刪除權）。
- `--admin-users` 寫死在 args，新增管理者要改 YAML 重新部署。
- Leader election 的 ConfigMap 名稱是 `92123456.notebook-external-access-controller.kubeflow.org`（從模擬叢集觀察到），不以 `notebook-external-access-` 開頭，`check-runtime.sh` 的 ConfigMap 計數不會算到，`cleanup-runtime.sh` 也不會刪到。
- Webhook Service 名稱在 `webhook/manifests.yaml` 直接寫了加前綴後的全名；若改 `default/` 的 `namePrefix`，要一起改這裡、`certificate.yaml` 的 dnsNames 與 `inject-ca-from` 註解。
