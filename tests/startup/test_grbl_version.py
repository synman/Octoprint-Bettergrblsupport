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

    def test_an_older_answer_ends_a_stored_laser_mode_too(self):
        # no banner came: the answer to $I is the first word of the older board
        p = self.asked(grblSettingsText="32|1|laser||110|500|x||")
        p._settings.values["laserMode"] = True
        self.answer(p, "[0.9j.20160726:]", "ok")
        self.assertVersion(p, "[0.9j.20160726:]")
        self.assertFalse(_bgs.is_laser_mode(p))
        self.assertFalse(p._settings.get(["laserMode"]))
        self.assertNotIn("32|", p._settings.get(["grblSettingsText"]))

    def test_a_1_1_answer_leaves_the_laser_mode(self):
        p = self.asked(grblSettingsText="32|1|laser||110|500|x||")
        self.answer(p, *STORED.split(" "), "ok")
        self.assertTrue(_bgs.is_laser_mode(p))

    def test_the_first_ever_connect_jogs_plain_until_the_answer(self):
        p = self.asked(grblVersion="unknown")
        self.assertEqual(self.jog(p), [JOG_PLAIN])
        self.answer(p, *STORED.split(" "), "ok")
        self.assertVersion(p, STORED)
        self.assertEqual(self.jog(p), [JOG_1_1])

    def test_the_fluidnc_config_is_still_cleared_when_i_goes_out(self):
        p = self.asked(fluidYaml="name: shop")
        self.assertEqual((p.fluidYaml, p._settings.get(["fluidYaml"])), ("", ""))


class Abort(Exception):
    pass


def abort(*told):
    raise Abort(*told)


class FrameWaitsForTheBoard(unittest.TestCase):
    """A frame lights the weak laser and then moves. On a board that refuses the moves the beam stays on one spot, so no
    frame goes out until this connection's board has said what it is: by its banner, or by its answer to ``$I``."""

    make, ready, line = startup.EarlySettings.make, startup.EarlySettings.ready, startup.EarlySettings.line
    asked, answer = GrblVersion.asked, GrblVersion.answer

    FRAME = dict(length="10", width="10", origin="grblBottomLeft")
    LASER = "32|1|laser||110|500|x||111|500|y||130|200|x||131|200|y||"

    def connected(self, **changed):
        """Connected with no banner: ``$I`` is out, its answer is not in."""
        p = self.asked(**dict(dict(grblSettingsText=self.LASER), **changed))
        p._file_manager = startup.types.SimpleNamespace(get_metadata=lambda storage, name: {"bgs_bounds": [0, 0, 10, 10]})
        p._printer.get_current_job = lambda: {"file": {"origin": "local", "path": "x.gcode"}}
        return p

    def frame(self, p, command="frame"):
        """(what the user is told, the lines sent)"""
        del p._printer.sent[:]
        with startup.mock.patch.object(startup.bgs.flask, "abort", abort), startup.mock.patch.object(_bgs, "send_realtime"):
            try:
                p.on_api_command(command, dict(self.FRAME))
            except Abort as e:
                return e.args, p._printer.sent
        return None, p._printer.sent

    def test_no_frame_goes_out_before_the_board_has_spoken(self):
        for command in ("frame", "frameJob"):
            with self.subTest(command):
                p = self.connected()
                told, sent = self.frame(p, command)
                self.assertEqual((sent, p.grblCmdQueue), ([], []))
                self.assertEqual(told, (400, "The controller has not said which version of Grbl it runs yet. Try again in a moment"))

    def test_the_answer_lets_a_frame_through(self):
        for lines, laser, move in ((STORED.split(" "), True, "$J=G91"), (["[0.9j.20160726:]"], False, "G1 G91")):
            for command in ("frame", "frameJob"):
                with self.subTest(lines[0], command=command):
                    p = self.connected()
                    self.answer(p, *lines, "ok")
                    told, sent = self.frame(p, command)
                    self.assertIsNone(told)
                    self.assertEqual("M3 S1.0" in sent, laser)
                    self.assertEqual(sent[2 if laser else 1][:3], move[:3])

    def test_the_refusal_of_i_lets_a_frame_through(self):
        for ignore in (False, True):
            with self.subTest(ignoreErrors=ignore):
                p = self.connected(ignoreErrors=ignore)
                self.answer(p, "error: Bad number format")
                told, sent = self.frame(p)
                self.assertIsNone(told)
                self.assertEqual([c[:6] for c in sent], ["G1 F12"] + ["G1 G91"] * 4)

    def test_a_banner_lets_a_frame_through_before_the_answer(self):
        for banner in ("Grbl 1.1h ['$' for help]", "Grbl 0.9j ['$' for help]"):
            with self.subTest(banner):
                p = self.connected()
                self.answer(p, banner)
                self.assertIsNone(self.frame(p)[0])

    def test_what_the_last_board_said_does_not_count_for_the_next(self):
        for event in (startup.bgs.Events.CONNECTING, startup.bgs.Events.DISCONNECTED):
            with self.subTest(event):
                p = self.connected()
                self.answer(p, "Grbl 1.1h ['$' for help]")
                with startup.mock.patch.multiple(startup.bgs.Events, create=True, PLUGIN_PLUGINMANAGER_UNINSTALL_PLUGIN="u",
                                                 PLUGIN_PLUGINMANAGER_DISABLE_PLUGIN="d"):
                    p.on_event(event, {})
                p.grblState = "Idle"
                self.assertEqual(self.frame(p)[1], [])

    def test_a_lost_answer_is_asked_for_again(self):
        # an error to $I (error:8, the board was busy) or silence says nothing of the version
        p = self.connected()
        self.answer(p, "error:8")
        self.assertEqual(self.frame(p)[1], [])
        p.whenConnected -= startup.bgs.TRACKED_REQUEST_TIMEOUT + 1
        told, sent = self.frame(p)
        self.assertEqual((told[0], sent), (400, ["$I"]))
        self.line(p, "$I")
        self.assertEqual(self.frame(p)[1], [])
        self.answer(p, *STORED.split(" "), "ok")
        self.assertIsNone(self.frame(p)[0])


if __name__ == "__main__":
    unittest.main()
