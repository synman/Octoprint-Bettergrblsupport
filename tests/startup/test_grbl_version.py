"""The stored Grbl version stays in force until the controller's new ``$I`` answer is in.

The plugin asks ``$I`` at every connect. It used to blank the version when the line went out, so a jog before the answer
left as a plain ``G1 G91``: no jog cancel, and a controller left in relative mode.

Needs OctoPrint importable: run with a rig's own interpreter, from this directory,

    PYTHONDONTWRITEBYTECODE=1 <venv>/bin/python -m unittest test_grbl_version -v
"""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_early_settings as startup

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
