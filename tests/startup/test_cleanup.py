"""Disabling or uninstalling the plugin gives OctoPrint its own settings back.

``on_after_startup`` changes OctoPrint's serial settings and terminal filters, and ``cleanup_due_to_uninstall`` undoes
that. It took G4 and G30, which are OctoPrint's own, off the long running commands, left the list of commands that need
a checksum empty, and gave a user with a terminal filter of their own none of OctoPrint's back.

Needs OctoPrint importable: run with a rig's own interpreter, from this directory,

    PYTHONDONTWRITEBYTECODE=1 <venv>/bin/python -m unittest test_cleanup -v
"""
import copy
import importlib
import logging
import os
import shutil
import sys
import tempfile
import types
import unittest
from unittest import mock

from octoprint.settings import default_settings

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
bgs = importlib.import_module("octoprint_bettergrblsupport")

# OctoPrint's defaults for what the plugin changes, the same on 1.11 and 2.0
SERIAL = dict(longRunningCommands=["G4", "G28", "G29", "G30", "G32", "M400", "M226", "M600"],
              checksumRequiringCommands=["M110"], encoding="ascii", sanityCheckTools=True)
TIMEOUTS = {"idle": 2, "long": 5}
MINE = {"name": "My own filter", "regex": "^mine"}


class Settings:
    """OctoPrint's plugin settings over two dicts, the global one keyed by path."""

    def __init__(self, folder, values, globals_):
        self.folder, self.values, self.globals = folder, values, globals_

    def get(self, path):
        return self.values.get(path[0])

    def get_boolean(self, path):
        return bool(self.values.get(path[0]))

    def set(self, path, value, **kwargs):
        self.values[path[0]] = value

    set_boolean = set

    def global_get(self, path):
        value = self.globals.get(tuple(path))
        if value is None and path == ["terminalFilters"]:
            value = default_settings["terminalFilters"]
        return copy.deepcopy(value)

    def global_set(self, path, value, **kwargs):
        self.globals[tuple(path)] = copy.deepcopy(value)

    global_set_boolean = global_set

    def global_remove(self, path):
        self.globals.pop(tuple(path), None)

    def global_get_basefolder(self, name):
        return self.folder

    def save(self, **kwargs):
        pass


class Cleanup(unittest.TestCase):
    def round_trip(self, two, **changed):
        """OctoPrint's serial settings before the first start, while the plugin runs, and after the cleanup."""
        root = ("plugins", "serial_connector") if two else ("serial", )
        before = {root + (k, ): v for k, v in dict(SERIAL, **changed).items()}
        before.update({root + ("maxCommunicationTimeouts", k): v for k, v in TIMEOUTS.items()})
        before[root + (("sendChecksum", ) if two else ("neverSendChecksum", ))] = "print" if two else False
        self.settings.globals.update(copy.deepcopy(before))
        with mock.patch.object(bgs._bgs, "is_octoprint_compatible", lambda *a: two):
            self.plugin.on_after_startup()
            during = copy.deepcopy(self.settings.globals)
            bgs._bgs.cleanup_due_to_uninstall(self.plugin, remove_profile=False)
        self.assertEqual([k for k in before if before[k] == during[k]], [])      # de-vacuum: the plugin changed each one
        return before, {k: self.settings.globals.get(k) for k in before}

    def setUp(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        with open(os.path.join(folder, "_bgs.profile"), "w") as f:
            f.write("id: _bgs\n")
        p = self.plugin = bgs.BetterGrblSupportPlugin()
        p._logger = logging.getLogger("test.cleanup")
        p._identifier = "bettergrblsupport"
        p._printer = types.SimpleNamespace(is_printing=lambda: False, is_operational=lambda: False)
        p._plugin_manager = types.SimpleNamespace(send_plugin_message=lambda *a, **k: None)
        p._printer_profile_manager = types.SimpleNamespace(get_current_or_default=lambda: {"id": "_bgs"})
        p._settings = self.settings = Settings(folder, dict(p.get_settings_defaults()), {})

    def test_the_serial_settings_are_octoprints_again_on_1x(self):
        before, after = self.round_trip(two=False)
        self.assertEqual(after, before)

    def test_the_serial_settings_are_octoprints_again_on_2x(self):
        before, after = self.round_trip(two=True)
        self.assertEqual(after, before)

    def test_a_checksum_list_that_is_not_empty_stays(self):
        self.settings.values["neverSendChecksum"] = False
        self.settings.globals[("serial", "checksumRequiringCommands")] = ["M110", "M117"]
        with mock.patch.object(bgs._bgs, "is_octoprint_compatible", lambda *a: False):
            self.plugin.on_after_startup()
            bgs._bgs.cleanup_due_to_uninstall(self.plugin, remove_profile=False)
        self.assertEqual(self.settings.globals[("serial", "checksumRequiringCommands")], ["M110", "M117"])

    def test_a_user_with_a_filter_gets_octoprints_filters_back_too(self):
        theirs = default_settings["terminalFilters"] + [MINE]
        self.settings.globals[("terminalFilters", )] = copy.deepcopy(theirs)
        self.round_trip(two=True)
        self.assertEqual(self.settings.globals[("terminalFilters", )], theirs)

    def test_with_no_filter_of_their_own_octoprints_defaults_apply(self):
        self.round_trip(two=True)
        self.assertNotIn(("terminalFilters", ), self.settings.globals)


if __name__ == "__main__":
    unittest.main()
