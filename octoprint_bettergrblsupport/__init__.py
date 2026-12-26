#!/usr/bin/python
#
# Written by:  Shell M. Shrader (https://github.com/synman/Octoprint-Bettergrblsupport)
# Copyright [2021] [Shell M. Shrader]
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
#
# References
#
# https://web.archive.org/web/20211123161339/https://wiki.shapeoko.com/index.php/G-Code
# https://citeseerx.ist.psu.edu/viewdoc/download;jsessionid=B69BCE8C0F7F5071B56B464AB4CA8C56?doi=10.1.1.15.7813&rep=rep1&type=pdf
# https://github.com/gnea/grbl/blob/master/doc/markdown/commands.md
# https://github.com/gnea/grbl/wiki/Grbl-v1.1-Jogging
# https://github.com/gnea/grbl/wiki/Grbl-v1.1-Configuration#10---status-report-mask
# https://github.com/gnea/grbl/wiki/Grbl-v1.1-Interface#grbl-push-messages
# https://reprap.org/wiki/G-code
# http://wiki.fluidnc.com/en/home
#

from octoprint.events import Events
from octoprint.util.comm import gcode_command_for_cmd
from shutil import copyfile

from . import _bgs
from . import _viewer

import octoprint.plugin

import logging
import os
import time
import subprocess
import threading

import re
import json
import flask

from octoprint.access.permissions import Permissions
from octoprint.server.util.flask import no_firstrun_access
import yaml

# Grbl 1.1 realtime command bytes by the names the Control tab, the API and scripts use
REALTIME_ALIASES = {
    "SAFETYDOOR": b"\x84", "CANCELJOG": b"\x85",
    "FEEDNORMAL": b"\x90", "FEEDPLUS10": b"\x91", "FEEDMINUS10": b"\x92", "FEEDPLUS1": b"\x93", "FEEDMINUS1": b"\x94",
    "SPINDLENORMAL": b"\x99", "SPINDLEPLUS10": b"\x9a", "SPINDLEMINUS10": b"\x9b", "SPINDLEPLUS1": b"\x9c",
    "SPINDLEMINUS1": b"\x9d", "TOGGLESPINDLE": b"\x9e",
}

# seconds without a line of the answer before a tracked request ($$, $I, $G, $#) counts as lost
TRACKED_REQUEST_TIMEOUT = 10


class BetterGrblSupportPlugin(octoprint.plugin.SettingsPlugin,
                              octoprint.plugin.SimpleApiPlugin,
                              octoprint.plugin.BlueprintPlugin,
                              octoprint.plugin.AssetPlugin,
                              octoprint.plugin.TemplatePlugin,
                              octoprint.plugin.StartupPlugin,
                              octoprint.plugin.EventHandlerPlugin,
                              octoprint.plugin.WizardPlugin,
                              octoprint.plugin.RestartNeedingPlugin):

    def __init__(self): 
        self.hideTempTab = True
        self.hideGCodeTab = False
        self.helloCommand = "$$"
        self.statusCommand = "?"
        self.dwellCommand = "G4 P0.001"
        self.positionCommand = "?"
        self.suppressM114 = True
        self.suppressM400 = True
        self.suppressM105 = True
        self.suppressM115 = True
        self.suppressM110 = True
        self.disablePolling = True
        self.disableModelSizeDetection = True
        self.neverSendChecksum = True
        self.reOrderSidebar = True
        self.disablePrinterSafety = True
        self.weakLaserValue = float(1)
        self.framingPercentOfMaxSpeed = float(25)

        self.lastGCommand = ""

        self.overrideM8 = False
        self.overrideM9 = False
        self.delayM9 = True

        self.M9DelayActive = False
        
        self.m8Command = ""
        self.m9Command = ""

        self.grblMode = None
        self.grblState = None
        self.grblX = float(0)
        self.grblY = float(0)
        self.grblZ = float(0)
        self.grblA = float(0)
        self.grblB = float(0)
        self.grblActivePins = ""
        self.grblSpeed = float(0)
        self.grblPowerLevel = float(0)
        self.positioning = 0
        self.grblUnits = "G21"
        self.grblMotionMode = "G0"
        # the F word of the last job line, in the job's units (grblSpeed also follows the controller's FS: report)
        self.grblJobFeed = float(0)
        # the S word of the last job line, as the job sent it (before the power override)
        self.grblJobPower = float(0)
        self.pendingDistanceRestore = None
        self.coolant = "M9"
        self.grblCoordinateSystem = "G54"
        self.grblMCode = "M5"

        # status reports received, to tell a fresh one from a stale one
        self.grblStatusSeq = 0
        # the state field of the last status report as the controller sent it (grblState is also set by events)
        self.grblReportedState = ""
        # time.monotonic() before which a queued status request ("?") is still awaiting its reply
        self.grblQueueHold = 0
        # a jog we started is not over until Grbl reports Jog and then something else (or this time passes)
        self.jogGuardUntil = 0
        self.jogSeen = False
        # feed hold sent for a pause (the pause M400 would block in a hold) / cancel in progress
        self.pauseHoldActive = False
        # the strategy of the pause in progress (_bgs.pause_strategy), which _bgs.resume_hold starts again
        self.pauseStrategy = "drain"
        # G-code bytes sent to the controller while it is held (see _bgs.finish_pause_hold)
        self.holdBytes = 0
        # acknowledgements the controller will send that OctoPrint did not spend (see _bgs.fake_ack)
        self.strayOksOwed = 0
        # Z when the pause sent the safety-door byte, to tell afterwards whether parking moved it (_bgs.resume_from_park)
        self.parkStartZ = float(0)
        # settings: use firmware parking for a pause when the controller has it / what a pause does without it
        self.pauseParking = False
        self.pauseMode = "drain"
        # setting: a pause switches flood coolant (air assist) off and the resume puts it back (_bgs.set_coolant)
        self.pauseCoolantOff = False
        # the coolant word the job had when the pause began, what the resume restores
        self.coolantAtPause = "M9"
        self.cancelling = False
        # cancel_motion() is still stopping the machine (PrintCancelled fires before it is done)
        self.cancelMotionActive = False
        # a cancel's reset armed the laser-off lines for the controller's banner (_bgs.laser_off_after_reset)
        self.laserOffAfterReset = False

        self.timeRef = 0

        self.grblErrors = {}
        self.grblAlarms = {}
        self.grblSettingsNames = {}
        self.grblSettings = {}
        self.grblSettingsText = ""

        self.ignoreErrors = False
        self.doSmoothie = False

        # errors in the first seconds after connecting answer the connect handshake and are suppressed, until
        # a command that is not part of that handshake is sent
        self.userCommandSinceConnect = False
        # the $<id>=<value> an updateGrblSetting request is waiting on (see _bgs.set_grbl_setting_and_wait)
        self.settingWaiter = None

        self.grblCmdQueue = []
        self.notifications = []

        self.grblVersion = "unknown"

        self.zProbeOffset = 15.00
        self.zProbeTravel = 0.00
        self.zProbeEndPos = 5.00

        self.feedRate = float(0)
        self.plungeRate = float(0)
        self.powerRate = float(0)

        self.autoSleep = False
        self.autoSleepInterval = 20

        self.autoSleepTimer = time.monotonic()

        self.autoCooldown = False
        self.autoCooldownFrequency = 60
        self.autoCooldownDuration = 15

        self.invertX = 1
        self.invertY = 1
        self.invertZ = 1

        self.connectionState = None

        self.trackedCmds = ["$CD", "$CONFIG/DUMP", "$$", "$+", "$S", "M115", "$SETTINGS/LIST", "$I", "$BUILD/INFO", "$G", "$GCODE/MODES", "$#"]
        self.lastRequest = []
        self.lastResponse = ""
        # when a tracked request was last sent or last had a line of its answer (see hook_gcode_sending)
        self.lastRequestTime = 0.0

        self.fluidSettings = None
        self.fluidConfig = None
        self.fluidYaml = None

        self.noStatusRequests = False

        self.hasA = False
        self.hasB = False
        self.hasZ = True    # until a status report says the controller has no Z axis

        self.originOffsets = False
        self.originXOffset = 0.0
        self.originYOffset = 0.0
        self.originZOffset = 0.0

        self.fluidAutoReport = False
        self.autoRepportInterval = 1000

        # TODO:  clean this up
        self.is_printing = False
        self.is_operational = False

        self.offsets = {}

        self.bgs_filters = _bgs.bgs_terminal_filters()

        self.bgsFilters = self.bgs_filters

        self.settingsVersion = 9
        self.wizardVersion = 25
        
        self.whenConnected = time.monotonic()
        self.handshakeSent = False
        # this connection's board has said what it is, by its banner or its answer to $I (see on_api_command, frame)
        self.boardKnown = False

        self.octoprintVersion = octoprint.server.VERSION

        # load up our item/value pairs for errors, warnings, and settings
        _bgs.load_grbl_descriptions(self)

    # #~~ SettingsPlugin mixin
    def get_settings_defaults(self):
        self._logger.debug("__init__: get_settings_defaults")

        return dict(
            hideTempTab = True,
            hideGCodeTab = False,
            viewerNormalize = True,
            hello = "$$",
            statusCommand = "?",
            dwellCommand = "G4 P0.001",
            positionCommand = "?",
            suppressM114 = True,
            suppressM400 = True,
            suppressM105 = True,
            suppressM115 = True,
            suppressM110 = True,
            disablePolling = True,
            frame_length = 100,
            frame_width = 100,
            frame_origin = None,
            distance = float(10),
            control_distance = float(0),
            is_printing = False,
            is_operational = False,
            disableModelSizeDetection = True,
            neverSendChecksum = True,
            reOrderSidebar = True,
            disablePrinterSafety = True,
            grblSettingsText = None,
            grblSettingsBackup = "",
            zProbeOffset = 15.00,
            xProbeOffset = float(3),
            yProbeOffset = float(3),
            zProbeTravel = 0.00,
            xyProbeTravel = float(30),
            zProbeEndPos = 5.00,
            weakLaserValue = float(1),
            framingPercentOfMaxSpeed = float(25),
            overrideM8 = False,
            overrideM9 = False,
            delayM9 = True,
            m8Command = "",
            m9Command = "",
            ignoreErrors = False,
            doSmoothie = False,
            grblVersion = "unknown",
            laserMode = False,
            old_profile = "_default",
            profile_fixed = False,
            useDevChannel = False,
            zprobeMethod = "NONE",
            zprobeCalc = "MIN",
            autoSleep = False,
            autoSleepInterval = 20,
            autoCooldown = False,
            autoCooldownFrequency = 60,
            autoCooldownDuration = 15,
            pauseParking = False,
            pauseMode = "drain",
            pauseCoolantOff = False,
            zProbeConfirmActions = True,
            wizard_version = 1,
            invertX = False,
            invertY = False,
            invertZ = False,
            notifyFrameSize = True,
            bgsFilters = self.bgs_filters,
            activeFilters = [],
            fluidYaml = None,
            fluidSettings = {},
            hasA = False,
            hasB = False,
            fluidAutoReport=False,
            autoReportInterval=1000,
            originOffsets = False,
            originXOffset = 0.0,
            originYOffset = 0.0,
            originZOffset = 0.0
        )


    # _logger is injected after __init__: every line the plugin logs passes this filter, see _bgs.SECRET_SETTING
    def initialize(self):
        self._logger.addFilter(_bgs.SecretFilter())

    # called once the settings are read and migrated, before OctoPrint connects or answers a request.
    # on_after_startup is too late: the port can be open by then, and the first lines would go by the defaults
    def on_settings_initialized(self):
        # let's only do stuff if our profile is selected
        if self._printer_profile_manager.get_current_or_default()["id"] == "_bgs":
            self._load_config()

    def on_after_startup(self):
        self._logger.debug("__init__: on_after_startup")

        restart_required = False

        # establish initial state for printer status
        self._settings.set_boolean(["is_printing"], self._printer.is_printing())
        self._settings.set_boolean(["is_operational"], self._printer.is_operational())

        # fix for V-Carve Grbl Toolpath referencing T1
        dest = self._settings.global_get_basefolder("printerProfiles") + os.path.sep + "_bgs.profile"

        if not os.path.exists(dest):
            src = os.path.dirname(os.path.realpath(__file__)) + os.path.sep + "static" + os.path.sep + "txt" + os.path.sep + "_bgs.profile"
            copyfile(src, dest)
            self._settings.set(["old_profile"], self._printer_profile_manager.get_current_or_default()["id"])
            self._printer_profile_manager.select("_bgs")
            self._printer_profile_manager.set_default("_bgs")
            self._logger.info("bgs printer profile created and selected")
            restart_required = True

        # let's only do stuff if our profile is selected
        if self._printer_profile_manager.get_current_or_default()["id"] != "_bgs":
            self._logger.info("bgs printer profile is not active")
            return

        self._load_config()

        # hardcoded global settings -- should revisit how I manage these
        self._settings.global_set_boolean(["feature", "modelSizeDetection"], not self.disableModelSizeDetection)
        self._settings.global_set_boolean(["feature", "sdSupport"], False)
        _bgs.set_never_send_checksum(self, self.neverSendChecksum)

        if self.neverSendChecksum:
            self._settings.global_set(_bgs.serial_settings_path(["checksumRequiringCommands"]), [])

        # initialize config.yaml disabled plugins list
        disabledPlugins = self._settings.global_get(["plugins", "_disabled"])
        if disabledPlugins is None:
            disabledPlugins = []

        # initialize config.yaml disabled tabs list
        disabledTabs = self._settings.global_get(["appearance", "components", "disabled", "tab"])
        if disabledTabs is None:
            disabledTabs = []

        # initialize config.yaml ordered sidebar list
        orderedSidebar = self._settings.global_get(["appearance", "components", "order", "sidebar"])
        if orderedSidebar is None:
            orderedSidebar = []

        # initialize ordered tabs
        orderedTabs = self._settings.global_get(["appearance", "components", "order", "tab"])
        if orderedTabs is None:
            orderedTabs = []

        # disable the printer safety check plugin
        if self.disablePrinterSafety:
            if "printer_safety_check" not in disabledPlugins:
                disabledPlugins.append("printer_safety_check")
                restart_required = True
        else:
            if "printer_safety_check" in disabledPlugins:
                disabledPlugins.remove("printer_safety_check")
                restart_required = True

        # disable the gcodeviewer plugin
        if self.hideGCodeTab:
            if "gcodeviewer" not in disabledPlugins:
                disabledPlugins.append("gcodeviewer")
                restart_required = True
            if "plugin_gcodeviewer" not in disabledTabs:
                disabledTabs.append("plugin_gcodeviewer")
                restart_required = True
        else:
            if "gcodeviewer" in disabledPlugins:
                disabledPlugins.remove("gcodeviewer")
                restart_required = True
            if "plugin_gcodeviewer" in disabledTabs:
                disabledTabs.remove("plugin_gcodeviewer")
                restart_required = True

        if self.hideTempTab:
            if "temperature" not in disabledTabs:
                disabledTabs.append("temperature")
                restart_required = True
        else:
            if "temperature" in disabledTabs:
                disabledTabs.remove("temperature")
                restart_required = True

        # ensure control tab is visible
        if "control" in disabledTabs:
            disabledTabs.remove("control")
            restart_required = True

        # ensure control is first tab
        if "control" in orderedTabs:
            orderedTabs.remove("control")
            orderedTabs.insert(0, "control")
            self._settings.global_set(["appearance", "components", "order", "tab"], orderedTabs)

        # ensure the terminal comes before the gcode viewer
        if "terminal" in orderedTabs and "plugin_gcodeviewer" in orderedTabs and \
                orderedTabs.index("terminal") > orderedTabs.index("plugin_gcodeviewer"):
            orderedTabs.remove("terminal")
            orderedTabs.insert(orderedTabs.index("plugin_gcodeviewer"), "terminal")
            self._settings.global_set(["appearance", "components", "order", "tab"], orderedTabs)
            restart_required = True

        # ensure i am at the top of the sidebar
        if "plugin_bettergrblsupport" in orderedSidebar:
            orderedSidebar.remove("plugin_bettergrblsupport")
        if self.reOrderSidebar:
            orderedSidebar.insert(0, "plugin_bettergrblsupport")

        self._settings.global_set(["plugins", "_disabled"], disabledPlugins)
        self._settings.global_set(["appearance", "components", "disabled", "tab"], disabledTabs)
        self._settings.global_set(["appearance", "components", "order", "sidebar"], orderedSidebar)

        # add pretty much all of grbl to long running commands list
        longCmds = self._settings.global_get(_bgs.serial_settings_path(["longRunningCommands"]))
        if longCmds is None:
            longCmds = []

        if "$H" not in longCmds:
            longCmds.append("$H")
        if "G92" not in longCmds:
            longCmds.append("G92")
        if "G30" not in longCmds:
            longCmds.append("G30")
        if "G53" not in longCmds:
            longCmds.append("G53")
        if "G54" not in longCmds:
            longCmds.append("G54")

        if "G20" not in longCmds:
            longCmds.append("G20")
        if "G21" not in longCmds:
            longCmds.append("G21")

        if "G90" not in longCmds:
            longCmds.append("G90")
        if "G91" not in longCmds:
            longCmds.append("G91")

        if "G38.1" not in longCmds:
            longCmds.append("G38.1")
        if "G38.2" not in longCmds:
            longCmds.append("G38.2")
        if "G38.3" not in longCmds:
            longCmds.append("G38.3")
        if "G38.4" not in longCmds:
            longCmds.append("G38.4")
        if "G38.5" not in longCmds:
            longCmds.append("G38.5")

        if "G0" not in longCmds:
            longCmds.append("G0")
        if "G1" not in longCmds:
            longCmds.append("G1")
        if "G2" not in longCmds:
            longCmds.append("G2")
        if "G3" not in longCmds:
            longCmds.append("G3")
        if "G4" not in longCmds:
            longCmds.append("G4")

        if "M3" not in longCmds:
            longCmds.append("M3")
        if "M4" not in longCmds:
            longCmds.append("M4")
        if "M5" not in longCmds:
            longCmds.append("M5")
        if "M7" not in longCmds:
            longCmds.append("M7")
        if "M8" not in longCmds:
            longCmds.append("M8")
        if "M9" not in longCmds:
            longCmds.append("M9")
        if "M30" not in longCmds:
            longCmds.append("M30")

        self._settings.global_set(_bgs.serial_settings_path(["longRunningCommands"]), longCmds)

        self._settings.global_set(_bgs.serial_settings_path(["maxCommunicationTimeouts", "long"]), 0)
        self._settings.global_set(_bgs.serial_settings_path(["maxCommunicationTimeouts", "idle"]), 0)

        self._settings.global_set(_bgs.serial_settings_path(["encoding"]), "latin_1")
        self._settings.global_set_boolean(_bgs.serial_settings_path(["sanityCheckTools"]), False)

        _bgs.merge_terminal_filters(self)
        _bgs.normalize_active_filters(self)

        self._settings.save()

        # remove scripts/gcode/afterPrintCancelled because it does stupid stuff with tools
        oldCancelScript = os.path.realpath(os.path.join(self._settings.global_get_basefolder("scripts"), "gcode", "oldAfterPrintCancelled"))
        currentCancelScript = os.path.realpath(os.path.join(self._settings.global_get_basefolder("scripts"), "gcode", "afterPrintCancelled"))

        if not os.path.exists(oldCancelScript):
            if os.path.exists(currentCancelScript):
                os.rename(currentCancelScript, oldCancelScript)
            else:
                os.makedirs(os.path.dirname(oldCancelScript), exist_ok=True)
                open(oldCancelScript, 'a')

        #  lets sneak in a reset (M999) on establishing a connection
        oldConnectedScript = os.path.realpath(os.path.join(self._settings.global_get_basefolder("scripts"), "gcode", "oldAfterPrinterConnected"))
        currentConnectedScript = os.path.realpath(os.path.join(self._settings.global_get_basefolder("scripts"), "gcode", "afterPrinterConnected"))

        if not os.path.exists(oldConnectedScript):
            if os.path.exists(currentConnectedScript): 
                os.rename(currentConnectedScript, oldConnectedScript)
            else:
                os.makedirs(os.path.dirname(oldConnectedScript), exist_ok=True)
                open(oldConnectedScript, 'a')
            src = os.path.dirname(os.path.realpath(__file__)) + os.path.sep + "static" + os.path.sep + "txt" + os.path.sep + "afterPrinterConnected"
            copyfile(src, currentConnectedScript)

        if restart_required:
            self._plugin_manager.send_plugin_message(self._identifier, dict(type="restart_required"))

    # only reads our settings, writes none: it also runs before the server is up
    def _load_config(self):
        self.hideTempTab = self._settings.get_boolean(["hideTempTab"])
        self.hideGCodeTab = self._settings.get_boolean(["hideGCodeTab"])

        self.helloCommand = self._settings.get(["hello"])
        self.statusCommand = self._settings.get(["statusCommand"])
        self.dwellCommand = self._settings.get(["dwellCommand"])
        self.positionCommand = self._settings.get(["positionCommand"])
        self.suppressM105 = self._settings.get_boolean(["suppressM105"])
        self.suppressM114 = self._settings.get_boolean(["suppressM114"])
        self.suppressM115 = self._settings.get_boolean(["suppressM115"])
        self.suppressM110 = self._settings.get_boolean(["suppressM110"])
        self.suppressM400 = self._settings.get_boolean(["suppressM400"])
        self.disablePolling = self._settings.get_boolean(["disablePolling"])

        self.disableModelSizeDetection = self._settings.get_boolean(["disableModelSizeDetection"])
        self.neverSendChecksum = self._settings.get_boolean(["neverSendChecksum"])

        self.reOrderSidebar = self._settings.get_boolean(["reOrderSidebar"])

        self.overrideM8 = self._settings.get_boolean(["overrideM8"])
        self.overrideM9 = self._settings.get_boolean(["overrideM9"])
        self.delayM9 = self._settings.get_boolean(["delayM9"])
        self.m8Command = self._settings.get(["m8Command"])
        self.m9Command = self._settings.get(["m9Command"])

        self.ignoreErrors = self._settings.get(["ignoreErrors"])
        self.doSmoothie = self._settings.get(["doSmoothie"])

        self.weakLaserValue = float(self._settings.get(["weakLaserValue"]))
        self.framingPercentOfMaxSpeed = float(self._settings.get(["framingPercentOfMaxSpeed"]))

        self.grblSettingsText = self._settings.get(["grblSettingsText"])
        self.grblVersion = self._settings.get(["grblVersion"])

        self.zProbeOffset = float(self._settings.get(["zProbeOffset"]))
        self.zProbeTravel = float(self._settings.get(["zProbeTravel"]))
        self.zProbeEndPos = float(self._settings.get(["zProbeEndPos"]))

        self.autoSleep = self._settings.get_boolean(["autoSleep"])
        self.autoSleepInterval = round(float(self._settings.get(["autoSleepInterval"])))

        self.autoCooldown = self._settings.get_boolean(["autoCooldown"])
        self.autoCooldownFrequency = round(float(self._settings.get(["autoCooldownFrequency"])))
        self.autoCooldownDuration = round(float(self._settings.get(["autoCooldownDuration"])))

        self.pauseParking = self._settings.get_boolean(["pauseParking"])
        self.pauseMode = "hold" if self._settings.get(["pauseMode"]) == "hold" else "drain"
        self.pauseCoolantOff = self._settings.get_boolean(["pauseCoolantOff"])

        self.invertX = -1 if self._settings.get_boolean(["invertX"]) else 1
        self.invertY = -1 if self._settings.get_boolean(["invertY"]) else 1
        self.invertZ = -1 if self._settings.get_boolean(["invertZ"]) else 1
        self._logger.debug(f"axis inversion X=[{self.invertX}] Y=[{self.invertY}] Z=[{self.invertZ}]")

        self.hasA = self._settings.get_boolean(["hasA"])
        self.hasB = self._settings.get_boolean(["hasB"])

        self.originOffsets = self._settings.get_boolean(["originOffsets"])
        self.originXOffset = float(self._settings.get(["originXOffset"]))
        self.originYOffset = float(self._settings.get(["originYOffset"]))
        self.originZOffset = float(self._settings.get(["originZOffset"]))

        self.fluidAutoReport = self._settings.get_boolean(["fluidAutoReport"])
        self.autoReportInterval = self._settings.get(["autoReportInterval"])

        fluidYaml = self._settings.get(["fluidYaml"])
        if fluidYaml is not None and len(fluidYaml) > 0:
            self.fluidYaml = yaml.safe_load(fluidYaml)

        self.fluidSettings = self._settings.get(["fluidSettings"])

        _bgs.load_grbl_settings(self)

    def get_settings_version(self):
        self._logger.debug("__init__: get_settings_version")
        return self.settingsVersion

    def on_settings_migrate(self, target, current):
        self._logger.debug(f"__init__: on_settings_migrate target=[{target}] current=[{current}]")

        if current is None or current != target:
            if not self._settings.get_boolean(["profile_fixed"]):
                profile = self._settings.global_get_basefolder("printerProfiles") + os.path.sep + "_bgs.profile"
                # only a pre-v8 config still needs the stale profile removed; a v8 config already went through
                # that (2.3.2 crashed right after removing it, so the flag was never persisted) and its profile
                # may carry the user's own edits
                if (current is None or current < 8) and os.path.exists(profile):
                    os.remove(profile)
                self._settings.set_boolean(["profile_fixed"], True)

            orderedTabs = self._settings.global_get(["appearance", "components", "order", "tab"])
            if "plugin_bettergrblsupport" in orderedTabs:
                orderedTabs.remove("plugin_bettergrblsupport")
                self._settings.global_set(["appearance", "components", "order", "tab"], orderedTabs)
            if "control" in orderedTabs:
                orderedTabs.remove("control")
                orderedTabs.insert(0, "control")
                self._settings.global_set(["appearance", "components", "order", "tab"], orderedTabs)
            if "gcodeviewer" in orderedTabs:
                orderedTabs.remove("gcodeviewer")
                self._settings.global_set(["appearance", "components", "order", "tab"], orderedTabs)

            disabledTabs = self._settings.global_get(["appearance", "components", "disabled", "tab"])
            if "control" in disabledTabs:
                disabledTabs.remove("control")
                self._settings.global_set(["appearance", "components", "disabled", "tab"], disabledTabs)
            if "gcodeviewer" in disabledTabs:
                disabledTabs.remove("gcodeviewer")
                self._settings.global_set(["appearance", "components", "disabled", "tab"], disabledTabs)

            if self._settings.get(["statusCommand"]) == "?$G":
                self._settings.set(["statusCommand"], "?")
                self.statusCommand = "?"

            self._settings.set(["dwellCommand"], "G4 P0.001")
            self.dwellCommand = "G4 P0.001"

            # v9: the built-in G-code viewer is Grbl-aware now (normalised copies), so stop hiding it
            if current is not None and current < 9:
                self._settings.set_boolean(["hideGCodeTab"], False)
                self.hideGCodeTab = False

            self._settings.remove(["reOrderTabs"])
            self._settings.remove(["hideControlTab"])
            self._settings.remove(["showZ"])
            self._settings.remove(["distance"])
            self._settings.remove(["customControls"])

            self._settings.save()
            self._logger.info("Migrated to settings v%d from v%d", target, 1 if current is None else current)
            self._plugin_manager.send_plugin_message(self._identifier, dict(type="restart_required"))

    def on_settings_save(self, data):
        self._logger.debug(f"__init__: on_settings_save data=[{data}]")
        # let's only do stuff if our profile is selected
        if self._printer_profile_manager.get_current_or_default()["id"] != "_bgs":
            return

        # override origin offsets if they are all zero
        if "originOffsets" in data or "originXOffset" in data or "originYOffset" in data or "originZOffset" in data:
            offsetX = float (self.originXOffset)
            offsetY = float (self.originYOffset)
            offsetZ = float (self.originZOffset)
            if "originXOffset" in data:
                offsetX = float(data["originXOffset"])
            if "originYOffset" in data:
                offsetY = float(data["originYOffset"])
            if "originZOffset" in data:
                offsetZ = float(data["originZOffset"])
            if offsetX == 0.0 and offsetY == 0.0 and offsetZ == 0.0:
                data["originOffsets"] = False
            # a save that carries only some of the fields leaves the others as they are
            if not data.get("originOffsets", self.originOffsets):
                data["originXOffset"] = 0.0
                data["originYOffset"] = 0.0
                data["originZOffset"] = 0.0
            self._logger.debug(f"origin offsets changed: {data}")

        self._logger.debug("saving settings")
        octoprint.plugin.SettingsPlugin.on_settings_save(self, data)

        # let's bail if our only changes are frame dimensions or activeFilters
        if "frame_width" in data or "frame_length" in data or "frame_origin" in data or "activeFilters" in data:
            return

        # pause status requests
        self.noStatusRequests = True

        # reload our config
        self.on_after_startup()

        if not self._printer.is_printing(): 
            if "fluidYaml" in data or "fluidSettings" in data:
                # save our fluid config
                if "fluidYaml" in data:
                    self.fluidConfig = data.get("fluidYaml").replace("NO PIN", "NO_PIN")
                    self.fluidYaml = yaml.safe_load(self.fluidConfig)

                    if str(self.fluidSettings.get("HTTP/Enable") or "").upper() == "ON":
                        uploaded, why = _bgs.upload_fluid_config(self)
                        if uploaded:
                            if "fluidSettings" not in data:
                                self._printer.commands("$Bye")
                        else:
                            self._logger.warning(f"__init__: on_settings_save unable to save fluid config over HTTP ({why}), sending it over the serial line")
                            _bgs.update_fluid_config(self)
                    else: 
                        _bgs.update_fluid_config(self)

                # save our fluid settings
                if "fluidSettings" in data:
                    for key, value in data.get("fluidSettings", {}).items():
                        self._printer.commands(f"${key}={value}")

                    self._printer.commands("$Bye")
                    threading.Thread(target=_bgs.send_command_now, kwargs={"printer": self._printer, "logger": self._logger, "cmd": "$CD", "waitTime": 10}).start()

    
                # refresh our grbl settings
                if not _bgs.is_grbl_fluidnc(self):
                    if self.doSmoothie:
                        self._printer.commands("Cat /sd/config")
                    else:
                        self._printer.commands("$+" if _bgs.is_grbl_esp32(self) else "$$")

        # resume status requests (after 10 seconds)
        threading.Thread(target=_bgs.defer_resuming_status_reports, args=(self, 10, "fluidYaml" in data or "fluidSettings" in data)).start()

    # #~~ AssetPlugin mixin
    def get_assets(self):
        self._logger.debug("__init__: get_assets")

        # Define your plugin's asset files to automatically include in the
        # core UI here.
        return dict(js=['js/bettergrblsupport_control.js', 'js/bettergrblsupport_settings.js', 'js/bgs_framing.js', 
                        'js/bettergrblsupport_wizard.js', 'js/bgs_terminal.js', 'js/bgs_viewer.js'],
                    css=['css/bettergrblsupport_control.css', 'css/bettergrblsupport_settings.css', 'css/bgs_framing.css'],
                    less=['less/bettergrblsupport.less', "less/bgs_framing.less"])

    # #~~ BlueprintPlugin mixin: normalised copies for the built-in G-code viewer
    def _viewer_files(self, storage, filename):
        src = _viewer.source_path(self._file_manager, storage, filename)
        if src is None:
            flask.abort(404)
        meta = self._file_manager.get_metadata(storage, filename) or {}
        if storage == "local" and not meta.get("bgs_origin"):
            # the frame routine normally runs on upload/select; run it now so the job lands on the bed
            _bgs.defer_generate_metadata_for_file(self, filename, False)
            meta = self._file_manager.get_metadata(storage, filename) or {}
        shift = _viewer.origin_shift(meta.get("bgs_origin"), meta.get("bgs_width"), meta.get("bgs_length"))
        cache_dir = os.path.join(self.get_plugin_data_folder(), "viewer-cache")
        return src, _viewer.cached(cache_dir, storage, filename, src, shift)

    @octoprint.plugin.BlueprintPlugin.route("/viewer/<string:storage>/<path:filename>", methods=["GET"])
    @no_firstrun_access
    @Permissions.GCODE_VIEWER.require(403)
    @Permissions.FILES_DOWNLOAD.require(403)
    def viewer_gcode(self, storage, filename):
        src, built = self._viewer_files(storage, filename)
        path, mode = (built[0], "normalized/1") if built else (src, "passthrough")
        response = flask.make_response(flask.send_file(path, mimetype="text/plain", max_age=0))
        response.headers["X-Original-Content-Length"] = str(os.path.getsize(path))
        response.headers["Cache-Control"] = "no-cache"
        response.headers["X-BGS-Viewer"] = mode
        return response

    @octoprint.plugin.BlueprintPlugin.route("/viewer-map/<string:storage>/<path:filename>", methods=["GET"])
    @no_firstrun_access
    @Permissions.GCODE_VIEWER.require(403)
    @Permissions.FILES_DOWNLOAD.require(403)
    def viewer_map(self, storage, filename):
        _, built = self._viewer_files(storage, filename)
        if not built:
            flask.abort(404)
        response = flask.make_response(flask.send_file(built[1], mimetype="application/json", max_age=0))
        response.headers["Cache-Control"] = "no-cache"
        return response

    def get_blueprint_api_prefixes(self):
        return ["/viewer-map/"]

    def is_blueprint_csrf_protected(self):
        return True

    # #~~ TemplatePlugin mixin
    def get_template_configs(self):
        self._logger.debug("__init__: get_template_configs")

        return [
            {
                    "type": "settings",
                    "template": "bettergrblsupport_settings.jinja2",
                    "custom_bindings": True
            },
            {
                    "type": "sidebar",
                    "name": "Material Framing",
                    "icon": "th",
                    "template": "bgsframing_sidebar.jinja2",
                    "custom_bindings": True
            },
            {
                    "type": "wizard",
                    "name": "Better Grbl Support",
                    "template": "bettergrblsupport_wizard.jinja2",
                    "custom_bindings": False
            },
            {
                    "type": "generic",
                    "template": "bettergrblsupport_control.jinja2",
            }
        ]

    def is_template_autoescaped(self):
        return True

    # #-- EventHandlerPlugin mix-in
    def on_event(self, event, payload):
        _bgs.on_event(self, event, payload)


    def on_plugin_pending_uninstall(self):  # this will work in some next release of octoprint
        self._logger.debug("__init__: on_plugin_pending_uninstall")

        self._logger.debug('we are being uninstalled via on_plugin_pending_uninstall :(')
        _bgs.cleanup_due_to_uninstall(self)
        self._logger.debug('uninstall cleanup completed (this house is clean)')


    def get_extension_tree(self, *args, **kwargs):
        return dict(
                model=dict(
        		grbl_gcode=["gc", "nc"]
                )
        )


    # #-- gcode sending hook
    def hook_gcode_sending(self, comm_instance, phase, cmd, cmd_type, gcode, *args, **kwargs):
        self._logger.debug("__init__: hook_gcode_sending phase=[%s] cmd=[%s] cmd_type=[%s] gcode=[%s]", phase, cmd, cmd_type, gcode)
        # let's only do stuff if our profile is selected
        if self._printer_profile_manager.get_current_or_default()["id"] != "_bgs":
            return None

        cmd = cmd.lstrip("\r").lstrip("\n").rstrip("\r").rstrip("\n")
        requested = cmd

        # suppress temperature if machine is printing or
        # running fluidnc auto reporting
        if "M105" in cmd.upper() or cmd.startswith(self.statusCommand):
            # a tracked request holds polling back until its ok. When the ok is lost on the wire, nothing else would
            # ever retire it: no status, and in time OctoPrint takes the silence for a dead controller. A job is left
            # alone, a line may well wait behind the planner that long.
            if (len(self.lastRequest) > 0 and not self._printer.is_printing()
                    and time.monotonic() - self.lastRequestTime > TRACKED_REQUEST_TIMEOUT):
                self._logger.warning("no complete answer to %s, status requests resume", self.lastRequest)
                self.lastRequest = []
                self.lastResponse = ""

            if (self.disablePolling and self._printer.is_printing()) or len(self.lastRequest) > 0 or self.noStatusRequests:
                self._logger.debug('Ignoring %s', cmd)
                return (None, )

            if self.suppressM105:
                # go to sleep if autosleep and now - last > interval
                # self._logger.debug("autosleep enabled={} interval={} timer={} time={} diff={}".format(self.autoSleep, self.autoSleepInterval, self.autoSleepTimer, time.monotonic(), time.monotonic() - self.autoSleepTimer))
                if self.autoSleep and time.monotonic() - self.autoSleepTimer > self.autoSleepInterval * 60:
                    if self.grblState.upper() != "SLEEP" and self._printer.is_operational() and not self._printer.is_printing():
                        _bgs.queue_cmds_and_send(self, ["$SLP"])
                    else:
                        self._logger.debug("resetting autosleep timer")
                        self.autoSleepTimer = time.monotonic()

                # odd edge case where a machine could be asleep or holding while connecting
                # TODO: this may no longer be valid given refactoring
                if not self._printer.is_operational() and self.grblState.upper() in ("SLEEP", "HOLD:0", "HOLD:1", "DOOR:0", "DOOR:1"):
                    _bgs.send_command_now(self._printer, self._logger, "M999")

                # pop any queued commands if state is IDLE or HOLD:0, DOOR:0, CHECK, or ALARM
                _bgs.release_queued_command(self)

                if _bgs.is_grbl_fluidnc(self) and self.fluidAutoReport:
                    # let fluidnc handle status reports
                    self._logger.debug('Allowing FluidNC to handle status report')
                    return (None, )

                # a one-character status request is a realtime byte: as a line, the controller would acknowledge
                # the newline behind it, an ok OctoPrint never spent
                if len(self.statusCommand) == 1 and _bgs.realtime_available(self):
                    self._logger.debug('Rewriting M105 as a realtime %s', self.statusCommand)
                    _bgs.send_realtime(self, self.statusCommand.encode("latin-1"))
                    return (None, )

                self._logger.debug('Rewriting M105 as %s', self.statusCommand)
                return (self.statusCommand, )

        self.autoSleepTimer = time.monotonic()
        tags = kwargs.get("tags") or set()

        # a realtime character typed or scripted as a line: out of band, as the controller treats it, and without the
        # newline OctoPrint would append (the controller acknowledges that empty line: an ok nothing waits for)
        if (cmd in ("!", "~", "\x18") or (len(cmd) == 1 and ord(cmd) >= 0x80)) and _bgs.realtime_available(self):
            if cmd == "!" and self.grblState.upper() != "ALARM":
                _bgs.set_grbl_state(self, "Hold:1")
            elif cmd == "~":
                _bgs.schedule_status_refresh(self)
            _bgs.send_realtime(self, cmd.encode("latin-1"))
            return (None, )

        # a job that is being cancelled must not run the leftovers of the pause or resume script (OctoPrint tags them)
        if self.cancelling and ("script:beforePrintResumed" in tags or "script:afterPrintPaused" in tags):
            self._logger.debug('Dropping [%s] - job is being cancelled', cmd)
            return (None, )

        # commands that change the controller state: keep grblState in step with them
        if cmd.upper().startswith("$J="):
            _bgs.start_jog_guard(self)
        elif cmd == "!":
            if self.grblState.upper() != "ALARM":
                _bgs.set_grbl_state(self, "Hold:1")
        elif cmd.upper() in ("$X", "~"):
            _bgs.schedule_status_refresh(self)
            if cmd.upper() == "$X":
                # a probe that alarmed could not hand the distance mode back; the unlock is what lets it
                _bgs.send_pending_distance_restore(self)

        # forward on BGS_MULTIPOINT_ZPROBE_MOVE events to _bgs
        if "BGS_MULTIPOINT_ZPROBE_MOVE" in cmd:
            _bgs.multipoint_zprobe_move(self)
            return (None, )

        # hack for unacknowledged grbl commmands
        if "$H" in cmd.upper() or "G38.2" in cmd.upper():
            self.grblState = "Home" if "$H" in cmd.upper() else "Run"
            self._plugin_manager.send_plugin_message(self._identifier, dict(type="grbl_state", state="Run"))

        # suppress comments and extraneous commands that may cause wayward
        # grbl instances to error out
        if cmd.upper().startswith((";", "(", "%")):
            self._logger.debug('Ignoring extraneous [%s]', cmd)
            return (None, )

        # suppress reset line #s
        if self.suppressM110 and cmd.upper().startswith('M110'):
            self._logger.debug('Ignoring %s', cmd)

            if self.connectionState == Events.CONNECTING and not self.handshakeSent:
                self._logger.debug("sending initial handshake")
                self.handshakeSent = True
                cmd = "\n\n\x18"
            else:
                return (None, )

        # suppress initialize SD - M21
        if cmd.upper().startswith('M21'):
            self._logger.debug('Ignoring %s', cmd)
            return (None,)

        # ignore all of these -- they do not apply to GRBL
        # M108 (heater off)
        # M84 (disable motors)
        # M104 (set extruder temperature)
        # M140 (set bed temperature)
        # M106 (fan on/off)
        # N -- suggests a line number and we don't roll like that
        if cmd.upper().startswith(("M108", "M84", "M104", "M140", "M106", "N")):
            self._logger.debug("ignoring [%s]", cmd)
            return (None, )

        # forward on coordinate system change
        if cmd.upper() in ("G54", "G55", "G56", "G57", "G58", "G59"):
            self.grblCoordinateSystem = cmd.upper()
            self._plugin_manager.send_plugin_message(self._identifier, dict(type="grbl_state", coord=self.grblCoordinateSystem))

        # capture M-Command if sent
        mcode = _bgs.spindle_mcode(cmd)
        if mcode is not None:
            self.grblMCode = mcode

        # a cancel never switches coolant on: a subscription's M8 that waited out the hold in OctoPrint's queue goes
        # out right after the reset, when the job it was for is gone (its shell override must not fire either)
        if self.cancelMotionActive and cmd.upper() in ("M7", "M8"):
            self._logger.debug('Dropping [%s] - job is being cancelled', cmd)
            return (None, )

        # Coolant while the job is pausing, paused or resuming: as a line, M8/M9 wait behind the held planner and run
        # after the resume, once it has run dry (a stall in the cut, air on or off at the wrong time). Applied now,
        # through the same path the pause and the resume use (realtime toggle, shell override, tracked state).
        if (cmd.upper() in ("M8", "M9") and _bgs.is_grbl_one_dot_one(self) and _bgs.in_pause_window(self)
                and _bgs.realtime_available(self) and not (_bgs.is_grbl_fluidnc(self) and self.fluidAutoReport)):
            _bgs.set_coolant(self, cmd.upper() == "M8", f"{cmd.upper()} while paused")
            return (None, )

        # only apply coolant handling here if not fluidnc auto reporting
        if not (_bgs.is_grbl_fluidnc(self) and self.fluidAutoReport):
            # M8 (air assist on) processing - work in progress
            if cmd.upper() in ("M7", "M8"):
                self.coolant = cmd.upper()
                self._plugin_manager.send_plugin_message(self._identifier, dict(type="grbl_state", coolant=self.coolant))
                self.M9DelayActive = False

                if self.overrideM8 and cmd.upper() == "M8":
                    self._logger.debug('Turning ON Air Assist')
                    subprocess.Popen(self.m8Command, shell=True)
                    # return (None,)

            # M9 (air assist off) processing - work in progress
            if cmd.upper() == "M9":
                if not self.delayM9:
                    self.coolant = cmd.upper()
                    self._plugin_manager.send_plugin_message(self._identifier, dict(type="grbl_state", coolant=self.coolant))

                if self.overrideM9:
                    if not self.delayM9:
                        self._logger.debug('Turning OFF Air Assist')
                        subprocess.Popen(self.m9Command, shell=True)
                    else:
                        self.M9DelayActive = True
                        self._logger.debug('Delaying OFF Air Assist command until Idle')   
                    # return (None,)

        # Grbl 1.1 realtime commands by name (Control tab, API, scripts): one byte, out of band -- never a line,
        # which would wait its turn in OctoPrint's queue (a hold never gives it one) and whose empty remainder the
        # controller acknowledges as an ok OctoPrint never spent. Nothing to send on pre-1.1 Grbl.
        realtime = REALTIME_ALIASES.get(cmd.upper())
        if realtime is not None:
            if _bgs.is_grbl_one_dot_one(self):
                self._logger.debug("realtime %s", cmd.upper())
                _bgs.send_realtime(self, realtime)
                if cmd.upper() in ("SAFETYDOOR", "CANCELJOG"):
                    _bgs.schedule_status_refresh(self)
            return (None, )

        # rewrite M115 firmware as $$ (hello)
        if self.suppressM115 and cmd.upper().startswith('M115'):
            self._logger.debug('Rewriting M115 as %s', self.helloCommand)

            # let's not be in too big of a rush
            time.sleep(.5)

            if self.doSmoothie:
                self.lastRequest.append("$$")
                self.lastRequestTime = time.monotonic()
                return "Cat /sd/config"

            cmd = "$+" if _bgs.is_grbl_esp32(self) else self.helloCommand

            # in the unlikely event our hello command has been remapped
            if cmd.upper() not in self.trackedCmds:
                self.trackedCmds.append(cmd.upper())

        # Wait for moves to finish before turning off the spindle
        if self.suppressM400 and cmd.upper().startswith('M400'):
            if self.pauseHoldActive:
                # the machine is held: a dwell would be acknowledged only after the resume, and then only once the
                # planner ran dry. A `?` line is answered at once; the newline left behind it is acknowledged after
                # the resume, an ok OctoPrint never spent (see _bgs.fake_ack). The line itself must go out: its
                # on_sent callback is what starts OctoPrint's position request.
                self._logger.debug('Rewriting M400 as %s (feed hold)', self.statusCommand)
                cmd = self.statusCommand
                if gcode_command_for_cmd(cmd) is None:
                    self.strayOksOwed += 1
            else:
                self._logger.debug('Rewriting M400 as %s', self.dwellCommand)
                cmd = self.dwellCommand

        # rewrite M114 current position as ? (typically). OctoPrint only wants a position back, which the report of a
        # realtime ? gives it (the received hook turns a status report into X: Y: Z:): the line itself is not needed
        if self.suppressM114 and cmd.upper().startswith('M114'):
            if len(self.positionCommand) == 1 and _bgs.realtime_available(self):
                self._logger.debug('Rewriting M114 as a realtime %s', self.positionCommand)
                _bgs.send_realtime(self, self.positionCommand.encode("latin-1"))
                return (None, )
            self._logger.debug('Rewriting M114 as %s', self.positionCommand)
            cmd = self.positionCommand

        # soft reset / resume (stolen from Marlin)
        if cmd.upper().startswith('M999') and not self.doSmoothie:
            self._logger.debug('Sending Soft Reset')
            _bgs.add_notifications(self, ["Machine has been reset"])

            # a reset puts Grbl back to its default modal state: nothing is left to restore
            self.pendingDistanceRestore = None
            self.grblJobFeed = float(0)
            self.grblJobPower = float(0)
            self.grblState = "Reset"
            self._plugin_manager.send_plugin_message(self._identifier, dict(type="grbl_state", state="Reset"))
            _bgs.queue_cmds_and_send(self, ["$G"])

            # sanity check on reset
            self.lastRequest = []
            self.lastResponse = ""

            # the reset discards the controller's buffer: nothing queued in it will be acknowledged
            self.strayOksOwed = 0
            self.pauseHoldActive = False
            if _bgs.realtime_available(self):
                _bgs.send_realtime(self, b"\x18")
                return (None, )
            cmd = "\x18"

        # baby stepping (Marlin M290)
        if cmd.upper().startswith("M290"):
            match = re.search(r".*[Xx]\ *(-?[\d.]+).*", cmd)
            if match:
                _bgs.babystep_offset(self, self.grblCoordinateSystem, "X", float(match.groups(1)[0]))
            match = re.search(r".*[Yy]\ *(-?[\d.]+).*", cmd)
            if match:
                _bgs.babystep_offset(self, self.grblCoordinateSystem, "Y", float(match.groups(1)[0]))
            match = re.search(r".*[Zz]\ *(-?[\d.]+).*", cmd)
            if match:
                _bgs.babystep_offset(self, self.grblCoordinateSystem, "Z", float(match.groups(1)[0]))
            match = re.search(r".*[Aa]\ *(-?[\d.]+).*", cmd)
            if match:
                _bgs.babystep_offset(self, self.grblCoordinateSystem, "A", float(match.groups(1)[0]))
            match = re.search(r".*[Bb]\ *(-?[\d.]+).*", cmd)
            if match:
                _bgs.babystep_offset(self, self.grblCoordinateSystem, "B", float(match.groups(1)[0]))
            return (None,)

        # grbl version info: the stored version stays in force until the answer is in, or a jog sent before it would
        # go out as a plain G1 and leave the controller in G91
        if cmd.upper().startswith("$I"):
            self.fluidYaml = ""
            self._settings.set(["fluidYaml"], self.fluidYaml)
            self._settings.save(trigger_event=True)

        # we need to track the distance mode (G90/G91) for "RUN" position updates, and the units and motion mode
        # so a pause can put them back (see _bgs.track_modal_state: jogs, G90.1/G91.1 and comments do not count)
        # OctoPrint tags the lines of the job with source:file; a jog, a probe or framing move and the line an
        # override change sends come from elsewhere and must not become the job's feed or power. A caller that
        # passes no tags (no provenance to go on) is taken as the job, as before.
        if _bgs.track_modal_state(self, cmd, job=not tags or "source:file" in tags):
            self._plugin_manager.send_plugin_message(self._identifier, dict(type="grbl_state", positioning=self.positioning))

        # save our G command for shorthand post processors
        if cmd.upper().startswith("G"):
            self.lastGCommand = cmd[:3] if cmd[2:3].isnumeric() else cmd[:2]

        # use our saved G command if our line starts with a coordinate
        if cmd.upper().startswith(("X", "Y", "Z")):
            cmd = self.lastGCommand + " " + cmd

        #none of the below applies if fluidnc auto reporting is enabled
        if not (_bgs.is_grbl_fluidnc(self) and self.fluidAutoReport):
            # keep track of distance traveled
            found = False
            foundZ = False

            # a $J= jog carries its own distance mode and leaves the parser's alone (see track_modal_state)
            relative = self.positioning == 1
            if cmd.upper().startswith("$J="):
                relative = "G91" in cmd.upper() or (relative and "G90" not in cmd.upper())

            # match = re.search(r"^G([0][0123]|[0123])(\D.*[Xx]|[Xx])\ *(-?[\d.]+).*", command)
            match = re.search(r".*[Xx]\ *(-?[\d.]+).*", cmd)
            if match:
                self.grblX = float(match.groups(1)[0]) if not relative else self.grblX + float(match.groups(1)[0])
                found = True

            # match = re.search(r"^G([0][0123]|[0123])(\D.*[Yy]|[Yy])\ *(-?[\d.]+).*", command)
            match = re.search(r".*[Yy]\ *(-?[\d.]+).*", cmd)
            if match:
                self.grblY = float(match.groups(1)[0]) if not relative else self.grblY + float(match.groups(1)[0])
                found = True

            # match = re.search(r"^G([0][0123]|[0123])(\D.*[Zz]|[Zz])\ *(-?[\d.]+).*", command)
            match = re.search(r".*[Zz]\ *(-?[\d.]+).*", cmd)
            if match:
                self.grblZ = float(match.groups(1)[0]) if not relative else self.grblZ + float(match.groups(1)[0])
                found = True
                foundZ = True

            #ADD A and B here
            match = re.search(r".*[Aa]\ *(-?[\d.]+).*", cmd)
            if match:
                self.grblA = float(match.groups(1)[0]) if not relative else self.grblA + float(match.groups(1)[0])
                found = True

            match = re.search(r".*[Bb]\ *(-?[\d.]+).*", cmd)
            if match:
                self.grblB = float(match.groups(1)[0]) if not relative else self.grblB + float(match.groups(1)[0])
                found = True

            # match = re.search(r"^[GM]([0][01234]|[01234])(\D.*[Ff]|[Ff])\ *(-?[\d.]+).*", command)
            match = re.search(r".*[Ff]\ *(-?[\d.]+).*", cmd)
            if match:
                grblSpeed = float(match.groups(1)[0])

                if (self.feedRate != 0 or self.plungeRate != 0) and grblSpeed != 0:
                    # check if feed rate is overridden
                    if self.feedRate != 0:
                        if not foundZ:
                            grblSpeed = grblSpeed * self.feedRate
                            cmd = cmd.upper().replace("F" + match.groups(1)[0], f"F{grblSpeed:.3f}")
                            cmd = cmd.upper().replace("F " + match.groups(1)[0], f"F {grblSpeed:.3f}")
                            # self._logger.debug("feed rate modified from [{}] to [{}]".format(match.groups(1)[0], grblSpeed))

                    # check if plunge rate is overridden
                    if self.plungeRate != 0:
                        if foundZ:
                            grblSpeed = grblSpeed * self.plungeRate
                            cmd = cmd.upper().replace("F" + match.groups(1)[0], f"F{grblSpeed:.3f}")
                            cmd = cmd.upper().replace("F " + match.groups(1)[0], f"F {grblSpeed:.3f}")
                            # self._logger.debug("plunge rate modified from [{}] to [{}]".format(match.groups(1)[0], grblSpeed))

                # make sure we post all speed on / off events
                if (grblSpeed == 0 and self.grblSpeed != 0) or (self.grblSpeed == 0 and grblSpeed != 0):
                    self.timeRef = 0

                self.grblSpeed = grblSpeed
                found = True

            # match = re.search(r"^[GM]([0][01234]|[01234])(\D.*[Ss]|[Ss])\ *(-?[\d.]+).*", command)
            match = re.search(r".*[Ss]\ *(-?[\d.]+).*", cmd)
            if match:
                grblPowerLevel = float(match.groups(1)[0])

                # check if power rate is overridden
                if self.powerRate != 0 and grblPowerLevel != 0:
                    grblPowerLevel = grblPowerLevel * self.powerRate
                    cmd = cmd.upper().replace("S" + match.groups(1)[0], f"S{grblPowerLevel:.3f}")
                    cmd = cmd.upper().replace("S " + match.groups(1)[0], f"S {grblPowerLevel:.3f}")
                    # self._logger.debug("power rate modified from [{}] to [{}]".format(match.groups(1)[0], grblPowerLevel))

                # make sure we post all power on / off events
                self.grblPowerLevel = grblPowerLevel
                found = True

            if found:
                currentTime =time.monotonic()
                if currentTime > self.timeRef + 0.25:
                    # self._logger.info("state=[{}] x=[{}] y=[{}] z=[{}] f=[{}] s=[{}]".format(self.grblState, self.grblX, self.grblY, self.grblZ, self.grblSpeed, self.grblPowerLevel))
                    self._plugin_manager.send_plugin_message(self._identifier, dict(type="grbl_state",
                                                                                    mode=self.grblMode,
                                                                                    state=self.grblState,
                                                                                    x=self.grblX,
                                                                                    y=self.grblY,
                                                                                    z=self.grblZ,
                                                                                    a=self.grblA,
                                                                                    b=self.grblB,
                                                                                    speed=self.grblSpeed,
                                                                                    power=self.grblPowerLevel,
                                                                                    positioning=self.positioning,
                                                                                    coolant=self.coolant))
                    self.timeRef = currentTime

        # this line goes out: anything but the connect handshake / status traffic is the user's, and its errors are
        # real, whenever they come
        if not _bgs.is_startup_command(requested):
            self.userCommandSinceConnect = True

        _bgs.note_setting_sent(self, cmd)

        # we only want to track requests we care about
        if cmd.upper() in self.trackedCmds:
            self.lastRequest.append(cmd)
            self.lastRequestTime = time.monotonic()

        # every byte sent into a hold waits in the controller's RX buffer (see _bgs.finish_pause_hold)
        if self.pauseHoldActive:
            self.holdBytes += len(cmd) + 1

        return (cmd, )


    # #-- gcode received hook 
    def hook_gcode_received(self, comm_instance, line, *args, **kwargs):
        # on the path of every received line: build the text only when DEBUG is on
        if self._logger.isEnabledFor(logging.DEBUG):
            self._logger.debug("__init__: hook_gcode_received line=[%s]", line.replace("\r", "<cr>").replace("\n", "<lf>"))

        # let's only do stuff if our profile is selected
        if self._printer_profile_manager.get_current_or_default()["id"] != "_bgs":
            return None

        # look for a status message
        if 'MPos' in line or 'WPos' in line:
            return _bgs.process_grbl_status_msg(self, line)

        # look for an alarm
        if line.lower().startswith('alarm:'):
            return _bgs.process_grbl_alarm(self, line)

        # Grbl 0.8 does not know $I and takes it for a setting number (1.1 sends numbers for errors, not this text)
        if line.lower().startswith("error: bad number format") and self.lastRequest[:1] == ["$I"]:
            _bgs.controller_is_pre_one_dot_one(self, "unknown")
            self.boardKnown = True

        # look for an error
        if not self.ignoreErrors and line.lower().startswith('error:'):
            return _bgs.process_grbl_error(self, line)

        # an ok OctoPrint did not spend a clear on (a `?` line's empty remainder, a line we acknowledged on the
        # controller's behalf during a hold): counting it would let one more line go out unacknowledged for the rest
        # of the job, so it is swallowed
        if line.lstrip().lower().startswith("ok") and self.strayOksOwed > 0:
            self.strayOksOwed -= 1
            self._logger.debug("swallowing an ok OctoPrint did not spend (%d more owed)", self.strayOksOwed)
            return None

        # an updateGrblSetting request waits for its line's answer: this ok is it (an ignored error never gets one)
        if line.lstrip().lower().startswith("ok"):
            _bgs.resolve_setting_waiter(self, True)
        elif self.ignoreErrors and line.lower().startswith('error:'):
            _bgs.resolve_setting_waiter(self, False, line.strip())
            
        if line.startswith('Grbl'):
            # a cancel's reset is done: switch a laser off before anything else goes out (_bgs.cancel_motion)
            _bgs.laser_off_after_reset(self, "banner")
            # a stored version may be another board's: an older one says so here, before any command can be sent
            version = re.match(r"Grbl (([01])\.(\d+)\S*)", line)
            if version and (int(version.group(2)), int(version.group(3))) < (1, 1):
                _bgs.controller_is_pre_one_dot_one(self, version.group(1))
            self.boardKnown = True
            # it all starts here
            return "ok " + line

        # forward any messages to the action notification plugin
        if "MSG:" in line.upper():
            if "MSG:Homed:" in line and _bgs.is_grbl_fluidnc(self) and self.fluidAutoReport:
                    threading.Thread(target=_bgs.send_command_now, kwargs={"printer": self._printer, "logger": self._logger, "cmd": "?", "waitTime": 2}).start()

            ignoreList = ("[MSG:'$H'|'$X' to unlock]", "[MSG:INFO: '$H'|'$X' to unlock]")
            if line.rstrip("\r").rstrip("\n").strip() not in ignoreList:
                # auto reset
                # if "reset to continue" in line.lower():
                    # TODO:  this may not be wise any longer
                    # automatically perform a soft reset if GRBL says we need one
                    # self._printer.commands("M999")
                # else:
                # replace MSG: Disabled / Enabled with check mode info
                line = line.replace("MSG:Disabled", "Check Mode Disabled")
                line = line.replace("MSG:Enabled", "Check Mode Enabled")
                # general clean up of the message
                line = line.replace("[","").replace("]","").replace("MSG:","")
                line = line.replace("\n", "").replace("\r", "")

                if len(line) > 0:
                    _bgs.add_notifications(self, [line])
            return 

        # add a notification if we just z-probed
        # _bgs will pick this up if zProbe is active
        if "PRB:" in line.upper():
            _bgs.add_notifications(self, [line])
            return

        # add to our lastResponse if this is not an acknowledgment
        if "ok" not in line.lower() and len(self.lastRequest) > 0:
            lastResponse = line.rstrip().rstrip("\r").rstrip("\n")
            self.lastResponse = self.lastResponse + lastResponse + "\n" 
            # OctoPrint hands every read timeout to this hook as an empty line: that is silence, not an answer
            if len(lastResponse) > 0:
                self.lastRequestTime = time.monotonic()

        # $G response
        if line.startswith("[GC:"):
            _bgs.process_parser_status_msg(self, line)
            return 

        # grbl settings
        if line.lstrip().startswith("$"):
            match = re.search(r'^[$](-?[\d\.]+)=(-?[\d\.]+)', line)

            if match:
                settingsId = int(match.groups(1)[0])
                settingsValue = match.groups(1)[1]

                self.grblSettings.update({settingsId: [settingsValue, self.grblSettingsNames.get(settingsId)]})
                self._logger.debug(f"setting id=[{settingsId}] value=[{settingsValue}] description=[{self.grblSettingsNames.get(settingsId)}]")

                return line

        if not line.lstrip().lower().startswith("ok"):
            return

        # I've never seen these
        # if line.startswith('{'):
        #      # Regular ACKs
        #      # {0/0}ok
        #      # {5/16}ok
        #     return 'ok '
        # elif '{' in line:
        #      # Ack with return data
        #      # F300S1000{0/0}ok
        #     (before, _, _) = line.partition('{')
        #     return 'ok ' + before
        # else:

        # all that is left is an acknowledgement
        lastResponse = self.lastResponse.lstrip("\r").lstrip("\n").rstrip("\r").rstrip("\n")

        if len(self.lastRequest) > 0 and len(lastResponse) > 0:
            self.lastResponse = ""
            lastRequest = self.lastRequest[0]
            self.lastRequest.pop(0)
            self._logger.debug(f"tracked cmd: [{lastRequest}] result: [{lastResponse}]")

            # fluidnc config downloaded
            if lastRequest.upper() in ("$CD", "$CONFIG/DUMP"):
                self.fluidConfig = lastResponse
                self.fluidYaml = yaml.safe_load(lastResponse)
                self._settings.set(["fluidYaml"], yaml.dump(self.fluidYaml, sort_keys=False).replace(": null", ": "))
                self._settings.set_boolean(["laserMode"], _bgs.is_laser_mode(self))
                self._settings.save(trigger_event=True)
                # retreive the fluid settings out of config yaml (the axes limits come with them)
                self._printer.commands("$S")

            # grbl settings received
            if lastRequest.upper() in ("$$", "$+", "M115"): 
                self._settings.set(["grblSettingsText"], _bgs.save_grbl_settings(self))
                self._settings.set_boolean(["laserMode"], _bgs.is_laser_mode(self))
                # lets populate our x,y,z limits (namely set distance); Z is optional
                if all(id in self.grblSettings for id in (130, 131)):
                    _bgs.get_axes_limits(self)

            # grbl offsets
            if lastRequest.upper() == "$#":
                for offset in lastResponse.split("\n"):
                    offsetpair = offset.replace("[", "").replace("]", "").split(":")
                    offsetkey = offsetpair[0]
                    if offsetkey in ("G54", "G55", "G56", "G57", "G58", "G59"):
                        # one value per axis the controller has: 2-axis machines report only X and Y
                        offsetvalues = offsetpair[1].split(",")
                        self.offsets[offsetkey] = {}
                        for axis, value in zip("xyz", offsetvalues):
                            self.offsets[offsetkey][axis] = float(value)

                self._logger.debug(f"offsets: [{self.offsets}]")

            # grbl version signatures (with ignoreErrors on, an error gets this far: it is no version)
            if lastRequest.upper() in ("$I", "$BUILD/INFO") and not lastResponse.lower().startswith("error:"):
                self.grblVersion = lastResponse.replace("\n", " ").replace("\r", "")
                self._settings.set(["grblVersion"], self.grblVersion)
                # no banner came: this answer is an older board's first word, and the stored laser mode is not its own
                if self.grblVersion.startswith("[0."):
                    _bgs.controller_is_pre_one_dot_one(self, self.grblVersion)
                self.boardKnown = True
                self._settings.save(trigger_event=True)
                # trigger a fluidnc config download if fluid is detected
                if self.fluidConfig is None and _bgs.is_grbl_fluidnc(self):
                    self._printer.commands("$CD")

            # fluid settings outside of config yaml 
            if lastRequest.upper() in ("$S", "$SETTINGS/LIST"):
                self.fluidSettings = json.loads("{" + lastResponse.replace("\r", "").replace("=", '": "').replace("\n", '", ').replace("$", '"').replace("\\", "\\\\") + '"}')
                self._settings.set(["fluidSettings"], self.fluidSettings)
                self._settings.save(trigger_event=True)
                # lets populate our x,y,z limits (namely set distance)
                _bgs.get_axes_limits(self)
                if self.fluidAutoReport:
                    self._printer.commands(f"$Report/Interval={self.autoReportInterval}")
                else:
                    self._printer.commands("$Report/Interval=0")

        return "ok "


    # ~ SimpleApiPlugin
    def on_api_get(self, request):
        return "this space intentionally left blank (for now)\n"
    def is_api_protected(self):
        """
        Explicitly declares that the simple API is protected, silencing the warning.
        """
        return True
    
    def get_api_commands(self):
        self._logger.debug("__init__: get_api_commands")

        return dict(
            sleep=[],
            reset=[],
            unlock=[],
            homing=[],
            toggleWeak=[],
            cancelProbe=[],
            getNotifications=[],
            clearNotifications=[],
            backupGrblSettings=[],
            restoreGrblSettings=[],
            frame=["length", "width"],
            frameJob=[],
            origin=["origin_axis"],
            move=["sessionId", "direction", "distance", "axis"],
            updateGrblSetting=["id", "value"],
            feedRate=["feed_rate"],
            plungeRate=["plunge_rate"],
            powerRate=["power_rate"],
        )

    def on_api_command(self, command, data):
        self._logger.debug(f"__init__: on_api_command data=[{data}]")

        # get our max rates and limits
        xf, yf, zf = _bgs.get_axes_max_rates(self)
        xl, yl, zl = _bgs.get_axes_limits(self)

        if command == "cancelProbe":
            _bgs.grbl_alarm_or_error_occurred(self)
            return

        if command == "sleep":
            self.helper_sleep()
            return

        if command == "unlock":
            self.helper_unlock()
            return

        if command == "reset":
            self.helper_reset()
            return

        if command == "updateGrblSetting":
            try:
                setting_id = int(data.get("id"))
            except (TypeError, ValueError):
                return flask.abort(400, "Grbl setting id must be a number")
            value = str(data.get("value", "")).strip()
            if value == "":
                return flask.abort(400, "Grbl setting value is required")

            # the table only changes once Grbl has acknowledged the new value
            accepted, reason = _bgs.set_grbl_setting_and_wait(self, setting_id, value)
            if not accepted:
                return flask.abort(400, reason)

            self.grblSettings.update({setting_id: [value, self.grblSettingsNames.get(setting_id)]})
            return flask.jsonify({'res': value})

        if command == "backupGrblSettings":
            return flask.jsonify({'res': self.helper_backup_settings()})

        if command == "restoreGrblSettings":
            settings = self.helper_restore_settings()
            if settings is None:
                return
            return flask.jsonify({'res' : settings})

        # a refused homing falls through, as it always has: the catch-all state check below still runs
        if command == "homing" and self.helper_home():
            return

        if command == "feedRate":
            feedRate = float(data.get("feed_rate"))
            if feedRate not in (0, 100):
                self.feedRate = feedRate * .01
            else:
                self.feedRate = float(0)

            # sending the job's own feed rate ensures grbl uses the new override now rather than wait for the
            # job to send one -- it could be a while. It is the programmed feed, in the job's units: this line goes
            # back through the sending hook, which applies the override to it exactly once (grblSpeed is not it:
            # it is the overridden feed, or the controller's FS: report, which is always mm/min)
            if self._printer.is_printing() and self.grblJobFeed > 0:
                self._printer.commands(f"F{self.grblJobFeed}", force=True)

            self._logger.info("feed rate overriden by %.0f%%", feedRate)
            return

        if command == "plungeRate":
            plungeRate = float(data.get("plunge_rate"))
            if plungeRate not in (0, 100):
                self.plungeRate = plungeRate * .01
            else:
                self.plungeRate = float(0)

            self._logger.info("plunge rate overriden by %.0f%%", plungeRate)
            return

        if command == "powerRate":
            powerRate = float(data.get("power_rate"))
            if powerRate not in (0, 100):
                self.powerRate = powerRate * .01
            else:
                self.powerRate = float(0)

            # as the feed rate: the job's own power, which the sending hook overrides exactly once
            if self._printer.is_printing() and self.grblJobPower > 0:
                self._printer.commands(f"S{self.grblJobPower}", force=True)

            self._logger.info("power rate overriden by %.0f%%", powerRate)
            return

        if command == "getNotifications":
            return flask.jsonify(
                    notifications=[
                        {"timestamp": notification[0], "message": notification[1]}
                        for notification in self.notifications
                    ]
            )

        if command == "clearNotifications":
            self.notifications = []
            self._plugin_manager.send_plugin_message(self._identifier, dict(type="notification", message=""))
            return 

        # catch-all (TODO: should revisit state management) for validating printer State
        # grblState is N/A until the first status report after connecting: ask rather than ignore the command
        if self.grblState == "N/A" and self._printer.is_ready():
            _bgs.refresh_grbl_state(self)

        if not self._printer.is_ready() or self.grblState not in ("Idle", "Jog", "Check"):
            self._logger.debug("ignoring move related command - printer is not available")
            return

        # a frame lights the weak laser and then moves: a board that refuses the moves would be left burning one spot
        if command in ("frame", "frameJob") and not self.boardKnown:
            # $I goes out at every connect. Its answer was lost, or was an error that says nothing of the version
            if "$I" not in self.lastRequest and time.monotonic() - self.whenConnected > TRACKED_REQUEST_TIMEOUT:
                self._printer.commands("$I")
            return flask.abort(400, "The controller has not said which version of Grbl it runs yet. Try again in a moment")

        if command == "frame":
            length = _bgs.parse_distance(data.get("length"), "Frame length")
            width = _bgs.parse_distance(data.get("width"), "Frame width")
            if isinstance(length, str):
                return flask.abort(400, length)
            if isinstance(width, str):
                return flask.abort(400, width)
            if data.get("origin") not in _bgs.FRAME_ORIGINS:
                return flask.abort(400, "Select a starting position for the frame")

            # check distance against limits
            if abs(length) > abs(yl):
                return flask.abort(400, "Distance exceeds Y axis limit")
            if abs(width) > abs(xl):
                return flask.abort(400, "Distance exceeds X axis limit")
                    
            _bgs.do_framing(self, data)
            self._logger.debug("frame submitted l=[{}] w=[{}] o=[{}]".format(data.get("length"), data.get("width"), data.get("origin")))
            return

        if command == "frameJob":
            bounds = _bgs.job_bounds(self)
            if bounds is None:
                return flask.abort(400, "Select a job that uses absolute positioning (G90) throughout")

            if abs(bounds[3] - bounds[1]) > abs(yl):
                return flask.abort(400, "Distance exceeds Y axis limit")
            if abs(bounds[2] - bounds[0]) > abs(xl):
                return flask.abort(400, "Distance exceeds X axis limit")

            _bgs.do_job_framing(self, bounds)
            self._logger.debug(f"job frame submitted bounds=[{bounds}]")
            return

        if command == "move":
            sessionId = data.get("sessionId")

            extra_axes = ""
            if self.hasA:
                extra_axes = extra_axes + "A0 "
            if self.hasB:
                extra_axes = extra_axes + "B0"

            # do move stuff
            direction = data.get("direction")
            axis = data.get("axis")
            distance = data.get("distance")
            if direction not in ("home", "probe"):
                distance = _bgs.parse_distance(distance, "Jog distance")
                if isinstance(distance, str):
                    return flask.abort(400, distance)
            else:
                distance = 0.0

            self._logger.debug(f"move direction=[{direction}] distance=[{distance}] axis=[{axis}] xlimit=[{xl}] ylimit=[{yl}] zlimit=[{zl}]")

            if direction == "home":
                if axis == "X":
                    self._printer.commands(f"G0 G90 X{0 if not self.originOffsets else self.originXOffset}")
                elif axis == "Y":
                    self._printer.commands(f"G0 G90 Y{0 if not self.originOffsets else self.originYOffset}")
                elif axis == "Z":
                    if not self.hasZ:
                        return self.no_z_axis()
                    self._printer.commands(f"G0 G90 Z{0 if not self.originOffsets else self.originZOffset}")
                elif axis == "XY":
                    self._printer.commands(f"G0 G90 X{0 if not self.originOffsets else self.originXOffset} Y{0 if not self.originOffsets else self.originYOffset}")
                elif axis == "A":
                    self._printer.commands("G0 G90 A0")
                elif axis == "B":
                    self._printer.commands("G0 G90 B0")
                else:
                    z_word = f" Z{0 if not self.originOffsets else self.originZOffset}" if self.hasZ else ""
                    self._printer.commands(f"G0 G90 X{0 if not self.originOffsets else self.originXOffset} Y{0 if not self.originOffsets else self.originYOffset}{z_word} {extra_axes}")

                program = int(float(self.grblCoordinateSystem.replace("G", "")))
                program = -53 + program

                # add a notification if we just homed
                _bgs.add_notifications(self, [f"Moved to coordinate system {program} home for {axis}"])
                return

            if direction == "probe":
                method = self._settings.get(["zprobeMethod"])
                if method != "NONE":
                    if axis in ("XY", "X", "Y"):
                        _bgs.do_xy_probe(self, axis, sessionId)
                    elif axis == "Z":
                        if method == "SIMPLE":
                            _bgs.do_simple_zprobe(self, sessionId)
                        else:
                            _bgs.do_multipoint_zprobe(self, sessionId)
                    elif axis == "ALL":
                        _bgs.do_xyz_probe(self, sessionId)
                return

            # check distance against limits
            if ("west" in direction or "east" in direction) and abs(distance) > abs(xl):
                return flask.jsonify({'res' : "Distance exceeds X axis limit"})
            if ("north" in direction or "south" in direction) and abs(distance) > abs(yl):
                return flask.jsonify({'res' : "Distance exceeds Y axis limit"})
            if ("up" in direction or "down" in direction) and abs(distance) > abs(zl):
                return flask.jsonify({'res' : "Distance exceeds Z axis limit"})

            if direction == "northwest":
                self._printer.commands("{}G91 G21 X{:f} Y{:f} F{}".format("$J=" if _bgs.is_grbl_one_dot_one(self) else "G1 ", distance * -1 * self.invertX, distance * self.invertY, xf if xf < yf else yf))

            if direction == "north":
                self._printer.commands("{}G91 G21 Y{:f} F{}".format("$J=" if _bgs.is_grbl_one_dot_one(self) else "G1 ", distance * self.invertY, yf))

            if direction == "northeast":
                self._printer.commands("{}G91 G21 X{:f} Y{:f} F{}".format("$J=" if _bgs.is_grbl_one_dot_one(self) else "G1 ", distance * self.invertX, distance * self.invertY, xf if xf < yf else yf))

            if direction == "west":
                self._printer.commands("{}G91 G21 X{:f} F{}".format("$J=" if _bgs.is_grbl_one_dot_one(self) else "G1 ", distance * -1 * self.invertX, xf))

            if direction == "east":
                self._printer.commands("{}G91 G21 X{:f} F{}".format("$J=" if _bgs.is_grbl_one_dot_one(self) else "G1 ", distance * self.invertX, xf))

            if direction == "southwest":
                self._printer.commands("{}G91 G21 X{:f} Y{:f} F{}".format("$J=" if _bgs.is_grbl_one_dot_one(self) else "G1 ", distance * -1 * self.invertX, distance * -1 * self.invertY, xf if xf < yf else yf))

            if direction == "south":
                self._printer.commands("{}G91 G21 Y{:f} F{}".format("$J=" if _bgs.is_grbl_one_dot_one(self) else "G1 ", distance * -1 * self.invertY, yf))

            if direction == "southeast":
                self._printer.commands("{}G91 G21 X{:f} Y{:f} F{}".format("$J=" if _bgs.is_grbl_one_dot_one(self) else "G1 ", distance * self.invertX, distance * -1 * self.invertY, xf if xf < yf else yf))

            if direction in ("up", "down") and not self.hasZ:
                return self.no_z_axis()

            if direction == "up":
                self._printer.commands("{}G91 G21 Z{:f} F{}".format("$J=" if _bgs.is_grbl_one_dot_one(self) else "G1 ", distance * self.invertZ, zf))

            if direction == "down":
                self._printer.commands("{}G91 G21 Z{:f} F{}".format("$J=" if _bgs.is_grbl_one_dot_one(self) else "G1 ", distance * -1 * self.invertZ, zf))
            
            if direction == "a-right":
                self._printer.commands("{}G91 G21 A{:f} F{}".format("$J=" if _bgs.is_grbl_one_dot_one(self) else "G1 ", distance, zf))
            
            if direction == "a-left":
                self._printer.commands("{}G91 G21 A{:f} F{}".format("$J=" if _bgs.is_grbl_one_dot_one(self) else "G1 ", distance * -1, zf))
            
            if direction == "b-right":
                self._printer.commands("{}G91 G21 B{:f} F{}".format("$J=" if _bgs.is_grbl_one_dot_one(self) else "G1 ", distance, zf))
            
            if direction == "b-left":
                self._printer.commands("{}G91 G21 B{:f} F{}".format("$J=" if _bgs.is_grbl_one_dot_one(self) else "G1 ", distance * -1, zf))

            return

        if command == "origin":
            axis = data.get("origin_axis")

            extra_axes = ""
            if self.hasA:
                extra_axes = extra_axes + "A0 "
            if self.hasB:
                extra_axes = extra_axes + "B0"

            program = int(float(self.grblCoordinateSystem.replace("G", "")))
            program = -53 + program

            if axis == "X":
                self._printer.commands(f"G10 P{program} L20 X{self.originXOffset}")
            elif axis == "Y":
                self._printer.commands(f"G10 P{program} L20 Y{self.originYOffset}")
            elif axis == "Z":
                if not self.hasZ:
                    return self.no_z_axis()
                self._printer.commands(f"G10 P{program} L20 Z{self.originZOffset}")
            elif axis == "XY":
                self._printer.commands(f"G10 P{program} L20 X{self.originXOffset} Y{self.originYOffset}")
            elif axis == "A" and self.hasA:
                self._printer.commands(f"G10 P{program} L20 A0")
            elif axis == "B" and self.hasB:
                self._printer.commands(f"G10 P{program} L20 B0")
            else:
                z_word = f" Z{self.originZOffset}" if self.hasZ else ""
                self._printer.commands(f"G10 P{program} L20 X{self.originXOffset} Y{self.originYOffset}{z_word} {extra_axes}")

            self._printer.commands("$#")
            _bgs.add_notifications(self, [f"Coordinate system {program} home for {axis} set"])
            return

        if command == "toggleWeak":
            return flask.jsonify({'res' : self.helper_toggle_weak()})

    # Helpers for other plugins (__plugin_helpers__). They hold the code the API commands above run, so both paths
    # send the same G-code. Helpers never touch flask.

    def helper_sleep(self):
        self._printer.commands("$SLP")

    def helper_unlock(self):
        if self.doSmoothie:
            self._printer.commands("M999")
        else:
            self._printer.commands("$X")
            if _bgs.is_grbl_fluidnc(self) and self.fluidAutoReport:
                threading.Thread(target=_bgs.send_command_now, kwargs={"printer": self._printer, "logger": self._logger, "cmd": "?", "waitTime": 2}).start()

    def helper_reset(self):
        _bgs.send_command_now(self._printer, self._logger, "M999")
        if _bgs.is_grbl_fluidnc(self) and self.fluidAutoReport:
            threading.Thread(target=_bgs.send_command_now, kwargs={"printer": self._printer, "logger": self._logger, "cmd": "$CD", "waitTime": 2}).start()

    def helper_home(self):
        """Send $H. Returns False, and sends nothing, unless the printer is ready and Grbl is Idle or Alarm."""
        if self._printer.is_ready() and self.grblState in ("Idle", "Alarm"):
            self._printer.commands("$H")
            if _bgs.is_grbl_fluidnc(self) and self.fluidAutoReport:
                threading.Thread(target=_bgs.send_command_now, kwargs={"printer": self._printer, "logger": self._logger, "cmd": "?", "waitTime": 3}).start()
            return True
        return False

    def helper_toggle_weak(self):
        return _bgs.toggle_weak(self)

    def helper_backup_settings(self):
        """Save the Grbl settings to the backup and return the backup string."""
        backup = _bgs.save_grbl_settings(self)
        self._settings.set(["grblSettingsBackup"], backup)
        # trigger_event: other open browsers re-read the settings; the caller gets the backup to show it at once
        self._settings.save(trigger_event=True)
        return backup

    def helper_restore_settings(self):
        """Send the backed-up settings to Grbl. Returns the backup string, or None when there is no backup."""
        settings = self._settings.get(["grblSettingsBackup"])

        if settings is None or len(settings) == 0:
            return None

        for setting in settings.split("||"):
            if len(setting) > 0:
                pair = setting.split("|")
                self._printer.commands(f"${pair[0]}={pair[1]}")

        time.sleep(1)
        return settings

    def helper_state(self):
        printer = self._printer
        return {
            "state": self.grblState,
            "operational": printer.is_operational() if printer else None,
            "printing": printer.is_printing() if printer else None,
        }

    def helper_state_values(self):
        """The state words helper_state()["state"] can hold. A new list each call, so a caller cannot change the constant."""
        return list(STATE_VALUES)

    def no_z_axis(self):
        # the controller has no Z axis: it would answer error:20 to any Z word
        self._logger.debug("ignoring Z command - the controller reports no Z axis")
        _bgs.add_notifications(self, ["This machine has no Z axis"])

    def on_wizard_finish(self, handled):
        self._logger.debug(f"__init__: on_wizard_finish handled=[{handled}]")
        if handled:
            self._settings.set(["wizard_version"], self.wizardVersion)
            self._settings.save()

    def is_wizard_required(self):
        requiredVersion = self.wizardVersion
        currentVersion = self._settings.get(["wizard_version"])
        self._logger.debug(f"__init__: is_wizard_required=[{currentVersion is None or currentVersion != requiredVersion}]")
        return currentVersion is None or currentVersion != requiredVersion

    def get_wizard_version(self):
        self._logger.debug("__init__: get_wizard_version")
        return self.wizardVersion

    def get_wizard_details(self):
        self._logger.debug("__init__: get_wizard_details")
        return None


    # #~~ Softwareupdate hook
    def get_update_information(self):
        self._logger.debug("__init__: get_update_information")

        # Define the configuration for your plugin to use with the Software Update
        # Plugin here. See https://github.com/foosel/OctoPrint/wiki/Plugin:-Software-Update
        # for details.

        useDevChannel = self._settings.get_boolean(["useDevChannel"])

        # dev channel check
        if useDevChannel:
            return dict(bettergrblsupport=dict(
                displayName='Better Grbl Support (Development Branch)',
                type='github_commit',
                user='synman',
                repo='OctoPrint-Bettergrblsupport',
                branch="devel",
                current="fd0b1bac7a23ba4b01f58353c7a19c6bc4ea219e",
                method="pip",
                pip='https://github.com/synman/Octoprint-Bettergrblsupport/archive/refs/heads/devel.zip',
                restart='octoprint'))
        else:
            return dict(bettergrblsupport=dict(
                displayName='Better Grbl Support',
                displayVersion=self._plugin_version,
                type='github_release',
                user='synman',
                repo='OctoPrint-Bettergrblsupport',
                current=self._plugin_version,
                stable_branch={
                        "name": "Stable",
                        "branch": "master",
                        "commitish": ["master"],
                    },
                prerelease_branches=[
                        {
                            "name": "Release Candidate",
                            "branch": "rc",
                            "commitish": ["rc", "master"],
                        }
                    ],
                pip='https://github.com/synman/OctoPrint-Bettergrblsupport/archive/{target_version}.zip'))


# If you want your plugin to be registered within OctoPrint under a different name than what you defined in setup.py
# ("OctoPrint-PluginSkeleton"), you may define that here. Same goes for the other metadata derived from setup.py that
# can be overwritten via __plugin_xyz__ control properties. See the documentation for that.

# every word helper_state()["state"] can hold once cut at ":"
STATE_VALUES = ("Idle", "Run", "Hold", "Jog", "Alarm", "Door", "Check", "Home", "Sleep", "Reset", "N/A")

__plugin_name__ = 'Better Grbl Support'
__plugin_pythoncompat__ = ">=3.7,<4"

def __plugin_load__():
    global __plugin_implementation__
    __plugin_implementation__ = BetterGrblSupportPlugin()

    global __plugin_helpers__
    __plugin_helpers__ = {
        "sleep": __plugin_implementation__.helper_sleep,
        "unlock": __plugin_implementation__.helper_unlock,
        "reset": __plugin_implementation__.helper_reset,
        "home": __plugin_implementation__.helper_home,
        "toggle_weak": __plugin_implementation__.helper_toggle_weak,
        "backup_settings": __plugin_implementation__.helper_backup_settings,
        "restore_settings": __plugin_implementation__.helper_restore_settings,
        "state": __plugin_implementation__.helper_state,
        "state_values": __plugin_implementation__.helper_state_values,
    }

    global __plugin_hooks__
    __plugin_hooks__ = \
        {'octoprint.plugin.softwareupdate.check_config': __plugin_implementation__.get_update_information,
         'octoprint.comm.protocol.gcode.sending': __plugin_implementation__.hook_gcode_sending,
         'octoprint.comm.protocol.gcode.received': __plugin_implementation__.hook_gcode_received,
         "octoprint.filemanager.extension_tree": __plugin_implementation__.get_extension_tree}
