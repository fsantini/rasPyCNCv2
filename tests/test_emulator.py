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
    out = h.cmd("G38.2 Z-10 F100")  # already touching: refused
    assert out[0] == "ALARM:4" and emu.snapshot()['mpos'][2] == pytest.approx(-3)
    while h.line(): pass
    h.cmd("$X")
    h.cmd("G0 Z0")
    emu.probe_surface = lambda x, y: -30.0
    out = h.cmd("G38.2 Z-10 F1000")
    assert out[:2] == ["[PRB:0.000,0.000,-10.000:0]", "ALARM:5"]


def test_probe_away_with_backlash(host11):
    h, emu = host11
    emu.probe_surface = lambda x, y: -3.0
    emu.z_backlash = 0.25
    assert h.cmd("G38.4 Z1 F100")[0] == "ALARM:4"  # not touching
    while h.line(): pass
    h.cmd("$X")
    assert h.cmd("G38.2 Z-10 F100")[0] == "[PRB:0.000,0.000,-3.000:1]"
    assert h.cmd("G38.4 Z1 F100")[0] == "[PRB:0.000,0.000,-2.750:1]"  # the tool moves when the slack is taken up
    h.cmd("G0 Z-2.5")
    h.cmd("G4 P0")
    assert emu.snapshot()['tool'][2] == pytest.approx(-2.75) and emu.snapshot()['mpos'][2] == pytest.approx(-2.5)
    assert h.cmd("G38.2 Z-10 F100")[0] == "[PRB:0.000,0.000,-3.000:1]"
    emu.probe_surface = lambda x, y: 30.0
    assert h.cmd("G38.4 Z1 F1000")[:2] == ["[PRB:0.000,0.000,1.000:0]", "ALARM:5"]


def test_tool_length_offset(host11):
    h, emu = host11
    h.cmd("G0 Z5")
    assert h.cmd("G43.1 Z1") == ["ok"]
    h.cmd("G4 P0")
    assert emu.snapshot()['mpos'][2] == pytest.approx(5) and emu.snapshot()['wpos'][2] == pytest.approx(4)
    assert h.cmd("G43.1 Z1 G0 X1") == ["error:24"]
    assert h.cmd("G49") == ["ok"]
    assert emu.snapshot()['wpos'][2] == pytest.approx(5)


def test_homing():
    emu = GrblEmulator(version='1.1', homing=True, time_scale=20)
    emu.start()
    h = Host(emu)
    h.t.reset_input_buffer()
    assert h.cmd("G0 X1") == ["error:9"]
    assert h.cmd("$H") == ["ok"]
    assert emu.snapshot()['state'] == 'Idle'
    assert emu.snapshot()['mpos'] == pytest.approx((-1, -1, -1))  # $27 away from the switches, as in Grbl
    emu.stop()


def homing_emulator():
    """No thread: the time advances only with tick()"""
    emu = GrblEmulator(version='1.1', homing=True)
    sent = []
    emu.line_listeners.append(lambda d, l: sent.append(l) if d == 'tx' else None)
    return emu, sent


def test_homing_cycle_speed_and_order():
    emu, sent = homing_emulator()
    start = emu.snapshot()
    assert start['mpos'] == (0, 0, 0)  # Grbl doesn't know the position
    assert start['tool'] == (-120, -80, -5)
    emu.receive(b"$H\n")
    assert emu.snapshot()['state'] == 'Home'
    emu.tick(0.3)  # Z first, at $25 = 500 mm/min
    assert emu.snapshot()['tool'] == pytest.approx((-120, -80, -2.5))
    emu.tick(0.3 + 0.25 + 0.12 + 0.25)  # Z switch, pause ($26), pull-off, pause
    assert emu.snapshot()['tool'] == pytest.approx((-120, -80, -1))
    emu.tick(1.2)  # slow approach at $24 = 25 mm/min
    assert emu.snapshot()['tool'] == pytest.approx((-120, -80, -0.5))
    emu.tick(1.2 + 0.25 + 0.12 + 0.25)
    emu.tick(9.6)  # X and Y together; Y reaches its switch first
    assert emu.snapshot()['tool'] == pytest.approx((-40, 0, -1))
    # total: 0.6 s (Z) + 14.4 s (X) of search, and for both: 2 pull-offs, the slow approach and 4 pauses
    total = 0.6 + 14.4 + 2 * (2 * 0.12 + 2.4 + 4 * 0.25)
    elapsed = 0.3 + 0.92 + 1.2 + 1.82 + 9.6
    emu.tick(total - elapsed - 0.01)
    assert emu.snapshot()['state'] == 'Home' and "ok" not in sent
    emu.tick(0.02)
    snap = emu.snapshot()
    assert snap['state'] == 'Idle' and sent[-1] == "ok"
    assert snap['mpos'] == snap['tool'] == pytest.approx((-1, -1, -1))


def test_homing_direction_setting():
    emu, _ = homing_emulator()
    emu.receive(b"$23=1\n$H\n")  # X switch at the negative end of the travel ($130 = 290)
    emu.tick(100)
    assert emu.snapshot()['mpos'] == pytest.approx((-289, -1, -1))


def test_power_cycle_keeps_the_tool_in_place():
    emu, _ = homing_emulator()
    emu.receive(b"$H\n")
    emu.tick(100)
    emu.receive(b"G91 G0 X-30 Y-20\n")
    emu.tick(10)
    emu.power_cycle()
    snap = emu.snapshot()
    assert snap['mpos'] == (0, 0, 0) and snap['tool'] == pytest.approx((-31, -21, -1))
    emu.receive(b"$H\n")
    emu.tick(100)
    assert emu.snapshot()['mpos'] == pytest.approx((-1, -1, -1))


def test_reset_during_homing():
    emu, sent = homing_emulator()
    emu.receive(b"$H\n")
    emu.tick(5)
    emu.receive(b"\x18")
    assert "ALARM:6" in sent and emu.snapshot()['state'] == 'Alarm'
    tool = emu.snapshot()['tool']
    emu.tick(5)
    assert emu.snapshot()['tool'] == tool


def test_wcs_and_parameters(host11):
    h, emu = host11
    h.cmd("G0 X10 Y10 Z-5")
    h.cmd("G10 P0 L20 X0 Y0 Z0")
    out = h.cmd("$#")
    assert out[0] == "[G54:10.000,10.000,-5.000]"
    assert h.cmd("$G")[0].startswith("[GC:G0 G54 G17 G21 G90 G94")
    h.send("?")
    assert h.line() == "<Idle|MPos:10.000,10.000,-5.000|FS:0,0|WCO:10.000,10.000,-5.000>"


def test_emergency_stop():
    emu, sent = homing_emulator()
    emu.receive(b"$H\n")
    emu.tick(100)
    emu.receive(b"M3 S1000\nG91 G1 X-50 F600\n")
    emu.tick(1)
    emu.emergency_stop(True)
    tool = emu.snapshot()['tool']
    assert tool == pytest.approx((-11, -1, -1))
    assert "ALARM:3" in sent
    sent.clear()
    emu.receive(b"$X\n$H\nG0 X0\n")
    emu.tick(5)
    assert sent == ["error:13", "error:13", "error:9"]  # locked while the button is pressed
    snap = emu.snapshot()
    assert snap['state'] == 'Alarm' and snap['spindle'] == 'M5' and snap['tool'] == tool
    emu.emergency_stop(False)
    assert emu.snapshot()['state'] == 'Alarm'  # releasing the button must not restart anything
    emu.receive(b"$H\n")
    emu.tick(100)
    assert emu.snapshot()['state'] == 'Idle'


def test_emergency_stop_survives_power_cycle_and_stops_homing():
    emu, sent = homing_emulator()
    emu.receive(b"$H\n")
    emu.tick(3)
    emu.emergency_stop(True)
    assert "ALARM:6" in sent
    emu.settings[22] = 0
    emu.power_cycle()
    assert emu.snapshot()['state'] == 'Alarm'


def test_limit_switches():
    emu, sent = homing_emulator()
    emu.receive(b"$H\n")
    emu.tick(100)
    emu.receive(b"G91 G0 X10\nG0 X-20\n")  # disabled by default
    emu.tick(10)
    assert emu.snapshot()['state'] == 'Idle' and emu.snapshot()['tool'] == pytest.approx((-11, -1, -1))
    emu.receive(b"$21=1\n")
    emu.receive(b"G0 X22 Y-2\n")
    emu.tick(10)
    assert "ALARM:1" in sent and emu.snapshot()['state'] == 'Alarm'
    assert emu.snapshot()['tool'] == pytest.approx((0, -2, -1))  # stopped at the switch
    sent.clear()
    emu.receive(b"$X\nG0 X-5\n")  # moving away is possible
    emu.tick(10)
    assert "ALARM:1" not in sent and emu.snapshot()['tool'] == pytest.approx((-5, -2, -1))
    emu.receive(b"$J=G91 X-1000 F5000\n")  # the switch at the other end ($130 = 290)
    emu.tick(100)
    assert "ALARM:1" in sent and emu.snapshot()['tool'] == pytest.approx((-290, -2, -1))
    sent.clear()
    emu.receive(b"$H\n")  # the homing cycle doesn't trigger the alarm
    emu.tick(100)
    assert sent == ["ok"] and emu.snapshot()['mpos'] == pytest.approx((-1, -1, -1))
