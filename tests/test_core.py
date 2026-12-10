"""Backend tests: python -m unittest discover -s tests   (no VapourSynth, ffmpeg or GPU needed)."""
import ast
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import estimate  # noqa: E402
import qutil  # noqa: E402
import vsgen  # noqa: E402


def model(path, **kw):
    return {"type": "model", "path": path, "backend": "dml", "tile": 256, "overlap": 8, "io_format": "RGBS", "backend_params": {}, **kw}


def filt(i, **params):
    return {"type": "filter", "id": i, "enabled": True, "params": params}


class ChainTests(unittest.TestCase):
    def test_legacy_config_is_converted(self):
        cfg = {"pre": [{"id": "crop", "enabled": True, "params": {}}], "model": {"path": "/m/A.onnx", "backend": "dml"}, "post": []}
        pre, steps, post, has = vsgen.split_chain(cfg)
        self.assertEqual(len(pre), 1)
        self.assertTrue(has)
        self.assertEqual([k for k, _ in steps], ["model"])

    def test_filters_between_models_are_steps(self):
        cfg = {"chain": [filt("crop"), model("/m/A.onnx"), filt("resizefit"), model("/m/B.onnx"), filt("crop")]}
        pre, steps, post, has = vsgen.split_chain(cfg)
        self.assertEqual(len(pre), 1)
        self.assertEqual(len(post), 1)
        self.assertEqual([k for k, _ in steps], ["model", "filter", "model"])

    def test_models_without_path_or_disabled_are_skipped(self):
        cfg = {"chain": [model(""), model("/m/A.onnx", enabled=False), model("/m/B.onnx")]}
        _, steps, _, _ = vsgen.split_chain(cfg)
        self.assertEqual([it["path"] for k, it in steps if k == "model"], ["/m/B.onnx"])
        self.assertEqual(vsgen.model_label(cfg), "B")

    def test_label_joins_models(self):
        self.assertEqual(vsgen.model_label({"chain": [model("C:\\x\\A.onnx"), model("/y/B.onnx")]}), "A+B")
        self.assertIsNone(vsgen.model_label({"chain": [filt("crop"), model("")]}))

    def test_every_mode_and_stage_generates_valid_python(self):
        cfg = {"chain": [filt("crop"), model("/m/A.onnx"), filt("resizefit"), model("/m/B.onnx"), filt("crop")]}
        for mode in ("encode", "preview_src", "preview_out"):
            ast.parse(vsgen.build_script(cfg, "in.mkv", mode=mode))
        for sid, _ in vsgen.bench_stages(cfg):
            ast.parse(vsgen.build_script(cfg, "in.mkv", stage=sid))

    def test_stage_cutoffs(self):
        cfg = {"chain": [model("/m/A.onnx"), model("/m/B.onnx")]}
        n = lambda st: vsgen.build_script(cfg, "in.mkv", stage=st).count("vsmlrt.inference")
        self.assertEqual(n("decode"), 0)
        self.assertGreater(n("model2"), n("model1"))
        self.assertEqual(n("full"), n(None))

    def test_final_conversion_names_the_source_matrix(self):
        s = vsgen.build_script({"chain": [filt("bifrost")]}, "in.mkv")
        self.assertIn("matrix_in_s=_MX", s)        # regression: 'no path between colorspaces (2/2/2 => 5/2/2)'

    def test_no_model_runs_filters_only(self):
        s = vsgen.build_script({"chain": [filt("crop")]}, "in.mkv")
        self.assertNotIn("vsmlrt.inference", s)

    def test_models_are_imported_once(self):
        s = vsgen.build_script({"chain": [model("/m/A.onnx"), model("/m/B.onnx")]}, "in.mkv")
        self.assertEqual(s.count("import vsmlrt"), 1)


class FilterShowRules(unittest.TestCase):
    def test_show_rules_reference_real_params(self):
        for fid, f in vsgen.FILTERS.items():
            keys = {p["key"] for p in f["params"]}
            for p in f["params"]:
                for k in p.get("show", {}):
                    self.assertIn(k, keys, f"{fid}.{p['key']} depends on unknown param {k}")
                    self.assertNotEqual(k, p["key"])

    def test_select_values_in_rules_exist(self):
        for fid, f in vsgen.FILTERS.items():
            by = {p["key"]: p for p in f["params"]}
            for p in f["params"]:
                for k, cond in p.get("show", {}).items():
                    if isinstance(cond, list) and by[k]["type"] == "select":
                        for v in cond:
                            self.assertIn(v, [str(o) for o in by[k]["options"]], f"{fid}: {v!r} is not an option of {k}")


class QueueTests(unittest.TestCase):
    kinds = {"a": "encode", "b": "encode", "p": "preview", "c": "encode"}

    def test_reorder(self):
        q = ["p", "a", "b", "c"]
        self.assertEqual(qutil.reorder(q, self.kinds, "c", "top"), ["p", "c", "a", "b"])
        self.assertEqual(qutil.reorder(q, self.kinds, "a", "down"), ["p", "b", "a", "c"])
        self.assertEqual(qutil.reorder(q, self.kinds, "a", "bottom"), ["p", "b", "c", "a"])
        self.assertEqual(qutil.reorder(q, self.kinds, "b", "to", 0), ["p", "b", "a", "c"])
        self.assertEqual(qutil.reorder(q, self.kinds, "p", "top"), q)      # previews are not user-ordered
        self.assertEqual(qutil.reorder(q, self.kinds, "zzz", "top"), q)

    def test_pick_next_respects_pause(self):
        q = ["a", "p", "b"]
        self.assertEqual(qutil.pick_next(q, self.kinds, False), "a")
        self.assertEqual(qutil.pick_next(q, self.kinds, True), "p")
        self.assertIsNone(qutil.pick_next(["a", "b"], self.kinds, True))


class EstimateTests(unittest.TestCase):
    def test_higher_quality_means_bigger(self):
        c = vsgen.CODEC_BY_ID["libx265"]
        lo = estimate.est_bytes(c, 24, "medium", 1920, 1080, 24, 600)
        hi = estimate.est_bytes(c, 14, "medium", 1920, 1080, 24, 600)
        self.assertGreater(hi, lo * 2)

    def test_bigger_frame_means_bigger(self):
        c = vsgen.CODEC_BY_ID["libx264"]
        self.assertGreater(estimate.est_bytes(c, None, None, 3840, 2160, 24, 60), estimate.est_bytes(c, None, None, 1920, 1080, 24, 60))

    def test_signature_ignores_file_but_not_pipeline(self):
        a = {"chain": [model("/m/A.onnx")], "output": {}, "encode": {"codec": "libx265"}}
        b = {"chain": [model("/m/B.onnx")], "output": {}, "encode": {"codec": "libx265"}}
        self.assertEqual(estimate.signature(a, 640, 480), estimate.signature(dict(a), 640, 480))
        self.assertNotEqual(estimate.signature(a, 640, 480), estimate.signature(b, 640, 480))
        self.assertNotEqual(estimate.signature(a, 640, 480), estimate.signature(a, 1280, 720))

    def test_speed_store_prefers_real_encodes(self):
        with tempfile.TemporaryDirectory() as d:
            s = estimate.SpeedStore(Path(d) / "speed.json")
            s.record("k", 10, "encode")
            s.record("k", 99, "bench")
            self.assertEqual(s.get("k")["fps"], 10)
            s.record("k", 20, "encode")
            self.assertEqual(s.get("k")["fps"], 15)

    def test_fmt_bytes(self):
        self.assertEqual(estimate.fmt_bytes(1536), "2 KB")
        self.assertEqual(estimate.fmt_bytes(3 * 1024 ** 3), "3.0 GB")


class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import app
        cls.app = app
        cls.c = app.app.test_client()

    def test_queue_pause_roundtrip(self):
        self.assertTrue(self.c.post("/api/queue/pause", json={"paused": True}).json["paused"])
        self.assertTrue(self.c.get("/api/queue").json["paused"])
        self.assertFalse(self.c.post("/api/queue/pause", json={"paused": False}).json["paused"])

    def test_model_meta_roundtrip(self):
        import json
        saved = self.app.MODEL_META_FILE.read_text() if self.app.MODEL_META_FILE.exists() else None
        try:
            r = self.c.post("/api/models/meta", json={"path": "/x/test.onnx", "tags": [" a ", "b", ""], "favorite": True, "notes": "hi"}).json
            self.assertEqual(r["tags"], ["a", "b"])
            self.assertTrue(r["favorite"])
        finally:
            if saved is None:
                self.app.MODEL_META_FILE.unlink(missing_ok=True)
            else:
                self.app.MODEL_META_FILE.write_text(saved)

    def test_import_rejects_foreign_files(self):
        self.assertEqual(self.c.post("/api/import", data=b"not json").status_code, 400)
        self.assertEqual(self.c.post("/api/import", data=b'{"hello": 1}').status_code, 400)

    def test_export_has_expected_keys(self):
        d = self.c.get("/api/export").json
        self.assertTrue(d["format"].startswith("vs-upscale-webui/"))
        for k in ("settings", "presets", "model_meta", "speed"):
            self.assertIn(k, d)

    def test_index_serves_versioned_modules(self):
        html = self.c.get("/").get_data(as_text=True)
        self.assertNotIn("__V__", html)
        self.assertIn("/static/js/", html)

    def test_every_script_tag_exists(self):
        import re
        html = (Path(self.app.BASE) / "static" / "index.html").read_text(encoding="utf-8")
        for src in re.findall(r'src="(/static/[^"?]+)', html):
            self.assertTrue((Path(self.app.BASE) / src.lstrip("/")).is_file(), src)


class TemporalFixClassic(unittest.TestCase):
    def test_padding_wraps_the_filter_and_is_cropped_again(self):
        s = vsgen.build_script({"chain": [filt("temporalfix_classic", pad_multiple=128)]}, "in.mkv")
        ast.parse(s)
        self.assertIn("clip.height, 128", s)
        self.assertLess(s.index("core.resize.Point(clip, _tfc_w"), s.index("core.std.Crop(clip, right=_tfc_pw"))

    def test_padding_off(self):
        ast.parse(vsgen.build_script({"chain": [filt("temporalfix_classic", pad_multiple=0)]}, "in.mkv"))


class ChromaFilters(unittest.TestCase):
    def test_chroma_filters_generate_valid_python(self):
        for fid, params in (("chromashift", {"x": 0.5, "y": -1}), ("chromasnap", {}), ("chromasnap", {"show": "U"}), ("chromasnap", {"show": "V", "mix": 0.5})):
            ast.parse(vsgen.build_script({"chain": [filt(fid, **params)]}, "in.mkv"))

    def test_chromasnap_returns_original_format(self):
        s = vsgen.build_script({"chain": [filt("chromasnap")]}, "in.mkv")
        self.assertIn("format=_gf_f.id", s)
        self.assertIn("CopyFrameProps", s)


class CacheLimit(unittest.TestCase):
    def test_cache_limit_is_only_written_when_set(self):
        off = vsgen.build_script({"chain": []}, "a.mkv")
        on = vsgen.build_script({"chain": [], "cache_mb": 1024}, "a.mkv")
        ast.parse(on)
        self.assertNotIn("max_cache_size", off)
        self.assertIn("core.max_cache_size = 1024", on)
        self.assertIn("core.max_cache_size = 512", vsgen.build_script({"chain": [], "cache_mb": 512}, "a.mkv", mode="preview_out", count=100))


if __name__ == "__main__":
    unittest.main()


def test_image_input_script():
    import vsgen
    assert vsgen.is_image("C:/x/Cat.PNG") and not vsgen.is_image("C:/x/movie.mkv")
    for mode in ("preview_src", "preview_out", "encode"):
        s = vsgen.build_script({}, "C:/x/cat.png", mode=mode)
        compile(s, "gen", "exec")
        assert "_fpng().Write" in s and "vs.RGB24" in s and "y4m" not in s
    s = vsgen.build_script({}, "C:/x/movie.mkv", mode="encode")
    assert "_fpng().Write" not in s                      # videos are untouched
    cfg = {"post": [{"type": "filter", "id": "colorgrade", "enabled": True, "params": {}}]}
    s = vsgen.build_script(cfg, "C:/x/cat.png", mode="encode")
    assert s.index("YUV444") < s.index("vs.RGB24", s.index("POST filters"))
