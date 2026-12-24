"""The manifest, the imports and the README must agree on what this plugin needs. No network, no install.

A rig's interpreter holds every package OctoPrint brings, so the suite stays green while the plugin imports
something `pyproject.toml` never declared. These tests read the files instead. They check names, never
versions, and see imports inside functions too. They see packages, not programs the code starts.

Run with Python 3.11 or later: ``python -m unittest test_dependencies`` from this directory.
"""
import ast
import os
import re
import sys
import unittest
from pathlib import Path

try:
    import tomllib
except ImportError:  # Python before 3.11
    tomllib = None

ROOT = Path(os.path.dirname(os.path.abspath(__file__))).parent.parent
PACKAGE = "octoprint_bettergrblsupport"
# Import name: the name it is declared under.
DISTRIBUTION = {"yaml": "pyyaml"}
# Imported and never declared. import name: reason.
PROVIDED_BY_THE_HOST = {
    "octoprint": "the host itself: a plugin runs inside OctoPrint and must never install it",
}


def runtime_files():
    return sorted(str(p.relative_to(ROOT)) for p in (ROOT / PACKAGE).rglob("*.py"))


def outside_imports():
    """Import name of each outside package the plugin imports, with one file that does."""
    found = {}
    for name in runtime_files():
        for node in ast.walk(ast.parse((ROOT / name).read_text())):
            if isinstance(node, ast.Import):
                tops = [alias.name.split(".")[0] for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                tops = [node.module.split(".")[0]]
            else:
                continue
            for top in tops:
                if top not in sys.stdlib_module_names and top != PACKAGE:
                    found.setdefault(top, name)
    return found


def declared():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    return {re.split(r"[\s<>=!~;\[]", line.strip(), 1)[0].lower().replace("_", "-") for line in project["dependencies"]}


def readme_dependencies():
    """The text of the README's Dependencies section, or an empty text when it has none."""
    text = (ROOT / "README.md").read_text()
    found = re.search(r"^## Dependencies\s*\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    return found.group(1).lower() if found else ""


@unittest.skipUnless(tomllib, "reading pyproject.toml needs Python 3.11 or later")
class TheManifestAndTheImportsAgree(unittest.TestCase):
    def test_the_reader_sees_the_plugin(self):
        # de-vacuum: with no files or no imports found, the checks below would pass on nothing
        self.assertEqual(len(runtime_files()), 7)
        self.assertIn("octoprint", outside_imports())

    def test_every_outside_import_is_declared(self):
        missing = {name: where for name, where in outside_imports().items()
                   if name not in PROVIDED_BY_THE_HOST and DISTRIBUTION.get(name, name) not in declared()}
        self.assertEqual(missing, {}, "imported by the plugin and not in pyproject.toml's dependencies")

    def test_nothing_declared_is_unused(self):
        used = {DISTRIBUTION.get(name, name) for name in outside_imports()}
        self.assertEqual(declared() - used, set())

    def test_the_host_allowance_is_still_true(self):
        for name in PROVIDED_BY_THE_HOST:
            self.assertIn(name, outside_imports())
            self.assertNotIn(name, declared())

    def test_the_readme_names_each_runtime_package(self):
        section = readme_dependencies()
        self.assertTrue(section, "README.md has no '## Dependencies' section")
        for name in sorted(outside_imports()):
            with self.subTest(package=name):
                self.assertIn(DISTRIBUTION.get(name, name), section)


if __name__ == "__main__":
    unittest.main()
