"""The user's settings are in force before the first line goes out, not only after ``on_after_startup``.

OctoPrint opens the port and answers requests before it calls ``on_after_startup``. A plugin that read its settings only
there handled the connect handshake and the first commands with its defaults: an ``M8`` shell command did not run, a jog
on an inverted axis went the wrong way. ``on_settings_initialized`` is called before OctoPrint connects.

Needs OctoPrint importable: run with a rig's own interpreter, from this directory,

    PYTHONDONTWRITEBYTECODE=1 <venv>/bin/python -m unittest test_early_settings -v
"""
import importlib
import logging
import os
import shutil
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
bgs = importlib.import_module("octoprint_bettergrblsupport")

GRBL = "[VER:1.1h.20190830:] [OPT:V,15,128]"

# a value no default has, for every setting the plugin copies into an attribute of its own
CHANGED = dict(
    hideTempTab=False, hideGCodeTab=True, hello="$N", statusCommand="$?", dwellCommand="G4 P0.250", positionCommand="$?",
    suppressM105=False, suppressM114=False, suppressM115=False, suppressM110=False, suppressM400=False,
    disablePolling=False, disableModelSizeDetection=False, neverSendChecksum=False, reOrderSidebar=False,
    overrideM8=True, overrideM9=True, delayM9=False, m8Command="air on", m9Command="air off", ignoreErrors=True,
    doSmoothie=True, weakLaserValue=9.0, framingPercentOfMaxSpeed=80.0, grblSettingsText="110|500|x||", grblVersion=GRBL,
    zProbeOffset=1.0, zProbeTravel=2.0, zProbeEndPos=3.0, autoSleep=True, autoSleepInterval=5, autoCooldown=True,
    autoCooldownFrequency=7, autoCooldownDuration=8, pauseParking=True, pauseMode="hold", pauseCoolantOff=True,
    invertX=True, invertY=True, invertZ=True, hasA=True, hasB=True, originOffsets=True, originXOffset=5.0,
    originYOffset=7.0, originZOffset=1.0, fluidAutoReport=True, autoReportInterval=250, fluidYaml="name: shop",
    fluidSettings={"Grbl/LaserMode": "1"})


class Settings:
    """OctoPrint's plugin settings over two dicts; every write is noted."""

    def __init__(self, folder, values):
        self.folder, self.values, self.globals, self.writes = folder, values, {}, []

    def get(self, path):
        return self.values.get(path[0])

    def get_boolean(self, path):
        return bool(self.values.get(path[0]))

    def set(self, path, value, **kwargs):
        self.writes.append(tuple(path))
        self.values[path[0]] = value

    set_boolean = set

    def global_get(self, path):
        return self.globals.get(tuple(path))

    def global_set(self, path, value, **kwargs):
        self.writes.append(tuple(path))
        self.globals[tuple(path)] = value

    global_set_boolean = global_set

    def global_get_basefolder(self, name):
        return self.folder

    def save(self, **kwargs):
        self.writes.append("save")


class Printer:
    def __init__(self):
        self.sent = []

    def commands(self, cmd, **kwargs):
        self.sent.append(cmd)

    def is_ready(self):
        return True

    is_operational = is_ready

    def is_printing(self):
        return False


class EarlySettings(unittest.TestCase):
    def make(self, profile="_bgs", **changed):
        """A plugin as OctoPrint has it before the first of its own calls: injected, nothing read yet."""
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        with open(os.path.join(folder, "_bgs.profile"), "w") as f:
            f.write("id: _bgs\n")
        p = bgs.BetterGrblSupportPlugin()
        p._logger = logging.getLogger("test.startup")
        p._identifier = "bettergrblsupport"
        p._printer = Printer()
        p._plugin_manager = types.SimpleNamespace(send_plugin_message=lambda *a, **k: None)
        p._printer_profile_manager = types.SimpleNamespace(get_current_or_default=lambda: {"id": profile})
        p._settings = Settings(folder, dict(p.get_settings_defaults(), **changed))
        return p

    def ready(self, **changed):
        """The plugin when OctoPrint opens the port: its settings are read, ``on_after_startup`` has not run."""
        p = self.make(**changed)
        p.on_settings_initialized()
        return p

    def line(self, plugin, cmd):
        with mock.patch("time.sleep"):
            return plugin.hook_gcode_sending(None, "sending", cmd, None, None)

    def attributes(self, plugin):
        return {k: v for k, v in vars(plugin).items() if k in ATTRIBUTES}

    def test_every_setting_is_read_as_on_after_startup_reads_it(self):
        early, late, untouched = self.ready(**CHANGED), self.make(**CHANGED), self.make()
        late.on_after_startup()
        self.assertEqual(self.attributes(early), self.attributes(late))
        # de-vacuum: each one differs from what __init__ left there, so a setting that is not read shows
        same = [k for k, v in self.attributes(early).items() if getattr(untouched, k, None) == v]
        self.assertEqual(same, [])
        self.assertEqual(set(self.attributes(early)), ATTRIBUTES)
        # the controller's own settings as last read, which give a jog its speed and its limits
        self.assertEqual(early.grblSettings[110][0], "500")
        self.assertEqual(early.grblSettings, late.grblSettings)

    def test_the_first_m8_and_m9_run_the_users_commands(self):
        p = self.ready(overrideM8=True, overrideM9=True, delayM9=False, m8Command="air on", m9Command="air off")
        with mock.patch.object(bgs.subprocess, "Popen") as popen:
            self.line(p, "M8")
            self.line(p, "M9")
        self.assertEqual([c.args[0] for c in popen.call_args_list], ["air on", "air off"])

    def test_the_first_jog_goes_the_users_way(self):
        p = self.ready(invertX=True, invertY=True, invertZ=True, grblVersion=GRBL)
        p.grblState = "Idle"
        for direction in ("east", "north", "up"):
            p.on_api_command("move", {"direction": direction, "distance": 10, "axis": "", "sessionId": ""})
        self.assertEqual([c.split()[2] for c in p._printer.sent], ["X-10.000000", "Y-10.000000", "Z-10.000000"])

    def test_the_first_jog_is_the_same_line_as_a_later_one(self):
        stored = "110|500.000|x||111|500.000|y||130|200.000|x||131|200.000|y||"
        p = self.ready(grblVersion=GRBL, grblSettingsText=stored)
        p.grblState = "Idle"
        p.on_api_command("move", {"direction": "east", "distance": 10, "axis": "", "sessionId": ""})
        # by the defaults it was a plain G1 at F1000, which also leaves the controller in G91
        self.assertEqual(p._printer.sent, ["$J=G91 G21 X10.000000 F500.0"])

    def test_the_first_lines_are_rewritten_as_the_user_set(self):
        self.assertEqual(self.line(self.ready(dwellCommand="G4 P0.250"), "M400"), ("G4 P0.250", ))
        self.assertEqual(self.line(self.ready(suppressM400=False), "M400"), ("M400", ))
        self.assertEqual(self.line(self.ready(suppressM114=False), "M114"), ("M114", ))
        self.assertEqual(self.line(self.ready(suppressM110=False), "M110 N0"), ("M110 N0", ))
        self.assertEqual(self.line(self.ready(suppressM115=False), "M115"), ("M115", ))
        self.assertEqual(self.line(self.ready(hello="$N"), "M115"), ("$N", ))

    def test_the_early_read_writes_nothing(self):
        self.assertEqual(self.ready(**CHANGED)._settings.writes, [])

    def test_nothing_is_read_while_the_bgs_profile_is_not_active(self):
        p, untouched = self.make(profile="_default", **CHANGED), self.make()
        p.on_settings_initialized()
        self.assertEqual(self.attributes(p), self.attributes(untouched))
        p.on_after_startup()
        self.assertEqual(self.attributes(p), self.attributes(untouched))
        # on_after_startup still notes the printer's state, and returns before it changes OctoPrint's own settings
        self.assertEqual(p._settings.writes, [("is_printing", ), ("is_operational", )])
        self.assertEqual(p._settings.globals, {})


# the attribute a setting goes to, where the names differ
RENAMED = {"hello": "helloCommand"}
ATTRIBUTES = {RENAMED.get(name, name) for name in CHANGED}

if __name__ == "__main__":
    unittest.main()
