# Argo CD：以 12 層 Application 部署 cgu-manifests（模擬環境）

這個目錄是用 Argo CD 部署本 repo 的設定。`example/kustomization.yaml` 依原本的分段註解拆成
**10 個 Application**（`cgu-00`–`cgu-08`、`cgu-11`），再加上 `apply.sh` 用 helm 安裝的 NVIDIA device plugin（`cgu-09`）和
Kyverno（`kyverno`），共 12 層；另外有一個模擬環境專用的 NFS 儲存。`apply.sh` 和 `example/` 照常可用，但這個分支也改了
repo 原有的檔案（例如 `apply.sh`、LDAP 和 Dex 的 overlay、`env.ini*` 移出 git），合併前請看完整 diff，不要只看 `argocd/`。

- 多座叢集的安裝流程和設定位置（包含用 `apply.sh` 的正式叢集）：[docs/multi-cluster-install.md](../docs/multi-cluster-install.md)
- Argo CD 版本：v2.12.13，是官方支援 K8s 1.26 的最後一版。**只用在模擬環境，不要拿來裝正式環境**：它受
  [GHSA-9v9p-x54c-58gc](https://github.com/argoproj/argo-cd/security/advisories/GHSA-9v9p-x54c-58gc)（Critical）影響，
  而且 2.x 沒有修正版。能改部署來源、或只有 Application `get` 權限的帳號，都可能在 repo-server 上執行指令。
  已修正的版本是 3.3.15、3.4.10、3.5.4、3.6.0-rc2 以後；換版前要先確認對 K8s 1.26 的相容性並重測
- 測試叢集：K8s 1.26.15，3 台 VM，詳見「測試環境」
- Application 讀取的部署來源：`https://github.com/alfred141/cgu-manifests.git`，分支 `argocd-10-layers`，
  設定在 `clusters/sim.yaml` 的 `repo` / `revision`
- **CI/CD**：push 到 `argocd-10-layers` 後由 GitHub Actions 檢查、建置映像檔，Argo CD 自動部署，見第 11 節
- **一個指令安裝**：`bash argocd/install.sh`，從空叢集約 7 分鐘全部 Healthy（加入 Kyverno 前的實測），最後自動建好測試登入帳號，見第 7 節；
  主機上的映像檔快取和 `sim-up.sh` 見第 10 節，還能再加速的地方見第 12 節

---

## 專案目錄總覽

整個 repo 是 Kubeflow 官方 manifests（以 1.8 / Istio 1.17 為基礎，版本對照見 `README_orig.md`）加上 CGU 自己開發的元件。
標示 ✅ 的表示有被 `example/kustomization.yaml` 部署，也就是會進到這些層。

```
cgu-manifests/
├── example/kustomization.yaml   ← 部署入口：列出要部署的所有元件（apply.sh 和這些層都以它為準）
│
├── common/                      ← Kubeflow 共用基礎元件（官方）
│   ├── cert-manager/            ✅ 憑證管理                         → cgu-00
│   ├── istio-1-17/              ✅ Istio 1.17（crds、cni、install、gateway）→ cgu-01、cgu-04
│   ├── oidc-client/             ✅ oidc-authservice 登入閘道          → cgu-02
│   ├── dex/                     ✅ Dex 登入，CGU 加了 overlays：      → cgu-02
│   │   └── overlays/ldap, ldap-backend, ldap-server, pod-killer     （CGU 的 LDAP 帳號系統）
│   ├── knative/                 ✅ Knative serving / eventing         → cgu-03
│   ├── kubeflow-namespace/      ✅                                    → cgu-04
│   ├── kubeflow-roles/          ✅                                    → cgu-04
│   ├── user-namespace/          ✅ 預設使用者 kubeflow-user-example-com → cgu-06
│   └── istio、istio-1-16、istio-cni-1-17                             （舊版或未使用）
│
├── apps/                        ← Kubeflow 應用（官方）
│   ├── katib、centraldashboard、admission-webhook、jupyter、profiles、
│   │   pvcviewer-controller、volumes-web-app、tensorboard、
│   │   training-operator        ✅                                    → cgu-05
│   └── pipeline、kfp-tekton、kubebench、competition                  （未部署；pipeline 在 example 裡被註解掉）
│
├── contrib/                     ← 社群元件（官方）
│   ├── kserve/                  ✅ KServe 與 models-web-app           → cgu-06
│   └── bentoml、metacontroller、networkpolicies、ray、seldon         （未部署）
│
├── cgu/                         ← CGU 自己開發的元件
│   ├── monitor/                 ✅ 節點資源監控與計費（v71 exporter）→ cgu-07
│   ├── qnap-controller/         ✅ 把 qnap-config 複製成各使用者 namespace 的 Secret → cgu-07
│   ├── daemonset_watcher/       ✅ pullimage：預先在各節點拉映像       → cgu-07
│   ├── notebook-external-access-controller/ ✅ Notebook 對外存取（含 webhook）→ cgu-07
│   ├── groupshare/              ✅ 群組共享 NFS（controller、webhook、bootstrap.sh、check.sh、使用手冊）→ cgu-08
│   ├── namespace_share/         ✅ namespace 共享 NFS                 → cgu-08
│   ├── security/                ✅ Kyverno 安全政策（限制使用者 namespace）→ cgu-11
│   ├── check-groupshare-namespace-share.sh    （檢查 groupshare / namespace-share 狀態）
│   └── cleanup-groupshare-namespace-share.sh  （清除 groupshare / namespace-share）
│
├── argocd/                      ← 本目錄：Argo CD 12 層設定
│
├── apply.sh                     ← 原本的部署腳本（讀 env.ini，見第 2 節）
├── preserve_live_state.py       ← apply.sh 用：重新套用時保留叢集自己管理的欄位
├── qnap.sh、addqnap.py          ← 把 env.ini 的 QNAP 帳密寫進 qnap-config 和各 namespace 的 Secret
├── env.ini                      ← 該叢集的設定，不進 git（.gitignore）；各正式叢集的值放在 GitHub Environments cgu-25 / cgu-4 / cgu-6
├── env.ini.example              ← 設定範本
├── mps.config、nomps.config     ← NVIDIA device plugin 的 MPS 設定（apply.sh 與 cgu-09 共用）
│
├── docs/README.md               ← 文件索引：CGU 文件與 Kubeflow 上游文件
├── docs/、proposals/            ← Kubeflow 官方文件與提案
├── hack/                        ← 官方的同步與安裝腳本（sync-*-manifests.sh 等）
├── tests/、.github/、prow_config.yaml、go.mod、OWNERS ← 官方 CI 與測試
├── README.md                    ← repo 首頁說明（部署方式、文件索引連結）
└── README_orig.md、LICENSE      ← 官方原始 README 與授權
```

> ⚠ `env.ini*` 已移出 git，正式值改放在 GitHub Environments（Secrets：`MASTER_IP`、`QNAP_IP`、`QNAP_USERNAME`、`QNAP_PASSWORD`、`LDAP_ADMIN_PASSWORD`；Variables：`QNAP_MOUNT`、`QNAP_SHARED_NAMESPACE`、`QNAP_NFS_DEPLOYMENT`、`APPLY_SKIP_NAMESPACES`、`JWA_GPU_AFFINITY`、`SECURITY_POLICY_ACTION`），由 `.github/workflows/cgu-deploy.yml` 產生 `env.ini`。但舊的 commit 仍看得到原本的密碼，必須到 QNAP 更換。`cgu/qnap-controller/deployment.yaml` 的 `qnap-config` 已改成空值。
> ⚠ LDAP 管理員密碼已移出目前的檔案：改由叢集上的 Secret `ldap-admin`（namespace `default` 和 `auth`）提供，正式環境由 `apply.sh` 從 `env.ini` 的 `LDAP_ADMIN_PASSWORD` 寫入，模擬環境由 `sim-ldap-secret.sh` 寫入。舊的 commit 和 `ldap_backend` 映像檔裡仍看得到原本的密碼，見 [docs/README.md 的待處理事項](../docs/README.md#待處理事項)。

---

## 1. 12 層怎麼分

除了兩個 helm chart（`cgu-09`、`kyverno`），每個 Application 就是 `example/kustomization.yaml` 清單裡的一段，
所有段落加起來等於整份清單（600 個物件）。物件數不含 PreSync hook，也還沒扣掉模擬 patch 刪除的物件。

| `example/kustomization.yaml` 的段落 | Application | 物件數 |
|---|---|---|
| `# Cert-Manager` | `cgu-00-cert-manager` | 47 |
| `# Istio`（含 istio-cni）+ `cluster-local-gateway` | `cgu-01-istio` | 75 |
| `# OIDC Authservice` + `# Dex`（ldap、ldap-backend、ldap-server、pod-killer） | `cgu-02-auth` | 47 |
| `# KNative` | `cgu-03-knative` | 155 |
| `# Kubeflow namespace` / `Roles` / `Istio Resources` | `cgu-04-kubeflow-common` | 11 |
| `# Katib` 到 `# Training Operator` | `cgu-05-kubeflow-apps` | 160 |
| `# User namespace` + `# KServe` | `cgu-06-user-kserve` | 49 |
| `# cgu` 的 4 個（monitor、qnap-controller、daemonset_watcher、notebook-external-access-controller） | `cgu-07-cgu` | 29 |
| `# cgu` 的 2 個（groupshare、namespace_share） | `cgu-08-cgu-storage` | 22 |
| apply.sh 的 `helm upgrade nvdp`（0.15.1，參數相同） | `cgu-09-nvidia-device-plugin` | 21 |
| apply.sh 的 `helm upgrade kyverno`（chart 3.3.0，admission controller 2 份） | `kyverno`（第 10 層） | helm chart |
| `cgu/security`（Kyverno 政策） | `cgu-11-security` | 5 |
| （模擬環境專用）nfs-subdir-external-provisioner | `cgu-sim-storage` | 7 |

和原本清單的不同：
- `cluster-local-gateway` 原本寫在 `# KNative` 段，移到 Istio 那一層，因為它是 Istio 的 gateway。
- `# cgu` 拆成三層：`cgu/security` 要等 Kyverno 的 CRD 和 webhook，所以排在最後；groupshare 和 namespace_share 的 webhook 要先有 CA Secret（`bootstrap.sh secrets`，現在由 PreSync hook 自動產生）才起得來，
  所以獨立成一層。
- Kyverno 的 Application **一定要叫 `kyverno`**，不能加 `cgu-10-` 前綴：Argo CD 會把 Application 名稱寫進
  `app.kubernetes.io/instance` 標籤，而 Kyverno 的 aggregated ClusterRole 用 `instance=kyverno`（helm release 名稱）選取，
  名稱不同會失去權限，Pod 不斷重啟。
- Kyverno 關掉 `policyReportsCleanup`：它的 hook 用的映像檔 `bitnami/kubectl:1.30.2` 已經下架，同步會一直卡住。
- `cgu-11-security` 用 `ServerSideDiff=true`：Kyverno 會替政策補上預設值，沒有它會一直顯示 OutOfSync。

還沒決定的：各正式叢集的 `SECURITY_POLICY_ACTION`（Audit / Enforce）在 Argo CD 下怎麼分開設定。
目前這些層直接用 git 裡的值，只有 `apply.sh` 會讀這個設定。

分層的好處：
- 部署順序可以控制，前一層 Healthy 才同步下一層。
- 出問題時，UI 上直接看得出是哪一層。
- 可以只同步改到的那一層。

代價：新增元件或 Kubeflow 升級改了目錄名稱時，`gen.py` 也要跟著改，見第 4 節。

---

## 2. apply.sh 的每一步在這裡怎麼處理

在 Argo CD 下，**apply.sh 不執行**。它做的事分散到下面這些地方：

| apply.sh 做的事 | 在 Argo CD 下 |
|---|---|
| 用 `env.ini` 的 QNAP IP 和路徑，以 `sed` 改寫 groupshare、namespace-share、ldap-backend 的 YAML | **`sim-patches.yaml`** 的 kustomize patch，同步時才套上，不改 repo 檔案 |
| `kustomize build example \| preserve_live_state.py \| kubectl apply`，重試 15 次 | **Argo CD 同步**，分 12 層，內建重試 |
| `preserve_live_state.py` 保留叢集自己管理的欄位 | **`argocd-cm-patch.yaml`** 的忽略規則，加上 Application 的 `ignoreDifferences`、PVC 的 `Prune=false,Delete=false` |
| `helm upgrade nvdp` | **`cgu-09-nvidia-device-plugin`** Application |
| 叢集沒有 Kyverno 時用 helm 安裝 | **`kyverno`** Application |
| 用 `env.ini` 的 QNAP IP 改寫 `cgu/security` 的 NFS 政策 | **`sim-patches.yaml`** 的 patch |
| 用 `JWA_GPU_AFFINITY` 改寫 jupyter-web-app 的 GPU 選項 | `clusters/<叢集>.yaml` 的 `gpuAffinity`，格式相同；`gen.py` 用和 `apply.sh` 相同的程式產生 patch。模擬環境填 `null`，用 git 裡的預設值 |
| 用 `APPLY_SKIP_NAMESPACES` 跳過 namespace | `clusters/<叢集>.yaml` 的 `skipNamespaces`，目前只支援 `pullimage`：不放進 Application，叢集上原有的物件不會被改 |
| 用 env.ini 帳密 `kubectl patch cm qnap-config` | **`sim-patches.yaml`** 的 patch，模擬環境放假帳密 |
| 用 env.ini 的 `LDAP_ADMIN_PASSWORD` 建立 Secret `ldap-admin`（`default`、`auth`） | **`sim-ldap-secret.sh`**（`install.sh` 在建立 root Application 前執行），密碼來自 `.sim-ldap-admin-password`；Secret 不在 git、沒有 Argo CD 追蹤標籤 |
| `addqnap.py` | **不需要**，qnap-controller 會自動在每個 Profile namespace 建立 Secret `qnap` |
| `bootstrap.sh nfs` | **部署前手動做一次**，模擬環境用 `sim-nfs.sh` |
| `bootstrap.sh secrets` | **自動**：`cgu-08` 的 PreSync hook（`bootstrap/groupshare-ca/`）在叢集內產生，CA 私鑰不進 Git |
| `bootstrap.sh vwc` / `webhook`、`check.sh` | **不需要**，改看 Argo CD 的 health 狀態 |
| `cgu/post_install_check.sh`（缺 Istio sidecar 的 Pod） | **Argo CD 不會做**，health 也看不出來。首次安裝後手動執行 `bash cgu/post_install_check.sh sidecars`（唯讀） |
| istio-ingressgateway 設定 externalIP | **模擬環境不做**，改用 port-forward，見第 8 節 |

---

## 3. 檔案說明

| 檔案 | 說明 |
|---|---|
| **`gen.py`** | 產生器。把各層寫成 Python 清單，每層產生一個 Application YAML。`python3 gen.py` 產生模擬叢集（`--cluster sim`，預設）；`--cluster NAME` 讀 `clusters/NAME.yaml`。每個 Application 的設定：<br>• 讀叢集檔的 `repo` / `revision`<br>• 自動同步（不 prune、不 selfHeal，見第 5 節）<br>• `ServerSideApply`：最大的 CRD 約 249 KB，接近 client-side apply 註記 262,144 bytes 的上限；SSA 不受這個限制<br>• `SkipDryRunOnMissingResource`、`CreateNamespace`、重試 10 次<br>• 帶上 `example/` 原本的 image 改名、`sim-images.yaml` 的 CI 映像檔，以及 `sim-patches.yaml` 的模擬值<br>NVIDIA plugin 的 MPS 設定直接讀 repo 根目錄的 `mps.config` / `nomps.config`。 |
| **`clusters/sim.yaml`** | 叢集之間會不同的值：repo、分支、AppProject 名稱、輸出位置、patch 與映像檔覆寫檔，以及儲存設定（`storage.*` 對應 env.ini 的 `QNAP_IP`、`QNAP_MOUNT`、`QNAP_SHARED_NAMESPACE`、`QNAP_NFS_DEPLOYMENT`）。`storage.deployProvisioner: true` 只有模擬叢集用：第 -1 層自己裝 NFS provisioner。`nfsServer`、`nfsPath`、`provisioner` 只給這一層用，GroupShare 等元件的 NFS 位址要寫在 patch 檔。正式叢集的檔案還沒建立（要先決定正式環境的位址能不能放進公開 repo）。 |
| **`out/`** | `gen.py` 的輸出：1 個 AppProject `cgu-sim` 和 13 個 Application，由 `cgu-root` 從 git 同步到叢集。**不要直接改**，要改 `gen.py`、`sim-patches.yaml` 或 `sim-images.yaml`。 |
| **`root-app.yaml`** | `gen.py` 的輸出：App of apps `cgu-root`，把 `out/` 同步到叢集。只需要 `kubectl apply` 一次。 |
| **`sim-images.yaml`** | 模擬環境專用的映像檔覆寫，由 `images.yml` workflow 自動維護（格式：`原本的名稱=ghcr.io/...:tag`）。正式環境的 YAML 不受影響；`verify.py` 比對 `example/` 時會排除這些。 |
| **`set-sim-image.py`** | 更新 `sim-images.yaml` 的小工具，workflow 用它寫入新 tag，也可以手動用來回滾。 |
| **`sim-patches.yaml`** | **取代 env.ini**。以元件目錄分組，把指向正式環境的值換成模擬值，見第 6 節；另外做幾個模擬環境才需要的調整。 |
| **`verify.py`** | 離線驗證，不需要連叢集。它照 Argo CD 的方式，把 image 和 patch 寫進每個來源的 kustomization 後 build，然後檢查三件事：<br>① 不含模擬 patch 時，所有層合起來和 `kustomize build example` 完全相同（600 個物件；兩個 helm chart 不在比對範圍）<br>② 逐一檢查每個 patch 都真的改到物件、每個映像檔覆寫都對得到映像檔；kustomize 遇到對不上的不會報錯<br>③ 最終輸出沒有任何正式環境位址（只檢查模擬叢集）<br>其他叢集加 `--cluster <叢集>`；`gpuAffinity` 產生的 patch 和 `skipNamespaces` 跳過的來源會算進去。<br>需要 kustomize v5.4.2，和 Argo CD 2.12 內建的版本相同。 |
| **`argocd-cm-patch.yaml`** | **取代 `preserve_live_state.py`**。Argo CD 的全域忽略規則，列出由叢集自己管理、不算差異的欄位：<br>• webhook 和 CRD 的 caBundle（cert-manager 注入）<br>• aggregated ClusterRole 的 rules（`ignoreAggregatedRoles` 只藏差異；另一條 ClusterRole 規則讓同步不會把 rules 清空）<br>• cert-manager 改寫的時間格式（`9600h` → `9600h0m0s`）<br>• K8s 1.26 自動補在 StatefulSet `volumeClaimTemplates` 的 `apiVersion/kind`<br>少了它，Argo CD 會一直顯示 OutOfSync。 |
| **`install.sh`** | 一個指令部署：檢查叢集、模擬 NFS、套用 argocd-cm、建立 LDAP 管理員密碼 Secret（`sim-ldap-secret.sh`）、建立 root Application，等待各層 Healthy，最後執行 `sim-seed.sh`。見第 7 節。 |
| **`sim-seed.sh`** | 建立測試資料：LDAP 帳號 `user` 和 `ou=Groups`。密碼存在 `.sim-user-password`（第一次執行時產生，不進 git）；LDAP 管理員密碼從 pod 讀取。見第 9 節。 |
| **`bootstrap/groupshare-ca/`** | `cgu-08` 的 PreSync hook Job，取代手動的 `bootstrap.sh secrets`，在叢集內產生 groupshare webhook 的 CA Secret。 |
| **`sim-ldap-secret.sh`** | 建立 LDAP 管理員密碼的 Secret `ldap-admin`（`default`：`LDAP_ADMIN_PASSWORD`、`LDAP_CONFIG_ADMIN_PASSWORD`；`auth`：`LDAP_ADMIN_PASSWORD`），openldap、openldap-ltb-passwd 和 Dex 都讀它。密碼存在 `.sim-ldap-admin-password`（不進 git、mode 600）；檔案不存在時，第一次執行會從叢集現有的 Secret `ldap-admin` 或舊的 `openldap` 讀出來寫入，所以沿用原本的密碼，既有 LDAP 資料不受影響。檔案結尾的換行會被忽略；密碼和叢集上現有的 Secret 不同、或含 `"`、`\`、控制字元時會停止。`cgu-02-auth` 已同步到不含舊 Secret `openldap`、`openldap-ltb-passwd` 的版本時，才拿掉它們的 Argo CD 追蹤標籤（不刪除）。 |
| **`sim-nfs.sh`** | 在 k8s-master 架 NFS server（`192.168.123.11:/srv/nfs/shared`，含 `_namespaces/`），代替正式的 QNAP。 |
| **`host-egress-guard.sh`** | 用 root 在 VM 所在的主機執行。以 nftables 擋住 VM 連往正式網段，並安裝成開機自動啟用的 systemd 服務。這是最後一道防線：萬一 patch 漏了，或閉源映像內部寫死了正式位址，也連不出去。<br>要擋的網段寫在 `argocd/.egress-block`（一行一個 CIDR，不進 git）。沒有這個檔案或內容不正確時，腳本直接停止，不更動防火牆。 |
| **`.gitignore`** | 排除測試帳號密碼檔 `.sim-user-password`、LDAP 管理員密碼檔 `.sim-ldap-admin-password` 和 Python 快取。 |

---

## 4. 修改流程

| 要改的東西 | 改哪裡 | Argo CD 會自動看到嗎 |
|---|---|---|
| 元件目錄裡的內容（如 `cgu/groupshare/...`、`apps/jupyter/...`），包括新增 manifest 並寫進該目錄的 kustomization.yaml | 原本的檔案，push 到 `REVISION` 分支 | ✅ 會，UI 顯示 OutOfSync |
| `example/kustomization.yaml` 本身（新增或移除元件、改 patch、改 image tag）、Kubeflow 升級改目錄名稱 | 原本的檔案，**`gen.py` 也要跟著改** | ❌ 不會，Application 沒有讀這個檔 |
| 模擬環境的值 | `sim-patches.yaml` | 重新產生後才會生效 |
| 設了 `gpuAffinity` 的叢集：`apps/jupyter/jupyter-web-app/upstream/base/configs/spawner_ui_config.yaml`（Notebook 映像清單、CPU／記憶體預設值） | 原本的檔案，**並重新產生該叢集** | ❌ 不會。產生的 patch 帶著整份檔案，沒重新產生就一直用舊的內容 |

改完 `gen.py`、`sim-patches.yaml` 或 `sim-images.yaml` 後執行，再把 `argocd/` 一起 commit、push：

```
cd argocd
python3 gen.py && python3 verify.py      # verify.py 要顯示 RESULT: OK
```

兩個程式預設都是模擬叢集；其他叢集加 `--cluster <叢集>`。改了 `gen.py`、`example/` 或上表最後一列的檔案時，
`clusters/` 裡的每個叢集都要重新產生。

push 之後 `cgu-root` 會自動套用新的 `out/`，各層 Application 再自動同步。
CI 會對 `clusters/` 裡的每個叢集執行 `gen.py` 和 `verify.py`，任何一個忘了重新產生就會失敗。

---

## 5. 同步政策

- **所有 Application 都是自動同步**（`automated`），Argo CD 約每 3 分鐘檢查一次 `argocd-10-layers`，
  有新的 commit 就套用。
- **`prune: false`**：從 git 移除的物件不會被刪除，只會顯示 OutOfSync，要在 UI 手動 prune，
  或照第 7 節「既有模擬叢集升級」用 `kubectl` 刪除。
- **`selfHeal: false`**：在叢集上手動改的東西不會被蓋回去（下一個 commit 同步時才會）。
  `cgu-root` 例外，設為 `selfHeal: true`，Application 本身的設定一律以 git 為準。
- **沒有 resources-finalizer**：刪除 Application 不會刪除它部署的東西。
- **PVC 有 `Prune=false,Delete=false`**：Argo CD 永遠不會刪除 PVC。

---

## 6. 已替換掉的正式環境設定（sim-patches.yaml）

| 物件 | Git 裡的值 | 模擬環境 |
|---|---|---|
| `kubeflow/qnap-config` | 正式 QNAP IP 和帳密（base64） | 192.168.123.11、假帳密 |
| `ldap/backend-deployment` 的 volume `groupshare-storage` | 正式 QNAP 的 NFS（讀寫） | 192.168.123.11:/srv/nfs/shared |
| `kf-storage/groupshare-nfs-defaults`、`namespace-share-nfs-defaults` | 正式 QNAP 的 NFS（後者加 `/_namespaces`） | 模擬 NFS |
| ClusterPolicy `kubeflow-profile-volumes` 允許的 NFS server | 正式 QNAP 的 IP | 192.168.123.11 |
| `kubeflow/jupyter-web-app-config` 的 `sample_pv.yaml`，並掛載蓋過映像內建的同名檔 | 另一台正式 NFS | 模擬 NFS |

模擬環境另外做的調整：
- pod-killer Service 從 LoadBalancer 改成 ClusterIP。
- 刪除 monitor v71 的 ServiceMonitor 和 PrometheusRule，因為沒有 Prometheus Operator 的 CRD。exporter 照常執行，只是沒有人抓。
- `pullimage` 縮成 0，和正式環境 .4 相同（.6 是整個移除）。
- 刪除兩個 openldap Ingress：沒有 ingress controller，主機名稱也只是 `*.example`。

repo 有用到但沒有定義的 namespace `cgu` 和 `kf-storage`，由 Application 的 `CreateNamespace=true` 建立。

> **注意**：`cgu/qnap-controller/deployment.yaml` 裡的 `qnap-config` 在 git 裡是空值（舊的 commit 仍有正式 QNAP 帳密，需更換密碼）。
> 正式環境由 `apply.sh` / `qnap.sh` 從 `env.ini` 寫入；模擬環境由上面的 patch 換成假值。

**在模擬環境絕對不要搭配 repo 的 `env.ini` 執行** `apply.sh`、`qnap.sh`、`addqnap.py`、
`preserve_live_state.py`、`bootstrap.sh nfs`、`check.sh`。它們會把正式 QNAP 的位址和密碼寫進叢集，
或直接掛載正式的 NAS。

---

## 7. 部署（一個指令）

前提：叢集已裝好 Argo CD，kubectl 指向模擬叢集。主機防火牆要先用 root 做一次：
`sudo bash argocd/host-egress-guard.sh`（先建立 `argocd/.egress-block`，一行一個要擋的 CIDR）

```
bash argocd/install.sh
```

`install.sh` 依序做這些事，重複執行也安全：

1. **確認叢集**：只接受模擬叢集（API server 在 192.168.123.0/24），連到其他叢集會直接拒絕。
2. **確認主機防火牆**：沒啟用只會警告，這個腳本不用 sudo。
3. **模擬 NFS**：執行 `sim-nfs.sh`。
4. **Argo CD 設定**：套用 `argocd-cm-patch.yaml`，內容是忽略規則和 Application 健康檢查。
   接著執行 `sim-ldap-secret.sh`，建立 LDAP 管理員密碼的 Secret `ldap-admin`（`cgu-02-auth` 需要它）。
5. **root Application**：`kubectl apply -f root-app.yaml`，接下來都由 Argo CD 自動完成。
6. **等待並回報**：先對所有 Application 做 hard refresh（剛 push 完時，顯示的仍是舊版的狀態），再等 `out/` 裡的每個 Application 都 Synced / Healthy，各印出經過的秒數；超過 60 分鐘還沒完成就列出狀態並失敗。
   已經 Healthy、只因為「git 已移除、等待手動清除的物件」而 OutOfSync 的層不會一直等，最後會用 `NOTICE` 列出這些物件。
   全部完成後會再 hard refresh 一次，確認仍然一致才回報完成。
7. **重新比對 root app**：對 `cgu-root` 做一次 hard refresh，消除剛裝完時短暫的 OutOfSync。
8. **測試資料**：執行 `sim-seed.sh`，建好 LDAP 測試帳號 `user`。

選項：`--no-wait` 只做 1–5 步；`--no-seed` 照常等待，但不建立測試帳號。

**既有模擬環境換成 `ldap-admin` Secret 的順序**（Argo CD 從遠端分支同步，順序錯了 pod 會卡住）

1. **推送前**先在主機執行 `bash argocd/sim-ldap-secret.sh`：從還在的 `default/openldap` 讀出密碼，建立 `ldap-admin`，
   並存成 `argocd/.sim-ldap-admin-password`。這時舊 Secret 的追蹤標籤會保留（腳本會印出 "tracking label kept"）。
   沒先做就推送，新的 openldap pod（先是 `openldap-2`）、Dex 和 ltb 會停在 CreateContainerConfigError，`cgu-02-auth` 一直 Progressing，
   後面的層也會卡住；補執行腳本後就會恢復。
2. 推送到 `argocd-10-layers`，等 `cgu-02-auth` 同步新版本（openldap 逐台重啟，資料保留）。
3. **推送後再執行一次** `bash argocd/sim-ldap-secret.sh`（或 `bash argocd/install.sh`）：這時 Argo CD 已把舊 Secret
   `openldap`、`openldap-ltb-passwd` 標成 requiresPruning，腳本才拿掉它們的追蹤標籤，`cgu-02-auth` 回到 Synced。
   腳本只在這個時候拿標籤，所以在推送前執行不會讓 Argo CD 把它們當成 Missing。

**既有模擬叢集升級（monitor v53 → v71，加入 Kyverno、istio-cni、安全政策）**

> 2026-12-25 在模擬叢集實測過一次（舊版 `9856f2dd` 升級到這一版）：殘留的正好是下表 6 個物件，刪除後 6 秒內回到 Synced。
> 模擬叢集沒有 Prometheus，累積費用接續等相關功能沒有測到。

prune 是關的，所以新版 git 不再包含的 6 個物件會留在叢集上，`cgu-05-kubeflow-apps` 和 `cgu-07-cgu` 會停在 OutOfSync
（`install.sh` 會印出 `NOTICE` 並繼續），舊的 v53 exporter 也會和 v71 同時執行。升級途中 `cgu-07-cgu` 可能先以舊的 Application 設定
同步新的 git，出現找不到 ServiceMonitor／PrometheusRule 的錯誤；它會自己重試（實測約 1 分鐘恢復），不用處理：

| Application | 留下的物件 |
|---|---|
| `cgu-07-cgu` | `cgu` 的 Deployment `node-resource-monitor`、Service `prom-app`、ServiceAccount `prom-service-account`；ClusterRole `node-access`、ClusterRoleBinding `node-access-binding` |
| `cgu-05-kubeflow-apps` | `kubeflow` 的 ConfigMap `volumes-web-app-viewer-spec-gm954c98h6` |

1. **先檢查，不要直接刪**。kubectl 要指向模擬叢集：

   ```bash
   kubectl config view --minify -o jsonpath='{.clusters[0].cluster.server}{"\n"}'   # 要在 192.168.123.0/24
   # Argo CD 認為要清除的物件。應該只有上表 6 個；有其他的先查清楚，不要刪
   for a in cgu-05-kubeflow-apps cgu-07-cgu; do
     kubectl -n argocd get application "$a" -o json \
       | jq -r '.metadata.name as $a | .status.resources[]? | select(.requiresPruning == true) | "\($a): \(.kind) \(.namespace // "")/\(.name)"'
   done
   # 新版要先正常執行
   kubectl -n cgu rollout status deploy/node-resource-monitor-v71 --timeout=300s
   kubectl -n kubeflow rollout status deploy/volumes-web-app-deployment --timeout=300s
   # 不能再出現 volumes-web-app-viewer-spec-gm954c98h6
   kubectl -n kubeflow get deploy volumes-web-app-deployment -o jsonpath='{.spec.template.spec.volumes[*].configMap.name}{"\n"}'
   # 使用 prom-service-account 的應該只有 v53 的 Pod（node-resource-monitor-…，名稱沒有 v71）
   kubectl -n cgu get pods -o custom-columns=NAME:.metadata.name,SA:.spec.serviceAccountName
   ```
2. **確認無誤後才刪除**，名稱都沒有 `-v71`：

   ```bash
   kubectl -n cgu delete deploy node-resource-monitor
   kubectl -n cgu delete svc prom-app
   kubectl -n cgu delete sa prom-service-account
   kubectl delete clusterrolebinding node-access-binding
   kubectl delete clusterrole node-access
   kubectl -n kubeflow delete configmap volumes-web-app-viewer-spec-gm954c98h6
   ```

   刪完後兩個 Application 應該回到 Synced；沒有的話在 UI 按 REFRESH。
3. **重啟還帶著 `istio-init` 的 Pod**。Istio CNI 只對之後建立的 Pod 生效，舊的 Pod 要重建才會拿掉需要特權的 `istio-init`：

   ```bash
   kubectl -n kube-system rollout status ds/istio-cni-node --timeout=300s   # CNI 要先就緒
   # 列出還帶著 istio-init 的 Pod
   kubectl get pods -A -o json \
     | jq -r '.items[] | select(any(.spec.initContainers[]?; .name == "istio-init")) | "\(.metadata.namespace)/\(.metadata.name)"'
   # 依列出的 namespace 重啟，例如：
   kubectl -n kubeflow rollout restart deploy
   kubectl -n knative-serving rollout restart deploy
   ```

   Notebook 從 Kubeflow 介面停止再啟動（會中斷正在執行的工作）。等舊 Pod 結束後（可能超過 1 分鐘）再列一次，應該沒有任何輸出。

舊的 LDAP Secret `openldap`、`openldap-ltb-passwd` 不在這 6 個裡，由 `sim-ldap-secret.sh` 處理，見上一段。

**root Application 怎麼一層一層部署**

- **按 sync-wave 依序建立**：AppProject `-2`，`cgu-sim-storage` `-1`，接著 `cgu-00` 到 `cgu-09` 是 `0`–`9`，`kyverno` 是 `10`，`cgu-11-security` 是 `11`。
- **等上一層 Healthy 才往下**：`argocd-cm-patch.yaml` 裡的 Application 健康檢查讓 Argo CD 看得到每個子 App 的健康狀態，
  所以每一波都會等上一波 Healthy。沒有這條規則時，Argo CD 2.x 會把所有子 App 一次建立。
- **層內收斂靠重試**：層內出現 webhook 尚未就緒之類的錯誤，由各 Application 的重試處理，最多 10 次。
- **`bootstrap.sh secrets` 已自動化**：它是 `cgu-08` 的 PreSync hook，也就是
  [`bootstrap/groupshare-ca/`](bootstrap/groupshare-ca/job.yaml) 這個 Job。
  - 指令和 `bootstrap_secrets()` 相同，用 `bitnamilegacy/kubectl:1.26.15` 執行 openssl 加 kubectl。
  - 已存在的 Secret 會保留，所以每次同步都會跑也沒關係。
  - 不讀 env.ini，也不連 NFS。
  - 這是模擬環境才有的新增來源，不屬於 `example/`，`verify.py` 比對時會排除它。

模擬環境沒有 GPU，所以 `cgu-09` 的 plugin pod 不會排程，這是正常的。

> 下面兩次實測都是加入 Kyverno、istio-cni 和安全政策**之前**的 11 個 Application。加入之後的版本在 2026-12-25 從空叢集
> 安裝過一次：**415 秒**後連同 `cgu-root` 共 14 個 Application 都是 Synced / Healthy，LDAP 登入、Notebook 和安全政策都正常。

**實測：從空叢集一個指令裝好（2026-12-22）**

先在 3 台 VM 執行 `kubeadm reset`，再用 `cluster-up.sh` 重建 K8s 和 Argo CD，接著執行 `bash argocd/install.sh`。
中間完全沒有手動操作，**410 秒**後全部 11 層都是 Synced / Healthy。

| 層 | 變成 Healthy（從 install.sh 開始算） |
|---|---|
| cgu-sim-storage | +21s |
| cgu-00-cert-manager | +52s |
| cgu-01-istio | +62s |
| cgu-02-auth | +206s（最慢：openldap 3 個 pod 依序啟動，各重啟一次） |
| cgu-03-knative / cgu-04-kubeflow-common | +247s |
| cgu-05-kubeflow-apps | +329s |
| cgu-06-user-kserve | +349s |
| cgu-07-cgu | +369s |
| cgu-08-cgu-storage | +400s（PreSync hook 13 秒完成，webhook CA 自動注入） |
| cgu-09-nvidia-device-plugin | +410s |

- 這次 VM 上還留著映像檔，所以時間偏快。換成全新 VM 時，大部分時間會花在下載映像檔，主機上的映像檔快取可以避免這段時間，見第 10 節。
- 這次測試時，剛裝完的 `cgu-root` 短暫顯示 OutOfSync，原因是 Argo CD 還留著 `cgu-09` 變更前的比對結果；
  實際設定和 git 一致，hard refresh 後就是 Synced。現在 `install.sh` 第 7 步會自動做這個 hard refresh
  （`--no-wait` 時不做）；等 150 秒還不是 Synced 只會印出警告，不會失敗。

**實測：VM 上沒有任何映像檔，全部經過主機快取（2026-12-22）**

先在 3 台 VM 清空叢集，並用 `crictl rmi --all` 刪掉所有映像檔（每台只剩 2–9 MB），再執行
`bash ~/k8s-vms/sim-up.sh --reset --yes`。從 14:51:36 開始，到 15:00:47 測試帳號建好，**總共約 9 分鐘**：

| 階段 | 經過時間 |
|---|---|
| 啟動快取、清空叢集 | +6s |
| K8s 和 Argo CD（`cluster-up.sh`） | 約 2 分鐘 |
| 11 層部署加測試帳號（`install.sh`） | 約 7 分鐘 |

- 快取的 log 顯示，這次 VM 從快取下載了 528 個映像檔層：docker.io 323、quay.io 65、ghcr.io 63、
  registry.k8s.io 52、gcr.io 25。每個映像檔層從快取讀取約 1 ms。
- `install.sh` 花的時間和 VM 上已經有映像檔時（上表 410 秒）差不多。沒有快取的話，全部從外網下載通常要 20–40 分鐘，
  還可能被 Docker Hub 限流。
- 這次 `sim-up.sh` 執行到 `cgu-01` 時被中斷（執行它的工作階段結束），Argo CD 在叢集裡繼續部署；
  重新執行 `install.sh` 接手後，等完剩下的層並建好測試帳號。所以總時間可以參考，但少了中斷期間各層的個別時間。
- `nvcr.io` 沒有快取，NVIDIA device plugin 的映像檔仍然從外網下載（只有一個，很小）。

**手動逐層部署**：要觀察每一層時，可以不用 install.sh，改成照舊在 UI 依序按 SYNC。這時要先套用
`argocd-cm-patch.yaml`，再把 Application 的 `automated` 拿掉。

---

## 8. 需要知道的事

- **qnap-config 的 patch 一定要在第一次同步 `cgu-07` 之前就位。** qnap-controller 會把 qnap-config 複製成每個
  Profile namespace 裡的 Secret `qnap`，而且它只會*建立*、不會*更新* Secret。如果某個 `qnap` Secret 曾經
  寫入正式環境的值，要手動刪掉，controller 會重新建立。
- **namespace-share 的 PodDefault 會掛到 Profile namespace 裡的每一個 pod**，不只是 Notebook，所以它的
  ConfigMap 一定要指向模擬 NFS。
- **Kubeflow UI 沒有對外入口。** `istio-ingressgateway` 是 ClusterIP，只有 apply.sh 會設定正式 externalIP。
  請用 port-forward，注意 CGU 的 gateway Service 用的是 12345 埠，不是 80：
  ```
  kubectl -n istio-system port-forward svc/istio-ingressgateway 8080:12345
  ```
  從其他電腦透過 SSH 隧道同時開 Argo CD 和 Kubeflow 時，遠端的 kubectl 要寫完整路徑，因為本機 shell 會先展開 `~`：
  ```
  ssh -L 8443:192.168.123.11:30443 -L 8080:localhost:8080 <user>@<主機> \
    /home/<user>/.local/bin/kubectl -n istio-system port-forward svc/istio-ingressgateway 8080:12345
  ```
  然後開 Argo CD https://localhost:8443、Kubeflow http://localhost:8080。
- **第一次開 Notebook 會出現 `[400] ... PodInitializing`**：這不是錯誤。`cguaicadmin/remote-desktop` 映像
  解壓後約 19 GB，每台 worker 第一次要等下載和解壓，大約 2 分鐘。
- **有幾個閉源映像沒有被檢查過內部行為**：`ldap_backend`、pod-killer、客製的 notebook-controller 和
  pvcviewer-controller。主機防火牆就是為了防範它們。
- **叢集內 Service 的 ClusterIP 也落在 10.100.x.x**：kubeadm 預設的 Service 網段是 10.96.0.0/12。這些位址和正式環境
  無關，在節點內部就轉送掉，不受主機防火牆影響。

---

## 9. 只存在於叢集、不在 Git 裡的東西

重建叢集時要重做這些：

| 項目 | 怎麼建立的 |
|---|---|
| groupshare webhook CA（`kubeflow/groupshare-webhook-ca-2026`、`groupshare-webhook-trust`） | 自動：`cgu-08` 的 PreSync hook 會產生，重建叢集不用手動做 |
| Argo CD 的忽略規則和 Application 健康檢查 | `install.sh` 會套用 `argocd-cm-patch.yaml` |
| LDAP 測試帳號 `user` 和 `ou=Groups` | 自動：`install.sh` 最後執行 `sim-seed.sh`，也可以單獨執行 `bash argocd/sim-seed.sh` |
| Argo CD admin 密碼 | 安裝 Argo CD 時產生，存在 Secret `argocd-initial-admin-secret` |
| LDAP 管理員密碼 Secret `ldap-admin`（`default`、`auth`） | `install.sh` 執行 `sim-ldap-secret.sh`，密碼來自 `argocd/.sim-ldap-admin-password`（正式環境：`apply.sh` 從 env.ini 寫入）。重建叢集時要保留這個檔，或放入原本的密碼（見下方「重建叢集時找回 LDAP 管理員密碼」） |
| 舊 Secret `openldap`、`openldap-ltb-passwd`（`default`） | 以前由 git 建立，現在沒有人使用；`cgu-02-auth` 同步到不含它們的版本後，`sim-ldap-secret.sh` 會拿掉 Argo CD 追蹤標籤，確認不需要後可手動刪除 |

**重建叢集時找回 LDAP 管理員密碼**：沒有 `argocd/.sim-ldap-admin-password`、叢集上也沒有 `ldap-admin` / `openldap` 時，
`install.sh` 會在步驟 4 停下。密碼必須是原本那組，因為 `ldap` namespace 的 `ldap_backend` 映像檔把它寫死在程式裡
（[docs/README.md](../docs/README.md#待處理事項) 的步驟 5 完成前都不能換）。所以請保留 `argocd/.sim-ldap-admin-password`
（權限 600，不進 git），或從你自己的私人備份放回同一個位置，再重新執行 `install.sh`。檔案結尾的換行和 CR 會被
`sim-ldap-secret.sh` 忽略。

### 測試登入帳號（模擬環境）

- LDAP 帳號：`cn=user,ou=users,dc=example,dc=org`，mail 是 `user@example.com`，所以會成為 Profile
  `kubeflow-user-example-com` 的 owner。
- 同時建立了 `ou=Groups`，因為 Dex 的 groupSearch 需要它。
- 登入帳號是 `user`，密碼存在本機的 `argocd/.sim-user-password`。這個檔案的權限是 600，並且被 git 排除。
- `sim-seed.sh` 可以重複執行：已存在的項目會保留；如果帳號的密碼和 `.sim-user-password` 不同，會改回檔案裡的密碼。
  最後確認 3 台 openldap 都能用這組帳密登入。
- `.sim-user-password` 不存在時會產生新的密碼。重建叢集時保留這個檔案，密碼就不會變。
- `ldap_backend` 有自己的使用者資料庫，pod-killer 每天 02:30 會呼叫它做刪除檢查。如果帳號突然不能登入，
  可能是被清掉了。

---

## 10. 測試環境

驗證用的叢集建在一台 RHEL 10 主機（24 核 / 125 GB）上的 3 台 KVM VM。網路是 libvirt NAT
`192.168.123.0/24`。建立 VM 和叢集的腳本是主機專用的，放在主機的 `~/k8s-vms/`，沒有放進 repo：

| 腳本 | 用途 | 需要 root |
|---|---|---|
| `host-setup.sh`、`create-vms.sh` | 安裝 KVM，建立網路和 3 台 VM | 是 |
| `k8s-node-setup.sh` | 每台 VM 的 containerd 1.7 和 kubeadm 1.26.15，並把映像檔來源設成先找主機快取 | 在 VM 內用 sudo |
| `cluster-up.sh` | kubeadm init / join、Flannel、Argo CD | 否 |
| `registry-cache.sh` | 主機上的映像檔快取（見下方） | 否，但防火牆要開一次 port |
| `warm-cache.py` | 把叢集用到的映像檔預先抓進快取 | 否 |
| **`sim-up.sh`** | **一個指令**：快取 → （`--reset` 時清空叢集）→ `cluster-up.sh` → `install.sh`。固定使用 `~/.kube/config`，不理會 shell 裡的 `KUBECONFIG`；`cluster-up.sh` 也會先確認 kubectl 指向 k8s-master 才開始寫入 | 否 |

```
bash ~/k8s-vms/sim-up.sh            # 3 台 VM 要已建立並開機；補齊快取、K8s、Argo CD、CGU 部署，在正常的叢集上重跑也安全
bash ~/k8s-vms/sim-up.sh --reset    # 先清空叢集（kubeadm reset、模擬 NFS 資料），會要求輸入 reset 確認
```

**映像檔快取**：主機上用 rootless podman 跑 5 個 `registry:3` pull-through cache，只聽 libvirt 網卡 192.168.123.1。

| port | 上游 |
|---|---|
| 5001 | docker.io |
| 5002 | gcr.io |
| 5003 | quay.io |
| 5004 | ghcr.io |
| 5005 | registry.k8s.io |

- VM 的 containerd 透過 `/etc/containerd/certs.d/<registry>/hosts.toml` 先找快取；快取連不到時自動改從原本的 registry 下載，
  所以快取停掉只會變慢，不會失敗。
- 快取的資料放在 `~/k8s-vms/registry-cache/`，不會過期（proxy TTL 0）。
- **網路斷線後拉映像檔卡住**：快取正在從上游下載某個映像檔層時網路斷了，那個下載會卡住，之後要同一個層的請求也會一直等，
  Pod 停在 `ContainerCreating`／`Pulling`（2026-12-22 實際遇到：新的 cgu-monitor 映像檔卡了 13 分鐘）。
  處理方式：重新啟動對應的快取，再刪掉卡住的 Pod 讓它重拉：
  ```
  systemctl --user restart registry-cache-ghcr.io   # 依映像檔來源換成 docker.io / gcr.io / quay.io / registry.k8s.io
  kubectl -n <namespace> delete pod <卡住的 Pod>
  ```
  確認是不是快取卡住：`curl -o /dev/null -w '%{size_download} %{time_total}\n' -m 30 http://192.168.123.1:5004/v2/<repo>/blobs/<digest>`，
  已快取的層會在 1 秒內傳完。
- `python3 ~/k8s-vms/warm-cache.py` 把叢集正在用的映像檔先抓進快取；加 `--notebooks` 連 Notebook 映像檔
  （每個數 GB）一起抓。
- **還沒做下面這兩行之前，VM 連不到快取**（firewalld 的 libvirt zone 擋住），containerd 會改從外網下載，
  只是沒有加速；`registry-cache.sh` 每次執行都會檢查並提醒。快取在開機時若網卡還沒起來，會每 10 秒重試。
- 需要 root 做一次：
  ```
  sudo firewall-cmd --permanent --zone=libvirt --add-port=5001-5005/tcp && sudo firewall-cmd --reload
  sudo loginctl enable-linger alfred   # 開機自動啟動快取，不用登入
  ```

| VM | IP | CPU / 記憶體 / 磁碟 | 角色 |
|---|---|---|---|
| k8s-master | 192.168.123.11 | 4 / 8 GB / 80 GB | control-plane，也是模擬 NFS server |
| k8s-worker1 | 192.168.123.12 | 6 / 24 GB / 300 GB | worker |
| k8s-worker2 | 192.168.123.13 | 6 / 24 GB / 300 GB | worker |

- Ubuntu 24.04、kubeadm K8s 1.26.15、containerd 1.7.29、Flannel，pod 網段 10.244.0.0/16
- Argo CD v2.12.13，UI 在 NodePort 30443

驗證結果（2026-12-22，加入 Kyverno 前）：11 個 Application 全部 Synced / Healthy，可以登入 Kubeflow，可以建立 Notebook。Notebook 的家目錄和
namespace 共享區都掛在模擬 NFS 上。整個叢集裡找不到任何正式環境位址。

2026-12-22 用 `kubeadm reset` 清空叢集後重新安裝：`install.sh` 一個指令、410 秒全部 Synced / Healthy，
webhook CA 由 PreSync hook 自動建立，不需要手動步驟。

同一天再刪掉 VM 上所有映像檔，用 `sim-up.sh --reset` 從頭重建：映像檔全部從主機快取下載，約 9 分鐘完成，
包含 K8s、Argo CD、11 層部署和測試帳號，詳見第 7 節。

---

## 11. CI/CD（GitHub Actions + Argo CD）

```
push 到 argocd-10-layers
   │
   ├─ ci.yml（GitHub）      kustomize build example → out/ 是否最新 → verify.py
   │
   ├─ images.yml（GitHub）  只在 cgu/groupshare/webhook 有變動時：
   │                        建置 → 推到 ghcr.io/alfred141/<名稱>:<commit 前 7 碼>
   │                        → 寫進 sim-images.yaml → gen.py + verify.py → bot commit 回分支
   │
   └─ Argo CD（模擬叢集）    約 3 分鐘內偵測到新 commit → cgu-root 更新 Application → 各層自動同步
```

| Workflow | 觸發 | 做什麼 |
|---|---|---|
| `ci.yml` | 每次 push、PR | 只檢查，不連叢集 |
| `images.yml` | `argocd-10-layers` 上相關檔案變動，或手動執行（可選 `all` / 單一映像檔） | 建置映像檔並更新模擬環境的 tag |
| `cgu-deploy.yml` | 只能手動執行 | 正式叢集（`cgu-25` / `cgu-4` / `cgu-6`），在該叢集的 self-hosted runner 上從 Environment Secrets 產生 `env.ini`，預設只做唯讀檢查 |

- **`images.yml` 只建置 `groupshare-webhook`**（Dockerfile 或 requirements 有變動時）。monitor v71 的映像檔只有套件，手動建置，
  見 [cgu/monitor/v71/README.md](../cgu/monitor/v71/README.md)。
  groupshare / namespace-share controller、webhook 的程式碼由 kustomize 產生的 ConfigMap 掛載，
  改 code 直接 push，Argo CD 同步後 Pod 就會換成新版本。
  **monitor v71 例外**：它的 ConfigMap 名稱固定、沒有雜湊尾碼，同步後 Argo CD 顯示 Synced，但 Pod 仍執行舊程式，
  要手動執行 `kubectl -n cgu rollout restart deploy/node-resource-monitor-v71`。
- **回滾映像檔**：`python3 argocd/set-sim-image.py <原本的名稱>=<舊的映像檔>`，或把該行從 `sim-images.yaml`
  刪掉，改回原本的 Docker Hub 映像檔，然後 `python3 argocd/gen.py` 並 commit。
- **第一次接上叢集**：`kubectl apply -f argocd/root-app.yaml`。之後 Argo CD 的設定都由 git 管理。
- 模擬叢集在 NAT 後面，GitHub 的 webhook 打不進來，所以靠 Argo CD 輪詢，最多約 3 分鐘才會開始同步。

**正式叢集要改由 Argo CD 管理時**，先建立 `clusters/<叢集>.yaml`，並確認這兩個值（漏掉任一個，`gen.py` 會直接停止）：

- `gpuAffinity`：抄該叢集 `env.ini` 的 `JWA_GPU_AFFINITY`，不含外層引號（含引號或反斜線時 `gen.py` 會停止）。填 `null` 或留白都會用 repo 的預設清單，接管後 Notebook 的 GPU 選單會變，
  而 Argo CD 仍顯示 Synced，不會提醒（2026-12-25 在模擬叢集實測）。
- `skipNamespaces`：**以叢集目前的狀態為準，不要只抄 `env.ini`**（檢查指令見 [docs/README.md](../docs/README.md) 的 `APPLY_SKIP_NAMESPACES`）。
  刻意停用 pullimage 的叢集要填 `[pullimage]`，否則第一次同步會把它重新啟動。2026-12-25 已知 .6（已移除）和 .4（縮成 0）都是。
  要在**第一次同步前**填好；已經由 Argo CD 管理之後才加，原有物件會留著，**已在執行的 pullimage 也會繼續執行，要另外 scale 成 0**；該層會顯示 OutOfSync（prune 是關的），這是預期的。
  這時**不要**照第 5 節手動 prune 或刪除：會連 `pullimage` namespace 一起刪掉。

### 11.1 GitHub Environments：正式叢集的 env.ini（`cgu-deploy.yml` 用）

`env.ini` 不進 git。每個正式叢集是一個 GitHub Environment，`cgu-deploy.yml` 執行時才把它的 Secrets 和
Variables 寫成 `env.ini`，跑完就刪掉。

**目前狀態（2026-12-22，`alfred141/cgu-manifests`）**

| Environment | Secrets | Variables | 保護規則 | Runner |
|---|---|---|---|---|
| `cgu-25` | `MASTER_IP` `QNAP_IP` `QNAP_USERNAME` `QNAP_PASSWORD` | `QNAP_MOUNT` `QNAP_SHARED_NAMESPACE` `QNAP_NFS_DEPLOYMENT` | 無 | 無 |
| `cgu-4` | 同上 | 同上 | 無 | 無 |
| `cgu-6` | 同上 | 同上，另加 `APPLY_SKIP_NAMESPACES` | 無 | 無 |

所以目前還不能執行：缺 self-hosted runner（步驟 3），而且 workflow 不在預設分支上（步驟 0）。
三個 Environment 也都還要新增 Secret `LDAP_ADMIN_PASSWORD`（見下表），沒有它 `apply.sh` 會直接停止。
在這之前，正式環境仍是在各台 master 上手動執行 `./apply.sh`：每台 master 的 `env.ini` 都要先加上
`LDAP_ADMIN_PASSWORD='<正式 LDAP 目前的密碼>'`（單引號，見 `env.ini.example`），各叢集原本的 `env.ini` 都還沒有這一行。
三個 Environment 也還沒有 `JWA_GPU_AFFINITY` 和 `SECURITY_POLICY_ACTION`，`cgu-4` 還沒有 `APPLY_SKIP_NAMESPACES`，執行前要先補（見下表）。

**哪些放 Secret、哪些放 Variable**

| 名稱 | 類型 | 說明 | 原本在 |
|---|---|---|---|
| `MASTER_IP` | Secret | master 的 IP | `env.ini.<叢集>` |
| `QNAP_IP` | Secret | QNAP 的 IP | 同上 |
| `QNAP_USERNAME` | Secret | QNAP 帳號 | 同上 |
| `QNAP_PASSWORD` | Secret | QNAP 密碼 | 同上 |
| `LDAP_ADMIN_PASSWORD` | Secret | LDAP 管理員密碼（`cn=admin,dc=example,dc=org` 和 `cn=config`），`apply.sh` 寫入 Secret `ldap-admin`。**必須是正式 LDAP 目前的密碼**：`apply.sh` 會和叢集上的 `ldap-admin`（或舊的 `openldap`）比對，不同就停止，除非設定 `LDAP_ADMIN_PASSWORD_ROTATE=1`（只在 LDAP 本身已換密碼後使用）。`cgu-deploy.yml` 會用 `%q` 加上 shell 跳脫，但**不能含 `"`、`\` 或控制字元**：Dex 把它不經跳脫地填進 JSON，`apply.sh` 會拒絕這種值 | 以前寫死在 `ldap-helm.yaml` |
| `QNAP_MOUNT` | Variable | NFS 掛載路徑 | `env.ini.<叢集>` |
| `QNAP_SHARED_NAMESPACE` | Variable | 共享區所在的 namespace | 同上 |
| `QNAP_NFS_DEPLOYMENT` | Variable | 該 namespace 裡 NFS provisioner 的 Deployment 名稱 | 同上 |
| `APPLY_SKIP_NAMESPACES` | Variable | apply.sh 要跳過的 namespace，目前只有 `cgu-6` 有。`cgu-4` 的 pullimage 也停用中（2026-12-25），執行前要先補上 | 同上 |
| `JWA_GPU_AFFINITY` | Variable | 建立 Notebook 時可選的 GPU 型號，每個叢集不同。沒設定會用 repo 的預設清單，可能和該叢集的 GPU 不符 | 同上 |
| `SECURITY_POLICY_ACTION` | Variable | Kyverno 安全政策的模式：`Enforce`（沒設定時的預設，違規直接擋下）或 `Audit`（只記錄）。既有叢集第一次執行請先設 `Audit`，看過 PolicyReport 再改 `Enforce`；其他值會讓 `apply.sh` 停止 | 新增 |

Secret 的值設定後就看不到，log 裡也會被遮成 `***`；Variable 的值看得到，所以只放不敏感的設定。

**步驟 0：把 workflow 放上預設分支**

GitHub 只會對**預設分支**（`master`）上的 workflow 顯示「Run workflow」按鈕，`gh workflow run` 也一樣。
`cgu-deploy.yml` 目前只在 `argocd-10-layers`，要先把它合併（或單獨 commit）到 `master`。
執行時再用 `--ref` 選要部署哪個分支的 manifests。

**步驟 1：建立 Environment**

網頁：repo → **Settings → Environments → New environment**，名稱分別填 `cgu-25`、`cgu-4`、`cgu-6`
（要和 `cgu-deploy.yml` 裡的選項、runner 的 label 完全一樣）。

建議同時設定保護規則，避免誤按就部署到正式叢集：

- **Required reviewers**：加上自己或負責人，每次執行要有人按 Approve 才會開始。公開 repo 免費可用。
- **Deployment branches and tags** → Selected branches：只允許 `master`（和 `argocd-10-layers`，如果要從它部署）。

命令列（需要 `gh auth login`，帳號要有 repo 的 admin 權限）：

```
R=alfred141/cgu-manifests
for E in cgu-25 cgu-4 cgu-6; do gh api -X PUT "repos/$R/environments/$E" >/dev/null; done
```

**步驟 2：填入 Secrets 和 Variables**

網頁：Settings → Environments → 點進 `cgu-25` → **Environment secrets → Add secret**，
以及 **Environment variables → Add variable**，依上表逐一新增。三個 Environment 都要做。

命令列：從各叢集自己保存的 `env.ini` 匯入，值不會顯示在畫面上。這些檔案已經不在 git 裡，下面的 `env.ini.<叢集>` 要換成
你手上那份的路徑。在正式 master 上 `git pull` 之前，先把 `env.ini*` 複製到 repo 以外的地方（權限 600），因為合併會刪掉它們：

```
R=alfred141/cgu-manifests
import_env() {   # 用法：import_env <Environment> <env.ini 檔>
  gh secret   set -R "$R" --env "$1" -f <(grep -E '^(MASTER_IP|QNAP_IP|QNAP_USERNAME|QNAP_PASSWORD)=' "$2")
  gh variable set -R "$R" --env "$1" -f <(grep -E '^(QNAP_MOUNT|QNAP_SHARED_NAMESPACE|QNAP_NFS_DEPLOYMENT|APPLY_SKIP_NAMESPACES|JWA_GPU_AFFINITY|SECURITY_POLICY_ACTION)=' "$2")
}
import_env cgu-25 env.ini.25
import_env cgu-4  env.ini.4
import_env cgu-6  env.ini.6
```

- 單獨改一個值：`gh secret set QNAP_PASSWORD -R "$R" --env cgu-25`（會提示輸入，不留在 shell 歷史）。
- `LDAP_ADMIN_PASSWORD` 不在舊的 `env.ini.<叢集>` 裡，每個 Environment 用同樣方式單獨設定：
  `gh secret set LDAP_ADMIN_PASSWORD -R "$R" --env cgu-25`（輸入正式 LDAP 目前的密碼）。
- 確認（只列名稱）：`gh secret list -R "$R" --env cgu-25`、`gh variable list -R "$R" --env cgu-25`。
- ⚠ 舊的 QNAP 密碼還在 git 歷史裡（見 [docs/README.md 的待處理事項](../docs/README.md#待處理事項)）。
  到 QNAP 換密碼後，用上面的指令更新 `QNAP_PASSWORD`，不要再改回 `env.ini` 進 git。

**步驟 3：在每個正式叢集的 master 安裝 self-hosted runner**

`cgu-deploy.yml` 用 `runs-on: [self-hosted, <Environment 名稱>]`，所以每台 master 要有一個 label 等於
Environment 名稱的 runner。

1. 網頁：Settings → **Actions → Runners → New self-hosted runner** → Linux，照畫面上的指令下載並解壓。
2. 設定時加上 label：
   ```
   ./config.sh --url https://github.com/alfred141/cgu-manifests --token <畫面上的 token> \
     --name cgu-25-master --labels cgu-25
   ```
3. 裝成系統服務，開機自動啟動：`sudo ./svc.sh install && sudo ./svc.sh start`
4. 執行 runner 的帳號要能操作該叢集（`kubectl get nodes` 正常），PATH 裡要有 `apply.sh` 用到的
   `kubectl`、`kustomize`、`helm`、`python3`（含 PyYAML）、`openssl`。`apply.sh` 還要掛載 NFS 建立目錄，所以帳號要有
   `mount` 權限（通常是 root），沒有的話會在部署前停止。

公開 repo 用 self-hosted runner 要注意：別人開的 PR 可能讓 workflow 在你的機器上執行程式碼。
到 Settings → Actions → General → **Fork pull request workflows from outside collaborators**，
選 **Require approval for all outside collaborators**。`cgu-deploy.yml` 本身只能手動觸發，需要 repo 的寫入權限。

**步驟 4：執行**

網頁：**Actions → cgu-deploy → Run workflow**，選分支、目標叢集和模式。命令列：

```
gh workflow run cgu-deploy.yml -R alfred141/cgu-manifests --ref master -f environment=cgu-25 -f mode=check
gh run watch -R alfred141/cgu-manifests
```

- 先用 `mode=check`：只跑唯讀的 `cgu/groupshare/scripts/check.sh`，確認 env.ini 的值和 runner 都正常。
- `mode=apply` 會執行整個 `apply.sh`，有變動的元件會重啟。`istio-ingressgateway` 的 Service 只有在類型不是 ClusterIP 時才會刪除重建，
  那時全體使用者會短暫斷線。

---

## 12. 可以再優化的地方

依效益排序。目前 Argo CD 部署本身已經只要約 7 分鐘，剩下的時間大多花在下載映像檔和建 VM。

| # | 項目 | 做法 | 預期效益 | 備註 |
|---|---|---|---|---|
| 1 | ~~映像檔快取~~ | ✅ 已完成並實測：`registry-cache.sh`、`warm-cache.py`，見第 10 節；VM 上沒有映像檔時，從零到全部完成約 9 分鐘（第 7 節） | 全新 VM 不必再從外網下載 Kubeflow 的映像檔，也不會被 Docker Hub 限流 | 防火牆 port 和 linger 要用 root 做一次 |
| 2 | 預先做好的 VM 範本 | 做一個已經裝好 containerd 1.7、kubeadm 1.26.15，也預先下載好映像檔的 qcow2 範本，建 VM 時直接複製 | 建 VM 加 kubeadm init 壓到約 2–3 分鐘，不用重灌 Ubuntu 和跑 apt | 主機專用，不放進 repo |
| 3 | openldap 平行啟動 | 在 `sim-patches.yaml` 把 openldap StatefulSet 的 `podManagementPolicy` 改成 `Parallel` | `cgu-02-auth` 是最慢的一層（144 秒），約可省 1–2 分鐘 | 只在模擬環境，不改 `example/` |
| 4 | 合併互不相依的層 | 06（user-kserve）、07（cgu）、09（nvidia-device-plugin）放到同一個 wave | 約省 40 秒（每次換 wave 要等 10–20 秒） | 會偏離原本的分層順序，效益小 |
| 5a | ~~一個指令從零到好~~ | ✅ 已完成：`~/k8s-vms/sim-up.sh`，見第 10 節 | 重建只要一個指令 | |
| 5b | ~~自動建立測試資料~~ | ✅ 已完成：`sim-seed.sh`，由 `install.sh` 執行，見第 9 節 | 重建後不用手動 `ldapadd` | 測試 Notebook 沒有自動建立：映像檔約 19 GB，開不開由使用者決定 |
| 5c | ~~修掉 OutOfSync 的小狀況~~ | ✅ 已完成：`install.sh` 第 7 步會對 `cgu-root` 做 hard refresh | 裝完時 root app 不再停在過時的 OutOfSync | `--no-wait` 時不做 |

1 和 5 已經完成。2 需要 root 操作 VM 磁碟；3 要改 StatefulSet 不可變更的欄位，必須刪掉重建 openldap；4 效益小。
