#!/usr/bin/env python3
"""Tests for grbl_old_virtual.py: Grbl 0.9j (grbl/grbl 9180094) and 0.8c (86e7c97).

Run:  cd tests/simulator && PYTHONDONTWRITEBYTECODE=1 python3 -m unittest test_grbl_old_virtual -v

Expected bytes are quoted from the C format strings of the two versions, not produced by running the port.
"""
import unittest

from grbl_old_virtual import GrblOldVirtual

BAD_NUMBER = ["error: Bad number format\r\n"]
OK = "ok\r\n"


class OldGrbl(unittest.TestCase):
    def make(self, version, **kwargs):
        g = GrblOldVirtual(version, clock=lambda: 0.0, **kwargs)
        self.assertEqual(self.out(g)[:2], ["\r\n", "Grbl %s ['$' for help]\r\n" % {"0.9": "0.9j", "0.8": "0.8c"}[version]])
        return g

    def out(self, g):
        return [x.decode("latin-1") for x in g.drain()]

    def send(self, g, text):
        g.feed(text.encode("latin-1"))
        return self.out(g)

    def both(self):
        for version in ("0.9", "0.8"):
            with self.subTest(version):
                yield version, self.make(version)

    def test_a_jog_line_is_refused_and_nothing_reaches_the_planner(self):
        for version, g in self.both():
            for line in ("$J=G91 G21 X10 F500\n", "$J=G90 G21 X1 Y1 F500\n", "$J\n"):
                self.assertEqual(self.send(g, line), BAD_NUMBER)
            self.assertEqual((g.blocks, g.mpos(), g._state_text()), ([], [0.0, 0.0, 0.0], "Idle"))
            # nor does it change the parser: still G90, still the feed rate of a start
            modes = self.send(g, "$G\n")[0]
            self.assertIn(" G90 ", modes)
            self.assertIn(" F0. " if version == "0.9" else " F250.000]", modes)

    def test_the_first_g1_without_a_feed_rate(self):
        for version, g in self.both():
            self.assertEqual(self.send(g, "G1 X1\n"), ["error: Undefined feed rate\r\n"] if version == "0.9" else [OK])

    def test_a_jog_line_during_a_move(self):
        for version, g in self.both():
            self.assertEqual(self.send(g, "G1 X10 F500\n"), [OK])
            g.tick(0.1)
            self.assertEqual(self.send(g, "$J=G91 X1 F500\n"), ["error: Not idle\r\n"] if version == "0.9" else BAD_NUMBER)
            self.assertEqual(len(g.blocks), 1)

    def test_build_info_is_known_to_0_9_only(self):
        for version, g in self.both():
            self.assertEqual(self.send(g, "$I\n"), ["[0.9j.20160726:]\r\n", OK] if version == "0.9" else BAD_NUMBER)

    def test_a_1_1_realtime_byte_spoils_the_next_line(self):
        for version, g in self.both():
            self.assertEqual(self.send(g, "M3 S9\n"), [OK])
            self.assertEqual(self.send(g, "\x85"), [])
            self.assertEqual(self.send(g, "M5\n"), ["error: Expected command letter\r\n"])
            self.assertEqual(g._spindle_get_state(), 1)         # the M5 did not run
            self.assertEqual(self.send(g, "M5\n"), [OK])
            self.assertEqual(g._spindle_get_state(), 0)

    def test_reports(self):
        for version, g in self.both():
            self.assertEqual(self.send(g, "?"), ["<Idle,MPos:0.000,0.000,0.000,WPos:0.000,0.000,0.000>\r\n"])
            self.assertEqual(self.send(g, "$G\n"), ["[G0 G54 G17 G21 G90 G94 M0 M5 M9 T0 F0. S0.]\r\n" if version == "0.9" else
                                                    "[G0 G54 G17 G21 G90 G94 M0 M5 M9 T0 F250.000]\r\n", OK])
            self.assertEqual(self.send(g, "$#\n")[-2][:5], "[PRB:" if version == "0.9" else "[G92:")
            rows = [r.split("=")[0] for r in self.send(g, "$$\n")[:-1]]
            self.assertNotIn("$32", rows)
            self.assertEqual("$110" in rows, version == "0.9")
            self.assertEqual(len(rows), 31 if version == "0.9" else 23)

    def test_a_plain_relative_move_runs(self):
        for version, g in self.both():
            self.assertEqual(self.send(g, "G1 G91 G21 X10 F600\n"), [OK])
            for _ in range(200):
                g.tick(0.01)
            self.assertAlmostEqual(g.mpos()[0], 10.0, places=2)
            self.assertIn(" G91 ", self.send(g, "$G\n")[0])

    def test_alarm_and_unlock_are_texts(self):
        for version, g in self.both():
            g.inject_alarm(3)
            self.assertEqual(self.out(g), ["ALARM: Abort during cycle%s\r\n" % ("" if version == "0.9" else ". MPos?")])
            self.assertEqual(self.send(g, "G0 X1\n"), ["error: Alarm lock\r\n"])
            self.assertEqual(self.send(g, "$J=G91 X1 F500\n"), BAD_NUMBER)
            self.assertEqual(self.send(g, "$X\n"), ["[Caution: Unlocked]\r\n", OK])


if __name__ == "__main__":
    unittest.main()
