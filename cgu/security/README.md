# cgu/security — Kubeflow profile namespace hardening

Applied by `apply.sh` (via `example/kustomization.yaml`) on every cluster. First rolled out on
120.126.23.25 in Dec 2026; the evidence and step-by-step record is in that rollout's notes.

## What is installed

| Piece | Where | What it does |
|---|---|---|
| Kyverno v1.13.0 (chart 3.3.0) | `apply.sh` (helm, only if the cluster has no Kyverno) | Policy engine; admission controller kept at 2 replicas because the policies fail closed |
| `kyverno-read-poddefaults-rbac.yaml` | here | Lets Kyverno read PodDefaults (used by the NFS rule) |
| `kubeflow-profile-baseline` | here | Pods in profile namespaces must meet PSS Baseline; the only exceptions are the `IPC_LOCK` capability and `hostIPC: true` (set by the jupyter-web-app Notebook templates). Also applies to StatefulSet/Deployment/Job (autogen) |
| `kubeflow-profile-volumes` | here | Only configMap/csi/downwardAPI/emptyDir/ephemeral/PVC/projected/secret/nfs volumes; NFS must be `QNAP_IP` and a path approved in the namespace's `groupshare` / `namespace-share` PodDefault (read-only paths must be mounted read-only) |
| `kubeflow-protect-share-poddefaults` | here | Users cannot create/modify/delete the `groupshare` / `namespace-share` PodDefaults |
| `kubeflow-profile-virtualservice-paths` | here | Gateway-bound VirtualServices in a profile namespace may only route `/notebook/<ns>/`, `/pvcviewers/<ns>/`, `/pub/notebook/<ns>/` |
| Istio CNI | `common/istio-1-17/istio-cni/base` + `istio_cni: {enabled: true, chained: true}` in `common/istio-1-17/istio-install/base/install.yaml` | Sidecar traffic redirection is set up by the CNI plugin, so Pods no longer need the privileged `istio-init` (NET_ADMIN/NET_RAW) init container |

The NFS server in `kubeflow-profile-volumes.yaml` and the `validationFailureAction` of all four
policies are rewritten by `apply.sh` from `QNAP_IP` and `SECURITY_POLICY_ACTION` in `env.ini`.

## Rolling out on an existing cluster

1. Set `SECURITY_POLICY_ACTION=Audit` in `env.ini` and run `apply.sh`.
2. Istio CNI only applies to Pods created afterwards. Restart workloads that have a sidecar
   (`kubectl rollout restart deploy -n kubeflow`, `-n knative-serving`, PVC viewers, Notebooks,
   KubeVirt VMs) and check that no Pod still has an `istio-init` init container.
3. After 5–10 minutes check the background scan:
   `kubectl get policyreport -A` / `kubectl get policyreport -n <ns> -o yaml` and fix or accept every
   failure (e.g. Pods with hostPath, privileged, other NFS servers).
4. Set `SECURITY_POLICY_ACTION=Enforce` (or remove the line) and run `apply.sh` again.

On a new cluster step 1 is not needed: nothing runs yet, so Enforce is safe from the start.

## Not covered by the VirtualService rule

Tensorboard (`/tensorboard/<ns>/...`) and KServe InferenceService routes created in profile
namespaces are not in the allowed list; neither is used on the CGU clusters today. Add the prefix
(or exclude the controller's ServiceAccount) before enabling them.

## Rollback

`kubectl patch clusterpolicy <name> --type merge -p '{"spec":{"validationFailureAction":"Audit"}}'`
or `kubectl delete clusterpolicy <name>`.
