# cgu/qnap-controller：把 QNAP 帳密發到每個使用者 namespace

`qnap-controller` 讀取 `kubeflow/qnap-config` 裡的 QNAP 位址與帳密，為每個 Kubeflow Profile namespace 建立
Secret `qnap`（另外也會建立 LimitRange `default-cpu-mem-limits`）。Notebook 的 clone sidecar
（`apps/jupyter/jupyter-web-app/upstream/base/configs/notebook_template_clone.yaml` 裡的 `cguaicadmin/qnapcopy`）
用這個 Secret 的 `IP`／`USERNAME`／`PASSWORD` 登入 QNAP。它取代了以前每新增一個使用者就要手動跑一次
`addqnap.py` 的做法。

> **這是閉源映像檔。** repo 裡只有部署 YAML，沒有原始碼，也沒有 Dockerfile。以下行為是從 YAML（args、env、RBAC）、
> `addqnap.py` 和模擬叢集上的觀察推得的，標「推測」的部分沒有原始碼無法確認。

## 目錄內容

| 檔案 | 內容 |
|---|---|
| `deployment.yaml` | ConfigMap `qnap-config`（值為空）、Deployment `qnap-controller`、ServiceAccount `qnap-controller-sa`、Role／RoleBinding（`kubeflow` namespace）、ClusterRole／ClusterRoleBinding |
| `kustomization.yaml` | 只引用 `deployment.yaml` |

## 部署方式

| 環境 | 方式 | `qnap-config` 的值從哪來 |
|---|---|---|
| 正式（`cgu-25` / `cgu-4` / `cgu-6`） | `apply.sh` 執行 `kustomize build ./example`（`example/kustomization.yaml` 的 `# cgu` 區塊） | `apply.sh` 最後把 env.ini 的 `QNAP_IP`、`QNAP_USERNAME`、`QNAP_PASSWORD` 做 base64 後 `kubectl patch cm qnap-config`，再跑 `addqnap.py`。單獨更新帳密可執行 `qnap.sh`（做同樣兩件事） |
| 模擬 | Argo CD 第 7 層 `cgu-07-cgu`（`argocd/gen.py`） | `argocd/sim-patches.yaml` 換成模擬 NFS 位址與假帳密 |

`gen.py` 對 `qnap-config` 的 `/data` 設了 `ignoreDifferences`，所以 Argo CD 不會把叢集上 `apply.sh` 寫入的值
蓋回 git 裡的空值。env.ini 本身不在 git 裡，正式值放在 GitHub Environments（見 `argocd/README.md`）。

## 映像檔

`cguaicadmin/qnap-controller:v1.5`（Docker Hub），`imagePullPolicy: IfNotPresent`，執行 `/qnap-controller`。
不在 `.github/workflows/images.yml` 的建置清單裡，`argocd/sim-images.yaml` 也沒有覆寫，正式與模擬用同一個映像檔。
要改行為只能取得原始碼後重建，這個 repo 做不到。

## 設定

| 來源 | 鍵 | 進到容器的環境變數 |
|---|---|---|
| ConfigMap `kubeflow/qnap-config` | `ip` | `IP` |
| 同上 | `username` | `USERNAME` |
| 同上 | `password` | `PASSWORD` |

- 三個值都必須是 **base64 編碼**（ConfigMap 的 annotation 有寫）。git 裡刻意留空，真正的值不進 git。
- 推測：controller 把這三個字串原封不動放進 Secret 的 `data`（Secret 的 `data` 本來就是 base64），
  所以 ConfigMap 才要先編碼。`addqnap.py` 也是同樣的寫法。
- 環境變數只在 Pod 啟動時讀一次。改了 `qnap-config` 後要 `rollout restart` 才會生效（Role 雖然允許讀 ConfigMap，
  但有沒有 watch `qnap-config` 不得而知）。

## 權限（RBAC）

| 範圍 | 資源 | 動作 |
|---|---|---|
| Role（`kubeflow`） | `configmaps` | `get` `list` `watch` |
| ClusterRole | `profiles.kubeflow.org` | `get` `list` `watch` |
| ClusterRole | `secrets`、`limitranges` | `create` `get` `list` `watch` |

沒有 `update`／`patch`／`delete`，所以它**只會建立、不會更新或刪除** Secret 和 LimitRange。

## 從 YAML 與觀察得知的行為

- 列出所有 Profile，對每個 Profile 同名的 namespace 建立 Secret `qnap`（鍵 `ip`、`username`、`password`）。
- 同時建立 LimitRange `default-cpu-mem-limits`。模擬叢集上看到的內容與 `addqnap.py` 相同：
  容器預設 requests `250m` / `512Mi`、limits `500m` / `1Gi`。
- 啟動時如果 API server 還連不上，log 會出現 `Error listing profiles`，之後會再試（模擬叢集上有觀察到之後成功建立）。

無法從 repo 得知的事：輪詢間隔或是否用 watch、Profile 刪除時怎麼處理、Secret 已存在但內容不同時是否會記錄、
LimitRange 的數值能否設定、錯誤時的重試策略。

## 檢查是否正常（唯讀）

```bash
kubectl -n kubeflow get deploy qnap-controller
kubectl -n kubeflow logs deploy/qnap-controller --tail=20
# 每個 Profile namespace 都應該有 Secret qnap 和 LimitRange
kubectl get profile
kubectl get secret -A --field-selector metadata.name=qnap
kubectl get limitrange -A --field-selector metadata.name=default-cpu-mem-limits
# 只看 ConfigMap 有沒有值，不要把帳密印出來
kubectl -n kubeflow get cm qnap-config -o jsonpath='{range .data.*}{.}{"\n"}{end}' | awk '{print length($0)}'
```

## 已知問題與注意事項

- **只建立、不更新。** 更換 QNAP 密碼後，既有的 `qnap` Secret 不會變。要刪掉舊 Secret 讓 controller 重建，
  或重跑 `qnap.sh`（`addqnap.py` 用 `kubectl apply`，會覆寫）。
- **模擬環境**：`sim-patches.yaml` 的 patch 必須在第一次同步 `cgu-07` 之前就位，否則 Secret 會帶著錯的值被建立且不會更新
  （詳見 `argocd/README.md` 第 8 節）。模擬環境不要用正式的 env.ini 跑 `apply.sh`、`qnap.sh`、`addqnap.py`。
- **LimitRange 會影響使用者**：每個 Profile namespace 裡沒寫 requests／limits 的容器都會套上預設值。
  已存在的 LimitRange 也不會被更新。
- **帳密放在 ConfigMap**，不是 Secret；任何能讀 `kubeflow` namespace ConfigMap 的人都看得到（base64 不是加密）。
- 舊的 QNAP 密碼仍在 git 歷史裡，需要到 QNAP 更換，見 [docs/README.md 的待處理事項](../../docs/README.md#待處理事項)。
