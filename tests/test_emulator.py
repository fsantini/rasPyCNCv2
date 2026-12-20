"""Protocol behaviour of the Grbl emulator (talking to it directly, without the writer)"""
import time

import pytest

from emulator.grbl_core import EmulatorTransport, GrblEmulator


class Host:
    def __init__(self, emu):
        self.t = EmulatorTransport(emu, timeout=2)

    def send(self, data):
        self.t.write(data.encode('latin-1') if isinstance(data, str) else data)

    def line(self):
        return self.t.readline().decode().strip()

    def cmd(self, line):
        """sends a line and returns the lines received up to (and including) ok/error"""
        self.send(line + "\n")
        out = []
        while True:
            l = self.line()
            out.append(l)
            if l == 'ok' or l.startswith('error'):
                return out


@pytest.fixture
def host11():
    emu = GrblEmulator(version='1.1', time_scale=20)
    emu.start()
    h = Host(emu)
    h.t.reset_input_buffer()
    yield h, emu
    emu.stop()


def test_welcome_and_reset():
    emu = GrblEmulator(version='1.1')
    h = Host(emu)
    h.send(b"\x18")
    assert h.line() == ""
    assert h.line().startswith("Grbl 1.1h")


def test_status_formats():
    for version, expected in (('1.1', '<Idle|MPos:0.000,0.000,0.000|FS:0,0|WCO:0.000,0.000,0.000>'),
                              ('0.9', '<Idle,MPos:0.000,0.000,0.000,WPos:0.000,0.000,0.000>')):
        emu = GrblEmulator(version=version)
        h = Host(emu)
        h.t.reset_input_buffer()
        h.send("?")
        assert h.line() == expected


def test_errors(host11):
    h, emu = host11
    assert h.cmd("G66") == ["error:20"]
    assert h.cmd("G1 X10") == ["error:22"]  # no feed rate
    assert h.cmd("G0 G1 X1") == ["error:21"]
    assert h.cmd("$Z") == ["error:3"]
    assert h.cmd("G0 X" + "1" * 90) == ["error:11"]
    emu09 = GrblEmulator(version='0.9')
    h09 = Host(emu09)
    h09.t.reset_input_buffer()
    assert h09.cmd("G66") == ["error: Unsupported command"]


def test_motion_takes_time_and_state(host11):
    h, emu = host11
    assert h.cmd("G1 X10 F600") == ["ok"]  # ok as soon as the move is planned
    assert emu.snapshot()['state'] == 'Run'
    assert h.cmd("G4 P0") == ["ok"]  # sync: ok only when the motion is done
    assert emu.snapshot()['state'] == 'Idle'
    assert emu.snapshot()['mpos'] == pytest.approx((10, 0, 0))


def test_jog_cancel_and_gcode_lock(host11):
    h, emu = host11
    assert h.cmd("$J=G91 X50 F1000") == ["ok"]
    h.send(b"\x85")
    # right after a jog cancel Grbl is still decelerating (Jog state): gcode is refused with error 9
    assert h.cmd("G4 P0") == ["error:9"]
    time.sleep(0.05)
    assert h.cmd("G4 P0") == ["ok"]


def test_085_corrupts_lines_in_09():
    emu = GrblEmulator(version='0.9', time_scale=20)
    emu.start()
    h = Host(emu)
    h.t.reset_input_buffer()
    h.send(b"\x85")
    assert h.cmd("G4 P0") == ["error: Expected command letter"]
    emu.stop()


def test_alarm_after_reset_in_motion(host11):
    h, emu = host11
    h.cmd("G1 X100 F100")
    h.send(b"\x18")
    assert h.line() == "ALARM:3"
    assert h.line() == ""
    assert h.line().startswith("Grbl")
    assert "unlock" in h.line()
    assert h.cmd("G0 X1") == ["error:9"]
    assert h.cmd("$X") == ["[MSG:Caution: Unlocked]", "ok"]
    assert h.cmd("G0 X1") == ["ok"]


def test_check_mode(host11):
    h, emu = host11
    assert h.cmd("$C") == ["[MSG:Enabled]", "ok"]
    assert h.cmd("G1 X100 F100") == ["ok"]
    assert emu.snapshot()['planner'] == 0  # no motion in check mode
    assert h.cmd("$C") == ["[MSG:Disabled]", "ok"]
    assert h.line() == ""
    assert h.line().startswith("Grbl")  # disabling check mode resets Grbl


def test_probe(host11):
    h, emu = host11
    emu.probe_surface = lambda x, y: -3.0
    out = h.cmd("G38.2 Z-10 F100")
    assert out == ["[PRB:0.000,0.000,-3.000:1]", "ok"]
    out = h.cmd("G38.2 Z-10 F100")  # already touching: contact immediately
    out = h.cmd("G0 Z0")
    emu.probe_surface = lambda x, y: -30.0
    out = h.cmd("G38.2 Z-10 F1000")
    assert out[:2] == ["[PRB:0.000,0.000,-10.000:0]", "ALARM:5"]


def test_homing():
    emu = GrblEmulator(version='1.1', homing=True, time_scale=20)
    emu.start()
    h = Host(emu)
    h.t.reset_input_buffer()
    assert h.cmd("G0 X1") == ["error:9"]
    assert h.cmd("$H") == ["ok"]
    assert emu.snapshot()['state'] == 'Idle'
    emu.stop()


def test_wcs_and_parameters(host11):
    h, emu = host11
    h.cmd("G0 X10 Y10 Z-5")
    h.cmd("G10 P0 L20 X0 Y0 Z0")
    out = h.cmd("$#")
    assert out[0] == "[G54:10.000,10.000,-5.000]"
    assert h.cmd("$G")[0].startswith("[GC:G0 G54 G17 G21 G90 G94")
    h.send("?")
    assert h.line() == "<Idle|MPos:10.000,10.000,-5.000|FS:0,0|WCO:10.000,10.000,-5.000>"
