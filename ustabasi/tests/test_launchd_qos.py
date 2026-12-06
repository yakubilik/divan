"""The launchd jobs run at Standard QoS, never Background.

Every worker and check is a child of the tick job and inherits its QoS. Under
ProcessType Background macOS throttles CPU, I/O and timers: on 5 Dec 2026 Divan's
check.sh ran about four times slower and one of its tests never exited, so a ticket's
check hit the 45-minute ceiling three times in a row.

Run: python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import re
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "bin" / "install-launchd.sh"


class LaunchdQosTest(unittest.TestCase):
    def test_process_type_is_standard(self):
        types = re.findall(r"<key>ProcessType</key><string>(\w+)</string>", SCRIPT.read_text())
        self.assertEqual(types, ["Standard"])


if __name__ == "__main__":
    unittest.main()
