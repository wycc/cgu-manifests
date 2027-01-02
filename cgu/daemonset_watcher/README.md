# daemonset_watcher（pullimage）

pullimage 的用途是**預先把 Notebook 映像檔拉到每個節點**，讓使用者開 Notebook 時不用等好幾 GB 的映像下載。
這個目錄只有部署用的 YAML，程式本身是閉源映像 `cguaicadmin/pullimage`，原始碼不在這個 repo。
以下對行為的描述只根據 YAML（RBAC 權限、名稱）推測，標明「推測」的部分請以實際映像為準。

## 目錄內容

| 檔案 | 內容 |
|---|---|
| `kustomization.yaml` | 依序套用下面三個檔案（開頭的 TODO 註解是從 Kubeflow 範本複製來的，與本元件無關） |
| `pullimage.yaml` | `Namespace/pullimage` |
| `deployment.yaml` | `Deployment/pullimage`，1 個 replica，映像 `cguaicadmin/pullimage:V1.0.0`，`imagePullPolicy: Always`，使用 `pullimage-sa` |
| `rbac.yaml` | `ServiceAccount/pullimage-sa`、`ClusterRole/pullimage-role`、`ClusterRoleBinding/pullimage-binding` |

Deployment 沒有設定 args、env、ConfigMap、Secret、資源限制或健康檢查。

## 權限（ClusterRole `pullimage-role`）

| API group | 資源 | 動作 |
|---|---|---|
| `""` | `configmaps`、`nodes` | get / list / watch |
| `apps` | `deployments`、`daemonsets` | get / list / watch / **create / delete** |
| `batch` | `jobs` | get / list / watch / **create / delete** |

推測：程式讀取節點清單與某個 ConfigMap（映像清單），再建立 DaemonSet 或 Job 在各節點拉映像，用完刪除。
YAML 沒有指定它讀哪個 ConfigMap、在哪個 namespace 建立 DaemonSet。

## 部署方式

| 環境 | 方式 |
|---|---|
| 正式環境 | `apply.sh` → `kustomize build ./example`（`example/kustomization.yaml` 列有 `../cgu/daemonset_watcher`） |
| 正式環境 .6 | `env.ini.6` 設 `APPLY_SKIP_NAMESPACES=pullimage`，`preserve_live_state.py` 會跳過 `pullimage` namespace 與其中的資源 |
| 模擬環境 | Argo CD 第 7 層 `cgu`（`argocd/gen.py` LAYERS，產生 `argocd/out/07-cgu.yaml`） |

模擬環境在 `argocd/sim-patches.yaml` 把 `Deployment/pullimage` 的 `replicas` 改成 **0**，原因是它會把 12 個 Notebook 映像（很多是好幾 GB）拉到每個節點。
要在模擬環境試用，改掉那個 patch、執行 `python3 argocd/gen.py` 後 commit `argocd/`。

映像不在 `.github/workflows/images.yml` 的建置清單中，CI 不會重建它；`argocd/sim-images.yaml` 也沒有覆寫。

## 確認狀態（唯讀）

```bash
kubectl get ns pullimage
kubectl -n pullimage get deploy,pod
kubectl -n pullimage logs deploy/pullimage --tail=50      # replicas 為 0 時沒有 Pod
kubectl get clusterrole pullimage-role -o yaml
kubectl get clusterrolebinding pullimage-binding
# 推測它建立的 DaemonSet / Job（名稱未知，用 pullimage 關鍵字找）
kubectl get daemonset,job -A | grep -i pull
```

模擬環境正常的樣子：`deployment.apps/pullimage   0/0`。

## 注意事項

- **節點磁碟與網路**：啟用後每個節點都會拉全部 Notebook 映像，請先確認節點磁碟空間，並避開上課或尖峰時段。
- **刻意停用（份數縮成 0）的叢集要設 `APPLY_SKIP_NAMESPACES=pullimage`**：沒設的話，`apply.sh` 會在套用前停止並說明做法，不會把它重新啟動。
  設定漏寫、拼錯，或讀不到 Deployment（連線、權限錯誤）時也會停止。
- **目前不要啟動 pullimage**：repo 和已停用的叢集都還是有問題的舊版 `V1.0.0`，會反覆刪除並重建 Job。直接 `scale --replicas=1` 就會啟動它，
  而且跳過期間叢集上的 Deployment 不會跟著 repo 更新。等 `deployment.yaml` 換成 `V1.0.1` 以後的版本，
  再從 `APPLY_SKIP_NAMESPACES` 拿掉 pullimage，執行 `APPLY_START_PULLIMAGE=1 bash apply.sh`。在那之前這個指令會停止，不做任何變更。
- **整個移除的叢集一定要設 `APPLY_SKIP_NAMESPACES=pullimage`**：查不到 Deployment，和全新叢集看起來一樣，`apply.sh` 不會停，會重新安裝。
  模擬叢集也一樣：只有用 Argo CD 安裝時份數才是 0（`argocd/sim-patches.yaml`）；直接用 `apply.sh` 安裝時，第一次就要設，否則會啟動。
- **`APPLY_SKIP_NAMESPACES` 只擋得住 namespace 內的資源**（依 `preserve_live_state.py` 的判斷式）：
  `ClusterRole/pullimage-role` 與 `ClusterRoleBinding/pullimage-binding` 沒有 namespace，在 .6 仍然會被套用，只是沒有 Pod 使用。
- **叢集層級的建立／刪除權限**：`pullimage-sa` 可以在任何 namespace 建立與刪除 Deployment、DaemonSet、Job，範圍比實際需要大。
- **`imagePullPolicy: Always` 加固定 tag `V1.0.0`**：若有人重推同一個 tag，Pod 重啟後會拿到不同內容。
- 沒有資源限制，也沒有 liveness／readiness probe，程式卡住時 Kubernetes 不會自動重啟。
