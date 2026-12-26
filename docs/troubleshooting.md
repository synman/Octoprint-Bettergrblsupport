# Troubleshooting

Symptom, cause and fix for Better Grbl Support (BGS). Terms are in the [glossary](glossary.md).

## First, collect

- `octoprint.log`, in OctoPrint's `logs` folder. BGS logs under `octoprint.plugins.bettergrblsupport`.
- The serial log: **Settings > Serial Connection > General > Log communication to serial.log**, then reproduce. Turn it off after.
- For more detail, set the `octoprint.plugins.bettergrblsupport` logger to `DEBUG` in **Settings > Logging**. It takes effect at once, with no restart, and stays set across restarts.
- At `DEBUG` BGS logs every line sent and received. From 2.3.4 it hides the value of a `$.../Password=` or `$Notification/T1=`, `T2=`, `TS=` setting line in its own log lines. Before 2.3.4 BGS logged such a line whole. OctoPrint's `serial.log` and Terminal tab are not BGS's and still show it whole on every version, so read any log before you attach it.
- What the controller says: send `$I` (build info) and `$$` (settings) from the Terminal tab.

## BGS does nothing: no Grbl state, jog does nothing

**Cause:** another printer profile is selected. BGS acts only on `_bgs`.
**Fix:** select **Better Grbl Support** in the Connection panel, then reconnect.

## OctoPrint keeps asking for a restart

**Cause:** BGS changed a global OctoPrint setting, such as a hidden tab or a disabled plugin. These need a restart.
**Fix:** restart once. If it asks on every start, a setting is fighting another plugin. Check **Settings > Plugin Manager** for something re-enabling `gcodeviewer` or Printer Safety Check.

## Stuck in "Connecting"

**Cause:** the controller opens the port but answers nothing to `?`, `$I` or a reset. Seen on an STM32 USB board after a long job.
**Fix:** power-cycle the controller fully: its main power off and USB unplugged. Cycling only USB is not enough when the machine's supply keeps the board powered.

## Connects on `AUTO`, but times out at a fixed baud rate

The terminal shows `There was a timeout while trying to connect to the printer` and no `Send:` line before it.

**Cause:** OctoPrint is set to wait for the firmware to say `start`. Grbl never does. Boards that reset when the port opens still connect, because BGS takes their banner as the answer. A board on native USB, such as an ESP32-S3, does not reset, so both sides wait. `AUTO` ignores this setting.
**Fix:** untick **Wait for `start` on connect** in OctoPrint's serial connection settings, save, then connect again.

## Connects, then goes quiet after a few seconds

**Cause:** part of a reply was lost on the wire during connect, with its `ok`. BGS up to 2.3.3 then stopped asking for status until a **Soft Reset**. Later versions ask again after about 10 seconds.
**Fix:** **Soft Reset** gets it going. If lines in the terminal are cut short or run into each other, look at the USB side: a shared or unpowered hub, a camera on the same cable, or a weak supply.

## `ALARM:1`, `ALARM:2` or another alarm

The Control tab shows the alarm and its meaning from `static/txt/grbl_alarms.txt`.

- Hard or soft limit hit: jog clear of the switch, then **Unlock** (`$X`) and **Home Machine**.
- After a power-up on a machine with `$22=1`: home first. `Alarm` here is normal.

## `error:9` (G-code locked out)

**Cause:** Grbl refuses G-code while it is in Alarm or jogging.
**Fix:** wait for a jog to end. In Alarm, **Unlock** or **Home Machine**, then retry.

## `error:20` and OctoPrint goes Offline

**Cause:** OctoPrint's emergency stop sent `M112`. Grbl does not support it, and OctoPrint closes the port on the error.
**Fix:** reconnect. Use **Soft Reset** to stop a Grbl machine. It keeps the connection.

## OctoPrint's Home button moves somewhere odd

**Cause:** OctoPrint sends `G28`, which on Grbl moves to the stored `G28` position. It is not homing.
**Fix:** use **Home Machine** (`$H`).

## Laser stays lit after a cancel

**Cause:** some firmware, such as a LaserUpgrades Grbl 1.1f fork, relights the laser after a reset out of a hold. It still reports `M5 S0`.
**Fix:** first make it safe. Hit the machine's E-stop or cut laser power. A Soft Reset does not help here, because the reset is what relights it. Then upgrade to 2.3.3 or later. Cancel then sends `M3 S0` and `M5` after the reset. If it still happens, send `M3 S0` then `M5` from the Terminal, and report it with the serial log.

## Stuck in "Pausing" or "Resuming"

**Cause:** before 2.3.3, a line queued during a hold, such as an event subscription's `M8` or `M9`, waited for an `ok` Grbl never sends during a hold.
**Fix:** upgrade to 2.3.3 or later. If it persists, attach the serial log to an issue. Details: [pause-resume.md](pause-resume.md).

## Pause drives the tool into the work

**Cause:** before 2.3.3 the pause lift was always `Z+`, even with Invert Z on.
**Fix:** upgrade to 2.3.3 or later. The lift now follows **Invert Z Axis**.

## A feed override runs far too fast

**Cause:** before 2.3.3 an override compounded on a value that already carried it.
**Fix:** upgrade to 2.3.3 or later. Overrides now apply once to the job's own feed.

## Draw Frame traces a different place than the job cuts

**Cause:** **Draw Frame** traces from where the head sits, with relative moves. A job in absolute coordinates (`G90`) runs where its own X and Y put it, wherever the head was parked.
**Fix:** from 2.3.4, select the file and click **Frame at Job Position**, the button under **Draw Frame**. On an older version, jog to the job's lower left corner, the smallest X and Y in the file, pick the bottom left **Starting Position**, then **Draw Frame**.

## Framing failed: The controller has not said which version of Grbl it runs yet

**Cause:** framing lights the weak laser and then moves, and a board older than Grbl 1.1 refuses the moves of a newer one. So BGS sends no frame until the board has said what it is, by its start banner or its answer to `$I`. Most boards print the banner while OctoPrint connects, and you never see this message (proof: `boardKnown` in `octoprint_bettergrblsupport/__init__.py`, `FrameWaitsForTheBoard` in `tests/startup/test_grbl_version.py`).
**Fix:** wait a second and try again. If it stays, the answer was lost: from 10 seconds after the connect, each try asks the board again. Send `$I` in the Terminal tab to see what the board answers.

## Frame at Job Position does not show

**Cause:** the button shows only for a selected file with a fixed place: it says `G90` before its first X or Y move, moves on both axes, and never uses `G91`, `G20`, `G92`, `G10` or `G55` to `G59.3` (proof: `JOB_POSITION_SPOILERS` in `octoprint_bettergrblsupport/_bgs.py`). A file outside OctoPrint's local storage, such as one on the controller's SD card, never gets the button (proof: `job_bounds` in the same file).
**Fix:** none is needed for a relative job: use **Draw Frame**. For an absolute job, check the file for one of those words. Select the file again to rescan it.

## The GCode Viewer draws the job wrong or off the bed

**Cause:** the viewer is drawing the stored file, not BGS's copy. That happens when **Draw Grbl files in the GCode Viewer** is off, or the file is not in `local` storage. It also happens when BGS's copy would pass 64 MB.
**Fix:** turn the setting on, and keep the file in local storage. See the README's GCode Viewer section.

## The plugin list shows an old version

**Cause:** BGS is linked into OctoPrint from a source tree, not pip-installed. The shown version is the stale pip metadata.
**Fix:** none needed if you meant to link it. Otherwise uninstall and install the release.

## Terminal filters untick themselves after an upgrade

**Cause:** a filter's pattern changed, and a ticked filter is saved by its pattern.
**Fix:** tick it again.

## Report a bug

Open an issue at https://github.com/synman/Octoprint-Bettergrblsupport/issues with the BGS version, the OctoPrint version, `$I` output, `octoprint.log`, and the serial log of the failure.

## Keep this current

Add an entry when an issue is fixed whose symptom users can hit. Drop an entry when the version it names falls out of support.
