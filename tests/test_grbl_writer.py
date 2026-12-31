"""GrblWriter (and JogHelper) against the emulator, for Grbl 1.1 and 0.9"""
import threading
import time

import pytest

import pycnc_config

from conftest import make_writer, surface, wait_until
from emulator.grbl_core import GrblEmulator
from gcode.JogHelper import JogHelper, JogHelper1_1
from gcode.TaskWorker import TaskWorker


def test_open_and_config(writer, emulator):
    expected = 1 if emulator.version == '1.1' else 0
    assert writer.config['Major'] == expected
    assert writer.config[110] == 5000
    assert not writer.homing_required()


def test_position_tracking(writer):
    writer.do_command("G10 P0 L20 X0 Y0 Z0")
    writer.do_command("G0 X10 Y-5 Z2", wait=True)
    writer.update_position()
    assert writer.analyzer.getPosition() == pytest.approx((10, -5, 2))
    m, w = writer.get_status(True)
    assert m['position'] == pytest.approx((10, -5, 2))
    assert w['position'] == pytest.approx((10, -5, 2))


def test_work_offsets_survive_reconnection(writer, emulator):
    writer.do_command("G0 X10 Y10 Z0")
    writer.do_command("G10 P0 L20 X0 Y0 Z0", wait=True)
    writer.close()
    assert writer.open()
    # the analyzer is synced from Grbl (G54 is stored in Grbl), it doesn't assume work = machine anymore
    assert writer.analyzer.getWorkXYZ() == pytest.approx((0, 0, 0))
    assert writer.analyzer.getMachineXYZ() == pytest.approx((10, 10, 0))


def test_both_positions_without_wco(qapp):
    # Grbl 1.1 without WCO in the report: the work offset is read with $G/$#, without writing $10 to the EEPROM
    emu = GrblEmulator(version='1.1', time_scale=50, report_wco=False)
    emu.start()
    w = make_writer(emu)
    assert w.open()
    w.do_command("G0 X5 Y6 Z7")
    w.do_command("G10 P0 L20 X1 Y1 Z1", wait=True)
    m, wk = w.get_status(True)
    assert m['position'] == pytest.approx((5, 6, 7))
    assert wk['position'] == pytest.approx((1, 1, 1))
    assert emu.settings[10] == 1
    w.close()
    emu.stop()


def test_errors_are_reported(writer):
    errors = []
    writer.grbl_error.connect(errors.append)
    res = writer.do_command("G66")
    assert res.startswith("error")
    assert len(errors) == 1


def test_probe_z_offset(writer, emulator):
    emulator.time_scale = 1000  # probing is slow (PROBING_FEED)
    writer.do_command("G0 X10 Y10 Z0", wait=True)
    z = writer.probe_z_offset()
    assert z == pytest.approx(surface(10, 10))  # starting from machine Z=0
    writer.update_position()
    assert writer.analyzer.getWorkXYZ()[2] == pytest.approx(0)  # Z=0 at the touch point


def test_probe_failure(writer, emulator):
    emulator.time_scale = 1000  # probing is slow (PROBING_FEED)
    errors = []
    writer.probe_error.connect(lambda: errors.append(1))
    writer.do_command("G0 Z30", wait=True)  # the surface is out of reach (PROBING_DISTANCE=20)
    assert writer.probe_z_offset() is None
    assert errors
    assert writer.is_alarm()
    writer.unlock()
    assert writer.do_command("G0 Z31") == "ok"


@pytest.mark.parametrize("backlash", [0.0, 0.12])
def test_z_backlash(writer, emulator, backlash):
    emulator.time_scale = 1000
    emulator.z_backlash = backlash
    writer.do_command("G0 X10 Y10 Z-1", wait=True)
    writer.do_command("G10 P0 L20 Z5", wait=True)  # any work zero
    before = emulator.snapshot()
    result = writer.measure_z_backlash(3)
    assert len(result.up) == len(result.down) == 3
    assert result.up + result.down == pytest.approx([backlash] * 6, abs=0.002)
    assert result.average == pytest.approx(backlash, abs=0.002)
    after = emulator.snapshot()
    assert after['wpos'] == pytest.approx(before['wpos'], abs=0.002)  # same height, same zero
    assert after['mpos'] == pytest.approx(before['mpos'], abs=0.002)
    assert writer.analyzer.getWorkXYZ()[2] == pytest.approx(5, abs=0.002)


def test_z_backlash_uses_the_configuration(writer, emulator, monkeypatch):
    emulator.time_scale = 1000
    monkeypatch.setattr(pycnc_config, "BACKLASH_CYCLES", 2)
    assert len(writer.measure_z_backlash().up) == 2


def test_z_backlash_failures(writer, emulator):
    emulator.time_scale = 1000
    errors = []
    writer.probe_error.connect(lambda: errors.append(1))
    writer.doZCompensation = True
    emulator.z_backlash = 3  # more than BACKLASH_DISTANCE: the probe doesn't open
    assert writer.measure_z_backlash() is None and writer.is_alarm() and len(errors) == 1
    assert writer.doZCompensation
    writer.unlock()
    emulator.z_backlash = 0
    writer.do_command("G0 Z30", wait=True)  # the surface is out of reach
    assert writer.measure_z_backlash() is None and writer.is_alarm() and len(errors) == 2


def test_grid_probe_matches_surface(writer, emulator):
    emulator.time_scale = 1000  # probing is slow (PROBING_FEED)
    writer.do_command("G0 X0 Y0 Z0", wait=True)
    writer.do_command("G10 P0 L20 X0 Y0 Z0")
    assert writer.probe_grid((0, 20), (0, 10), 10)
    zc = writer.zCompensation
    assert zc.isValid()
    # all the heights are relative to the first probe point (where Z=0 was set)
    for x, y in [(0, 0), (10, 0), (20, 10), (15, 5)]:
        assert zc.getZValue(x, y) == pytest.approx(surface(x, y) - surface(0, 0), abs=1e-3)


def test_z_compensated_job(writer, emulator):
    emulator.time_scale = 1000  # probing is slow (PROBING_FEED)
    writer.do_command("G0 X0 Y0 Z0", wait=True)
    writer.do_command("G10 P0 L20 X0 Y0 Z0")
    assert writer.probe_grid((0, 20), (0, 20), 10)
    writer.compensate_z(True)
    # a line with other codes: the M3 must not be lost when the movement is rewritten
    for line in ["G90 G0 Z1", "G1 Z-0.1 F500 M3 S1000", "G1 X20 Y20"]:
        writer.do_command_nonblock(line)
        assert wait_until(lambda: writer.ack_received()[0])
    writer.wait_motion()
    assert emulator.spindle == 'M3'
    writer.update_position()
    # the tool follows the surface 0.1 mm below it
    assert emulator.snapshot()['mpos'][2] == pytest.approx(surface(20, 20) - 0.1, abs=1e-3)


def test_check_mode(writer, emulator):
    assert writer.check_gcode_line("G1 X1 F100") == (True, None)
    ok, err = writer.check_gcode_line("G66")
    assert not ok and err.startswith("error")
    writer.set_check_mode(False)
    assert not emulator.checkMode
    assert writer.do_command("G0 X1") == "ok"


def test_streaming_with_acks(writer, emulator):
    lines = ["G90", "G1 X10 F3000", "G1 Y10", "G2 X20 Y0 I0 J-10", "G0 Z5"]
    for line in lines:
        writer.do_command_nonblock(line)
        assert wait_until(lambda: writer.ack_received()[0])
    writer.wait_motion()
    assert emulator.snapshot()['mpos'] == pytest.approx((20, 0, 5))


def test_concurrent_access_is_serialised(writer):
    """Several threads using the writer at the same time must never steal each other's responses"""
    problems = []

    def commander():
        for i in range(30):
            res = writer.do_command("G0 X%d" % (i % 5))
            if res != "ok":
                problems.append(("cmd", res))

    def poller():
        for i in range(30):
            s = writer.get_status()
            if s is None or s['type'] not in ('Machine', 'Work'):
                problems.append(("status", s))

    threads = [threading.Thread(target=commander), threading.Thread(target=poller), threading.Thread(target=poller)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert not problems


def test_emergency_stop_unblocks_waiting_thread(writer, emulator):
    """A thread waiting for a long command must be released by an emergency stop"""
    from gcode.GrblWriter import GrblConnectionError
    writer.do_command("G1 X1000 F100")
    result = []

    def waiter():
        try:
            writer.wait_motion()
            result.append("finished")
        except GrblConnectionError:
            result.append("aborted")

    t = threading.Thread(target=waiter)
    t.start()
    time.sleep(0.2)
    writer.emergency_stop()
    t.join(3)
    assert result == ["aborted"]
    assert not writer.is_open()
    assert writer.open()
    assert writer.is_alarm()  # reset during motion


# ------------------------------------------------------------------------- jogging

@pytest.fixture
def worker(qapp):
    w = TaskWorker()
    yield w
    w.shutdown()


def test_jog11_stop_then_gcode_has_no_error(qapp, qtbot, emulator11, worker):
    """Grbl 1.1: after a jog cancel, gcode (e.g. G10) must wait until Grbl leaves the Jog state.
    The original sent G4 P0 right after the cancel, which Grbl refuses with error 9."""
    w = make_writer(emulator11)
    assert w.open()
    errors = []
    w.grbl_error.connect(errors.append)
    jog = JogHelper1_1(worker, w)
    for _ in range(5):
        jog.continuous_move([1, 0, 0], 1000)
        qtbot.wait(20)
    assert wait_until(lambda: not worker.is_busy(), qtbot=qtbot)
    jog.stop_jog()
    jog.home_update([0, 0, 0])
    assert wait_until(lambda: not worker.is_busy(), qtbot=qtbot)
    qtbot.wait(50)
    assert errors == []
    assert emulator11.snapshot()['wpos'] == pytest.approx((0, 0, 0))
    assert emulator11.snapshot()['mpos'][0] > 0
    w.close()


def test_jog11_discrete_move(qapp, qtbot, emulator11, worker):
    w = make_writer(emulator11)
    assert w.open()
    jog = JogHelper1_1(worker, w)
    jog.relative_move([1, 0, 0], None)  # 1 mm, not "100 ms worth of movement"
    assert wait_until(lambda: not worker.is_busy(), qtbot=qtbot)
    assert emulator11.snapshot()['mpos'] == pytest.approx((1, 0, 0))
    jog.relative_move([0, -2.5, 0], 4000)
    assert wait_until(lambda: not worker.is_busy(), qtbot=qtbot)
    assert emulator11.snapshot()['mpos'] == pytest.approx((1, -2.5, 0))
    w.close()


def test_jog09_never_sends_jog_cancel(qapp, qtbot, worker):
    """Grbl 0.9 doesn't know the 0x85 jog cancel: it would end up in the next line and cause an error"""
    emu = GrblEmulator(version='0.9', time_scale=50)
    emu.start()
    w = make_writer(emu)
    assert w.open()
    errors = []
    w.grbl_error.connect(errors.append)
    jog = JogHelper(worker, w)
    jog.continuous_move([1, 0, 0], 1000)
    jog.continuous_move([0, 0, 0], 0)  # stop
    jog.home_update([None, None, 0])
    assert wait_until(lambda: not worker.is_busy(), qtbot=qtbot)
    jog.absolute_move([0, 0, 0], None)
    assert wait_until(lambda: not worker.is_busy(), qtbot=qtbot)
    qtbot.wait(50)
    assert errors == []
    assert emu.snapshot()['mpos'] == pytest.approx((0, 0, 0))
    w.close()
    emu.stop()


def test_worker_drops_moves_when_busy(qapp, qtbot, worker):
    gate = threading.Event()
    assert worker.submit(lambda: gate.wait(5))
    assert not worker.submit(lambda: None, drop_if_busy=True)
    results = []
    assert worker.submit(lambda: 42, on_done=results.append)  # not droppable: queued
    gate.set()
    assert wait_until(lambda: results == [42], qtbot=qtbot)
