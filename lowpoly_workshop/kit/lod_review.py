"""Advisory rest-shape comparison of two declared GLB exports."""

import hashlib
from pathlib import Path

import numpy as np

from .atomic import write_json
from .glb import Glb
from ..quality import surface_delta
from ..spec import local_path, read_spec


def run(folder, baseline, candidate, node=None):
    root = Path(folder).resolve()
    spec = read_spec(root)
    outputs = {row["file"] for row in spec["outputs"]}
    if baseline == candidate or {baseline, candidate} - outputs:
        raise ValueError("LOD review needs two distinct declared GLB outputs")
    meshes, evidence = [], []
    for name in (baseline, candidate):
        path = local_path(root, name)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        glb = Glb(path)
        posed, _ = glb.posed(glb.sample())
        parts = [triangles for key, triangles in posed.items() if len(triangles) and (node is None or node == key)]
        if not parts:
            raise ValueError(f"{name} has no matching mesh surface")
        mesh = np.concatenate(parts)
        if not np.isfinite(mesh).all():
            raise ValueError(f"{name} has nonfinite mesh coordinates")
        meshes.append(mesh)
        evidence.append({"path": name, "sha256": digest, "triangles": len(mesh),
                         "bounds_m": [mesh.min(axis=(0, 1)).tolist(), mesh.max(axis=(0, 1)).tolist()]})
    distances = surface_delta(*meshes, limit=256)
    for row in evidence:
        if hashlib.sha256(local_path(root, row["path"]).read_bytes()).hexdigest() != row["sha256"]:
            raise ValueError("LOD export changed during comparison")
    report = {"kind": "advisory-sampled-rest-shape", "node": node, "baseline": evidence[0],
              "candidate": evidence[1], "distances": distances}
    out = local_path(root, spec.get("out_dir", "out")) / "lod-review.json"
    write_json(out, report, indent=2)
    for direction, row in distances.items():
        print(f'{direction}: p90 {row["p90"]:.5g} m, max {row["max"]:.5g} m ({row["samples"]} samples)')
    print(f"LOD REVIEW {len(meshes[0])} to {len(meshes[1])} triangles: {out}")
    return report
