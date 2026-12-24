#!/usr/bin/env python3
"""``_viewer.cached``: a normalised copy that would pass the byte cap is refused (the viewer then serves the
original) and leaves nothing behind; one under it is built as before.

Needs OctoPrint importable (the package ``__init__`` imports it): run with a rig's own interpreter,

    PYTHONDONTWRITEBYTECODE=1 <venv>/bin/python -m unittest test_viewer_cache -v
"""
import importlib
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
_viewer = importlib.import_module("octoprint_bettergrblsupport._viewer")

VIEWER_LOG = "octoprint.plugins.bettergrblsupport.viewer"


class QuietFaultsLeaveALine(unittest.TestCase):
    """A fault the viewer answers by itself still writes a DEBUG line that names what went wrong."""

    def test_a_file_the_storage_cannot_find_is_logged(self):
        def path_on_disk(storage, filename):
            raise KeyError(filename)
        files = types.SimpleNamespace(registered_storages=["local"], path_on_disk=path_on_disk)
        with self.assertLogs(VIEWER_LOG, "DEBUG") as logs:
            self.assertIsNone(_viewer.source_path(files, "local", "gone.gcode"))
        self.assertEqual(len(logs.output), 1)
        self.assertIn("no path on disk for local:gone.gcode", logs.output[0])

    def test_a_cache_file_that_cannot_be_removed_is_logged(self):
        with tempfile.TemporaryDirectory() as d:
            for i, key in enumerate(("old", "new")):
                for ext in (".gcode", ".json"):
                    with open(os.path.join(d, key + ext), "w") as f:
                        f.write("x")
                    os.utime(os.path.join(d, key + ext), (i, i))
            with mock.patch.object(_viewer, "KEEP_ENTRIES", 1), \
                    mock.patch.object(_viewer.os, "remove", side_effect=PermissionError("locked")), \
                    self.assertLogs(VIEWER_LOG, "DEBUG") as logs:
                _viewer._evict(d)
        self.assertEqual([line.split(": ", 1)[1] for line in logs.output],
                         ["could not remove old.gcode: locked", "could not remove old.json: locked"])

    def test_a_partial_copy_that_cannot_be_removed_is_logged(self):
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "arcs.gcode")
            with open(src, "w") as f:
                f.write("M3 S1000\n" + "G2 X0 Y0 I50 J0 F500\n" * 200)
            _viewer._failed.clear()
            with mock.patch.object(_viewer, "MAX_COPY_BYTES", 1000), \
                    mock.patch.object(_viewer.os, "remove", side_effect=PermissionError("locked")), \
                    self.assertLogs(VIEWER_LOG, "DEBUG") as logs:
                self.assertIsNone(_viewer.cached(os.path.join(d, "cache"), "local", "arcs.gcode", src))
            _viewer._failed.clear()
        self.assertEqual(len([line for line in logs.output if "could not remove the partial copy" in line]), 2)


class CopyCap(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cache = os.path.join(self.tmp.name, "cache")
        self.cap = _viewer.MAX_COPY_BYTES
        self.addCleanup(setattr, _viewer, "MAX_COPY_BYTES", self.cap)
        _viewer._failed.clear()

    def source(self, name, text):
        path = os.path.join(self.tmp.name, name)
        with open(path, "w") as f:
            f.write(text)
        return path

    def test_a_copy_past_the_cap_is_refused_and_leaves_no_files(self):
        src = self.source("arcs.gcode", "M3 S1000\n" + "G2 X0 Y0 I50 J0 F500\n" * 200)
        _viewer.MAX_COPY_BYTES = 100000
        self.assertIsNone(_viewer.cached(self.cache, "local", "arcs.gcode", src))
        self.assertEqual(os.listdir(self.cache), [])
        # remembered as failed: the second request does not rebuild it
        self.assertIsNone(_viewer.cached(self.cache, "local", "arcs.gcode", src))

    def test_a_copy_under_the_cap_is_built(self):
        src = self.source("small.gcode", "M3 S1000\nG0 X0 Y0\nG1 X10 Y10 F500\n")
        _viewer.MAX_COPY_BYTES = 100000
        built = _viewer.cached(self.cache, "local", "small.gcode", src)
        self.assertIsNotNone(built)
        self.assertTrue(all(os.path.isfile(p) for p in built))

    def test_the_shipped_cap_is_below_the_cache_budget(self):
        # one copy may not be able to evict everything else, nor sit above the whole budget
        self.assertLess(self.cap, _viewer.KEEP_BYTES)


if __name__ == "__main__":
    unittest.main()
