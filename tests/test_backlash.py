"""Compensation of the Z backlash: the tool of a machine with backlash must move like that of a perfect machine"""
import random

import pytest

from conftest import make_writer, wait_until
from emulator.grbl_core import GrblEmulator
from gcode.GCodeRunner import GCodeRunner
from gcode.GrblWriter import ZCompensation, loadBacklash
from gcode.JogHelper import JogHelper1_1

BACKLASH = 0.15


class Machine:
    def __init__(self, version, backlash):
        self.emulator = GrblEmulator(version=version, time_scale=2000, probe_surface=lambda x, y: -20.0)
        self.emulator.z_backlash = backlash
        self.emulator.start()
        self.received = []
        self.emulator.line_listeners.append(lambda way, line: way == 'rx' and self.received.append(line))
        self.writer = make_writer(self.emulator)
        assert self.writer.open()

    def run(self, line, nonblock=False):
        if nonblock:
            self.writer.do_command_nonblock(line)
            errors = []
            assert wait_until(lambda: self._ack(errors), timeout=5, interval=0.0005)
            assert not errors
        else:
            response = self.writer.do_command(line)
            assert 'error' not in response and 'ALARM' not in response, (line, response)

    def _ack(self, errors):
        ack, line = self.writer.ack_received()
        if line and ('error' in line or 'ALARM' in line):
            errors.append(line)
        return ack

    def tool(self):
        self.writer.wait_motion()
        return self.emulator.snapshot()['tool']

    def close(self):
        self.writer.close()
        self.emulator.stop()


@pytest.fixture(params=['1.1', '0.9'])
def machines(qapp, request):
    real, ideal = Machine(request.param, BACKLASH), Machine(request.param, 0.0)
    real.writer.set_backlash(BACKLASH + 0.01, BACKLASH - 0.01)
    real.writer.compensate_backlash()
    yield real, ideal
    real.close()
    ideal.close()


def compare(machines, lines, nonblock=False):
    real, ideal = machines
    for number, line in enumerate(lines):
        for machine in machines:
            machine.run(line, nonblock)
        assert real.tool() == pytest.approx(ideal.tool(), abs=0.002), (number, line, lines[:number + 1])
        assert real.writer.analyzer.getPosition() == pytest.approx(ideal.writer.analyzer.getPosition(), abs=0.002)


START = ["G90", "G21", "G0 Z5", "G1 Z1 F2000"]


@pytest.mark.parametrize("nonblock", [False, True])
@pytest.mark.parametrize("lines", [
    ["G1 Z-1", "X10", "Z2", "X0", "Z-1", "Y3", "Z-2", "Z-1.5"],  # the G1 of a previous line
    ["G2 X10 Y0 I5 J0 F2000", "Z2 X0 Y0 I-5 J0", "X10 Y0 Z1 I5 J0"],  # helical arcs
    ["G91", "G0 Z1", "Z-2", "Z0.5", "X3", "Z0.25", "Z-1", "G90", "G0 Z4"],
    ["G20", "G1 Z0.1 F80", "Z-0.05", "G91", "Z0.1", "G90 Z0", "G21", "G0 Z3", "Z1"],
    ["G20 G1 Z0.2 F80", "G21 G1 Z1"],  # units changed by the line of the movement
    ["G91 G1 Z2", "G90 G1 Z1", "G91 G1 Z1"],
    ["G0 Z3", "G49", "G0 Z1", "G90 G49", "G0 Z3", "G0 Z0"],
    ["G43.1 Z2", "G0 Z3", "G0 Z1", "G0 Z2", "G43.1 Z1", "G0 Z0", "G0 Z2", "G49", "G0 Z0"],
    ["G0 Z3", "G55", "G0 Z1", "G0 Z2", "G54", "G0 Z1"],
    ["G0 Z3", "G92 Z0", "G0 Z-1", "G0 Z1", "G92.1", "G0 Z1", "G0 Z4"],
    ["G0 Z3", "G10 P0 L20 Z10", "G0 Z9", "G0 Z12"],
    ["G0 Z3 (up Z9)", "G0 Z1 ; down Z8", "M3 S100", "G4 P0", "Z2"],
])
def test_tool_follows_the_file(machines, lines, nonblock):
    compare(machines, START + lines, nonblock)


@pytest.mark.parametrize("seed", range(3))
def test_random_moves(machines, seed):
    rnd = random.Random(seed)
    lines, relative = list(START), False
    for _ in range(60):
        kind = rnd.random()
        if kind < 0.1:
            relative = not relative
            lines.append("G91" if relative else "G90")
        elif kind < 0.25:
            lines.append("X%.3f" % rnd.uniform(-2, 2))
        else:
            z = rnd.uniform(-1, 1) if relative else rnd.uniform(-5, 5)
            lines.append("%sX%.3f Z%.4f" % (rnd.choice(["", "G0 ", "G1 "]), rnd.uniform(-2, 2), z))
    compare(machines, lines, nonblock=True)


def test_no_drift_with_different_values(machines):
    """The two measured values differ: the depth must still be the same after many cycles"""
    compare(machines, START + ["G1 Z-1", "G1 Z1"] * 50)


def test_grid_and_backlash(machines):
    for machine in machines:
        grid = ZCompensation(20, 20, 5)
        for i, (x, y) in enumerate(grid.getProbePoints()):
            grid.setZValue(i, 0.3 * ((x // 5 + y // 5) % 2))  # up and down at each cell
        machine.writer.zCompensation = grid
    lines = START + ["G0 X0 Y0"]
    for machine in machines:
        for line in lines:
            machine.run(line)
        machine.writer.compensate_z(True)
    compare(machines, ["G1 Z-1", "X20", "Y20", "X0 Y0", "G0 Z3", "G2 X10 Y0 I5 J0", "G1 Z-1"], nonblock=True)


def test_machine_coordinates(machines):
    """G53 moves the motor to the position: going up, the tool stays behind by the backlash"""
    real, ideal = machines
    for machine in machines:
        for line in START + ["G53 G0 Z8", "G0 Z1", "G0 Z6", "G53 G0 Z2"]:
            machine.run(line)
    assert real.tool() == pytest.approx(ideal.tool(), abs=0.002)
    compare(machines, ["G0 Z5", "G0 Z1"])


def test_g28(machines):
    for machine in machines:
        for line in START:
            machine.run(line)
        machine.run("G28", nonblock=True)
    compare(machines, ["G1 Z-3", "G1 Z2", "G1 Z-1"], nonblock=True)


def test_extra_commands(machines):
    real, _ = machines
    for line in START:
        real.run(line)
    del real.received[:]
    real.run("G1 Z3")
    real.run("G1 Z4")
    assert real.received == ["G21 G91 G0 Z0.1500", "G21 G90 G43.1 Z0.1500", "G1 Z3", "G1 Z4"]
    del real.received[:]
    real.run("Z3.9995")  # rounding, not a reversal
    real.run("Z2")
    assert real.received == ["Z3.9995", "G21 G91 G0 Z-0.1500", "G21 G90 G43.1 Z0.0000", "G1 Z2"]


def test_disabled(machines):
    real, _ = machines
    real.writer.compensate_backlash(False)
    del real.received[:]
    for line in START + ["Z3", "Z1"]:
        real.run(line)
    assert real.received == START + ["Z3", "Z1"]


@pytest.mark.parametrize("before", [["G1 Z3"], ["G1 Z-3"]])
def test_switching_does_not_move(machines, before):
    real, ideal = machines
    compare(machines, START + ["G1 Z-1", "G1 Z1"] + before)
    tool = real.tool()
    real.writer.compensate_backlash(False)
    assert real.tool() == pytest.approx(tool, abs=0.001)
    real.writer.compensate_backlash(True)
    assert real.tool() == pytest.approx(tool, abs=0.001)
    compare(machines, ["G1 Z2.5", "G1 Z-1", "G1 Z4"])


def test_zero_set_after_going_up(machines):
    for machine in machines:
        for line in START + ["G0 Z4", "G10 P0 L20 Z0"]:
            machine.run(line)
        machine.writer.update_position()
    compare(machines, ["G0 Z-2", "G0 Z1", "G0 Z0"])


def test_z_probe_and_measurement(machines):
    real, ideal = machines
    for machine in machines:
        for line in START:
            machine.run(line)
        machine.emulator.probe_surface = lambda x, y: -2.0
        start = machine.writer.probe_z_offset()
        machine.run("G0 Z%.4f" % -start)
        machine.writer.update_position()
    compare(machines, ["G0 Z0", "G0 Z4"])
    result = real.writer.measure_z_backlash(2)  # with the compensation active
    assert result.average == pytest.approx(BACKLASH, abs=0.002)
    assert real.writer.doBacklashCompensation
    real.writer.update_position()
    compare(machines, ["G0 Z1", "G0 Z5", "G0 Z0"])


def test_grid_probe_with_backlash(machines):
    for machine in machines:
        for line in START:
            machine.run(line)
        machine.emulator.probe_surface = lambda x, y: -2.0 + 0.02 * x
        assert machine.writer.probe_grid(10, 10, 5)
        machine.writer.update_position()
        machine.writer.compensate_z(True)
        machine.run("G0 Z2")
    compare(machines, ["G1 Z-0.1 F2000", "X10", "Y10", "X0", "G0 Z2"], nonblock=True)


def test_jogging(qapp):
    from gcode.TaskWorker import TaskWorker
    machine = Machine('1.1', BACKLASH)
    worker = TaskWorker()
    try:
        writer = machine.writer
        writer.set_backlash(BACKLASH, BACKLASH)
        writer.compensate_backlash()
        jog = JogHelper1_1(worker, writer)
        errors = []
        writer.grbl_error.connect(errors.append)
        start = machine.tool()[2]
        expected = start
        for dz in (-1, 2, 1, -1, -0.5, 0.25):
            jog.relative_move((1, 0, dz), 500)
            assert wait_until(lambda: not worker.is_busy())
            expected += dz
            assert machine.tool()[2] == pytest.approx(expected, abs=0.002)
            assert writer.analyzer.z == pytest.approx(expected - start, abs=0.002)
        for dz in (1, -1, 1):  # a joystick moved up and down without stopping
            for _ in range(3):
                jog.continuous_move((0, 0, dz), 500)
                assert wait_until(lambda: not worker.is_busy())
        jog.stop_jog()
        assert wait_until(lambda: not worker.is_busy())
        assert not errors
        tool = machine.tool()[2]
        z = writer.analyzer.z
        writer.do_command("G90")
        writer.do_command("G0 Z%.3f" % (z - 1))
        assert machine.tool()[2] == pytest.approx(tool - 1, abs=0.003)
    finally:
        worker.shutdown()
        machine.close()


def test_check_mode_and_reconnection(machines):
    real, ideal = machines
    compare(machines, START + ["G1 Z3"])
    for machine in machines:
        machine.writer.check_gcode_line("G1 Z1 F100")
        machine.writer.set_check_mode(False)  # Grbl resets, and forgets G43.1
    compare(machines, ["G21", "G90", "G1 Z4 F2000", "G1 Z1", "G1 Z3", "G1 Z0"])
    for machine in machines:
        assert machine.writer.reset()
    compare(machines, ["G21", "G90", "G1 Z-1 F2000", "G1 Z3", "G1 Z0"])


def test_error_in_the_extra_command_stops_the_line(machines):
    real, _ = machines
    for line in START:
        real.run(line)
    real.emulator.inject_error(20)
    real.writer.do_command_nonblock("G1 Z3")
    ack, line = real.writer.ack_received()
    assert ack and line.startswith("error")
    assert real.writer.ack_received() == (True, None)
    assert "G1 Z3" not in real.received
    real.run("G0 Z1")


def test_job(qapp, machines):
    lines = START + ["G1 Z-1", "X5", "G0 Z2", "G1 Z-1", "X0", "G0 Z4"] * 3
    for machine in machines:
        runner = GCodeRunner()
        runner.setGrbl(machine.writer)
        runner.setGcode(lines)
        runner.start()
        assert runner.wait(20000)
    real, ideal = machines
    assert real.tool() == pytest.approx(ideal.tool(), abs=0.002)
    # the lowest and highest points of the cuts
    depth = [round(min(p[5] for p in m.emulator.toolpath), 2) for m in machines]
    assert depth[0] == pytest.approx(depth[1], abs=0.011)


def test_stored_values(machines):
    real, ideal = machines
    assert loadBacklash() == pytest.approx((BACKLASH + 0.01, BACKLASH - 0.01))
    writer = make_writer(ideal.emulator)  # the next start of the program
    assert writer.backlash is not None and not writer.doBacklashCompensation
    ideal.writer.compensate_backlash()
    assert not ideal.writer.doBacklashCompensation  # nothing measured when it was started
