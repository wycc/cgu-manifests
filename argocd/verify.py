#!/usr/bin/env python3
"""Check the generated Applications offline, the way Argo CD's repo-server renders them.

For every kustomize source in out/*.yaml: copy the repo, write the Application's images/patches into
that source's kustomization (what Argo CD does), run `kustomize build`, then
  1. without the simulation patches and sim-images.yaml, the union of all sources must equal `kustomize build example`
     (same objects, same content) -- the split into layers changes nothing;
  2. with them, only simulation addresses may be left (also inside base64 values), no NFS server/path or
     QNAP address of the unpatched render may be left;
  3. every single patch must change something in its source, and every image override must match an image in
     at least one source (kustomize silently ignores a patch or override whose target does not match).
     A failure names the object only, never the value: the CI log is public.

Both comparisons take the cluster file into account: the GPU patch generated from gpuAffinity counts as a
cluster patch, and the objects of a source left out by skipNamespaces are not expected. Check 2 is for the
simulation only (--cluster sim): other clusters are supposed to contain their own addresses.

  python3 verify.py [--cluster NAME] [path to cgu-manifests clone]
"""
import argparse, base64, binascii, copy, glob, ipaddress, os, re, shutil, subprocess, sys, tempfile, yaml

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gen
# The only IPv4 addresses a simulation render may contain. An allowlist, so no production address has
# to be written down here: the libvirt network, loopback and "any". Keep it exact (never 10.0.0.0/8).
ALLOWED = [ipaddress.ip_network(n) for n in ("192.168.123.0/24", "127.0.0.0/8", "0.0.0.0/32")]
IPV4 = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])")

def kfile(d):
    for n in ("kustomization.yaml", "kustomization.yml", "Kustomization"):
        if os.path.exists(os.path.join(d, n)):
            return os.path.join(d, n)
    raise SystemExit(f"no kustomization in {d}")

def build(repo, path, images, patches):
    with tempfile.TemporaryDirectory() as tmp:
        work = os.path.join(tmp, "repo")
        shutil.copytree(repo, work, ignore=shutil.ignore_patterns(".git"), symlinks=True)
        kf = kfile(os.path.join(work, path))
        k = yaml.safe_load(open(kf)) or {}
        if images:
            k.setdefault("images", [])
            for spec in images:          # same parsing as `kustomize edit set image`
                name, _, rest = spec.partition("=")
                img = {"name": name}
                if rest:
                    new, _, tag = rest.rpartition(":") if ":" in rest.split("/")[-1] else (rest, "", "")
                    img["newName"] = new
                    if tag:
                        img["newTag"] = tag
                elif ":" in name.split("/")[-1]:
                    n, _, tag = name.rpartition(":")
                    img = {"name": n, "newTag": tag}
                k["images"] = [i for i in k["images"] if i.get("name") != img["name"]] + [img]
        if patches:
            k["patches"] = (k.get("patches") or []) + patches
        yaml.safe_dump(k, open(kf, "w"))
        r = subprocess.run(["kustomize", "build", os.path.dirname(kf)], capture_output=True, text=True)
        if r.returncode:
            raise SystemExit(f"kustomize build {path} failed:\n{r.stderr}")
        return [d for d in yaml.safe_load_all(r.stdout) if d]

def key(d):
    return (d.get("apiVersion"), d["kind"], d["metadata"].get("namespace", ""), d["metadata"]["name"])

def decoded(s):
    """s, plus its base64-decoded text if it is one."""
    yield s
    try:
        yield base64.b64decode(s.strip(), validate=True).decode()
    except (binascii.Error, ValueError):
        pass

def strings(node):
    """Every string in an object, base64 decoded too. Skips `description` (CRD docs cite RFC sections)."""
    if isinstance(node, dict):
        for k, v in node.items():
            if not (k == "description" and isinstance(v, str)):
                yield str(k)
                yield from strings(v)
    elif isinstance(node, list):
        for v in node:
            yield from strings(v)
    elif isinstance(node, str):
        yield from decoded(node)

def foreign_ip(text):
    """True if text contains an IPv4 address outside ALLOWED."""
    for m in IPV4.findall(text):
        try:
            ip = ipaddress.ip_address(m)
        except ValueError:       # not an address, e.g. 999.1.1.1
            continue
        if not any(ip in n for n in ALLOWED):
            return True
    return False

def site_values(node):
    """Values that differ per site: `nfs:` volumes (also in YAML inside a ConfigMap), NFS_SERVER / NFS_PATH."""
    if isinstance(node, dict):
        for k, v in node.items():
            if k == "nfs" and isinstance(v, dict):
                yield from (v[f] for f in ("server", "path") if isinstance(v.get(f), str))
            elif k in ("NFS_SERVER", "NFS_PATH") and isinstance(v, str):
                yield v
            elif isinstance(v, str) and "nfs:" in v:
                try:
                    for d in yaml.safe_load_all(v):
                        yield from site_values(d)
                except yaml.YAMLError:
                    pass
            else:
                yield from site_values(v)
        if node.get("kind") == "ConfigMap" and node["metadata"]["name"] == "qnap-config":
            yield from decoded((node.get("data") or {}).get("ip", ""))
    elif isinstance(node, list):
        for v in node:
            yield from site_values(v)

PROBE = "verify-probe"     # an image tag that no manifest uses

def check_patches(repo, path, images, patches, first_sim):
    """Add the patches one at a time: each must change the render. Returns (all of them did, final render).
    patches[first_sim:] are the simulation patches; what they changed is printed."""
    ok, before = True, {key(d): d for d in build(repo, path, images, [])}
    for i, p in enumerate(patches):
        after = {key(d): d for d in build(repo, path, images, patches[:i + 1])}
        changed = sorted({k for k in before.keys() | after.keys() if before.get(k) != after.get(k)}, key=str)
        label = f"patch {i + 1}/{len(patches)} on {path} (target {p.get('target')})"
        if not changed:
            print(f"ERROR: {label} changed nothing"); ok = False
        elif i >= first_sim:
            print(f"sim {label}: " + ", ".join(f"{k[1]}/{k[3]}" for k in changed))
        before = after
    return ok, before

def image_matches(repo, path, images, i, patches):
    """True if override i matches an image in this source: give it a tag of its own and look for that tag."""
    old, _, new = images[i].partition("=")
    if new:
        head, slash, last = new.rpartition("/")
        spec = f"{old}={head}{slash}{last.split(':')[0]}:{PROBE}"
    else:
        head, slash, last = old.rpartition("/")
        spec = f"{head}{slash}{last.split(':')[0]}:{PROBE}"
    # the overrides before it stay (they may rename the image it matches), the later ones are left out
    return any(PROBE in t for d in build(repo, path, images[:i] + [spec], patches) for t in strings(d))

def main():
    ap = argparse.ArgumentParser(description="check the generated Applications of one cluster offline")
    ap.add_argument("--cluster", default="sim", help="clusters/<name>.yaml (default: sim)")
    ap.add_argument("repo", nargs="?", default=os.path.join(HERE, ".."))
    args = ap.parse_args()
    repo = os.path.abspath(args.repo)
    gen.load_cluster(args.cluster)
    sim = gen.cluster_patches()          # "sim" below = the patches/images of this cluster
    sim_images = yaml.safe_load(gen.read(gen.IMAGES_FILE)) or []
    skipped = gen.skipped_sources()
    apps = [yaml.safe_load(open(f)) for f in sorted(glob.glob(os.path.join(gen.OUT, "*.yaml")))]
    apps = [a for a in apps if a["kind"] == "Application" and "sources" in a["spec"]]

    plain, patched, owner = {}, {}, {}
    ok = True
    paths = {s["path"] for app in apps for s in app["spec"]["sources"]}
    for path in sorted(paths & skipped):
        print(f"ERROR: {path} is in an Application although skipNamespaces leaves it out"); ok = False
    for path in sorted(set(sim) - paths - skipped):
        print(f"ERROR: {gen.PATCHES_FILE} has patches for {path}, which no Application uses"); ok = False
    image_seen = {}      # image override -> it matched an image in some source
    for app in apps:
        for s in app["spec"]["sources"]:
            kz = s.get("kustomize", {})
            for i, spec in enumerate(kz.get("images") or []):
                if not image_seen.get(spec):
                    image_seen[spec] = image_matches(repo, s["path"], kz["images"], i, kz.get("patches") or [])
            if s["path"].startswith("argocd/"):   # sim-only additions: not part of example/,
                good, render = check_patches(repo, s["path"], kz.get("images"), kz.get("patches", []), 0)
                ok = ok and good                  # only scanned
                patched.update(render)
                print(f"sim-only source {s['path']}: left out of the comparison with example/")
                continue
            all_i = kz.get("images")
            base_i = [i for i in (all_i or []) if i not in sim_images]
            sim_p = sim.get(s["path"], [])
            all_p = kz.get("patches", [])
            base_p = [p for p in all_p if p not in sim_p]
            for d in build(repo, s["path"], base_i, base_p):
                k = key(d)
                if k in plain:
                    print(f"DUPLICATE {k} in {owner[k]} and {app['metadata']['name']}"); ok = False
                plain[k] = d; owner[k] = app["metadata"]["name"]
            good, render = check_patches(repo, s["path"], all_i, all_p, len(base_p))   # gen.py: simulation patches last
            ok = ok and good
            patched.update(render)
    for spec, seen in image_seen.items():
        if not seen:
            print(f"ERROR: image override {spec} matches no image in any source"); ok = False

    ex = subprocess.run(["kustomize", "build", os.path.join(repo, "example")], capture_output=True, text=True)
    example = {key(d): d for d in yaml.safe_load_all(ex.stdout) if d}
    for path in sorted(skipped):
        gone = {key(d) for d in build(repo, path, [], [])}
        if not gone <= set(example):
            print(f"ERROR: {path} renders objects that are not in example/"); ok = False
        example = {k: d for k, d in example.items() if k not in gone}
        print(f"skipNamespaces: {len(gone)} objects of {path} are not expected")
    missing, extra = set(example) - set(plain), set(plain) - set(example)
    def no_keep(d):      # the PVC protection annotation is an intended difference
        d = copy.deepcopy(d)
        ann = d["metadata"].get("annotations") or {}
        if ann.get("argocd.argoproj.io/sync-options") == "Prune=false,Delete=false":
            del ann["argocd.argoproj.io/sync-options"]
            if not ann:
                d["metadata"].pop("annotations")
        return d
    differ = [k for k in set(example) & set(plain) if example[k] != no_keep(plain[k])]
    print(f"\nexample: {len(example)} objects | layers (no sim patches): {len(plain)} objects")
    print(f"missing from layers: {len(missing)}  extra in layers: {len(extra)}  content differs: {len(differ)}")
    for k in sorted(missing)[:20]: print("  missing", k)
    for k in sorted(extra)[:20]: print("  extra  ", k)
    for k in sorted(differ)[:20]: print("  differs", k)
    if missing or extra or differ:
        ok = False

    if args.cluster != "sim":
        print("\naddress check: simulation only, skipped")
        print("\nRESULT:", "OK" if ok else "FAILED")
        sys.exit(0 if ok else 1)
    prod = {v for d in plain.values() for v in site_values(d) if v.strip("/ ")}
    if not prod:                 # nothing to look for = the check would pass without checking anything
        print("ERROR: no NFS server/path found in the unpatched render"); ok = False
    left = sorted(k for k, d in patched.items()
                  if any(foreign_ip(t) or any(v in t for v in prod) for t in strings(d)))
    print(f"\nobjects with a production address left after simulation patches: {len(left) or 'none'}")
    for k in left:
        print(f"  {k}")
    if left:
        ok = False
    print("\nRESULT:", "OK" if ok else "FAILED")
    sys.exit(0 if ok else 1)

if __name__ == "__main__":
    main()
