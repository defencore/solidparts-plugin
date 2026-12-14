import os
import sys
import unittest
from unittest.mock import patch

import smoke


class LauncherTests(unittest.TestCase):
    @patch.dict(os.environ, SOLIDCRAFT_CLI=sys.executable, SOLIDCRAFT_NO_DOWNLOAD="1")
    def test_launcher_does_not_inherit_its_own_override(self):
        self.assertEqual(smoke.cli_path(), sys.executable)
        result = smoke.run_cli(
            smoke.cli_path(), "-c",
            "import os; print(os.getenv('SOLIDCRAFT_CLI'), os.getenv('SOLIDCRAFT_NO_DOWNLOAD'))",
            text=True, capture_output=True,
        )
        self.assertEqual(result.stdout.strip(), "None 1")
        self.assertEqual(os.environ["SOLIDCRAFT_CLI"], sys.executable)
