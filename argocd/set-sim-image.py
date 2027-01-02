#!/usr/bin/env python3
"""Set simulation image overrides in sim-images.yaml (used by .github/workflows/images.yml).

  python3 set-sim-image.py docker.io/cguaicadmin/groupshare-webhook=ghcr.io/alfred141/groupshare-webhook:abc1234 [...]

An entry with the same name (left of '=') is replaced. Run gen.py afterwards.
"""
import os, sys, yaml

PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sim-images.yaml")
HEADER = """# Simulation-only image overrides, maintained by .github/workflows/images.yml.
# Each entry: <image name in the manifests>=<CI-built image>:<tag>  (kustomize `images` syntax).
# Edit by hand only to roll back; then run `python3 argocd/gen.py` and commit argocd/.
"""

images = yaml.safe_load(open(PATH)) or []
for spec in sys.argv[1:]:
    name = spec.split("=", 1)[0]
    if "=" not in spec or not name:
        raise SystemExit(f"bad entry {spec!r}: expected <name>=<image>:<tag>")
    images = [i for i in images if i.split("=", 1)[0] != name] + [spec]
with open(PATH, "w") as f:
    f.write(HEADER)
    yaml.safe_dump(sorted(images), f, default_flow_style=False)
print("\n".join(images) or "(none)")
