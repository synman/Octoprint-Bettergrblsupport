#!/usr/bin/env python3
"""Framing a job where its own coordinates place it ("Frame at Job Position"): the scan that decides whether a
stored file runs at a fixed place, the lookup of the selected job's corners, the moves the frame sends and the
``frameJob`` API command.

Needs OctoPrint importable: run with a rig's own interpreter, from this directory,

    PYTHONDONTWRITEBYTECODE=1 <venv>/bin/python -m unittest test_job_framing -v
"""
import importlib
import logging
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
bgs = importlib.import_module("octoprint_bettergrblsupport")
_bgs = importlib.import_module("octoprint_bettergrblsupport._bgs")

GRBL_11 = "[VER:1.1h.20190830:] [OPT:V,15,128]"
GRBL_09 = "[VER:0.9j.20160316:]"
# the file from the report: a 50 mm square whose lower left corner is at X30 Y30
SQUARE = b"G21\nG90\nM5\nG0 X30 Y30\nM3 S100\nG1 X80 Y30 F1000\nG1 X80 Y80\nG1 X30 Y80\nG1 X30 Y30\n"
BOUNDS = [30.0, 30.0, 80.0, 80.0]
JOGS = ["$J=G90 G21 X30.000000 Y30.000000 F250.0", "$J=G90 G21 X80.000000 Y30.000000 F250.0",
        "$J=G90 G21 X80.000000 Y80.000000 F250.0", "$J=G90 G21 X30.000000 Y80.000000 F250.0",
        "$J=G90 G21 X30.000000 Y30.000000 F250.0"]


class Abort(Exception):
    pass


def scan(data):
    """The metadata the scan stores for a file with this content."""
    meta = {}
    with tempfile.NamedTemporaryFile(suffix=".gcode", delete=False) as f:
        f.write(data)
        path = f.name
    try:
        fm = types.SimpleNamespace(
            path_on_disk=lambda storage, name: path,
            set_additional_metadata=lambda storage, name, key, value, overwrite=False: meta.__setitem__(key, value),
            remove_additional_metadata=lambda storage, name, key: None)
        p = types.SimpleNamespace(positioning=0, _logger=logging.getLogger("test"), _file_manager=fm)
        _bgs.defer_generate_metadata_for_file(p, "x.gcode", False)
        return meta
    finally:
        os.remove(path)


def make_plugin(version=GRBL_11, laser=True, job=("local", "x.gcode"), meta=None, state="Idle"):
    p = bgs.BetterGrblSupportPlugin()
    p._logger = logging.getLogger("test")
    p.sent = []
    current = {"file": {"origin": job[0], "path": job[1]}} if job else {"file": {"origin": None, "path": None}}
    p._printer = types.SimpleNamespace(commands=lambda c, **k: p.sent.append(c), is_ready=lambda: True,
                                       get_current_job=lambda: current)
    p._plugin_manager = types.SimpleNamespace(send_plugin_message=lambda *a, **k: None)
    p._file_manager = types.SimpleNamespace(
        get_metadata=lambda storage, name: {"bgs_bounds": BOUNDS} if meta is None else meta)
    p._identifier = "bettergrblsupport"
    p._settings = types.SimpleNamespace(get=lambda key: 10, set=lambda *a, **k: None, save=lambda *a, **k: None)
    p.grblVersion = version
    p.grblState = state
    p.boardKnown = True     # its banner or its answer to $I is in
    # $32 laser mode, $110/$111 max rates (1000 mm/min, framed at the default 25 percent), $130/$131 travel
    p.grblSettings = {32: ["1" if laser else "0", ""], 110: ["1000", ""], 111: ["1000", ""], 112: ["300", ""],
                      130: ["400", ""], 131: ["400", ""], 132: ["50", ""]}
    return p


def api(plugin, command="frameJob"):
    with mock.patch.object(bgs.flask, "abort", side_effect=Abort), mock.patch.object(_bgs, "send_realtime"):
        return plugin.on_api_command(command, {})


class ScanFindsAFixedPlace(unittest.TestCase):
    def test_an_absolute_job_keeps_its_corners(self):
        self.assertEqual(scan(SQUARE)["bgs_bounds"], BOUNDS)

    def test_the_corners_are_not_rounded(self):
        self.assertEqual(scan(b"G90\nG0 X1.25 Y-2.5\nG1 X3.75 Y4.5\n")["bgs_bounds"], [1.25, -2.5, 3.75, 4.5])

    def test_a_job_that_never_says_G90_has_no_fixed_place(self):
        self.assertIs(scan(b"G21\nG0 X30 Y30\nG1 X80 Y80\n")["bgs_bounds"], False)

    def test_G90_after_the_first_move_is_too_late(self):
        self.assertIs(scan(b"G0 X30 Y30\nG90\nG1 X80 Y80\n")["bgs_bounds"], False)

    def test_a_move_on_either_axis_before_G90_is_too_late(self):
        for early in (b"G0 X30\nG90\nG0 Y30\n", b"G0 Y30\nG90\nG0 X30\n"):
            with self.subTest(early=early):
                self.assertIs(scan(early + b"G1 X80 Y80\n")["bgs_bounds"], False)

    def test_G90_on_the_line_of_the_first_move_counts(self):
        self.assertEqual(scan(b"G90 G0 X30 Y30\nG1 X80 Y80\n")["bgs_bounds"], BOUNDS)

    def test_what_moves_the_job_spoils_it(self):
        for spoiler in (b"G91", b"G20", b"G92 X0 Y0", b"G92.1", b"G10 L20 P1 X0 Y0", b"G55", b"G59", b"G59.1",
                        b"M3 S10 G91", b"G091"):
            with self.subTest(spoiler=spoiler):
                self.assertIs(scan(SQUARE + spoiler + b"\n")["bgs_bounds"], False)

    def test_what_leaves_the_job_in_place_does_not(self):
        for harmless in (b"G54", b"G90.1", b"G91.1", b"G1 X40 (G91 is not used)", b"G1 X40 ; G92", b"G53 G0 X0",
                         b"G100", b"G4 P0.2"):
            with self.subTest(harmless=harmless):
                self.assertEqual(scan(SQUARE + harmless + b"\n")["bgs_bounds"], BOUNDS)

    def test_a_job_on_one_axis_has_no_box(self):
        self.assertIs(scan(b"G90\nG0 X30\nG1 X80\n")["bgs_bounds"], False)

    def test_a_commented_out_G90_does_not_count(self):
        self.assertIs(scan(b"G0 (G90) X30 Y30\nG1 X80 Y80\n")["bgs_bounds"], False)


class StoredScans(unittest.TestCase):
    """``generate_metadata_for_file`` on select: a file scanned by an older version is scanned again."""

    def select(self, meta):
        messages, started = [], []
        with tempfile.NamedTemporaryFile(suffix=".gcode", delete=False) as f:
            path = f.name
        try:
            meta = dict(meta, bgs_timestamp=os.path.getctime(path) + 60)
            p = types.SimpleNamespace(
                _logger=logging.getLogger("test"), _identifier="x",
                _plugin_manager=types.SimpleNamespace(send_plugin_message=lambda i, m: messages.append(m)),
                _file_manager=types.SimpleNamespace(
                    get_metadata=lambda s, n: meta, path_on_disk=lambda s, n: path,
                    set_additional_metadata=lambda *a, **k: None, remove_additional_metadata=lambda *a, **k: None))
            thread = lambda target, args: types.SimpleNamespace(start=lambda: started.append(target))
            with mock.patch.object(_bgs.threading, "Thread", side_effect=thread):
                _bgs.generate_metadata_for_file(p, "x.gcode", notify=True)
            return messages, started
        finally:
            os.remove(path)

    SCANNED = {"bgs_length": 50, "bgs_width": 50, "bgs_origin": "grblBottomLeft"}

    def test_a_scan_from_before_the_corners_were_kept_runs_again(self):
        messages, started = self.select(self.SCANNED)
        self.assertEqual((messages, started), ([], [_bgs.defer_generate_metadata_for_file]))

    def test_a_stored_fixed_place_is_announced(self):
        messages, started = self.select(dict(self.SCANNED, bgs_bounds=BOUNDS))
        self.assertEqual(started, [])
        self.assertIs(messages[0]["jobPosition"], True)

    def test_a_stored_no_is_announced_without_a_new_scan(self):
        messages, started = self.select(dict(self.SCANNED, bgs_bounds=False))
        self.assertEqual(started, [])
        self.assertIs(messages[0]["jobPosition"], False)


class JobBounds(unittest.TestCase):
    def test_the_selected_local_job(self):
        self.assertEqual(_bgs.job_bounds(make_plugin(meta={"bgs_bounds": [30, 30, 80, 80]})), BOUNDS)

    def test_none_without_a_usable_answer(self):
        nan = float("nan")
        cases = {
            "no job": make_plugin(job=None),
            "sd card job": make_plugin(job=("sdcard", "x.gcode")),
            "no fixed place": make_plugin(meta={"bgs_bounds": False}),
            "not scanned": make_plugin(meta={}),
            "scan running": make_plugin(meta={"bgs_bounds": BOUNDS, "bgs_processing": "true"}),
            "three numbers": make_plugin(meta={"bgs_bounds": [1, 2, 3]}),
            "not numbers": make_plugin(meta={"bgs_bounds": [1, 2, "x", 4]}),
            "not finite": make_plugin(meta={"bgs_bounds": [1, 2, nan, 4]}),
        }
        for name, p in cases.items():
            with self.subTest(name):
                self.assertIsNone(_bgs.job_bounds(p))


class FrameJobCommand(unittest.TestCase):
    def test_it_is_an_api_command(self):
        self.assertEqual(make_plugin().get_api_commands()["frameJob"], [])

    def test_grbl_1_1_jogs_around_the_job_in_absolute_moves(self):
        p = make_plugin()
        api(p)
        self.assertEqual(p.sent, ["G1 F250.0", "M3 S1.0"] + JOGS)
        # the laser goes off once the controller is idle again
        self.assertEqual(p.grblCmdQueue, ["?", "?", "?", "M5 S0 G0"])

    def test_a_spindle_machine_gets_no_M3(self):
        p = make_plugin(laser=False)
        api(p)
        self.assertEqual(p.sent, ["G1 F250.0"] + JOGS)

    def test_old_grbl_moves_with_G1_and_gets_its_modes_back(self):
        p = make_plugin(version=GRBL_09, laser=False)
        p.positioning, p.grblUnits = 1, "G20"
        api(p)
        self.assertEqual(p.sent, ["G1 F250.0"] + [j.replace("$J=", "G1 ") for j in JOGS])
        self.assertEqual(p.grblCmdQueue[-2:], ["G91", "G20"])

    def test_it_refuses_a_job_without_a_fixed_place(self):
        p = make_plugin(meta={"bgs_bounds": False})
        self.assertRaises(Abort, api, p)
        self.assertEqual((p.sent, p.grblCmdQueue), ([], []))

    def test_it_refuses_a_job_larger_than_the_travel(self):
        for bounds in ([0, 0, 401, 10], [0, 0, 10, 401]):
            with self.subTest(bounds=bounds):
                p = make_plugin(meta={"bgs_bounds": bounds})
                self.assertRaises(Abort, api, p)
                self.assertEqual(p.sent, [])

    def test_it_sends_nothing_while_the_machine_is_busy(self):
        p = make_plugin(state="Run")
        api(p)
        self.assertEqual(p.sent, [])


if __name__ == "__main__":
    unittest.main()
