# cgu-manifests

CGU 的 Kubeflow 部署設定。以 [Kubeflow Manifests](https://github.com/kubeflow/manifests) 1.8（Istio 1.17）為基礎，
加上 CGU 自己開發的元件（`cgu/`），例如 GroupShare、NamespaceShare、QNAP 儲存與節點監控。

📖 **所有文件的索引：[docs/README.md](docs/README.md)**

## 目錄

| 目錄 | 內容 |
|---|---|
| `example/kustomization.yaml` | 部署入口，列出要部署的所有元件 |
| `apps/`、`common/`、`contrib/` | Kubeflow 上游元件（部分有 CGU 修改） |
| `cgu/` | CGU 自己開發的元件 |
| `argocd/` | Argo CD 12 層部署設定（模擬環境）與 CI/CD 說明 |
| `docs/` | 文件索引與 Kubeflow 上游文件 |
| `.github/workflows/` | GitHub Actions：`ci.yml`、`images.yml`、`cgu-deploy.yml`，其餘為 Kubeflow 上游的測試 |

完整的目錄說明見 [argocd/README.md 的目錄總覽](argocd/README.md#專案目錄總覽)。

## 部署

📖 **不同叢集怎麼安裝、設定檔放在哪裡、怎麼新增一座叢集：[docs/multi-cluster-install.md](docs/multi-cluster-install.md)**

| 環境 | 方式 |
|---|---|
| 正式叢集（.25 / .4 / .6） | 在 master 上準備 `env.ini`（範本：`env.ini.example`）後執行 `./apply.sh`。⚠ 有變動的元件會重啟；`istio-ingressgateway` 的 Service 只有在類型不是 ClusterIP 時才會刪除重建，那時全體使用者會短暫斷線。第一次部署這個版本前，先看 [docs/README.md 的切換順序](docs/README.md#待處理事項) |
| 模擬環境 | Argo CD 自動同步 `argocd-10-layers` 分支，見 [argocd/README.md](argocd/README.md) |

- 正式叢集的 `env.ini` **不進 git**，值放在 GitHub Environments `cgu-25`、`cgu-4`、`cgu-6`
  （Settings → Environments）。建立方式、Secrets / Variables 清單和 runner 設定見
  [argocd/README.md 第 11.1 節](argocd/README.md#111-github-environments正式叢集的-envinicgu-deployyml-用)。
- 每次 push 都會由 GitHub Actions 檢查 manifests，詳見 [argocd/README.md 第 11 節](argocd/README.md#11-cicdgithub-actions--argo-cd)。

## Kubeflow 原本的說明

上游的 README 保留在 [README_orig.md](README_orig.md)，元件版本與安裝方式以它為準。
