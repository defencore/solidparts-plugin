from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

import build
import covers


class PickerTests(unittest.TestCase):
    def test_large_catalog_fits_installer_and_keeps_every_product(self):
        # Include a branch larger than one page and enough products to
        # exceed a four-tiles-per-image layout, as in the 1,064-family catalog.
        groups, items = [], []
        branches = [(105, 18), (125, 21), (28, 4), (33, 7), (77, 13), (399, 32), (229, 14), (28, 4),
                    (28, 4), (12, 4)]
        for i, (count, leaves) in enumerate(branches):
            parent = f"branch-{i}"
            groups.append({"id": parent, "name": f"Parent {i}", "parent": ""})
            groups.extend({"id": f"{parent}/group-{j}", "name": f"Group {j}", "parent": parent}
                          for j in range(leaves))
            for j in range(count):
                key = f"mechanical-part-{i}-{j}"
                items.append({"id": key, "name": f"Mechanical part {i}-{j}", "standard": "Metric" if j else "ISO 4762",
                              "group": f"{parent}/group-{j % leaves}", "image": f"data/{key}/render.png",
                              "variants": [{"id": "m6"}]})
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            package = root / "plugin"
            package.mkdir()
            (root / "images").mkdir()
            for i, item in enumerate(items):
                color = (i // 256, i % 256, 200, 255)
                Image.new("RGBA", (8, 8), color).save(root / "images" / (item["id"] + ".png"))
            with patch.object(build, "PACKAGE", package), patch.object(build, "BUILD", root):
                manifest = build.manifest({"groups": groups, "items": items}, "1.0.3")
            self.assertLessEqual(len(build.compact(manifest)), 128 * 1024)
            entries = manifest["runtime"]["entries"]
            fields = entries[0]["input_schema"]["properties"]
            api = entries[1]["input_schema"]["properties"]
            self.assertIn("part", api)
            self.assertNotIn("part_2", api)
            self.assertNotIn("page", api)
            categories = fields["category"]["oneOf"]
            self.assertEqual(fields["page"]["x-solidcraft-visible-when"]["in"], ["all", "branch-5"])
            pages = [p["const"] for p in fields["page"]["oneOf"]]
            self.assertEqual(pages, ["part", "part_2", "part_3", "part_4", "part_5", "part_6"])
            self.assertEqual(fields["fresh"]["x-solidcraft-visible-when"]["any"],
                             [{"field": key, "eq": "__new"} for key in pages])
            parts = {}
            leaves = {}
            groups_by_item = {item["id"]: item["group"] for item in items}
            for key in pages:
                rows = fields[key]["oneOf"]
                self.assertLessEqual(len(rows), 256)
                self.assertEqual(rows[-1]["const"], "__new")
                rules = fields[key]["x-solidcraft-visible-when"]["any"]
                self.assertEqual(rules[0], {"field": "page", "eq": key})
                for row in rows[:-1]:
                    self.assertNotIn(row["const"], parts)
                    parts[row["const"]] = row
                    group = groups_by_item[row["const"]]
                    self.assertNotIn("x-solidcraft-when", row)
                    self.assertIn(group, rules[1]["in"])
                    self.assertEqual(leaves.setdefault(group, key), key)
            files = {p.relative_to(package).as_posix() for p in package.rglob("*.png")}
            self.assertEqual(files, {row[covers.IMAGE] for row in [*categories, *parts.values()]})
            self.assertEqual(len(files) + 3, 256)
            self.assertEqual(categories[0]["title"], "All parts · 1064")
            self.assertEqual(set(parts), {item["id"] for item in items})
            by_image = {}
            for i, item in enumerate(items):
                part = parts[item["id"]]
                group = item["group"]
                suffix = " · ISO 4762" if item["standard"] == "ISO 4762" else ""
                self.assertEqual(part["title"], item["name"] + suffix)
                path = part[covers.IMAGE]
                self.assertEqual(by_image.setdefault(path, group), group)
                with Image.open(package / path) as image:
                    self.assertIn((i // 256, i % 256, 200, 255), {c for _, c in image.getcolors()})
            self.assertEqual(len(by_image), covers.PICTURE_LIMIT - 1 - len(branches))

    def test_single_large_branch_also_leaves_room_for_synced_families(self):
        items = [{"id": f"p{i}", "group": "motion/gears"} for i in range(256)]
        self.assertEqual(build.part_pages(items[:255]), {"part": items[:255]})
        self.assertEqual(build.part_pages(items), {"part": items[:255], "part_2": items[255:]})

    def test_display_disambiguates_families_with_the_same_name(self):
        group = {"id": "cnc", "name": "CNC", "parent": ""}
        items = [{"id": f"column-{size}", "group": "cnc", "name": "Bridge upright",
                  "standard": f"{size} mm"} for size in (199, 289, 409)]
        images = {item["id"]: "columns.png" for item in items}
        with patch.object(build, "pictures", return_value=(images, None)):
            fields = build.picker_fields({"items": items, "groups": [group]})
        self.assertEqual([r["title"] for r in fields["part"]["oneOf"][:-1]],
                         [f"Bridge upright · {size} mm" for size in (199, 289, 409)])

    def test_one_direct_illustrated_command(self):
        with tempfile.TemporaryDirectory() as folder:
            package = Path(folder)
            (package / "images").mkdir()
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
