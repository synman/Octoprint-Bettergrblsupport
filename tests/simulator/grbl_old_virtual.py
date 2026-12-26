#!/usr/bin/env python3
"""Virtual Grbl from before 1.1: 0.9j (grbl/grbl ``9180094``, master) and 0.8c (grbl/grbl ``86e7c97``, v0_8).

What the plugin meets when an older board takes the place of a 1.1 one, on top of ``GrblVirtual``: the banner, the ``$``
lines these versions do not know (``$J=`` in both, ``$I`` in 0.8c too), errors and alarms as text, the realtime bytes
they pick off the stream (every other byte above 0x7F is an ordinary character of the next line), and the forms of the
status, ``$G``, ``$#`` and ``$$`` reports.  ``Source:`` lines name file, function and line at the commits above.

Not modelled, the 1.1h behaviour of ``GrblVirtual`` stays: the planner and its timing, the order and grouping of
G-code checks (0.8c applies the words of a line that fails later), ``;`` comments and the 70-character line in 0.8c,
writing ``$<n>=<value>`` on 0.8c (its numbers mean other settings).
"""
from grbl_virtual import (BIT_HARD_LIMIT, BIT_HOMING_ENABLE, BIT_INVERT_ST_ENABLE, BIT_REPORT_INCHES, EXEC_SAFETY_DOOR,
                          GrblVirtual, STATE_ALARM, STATE_IDLE, STATUS_BAD_NUMBER_FORMAT, STATUS_IDLE_ERROR,
                          STATUS_INVALID_STATEMENT, STATUS_OK, _print_float)

BANNERS = {"0.9": "0.9j", "0.8": "0.8c"}
BUILD_0_9 = "20160726"          # grbl.h:26

# report.c:report_status_message @ 9180094 (lines 40-91); any other number is "Invalid gcode ID:<n>"
_ERRORS_0_9 = {
    1: "Expected command letter", 2: "Bad number format", 3: "Invalid statement", 4: "Value < 0", 5: "Setting disabled",
    6: "Value < 3 usec", 7: "EEPROM read fail. Using defaults", 8: "Not idle", 9: "Alarm lock", 10: "Homing not enabled",
    11: "Line overflow", 20: "Unsupported command", 21: "Modal group violation", 22: "Undefined feed rate"}
# report.c:report_status_message @ 86e7c97 (lines 53-89), under the 1.1 number of the same fault
_ERRORS_0_8 = {
    1: "Expected command letter", 2: "Bad number format", 3: "Unsupported statement", 4: "Value < 0.0", 5: "Setting disabled",
    6: "Value < 3 usec", 7: "EEPROM read fail. Using defaults", 8: "Busy or queued", 9: "Alarm lock", 11: "Line overflow",
    20: "Unsupported statement", 21: "Modal group violation", 34: "Invalid radius"}
_ALARMS = {1: "Hard limit", 2: "Soft limit", 3: "Abort during cycle", 4: "Probe fail", 5: "Probe fail", 6: "Homing fail"}


class GrblOldVirtual(GrblVirtual):
    """A pre-1.1 controller; ``version`` is ``"0.9"`` or ``"0.8"``."""

    def __init__(self, version="0.9", **kwargs):
        self.old = version
        self.banner = BANNERS[version]
        super().__init__(**kwargs)
        self.settings.status_report_mask = 3        # machine and work position

    # ------------------------------------------------------------------ serial.c
    def feed(self, data):
        """Only ``? ~ !`` and ctrl-x are realtime, and ``@`` (safety door) in 0.9j.  A 1.1 byte such as the jog cancel
        0x85 goes into the line buffer, so it spoils the line behind it.

        Source: serial.c:ISR(SERIAL_RX) @ 9180094 (lines 159-191), @ 86e7c97 (lines 150-180)."""
        realtime = b"\x18?!~@" if self.old == "0.9" else b"\x18?!~"
        for c in bytes(data):
            if c in realtime:
                if c == 0x40:
                    self.rt_state |= EXEC_SAFETY_DOOR
                else:
                    self._isr_realtime(c)
            else:
                self._rx_put(bytes((c, )))
            self._pump()

    # ------------------------------------------------------------------ system.c / protocol.c
    def _system_execute_line(self, line):
        """``$J=`` has no case of its own (commented out in both), so it is taken for a setting ``$<n>=<value>`` and
        fails at the number, before anything is parsed as G-code.  0.9j refuses it earlier when not Idle or Alarm.

        Source: system.c:system_execute_line @ 9180094 (lines 105-250: 147, 163-165, 233-234);
        protocol.c:protocol_execute_line @ 86e7c97 (lines 190-296: 243, 269-270), which has no ``$I`` and ``$R`` either."""
        letter = line[1:2]
        if self.old == "0.9" and letter in ("J", "S"):
            return STATUS_BAD_NUMBER_FORMAT if self.sys.state in (STATE_IDLE, STATE_ALARM) else STATUS_IDLE_ERROR
        if self.old == "0.9" and line[1:4] in ("30=", "31=", "32="):
            return STATUS_INVALID_STATEMENT
        if self.old == "0.8" and letter in ("J", "S", "I", "R"):
            return STATUS_BAD_NUMBER_FORMAT
        return (yield from super()._system_execute_line(line))

    def _gc_init(self):
        """0.8c starts with its default feed rate ($4), so a first ``G1`` without ``F`` runs.

        Source: gcode.c:gc_init @ 86e7c97 (lines 59-71)."""
        super()._gc_init()
        if self.old == "0.8":
            self.gc.feed_rate = 250.0

    # ------------------------------------------------------------------ report.c
    def report_status_message(self, code):
        texts = _ERRORS_0_9 if self.old == "0.9" else _ERRORS_0_8
        other = "Invalid gcode ID:%d" % code if self.old == "0.9" else "Invalid statement"
        self._w("ok\r\n" if code == STATUS_OK else "error: %s\r\n" % texts.get(code, other))

    def report_alarm_message(self, code):
        """Source: report.c:report_alarm_message @ 9180094 (lines 94-115), @ 86e7c97 (lines 92-103)."""
        self._w("ALARM: %s%s\r\n" % (_ALARMS[code], "" if self.old == "0.9" else ". MPos?"))

    def report_feedback_message(self, code):
        """The 1.1 text without ``MSG:``.  Source: report.c:report_feedback_message @ 9180094 (lines 123-145)."""
        mark = len(self._out)
        super().report_feedback_message(code)
        self._out[mark:] = self._out[mark:].replace(b"[MSG:", b"[")

    def report_init_message(self):
        """Source: report.c:report_init_message @ 9180094 (lines 149-152), @ 86e7c97 (lines 131-134)."""
        self._w("\r\nGrbl %s ['$' for help]\r\n" % self.banner)

    def report_build_info(self, line):
        """0.9j only.  Source: report.c:report_build_info @ 9180094 (lines 399-404)."""
        self._w("[%s.%s:%s]\r\n" % (self.banner, BUILD_0_9, line))

    def _rate(self, n):
        """printFloat puts the point even with no decimals; 0.8c has one ``$12`` for all, 3 by default.

        Source: print.c:printFloat @ 9180094 (lines 132-168); report.c:report_gcode_modes @ 86e7c97 (lines 276-278)."""
        return _print_float(n, 0) + "." if self.old == "0.9" else _print_float(n, 3)

    def report_gcode_modes(self):
        """No ``GC:``, ``M0`` for a running program, and no ``S`` in 0.8c.

        Source: report.c:report_gcode_modes @ 9180094 (lines 322-387), @ 86e7c97 (lines 225-281)."""
        mark = len(self._out)
        super().report_gcode_modes()
        words = self._out[mark:].decode("latin-1").strip()[4:-1].split(" ")
        if not any(w in ("M0", "M2", "M30") for w in words):
            words.insert(6, "M0")
        words = words[:-1] + (["S" + words[-1][1:] + "."] if self.old == "0.9" else [])
        self._out[mark:] = ("[%s]\r\n" % " ".join(words)).encode("latin-1")

    def report_ngc_parameters(self):
        """0.8c stops at G92.  Source: report.c:report_gcode_parameters @ 86e7c97 (lines 186-221)."""
        mark = len(self._out)
        super().report_ngc_parameters()
        if self.old == "0.8":
            self._out[mark:] = self._out[mark:self._out.index(b"[TLO:", mark)]

    def report_grbl_settings(self):
        """0.9j: the 1.1 numbers without $30 to $32 (its texts in brackets are left out, as its GUI build does).
        0.8c: its own numbering, so $110 to $132 do not exist.

        Source: report.c:report_grbl_settings @ 9180094 (lines 177-261), @ 86e7c97 (lines 155-182)."""
        if self.old == "0.9":
            mark = len(self._out)
            super().report_grbl_settings()
            rows = bytes(self._out[mark:]).split(b"\r\n")
            self._out[mark:] = b"\r\n".join(r for r in rows if r[:4] not in (b"$30=", b"$31=", b"$32="))
            return
        st = self.settings
        flag = lambda bit: 1 if st.flags & bit else 0
        fixed = lambda v: _print_float(v, 3)
        rows = [fixed(v) for v in st.steps_per_mm] + [
            st.pulse_microseconds, "250.000", fixed(st.max_rate[0]), 192, st.stepper_idle_lock_time,
            fixed(st.acceleration[0] / 3600), "0.050", "0.100", 25, 3, flag(BIT_REPORT_INCHES), 1, flag(BIT_INVERT_ST_ENABLE),
            flag(BIT_HARD_LIMIT), flag(BIT_HOMING_ENABLE), st.homing_dir_mask, fixed(st.homing_feed_rate), "250.000", 100,
            fixed(st.homing_pulloff)]
        for n, value in enumerate(rows):
            self._w("$%d=%s\r\n" % (n, value))

    def _state_text(self):
        """Source: report.c:report_realtime_status @ 9180094 (lines 433-442): one word, no ``Hold:0`` or ``Door:1``."""
        return super()._state_text().split(":")[0]

    def report_realtime_status(self):
        """Commas, machine and work position, nothing else (status_report_mask default; 0.8c has no choice).

        Source: report.c:report_realtime_status @ 9180094 (lines 421-510), @ 86e7c97 (lines 296-341)."""
        pos = [self._mpos_axis(self.sys_position, i) for i in range(self.n_axis)]
        work = [p - self.gc.coord_system[i] - self.gc.coord_offset[i] for i, p in enumerate(pos)]
        work[2] -= self.gc.tool_length_offset
        self._w("<%s,MPos:%s,WPos:%s>\r\n" % (self._state_text(), self._axis_values(pos), self._axis_values(work)))
