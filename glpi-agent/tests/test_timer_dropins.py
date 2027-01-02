"""Tests for the daily timer's drop-ins. Run: python3 -m unittest discover -s glpi-agent/tests"""
import pathlib
import unittest

UNITS = pathlib.Path(__file__).resolve().parents[1] / "root/etc/systemd/system"

# What systemd keeps as a list, which an empty assignment clears before a drop-in sets its own.
# Anything else takes its last value, and systemd logs an empty one as a parse failure at every reload.
LISTS = {"OnCalendar", "OnActiveSec", "OnBootSec", "OnStartupSec", "OnUnitActiveSec", "OnUnitInactiveSec"}


class DropIns(unittest.TestCase):
    def test_only_a_list_setting_is_reset(self):
        found = sorted(UNITS.glob("*.timer.d/*.conf"))
        self.assertTrue(found, "no timer drop-in to check")
        for path in found:
            for number, line in enumerate(path.read_text().splitlines(), 1):
                key, equals, value = line.partition("=")
                if equals and not value.strip() and not line.lstrip().startswith("#"):
                    self.assertIn(key.strip(), LISTS, f"{path.name}:{number} resets {key.strip()}, which is not a list")


if __name__ == "__main__":
    unittest.main()
