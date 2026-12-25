#!/usr/bin/env python3
"""Generate the Argo CD objects that deploy alfred141/cgu-manifests into one cluster.

Argo CD reads the GitHub repo directly and read-only; nothing here is pushed anywhere.
Everything the simulation needs on top of the repo (NFS target, storage, PVC protection, images
built by CI) is carried by the Application itself (spec.sources[].kustomize.patches / .images).

  python3 gen.py                   -> writes out/*.yaml and root-app.yaml (cluster "sim")
  python3 gen.py --cluster NAME    -> reads clusters/NAME.yaml, writes its outDir/ and rootApp
  kubectl apply -f root-app.yaml   -> once: the root Application then syncs out/ from git
                                      (AppProject + the layer Applications, all auto-synced)

CI (.github/workflows/ci.yml) runs this for every clusters/*.yaml and fails when a committed outDir/ or rootApp
differs from what gen.py writes.

The layers mirror example/kustomization.yaml one-to-one (verify.py checks that the union of all
sources renders the same objects as `kustomize build example`, apart from the simulation patches).
"""
import argparse, os, sys, yaml

HERE = os.path.dirname(os.path.abspath(__file__))

# Per-cluster values (clusters/<name>.yaml); set by load_cluster() before anything is generated.
CLUSTER_KEYS = ["name", "repo", "revision", "project", "projectDescription", "destinationServer",
                "outDir", "rootApp", "patches", "images", "gpuAffinity", "skipNamespaces", "storage"]
STORAGE_KEYS = ["nfsServer", "nfsPath", "sharedNamespace", "provisioner", "deployProvisioner"]
REPO = REVISION = PROJECT = PROJECT_DESCRIPTION = DEST_SERVER = OUT_DIR = OUT = ROOT_APP = None
NFS_SERVER = NFS_PATH = SHARED_NAMESPACE = NFS_DEPLOYMENT = DEPLOY_PROVISIONER = None
PATCHES_FILE = IMAGES_FILE = None
GPU_AFFINITY, SKIP_NAMESPACES = None, []

# Namespaces a cluster may leave out (apply.sh: APPLY_SKIP_NAMESPACES) -> the source that holds only that namespace.
SKIPPABLE = {"pullimage": "cgu/daemonset_watcher"}
JWA_SOURCE = "apps/jupyter/jupyter-web-app/upstream/overlays/istio"
JWA_SPAWNER = "../apps/jupyter/jupyter-web-app/upstream/base/configs/spawner_ui_config.yaml"

def load_cluster(name):
    global REPO, REVISION, PROJECT, PROJECT_DESCRIPTION, DEST_SERVER, OUT_DIR, OUT, ROOT_APP
    global NFS_SERVER, NFS_PATH, SHARED_NAMESPACE, NFS_DEPLOYMENT, DEPLOY_PROVISIONER, PATCHES_FILE, IMAGES_FILE
    global GPU_AFFINITY, SKIP_NAMESPACES
    path = os.path.join("clusters", f"{name}.yaml")
    if not os.path.exists(os.path.join(HERE, path)):
        have = sorted(f[:-5] for f in os.listdir(os.path.join(HERE, "clusters")) if f.endswith(".yaml"))
        raise SystemExit(f"no {path}; clusters: {', '.join(have)}")
    c = yaml.safe_load(read(path))
    missing = [k for k in CLUSTER_KEYS if k not in c] + [f"storage.{k}" for k in STORAGE_KEYS if k not in c.get("storage", {})]
    if missing:
        raise SystemExit(f"clusters/{name}.yaml: missing {', '.join(missing)}")
    if c["name"] != name:
        raise SystemExit(f"clusters/{name}.yaml: name is {c['name']!r}, expected {name!r}")
    REPO, REVISION, PROJECT = c["repo"], c["revision"], c["project"]
    PROJECT_DESCRIPTION, DEST_SERVER = c["projectDescription"], c["destinationServer"]
    OUT_DIR, ROOT_APP = c["outDir"], c["rootApp"]
    OUT = os.path.join(HERE, OUT_DIR)
    PATCHES_FILE, IMAGES_FILE = c["patches"], c["images"]
    GPU_AFFINITY, SKIP_NAMESPACES = c["gpuAffinity"], c["skipNamespaces"]
    if GPU_AFFINITY is not None and not (isinstance(GPU_AFFINITY, str) and GPU_AFFINITY.strip()):
        raise SystemExit(f"clusters/{name}.yaml: gpuAffinity must be null or a string like JWA_GPU_AFFINITY in env.ini")
    if GPU_AFFINITY and set(GPU_AFFINITY) & set("'\"\\"):
        raise SystemExit(f"clusters/{name}.yaml: gpuAffinity has a quote or backslash; copy the value as bash reads it from env.ini")
    if not isinstance(SKIP_NAMESPACES, list) or set(SKIP_NAMESPACES) - set(SKIPPABLE):
        raise SystemExit(f"clusters/{name}.yaml: skipNamespaces must be a list of: {', '.join(SKIPPABLE)}")
    s = c["storage"]
    NFS_SERVER, NFS_PATH, SHARED_NAMESPACE = s["nfsServer"], s["nfsPath"], s["sharedNamespace"]
    NFS_DEPLOYMENT, DEPLOY_PROVISIONER = s["provisioner"], s["deployProvisioner"]

def cluster_patches():
    """The cluster file's `patches`, plus the generated GPU patch: {source path: [patch, ...]}. Also used by verify.py."""
    patches = yaml.safe_load(read(PATCHES_FILE)) or {}
    if GPU_AFFINITY:
        patches[JWA_SOURCE] = [jwa_gpu_patch()] + patches.get(JWA_SOURCE, [])
    return patches

def skipped_sources():
    """Source paths left out because of skipNamespaces."""
    return {SKIPPABLE[n] for n in SKIP_NAMESPACES}

def jwa_gpu_patch():
    """The GPU options of this cluster in the Notebook form, computed by the same code as apply.sh."""
    sys.path.insert(0, os.path.dirname(HERE))
    from preserve_live_state import apply_jwa_gpu_affinity, parse_jwa_gpu_affinity
    try:
        options = parse_jwa_gpu_affinity(GPU_AFFINITY)
    except ValueError as e:
        raise SystemExit(f"gpuAffinity: {e}")
    cm = {"kind": "ConfigMap", "metadata": {"namespace": "kubeflow", "name": "jupyter-web-app-config-"},
          "data": {"spawner_ui_config.yaml": read(JWA_SPAWNER)}}
    apply_jwa_gpu_affinity([cm], options)
    return json6902("ConfigMap", "jupyter-web-app-config", [
        {"op": "replace", "path": "/data/spawner_ui_config.yaml", "value": cm["data"]["spawner_ui_config.yaml"]},
    ], namespace="kubeflow")

# example/kustomization.yaml `images:` (global there; given to every kustomize source here)
IMAGES = [
    "gcr.io/kubebuilder/kube-rbac-proxy=quay.io/brancz/kube-rbac-proxy",
    "docker.io/cguaicadmin/ldap_backend:v2611200123",
]

def pvc_keep(name=None):
    """PVCs are created once and never pruned/deleted or updated by Argo CD (apply.sh: create-only)."""
    target = {"kind": "PersistentVolumeClaim"}
    if name:
        target["name"] = name
    return {"target": target, "patch": yaml.safe_dump({
        "apiVersion": "v1", "kind": "PersistentVolumeClaim",
        "metadata": {"name": "any", "annotations": {
            "argocd.argoproj.io/sync-options": "Prune=false,Delete=false"}}})}

def json6902(kind, name, ops, namespace=None):
    t = {"kind": kind, "name": name}
    if namespace:
        t["namespace"] = namespace
    return {"target": t, "patch": yaml.safe_dump(ops)}

# example/kustomization.yaml `patches:` (authservice PVC on NFS, RWX)
AUTHSERVICE_PVC = json6902("PersistentVolumeClaim", "authservice-pvc", [
    {"op": "replace", "path": "/spec/accessModes", "value": ["ReadWriteMany"]},
    {"op": "add", "path": "/spec/storageClassName", "value": "nfs-client"},
])   # no namespace in the target: inside the base, patches run before its `namespace:` transformer

# Cluster patches (the cluster file's `patches`, sim: sim-patches.yaml): what apply.sh does with sed from
# env.ini, pointed at that cluster's storage. See README.md, section "Production references".
SIM_PATCHES = {}   # source path -> [patch, ...]; set in main()

# Cluster image overrides (the cluster file's `images`, sim: sim-images.yaml, written by
# .github/workflows/images.yml). Kept apart from IMAGES so verify.py can still compare with `kustomize build example`.
SIM_IMAGES = []    # set in main()

def src(path, patches=()):
    s = {"repoURL": REPO, "targetRevision": REVISION, "path": path,
         "kustomize": {"images": IMAGES + SIM_IMAGES}}
    p = list(patches) + SIM_PATCHES.get(path, [])
    if p:
        s["kustomize"]["patches"] = p
    return s

LAYERS = [
    # (wave, name, [sources], extra) ; order inside a layer = order in example/kustomization.yaml
    (0, "cert-manager", [
        "common/cert-manager/cert-manager/base",
        "common/cert-manager/kubeflow-issuer/base",
    ], {}),
    (1, "istio", [
        "common/istio-1-17/istio-crds/base",
        "common/istio-1-17/istio-namespace/base",
        "common/istio-1-17/istio-cni/base",
        "common/istio-1-17/istio-install/base",
        "common/istio-1-17/cluster-local-gateway/base",
    ], {"ignoreDifferences": [
        {"group": "admissionregistration.k8s.io", "kind": "ValidatingWebhookConfiguration",
         "name": "istio-validator-istio-system",
         "jqPathExpressions": [".webhooks[]?.failurePolicy"]},
    ]}),
    (2, "auth", [
        ("common/oidc-client/oidc-authservice/base", [AUTHSERVICE_PVC, pvc_keep()]),
        "common/dex/overlays/ldap",
        ("common/dex/overlays/ldap-backend", [pvc_keep()]),
        "common/dex/overlays/ldap-server",
        "common/dex/overlays/pod-killer",
    ], {"ignoreDifferences": [{"kind": "PersistentVolumeClaim", "jsonPointers": ["/spec"]}]}),
    (3, "knative", [
        "common/knative/knative-serving/overlays/gateways",
        "common/knative/knative-eventing/base",
    ], {"ignoreDifferences": [
        {"group": "admissionregistration.k8s.io", "kind": "ValidatingWebhookConfiguration",
         "jqPathExpressions": [".webhooks[]?.rules"]},
        {"group": "admissionregistration.k8s.io", "kind": "MutatingWebhookConfiguration",
         "jqPathExpressions": [".webhooks[]?.rules"]},
    ]}),
    (4, "kubeflow-common", [
        "common/kubeflow-namespace/base",
        "common/kubeflow-roles/base",
        "common/istio-1-17/kubeflow-istio-resources/base",
    ], {}),
    (5, "kubeflow-apps", [
        ("apps/katib/upstream/installs/katib-with-kubeflow", [pvc_keep()]),
        "apps/centraldashboard/upstream/overlays/kserve",
        "apps/admission-webhook/upstream/overlays/cert-manager",
        "apps/jupyter/jupyter-web-app/upstream/overlays/istio",
        "apps/jupyter/notebook-controller/upstream/overlays/kubeflow",
        "apps/profiles/upstream/overlays/kubeflow",
        "apps/pvcviewer-controller/upstream/base",
        "apps/volumes-web-app/upstream/overlays/istio",
        "apps/tensorboard/tensorboard-controller/upstream/overlays/kubeflow",
        "apps/tensorboard/tensorboards-web-app/upstream/overlays/istio",
        "apps/training-operator/upstream/overlays/kubeflow",
    ], {"ignoreDifferences": [
        {"kind": "PersistentVolumeClaim", "jsonPointers": ["/spec"]},
        # create-only in apply.sh: the dashboard announcements are edited on the cluster
        {"kind": "ConfigMap", "name": "kubeflow-announcements", "jsonPointers": ["/data"]},
    ]}),
    (6, "user-kserve", [
        "common/user-namespace/base",
        "contrib/kserve/kserve",
        "contrib/kserve/models-web-app/overlays/kubeflow",
    ], {}),
    (7, "cgu", [
        "cgu/monitor",
        "cgu/qnap-controller",
        "cgu/daemonset_watcher",
        "cgu/notebook-external-access-controller",
    ], {"ignoreDifferences": [
        # apply.sh writes the QNAP credentials into this ConfigMap after deploying; keep cluster values
        {"kind": "ConfigMap", "name": "qnap-config", "jsonPointers": ["/data"]},
        # billing rates are edited from the AI_Centre_Admin web page (create-only in apply.sh)
        {"kind": "ConfigMap", "name": "node-resource-monitor-config", "jsonPointers": ["/data"]},
        {"kind": "ConfigMap", "name": "node-resource-monitor-config-v71", "jsonPointers": ["/data"]},
    ]}),
    (8, "cgu-storage", [
        "cgu/groupshare",
        "cgu/namespace_share",
        # sim addition (not in example/): PreSync hook = `bootstrap.sh secrets` (webhook CA Secrets)
        "argocd/bootstrap/groupshare-ca",
    ], {}),
    (11, "security", ["cgu/security"], {}),
]

def read(p):
    with open(os.path.join(HERE, p)) as f:
        return f.read()

# Destination namespace = where objects without metadata.namespace go (apply.sh: kubectl's "default"),
# and, with CreateNamespace=true, a namespace the repo uses but never defines (cgu, kf-storage).
def dest_namespaces():
    return {"user-kserve": "default", "cgu": "cgu", "cgu-storage": SHARED_NAMESPACE}

def application(wave, name, sources, extra, dest_ns=None):
    dest_ns = dest_ns or dest_namespaces().get(name, "kubeflow")
    app = {
        "apiVersion": "argoproj.io/v1alpha1", "kind": "Application",
        "metadata": {"name": f"cgu-{wave:02d}-{name}", "namespace": "argocd",
                     "labels": {"app.kubernetes.io/part-of": "cgu-kubeflow"},
                     "annotations": {"argocd.argoproj.io/sync-wave": str(wave)}},
        "spec": {
            "project": PROJECT,
            "destination": {"server": DEST_SERVER, "namespace": dest_ns},
            "sources": sources,
            # Auto-sync (CD): every commit on REVISION is applied. prune/selfHeal stay off: objects
            # removed from git are never deleted, and hand edits are not reverted right away; but the
            # next commit re-syncs every OutOfSync layer and resets hand-edited fields that git sets
            # (unless ignoreDifferences covers them). No resources-finalizer: deleting an Application
            # leaves its resources.
            "syncPolicy": {
                "automated": {"prune": False, "selfHeal": False},
                "syncOptions": ["ServerSideApply=true", "SkipDryRunOnMissingResource=true",
                                "RespectIgnoreDifferences=true", "CreateNamespace=true"],
                "retry": {"limit": 10, "backoff": {"duration": "10s", "factor": 2, "maxDuration": "3m"}},
            },
        },
    }
    app["spec"].update(extra)
    return app

def root_app():
    """App of apps: keeps out/ (AppProject + Applications) in sync with git."""
    return {
        "apiVersion": "argoproj.io/v1alpha1", "kind": "Application",
        "metadata": {"name": "cgu-root", "namespace": "argocd",
                     "labels": {"app.kubernetes.io/part-of": "cgu-kubeflow"}},
        "spec": {
            "project": "default",
            "source": {"repoURL": REPO, "targetRevision": REVISION, "path": f"argocd/{OUT_DIR}",
                       "directory": {"include": "*.yaml"}},
            "destination": {"server": DEST_SERVER, "namespace": "argocd"},
            # prune off: removing a file from out/ does not delete that Application.
            "syncPolicy": {
                "automated": {"prune": False, "selfHeal": True},
                "retry": {"limit": 10, "backoff": {"duration": "10s", "factor": 2, "maxDuration": "3m"}},
            },
        },
    }

def main():
    global SIM_PATCHES, SIM_IMAGES
    ap = argparse.ArgumentParser(description="write the Argo CD objects for one cluster")
    ap.add_argument("--cluster", default="sim", help="clusters/<name>.yaml (default: sim)")
    load_cluster(ap.parse_args().cluster)
    SIM_PATCHES = cluster_patches()
    SIM_IMAGES = yaml.safe_load(read(IMAGES_FILE)) or []
    skipped = skipped_sources()
    os.makedirs(OUT, exist_ok=True)
    for f in os.listdir(OUT):
        os.remove(os.path.join(OUT, f))

    project = {
        "apiVersion": "argoproj.io/v1alpha1", "kind": "AppProject",
        # wave -2: the project must exist before cgu-sim-storage (wave -1) and the layers use it
        "metadata": {"name": PROJECT, "namespace": "argocd",
                     "annotations": {"argocd.argoproj.io/sync-wave": "-2"}},
        "spec": {
            "description": PROJECT_DESCRIPTION,
            "sourceRepos": [REPO, "https://nvidia.github.io/k8s-device-plugin", "https://kyverno.github.io/kyverno",
                            "https://kubernetes-sigs.github.io/nfs-subdir-external-provisioner/"],
            "destinations": [{"server": DEST_SERVER, "namespace": "*"}],
            "clusterResourceWhitelist": [{"group": "*", "kind": "*"}],
        },
    }
    docs = [("00-project.yaml", project)]

    # wave -1 (sim only, storage.deployProvisioner): stand-in for the QNAP nfs-subdir-external-provisioner
    if DEPLOY_PROVISIONER:
        sim = application(-1, "x", [], {}, dest_ns=SHARED_NAMESPACE)
        sim["metadata"]["name"] = "cgu-sim-storage"
        sim["spec"].pop("sources")
        sim["spec"]["source"] = {
            "repoURL": "https://kubernetes-sigs.github.io/nfs-subdir-external-provisioner/",
            "chart": "nfs-subdir-external-provisioner", "targetRevision": "4.0.18",
            "helm": {"releaseName": NFS_DEPLOYMENT, "valuesObject": {
                "nfs": {"server": NFS_SERVER, "path": NFS_PATH},
                "storageClass": {"name": "nfs-client", "defaultClass": True, "archiveOnDelete": False},
            }}}
        docs.append(("sim-storage.yaml", sim))

    for wave, name, sources, extra in LAYERS:
        srcs = [src(*s) if isinstance(s, tuple) else src(s) for s in sources]
        srcs = [s for s in srcs if s["path"] not in skipped]
        app = application(wave, name, srcs, extra)
        if name == "security":   # Kyverno fills in policy defaults; a server-side diff ignores them
            app["metadata"]["annotations"]["argocd.argoproj.io/compare-options"] = "ServerSideDiff=true"
        docs.append((f"{wave:02d}-{name}.yaml", app))

    # wave 9: NVIDIA device plugin, as apply.sh's `helm upgrade -i nvdp` (0.15.1, MPS x3)
    nvdp = application(9, "nvidia-device-plugin", [], {}, dest_ns="nvidia-device-plugin")
    nvdp["spec"].pop("sources")
    nvdp["spec"]["source"] = {
        "repoURL": "https://nvidia.github.io/k8s-device-plugin", "chart": "nvidia-device-plugin",
        "targetRevision": "0.15.1",
        "helm": {"releaseName": "nvdp", "valuesObject": {
            "compatWithCPUManager": True, "gfd": {"enabled": True},
            "config": {"map": {"default": read("../mps.config"), "nomps": read("../nomps.config")}},
        }}}
    docs.append(("09-nvidia-device-plugin.yaml", nvdp))

    # wave 10: Kyverno, as apply.sh installs it; the policies (wave 11) need its CRDs and webhook.
    # The Application must be called "kyverno", like the Helm release: Argo CD writes its own name into the
    # app.kubernetes.io/instance label, and Kyverno's aggregated ClusterRoles select on instance=kyverno.
    kyv = application(10, "kyverno", [], {}, dest_ns="kyverno")
    kyv["metadata"]["name"] = "kyverno"
    kyv["spec"].pop("sources")
    kyv["spec"]["source"] = {"repoURL": "https://kyverno.github.io/kyverno", "chart": "kyverno",
        "targetRevision": "3.3.0", "helm": {"releaseName": "kyverno",
        "valuesObject": {"admissionController": {"replicas": 2},
                         "policyReportsCleanup": {"enabled": False}}}}   # its image bitnami/kubectl:1.30.2 is gone
    docs.append(("10-kyverno.yaml", kyv))

    for fname, d in docs:
        with open(os.path.join(OUT, fname), "w") as f:
            yaml.safe_dump(d, f, sort_keys=False, width=1000)
    with open(os.path.join(HERE, ROOT_APP), "w") as f:
        yaml.safe_dump(root_app(), f, sort_keys=False, width=1000)
    print(f"wrote {len(docs)} files to {OUT} and {ROOT_APP}")

if __name__ == "__main__":
    main()
