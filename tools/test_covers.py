"""Check the interactive catalog's category tiles without the live site."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

import covers


class CoverTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.package = Path(folder.name)
        self.catalog = {
            "groups": [
                {"id": "part", "parent": "", "name": "Parts"},
                {"id": "part/a", "parent": "part", "name": "A"},
                {"id": "part/b", "parent": "part", "name": "B"},
                {"id": "parts", "parent": "", "name": "Other"},
                {"id": "empty", "parent": "", "name": "Empty"},
            ],
            "items": [],
        }
        self.parts = []
        for i, group in enumerate(["part/a", "part/a", "part/b", "parts"]):
            name = f"p{i}"
            image = f"{name}.png"
            Image.new("RGBA", (160, 100), (40 * i, 100, 220, 160)).save(self.package / image)
            self.catalog["items"].append({"id": name, "group": group})
            self.parts.append({"const": name, covers.IMAGE: image})

    def test_all_options_illustrated_and_counts_follow_group_boundaries(self):
        rows = covers.choices(self.catalog, self.parts[::-1], self.package)
        self.assertEqual([row["title"] for row in rows],
                         ["All parts · 4", "Parts · 3", "A · 2", "B · 1", "Other · 1"])
        for row in rows:
            self.assertEqual(set(row), {"const", "title", covers.IMAGE})
            self.assertTrue((self.package / row[covers.IMAGE]).is_file())
        self.assertEqual([row[covers.IMAGE] for row in rows[2:]], ["p0.png", "p2.png", "p3.png"])
        with Image.open(self.package / rows[0][covers.IMAGE]) as image:
            self.assertEqual(image.size, (320, 320))
            self.assertEqual(image.getpixel((0, 0))[3], 0)
            centers = [image.getpixel((x, y)) for y in (80, 240) for x in (80, 240)]
            # Premultiplying alpha during resampling can round a channel by one.
            for red, expected in zip(sorted(pixel[0] for pixel in centers), (0, 40, 80, 120)):
                self.assertAlmostEqual(red, expected, delta=1)
            self.assertEqual({pixel[3] for pixel in centers}, {160})

    def test_budget_prioritizes_all_parts_and_reuses_available_images(self):
        used = {part[covers.IMAGE] for part in self.parts}
        for extra in (0, 1):
            with patch.object(covers, "PICTURE_LIMIT", len(used) + extra):
                rows = covers.choices(self.catalog, self.parts, self.package)
            self.assertEqual(len({row[covers.IMAGE] for row in rows} - used), extra)
            self.assertEqual(rows[0][covers.IMAGE] not in used, bool(extra))

    def test_merge_only_the_overflow_and_keep_featured_individual(self):
        items = [{"id": key, "group": "motion/gears"}
                 for key in ["a", "b", "c", "d", "spur-gear"]]
        data = {"items": items, "groups": [{"id": "motion/gears", "parent": "motion"}]}
        for limit, expected in [(7, []), (6, [2]), (5, [3]), (4, [4])]:
            with self.subTest(limit=limit), patch.object(covers, "PICTURE_LIMIT", limit):
                groups = list(covers.picture_groups(data))
                self.assertEqual([len(g) for g in groups if len(g) > 1], expected)
                self.assertIn([items[-1]], groups)
                self.assertCountEqual([item for g in groups for item in g], items)

    def test_never_share_artwork_across_categories(self):
        # One render per leaf is sufficient when no room remains for extra covers.
        with patch.object(covers, "PICTURE_LIMIT", 3):
            self.assertEqual(len(list(covers.picture_groups(self.catalog))), 3)
        with patch.object(covers, "PICTURE_LIMIT", 2):
            with self.assertRaisesRegex(ValueError, "ZIP limit"):
                list(covers.picture_groups(self.catalog))

    def test_large_montage_keeps_every_product_visible(self):
        items = [{"id": str(n), "group": "cnc/machines"} for n in range(7)]
        with patch.object(covers, "PICTURE_LIMIT", 1):
            groups = list(covers.picture_groups({"items": items, "groups": []}))
        self.assertEqual(groups, [items])
        images = []
        for i in range(len(items)):
            path = self.package / f"machine-{i}.png"
            Image.new("RGBA", (10, 10), (i, 30, 90, 255)).save(path)
            images.append(path)
        name = covers.montage(self.package, "machines", images)
        with Image.open(self.package / name) as image:
            colors = {color for count, color in image.getcolors() if count == 100}
            self.assertEqual(colors, {(i, 30, 90, 255) for i in range(len(items))})
            self.assertEqual(image.getpixel((160, 266)), (6, 30, 90, 255))
