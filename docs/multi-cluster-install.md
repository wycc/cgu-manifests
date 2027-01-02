# 不同叢集的安裝流程與設定位置

這份文件說明三件事：用哪種方式安裝、每座叢集不同的設定要寫在哪裡、多一座叢集時要建哪些檔。
讀者需要會用 `kubectl`，不需要先認識這個 repo。

**目前狀態**

| 叢集 | 安裝方式 | 設定放哪裡 |
|---|---|---|
| 正式（`cgu-25`、`cgu-4`、`cgu-6`） | 在 master 上手動執行 `apply.sh` | 該台 master 的 `env.ini`（不進 git） |
| 模擬（`sim`） | Argo CD | `argocd/clusters/sim.yaml` 和它指到的檔案 |

- **正式叢集還沒有交給 Argo CD 管理**，repo 裡也只有模擬環境的叢集檔。第 3 節會寫明還缺什麼。
- GitHub Actions 的 `cgu-deploy` 也是執行 `apply.sh`，只是 `env.ini` 由 GitHub Environment 產生。它還缺 runner 和幾個設定，
  見 [argocd/README.md 第 11.1 節](../argocd/README.md#111-github-environments正式叢集的-envinicgu-deployyml-用)。
- 同一座叢集只用一種方式。兩種混用時，後執行的會蓋掉前一個寫入的設定。

目錄：[1. 先選流程](#1-先選流程)｜[2. 用 apply.sh 安裝](#2-用-applysh-安裝)｜[3. 用 Argo CD 安裝](#3-用-argo-cd-安裝)｜[4. 設定放在哪裡](#4-設定放在哪裡)｜[5. 新增一座叢集](#5-新增一座叢集)｜[6. 安裝後檢查](#6-安裝後檢查)｜[7. 常見錯誤](#7-常見錯誤)

---

## 1. 先選流程

| 情況 | 做法 |
|---|---|
| 正式叢集，已經在用，要更新 | 先做 [docs/README.md 的「切換順序（正式環境）」](README.md#待處理事項)（只有第一次換到這個版本需要），再做 [2.3](#23-更新現有叢集) |
| 正式叢集，全新 | [第 5 節](#5-新增一座叢集)建立設定，再做 [2.2](#22-全新叢集) |
| 模擬叢集 | `bash argocd/install.sh`，見 [argocd/README.md 第 7 節](../argocd/README.md#7-部署一個指令) |
| 正式叢集改用 Argo CD | 還不能直接做，見[第 3 節](#3-用-argo-cd-安裝) |

全新叢集和現有叢集的差別：

| 項目 | 全新叢集 | 現有叢集 |
|---|---|---|
| `LDAP_ADMIN_PASSWORD` | 第一次啟動時寫進 LDAP。要用的密碼請先問負責人 | 必須等於 LDAP 目前的密碼，不同時 `apply.sh` 會停止 |
| `SECURITY_POLICY_ACTION` | 可以直接用預設的 `Enforce` | 還沒有安全政策的叢集，第一次要設 `Audit` |
| pullimage | `cgu/daemonset_watcher/deployment.yaml` 的映像還是有問題的 `V1.0.0` 時，**第一次就要設** `APPLY_SKIP_NAMESPACES=pullimage`，否則會啟動它。換成較新的版本後，不想預先下載 Notebook 映像的叢集才要設 | 份數是 0 或已移除的叢集要設，見 [cgu/daemonset_watcher](../cgu/daemonset_watcher/README.md) |
| PVC、費率、公告、`qnap-config` | 建立新的 | 已存在的不會被 manifest 蓋掉（`preserve_live_state.py`）；`qnap-config` 會在最後用 `env.ini` 的值更新 |
| 影響 | 沒有使用者 | 有變動的元件會重啟；`istio-ingressgateway` 的類型不是 ClusterIP 時會重建，全體使用者短暫斷線。要安排維護時間 |

---

## 2. 用 apply.sh 安裝

### 2.1 安裝前確認

在該叢集的 **master** 上，以能執行 `mount` 的帳號（通常是 root）操作：

- [ ] `kubectl config current-context` 和 `kubectl get nodes` 是要安裝的那座叢集。**`apply.sh` 不會檢查連到哪座叢集。**
- [ ] Kubernetes 是 1.26（實測過 1.26.15；上游 Kubeflow 也只支援到 1.26）。
- [ ] 有這些指令：`kubectl`、`kustomize`（CI 用 v5.4.2）、`helm`、`python3` 和 PyYAML、`openssl`、`showmount` 和 NFS 掛載工具（Ubuntu：`nfs-common`）。
- [ ] **所有節點**（不只 master）都裝好 NFS 掛載工具（Ubuntu：`nfs-common`），連得到 NAS，而且 NAS 允許它們以可寫入的方式掛載 `QNAP_MOUNT`。
      NFS 是由 Pod 所在的節點掛載，`apply.sh` 只會檢查執行它的那一台。
- [ ] master 連得到外部網路：`helm` 要下載 NVIDIA device plugin，叢集沒有 Kyverno 時還要下載 Kyverno。所有節點也要能下載映像檔。
- [ ] `hostname -s` 和 `kubectl get nodes` 裡的 master 名稱相同（`apply.sh` 用它設定 taint）。

`apply.sh` **不會安裝**下面這些，全新叢集要先裝好：

| 要先有 | 原因 |
|---|---|
| NFS provisioner（nfs-subdir-external-provisioner），放在 `QNAP_SHARED_NAMESPACE` | 提供儲存空間。Deployment 名稱要填進 `QNAP_NFS_DEPLOYMENT` |
| StorageClass `nfs-client`，而且是預設的 StorageClass | 登入元件的 PVC 直接指定 `nfs-client`；LDAP、backend、Katib 的 PVC 用預設的 |
| namespace `cgu`：`kubectl create namespace cgu` | 監控和 Notebook 對外存取元件放在這裡，repo 裡沒有定義它 |
| kube-prometheus-stack：release 名稱 `kube-prom-stack`，裝在 namespace `prometheus` | `cgu/monitor` 有 ServiceMonitor 和 PrometheusRule，缺少 CRD 時 `apply.sh` 重試 15 次後會回報失敗。裝在別的 namespace 時 `apply.sh` **不會報錯**，但 monitor 重啟後接不回累積費用，計費設定腳本也找不到 Prometheus |
| GPU 節點的 NVIDIA 驅動程式與 container runtime 設定 | device plugin 需要 |

### 2.2 全新叢集

```bash
git clone -b cgu-2.0-2026H3-Lance https://github.com/wycc/cgu-manifests.git && cd cgu-manifests
git branch --show-current    # cgu-2.0-2026H3-Lance
ls apply.sh env.ini.example docs/multi-cluster-install.md   # 三個都要在
cp env.ini.example env.ini && chmod 600 env.ini
vi env.ini                   # 依第 4.1 節填寫
./apply.sh 2>&1 | tee ~/apply-$(date +%Y%m%d-%H%M).log; echo "結果：${PIPESTATUS[0]}"   # 0 = 成功
kubectl -n kubeflow rollout restart deploy/qnap-controller
bash cgu/monitor/v71/apply-prometheus-settings.sh   # 先看下面的說明
```

- **一定要用 `-b` 指定分支**：預設分支 `master` 沒有 `apply.sh`。正式環境的部署分支是 `cgu-2.0-2026H3-Lance`；之後如果換了，以負責人說的為準。
  `ls` 找不到檔案時，表示分支不對，或這個版本還沒合併進去，先不要繼續。
- 所有指令都要在 repo 的根目錄執行，因為程式用相對路徑找 `env.ini` 和 YAML。
- 重啟 `qnap-controller` 是必要的：它只在啟動時讀 QNAP 帳密，而第一次安裝時它比帳密早啟動。
- 最後一行設定管理網頁計費要用的 Prometheus：NodePort 32049、資料保留 360 天。`apply.sh` 不會做這件事。
  Prometheus 沒有 PVC 時，腳本設好 NodePort 後會停下來，因為**改保留天數會清掉 Prometheus 的所有歷史資料**。只有剛裝好、還沒有資料要保留的叢集，
  才可以加上 `CONFIRM_DATA_LOSS=yes` 再執行一次。**已經在用的叢集不要加**，先看 [monitor 的說明](../cgu/monitor/v71/README.md#部署)。
- 接著做[第 6 節](#6-安裝後檢查)的檢查。

### 2.3 更新現有叢集

```bash
cd <cgu-manifests>
kubectl config current-context && kubectl get nodes   # 確認是要更新的那座叢集
git branch --show-current                             # 確認是這座叢集要用的分支
install -m 600 env.ini ~/env.ini.backup-$(date +%Y%m%d-%H%M)   # 放在 repo 以外
git status --short                                    # 看本機改了哪些檔
git pull --ff-only && git log -1 --oneline
```

**`git pull` 有錯誤就停在這裡**，否則接下來執行的會是舊版 `apply.sh`。照下面的說明處理，成功後才繼續。

再確認 `env.ini` 還在、權限是 600，`APPLY_SKIP_NAMESPACES` 和 `SECURITY_POLICY_ACTION` 正確，而且已在維護時間內：

```bash
ls -l env.ini
( source ./env.ini; echo "skip=[$APPLY_SKIP_NAMESPACES] policy=[$SECURITY_POLICY_ACTION]" )   # policy 空白 = Enforce
```

都正確才執行：

```bash
./apply.sh 2>&1 | tee ~/apply-$(date +%Y%m%d-%H%M).log; echo "結果：${PIPESTATUS[0]}"   # 0 = 成功
```

- `apply.sh` 每次都會把 `env.ini` 的值寫進 repo 裡的幾個 YAML（[4.4](#44-applysh-會改寫的檔案)），所以 `git status` 看到它們有變動是正常的。
  **不要 commit**。`git pull` 因此被擋下時，先用 `git diff` 確認只有這些值不同，再用 `git checkout -- <檔案>` 還原。
- **直接在叢集上改過的值會被改回 git 的值**，例如手動調過的份數、映像、環境變數。只有 `preserve_live_state.py` 列出的項目會保留。
  執行前先確認沒有人靠手動修改維持運作。
- 只想更新一個元件時，不必跑整個 `apply.sh`，看該元件的 README，例如 [GroupShare](../cgu/groupshare/README.md#部署)、[monitor](../cgu/monitor/v71/README.md#部署)。
- 只換 QNAP 帳密：改 `env.ini` 後執行 `./qnap.sh`，再執行 `kubectl -n kubeflow rollout restart deploy/qnap-controller`。

### 2.4 apply.sh 做了什麼

1. 檢查 `env.ini` 存在、讀得到、不是 Windows 換行格式、沒有語法錯誤、必填值都有，LDAP 密碼和叢集一致，pullimage 沒有被停用。**任何一項不符就停止，不做任何變更。**
2. 用 `env.ini` 改寫 repo 裡的 YAML（只改本機檔案）。
3. 在 NAS 建立共享目錄，在叢集建立 GroupShare 憑證和 LDAP 密碼的 Secret。
4. 沒有 Kyverno 就安裝。
5. 套用 `example/kustomization.yaml` 列出的所有元件，失敗會重試，最多 15 次。
6. 設定對外 IP、master taint、NVIDIA device plugin、QNAP 帳密。
7. 執行唯讀檢查。有步驟失敗時，最後會印出 `Steps that failed:`，並回傳非 0。

修正問題後可以重新執行 `apply.sh`。

---

## 3. 用 Argo CD 安裝

目前**只有模擬叢集**能照文件完成。步驟、檔案說明和實測紀錄都在 [argocd/README.md](../argocd/README.md)，這裡只說明多座叢集的部分。

運作方式：`argocd/gen.py` 讀 `argocd/clusters/<名稱>.yaml`，產生該叢集的 Application；叢集裡的 Argo CD 再從 git 同步。
它不讀 `env.ini`，也不執行 `apply.sh`。

每座叢集要有**自己的 Argo CD**：不同叢集產生的 Application 名稱相同（`cgu-root`、`cgu-00-cert-manager` 等），放在同一個 Argo CD 會互相覆蓋。

### 正式叢集還缺什麼

| 缺少的部分 | 說明 |
|---|---|
| 叢集檔 | 還沒建立。repo 是公開的，要先決定正式環境的位址能不能放進來 |
| 安裝腳本 | `install.sh`、`sim-nfs.sh`、`sim-ldap-secret.sh` 只接受模擬叢集。正式叢集的 argocd-cm 設定、NFS 目錄、Secret `ldap-admin` 都要另外處理 |
| Argo CD 版本 | 模擬環境用的 v2.12.13 有已知漏洞，不能用在正式環境，見 [argocd/README.md 開頭](../argocd/README.md) |
| 安全政策模式 | 叢集檔沒有對應 `SECURITY_POLICY_ACTION` 的欄位，目前固定是 git 裡的 `Enforce`，要改就得寫 patch |
| 對外 IP | 沒有對應 `MASTER_IP` 的欄位，`istio-ingressgateway` 的 externalIPs 要自己設定 |
| QNAP 帳密 | 不能寫進公開的 patch。Argo CD 設定成不比對 `qnap-config` 的內容，所以照設計可以在同步後用 `qnap.sh`（需要 `env.ini`）寫入，但沒有實測過 |
| 接管現有叢集 | 只在模擬叢集測過從空叢集安裝和升級，**沒有測過接管 `apply.sh` 裝好的叢集** |

在這些完成之前，正式叢集請用 `apply.sh`。`apply.sh` 的每一步在 Argo CD 下由誰做，見
[argocd/README.md 第 2 節](../argocd/README.md#2-applysh-的每一步在這裡怎麼處理)。

---

## 4. 設定放在哪裡

同一個值在不同安裝方式下的位置：

| 設定 | 手動執行 `apply.sh` | `cgu-deploy`（GitHub Actions） | Argo CD |
|---|---|---|---|
| 對外 IP | `env.ini`：`MASTER_IP` | Secret `MASTER_IP` | 沒有欄位 |
| NAS 位址和路徑 | `env.ini`：`QNAP_IP`、`QNAP_MOUNT` | Secret `QNAP_IP`、Variable `QNAP_MOUNT` | **patch 檔**（見 [4.3](#43-argo-cd-的叢集檔)） |
| QNAP 帳密 | `env.ini`：`QNAP_USERNAME`、`QNAP_PASSWORD` | 同名 Secret | 模擬環境用 patch 檔放假帳密 |
| 共享區 namespace | `env.ini`：`QNAP_SHARED_NAMESPACE` | 同名 Variable | `storage.sharedNamespace`，不是 `kf-storage` 時還要加 patch |
| NFS provisioner 名稱 | `env.ini`：`QNAP_NFS_DEPLOYMENT` | 同名 Variable | 預設名稱不同時要加 patch |
| LDAP 管理員密碼 | `env.ini`：`LDAP_ADMIN_PASSWORD` | 同名 Secret | 叢集上的 Secret `ldap-admin`，不進 git |
| 不安裝的 namespace | `env.ini`：`APPLY_SKIP_NAMESPACES` | 同名 Variable | `skipNamespaces` |
| GPU 選單 | `env.ini`：`JWA_GPU_AFFINITY` | 同名 Variable | `gpuAffinity` |
| 安全政策模式 | `env.ini`：`SECURITY_POLICY_ACTION` | 同名 Variable | 沒有欄位，要加 patch |

### 4.1 env.ini

範本是 [env.ini.example](../env.ini.example)。複製成 repo 根目錄的 `env.ini`，權限設 600。`.gitignore` 已排除它，不要用 `git add -f` 加回去。

| 名稱 | 必填 | 內容 | 誰會讀 | 改了會影響什麼 |
|---|---|---|---|---|
| `MASTER_IP` | 是 | 使用者連進來的 IP，通常是 master，例如 `192.0.2.10` | `apply.sh` | `istio-ingressgateway` 的 externalIPs，也就是 Kubeflow 網頁的入口（port 12345）。主機上的 nginx 要一起改 |
| `QNAP_IP` | 是 | NAS 的 IP，例如 `192.0.2.20` | `apply.sh`、`qnap.sh`、`addqnap.py`、`check.sh` | GroupShare、NamespaceShare、LDAP backend 的 NFS 位址，安全政策允許的 NFS 位址，QNAP 登入位址。新啟動的 Notebook 才會用新位址 |
| `QNAP_USERNAME`、`QNAP_PASSWORD` | 是 | QNAP 帳號、密碼 | `apply.sh`、`qnap.sh`、`addqnap.py` | `kubeflow/qnap-config` 和每個使用者 namespace 的 Secret `qnap`，複製 Notebook 範本時用它登入 |
| `QNAP_MOUNT` | 是 | NFS 共享路徑，例如 `/share/shared` | `apply.sh`、`qnap.sh`（只檢查有沒有填）、`check.sh` | 群組共享的根目錄；namespace 共享用它底下的 `_namespaces`。換路徑**不會搬移**原本的檔案 |
| `QNAP_SHARED_NAMESPACE` | 是 | NFS provisioner 所在的 namespace，例如 `kf-storage`，要先存在 | `apply.sh`、`check.sh` | 兩個共享 controller 的 NFS 設定 ConfigMap 放在這裡 |
| `QNAP_NFS_DEPLOYMENT` | 是 | 上面那個 namespace 裡 NFS provisioner 的 Deployment 名稱 | `apply.sh`、`check.sh`（只顯示） | 兩個共享 controller 的備用來源：ConfigMap 沒有 NFS 值時才讀它 |
| `LDAP_ADMIN_PASSWORD` | 是 | LDAP 管理員密碼，用單引號包起來。不能有 `"`、`\` 或控制字元 | `apply.sh` | Secret `ldap-admin`（`default` 和 `auth`），LDAP 和 Dex 登入都用它。只改這裡不會改到 LDAP 裡的密碼 |
| `APPLY_SKIP_NAMESPACES` | 否 | 不安裝的 namespace，用逗號分隔，例如 `pullimage` | `apply.sh`、`preserve_live_state.py`、`cgu/post_install_check.sh` | 這些 namespace 的物件不會被套用，原有的也不會被刪除 |
| `JWA_GPU_AFFINITY` | 否 | 建立 Notebook 時的 GPU 選單，格式見範本，用雙引號包起來 | `apply.sh`、`preserve_live_state.py` | 沒設定時用 repo 的預設清單，可能和該叢集的 GPU 不符。值要等於節點的標籤 `nvidia.com/gpu.product` |
| `SECURITY_POLICY_ACTION` | 否 | `Enforce`（預設，擋下違規）或 `Audit`（只記錄） | `apply.sh` | `cgu/security` 的四個政策，見 [cgu/security](../cgu/security/README.md#rolling-out-on-an-existing-cluster) |

表中的 `check.sh` 是 `cgu/groupshare/scripts/check.sh`。

填寫規則：

- `=` 兩側不能有空格。
- `QNAP_IP`、`QNAP_USERNAME`、`QNAP_PASSWORD` **不要加引號**，值裡也不能有空格、`=`、`$`、`&` 等 shell 特殊字元：
  `addqnap.py` 是逐行讀文字，引號會被當成密碼的一部分，第二個 `=` 之後會被截掉。
- 這兩個值**不要寫進 `env.ini`**，只在需要的那一次加在指令前面：`LDAP_ADMIN_PASSWORD_ROTATE=1`（LDAP 本身已經換過密碼）、
  `APPLY_START_PULLIMAGE=1`（刻意重新啟動 pullimage）。

### 4.2 GitHub Environments

每座正式叢集一個 Environment：`cgu-25`、`cgu-4`、`cgu-6`。名稱和 `env.ini` 的鍵相同，`.github/workflows/cgu-deploy.yml` 執行時寫成 `env.ini`，
結束後刪除。

- **Secrets**：`MASTER_IP`、`QNAP_IP`、`QNAP_USERNAME`、`QNAP_PASSWORD`、`LDAP_ADMIN_PASSWORD`
- **Variables**：`QNAP_MOUNT`、`QNAP_SHARED_NAMESPACE`、`QNAP_NFS_DEPLOYMENT`、`APPLY_SKIP_NAMESPACES`、`JWA_GPU_AFFINITY`、`SECURITY_POLICY_ACTION`

建立方式、目前缺哪些值和 runner 的設定，見 [argocd/README.md 第 11.1 節](../argocd/README.md#111-github-environments正式叢集的-envinicgu-deployyml-用)。
改 GitHub 上的值不會影響 master 上手動使用的 `env.ini`，兩邊要一起改。

### 4.3 Argo CD 的叢集檔

`argocd/clusters/<名稱>.yaml`，由 `argocd/gen.py` 和 `argocd/verify.py` 讀取。**每個欄位都要寫**，少一個就會停止。
改完要重新執行 `gen.py` 並 commit 產生的檔案，才會生效。

| 欄位 | 內容 | 改了會影響什麼 |
|---|---|---|
| `name` | 叢集名稱，要和檔名相同 | 不同就停止 |
| `repo`、`revision` | Argo CD 讀取的 repo 和分支 | 部署的來源。推到這個分支就會自動部署 |
| `project`、`projectDescription` | AppProject 的名稱和說明 | Argo CD 裡的分組和權限範圍 |
| `destinationServer` | 要部署的叢集，Argo CD 裝在同一座叢集時是 `https://kubernetes.default.svc` | 部署到哪裡 |
| `outDir` | 產生檔的目錄（相對於 `argocd/`） | **每座叢集要不同**：`gen.py` 會先清空這個目錄 |
| `rootApp` | root Application 的檔名（相對於 `argocd/`） | 每座叢集要不同，否則會互相覆蓋 |
| `patches` | 該叢集的 patch 檔（相對於 `argocd/`） | NFS 位址等實際的值，見下方 |
| `images` | 該叢集的映像檔覆寫檔（相對於 `argocd/`），沒有覆寫時內容是 `[]` | 換掉指定的映像檔 |
| `gpuAffinity` | 等於 `JWA_GPU_AFFINITY`，`null` 表示用 repo 預設 | GPU 選單 |
| `skipNamespaces` | 等於 `APPLY_SKIP_NAMESPACES`，但目前只支援 `[pullimage]`；沒有時寫 `[]`。**`cgu/daemonset_watcher/deployment.yaml` 還是 `V1.0.0` 時必須填 `[pullimage]`** | 不放進 Application。`sim.yaml` 寫 `[]`，是因為 `sim-patches.yaml` 另外把份數改成 0 |
| `storage.nfsServer`、`storage.nfsPath`、`storage.provisioner` | 等於 `QNAP_IP`、`QNAP_MOUNT`、`QNAP_NFS_DEPLOYMENT` | **只有 `deployProvisioner: true` 時才有作用**，只改這裡不會改到 GroupShare 等元件 |
| `storage.sharedNamespace` | 等於 `QNAP_SHARED_NAMESPACE` | `cgu-08-cgu-storage` 和 NFS provisioner 的目標 namespace |
| `storage.deployProvisioner` | 是否由 Argo CD 安裝 NFS provisioner | 模擬叢集是 `true`；已經有 provisioner 的叢集填 `false` |

**patch 檔**用元件目錄分組，格式見 [argocd/sim-patches.yaml](../argocd/sim-patches.yaml)。其他叢集至少要有：

| 元件目錄 | 要改的值 |
|---|---|
| `common/dex/overlays/ldap-backend` | Deployment `backend-deployment` 的 volume `groupshare-storage`：NFS 位址、路徑 |
| `cgu/groupshare` | ConfigMap `groupshare-nfs-defaults`：`NFS_SERVER`、`NFS_PATH` |
| `cgu/namespace_share` | ConfigMap `namespace-share-nfs-defaults`：`NFS_SERVER`、`NFS_PATH`（路徑後面加 `/_namespaces`） |
| `cgu/security` | ClusterPolicy `kubeflow-profile-volumes` 允許的 NFS 位址 |

- 共享區不是 `kf-storage`，或 provisioner 不叫 `nfs-subdir-external-provisioner` 時，還要改上面兩個 ConfigMap 的 namespace，以及兩個 controller Deployment 的
  `NFS_NAMESPACE`、`NFS_DEPLOYMENT`。
- 不要直接複製 `sim-patches.yaml`：標示 `SIM-ONLY` 的段落和假的 QNAP 帳密只給模擬環境用。

### 4.4 apply.sh 會改寫的檔案

這些檔案在 git 裡有預設值，`apply.sh` 執行時換成 `env.ini` 的值：

| 檔案 | 改寫的值 |
|---|---|
| `cgu/groupshare/deploy/controller-configmap.yaml`、`cgu/namespace_share/deploy/controller-configmap.yaml` | namespace、`NFS_SERVER`、`NFS_PATH` |
| `cgu/groupshare/deploy/controller-deployment.yaml`、`cgu/namespace_share/deploy/controller-deployment.yaml` | `NFS_NAMESPACE`、`NFS_DEPLOYMENT` |
| `common/dex/overlays/ldap-backend/full-stack-deployment.yaml` | `groupshare-storage` 的 NFS 位址、路徑 |
| `cgu/security/kubeflow-profile-volumes.yaml` | 允許的 NFS 位址 |
| `cgu/security/kubeflow-profile-*.yaml`、`cgu/security/kubeflow-protect-*.yaml` | `validationFailureAction` |

⚠ git 裡的預設值是**某一座正式叢集的 NAS**。在另一座叢集上還沒跑過 `apply.sh` 就直接 `kubectl apply -k cgu/groupshare`，會指到別座叢集的 NAS。

### 4.5 寫死在 repo 裡、沒有對應設定的值

這些值目前每座叢集都一樣。新叢集要不同的值時，得改 YAML，而且會影響所有用同一個分支的叢集：

| 值 | 位置 | 說明 |
|---|---|---|
| 複製 Notebook 範本時用的 NFS 位址、路徑 | `apps/jupyter/jupyter-web-app/upstream/base/configs/sample_pv.yaml` | 指向另一台正式 NFS。程式實際讀的是映像檔內建的同名檔，只改這個 YAML 沒有用；模擬環境的做法見 `argocd/sim-patches.yaml` |
| StorageClass `nfs-client` | `example/kustomization.yaml`、`argocd/gen.py`、`apps/jupyter/jupyter-web-app/upstream/base/configs/` 的 `sample_pv.yaml` 和 `sample_pvc.yaml` | 叢集的 StorageClass 要用這個名稱 |
| Notebook 映像清單、預設 CPU 和記憶體、預設 GPU 選單 | `apps/jupyter/jupyter-web-app/upstream/base/configs/spawner_ui_config.yaml` | 只有 GPU 選單可以用 `JWA_GPU_AFFINITY` 覆寫 |
| GPU 共用數（MPS，一張當 3 張） | `mps.config`、`nomps.config` | 兩種安裝方式共用 |
| 網頁入口 port 12345 | `common/istio-1-17/istio-install/base/install.yaml` | 主機 nginx 要指到 `MASTER_IP:12345` |
| NodePort 31190（LDAP backend）、30071（monitor） | `common/dex/overlays/ldap-backend/full-stack-deployment.yaml`、`cgu/monitor/v71/prom_v2.yaml` | 不能被其他服務占用 |
| Prometheus 的 namespace `prometheus` 和 NodePort 32049 | `cgu/monitor/v71/prom_v2.yaml`、`cgu/monitor/v71/apply-prometheus-settings.sh` | 前者用來接續累積費用，後者給管理網頁計費用。32049 不能被其他服務占用 |
| LDAP 網域 `dc=example,dc=org` 和服務位址 | `common/dex/overlays/ldap/params.env` | 要和 `common/dex/overlays/ldap-server/ldap-helm.yaml` 一致 |
| 預設使用者和 Profile | `common/user-namespace/base/params.env` | |
| 可略過 Notebook 對外限制的帳號 | `cgu/notebook-external-access-controller/manager/manager.yaml` 的 `--admin-users` | |
| CPU、GPU 費率的初始值 | `cgu/monitor/v71/monitor-config.yaml`、`cgu/monitor/v71/prom_v2.yaml` | 安裝後由管理網頁修改，不會被 `apply.sh` 蓋掉 |

### 4.6 主機上的設定（不在 Kubernetes 裡）

對外網址、HTTPS 憑證和上傳大小限制，設定在主機的 nginx，`apply.sh` 和 Argo CD 都不會碰。
[docs/host-config](host-config/README-transfer-timeouts.md) 有一份 .6 的副本和說明。新叢集不要直接複製，
`server_name`、憑證路徑和 `proxy_pass` 都要換成自己的。

---

## 5. 新增一座叢集

下面用 `cgu-new` 當例子。

**A. 用 apply.sh（目前正式叢集的做法）**

1. 準備 [2.1](#21-安裝前確認) 列出的前置元件和 NAS 共享目錄。
2. 在 master 上 clone repo，**要指定部署分支**（[2.2](#22-全新叢集)），從範本建立 `env.ini`，依 [4.1](#41-envini) 填寫。**repo 裡不用新增檔案。**
3. 對照 [4.5](#45-寫死在-repo-裡沒有對應設定的值)，確認寫死的值適用。
4. 執行 [2.2](#22-全新叢集)，再做[第 6 節](#6-安裝後檢查)的檢查。
5. 設定主機的 nginx（[4.6](#46-主機上的設定不在-kubernetes-裡)）。
6. 把 `env.ini` 備份到 repo 以外、有權限控管的地方。

**B. 另外要用 GitHub Actions 執行時**

1. 先確認 `cgu-deploy.yml` 已經在 GitHub 的預設分支上，否則不會出現執行按鈕，見
   [argocd/README.md 第 11.1 節](../argocd/README.md#111-github-environments正式叢集的-envinicgu-deployyml-用)的步驟 0。
2. 建立 GitHub Environment `cgu-new`，填入 [4.2](#42-github-environments) 的 Secrets 和 Variables。
3. 在 `.github/workflows/cgu-deploy.yml` 的 `environment` 選項加上 `cgu-new`。
4. 在 master 安裝 runner，label 設 `cgu-new`。
5. 先用 `mode=check` 執行一次，再用 `apply`。

**C. 要用 Argo CD 時**（正式叢集要先補齊[第 3 節](#正式叢集還缺什麼)）

1. 新增 `argocd/clusters/cgu-new.yaml`：從 `sim.yaml` 複製，每個欄位都要改或確認。`outDir`、`rootApp`、`patches`、`images` 都換成新檔名，
   `deployProvisioner` 改成 `false`。**`skipNamespaces` 改成 `[pullimage]`**：照抄 `[]` 會在推送後啟動有問題的 pullimage `V1.0.0`（映像換新版後才可以寫 `[]`）。
2. 新增它指到的 patch 檔，以及內容是 `[]` 的映像檔覆寫檔。叢集沒有 LoadBalancer 或 Ingress controller 時，`pod-killer-service` 和 `openldap-` 開頭的 Ingress
   拿不到位址，Argo CD 會一直顯示 Progressing；做法參考 `sim-patches.yaml` 的同名段落。
3. 產生並檢查，結果要是 `RESULT: OK`：

   ```bash
   python3 argocd/gen.py --cluster cgu-new
   python3 argocd/verify.py --cluster cgu-new .    # 需要 kustomize v5.4.2，不連叢集
   ```
4. 把 `argocd/` 裡新增的檔案一起 commit。CI 會自動檢查 `argocd/clusters/` 裡的每座叢集，不用改 `ci.yml`。

   ⚠ repo 是公開的，commit 前確認沒有帳密，位址也已經同意公開。`verify.py` 不會替模擬環境以外的叢集檢查位址。

---

## 6. 安裝後檢查

先看 `apply.sh` 的最後幾行：沒有 `Steps that failed:`，而且顯示「結果：0」。下面都是唯讀指令：

```bash
kubectl get nodes                                               # 全部 Ready
kubectl get pods -A | grep -vE 'Running|Completed'              # 應該只剩標題，或剛啟動的 Pod
kubectl get pods -A | awk '$4=="Running"{split($3,r,"/"); if (r[1]!=r[2]) print}'   # Running 但沒有就緒的 Pod，應該沒有
kubectl get storageclass                                        # nfs-client 標示 (default)
kubectl -n istio-system get svc istio-ingressgateway            # EXTERNAL-IP 是 MASTER_IP
kubectl get clusterpolicy                                       # 四個 kubeflow- 開頭的政策
kubectl -n pullimage get deploy pullimage                       # 設了跳過的新叢集應該是 NotFound
sudo bash cgu/groupshare/scripts/check.sh env.ini               # 不應該出現 !!
( source ./env.ini; export APPLY_SKIP_NAMESPACES; bash cgu/post_install_check.sh sidecars )   # 顯示 sidecars: ok
```

**全新叢集要先建立登入帳號。** 登入只用 LDAP，`apply.sh` 不會建立帳號。目前 repo 沒有給正式叢集用的建立步驟，**請先問負責人**由誰建立、用什麼工具。
`argocd/sim-seed.sh` 只給模擬叢集用，會拒絕其他叢集。帳號要符合：

- 放在 `ou=users,dc=example,dc=org`，類型是 `inetOrgPerson`，登入時輸入的帳號是 `cn`。
- 有 `mail`，而且等於 Profile 的 owner。安裝時建立的 Profile `kubeflow-user-example-com`，owner 是 `common/user-namespace/base/params.env` 的 `user`；
  `mail` 不同的人登入後看不到這個 namespace。
- LDAP 裡要有 `ou=Groups,dc=example,dc=org`，Dex 登入時會查詢它。

最後用瀏覽器登入，開一個 Notebook，確認家目錄和共享資料夾可以讀寫，GPU 選單符合這座叢集。
元件各自的檢查方式在 [docs/README.md](README.md#其他-cgu-元件) 列出的 README。

Argo CD 安裝的叢集改看 `kubectl -n argocd get applications`，全部要是 Synced / Healthy；缺少 Istio sidecar 在那裡看不出來，仍要執行 `cgu/post_install_check.sh`。

---

## 7. 常見錯誤

| 訊息或現象 | 原因 | 處理 |
|---|---|---|
| `env.ini not found in …` | 沒有建立，或不在 repo 根目錄執行 | 到 repo 根目錄。新叢集從範本建立；現有叢集放回原本的備份 |
| `env.ini is a directory or not readable by …` | 權限不足，例如檔案屬於 root | `ls -ld env.ini` 確認後，用有權限的帳號執行 |
| `env.ini has Windows (CRLF) line endings`，或 `check.sh` 顯示「Windows（CRLF）換行格式」 | 用 Windows 編輯器存過檔 | `sed -i --follow-symlinks 's/\r$//' env.ini` 後重新執行 |
| `env.ini cannot be read as shell settings` | 語法錯誤，例如引號沒有成對 | 看上一行 bash 訊息，修正後重新執行 |
| `Please setup the environment variable …` | 必填值空白 | 補上訊息列出的值 |
| `LDAP_ADMIN_PASSWORD in env.ini differs from Secret …` | 和 LDAP 目前的密碼不同，也可能是連到別座叢集 | 先確認 `kubectl config current-context`，再修正 `env.ini`。不要直接加 `LDAP_ADMIN_PASSWORD_ROTATE=1` |
| `pullimage is scaled to 0 on this cluster …` | 這座叢集刻意停用 pullimage | 設 `APPLY_SKIP_NAMESPACES=pullimage` |
| `python3 PyYAML is required` | 缺少套件 | `apt install python3-yaml` |
| `GroupShare prerequisite 'nfs' failed` | 沒有掛載權限、缺少 `nfs-common`，或 NAS 不允許這台主機 | 用 root 執行，確認 `showmount -e <QNAP_IP>` |
| `no matches for kind "ServiceMonitor"` | 沒有安裝 kube-prometheus-stack | 安裝後重新執行 `apply.sh` |
| `namespaces "cgu" not found` | 沒有先建立 namespace | `kubectl create namespace cgu` 後重新執行 |
| `check.sh` 顯示 `!! 缺 namespace 目錄`，Pod 停在 `FailedMount` | 這個使用者 namespace 的共享目錄還沒建立，全新叢集的預設使用者可能會遇到 | 先等 backend 定期對帳（約 10 分鐘），仍然沒有就在 NAS 的 `QNAP_MOUNT/_namespaces/` 底下手動建立同名目錄，權限比照其他目錄 |
| Pod 停在 `FailedMount`，訊息有 `bad option`、`access denied` 或逾時 | 該節點沒有 `nfs-common`、連不到 NAS，或 NAS 不允許該節點 | 用 `kubectl get pod -o wide` 找出節點，在那台安裝 `nfs-common`，並確認 `showmount -e <QNAP_IP>` 和 NAS 的允許清單 |
| `git clone` 後沒有 `apply.sh` | 拿到預設分支 `master` | 改用部署分支，見 [2.2](#22-全新叢集) |
| PVC 一直是 `Pending` | 沒有 `nfs-client`，或它不是預設的 StorageClass | 檢查 provisioner 和 `kubectl get storageclass` |
| Notebook 沒有正確的 GPU 可選 | `JWA_GPU_AFFINITY` 沒設，或值和節點標籤不同 | `kubectl get nodes -L nvidia.com/gpu.product` 對照後修正，重新執行 `apply.sh` |
| QNAP 登入失敗 | `env.ini` 的帳密加了引號或有特殊字元，或換密碼後 `qnap-controller` 沒重啟 | 依 [4.1](#41-envini) 的規則修正，執行 `./qnap.sh` 並重啟 `qnap-controller` |
| `clusters/….yaml: missing …` | Argo CD 叢集檔少了欄位 | 補上，`null` 和 `[]` 也要寫出來 |
| CI 顯示 `argocd/ 的產生檔不是最新的` | 改了設定但沒有重新產生 | 執行 `python3 argocd/gen.py --cluster <名稱>`，把結果一起 commit |
