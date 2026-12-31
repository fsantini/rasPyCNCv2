"""The grid compensation must keep the tool at the programmed height above an uneven board, along the whole path"""
import math

import pytest

from conftest import make_writer, wait_until
from emulator.grbl_core import GrblEmulator
from gcode.GrblWriter import ZCompensation

# heights of the board every 10 mm (machine coordinates): it bends at each line of the grid
HEIGHTS = [[0.0, 0.3, -0.1, 0.2], [0.2, -0.2, 0.3, 0.0], [-0.3, 0.1, 0.4, -0.2], [0.1, 0.3, -0.2, 0.2]]
TOLERANCE = 0.012


def board(x, y):
    grid = ZCompensation(30, 30, 10)
    for i, (px, py) in enumerate(grid.getProbePoints()):
        grid.setZValue(i, HEIGHTS[int(px // 10)][int(py // 10)] - 5)
    return grid.getZValue(x, y)


class Setup:
    def __init__(self, version):
        self.emulator = GrblEmulator(version=version, time_scale=3000, probe_surface=board)
        self.emulator.start()
        self.writer = make_writer(self.emulator)
        assert self.writer.open()

    def probe(self):
        assert self.writer.probe_grid(30, 30, 10)
        self.writer.compensate_z(True)
        self.writer.update_position()

    def job(self, lines):
        for line in lines:
            self.writer.do_command_nonblock(line)
            errors = []
            assert wait_until(lambda: self._ack(errors), timeout=20, interval=0.0005)
            assert not errors, (line, errors)
        self.writer.wait_motion()

    def _ack(self, errors):
        ack, line = self.writer.ack_received()
        if line and ('error' in line or 'ALARM' in line):
            errors.append(line)
        return ack

    def cut(self, lines, depth, before=("G0 Z2", "G0 X0 Y0", "G1 Z-0.1 F3000")):
        """Runs the lines, which must cut at a constant depth, and checks the depth along the path"""
        self.job(before)
        self.emulator.toolpath.clear()
        self.job(lines)
        path = list(self.emulator.toolpath)
        assert path
        for x0, y0, z0, x1, y1, z1 in (p[:6] for p in path):
            for f in (0.5, 1):
                x, y, z = x0 + f * (x1 - x0), y0 + f * (y1 - y0), z0 + f * (z1 - z0)
                assert z - self.top(x, y) == pytest.approx(depth, abs=TOLERANCE), (x, y)
        return path

    def top(self, x, y):
        return self.emulator.probe_surface(x, y)

    def height(self):
        self.writer.wait_motion()
        x, y, z = self.emulator.snapshot()['tool']
        return z - self.top(x, y)


@pytest.fixture(params=['1.1', '0.9'])
def cnc(qapp, request):
    s = Setup(request.param)
    s.probe()
    yield s
    s.writer.close()
    s.emulator.stop()


@pytest.mark.parametrize("lines", [
    ["G1 X30 F3000", "Y30", "X0", "Y0"],
    ["G1 X30 Y10 F3000", "X3 Y27", "X25 Y4"],  # across the lines of the grid
    ["G1 X30 Y30 F3000"],
])
def test_lines(cnc, lines):
    cnc.cut(lines, -0.1)


@pytest.mark.parametrize("lines", [
    ["G2 X30 Y0 I15 J0 F3000"],
    ["G3 X0 Y0 I15 J15 F3000"],  # full circle
    ["G1 X5 Y15 F3000", "G2 X25 Y15 R10", "X5 Y15 R10"],  # radius
    ["G1 X15 Y5 F3000", "G3 X5 Y15 R-10"],  # more than half a circle
])
def test_arcs(cnc, lines):
    path = cnc.cut(lines, -0.1)
    last = path[-1]
    x, y = (30, 0) if "I15 J0" in lines[0] else (0, 0) if "J15" in lines[0] else (5, 15)
    assert last[3:5] == pytest.approx((x, y), abs=0.001)


def test_helical_arc(cnc):
    """Ramping down along a circle: no vertical plunge at the end"""
    cnc.job(["G0 Z2", "G0 X5 Y15", "G1 Z0 F3000"])
    cnc.emulator.toolpath.clear()
    cnc.job(["G2 X25 Y15 I10 J0 Z-1 F3000"])
    for x0, y0, z0, x1, y1, z1 in (p[:6] for p in cnc.emulator.toolpath):
        done = 1 - math.acos(max(-1, min(1, (x1 - 15) / 10))) / math.pi  # clockwise from (5, 15)
        assert z1 - cnc.top(x1, y1) == pytest.approx(-done, abs=0.03)


def test_inches(cnc):
    cnc.cut(["G20", "G1 X1.1 F100", "Y1", "X0.1 Y0.2", "G21"], -0.1)


def test_relative(cnc):
    cnc.cut(["G91", "G1 X10 F3000", "X15 Y20", "X-20", "G2 X10 Y0 I5 J0", "G90"], -0.1)


def test_tool_change(cnc):
    """The new zero is on the surface below the tool, not on the first point of the grid"""
    cnc.writer.compensate_z(False)
    cnc.job(["G0 Z3", "G0 X12 Y17"])
    cnc.writer.update_position()
    cnc.emulator.probe_surface = lambda x, y: board(x, y) + 1.5  # the new tool is longer
    z = cnc.writer.probe_z_offset()
    cnc.writer.do_command("G0 Z%.4f" % -z, wait=True)
    cnc.writer.compensate_z(True)
    cnc.cut(["G1 X30 Y10 F3000", "X3 Y27"], -0.1)


def test_new_xy_zero(cnc):
    """The board didn't move: the grid must stay where it was"""
    cnc.job(["G0 Z2", "G0 X10 Y10"])
    cnc.writer.update_position()
    cnc.writer.do_command("G10 P0 L20 X0 Y0")
    cnc.writer.update_position()
    cnc.cut(["G1 X20 F3000", "Y15", "X-10 Y-10"], -0.1)


def test_other_coordinate_system(cnc):
    cnc.job(["G0 Z2", "G0 X10 Y10"])
    cnc.writer.update_position()
    z = cnc.writer.get_work_position()[2]
    cnc.job(["G55", "G10 L20 P2 X0 Y0 Z%.3f" % z])
    cnc.writer.update_position()
    cnc.job(["G0 Z2", "G0 X0 Y0"])
    before = cnc.height()
    cnc.job(["G0 X15 Y12"])
    assert cnc.height() == pytest.approx(before, abs=TOLERANCE)
    cnc.job(["G54"])
    cnc.cut(["G1 X30 Y10 F3000"], -0.1)


def test_machine_coordinates(cnc):
    cnc.job(["G0 X10 Y0", "G53 G0 Z-1"])
    assert cnc.emulator.snapshot()['mpos'][2] == pytest.approx(-1)
    cnc.cut(["G1 X30 Y10 F3000"], -0.1)


def test_position_read_from_grbl(cnc):
    """The Z read from Grbl includes the compensation: it must not be added twice"""
    cnc.job(["G0 Z2", "G0 X10 Y0"])
    height = cnc.height()
    for x in (0, 10, 0, 10):
        cnc.writer.update_position()
        cnc.job(["G0 X%d" % x])
        assert cnc.height() == pytest.approx(height, abs=TOLERANCE)
    cnc.writer.update_position()
    cnc.job(["G1 F500", "G0"])  # these don't move
    assert cnc.height() == pytest.approx(height, abs=TOLERANCE)


def test_other_words_are_kept(cnc):
    received = []
    cnc.emulator.line_listeners.append(lambda way, line: way == 'rx' and received.append(line))
    cnc.job(["G1 X10 F500 S800", "M3 S900 X12"])
    assert any("S800" in l for l in received) and any("S900" in l for l in received)


def test_probing_after_a_file_in_inches(cnc):
    cnc.job(["G0 Z3", "G20"])
    cnc.writer.update_position()
    cnc.probe()
    assert cnc.writer.zCompensation.xPoints[-1] == 30
    cnc.job(["G21"])
    cnc.cut(["G1 X30 Y10 F3000"], -0.1)


@pytest.mark.parametrize("lines", [
    ["G1 X30 Y10 F3000", "X3 Y27", "G2 X25 Y15 R15"],
    ["G91", "G1 X10 F3000", "X15 Y20", "G90"],
    ["G20", "G1 X1.1 F100", "Y1", "G21"],
])
def test_with_backlash(cnc, lines):
    cnc.emulator.z_backlash = 0.15
    cnc.writer.do_command("G0 Z2")
    cnc.writer.do_command("G0 X0 Y0 Z3", wait=True)
    cnc.writer.set_backlash(0.15, 0.15)
    cnc.writer.compensate_backlash()
    z = -cnc.writer.probe_z_offset()  # the first point of the grid is here
    cnc.writer.do_command("G0 Z%.4f" % z, wait=True)
    cnc.writer.update_position()
    cnc.cut(lines, -0.1)


def test_pause(cnc):
    cnc.job(["G0 Z2", "G0 X0 Y0", "G1 Z-0.1 F3000", "G1 X12 Y7"])
    writer = cnc.writer
    writer.wait_motion()
    writer.store_pos()
    writer.do_command("G91")
    writer.do_command("G0 X5 Z4", wait=True)  # jogging
    writer.do_command("G90")
    writer.update_position()
    writer.compensate_z(False)  # turned off and on again during the pause
    writer.compensate_z(True)
    writer.resume_pos()
    assert cnc.height() == pytest.approx(-0.1, abs=TOLERANCE)
    cnc.emulator.toolpath.clear()
    cnc.job(["X30 Y20"])
    assert all(p[5] - cnc.top(p[3], p[4]) == pytest.approx(-0.1, abs=TOLERANCE) for p in cnc.emulator.toolpath)


def test_switching_does_not_move(cnc):
    cnc.job(["G0 Z2", "G0 X10 Y0"])
    height = cnc.height()
    for status in (False, True, False, True):
        cnc.writer.compensate_z(status)
        assert cnc.height() == pytest.approx(height, abs=0.001)
    cnc.job(["G0 X20 Y10"])
    assert cnc.height() == pytest.approx(height, abs=TOLERANCE)


def test_end_of_program_is_sent_after_the_move(cnc):
    received = []
    cnc.emulator.line_listeners.append(lambda way, line: way == 'rx' and received.append(line))
    cnc.job(["G1 X10 F3000 M3 S100", "X12 M30"])
    assert received[0].startswith("M3") and received[-2] == "M30"  # then wait_motion


def test_coordinate_system_on_the_line_of_a_move(cnc):
    cnc.job(["G10 L2 P2 X10 Y10 Z%.3f" % cnc.emulator.snapshot()['wco'][2]])
    cnc.writer.update_position()
    cnc.job(["G0 Z2"])
    height = cnc.height()
    cnc.job(["G55 G0 X5 Y5"])
    assert cnc.emulator.snapshot()['mpos'][:2] == pytest.approx((15, 15), abs=0.001)
    assert cnc.height() == pytest.approx(height, abs=TOLERANCE)
