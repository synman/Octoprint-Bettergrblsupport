"""A secret a controller takes as a setting line must not reach the plugin's log.

Run with an interpreter that can import OctoPrint: ``python -m unittest test_log_secrets`` from this directory.
"""
import importlib
import logging
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))

bgs = importlib.import_module("octoprint_bettergrblsupport")
_bgs = importlib.import_module("octoprint_bettergrblsupport._bgs")

SECRET = "hunter2 ]'\" x=y"


class Lines(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.lines = []

    def emit(self, record):
        self.lines.append(record.getMessage())


def started_plugin(name):
    """A real plugin whose logger got its filter the way OctoPrint gives it: through initialize()."""
    logger = logging.getLogger(name)
    logger.handlers, logger.filters = [], []
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    lines = Lines()
    logger.addHandler(lines)
    plugin = bgs.BetterGrblSupportPlugin()
    plugin._logger = logger
    plugin.initialize()
    return plugin, lines.lines


class HideSecrets(unittest.TestCase):
    def test_the_value_goes_and_the_name_stays(self):
        for name in ("$Sta/Password", "$AP/Password", "$sta/password", "$Notification/T1", "$Notification/T2",
                     "$Notification/TS"):
            with self.subTest(name=name):
                hidden = _bgs.hide_secrets("cmd=[%s=%s] cmd_type=[None]" % (name, SECRET))
                self.assertEqual(hidden, "cmd=[%s=<hidden>" % name)

    def test_only_the_line_with_the_secret_loses_its_tail(self):
        hidden = _bgs.hide_secrets("$Sta/SSID=shop\r\n$Sta/Password=%s\r\n$10=1" % SECRET)
        self.assertEqual(hidden, "$Sta/SSID=shop\r\n$Sta/Password=<hidden>\r\n$10=1")

    def test_other_lines_are_left_alone(self):
        for line in ("G1 X10 F600", "$Sta/SSID=shop", "$Report/Interval=200", "tracked cmd: [$$] result: [ok]",
                     "$Notification/Type=1"):
            with self.subTest(line=line):
                self.assertEqual(_bgs.hide_secrets(line), line)


class PluginLog(unittest.TestCase):
    def test_a_sent_password_line_is_hidden_in_every_form_the_plugin_logs(self):
        plugin, lines = started_plugin("test.secrets.sent")
        cmd = "$Sta/Password=" + SECRET
        plugin._logger.debug(f"__init__: hook_gcode_sending phase=[sending] cmd=[{cmd}] cmd_type=[None] gcode=[None]")
        plugin._logger.debug("queuing command [%s] wait=%r", cmd, False)
        plugin._logger.debug(f"_bgs: queue_cmds_and_send cmds=[{[cmd, '$G']}] wait=[False]")
        plugin._logger.debug(f"__init__: on_api_command data=[{dict(command=cmd)}]")
        self.assertEqual(len(lines), 4)
        for line in lines:
            self.assertNotIn("hunter2", line)
            self.assertIn("$Sta/Password=<hidden>", line)

    def test_a_received_password_line_is_hidden(self):
        plugin, lines = started_plugin("test.secrets.received")
        plugin._logger.debug("__init__: hook_gcode_received line=[{}]".format("$AP/Password=" + SECRET + "<cr><lf>"))
        self.assertEqual(lines, ["__init__: hook_gcode_received line=[$AP/Password=<hidden>"])

    def test_the_real_queue_call_logs_no_secret(self):
        plugin, lines = started_plugin("test.secrets.queue")
        plugin.grblCmdQueue = []
        _bgs.queue_cmds_and_send(plugin, ["$Sta/Password=" + SECRET])
        self.assertEqual(len(lines), 2)
        self.assertFalse([line for line in lines if "hunter2" in line], lines)
        self.assertTrue([line for line in lines if "$Sta/Password=<hidden>" in line], lines)

    def test_a_plain_line_is_logged_as_written(self):
        plugin, lines = started_plugin("test.secrets.plain")
        plugin._logger.debug("queuing command [%s] wait=%r", "G1 X10", False)
        self.assertEqual(lines, ["queuing command [G1 X10] wait=False"])


if __name__ == "__main__":
    unittest.main()
