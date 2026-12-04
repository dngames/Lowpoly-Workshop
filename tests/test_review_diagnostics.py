import hashlib
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from lowpoly_workshop.kit import review_cache
from lowpoly_workshop.kit.shape_review import align, profile
from lowpoly_workshop.quality import relation_result, surface_delta
from lowpoly_workshop.spec import validate
from lowpoly_workshop.templates import create


class ReviewDiagnosticsTests(unittest.TestCase):
    def test_asset_contract_accepts_a_mirror_plane_and_rejects_zero_normal(self):
        with tempfile.TemporaryDirectory() as tmp:
            asset = create(Path(tmp, "asset"))
            spec = json.loads((asset / "asset.json").read_text())
            relation = {"type": "mirror", "a": "Crate", "b": "Crate", "point": [0., 0, 0],
                        "normal": [1., 0, 0], "anchor": "Crate"}
            spec["relations"] = [relation]
            validate(spec, asset)
            relation["normal"] = [0, 0, 0]
            with self.assertRaisesRegex(ValueError, "nonzero plane normal"):
                validate(spec, asset)

    def test_silhouette_aligns_scale_without_erasing_width_difference(self):
        source = np.ones((12, 24), dtype=bool)
        larger = np.pad(np.ones((24, 48), dtype=bool), ((4, 6), (7, 9)))
        ref, model = align(source, larger)
        np.testing.assert_array_equal(ref, model)
        narrower = np.ones((24, 24), dtype=bool)
        ref, model = align(source, narrower)
        row, = profile(ref, model, [("middle", .25, .75)])
        self.assertAlmostEqual(row["width_delta"], -1)

    def test_mirror_detects_shifted_counterpart_and_surface_delta_is_bidirectional(self):
        left = np.array([[[-1., 0, 0], [-1., 1, 0], [-1., 0, 1]]])
        right = left.copy()
        right[..., 0] *= -1
        relation = {"type": "mirror", "a": "left", "b": "right", "point": [0., 0, 0],
                    "normal": [1., 0, 0], "max_gap": .01}
        okay, _ = relation_result(relation, {"left": left, "right": right})
        self.assertTrue(okay)
        okay, details = relation_result(relation, {"left": left, "right": right + [.05, 0, 0]})
        self.assertFalse(okay)
        self.assertAlmostEqual(details["a_to_b_m"]["max"], .05)
        long = np.concatenate((left, left + [0, 2, 0]))
        distance = surface_delta(left, long)
        self.assertEqual(distance["a_to_b_m"]["max"], 0)
        self.assertGreater(distance["b_to_a_m"]["max"], 1)

    def test_joint_probe_reports_failing_end(self):
        base = np.array([[[0., 0, 0], [2., 0, 0], [0., 0, 2]]])
        rel = {"type": "fit", "a": "rail", "b": "host", "direction": [0, -1, 0],
               "samples": [[.25, .004, .25], [.75, .03, .25]], "max": .01}
        okay, detail = relation_result(rel, {"rail": base, "host": base})
        self.assertFalse(okay)
        self.assertEqual(detail["failed_sample_indices"], [1])

    def test_review_cache_rejects_modified_and_legacy_images(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "image.png")
            index = Path(tmp, "index.json")
            path.write_bytes(b"rendered")
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            index.write_text(json.dumps({"shots": [
                {"file": "legacy", "image_sha256": digest},
                {"file": "image.png", "image_sha256": digest, "render_key": "test-key"},
            ]}))
            previous = review_cache.load(index)
            self.assertNotIn("legacy", previous)
            self.assertEqual(review_cache.reuse(previous, "image.png", "test-key", path), digest)
            self.assertIsNone(review_cache.reuse(previous, "image.png", "changed", path))
            path.write_bytes(b"modified")
            self.assertIsNone(review_cache.reuse(previous, "image.png", "test-key", path))
