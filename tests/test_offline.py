"""Recommended models, and downloading to and installing from a folder."""
import hashlib
import json
import os
import tempfile
import threading
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from model_testing import catalog, offline
from model_testing.ollama_client import Cancelled, ModelInfo, OllamaError, library_path, MODEL_NAME, too_old
from model_testing.model_facts import countries
from model_testing.tuning import Hardware

GB = 2**30
WEIGHTS = bytes(range(256)) * 12000  # about 3 MB, so it takes several reads
CONFIG = json.dumps({"requires": "0.40.0", "model_type": "4.2B"}).encode()


def digest(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


class FakeLibrary:
    """Stands in for registry.ollama.ai with one model, tiny:1b."""

    def __init__(self, drop_after=None, damaged=False):
        self.ranges = []
        self.blobs = {digest(d): d for d in (WEIGHTS, CONFIG)}
        manifest = json.dumps({
            "config": {"digest": digest(CONFIG), "size": len(CONFIG)},
            "layers": [{"digest": digest(WEIGHTS), "size": len(WEIGHTS)}]}).encode()
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                if self.path == "/v2/library/tiny/manifests/1b":
                    data, start = manifest, 0
                elif self.path.rsplit("/", 1)[-1] in fake.blobs:
                    data = fake.blobs[self.path.rsplit("/", 1)[-1]]
                    start = int(self.headers["Range"][6:-1])
                    fake.ranges.append(start)
                else:
                    self.send_error(404)
                    return
                self.send_response(206 if start else 200)
                self.send_header("Content-Length", str(len(data) - start))
                self.end_headers()
                body = data[start:]
                if damaged and data is WEIGHTS:
                    body = b"x" * len(body)
                if drop_after and data is WEIGHTS and start == 0:
                    body = body[:drop_after]  # the connection breaks part way
                self.wfile.write(body)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)

    def __enter__(self):
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{self.server.server_port}"
        self.patches = [mock.patch("model_testing.offline.REGISTRY", url),
                        mock.patch("model_testing.ollama_client.REGISTRY", url)]
        for p in self.patches:
            p.start()
        return self

    def __exit__(self, *exc):
        for p in self.patches:
            p.stop()
        self.server.shutdown()
        self.server.server_close()


class Recommended(unittest.TestCase):
    def test_everything_suggested_fits(self):
        for vram, ram in ((0, 4), (0, 16), (4, 31), (24, 64)):
            hw = Hardware("gpu" if vram else "", vram * GB, ram * GB, 8)
            picks = catalog.recommended(hw)
            self.assertTrue(picks)
            for pick, _rank, _speed in picks:
                self.assertLess(pick.size_bytes, 0.85 * (vram + ram) * GB)
            ranks = [rank for _, rank, _ in picks]
            self.assertEqual(ranks, sorted(ranks))

    def test_each_kind_of_computer_gets_about_25(self):
        offered = {name: {p.name for p, _, _ in catalog.recommended(hw)}
                   for name, hw in catalog.COMPUTERS.items()}
        for name, names in offered.items():
            self.assertIn(len(names), range(22, 28), name)
        self.assertEqual(len(catalog.MODELS), 50)
        self.assertEqual(set().union(*offered.values()), {p.name for p in catalog.MODELS})
        makers = [p.countries for p in catalog.MODELS]
        self.assertGreater(makers.count(["USA"]), 30)
        self.assertGreater(makers.count(["France"]), 7)

    def test_speed_groups(self):
        laptop = Hardware("gpu", 4 * GB, 31 * GB, 10)
        names = {p.name: speed.split(":")[0] for p, _, speed in catalog.rated(laptop)}
        self.assertEqual(names["qwen3.5:4b"], "Fast")
        self.assertEqual(names["qwen3.6:35b"], "Good")  # big, but reads little per token
        self.assertEqual(names["qwen3.5:9b"], "Slow")
        self.assertEqual(names["qwen3.8:27b"], "Very slow")  # fits in memory, but far too slow
        self.assertEqual(names["gpt-oss:120b"], "Too big")
        offered = [p.name for p, _, _ in catalog.recommended(laptop)]
        self.assertIn("qwen3.6:35b", offered)
        self.assertNotIn("qwen3.5:9b", offered)
        self.assertIn("inkling-2-mini:26b-a5b", offered)  # slow, but worth the wait
        small = [p.name for p, _, _ in catalog.recommended(Hardware("", 0, 8 * GB, 4))]
        self.assertNotIn("inkling-2-mini:26b-a5b", small)  # would not fit

    def test_every_model_can_be_listed(self):
        for hw in (Hardware("", 0, 4 * GB, 2), Hardware("gpu", 96 * GB, 256 * GB, 32)):  # extremes
            self.assertEqual({p for p, _, _ in catalog.rated(hw)}, set(catalog.MODELS))
        tiny = {p.name: label for p, _, label in catalog.rated(Hardware("", 0, 4 * GB, 2))}
        self.assertIn("Too big", tiny["gpt-oss:120b"])

    def test_good_for_and_can_do(self):
        self.assertEqual(catalog.good_for("qwen3-coder:30b"), "Coding")
        self.assertEqual(catalog.good_for("gemma4:12b-tuned"), "General")
        self.assertEqual(catalog.good_for("qwen4"), "Coding, agents")
        self.assertEqual(catalog.good_for("someone/else:7b"), "—")

    def test_copies_count_as_their_original(self):
        def info(name, size, params, quant="Q4", family="f"):
            return ModelInfo(name, family, params, quant, size_bytes=size)
        models = [info("gpt-64k:latest", 13793441596, "20.9B"),
                  info("hf.co/unsloth/Qwen3.8-27B-GGUF:UD-IQ3_XXS", 11866007824, "27.3B", "IQ3"),
                  info("mine:latest", 11866007811, "27.3B", "IQ3"),
                  info("other:latest", 11866007811, "27.3B", "IQ3", "another"),
                  info("same-size:latest", 13793441596, "70B")]
        self.assertEqual([catalog.good_for(m.name, models) for m in models],
                         ["Reasoning", "Coding, general", "Coding, general", "—", "—"])
        self.assertEqual(catalog.can_do("gemma4:12b"), "tools, images, audio, thinking")
        self.assertEqual(catalog.can_do("phi4:14b"), "text only")
        self.assertEqual(catalog.can_do("someone/else:7b"), "—")
        # What Ollama reports wins over the list.
        self.assertEqual(catalog.can_do("phi4:14b", ["completion", "vision"]), "images")
        self.assertEqual(catalog.can_do("gemma4:12b", ["completion"]), "text only")
        words = {"tools", "images", "audio", "thinking"}
        for p in catalog.MODELS:
            self.assertTrue(set(filter(None, p.can_do.split(", "))) <= words, p.name)

    def test_catalog_entries(self):
        names = [p.name for p in catalog.MODELS]
        self.assertEqual(len(names), len(set(names)))
        for p in catalog.MODELS:
            self.assertTrue(MODEL_NAME.fullmatch(p.name) and ":" in p.name, p.name)
            self.assertTrue(0 < p.active <= 1)

            self.assertTrue(p.countries, p.name)
            self.assertRegex(p.released, r"^~?20\d\d-\d\d(-\d\d)?$", p.name)
            self.assertIn(p.countries[0], p.details())

    def test_countries_include_the_original_model(self):
        self.assertEqual(countries("bonsai-2:9b"), ["USA", "China"])  # made from Qwen
        self.assertEqual(countries("mimo-v2.6:9b"), ["China"])
        self.assertEqual(countries("nemotron-3.5-bolt:e4b"), ["USA"])
        self.assertEqual(countries("ministral-3:3b"), ["France"])
        self.assertEqual(countries("something-new:1b"), [])

    def test_versions(self):
        self.assertTrue(too_old("0.40.22", "0.40.25"))
        self.assertTrue(too_old("0.9.9", "0.10.0"))
        self.assertFalse(too_old("0.40.22", "0.40.22"))
        self.assertFalse(too_old("0.41.0-rc1", "0.40.25"))
        self.assertFalse(too_old("", "0.40.25") or too_old("0.1.0", ""))

    def test_library_path(self):
        self.assertEqual(library_path("qwen3.5:4b"), ("library/qwen3.5", "4b"))
        self.assertEqual(library_path("user/model"), ("user/model", "latest"))
        for other in ("hf.co/org/model", "hf.co/model"):
            with self.assertRaises(OllamaError):
                library_path(other)


class Folder(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = os.path.join(temp.name, "models")

    def weights(self):
        return offline._blob_path(self.folder, digest(WEIGHTS))

    def test_download_and_list(self):
        seen = []
        with FakeLibrary() as library:
            offline.download_model("tiny:1b", self.folder, lambda *a: seen.append(a))
            total = len(WEIGHTS) + len(CONFIG)
            self.assertEqual(seen[-1], ("success", total, total))
            (model,) = offline.list_folder(self.folder)
            self.assertEqual((model.name, model.size_bytes, model.complete, model.requires, model.params),
                             ("tiny:1b", total, True, "0.40.0", "4.2B"))
            library.ranges.clear()
            offline.download_model("tiny:1b", self.folder)
            self.assertEqual(library.ranges, [])  # nothing is fetched twice
            with open(self.weights(), "r+b") as f:
                f.write(b"damage")
            offline.download_model("tiny:1b", self.folder)  # notices and repairs
            with open(self.weights(), "rb") as f:
                self.assertEqual(f.read(), WEIGHTS)
        os.remove(self.weights())
        self.assertFalse(offline.list_folder(self.folder)[0].complete)

    def test_dropped_connection_continues(self):
        with FakeLibrary(drop_after=2_000_000) as library:
            offline.download_model("tiny:1b", self.folder)
            self.assertIn(2_000_000, library.ranges)
        self.assertTrue(offline.list_folder(self.folder)[0].complete)

    def test_stop_and_continue(self):
        with FakeLibrary() as library:
            checks = iter([False, False, True])
            with self.assertRaises(Cancelled):
                offline.download_model("tiny:1b", self.folder, None, lambda: next(checks, True))
            self.assertEqual(offline.list_folder(self.folder), [])
            library.ranges.clear()
            offline.download_model("tiny:1b", self.folder)
            self.assertTrue(any(library.ranges))  # carried on instead of starting over
        self.assertTrue(offline.list_folder(self.folder)[0].complete)

    def test_problems_are_explained(self):
        with FakeLibrary(damaged=True):
            with self.assertRaisesRegex(OllamaError, "damaged"):
                offline.download_model("tiny:1b", self.folder)
            with self.assertRaisesRegex(OllamaError, "no model called"):
                offline.download_model("missing:1b", self.folder)
        with FakeLibrary(), mock.patch("shutil.disk_usage", return_value=mock.Mock(free=10)):
            with self.assertRaisesRegex(OllamaError, "Not enough space"):
                offline.download_model("tiny:1b", self.folder + "2")
        with mock.patch("model_testing.ollama_client.REGISTRY", "http://127.0.0.1:9"):
            with self.assertRaisesRegex(OllamaError, "Can't reach"):
                offline.download_model("tiny:1b", self.folder)

    def test_delete_keeps_what_others_use(self):
        with FakeLibrary():
            offline.download_model("tiny:1b", self.folder)
        # Another library's model that shares the weights but not the other file.
        other = os.path.join(self.folder, "manifests", "hf.co", "someone", "same", "latest")
        os.makedirs(os.path.dirname(other))
        with open(other, "w", encoding="utf-8") as f:
            json.dump({"layers": [{"digest": digest(WEIGHTS), "size": len(WEIGHTS)}]}, f)
        self.assertEqual(offline.delete_saved_model(self.folder, "tiny:1b"), len(CONFIG))
        self.assertEqual(offline.list_folder(self.folder), [])
        self.assertTrue(os.path.exists(self.weights()))
        os.remove(other)
        with FakeLibrary():
            offline.download_model("tiny:1b", self.folder)
        self.assertEqual(offline.delete_saved_model(self.folder, "tiny:1b"), len(WEIGHTS) + len(CONFIG))
        self.assertEqual(os.listdir(os.path.join(self.folder, "blobs")), [])
        with self.assertRaisesRegex(OllamaError, "Could not delete"):
            offline.delete_saved_model(self.folder, "tiny:1b")

    def test_bad_folders_are_harmless(self):
        self.assertEqual(offline.list_folder(self.folder), [])
        path = os.path.join(offline._store(self.folder), "library", "evil")
        os.makedirs(path)
        for tag, text in (("a", "not json"), ("b", "[]"), ("c", json.dumps(
                {"config": {"digest": "sha256:../../x", "size": 1}, "layers": []}))):
            with open(os.path.join(path, tag), "w", encoding="utf-8") as f:
                f.write(text)
        self.assertEqual(offline.list_folder(self.folder), [])

    def test_offers_only_the_chosen_model(self):
        with FakeLibrary():
            offline.download_model("tiny:1b", self.folder)

        def get(address, path, **headers):
            return urllib.request.urlopen(
                urllib.request.Request(f"http://{address}{path}", headers=headers), timeout=5)
        with offline._library(self.folder, "tiny:1b") as address:
            blob = f"/v2/library/tiny/blobs/{digest(WEIGHTS)}"
            with get(address, blob) as r:
                self.assertEqual(r.read(), WEIGHTS)
                self.assertEqual(r.headers["Location"], blob)
            with get(address, blob, Range="bytes=100-199") as r:
                self.assertEqual((r.status, r.read()), (206, WEIGHTS[100:200]))
            for path in ("/", "/v2/library/tiny/manifests/2b", "/../../etc/passwd"):
                with self.assertRaises(urllib.error.HTTPError) as caught:
                    get(address, path)
                caught.exception.close()

    def test_install_restores_the_name(self):
        with FakeLibrary():
            offline.download_model("tiny:1b", self.folder)
        with mock.patch("model_testing.offline.pull_model") as pull, \
                mock.patch("model_testing.offline._request_json") as copy, \
                mock.patch("model_testing.offline.delete_model") as delete:
            offline.install_model("http://h", "tiny:1b", self.folder)
        temporary = pull.call_args[0][1].removeprefix("http://")
        self.assertRegex(temporary, r"^127\.0\.0\.1:\d+/library/tiny:1b$")
        self.assertEqual(copy.call_args[0][2], {"source": temporary, "destination": "tiny:1b"})
        delete.assert_called_once_with("http://h", temporary)
        with self.assertRaisesRegex(OllamaError, "can't be read"):
            offline.install_model("http://h", "missing:1b", self.folder)


if __name__ == "__main__":
    unittest.main()
