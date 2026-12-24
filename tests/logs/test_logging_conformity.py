"""The logging this plugin owes, read from its real source. Nothing here drives a machine.

OctoPrint owns the log file, its rotation and the level of every plugin logger (Settings > Logging), so the
plugin must leave all three alone: no handler, no setLevel, no logging setup, no disable, no logger cut off.
What is left to the plugin is checked by `log_reader.py`, copied whole from the testing kit: a swallowed error
writes a line, a call that leaves the process writes a line, nothing prints, and the per-line path builds no
text while DEBUG is off.

Each allowance names its reason on the same line, and `EveryAllowanceIsStillTrue` turns red when a reason
stops being true. A red here is fixed in the plugin, never by a new entry here without the owner's reason.

Run with an interpreter that can import OctoPrint: ``python -m unittest test_logging_conformity`` from this
directory.
"""
import ast
import importlib
import logging
import os
import sys
import unittest
from pathlib import Path

HERE = Path(os.path.dirname(os.path.abspath(__file__)))
ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT))

import log_reader  # noqa: E402

PACKAGE = "octoprint_bettergrblsupport"
FILES = sorted(str(p.relative_to(ROOT)) for p in (ROOT / PACKAGE).rglob("*.py"))

# Files with no logger of their own. path: reason.
NO_LOGGER_NEEDED = {
    PACKAGE + "/__init__.py": "logs through self._logger, the plugin logger OctoPrint injects",
    PACKAGE + "/_bgs.py": "logs through _plugin._logger, the plugin logger OctoPrint injects",
    PACKAGE + "/xyprobe.py": "logs through _plugin._logger, the plugin logger OctoPrint injects",
    PACKAGE + "/zprobe.py": "logs through _plugin._logger, the plugin logger OctoPrint injects",
    PACKAGE + "/gcode_normalizer.py": "pure number and text rules, no fault to report and nothing to wait on",
    PACKAGE + "/generateGcode.py": "a standalone command-line script, its prints are its output",
}
# The files of NO_LOGGER_NEEDED that must hold log calls all the same, through the injected logger.
LOGS_THROUGH_THE_PLUGIN = ("__init__.py", "_bgs.py", "xyprobe.py", "zprobe.py")
# Except blocks that write no line. "path function": the owner's reason, word for word.
SILENT_BY_DESIGN = {
    PACKAGE + "/__init__.py on_api_command": "answers 400 with the cause in the text",
    PACKAGE + "/_bgs.py job_bounds": "returns None, and the caller answers 400 for a job with no bounds",
    PACKAGE + "/_bgs.py parse_distance": "returns the message the user sees",
    PACKAGE + "/_bgs.py release_queued_command": "IndexError means another thread released the command first",
    PACKAGE + "/_viewer.py origin_shift": "bad origin numbers give a shift of 0.0, 0.0",
    PACKAGE + "/gcode_normalizer.py _f32": "OverflowError becomes a signed infinity, a number rule and no fault",
}
# Functions that leave the process with no line of their own.
QUIET_OUTSIDE_CALLS = {
    PACKAGE + "/_bgs.py upload_fluid_config": "its one caller, on_settings_save, logs the fault it returns",
}
FLUID_FAULT_LINE = "unable to save fluid config over HTTP"
# Files that print. path: reason.
PRINTS_TO_STDOUT = {
    PACKAGE + "/generateGcode.py": "a standalone command-line script, its prints are its output, nothing imports it",
}
# Files opened for append that are no log. "path target": reason.
APPENDS_ALLOWED = {
    PACKAGE + "/__init__.py oldCancelScript": "makes an empty gcode script file once, never written to again",
    PACKAGE + "/__init__.py oldConnectedScript": "makes an empty gcode script file once, never written to again",
}
# On the path of every line sent or received: a log call here may build no text while DEBUG is off.
PER_LINE = {
    PACKAGE + "/__init__.py": ("hook_gcode_sending", "hook_gcode_received"),
    PACKAGE + "/_bgs.py": ("process_grbl_status_msg",),
}
# Eager log calls inside those functions that sit in a branch only one kind of line reaches. Start of the
# message: the branch. The owner keeps them: "None is on the per-line path. Rewriting them is churn in
# hardware-facing code for no gain a user sees." A new eager call there is red until it is guarded or named here.
EAGER_IN_A_BRANCH = {
    "setting id=[": "a `$n=value` settings line",
    "tracked cmd: [": "the answer to a tracked request",
    "offsets: [": "a work offsets line",
}


def tree(name):
    return ast.parse((ROOT / name).read_text())


def functions(name):
    return {n.name: n for n in ast.walk(tree(name)) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}


def by_function(found):
    """Each finding "path:line name" as "path name", the form an allowance is keyed by, so a moved line keeps its key."""
    out = []
    for item in found:
        where, _, name = item.partition(" ")
        out.append("%s %s" % (where.rpartition(":")[0], name))
    return sorted(out)


def guarded(name, call_line):
    """Whether the log call on this line sits under `if ...isEnabledFor(...)`."""
    for node in ast.walk(tree(name)):
        if isinstance(node, ast.If) and node.lineno <= call_line <= node.end_lineno:
            if any(isinstance(n, ast.Attribute) and n.attr == "isEnabledFor" for n in ast.walk(node.test)):
                return True
    return False


def in_a_branch(function, call_line):
    """Whether the call sits under an `if` of the function that is no level guard, so only some lines reach it."""
    for node in ast.walk(function):
        if isinstance(node, ast.If) and node is not function and node.lineno < call_line <= node.end_lineno:
            if not any(isinstance(n, ast.Attribute) and n.attr == "isEnabledFor" for n in ast.walk(node.test)):
                return True
    return False


class TheReaderSeesThePlugin(unittest.TestCase):
    def test_it_reads_every_module_and_finds_the_log_calls(self):
        # de-vacuum: with no files, or a reader that sees no call, every check below would pass on nothing
        self.assertEqual(len(FILES), 7, FILES)
        calls = sum(len(log_reader.log_calls(tree(name))) for name in FILES)
        self.assertGreater(calls, 200)


class OctoPrintKeepsTheSwitchAndTheFile(unittest.TestCase):
    def test_the_plugin_sets_no_level(self):
        self.assertEqual(log_reader.set_level_calls(ROOT, FILES), [])

    def test_the_plugin_adds_no_handler_and_sets_no_logging_up(self):
        self.assertEqual(log_reader.handler_setups(ROOT, FILES), [])
        self.assertEqual(log_reader.setups(ROOT, FILES), [])

    def test_the_plugin_turns_no_logging_off(self):
        self.assertEqual(log_reader.disable_calls(ROOT, FILES), [])
        self.assertEqual(log_reader.propagate_off(ROOT, FILES), [])

    def test_the_plugin_opens_no_log_file_of_its_own(self):
        found = sorted("%s %s" % (item.partition(" ")[0].rpartition(":")[0], item.partition(" ")[2])
                       for item in log_reader.log_files(ROOT, FILES))
        self.assertEqual(found, sorted(APPENDS_ALLOWED))

    def test_the_secret_filter_is_on_the_plugin_logger_once_it_starts(self):
        plugin_module = importlib.import_module(PACKAGE)
        _bgs = importlib.import_module(PACKAGE + "._bgs")
        logger = logging.getLogger("test.conformity.filter")
        logger.filters = []
        plugin = plugin_module.BetterGrblSupportPlugin()
        plugin._logger = logger
        plugin.initialize()
        self.assertTrue(any(isinstance(f, _bgs.SecretFilter) for f in logger.filters))
        self.assertTrue(logger.propagate)
        self.assertEqual(logger.level, logging.NOTSET)
        self.assertEqual(logger.handlers, [])


class EveryFaultLeavesALine(unittest.TestCase):
    def test_an_except_block_writes_a_line_or_is_allowed_with_a_reason(self):
        self.assertEqual(by_function(log_reader.unlogged_handlers(ROOT, FILES)), sorted(SILENT_BY_DESIGN))

    def test_a_call_that_leaves_the_process_writes_a_line_or_is_allowed_with_a_reason(self):
        self.assertEqual(by_function(log_reader.unlogged_outside_calls(ROOT, FILES)), sorted(QUIET_OUTSIDE_CALLS))

    def test_a_module_has_a_logger_or_is_allowed_with_a_reason(self):
        self.assertEqual(sorted(log_reader.modules_without_logger(ROOT, FILES)), sorted(NO_LOGGER_NEEDED))

    def test_nothing_prints_but_the_command_line_script(self):
        self.assertEqual(sorted({item.split(":")[0] for item in log_reader.prints(ROOT, FILES)}), sorted(PRINTS_TO_STDOUT))


class ThePerLinePathBuildsNoTextWhileDebugIsOff(unittest.TestCase):
    def test_each_eager_log_call_there_sits_under_an_is_enabled_guard(self):
        eager = log_reader.eager_log_calls(ROOT, FILES)
        checked, bare = 0, []
        text = {name: (ROOT / name).read_text().splitlines() for name in PER_LINE}
        for name, hot in PER_LINE.items():
            found = functions(name)
            for function in hot:
                self.assertIn(function, found, "the per-line function was renamed: name the new one here")
                node = found[function]
                calls = [c for c in log_reader.log_calls(tree(name)) if node.lineno <= c.lineno <= node.end_lineno]
                checked += len(calls)
                for item in eager:
                    path, _, line = item.rpartition(":")
                    if path == name and node.lineno <= int(line) <= node.end_lineno and not guarded(name, int(line)):
                        said = text[name][int(line) - 1].split("(", 1)[1].lstrip("f")[1:]
                        bare.append(next((start for start in EAGER_IN_A_BRANCH if said.startswith(start)), item))
        self.assertGreater(checked, 3)  # de-vacuum: the three functions do hold log calls
        self.assertEqual(sorted(bare), sorted(EAGER_IN_A_BRANCH))

    def test_a_log_call_every_line_reaches_that_calls_a_function_for_its_text_sits_under_the_guard(self):
        # `debug("%s", line.replace(...))` does the replace on every line, DEBUG on or off, unless it is guarded.
        # A call under an `if` that only some lines pass is left to the eager check above.
        working, bare = 0, []
        for name, hot in PER_LINE.items():
            found = functions(name)
            for function in hot:
                node = found[function]
                for call in log_reader.log_calls(tree(name)):
                    if not node.lineno <= call.lineno <= node.end_lineno:
                        continue
                    if in_a_branch(node, call.lineno):
                        continue
                    if any(isinstance(n, ast.Call) for arg in call.args[1:] for n in ast.walk(arg)):
                        working += 1
                        if not guarded(name, call.lineno):
                            bare.append("%s:%d %s" % (name, call.lineno, function))
        self.assertGreater(working, 0)  # de-vacuum: the receive hook holds such a call
        self.assertEqual(bare, [])


class EveryAllowanceIsStillTrue(unittest.TestCase):
    def test_the_files_said_to_log_through_the_plugin_do(self):
        for short in LOGS_THROUGH_THE_PLUGIN:
            with self.subTest(file=short):
                calls = log_reader.log_calls(tree("%s/%s" % (PACKAGE, short)))
                self.assertTrue(calls)
                self.assertTrue(all("logger" in ast.unparse(c.func) for c in calls))
                self.assertFalse(log_reader.logger_names(tree("%s/%s" % (PACKAGE, short))))

    def test_the_number_rules_file_reports_and_waits_on_nothing(self):
        name = PACKAGE + "/gcode_normalizer.py"
        self.assertEqual(log_reader.unlogged_outside_calls(ROOT, [name]), [])
        imported = {a.name.split(".")[0] for n in ast.walk(tree(name)) if isinstance(n, ast.Import) for a in n.names}
        imported |= {n.module.split(".")[0] for n in ast.walk(tree(name)) if isinstance(n, ast.ImportFrom) and n.module}
        self.assertFalse(imported & {"os", "subprocess", "socket", "requests", "threading", "time"}, imported)

    def test_nothing_imports_the_command_line_script(self):
        importers = []
        for name in FILES:
            for node in ast.walk(tree(name)):
                if isinstance(node, (ast.Import, ast.ImportFrom)):
                    names = [a.name for a in node.names] + [getattr(node, "module", "") or ""]
                    if any("generateGcode" in n for n in names):
                        importers.append(name)
        self.assertEqual(importers, [])

    def test_the_one_caller_of_the_fluid_upload_logs_the_fault_it_returns(self):
        name = PACKAGE + "/__init__.py"
        callers = []
        for short in FILES:
            for function, node in functions(short).items():
                for call in ast.walk(node):
                    if isinstance(call, ast.Call) and ast.unparse(call.func).endswith("upload_fluid_config"):
                        callers.append("%s %s" % (short, function))
        self.assertEqual(callers, [name + " on_settings_save"])
        node = functions(name)["on_settings_save"]
        lines = [c for c in log_reader.log_calls(tree(name)) if node.lineno <= c.lineno <= node.end_lineno
                 and FLUID_FAULT_LINE in ast.unparse(c)]
        self.assertEqual(len(lines), 1)
        self.assertIn(lines[0].func.attr, ("warning", "error", "exception"))

    def test_the_two_appended_files_are_touched_and_never_written(self):
        source = (ROOT / PACKAGE / "__init__.py").read_text()
        for key in APPENDS_ALLOWED:
            target = key.split(" ")[1]
            with self.subTest(target=target):
                self.assertEqual(source.count("open(%s" % target), 1)
                self.assertIn("open(%s, 'a')\n" % target, source)

    def test_each_silent_except_block_still_answers_as_its_reason_says(self):
        wanted = {
            "on_api_command": "flask.abort(400",
            "job_bounds": "return None",
            "parse_distance": "must be a number",
            "release_queued_command": "return",
            "origin_shift": "0.0, 0.0",
            "_f32": "math.copysign(math.inf",
        }
        handlers = {}
        for item in log_reader.unlogged_handlers(ROOT, FILES):
            where, _, function = item.partition(" ")
            path, _, line = where.rpartition(":")
            block = next(n for n in ast.walk(tree(path)) if isinstance(n, ast.ExceptHandler) and n.lineno == int(line))
            handlers[function] = "\n".join(ast.unparse(s) for s in block.body)
        self.assertEqual(sorted(handlers), sorted(wanted))
        for function, text in wanted.items():
            with self.subTest(function=function):
                self.assertIn(text, handlers[function])


if __name__ == "__main__":
    unittest.main()
