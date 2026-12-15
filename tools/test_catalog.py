"""Exercise the catalog builder without a network connection or CAD runtime."""

import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import zstandard

import catalog


def write_design(path, marker, extra=False):
    doc = json.dumps({"format": "solidcraft/90", "features": [{"name": marker}]}).encode()
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("container.json", '{"format":"solidcraft-container/1"}')
        archive.writestr("document.json", doc)
        if extra:
            archive.writestr("resource.bin", "unresolved")
    return doc


class CatalogTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.site = Path(directory.name)
        self.out = self.site / "out"
        self.folder = self.site / "data/pin"
        self.folder.mkdir(parents=True)
        self.index = self.site / catalog.INDEX
        self.item = {
            "name": "Pin", "id": "pin", "group": "parts", "standard": "ISO 2340",
            "description": "Clevis pin", "source": "Purchased", "keywords": ["clevis"],
            "image": "data/pin/render.webp",
            "variants": [
                {"id": size, "options": {"Thread": "M6", "Length": size}, "seat": {},
                 "specs": {"Material": "Steel"}, "model": f"data/pin/{size}.sc",
                 "seatModel": "data/pin/tool.sc", "preview": "unused.bin"}
                for size in ("short", "long")
            ],
        }
        self.item["variants"][0]["kitModel"] = "data/pin/kit.sc"
        self.source = {
            "groups": [{"id": "parts", "parent": "", "name": "Parts"}],
            "items": [self.item],
        }
        self.index.write_text(json.dumps(self.source))
        (self.folder / "render.webp").write_bytes(b"original image")
        self.docs = {name: write_design(self.folder / (name + ".sc"), name)
                     for name in ("short", "long", "tool", "kit")}

    def test_offsets_and_assets(self):
        catalog.build(self.site, self.out)
        frames = (self.out / "models.bin").read_bytes()
        index = json.loads((self.out / "catalog.json").read_bytes())
        short, long = index["items"][0]["variants"]
        self.assertEqual(list(short["options"]), ["Thread", "Length"])
        self.assertNotIn("preview", short)
        self.assertNotIn("kitModel", long)
        self.assertEqual(short["seatModel"], long["seatModel"])
        self.assertEqual(short["model"][:2], long["model"][:2])
        self.assertGreater(long["model"][2], 0)
        for name, location in (("short", short["model"]), ("long", long["model"]),
                               ("kit", short["kitModel"]), ("tool", long["seatModel"])):
            start, length, offset, size = location
            block = zstandard.ZstdDecompressor().decompress(frames[start:start + length])
            self.assertEqual(block[offset:offset + size], self.docs[name])
        self.assertEqual((self.out / "images/pin.webp").read_bytes(), b"original image")

    @patch.object(catalog, "CHUNK", 1)
    def test_large_documents_have_separate_frames(self):
        catalog.build(self.site, self.out)
        index = json.loads((self.out / "catalog.json").read_bytes())
        first, second = index["items"][0]["variants"]
        self.assertEqual(second["model"][0], first["model"][1])
        self.assertEqual(second["model"][2], 0)

    def test_deployed_sources_match_the_published_index(self):
        for size in self.item["variants"]:
            data = (self.site / size["model"]).read_bytes()
            size["preview"] = "data/pin/" + hashlib.sha256(b"obj-v5" + data).hexdigest()[:20] + ".bin"
        self.index.write_text(json.dumps(self.source))
        catalog.build(self.site, self.out)
        root = self.site / "checkout/catalog"
        (root / "parts").mkdir(parents=True)
        target = self.folder.rename(root / "parts/pin")
        output = self.site / "from-source"
        catalog.build(self.site, output, source_catalog=root)
        for file in ("catalog.json", "models.bin", "images/pin.webp", "catalog.sha256"):
            self.assertEqual((output / file).read_bytes(), (self.out / file).read_bytes())
        write_design(target / "short.sc", "changed")
        with self.assertRaisesRegex(ValueError, "does not match"):
            catalog.build(self.site, output, source_catalog=root)

    def test_digest_does_not_require_assets(self):
        (self.folder / "tool.sc").unlink()
        catalog.build(self.site, self.out, index_only=True)
        self.assertEqual([p.name for p in self.out.iterdir()], ["catalog.sha256"])
        digest = hashlib.sha256(self.index.read_bytes()).hexdigest()
        self.assertEqual((self.out / "catalog.sha256").read_text(), digest + "\n")

    def test_cache_is_scoped_to_catalog_digest(self):
        cache = self.site / "cache"
        catalog.build(self.site, self.out, cache=cache)
        (self.folder / "tool.sc").unlink()
        catalog.build(self.site, self.out, cache=cache)
        self.index.write_text(json.dumps(self.source, indent=2))
        with self.assertRaises(FileNotFoundError):
            catalog.build(self.site, self.out, cache=cache)

    def test_reject_unsafe_or_duplicate_entries(self):
        for path in ("data/pin/../model.sc", "data/nut/model.sc", "https://example.org/x.sc",
                     "data/pin/%2e%2e/x.sc", "data/pin/x.sc?query"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                catalog.asset(path, "pin", ".sc")
        self.item["variants"][1]["id"] = "short"
        with self.assertRaises(ValueError):
            catalog.select(self.source)

    def test_reject_design_with_unresolved_resources(self):
        write_design(self.folder / "long.sc", "long", extra=True)
        with self.assertRaisesRegex(ValueError, "standalone"):
            catalog.build(self.site, self.out)
        self.assertFalse((self.out / "catalog.sha256").exists())

    def test_reject_inconsistent_snapshot(self):
        def fetch(path, limit):
            data = (self.site / path).read_bytes()
            return data + b" " if path == catalog.INDEX and get.call_count > 1 else data

        with patch.object(catalog, "download", side_effect=fetch) as get:
            with self.assertRaisesRegex(ValueError, "changed"):
                catalog.build(None, self.out)
            self.assertEqual(sum(call.args[0] == "data/pin/tool.sc"
                                 for call in get.call_args_list), 1)
        self.assertFalse((self.out / "catalog.sha256").exists())

    @patch("catalog.time.sleep")
    def test_release_restarts_with_the_new_index(self, sleep):
        index = self.index.read_bytes()
        responses = iter([index, index + b" ", index + b" ", index + b" "])

        def fetch(path, limit):
            return next(responses) if path == catalog.INDEX else (self.site / path).read_bytes()

        with patch.object(catalog, "download", side_effect=fetch):
            catalog.build_remote(self.out)
        sleep.assert_called_once()
        self.assertEqual((self.out / "catalog.sha256").read_text().strip(),
                         hashlib.sha256(index + b" ").hexdigest())

    @patch("catalog.time.sleep")
    def test_release_stops_on_bad_data_or_repeated_changes(self, sleep):
        with patch.object(catalog, "build", side_effect=ValueError("Invalid file")) as build:
            with self.assertRaisesRegex(ValueError, "Invalid file"):
                catalog.build_remote(self.out)
            build.assert_called_once()
        with patch.object(catalog, "build", side_effect=catalog.CatalogChanged()) as build:
            with self.assertRaises(catalog.CatalogChanged):
                catalog.build_remote(self.out)
            self.assertEqual(build.call_count, 3)
            self.assertEqual(sleep.call_count, 2)

    @patch("catalog.time.sleep")
    @patch("catalog.HTTPSConnection")
    def test_retry_temporary_errors_and_refuse_redirects(self, connection, sleep):
        with patch("catalog.connections", catalog.threading.local()):
            client = connection.return_value
            response = client.getresponse.return_value.__enter__.return_value
            response.status, response.length = 200, 0
            response.read.return_value = b"ok"
            client.request.side_effect = [TimeoutError(), None, None]
            self.assertEqual(catalog.download("data/file name.sc", 100), b"ok")
            self.assertEqual(client.request.call_args.args, ("GET", "/data/file%20name.sc"))
            response.status = 302
            with self.assertRaisesRegex(ValueError, "HTTP 302"):
                catalog.download(catalog.INDEX, 100)
            sleep.assert_called_once()


if __name__ == "__main__":
    unittest.main()
