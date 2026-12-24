# Glossary

Terms used in Better Grbl Support's docs.

| Term | Meaning |
|---|---|
| **BGS** | Better Grbl Support, this plugin. Plugin id `bettergrblsupport`. |
| **`_bgs` profile** | The OctoPrint printer profile BGS creates. BGS acts only while it is selected. |
| **Grbl** | Open-source firmware for CNC machines and lasers. BGS targets Grbl 1.1. |
| **Grbl_Esp32** | A port of Grbl to the ESP32 chip. |
| **FluidNC** | Grbl_Esp32's successor. It is set up with a YAML file, not `$` settings alone. |
| **`$$`** | Grbl's command to list every setting. |
| **`$H`** | Grbl's homing cycle. |
| **`$X`** | Grbl's unlock: clears an alarm without homing. |
| **`$I`** | Grbl's build info: version and build options. |
| **`$SLP`** | Grbl's sleep: powers down the motors. |
| **`$22`** | Grbl's setting that turns homing on. |
| **`$30`** | Grbl's max spindle or laser `S` value. |
| **`$32`** | Grbl's laser mode switch. |
| **`?`** | Grbl's status request. It answers with the state and position. |
| **`!`** | Feed hold: Grbl stops motion smoothly and keeps its place. |
| **`~`** | Cycle start: resumes from a feed hold. |
| **Soft reset** | Ctrl-X (`0x18`). Stops everything and keeps the connection. BGS sends it for Soft Reset and cancel. |
| **Realtime command** | A single byte, such as `?`, `!` or `~`, that Grbl acts on at once, ahead of its buffer. |
| **Alarm** | Grbl's locked state after a limit hit, a failed home or a power-up with homing on. Clear it with `$X` or `$H`. |
| **`ALARM:n`, `error:n`** | Grbl's numbered alarm and error codes. BGS shows their meaning. |
| **Work origin** | The point a job's coordinates start from. |
| **WCS** | Work coordinate system, `G54` to `G59`. BGS sets the origin in the active one with `G10 L20`. |
| **Framing** | Tracing a job's outline before cutting, to check where it lands. |
| **Job position** | Where a job's own absolute (`G90`) coordinates put it in the active work coordinate system. **Frame at Job Position** traces the outline there. |
| **Fixed place** | A job has one when its file alone says where it runs: `G90` before its first X or Y move, moves on both axes, and no `G91`, `G20`, `G92`, `G10` or `G55` to `G59.3`. The file must be in OctoPrint's local storage. Only such a job gets the **Frame at Job Position** button. |
| **DEBUG** | The most detailed log level. Set it for `octoprint.plugins.bettergrblsupport` in **Settings > Logging**. It takes effect at once. |
| **Local storage** | OctoPrint's own uploads folder, as opposed to a file on the controller's SD card. BGS scans only local files. |
| **Starting Position** | The 3 by 3 grid in the Framing panel. It says which point of the frame the head sits on when **Draw Frame** starts. |
| **`ok`** | Grbl's answer to each line it accepts. OctoPrint waits for it before sending the next line. |
| **Homing** | The cycle that finds the machine's limit switches so positions are known. `$H` starts it. |
| **Feed rate** | Cutting speed, the `F` word, in mm or inches per minute. |
| **Spindle** | The rotating cutter motor of a CNC machine. `M3` or `M4` starts it at speed `S`, `M5` stops it. On a laser the same words set the beam. |
| **`G90`, `G91`** | Absolute and relative positioning. After `G90` an X or Y is a place, after `G91` a distance. |
| **`G20`, `G21`** | Inches and millimetres. |
| **`G92`, `G10`** | G-code words that move the work origin from inside a file. |
| **Safety door** | A Grbl input that pauses and retracts the tool when a door opens. Parking uses it. |
| **E-stop** | The machine's emergency stop switch. It cuts power. No software replaces it. |
| **Baud rate** | Serial speed. Grbl 1.1 boards usually run at 115200. |
| **API key** | The key OctoPrint wants on a REST call. Make one under **Settings > Application Keys**. |
| **Weak laser** | A low-power beam to aim the laser. |
| **Z-probe** | Finding the work's top by touching a plate with the tool. |
| **Touch plate** | The metal plate the tool touches when probing. |
| **Air assist** | Air blown at the laser cut. Grbl drives it as coolant, `M7`, `M8` and `M9`. |
| **Parking** | Grbl's safety-door retract, built into some firmware. |
| **Drain** | Short name for BGS's pause mode "Finish moves, lift Z". The settings show only the quoted name. |
| **Hold** | Short name for BGS's pause mode "Stop at once, no lift". Also Grbl's `Hold` state during a feed hold. Context tells them apart. |
| **Override** | A percent applied to feed, plunge or power while a job runs. |
| **Normalised copy** | The copy of a job BGS rewrites for the GCode Viewer, as Grbl would run it. |
| **Terminal filter** | A pattern that hides matching lines in OctoPrint's Terminal tab. |
| **Helper** | A function another plugin calls in-process, through `get_helpers`. |
| **Software Update** | OctoPrint's built-in updater. It offers BGS releases. |
| **Stable, RC, Development** | BGS's update channels: `master` releases, `rc` pre-releases, `devel` commits. |
| **Wizard** | The panel BGS shows on first start and after an upgrade with new release notes. |
| **Idle, Run, Hold, Door, Alarm** | Grbl's machine states, shown on the Control tab. |
| **Invert Z** | Setting for machines whose Z axis moves the opposite way. It flips the pause lift. |
| **Jog** | A manual move from the Control tab. Grbl 1.1 runs it as `$J=`. |
| **Plunge** | A Z move into the work. Its speed is the plunge rate. |
| **Long running commands** | OctoPrint's list of commands that may take long to answer `ok`. |
| **Printer Safety Check** | OctoPrint plugin that warns about firmware. BGS disables it. |
| **Plugin Manager** | OctoPrint's settings page to install and remove plugins. |
| **Smoothie** | Smoothieware firmware. Some BGS commands send Smoothie forms, such as `M999` to unlock. |
| **`M112`** | OctoPrint's emergency stop G-code. Grbl refuses it with `error:20`. Use Soft Reset. |
| **`G28`** | OctoPrint's Home G-code. On Grbl it moves to a stored spot and does not home. Use Home Machine, which sends `$H`. |
| **`G10 L20`** | Sets work origin at the current spot. BGS's origin buttons use it. |
| **`M999`** | OctoPrint's reset-after-error command, and Smoothie's unlock. BGS's `reset` helper sends it, and BGS turns it into a soft reset for Grbl. |
| **serial.log** | OctoPrint's serial traffic log. Turn it on under Settings > Serial Connection. |
| **`devel`, `rc`, `master`** | The git branches behind the Development, RC and Stable channels. |
| **Fast-forward** | A push that only adds commits, never rewrites them. |
| **No-reply address** | A GitHub email of the form `<id>+<user>@users.noreply.github.com`. Release commits use it. |
| **Pre-release** | A GitHub release marked not final. The RC channel offers these. |
