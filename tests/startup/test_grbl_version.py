"""The stored Grbl version stays in force until the controller's new ``$I`` answer is in.

The plugin asks ``$I`` at every connect. It used to blank the version when the line went out, so a jog before the answer
left as a plain ``G1 G91``: no jog cancel, and a controller left in relative mode.

An older board in the place of a 1.1 one is known by its banner, or by its refusal of ``$I``: it has no ``$J=``.

Needs OctoPrint importable: run with a rig's own interpreter, from this directory,

    PYTHONDONTWRITEBYTECODE=1 <venv>/bin/python -m unittest test_grbl_version -v
"""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_early_settings as startup

_bgs = startup.bgs._bgs

STORED = startup.GRBL
JOG_1_1 = "$J=G91 G21 X10.000000 F1000.0"
JOG_PLAIN = "G1 G91 G21 X10.000000 F1000.0"


class GrblVersion(unittest.TestCase):
    make, ready, line = startup.EarlySettings.make, startup.EarlySettings.ready, startup.EarlySettings.line

    def asked(self, **changed):
        """A plugin just connected: ``$I`` is out, its answer is not in."""
        p = self.ready(**dict(dict(grblVersion=STORED), **changed))
        p.whenConnected = time.monotonic()
        p.grblState = "Idle"
        self.assertEqual(self.line(p, "$I"), ("$I", ))
        return p

    def answer(self, plugin, *lines):
        for line in lines:
            plugin.hook_gcode_received(None, line + "\r\n")

    def jog(self, plugin):
        del plugin._printer.sent[:]
        plugin.on_api_command("move", {"direction": "east", "distance": 10, "axis": "", "sessionId": ""})
        return plugin._printer.sent

    def assertVersion(self, plugin, version):
        self.assertEqual((plugin.grblVersion, plugin._settings.get(["grblVersion"])), (version, version))

    def test_a_jog_before_the_answer_goes_by_the_stored_version(self):
        p = self.asked()
        self.assertEqual(self.jog(p), [JOG_1_1])
        self.assertVersion(p, STORED)

    def test_the_answer_replaces_the_stored_version(self):
        for lines, jog in ((("[VER:1.1f.20170801:shop]", "[OPT:VM,35,254]"), JOG_1_1),
                           (("[VER:1.0c.20161201:]", "[OPT:V]"), JOG_PLAIN),
                           (("[0.9j.20160303:]", ), JOG_PLAIN)):
            with self.subTest(lines[0]):
                p = self.asked()
                self.answer(p, *lines, "ok")
                self.assertVersion(p, " ".join(lines))
                self.assertEqual(self.jog(p), [jog])

    def test_no_answer_leaves_the_stored_version(self):
        p = self.asked()
        p.lastRequestTime -= startup.bgs.TRACKED_REQUEST_TIMEOUT + 1
        self.line(p, "M105")
        self.assertEqual(p.lastRequest, [])
        self.assertVersion(p, STORED)
        self.assertEqual(self.jog(p), [JOG_1_1])

    def test_an_error_leaves_the_stored_version(self):
        for name, changed, connected in (("handshake", {}, 0), ("later", {}, 60), ("errors ignored", {"ignoreErrors": True}, 0)):
            with self.subTest(name):
                p = self.asked(**changed)
                p.whenConnected -= connected
                self.answer(p, "error:8")
                # the next line's answer must not be taken for the version either
                self.line(p, "$G")
                self.answer(p, "[GC:G0 G54 G17 G21 G90 G94 M5 M9 T0 F0 S0]", "ok")
                self.assertVersion(p, STORED)
                self.assertEqual(self.jog(p), [JOG_1_1])

    def test_the_banner_of_an_older_board_overrules_the_stored_version(self):
        # a 1.1 board was swapped for an older one: `$J=` is an error there, and the jog cancel byte spoils the next line
        for version in ("0.9j", "0.8c", "1.0c"):
            with self.subTest(version):
                p = self.ready(grblVersion=STORED)
                p.grblState = "Idle"
                line = "Grbl %s ['$' for help]\r\n" % version
                self.assertEqual(p.hook_gcode_received(None, line), "ok " + line)
                self.assertVersion(p, version)
                self.assertEqual(p._settings.writes[-1], "save")
                self.assertEqual(self.jog(p), [JOG_PLAIN])

    def test_the_banner_of_a_newer_board_leaves_the_stored_version(self):
        for banner in ("Grbl 1.1h ['$' for help]", "Grbl 1.3a ['$' for help]", "Grbl 3.9 [FluidNC v3.9.9 (wifi) '$' for help]"):
            with self.subTest(banner):
                p = self.ready(grblVersion=STORED, grblSettingsText="32|1|laser||")
                p._settings.writes.clear()
                self.answer(p, banner)
                self.assertVersion(p, STORED)
                self.assertTrue(_bgs.is_laser_mode(p))
                self.assertEqual(p._settings.writes, [])

    def test_a_board_that_does_not_know_i_is_an_older_one(self):
        # Grbl 0.8 takes `$I` for a setting number. It may not have printed its banner: not every board resets on connect
        for ignore in (False, True):
            with self.subTest(ignoreErrors=ignore):
                p = self.asked(ignoreErrors=ignore)
                self.answer(p, "error: Bad number format")
                self.assertVersion(p, "unknown")
                self.assertEqual(self.jog(p), [JOG_PLAIN])

    def test_the_same_error_to_another_line_says_nothing_of_the_version(self):
        p = self.asked()
        self.answer(p, *STORED.split(" "), "ok")
        self.line(p, "$#")
        self.answer(p, "error: Bad number format")
        self.assertVersion(p, STORED)

    def test_an_older_board_has_no_laser_mode_and_frames_with_plain_moves(self):
        # its `$$` has no $32 to correct the 1.1 board's. The second row is a swap an earlier release already took in
        for stored in (STORED, "[0.9j.20160726:]"):
            with self.subTest(stored):
                p = self.ready(grblVersion=stored, grblSettingsText="32|1|laser||110|500|x||111|500|y||")
                self.assertTrue(_bgs.is_laser_mode(p))
                self.answer(p, "Grbl 0.9j ['$' for help]")
                kept = [row.split("|")[:2] for row in p._settings.get(["grblSettingsText"]).split("||")[:-1]]
                self.assertEqual(kept, [["110", "500"], ["111", "500"]])
                del p._printer.sent[:]
                _bgs.do_framing(p, dict(origin="grblBottomLeft", length="10", width="10"))
                self.assertEqual(p._printer.sent[0], "G1 F125.0")
                self.assertEqual([c[:10] for c in p._printer.sent[1:5]], ["G1 G91 G21"] * 4)

    def test_the_first_ever_connect_jogs_plain_until_the_answer(self):
        p = self.asked(grblVersion="unknown")
        self.assertEqual(self.jog(p), [JOG_PLAIN])
        self.answer(p, *STORED.split(" "), "ok")
        self.assertVersion(p, STORED)
        self.assertEqual(self.jog(p), [JOG_1_1])

    def test_the_fluidnc_config_is_still_cleared_when_i_goes_out(self):
        p = self.asked(fluidYaml="name: shop")
        self.assertEqual((p.fluidYaml, p._settings.get(["fluidYaml"])), ("", ""))


if __name__ == "__main__":
    unittest.main()
