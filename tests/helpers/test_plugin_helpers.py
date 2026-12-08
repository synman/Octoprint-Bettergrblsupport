#!/usr/bin/env python3
"""The plugin helpers (``__plugin_helpers__``): each helper sends the same commands as the API command it backs,
``helper_home`` refuses without sending, ``helper_state`` has its shape, and ``__plugin_load__`` binds all eight.

Needs OctoPrint importable: run with a rig's own interpreter, from this directory,

    PYTHONDONTWRITEBYTECODE=1 <venv>/bin/python -m unittest test_plugin_helpers -v
"""
import importlib
import logging
import os
import re
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
bgs = importlib.import_module("octoprint_bettergrblsupport")
_bgs = importlib.import_module("octoprint_bettergrblsupport._bgs")

GRBL = "[VER:1.1h.20190830:] [OPT:V,15,128]"
HELPERS = {"sleep", "unlock", "reset", "home", "toggle_weak", "backup_settings", "restore_settings", "state", "state_values"}
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
STATE_VALUES = ["Idle", "Run", "Hold", "Jog", "Alarm", "Door", "Check", "Home", "Sleep", "Reset", "N/A"]


class Printer:
    """Records every commands() call; ready/operational/printing are settable."""
    def __init__(self, ready=True, operational=True, printing=False):
        self.sent = []
        self.ready = ready
        self.operational = operational
        self.printing = printing

    def commands(self, cmd, **kwargs):
        self.sent.append((cmd, tuple(sorted(kwargs.items()))))

    def is_ready(self):
        return self.ready

    def is_operational(self):
        return self.operational

    def is_printing(self):
        return self.printing


def make_plugin(state="Idle", printer=None, backup=None):
    p = bgs.BetterGrblSupportPlugin()
    p._logger = logging.getLogger("test")
    p._printer = printer if printer is not None else Printer()
    p._plugin_manager = types.SimpleNamespace(send_plugin_message=lambda *a, **k: None)
    p._identifier = "bettergrblsupport"
    store = {"grblSettingsBackup": backup}
    p._settings = types.SimpleNamespace(
        get=lambda key: store.get(key[0]),
        set=lambda key, value: store.__setitem__(key[0], value),
        save=lambda *a, **k: None,
        get_boolean=lambda key: False,
    )
    p.grblVersion = GRBL
    p.grblState = state
    p.grblSettings = {}
    return p


def api(plugin, command, data=None):
    """Run the API path; flask.jsonify is replaced so the test needs no app context."""
    with mock.patch.object(bgs.flask, "jsonify", side_effect=lambda *a, **k: ("JSON", a, k)):
        return plugin.on_api_command(command, data or {})


class HelpersMatchApi(unittest.TestCase):
    def assert_same_sends(self, command, helper, state="Idle"):
        api_printer, helper_printer = Printer(), Printer()
        with mock.patch("time.sleep"):
            api(make_plugin(state, api_printer), command)
            helper(make_plugin(state, helper_printer))
        self.assertTrue(api_printer.sent, "the API command sent nothing; the comparison proves nothing")
        self.assertEqual(helper_printer.sent, api_printer.sent)

    def test_sleep(self):
        self.assert_same_sends("sleep", lambda p: p.helper_sleep())
        self.assertEqual(Printer().sent, [])

    def test_unlock(self):
        self.assert_same_sends("unlock", lambda p: p.helper_unlock())

    def test_reset(self):
        self.assert_same_sends("reset", lambda p: p.helper_reset())

    def test_home_when_idle_and_alarm(self):
        for state in ("Idle", "Alarm"):
            api_printer, helper_printer = Printer(), Printer()
            api(make_plugin(state, api_printer), "homing")
            self.assertTrue(make_plugin(state, helper_printer).helper_home(), state)
            self.assertEqual(helper_printer.sent, api_printer.sent)
            self.assertEqual(helper_printer.sent, [("$H", ())])

    def test_toggle_weak(self):
        with mock.patch.object(_bgs, "toggle_weak", return_value="Laser Off") as toggle:
            p = make_plugin()
            self.assertEqual(p.helper_toggle_weak(), "Laser Off")
            self.assertEqual(api(p, "toggleWeak"), ("JSON", ({"res": "Laser Off"},), {}))
            self.assertEqual(toggle.call_count, 2)

    def test_backup_settings(self):
        p = make_plugin()
        p.grblSettings = {0: ["10", "step"], 1: ["25", "dir"]}
        backup = p.helper_backup_settings()
        self.assertEqual(backup, "0|10|step||1|25|dir||")
        self.assertEqual(p._settings.get(["grblSettingsBackup"]), backup)

    def test_backup_api_wraps_the_same_string(self):
        p = make_plugin()
        p.grblSettings = {0: ["10", "step"]}
        self.assertEqual(api(p, "backupGrblSettings"), ("JSON", ({"res": "0|10|step||"},), {}))

    def test_restore_sends_the_same_as_api_and_returns_settings(self):
        backup = "0|10|step||1|25|dir||"
        api_printer, helper_printer = Printer(), Printer()
        with mock.patch("time.sleep") as sleep:
            api(make_plugin(printer=api_printer, backup=backup), "restoreGrblSettings")
            result = make_plugin(printer=helper_printer, backup=backup).helper_restore_settings()
        self.assertEqual(result, backup)
        self.assertEqual(helper_printer.sent, api_printer.sent)
        self.assertEqual([c for c, _ in helper_printer.sent], ["$0=10", "$1=25"])
        self.assertEqual(sleep.call_count, 2)

    def test_restore_without_backup_returns_none_and_sends_nothing(self):
        for backup in (None, ""):
            printer = Printer()
            with mock.patch("time.sleep") as sleep:
                self.assertIsNone(make_plugin(printer=printer, backup=backup).helper_restore_settings())
                self.assertIsNone(api(make_plugin(printer=printer, backup=backup), "restoreGrblSettings"))
            self.assertEqual(printer.sent, [])
            sleep.assert_not_called()


class HomeGuard(unittest.TestCase):
    def test_refused_when_printer_not_ready_or_grbl_running(self):
        for printer, state in ((Printer(ready=False), "Idle"), (Printer(), "Run")):
            with self.subTest(ready=printer.ready, state=state):
                self.assertFalse(make_plugin(state, printer).helper_home())
                self.assertEqual(printer.sent, [])

    def test_refused_home_still_reaches_the_api_state_check(self):
        # the API branch falls through on a refusal, so the catch-all refresh of an N/A state still runs as before
        printer = Printer()
        p = make_plugin("N/A", printer)
        with mock.patch.object(_bgs, "refresh_grbl_state") as refresh:
            self.assertIsNone(api(p, "homing"))
        refresh.assert_called_once_with(p)
        self.assertEqual(printer.sent, [])


class State(unittest.TestCase):
    def test_shape(self):
        p = make_plugin("Idle", Printer(operational=True, printing=False))
        self.assertEqual(p.helper_state(), {"state": "Idle", "operational": True, "printing": False})

    def test_none_safe(self):
        p = make_plugin(None, None)
        p._printer = None
        self.assertEqual(p.helper_state(), {"state": None, "operational": None, "printing": None})


class StateValues(unittest.TestCase):
    def test_returns_the_state_words_in_order_and_sends_nothing(self):
        printer = Printer()
        self.assertEqual(make_plugin(printer=printer).helper_state_values(), STATE_VALUES)
        self.assertEqual(printer.sent, [])

    def test_returns_a_copy(self):
        p = make_plugin()
        first = p.helper_state_values()
        first.append("Bogus")
        first[0] = "Changed"
        self.assertEqual(p.helper_state_values(), STATE_VALUES)

    def test_covers_every_literal_state_the_plugin_assigns(self):
        pattern = re.compile(r'grblState = "([^"]*)"')
        assigned = set()
        for name in ("__init__.py", "_bgs.py"):
            with open(os.path.join(ROOT, "octoprint_bettergrblsupport", name), encoding="utf-8") as f:
                assigned.update(pattern.findall(f.read()))
        self.assertTrue(assigned, "no grblState assignments found; the scan proves nothing")
        self.assertLessEqual(assigned, set(make_plugin().helper_state_values()))


class PluginLoad(unittest.TestCase):
    def test_helpers_are_bound_to_the_plugin_instance(self):
        bgs.__plugin_load__()
        helpers = bgs.__plugin_helpers__
        self.assertEqual(set(helpers), HELPERS)
        for name, fn in helpers.items():
            self.assertIs(fn.__self__, bgs.__plugin_implementation__, name)


if __name__ == "__main__":
    unittest.main()
