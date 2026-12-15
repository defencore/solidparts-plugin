from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

import build


class PickerTests(unittest.TestCase):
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
            self.assertEqual(fields["part"]["default"], "nut")
            self.assertEqual(fields["method"]["default"], "auto")
            self.assertNotIn("x-solidcraft-help", fields["part"])
            for key in ("category", "part"):
                for choice in fields[key]["oneOf"]:
                    with Image.open(package / choice["x-solidcraft-image"]) as art:
                        art.verify()
