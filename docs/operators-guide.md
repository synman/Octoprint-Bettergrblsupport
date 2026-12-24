# Operator's Guide

Day-to-day use of Better Grbl Support (BGS) on a Grbl laser or CNC machine.
Install it first: [install-guide.md](install-guide.md). Terms are in the [glossary](glossary.md).
When something goes wrong: [troubleshooting.md](troubleshooting.md).

BGS acts only while the printer profile `_bgs` (Better Grbl Support) is selected.

## Where things are

| Place | What you do there |
|---|---|
| **Control** tab | Jog, home, set origin, sleep, unlock, soft reset, weak laser, feed, plunge and power overrides, probing |
| **Framing** panel, top of the sidebar | Trace the job's outline before you cut |
| **Terminal** tab | Send raw Grbl commands, pick which noisy lines to hide |
| **Settings > Better Grbl Support** | Everything in the settings table below, plus Grbl `$$` and FluidNC settings |

## A normal job

1. Connect. The Control tab shows the Grbl state. `Alarm` after power-up is normal on a machine with homing.
2. Click **Home Machine** (`$H`), or **Unlock** (`$X`) if your machine has no homing.
3. Jog to the work. Pick a distance, then use the arrows. Keys work too: `1` to `7` pick the distance, arrows and `w`/`s` move.
4. Set the work origin with the origin buttons. They send `G10 L20` for the axis you pick, in the active work coordinate system (`G54` and up), plus any origin offset.
5. Optional: **Weak Laser** sends `M3 S<Weak Laser Intensity>` to aim. It works only in laser mode. Click it again to turn it off.
6. Upload the file and select it. BGS scans it for its size and origin. It shows the size when "Notify when Job Framing size is computed" is on.
7. In the Framing panel pick the starting position, one of 9 points, then **Draw Frame**. The head traces the job's outline at the framing feed rate, starting from where it is now.
   - **Frame at Job Position** appears under **Draw Frame** when the selected job has a fixed place. It moves the head to the job's lower left corner, in the job's own coordinates, and traces the outline there. It ends at that corner. It moves X and Y only, at the framing feed rate. In laser mode the weak laser comes on before the travel to the corner, stays on for the outline, and goes off at the end (`M5 S0`). With laser mode off, nothing is switched on.

     | Job without a fixed place | Job with a fixed place |
     |---|---|
     | <img src="images/framing-panel-draw-frame-only.png" width="300" alt="Material Framing panel with Draw Frame only"> | <img src="images/framing-panel-frame-at-job-position.png" width="300" alt="Material Framing panel with Draw Frame and Frame at Job Position"> |
   - A job has a fixed place when it says `G90` before its first X or Y move, moves on both axes, and never uses `G91`, `G20`, `G92`, `G10` or `G55` to `G59.3`. The file must be in OctoPrint's local storage, not on the controller's SD card (proof: `JOB_POSITION_SPOILERS` in `octoprint_bettergrblsupport/_bgs.py`, `tests/framing/test_job_framing.py`). A file uploaded before this feature is scanned again when you select it.
8. Click **Print**. The Control tab now reads "Running".
9. Pause, resume and cancel work from OctoPrint's buttons. See [Pause, resume and cancel](#pause-resume-and-cancel).

## Pause, resume and cancel

- **Laser job** (`$32=1`, or FluidNC laser mode): pause stops at once with a feed hold `!`. Resume sends `~`.
- **Spindle job, default "Finish moves, lift Z"**: the moves already in the controller run out. Then the spindle stops and Z lifts 5 mm, away from the work. Resume restores the spindle, speed, feed and units, waits for spin-up and lowers Z.
- **"Stop at once, no lift"**: a feed hold with no lift.
- **Controller parking** (off by default): uses Grbl's safety-door parking when the controller was built with it.
- **Cancel**: feed hold, wait for the hold, then a soft reset. In laser mode it then sends `M3 S0` and `M5` so the laser is off on every firmware.

Full detail: [pause-resume.md](pause-resume.md).

## Overrides

The Control tab's **Feed Rate**, **Plunge Rate** and **Speed / Power** modifiers set a percentage. Click **Set** to apply it. BGS sends the job's own programmed feed or power once, scaled. Setting 100 takes effect at once.

## Grbl settings

**Settings > Better Grbl Support > Grbl Settings** lists every `$` setting with its meaning. Edit a value there to write it to the controller. Backup and restore copy all settings to and from OctoPrint's settings. FluidNC shows its YAML configuration under **FluidNC Settings** instead.

## Settings

All on **Settings > Better Grbl Support** (proof: `get_settings_defaults` in `octoprint_bettergrblsupport/__init__.py` and `templates/bettergrblsupport_settings.jinja2`). A `*` on the page means the change needs an OctoPrint restart.

| Section | Setting | Default | What it does |
|---|---|---|---|
| User Interface | Material Framing is always at top of sidebar * | on | Keeps the Framing panel first |
| User Interface | Hide the Octoprint Temperature tab * | on | Grbl has no heaters |
| User Interface | Hide the Octoprint GCode Viewer tab * | off | Turns off the viewer and its tab |
| User Interface | Draw Grbl files in the GCode Viewer as Grbl moves them | on | See the README's GCode Viewer section |
| Probing | Confirm all Probe actions | on | Asks before each probe moves |
| Probing | Z-Probe Method | Disabled | Disabled, single point or multi point |
| Probing | Multipoint Calculation | Highest | How several touches become one height |
| Probing | Touchplate Height (Z), Width (X), Length (Y) | 15, 3, 3 mm | Your touch plate's size |
| Probing | Z Probe Distance, X/Y Probe Distance | 0, 30 mm | How far a probe travels looking for contact |
| Probing | Z Probe End Position | 5 mm | Where Z goes after a probe |
| Miscellaneous | Initial Jog Distance | 10 mm | The jog distance at start |
| Miscellaneous | Framing Feed Rate | 25 percent | Framing speed, as a percent of the fastest axis's max rate (`$110` to `$112`) |
| Miscellaneous | Weak Laser Intensity | 1 | The `S` value Weak Laser sends, on your `$30` scale |
| Miscellaneous | Origin Offsets, X, Y, Z | off, 0 | Offsets applied when you set a workspace origin |
| Miscellaneous | Invert X, Y, Z Axis | off | Flip jog, frame and probe directions |
| Miscellaneous | Has A Axis, Has B Axis | off | Show A and B jog controls |
| Miscellaneous | Automatic Sleep, Inactivity Time | off, 20 min | Sends `$SLP` after idle time |
| Miscellaneous | Automatic Cooldown, Frequency, Duration | off, 60, 15 min | During a job, pauses every Frequency minutes for Duration minutes, then resumes |
| Miscellaneous | Pause with the controller's parking | off | See pause above |
| Miscellaneous | Pause without parking | Finish moves, lift Z | Or "Stop at once, no lift" |
| Miscellaneous | A pause switches coolant (air assist) off | off | Coolant off while paused, back on resume |
| Miscellaneous | Notify when Job Framing size is computed | on | A popup with the job's size |
| Miscellaneous | Subscribe to DEVEL branch * | off | Software Update follows every `devel` commit |
| Grbl Options | Look for M8 / M9 Command, And Execute | off | When Grbl turns coolant on or off, also runs your shell command on the OctoPrint host, such as an air-assist relay |
| Grbl Options | Delay sending until Idle | on | Runs the M9 command only once the machine is Idle |
| Grbl Options | Hello, Status, Position, Dwell Command | `$$`, `?`, `?`, `G4 P0.001` | What BGS sends in place of `M115`, the status poll, `M114` and `M400` |
| FluidNC Settings | Auto Report Position, Interval | off, 1000 ms | FluidNC pushes status instead of being polled |

## Terminal filters

The Terminal tab lists BGS's filters, such as status requests and replies. A ticked filter hides those lines. Your picks are saved on the server, so every browser sees them.

## For other plugins and scripts

- In-process helpers: see the README's "Helpers for other plugins".
- REST API: `POST /api/plugin/bettergrblsupport` with a JSON `command` and an API key. Make a key under Settings > Application Keys, or your user menu > User Settings > Application Keys. Commands (proof: `get_api_commands` in `__init__.py`): `sleep`, `reset`, `unlock`, `homing`, `toggleWeak`, `cancelProbe`, `getNotifications`, `clearNotifications`, `backupGrblSettings`, `restoreGrblSettings`, `frame` (`length`, `width`), `frameJob`, `origin` (`origin_axis`), `move` (`sessionId`, `direction`, `distance`, `axis`), `updateGrblSetting` (`id`, `value`), `feedRate` (`feed_rate`), `plungeRate` (`plunge_rate`), `powerRate` (`power_rate`).

```bash
curl -s -X POST -H "X-Api-Key: $OCTO_KEY" -H "Content-Type: application/json" \
  -d '{"command":"unlock"}' http://octopi.local/api/plugin/bettergrblsupport
```

## What OctoPrint's printer buttons do on Grbl

- OctoPrint's **Home** sends `G28`. On Grbl that moves to a stored position. It does not home. Use **Home Machine**.
- OctoPrint's emergency stop sends `M112`. Grbl refuses it with `error:20`, and OctoPrint then closes the port. Use **Soft Reset** instead. It keeps the connection.
- **Cool down** sends nothing. Grbl reports no heaters.

## Keep this current

Update this guide when `get_settings_defaults`, the settings or control templates, or `get_api_commands` change.
