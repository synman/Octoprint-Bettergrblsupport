# Install Guide

How to install, set up, upgrade and remove Better Grbl Support (BGS).
Terms used here are defined in the [glossary](glossary.md).

## Prerequisites

- OctoPrint 1.11 or 2.0 is recommended. No code check blocks older Python 3 versions, but none were tested (proof: `grep -n is_octoprint_compatible octoprint_bettergrblsupport/_bgs.py`, which only branches on `>=2`). BGS 2.3.3 was tested on OctoPrint 1.11.8 with a Grbl laser, and on OctoPrint 2.0.0rc5 with the Grbl and FluidNC simulators ([simulator-testing.md](simulator-testing.md)).
- Python 3.7 or later, the Python that runs OctoPrint (proof: `requires-python` in `pyproject.toml`).
- No extra Python packages. BGS imports `flask`, `pyyaml` and `requests`, and OctoPrint installs all three (proof: `dependencies` in `pyproject.toml`, `tests/deps/test_dependencies.py`).
- A Grbl controller on USB serial: Grbl 1.1, Grbl_Esp32 or FluidNC. Older Grbl (0.8, 0.9) connects and jogs with plain `G1` moves, but cancelling a jog, laser mode, parking and some pause modes need 1.1.
- Internet access from the OctoPrint host for the Plugin Manager install. A host with no internet installs from a copied archive (below).

## Install

1. In OctoPrint, open **Settings > Plugin Manager > Get More**.
2. Search for **Better Grbl Support** and click **Install**.
   Or paste this URL in **...from URL** and click **Install**:
   `https://github.com/synman/OctoPrint-Bettergrblsupport/archive/master.zip`
3. Restart OctoPrint when the Plugin Manager asks.

Offline host: download the release archive on another machine, copy it over, and install it with OctoPrint's own pip:

```bash
~/oprint/bin/pip install ./Octoprint-Bettergrblsupport-2.3.3.zip   # use the venv that runs OctoPrint
sudo systemctl restart octoprint                                     # or however your OctoPrint restarts
```

## What the first start changes

On its first start BGS sets OctoPrint up for a Grbl machine. It then asks for a second restart. Restart again when the notice shows (proof: `on_after_startup` in `octoprint_bettergrblsupport/__init__.py`).

- It creates the printer profile `_bgs`, makes it the selected and default profile, and remembers your old one.
- BGS acts only while `_bgs` is the selected profile. Select another profile and BGS stays out of the way.
- It turns off model size detection and SD card support.
- It disables OctoPrint's Printer Safety Check plugin.
- It hides the Temperature tab. It keeps the Control tab visible and puts it first.
- It moves its Framing panel to the top of the sidebar.
- It adds Grbl moves and modes (`$H`, `G0` to `G3`, `G20`, `G21`, `G90`, `G91`, `G38.x` and others) to the serial "long running commands".
- It stops OctoPrint sending checksums.

Then the setup wizard shows the Terms of Use and the release notes. It shows again after an upgrade that brings new notes.

## Connect

1. Open the **Connection** panel.
2. Pick the controller's serial port, and the baud rate it uses. Grbl 1.1 boards usually run at 115200. USB CDC boards, such as STM32 and FluidNC, ignore the baud rate.
3. Pick the printer profile **Better Grbl Support** (`_bgs`).
4. Click **Connect**. The state should read **Operational**, and the Control tab should show the Grbl state, such as `Idle` or `Alarm`.

Next: the [operator's guide](operators-guide.md).

## Upgrade

OctoPrint's **Software Update** offers new versions. BGS has three channels (proof: `get_update_information` in `__init__.py`):

| Channel | Branch | How to pick it |
|---|---|---|
| Stable | `master` releases | Default |
| Release Candidate | `rc` pre-releases | Settings > Software Update > Better Grbl Support, release channel |
| Development | every commit on `devel` | Settings > Better Grbl Support > "Subscribe to DEVEL branch", then restart |

Restart OctoPrint after every upgrade. BGS is a restart-needing plugin.

To leave Release Candidate or Development, pick Stable again, or untick "Subscribe to DEVEL branch" and restart. Software Update does not downgrade. You keep the build you have until a newer stable release ships. To go back at once, reinstall a release archive from the Plugin Manager URL box, such as `https://github.com/synman/Octoprint-Bettergrblsupport/archive/2.3.3.zip`.

## Uninstall

1. Open **Settings > Plugin Manager**.
2. Click the trash icon beside Better Grbl Support, then restart OctoPrint.

On uninstall, or when you disable it in the Plugin Manager, BGS puts back what its first start changed (proof: `cleanup_due_to_uninstall` in `octoprint_bettergrblsupport/_bgs.py`, `tests/startup/test_cleanup.py`). It restores model size detection, SD support and Printer Safety Check, and shows the Temperature tab again. It reselects your old printer profile, or `_default`, and deletes `_bgs`. It turns checksums back on, takes its commands off the long running list, puts OctoPrint's terminal filters back beside your own, re-enables the GCode Viewer plugin and tab, and takes Framing off the sidebar order.

Uninstall does not undo the tab order: the Control tab stays first, and the Terminal stays ahead of the GCode Viewer. The serial settings go back to OctoPrint's defaults, so set again any you had changed yourself before you installed BGS, such as the encoding.

## Keep this current

Update this guide when `on_after_startup`, `cleanup_due_to_uninstall` or `get_update_information` changes, or when a release is tested on a new OctoPrint version.
