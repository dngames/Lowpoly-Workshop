"""Compare a registered design reference with a current exported-model review shot."""

import hashlib
import json
import re
from pathlib import Path

import numpy as np
from PIL import Image

from .atomic import replacing, write_json
from .raster import background_mask
from ..runner import fingerprint
from ..spec import local_path, read_spec


def align(reference, model):
    """Align silhouette bottoms/centres with one uniform scale per image."""
    silhouettes = []
    for mask in (reference, model):
        image = Image.fromarray(mask)
        if not (box := image.getbbox()):
            raise ValueError("Empty silhouette. Check the crop, background or alpha mask.")
        silhouettes.append(image.crop(box))
    aspect = max(image.width / image.height for image in silhouettes)
    height = max(1, min(384, int(2048 / aspect)))
    widths = [max(1, round(height * image.width / image.height)) for image in silhouettes]
    width = max(widths)
    # Match the centre of each pixel grid, with rounding to half a pixel at most.
    results = []
    for image, scaled_width in zip(silhouettes, widths):
        canvas = Image.new("1", (width, height))
        canvas.paste(image.resize((scaled_width, height), Image.Resampling.NEAREST),
                     ((width - scaled_width) // 2, 0))
        results.append(np.asarray(canvas))
    return results


def profile(reference, model, bands):
    """Compare mean horizontal spans over height bands, as fractions of height."""
    height = reference.shape[0]
    widths = []
    for mask in (reference, model):
        widths.append(np.array([np.ptp(indices) + 1 if len(indices := np.flatnonzero(row)) else 0
                                for row in mask]))
    rows = []
    for name, low, high in bands:
        if not 0 <= low < high <= 1:
            raise ValueError("Shape bands need 0 <= low < high <= 1, measured from the base")
        start = min(height - 1, int(height * (1 - high)))
        stop = max(start + 1, round(height * (1 - low)))
        ref_width, model_width = [float(values[start:stop].mean() / height) for values in widths]
        rows.append({"name": name, "height_range": [low, high], "reference_width": ref_width,
                     "model_width": model_width, "width_delta": model_width - ref_width})
    return sorted(rows, key=lambda row: abs(row["width_delta"]), reverse=True)


def run(folder, options):
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]*", options.name):
        raise ValueError("Shape review name must be a safe identifier")
    root = Path(folder).resolve()
    spec = read_spec(root)
    source_key = fingerprint(root)
    out = local_path(root, spec.get("out_dir", "out"))
    reference = next((r for r in spec.get("references", [])
                      if r["path"] == options.reference and r["source"] == "original"), None)
    if reference is None:
        raise ValueError("Shape review needs a registered original reference")
    reference_path = local_path(root, reference["path"])
    reference_hash = hashlib.sha256(reference_path.read_bytes()).hexdigest()
    if reference.get("sha256") and reference["sha256"] != reference_hash:
        raise ValueError("Registered original reference has changed")
    output = options.output or spec["outputs"][0]["file"]
    if output not in {entry["file"] for entry in spec["outputs"]}:
        raise ValueError("Shape review output must be a declared GLB")
    export_hash = hashlib.sha256(local_path(root, output).read_bytes()).hexdigest()
    review_dir = out / "review"
    index = json.loads((review_dir / "index.json").read_text())
    if index.get("source") != source_key or index.get("exports", {}).get(output) != export_hash:
        raise ValueError("Review evidence is stale. Run build and review for the current asset.")
    shots = [shot for shot in index["shots"] if
             (shot["output"], shot["region"], shot["view"], shot["mode"], shot["pose"])
             == (output, options.region, options.view, "plain", "rest")]
    if len(shots) != 1:
        raise ValueError("Render one matching plain rest shot before running shape review")
    shot = shots[0]
    path = local_path(root, shot["file"])
    if not path.is_relative_to(review_dir.resolve()):
        raise ValueError("Review image must be inside the review output folder")
    image_hash = hashlib.sha256(path.read_bytes()).hexdigest()
    if shot["sha256"] != export_hash or shot["image_sha256"] != image_hash:
        raise ValueError("Review image or GLB has changed. Rerun review.")
    with Image.open(reference_path) as image:
        crop = options.crop or (0, 0, *image.size)
        x0, y0, x1, y1 = crop
        if not (0 <= x0 < x1 <= image.width and 0 <= y0 < y1 <= image.height):
            raise ValueError("Shape review crop must be inside the original reference")
        rgb = np.asarray(image.convert("RGB").crop(crop))
    if options.mask:
        mask_path = local_path(root, options.mask)
        mask_hash = hashlib.sha256(mask_path.read_bytes()).hexdigest()
        with Image.open(mask_path) as image:
            ref_mask = np.asarray(image.convert("L")) >= 128
        if ref_mask.shape != rgb.shape[:2]:
            raise ValueError("The mask must match the reference crop size")
    else:
        mask_hash = None
        ref_mask = ~background_mask(rgb, options.tolerance, options.background)
    with Image.open(path) as image:
        if "A" not in image.getbands():
            raise ValueError("Shape review needs a transparent plain render")
        model_mask = np.asarray(image.getchannel("A")) >= 128
    ref, model = align(ref_mask, model_mask[:, ::-1] if options.mirror else model_mask)
    declared = [(name, float(low), float(high)) for name, low, high in options.band]
    bands = declared or [(f"{i * 10}–{(i + 1) * 10}%", i / 10, (i + 1) / 10) for i in range(10)]
    rows = profile(ref, model, bands)
    overlay = np.full((*ref.shape, 3), 244, np.uint8)
    overlay[ref & model] = (148, 151, 158)
    overlay[ref & ~model] = (44, 104, 214)
    overlay[model & ~ref] = (214, 64, 52)
    if (fingerprint(root) != source_key or hashlib.sha256(path.read_bytes()).hexdigest() != image_hash
            or hashlib.sha256(local_path(root, output).read_bytes()).hexdigest() != export_hash):
        raise ValueError("Source, export or review evidence changed during comparison")
    dest = local_path(root, f"{spec.get('out_dir', 'out')}/shape/{options.name}")
    dest.mkdir(parents=True, exist_ok=True)
    with replacing(dest / "overlay.png") as temporary:
        Image.fromarray(overlay).save(temporary)
    report = {
        "kind": "advisory-height-aligned-silhouette", "reference": options.reference,
        "reference_sha256": reference_hash, "reference_crop": crop, "mask": options.mask,
        "mask_sha256": mask_hash, "background": options.background, "tolerance": options.tolerance,
        "output": output, "output_sha256": export_hash, "shot": shot["file"],
        "shot_sha256": image_hash, "source": source_key, "mirrored": options.mirror,
        "iou": float(np.count_nonzero(ref & model) / np.count_nonzero(ref | model)),
        "bands": rows, "overlay": "overlay.png",
        "colours": {"blue": "reference only", "red": "model only", "grey": "overlap"},
    }
    write_json(dest / "report.json", report, indent=2)
    for row in rows[:3]:
        print(f'{row["name"]}: model span {row["width_delta"]:+.1%} of reference height')
    print(f'SHAPE REVIEW IoU {report["iou"]:.3f}: {dest / "report.json"}')
    return report
