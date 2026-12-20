"""GCodeRunner thread: streaming, pause/resume, stop and error handling"""
import pytest
from PySide6.QtCore import QObject

from conftest import wait_until
from gcode.GCodeRunner import GCodeRunner

JOB = ["G90 G21\n", "G0 Z5\n", "G0 X0 Y0\n", "G1 Z-1 F600\n", "G1 X20 F1200\n", "G1 Y20\n", "G1 X0\n",
       "G1 Y0\n", "G0 Z5\n", "M5\n"]


class Events(QObject):
    """Receives the runner signals in the GUI thread (like the RunWidget)"""

    def __init__(self, runner, ignoreErrors=True):
        QObject.__init__(self)
        self.events = []
        self.runner = runner
        self.ignoreErrors = ignoreErrors
        runner.end_event.connect(self.onEnd)
        runner.stop_event.connect(self.onStop)
        runner.pause_event.connect(self.onPause)
        runner.error_event.connect(self.onError)
        runner.gcode_error.connect(self.onGcodeError)

    def onEnd(self):
        self.events.append('end')

    def onStop(self):
        self.events.append('stop')

    def onPause(self, flag):
        self.events.append(('pause', flag))

    def onError(self, e):
        self.events.append(('error', e))

    def onGcodeError(self, lnum, line, err):
        self.events.append(('gcode_error', lnum, line.strip(), err))
        self.runner.errorResponse(self.ignoreErrors)


def make_runner(writer, gcode, ignoreErrors=True):
    runner = GCodeRunner()
    runner.setGrbl(writer)
    runner.setGcode(gcode)
    return runner, Events(runner, ignoreErrors)


def test_run_job(qtbot, writer, emulator):
    runner, ev = make_runner(writer, JOB)
    with qtbot.waitSignal(runner.end_event, timeout=20000):
        runner.start()
    runner.wait()
    assert emulator.snapshot()['mpos'] == pytest.approx((0, 0, 5))
    assert emulator.snapshot()['state'] == 'Idle'
    assert writer.analyzer.getPosition() == pytest.approx((0, 0, 5))


LONG_JOB = ["G90\n", "G0 Z1\n", "G1 Z-1 F600\n"] + \
    ["G1 X%d Y%d F3000\n" % ((i % 2) * 20, i) for i in range(40)] + ["G0 Z5\n", "G0 X0 Y0\n"]


def test_pause_and_resume(qtbot, writer, emulator):
    emulator.time_scale = 5
    runner, ev = make_runner(writer, LONG_JOB)
    runner.start()
    assert wait_until(lambda: runner.currentLine >= 20, qtbot=qtbot)
    assert runner.currentLine < len(LONG_JOB)
    runner.pause()
    assert wait_until(lambda: ('pause', True) in ev.events, qtbot=qtbot)
    # the pause is reported only when the machine has stopped at the stored position
    assert emulator.snapshot()['state'] == 'Idle'
    stored = writer.storedPos['Position']
    assert emulator.snapshot()['wpos'] == pytest.approx(stored)
    # jog away during the pause
    writer.do_command("G91 G0 X5 Z3")
    writer.do_command("G90")
    emulator.time_scale = 50
    runner.resume()
    with qtbot.waitSignal(runner.end_event, timeout=20000):
        pass
    runner.wait()
    assert ('pause', False) in ev.events
    assert emulator.snapshot()['mpos'] == pytest.approx((0, 0, 5))


def test_pause_host_command(qtbot, writer, emulator):
    runner, ev = make_runner(writer, ["G0 X1\n", ";@pause\n", "G0 X2\n"])
    runner.start()
    assert wait_until(lambda: ('pause', True) in ev.events, qtbot=qtbot)
    assert emulator.snapshot()['mpos'] == pytest.approx((1, 0, 0))
    runner.resume()
    with qtbot.waitSignal(runner.end_event, timeout=10000):
        pass
    runner.wait()
    assert emulator.snapshot()['mpos'] == pytest.approx((2, 0, 0))


def test_stop(qtbot, writer, emulator):
    emulator.time_scale = 1
    runner, ev = make_runner(writer, ["G1 X100 F100\n"] + JOB)
    runner.start()
    assert wait_until(lambda: emulator.snapshot()['state'] == 'Run', qtbot=qtbot)
    with qtbot.waitSignal(runner.stop_event, timeout=5000):
        runner.stop()
        writer.emergency_stop()
    runner.wait()
    assert not writer.is_open()
    assert emulator.snapshot()['state'] == 'Alarm'  # Grbl was reset during motion
    assert emulator.snapshot()['mpos'][0] < 100


@pytest.mark.parametrize('ignore', [True, False])
def test_gcode_error(qtbot, writer, emulator, ignore):
    runner, ev = make_runner(writer, ["G0 X1\n", "G66\n", "G0 X2\n"], ignoreErrors=ignore)
    signal = runner.end_event if ignore else runner.stop_event
    with qtbot.waitSignal(signal, timeout=10000):
        runner.start()
    runner.wait()
    errors = [e for e in ev.events if e[0] == 'gcode_error']
    assert len(errors) == 1
    assert errors[0][1] == 1 and errors[0][2] == "G66"  # the line that caused the error (was off by one)
    if ignore:
        assert emulator.snapshot()['mpos'] == pytest.approx((2, 0, 0))
