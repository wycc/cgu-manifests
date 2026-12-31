#!/usr/bin/env python3
"""Make re-running apply.sh on a running cluster safe.

Reads the kustomize output on stdin and writes the manifests to apply on stdout. Objects that
do not exist yet pass through unchanged, so a new cluster is installed exactly as before. For
objects that already exist, state that is owned by the cluster rather than by this repository
is kept:

- PersistentVolumeClaims and the ConfigMaps in CREATE_ONLY are created once and never
  re-applied: a PVC spec cannot change after creation (the apply fails and apply.sh used to
  retry forever), and those ConfigMaps hold data edited on the live cluster.
- caBundle of webhooks and CRD conversion webhooks is injected by cert-manager; the
  manifests carry an empty one, and applying it would reject every request to that webhook
  until it is injected again.
- rules of aggregated ClusterRoles are filled in by the aggregation controller; knative
  rewrites the rules of its webhooks (the manifests hold placeholders) and istiod sets the
  failurePolicy of istio-validator once it is ready.

Namespaces listed in APPLY_SKIP_NAMESPACES (comma separated, from env.ini) are left out
entirely, for components a cluster deliberately does not run.

When JWA_GPU_AFFINITY is set in env.ini (comma-separated "configKey=gpuProduct" or
"configKey:displayName=gpuProduct", with "|" for multiple values), jupyter-web-app's
spawner_ui_config.yaml affinityConfig.options is replaced in-flight and its ConfigMap hash
suffix (plus the Deployment reference) is updated accordingly.
"""
import hashlib
import json
import os
import subprocess
import sys

import yaml

CREATE_ONLY = {
    ("ConfigMap", "kubeflow", "kubeflow-announcements"),
    ("ConfigMap", "kubeflow", "qnap-config"),
    # Billing rates are edited from the AI_Centre_Admin web page.
    ("ConfigMap", "cgu", "node-resource-monitor-config"),
    ("ConfigMap", "cgu", "node-resource-monitor-config-v71"),
}
WEBHOOK_KINDS = {"MutatingWebhookConfiguration", "ValidatingWebhookConfiguration"}
RULES_OWNED_BY_CONTROLLER = (".knative.dev",)  # webhook configuration name suffixes
FAILURE_POLICY_OWNED_BY_CONTROLLER = ("istio-validator",)  # webhook configuration name prefixes
SKIP_NAMESPACES = {n.strip() for n in os.environ.get("APPLY_SKIP_NAMESPACES", "").split(",") if n.strip()}
JWA_NAMESPACE = "kubeflow"
JWA_CONFIGMAP_PREFIX = "jupyter-web-app-config-"
JWA_SPAWNER_CONFIG_KEY = "spawner_ui_config.yaml"


def log(message):
    print(f"[preserve-live-state] {message}", file=sys.stderr)


def parse_jwa_gpu_affinity(raw):
    """Parse JWA_GPU_AFFINITY into jupyter-web-app affinityConfig.options entries."""
    if not raw or not raw.strip():
        return None
    options = []
    seen_keys = set()
    for item in raw.split(","):
        item = item.strip()
        if not item:
            continue
        if "=" not in item:
            raise ValueError(
                f"Invalid JWA_GPU_AFFINITY entry {item!r}: expected 'configKey=gpuProduct' "
                f"or 'configKey:displayName=gpuProduct'"
            )
        lhs, rhs = item.split("=", 1)
        if ":" in lhs:
            config_key, display_name = lhs.split(":", 1)
        else:
            config_key, display_name = lhs, lhs
        config_key = config_key.strip()
        display_name = display_name.strip()
        values = [v.strip() for v in rhs.split("|") if v.strip()]
        if not config_key or not display_name or not values:
            raise ValueError(
                f"Invalid JWA_GPU_AFFINITY entry {item!r}: configKey, displayName, and gpuProduct must be non-empty"
            )
        if config_key in seen_keys:
            raise ValueError(f"Duplicate configKey {config_key!r} in JWA_GPU_AFFINITY")
        seen_keys.add(config_key)
        options.append(
            {
                "configKey": config_key,
                "displayName": display_name,
                "affinity": {
                    "nodeAffinity": {
                        "requiredDuringSchedulingIgnoredDuringExecution": {
                            "nodeSelectorTerms": [
                                {
                                    "matchExpressions": [
                                        {
                                            "key": "nvidia.com/gpu.product",
                                            "operator": "In",
                                            "values": values,
                                        }
                                    ]
                                }
                            ]
                        }
                    }
                },
            }
        )
    if not options:
        raise ValueError("JWA_GPU_AFFINITY has no valid entries")
    return options


def apply_jwa_gpu_affinity(docs, options):
    if not options:
        return
    renames = {}
    for doc in docs:
        if doc.get("kind") != "ConfigMap":
            continue
        metadata = doc.get("metadata") or {}
        if metadata.get("namespace") != JWA_NAMESPACE:
            continue
        name = metadata.get("name", "")
        if not name.startswith(JWA_CONFIGMAP_PREFIX):
            continue
        data = doc.get("data") or {}
        if JWA_SPAWNER_CONFIG_KEY not in data:
            continue
        spawner_cfg = yaml.safe_load(data[JWA_SPAWNER_CONFIG_KEY]) or {}
        defaults = spawner_cfg.setdefault("spawnerFormDefaults", {})
        affinity_cfg = defaults.setdefault("affinityConfig", {"readOnly": False, "value": ""})
        affinity_cfg["options"] = options
        valid_keys = {opt["configKey"] for opt in options}
        if affinity_cfg.get("value") and affinity_cfg["value"] not in valid_keys:
            affinity_cfg["value"] = ""
        data[JWA_SPAWNER_CONFIG_KEY] = yaml.safe_dump(spawner_cfg, sort_keys=False)
        digest = hashlib.sha256(json.dumps(data, sort_keys=True).encode("utf-8")).hexdigest()[:10]
        new_name = f"{JWA_CONFIGMAP_PREFIX}{digest}"
        if new_name != name:
            metadata["name"] = new_name
            renames[name] = new_name
        keys_str = ", ".join(opt["configKey"] for opt in options)
        log(f"customize {JWA_NAMESPACE}/{new_name} affinityConfig.options=[{keys_str}]")

    if not renames:
        return
    for doc in docs:
        if doc.get("kind") != "Deployment":
            continue
        metadata = doc.get("metadata") or {}
        if metadata.get("namespace") != JWA_NAMESPACE:
            continue
        volumes = ((((doc.get("spec") or {}).get("template") or {}).get("spec") or {}).get("volumes")) or []
        for vol in volumes:
            cm = vol.get("configMap")
            if isinstance(cm, dict) and cm.get("name") in renames:
                cm["name"] = renames[cm["name"]]


def get_live(kind, namespace, name):
    command = ["kubectl", "get", kind, name, "-o", "json"]
    if namespace:
        command += ["-n", namespace]
    result = subprocess.run(command, capture_output=True, text=True)
    return json.loads(result.stdout) if result.returncode == 0 else None


def keep_webhook_state(doc, live):
    name = (doc.get("metadata") or {}).get("name", "")
    rules_live = name.endswith(RULES_OWNED_BY_CONTROLLER)
    policy_live = name.startswith(FAILURE_POLICY_OWNED_BY_CONTROLLER)
    live_hooks = {hook.get("name"): hook for hook in live.get("webhooks") or []}
    for hook in doc.get("webhooks") or []:
        current = live_hooks.get(hook.get("name"))
        if not current:
            continue
        client = hook.get("clientConfig") or {}
        if "caBundle" in client and "caBundle" in (current.get("clientConfig") or {}):
            client["caBundle"] = current["clientConfig"]["caBundle"]
        if "rules" in current and (rules_live or "rules" not in hook):
            hook["rules"] = current["rules"]
        if policy_live and "failurePolicy" in current:
            hook["failurePolicy"] = current["failurePolicy"]


def keep_crd_ca_bundle(doc, live):
    client = (((doc.get("spec") or {}).get("conversion") or {}).get("webhook") or {}).get("clientConfig")
    live_client = (((live.get("spec") or {}).get("conversion") or {}).get("webhook") or {}).get("clientConfig") or {}
    if client is not None and "caBundle" in client and "caBundle" in live_client:
        client["caBundle"] = live_client["caBundle"]


def main():
    try:
        jwa_affinity_options = parse_jwa_gpu_affinity(os.environ.get("JWA_GPU_AFFINITY", ""))
    except ValueError as exc:
        log(str(exc))
        sys.exit(1)

    if "--validate-env" in sys.argv[1:]:
        return

    out = []
    for doc in yaml.safe_load_all(sys.stdin):
        if not doc:
            continue
        kind = doc.get("kind", "")
        metadata = doc.get("metadata") or {}
        namespace, name = metadata.get("namespace"), metadata.get("name")
        if namespace in SKIP_NAMESPACES or (kind == "Namespace" and name in SKIP_NAMESPACES):
            log(f"skip {kind} {namespace or ''}/{name} (APPLY_SKIP_NAMESPACES)")
            continue

        create_only = kind == "PersistentVolumeClaim" or (kind, namespace, name) in CREATE_ONLY
        needs_live = create_only or kind in WEBHOOK_KINDS or kind == "CustomResourceDefinition" or (
            kind == "ClusterRole" and doc.get("aggregationRule"))
        live = get_live(kind, namespace, name) if needs_live else None

        if live is not None:
            if create_only:
                log(f"keep existing {kind} {namespace}/{name}")
                continue
            if kind in WEBHOOK_KINDS:
                keep_webhook_state(doc, live)
            elif kind == "CustomResourceDefinition":
                keep_crd_ca_bundle(doc, live)
            elif kind == "ClusterRole" and "rules" in live:
                doc["rules"] = live["rules"]
        out.append(doc)
    apply_jwa_gpu_affinity(out, jwa_affinity_options)
    yaml.safe_dump_all(out, sys.stdout, sort_keys=False)


if __name__ == "__main__":
    main()
