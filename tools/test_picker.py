from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

import build
import covers


class PickerTests(unittest.TestCase):
    def test_large_catalog_fits_installer_and_keeps_every_product(self):
        parents = [{"id": f"p{i}", "name": f"Parent {i}", "parent": ""} for i in range(6)]
        leaves = [{"id": f"p{i % 6}/g{i}", "name": f"Group {i}", "parent": f"p{i % 6}"}
                  for i in range(18)]
        items = [{"id": f"part-{i}", "name": f"Part {i}", "group": leaves[i % len(leaves)]["id"],
                  "image": f"data/part-{i}/render.png", "variants": [{"id": "m6"}]} for i in range(279)]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            package = root / "plugin"
            (package / "pictures").mkdir(parents=True)
            (root / "images").mkdir()
            for i, item in enumerate(items):
                color = (i // 256, i % 256, 200, 255)
                Image.new("RGBA", (8, 8), color).save(root / "images" / (item["id"] + ".png"))
            with patch.object(build, "PACKAGE", package), patch.object(build, "BUILD", root):
                entries = build.manifest({"groups": parents + leaves, "items": items}, "1.0.3")["runtime"]["entries"]
            fields = entries[0]["input_schema"]["properties"]
            api = entries[1]["input_schema"]["properties"]
            self.assertIn("part", api)
            self.assertNotIn("part_2", api)
            self.assertNotIn("page", api)
            categories = fields["category"]["oneOf"]
            self.assertEqual(fields["page"]["x-solidcraft-visible-when"]["in"], ["all"])
            pages = [p["const"] for p in fields["page"]["oneOf"]]
            self.assertEqual(pages, ["part", "part_2"])
            self.assertEqual(fields["fresh"]["x-solidcraft-visible-when"]["any"],
                             [{"field": key, "eq": "__new"} for key in pages])
            parts = {}
            for key in pages:
                rows = fields[key]["oneOf"]
                self.assertLessEqual(len(rows), 256)
                self.assertEqual(rows[-1]["const"], "__new")
                rules = fields[key]["x-solidcraft-visible-when"]["any"]
                self.assertEqual(rules[0], {"field": "page", "eq": key})
                for row in rows[:-1]:
                    self.assertNotIn(row["const"], parts)
                    parts[row["const"]] = row
                    self.assertTrue(set(row["x-solidcraft-when"]["in"][1:]).issubset(rules[1]["in"]))
            files = {p.relative_to(package).as_posix() for p in package.rglob("*.png")}
            self.assertEqual(files, {row[covers.IMAGE] for row in [*categories, *parts.values()]})
            self.assertEqual(len(files) + 3, 256)
            self.assertEqual(categories[0]["title"], "All parts · 279")
            self.assertEqual(set(parts), {item["id"] for item in items})
            by_image = {}
            for i, item in enumerate(items):
                part = parts[item["id"]]
                group = item["group"]
                self.assertEqual(part["title"], item["name"])
                self.assertEqual(part["x-solidcraft-when"]["in"], ["all", group.split("/")[0], group])
                path = part[covers.IMAGE]
                self.assertEqual(by_image.setdefault(path, group), group)
                with Image.open(package / path) as image:
                    self.assertIn((i // 256, i % 256, 200, 255), {c for _, c in image.getcolors()})
            self.assertEqual(len(by_image), 246)

    def test_single_large_branch_also_leaves_room_for_synced_families(self):
        items = [{"id": f"p{i}", "group": "motion/gears"} for i in range(256)]
        self.assertEqual(build.part_pages(items[:255]), {"part": items[:255]})
        self.assertEqual(build.part_pages(items), {"part": items[:255], "part_2": items[255:]})

    def test_one_direct_illustrated_command(self):
        with tempfile.TemporaryDirectory() as folder:
            package = Path(folder)
            (package / "images").mkdir()
            (package / "pictures").mkdir()
            Image.new("RGB", (60, 60), "#265272").save(package / "images/nut.png")
            data = {"groups": [{"id": "fasteners", "parent": "", "name": "Fasteners"}], "items": [
                {"id": "nut", "name": "Nut", "group": "fasteners", "image": "data/nut/nut.png",
                 "variants": [{"id": "m6"}]}]}
            with patch.object(build, "PACKAGE", package), patch.object(build, "BUILD", package):
                runtime = build.manifest(data, "1.0.0")["runtime"]
            self.assertNotIn("ui", runtime)
            visible = [e for e in runtime["entries"] if e.get("host_ui", True)]
            self.assertEqual([e["name"] for e in visible], ["pick"])
            self.assertEqual(visible[0]["slots"][0]["label"], "SolidParts")
            schema = visible[0]["input_schema"]
            self.assertEqual(schema["x-solidcraft-submit-label"], "Insert")
            fields = schema["properties"]
            self.assertNotIn("page", fields)
            self.assertEqual(fields["part"]["default"], "nut")
            self.assertEqual(fields["method"]["default"], "auto")
            self.assertNotIn("x-solidcraft-help", fields["part"])
            for key in ("category", "part"):
                for choice in fields[key]["oneOf"]:
                    with Image.open(package / choice["x-solidcraft-image"]) as art:
                        art.verify()
