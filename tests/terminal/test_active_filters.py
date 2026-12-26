"""The Terminal tab's ticked filters are saved one save at a time (``static/js/bgs_terminal.js``).

Each tick used to start its own save. While one was still running the next went out beside it, and OctoPrint could
store them in the wrong order: the page showed four ticked filters and a reload showed three.

Runs the script itself in Node with a small stand-in for the page. Skipped where there is no ``node``.

    python -m unittest test_active_filters -v
"""
import json
import os
import shutil
import subprocess
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..",
                      "octoprint_bettergrblsupport", "static", "js", "bgs_terminal.js")

PAGE = """
const OCTOPRINT_VIEWMODELS = [], $ = f => f();
function observable(value) {
  const subscribers = [];
  const o = function (v) { if (!arguments.length) return value; value = v; subscribers.forEach(s => s(v)); };
  o.subscribe = s => subscribers.push(s);
  return o;
}
eval(require("fs").readFileSync(process.argv[1], "utf8"));
const saves = [];                                                   // each: what was sent, and how to end it
const stored = observable(["a"]), terminal = { activeFilters: observable([]) };
const settings = { settings: { plugins: { bettergrblsupport: { activeFilters: stored } } },
                   saveData: () => { const s = { sent: stored().slice(), end: () => {} }; saves.push(s); return { always: f => { s.end = f; } }; } };
const vm = new OCTOPRINT_VIEWMODELS[0][0]([terminal, settings]);
vm.onBeforeBinding();
const tick = (...names) => terminal.activeFilters(names), sent = () => saves.map(s => s.sent);
const out = {};
"""


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class ActiveFilters(unittest.TestCase):
    def page(self, steps):
        run = subprocess.run(["node", "-e", PAGE + steps + "\nconsole.log(JSON.stringify(out));", SCRIPT],
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(run.returncode, 0, run.stderr)
        return json.loads(run.stdout)

    def test_the_stored_filters_are_ticked_and_opening_the_page_saves_nothing(self):
        self.assertEqual(self.page("out.ticked = terminal.activeFilters(); out.sent = sent();"), {"ticked": ["a"], "sent": []})

    def test_a_tick_is_saved_at_once(self):
        self.assertEqual(self.page("tick('a', 'b'); out.sent = sent();")["sent"], [["a", "b"]])

    def test_ticks_during_a_save_go_out_in_one_save_after_it(self):
        got = self.page("""
            tick('a', 'b'); tick('a', 'b', 'c'); tick('a', 'b', 'c', 'd');
            out.during = sent(); saves[0].end(); out.after = sent(); saves[1].end(); out.last = sent();""")
        self.assertEqual(got["during"], [["a", "b"]])
        self.assertEqual(got["after"], [["a", "b"], ["a", "b", "c", "d"]])
        self.assertEqual(got["last"], got["after"])

    def test_a_tick_after_a_save_is_done_is_saved(self):
        self.assertEqual(self.page("tick('b'); saves[0].end(); tick(); out.sent = sent();")["sent"], [["b"], []])


if __name__ == "__main__":
    unittest.main()
