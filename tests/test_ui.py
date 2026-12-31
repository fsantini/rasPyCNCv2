"""End-to-end tests of the user interface (MainWindow) with the Grbl emulator and injected joypad events.
Dialogs are answered automatically (see the `dialogs` fixture)."""
import os

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox

import pycnc_config
from conftest import make_writer, wait_until
from emulator.grbl_core import GrblEmulator
from pyJoy.JoyEvdev import EV_ABS, EV_KEY, EV_SYN, SYN_REPORT, InputHub
from raspyCNC import MainWindow

BTN = pycnc_config.JOY_BUTTONS
HAT_X, HAT_Y = pycnc_config.JOY_HATS[0]
SB = QMessageBox.StandardButton

JOB = ["G90 G21\n", "G0 Z2\n", "G1 Z-0.5 F800\n"] + \
      ["G1 X%d Y%d F4000\n" % ((i % 2) * 20, i) for i in range(30)] + ["G0 Z5\n", "G0 X0 Y0\n"]


class Dialogs:
    """Replaces the QMessageBox static functions. Answers can be set per dialog title."""

    def __init__(self, monkeypatch):
        self.calls = []
        self.answers = {}
        for name, default in (('question', SB.Yes), ('information', SB.Ok), ('warning', SB.Yes),
                              ('critical', SB.No)):
            monkeypatch.setattr(QMessageBox, name, staticmethod(self._make(name, default)))

    def _make(self, kind, default):
        def dialog(parent, title, text, *args, **kwargs):
            self.calls.append((kind, title, text))
            return self.answers.get(title, default)
        return dialog

    def titles(self):
        return [c[1] for c in self.calls]


@pytest.fixture
def dialogs(monkeypatch):
    return Dialogs(monkeypatch)


@pytest.fixture
def emu():
    e = GrblEmulator(version='1.1', time_scale=20)
    e.start()
    yield e
    e.stop()


@pytest.fixture
def app(qtbot, emu, dialogs):
    writer = make_writer(emu)
    window = MainWindow(writer)
    qtbot.addWidget(window)
    window.show()
    window.start_app()
    assert wait_until(lambda: window.currentWidget() is window.jogWidget, qtbot=qtbot)
    yield window
    window.close()


@pytest.fixture
def gcodefile(tmp_path):
    f = tmp_path / "job.nc"
    f.write_text("".join(JOB) + "(raspycnc checked)\n")  # already checked: no check dialog
    return str(f)


def joy():
    return InputHub.get(pycnc_config.JOY_IDENTIFIER)


def press(code):
    joy().injectEvent(EV_KEY, code, 1)
    joy().injectEvent(EV_SYN, SYN_REPORT, 0)
    joy().injectEvent(EV_KEY, code, 0)
    joy().injectEvent(EV_SYN, SYN_REPORT, 0)


def hat(code, value):
    joy().injectEvent(EV_ABS, code, value)
    joy().injectEvent(EV_SYN, SYN_REPORT, 0)


def joystick_jogs(qtbot, emu, window):
    """Checks that the joypad moves the machine in the jog screen"""
    assert window.currentWidget() is window.jogWidget
    assert joy().activeConsumer is window.jogWidget.joyJog
    start = emu.snapshot()['mpos']
    hat(HAT_X, 1)
    qtbot.wait(300)
    hat(HAT_X, 0)
    assert wait_until(lambda: emu.snapshot()['state'] == 'Idle' and not window.worker.is_busy(), qtbot=qtbot)
    return emu.snapshot()['mpos'][0] > start[0] + 0.5


def load(qtbot, window, filename):
    window.fileSelected(filename)
    assert wait_until(lambda: window.jogWidget.isFileLoaded, qtbot=qtbot)


def test_startup_and_jog(qtbot, app, emu, dialogs):
    assert app.jogWidget.grblVersion == 1
    assert joystick_jogs(qtbot, emu, app)
    # keyboard: 1 mm steps
    start = emu.snapshot()['mpos']
    qtbot.keyClick(app.jogWidget, Qt.Key.Key_8)
    assert wait_until(lambda: not app.worker.is_busy(), qtbot=qtbot)
    assert emu.snapshot()['mpos'][1] == pytest.approx(start[1] + 1)
    # set zero with the joypad
    press(BTN[pycnc_config.BTN_ZERO])
    assert wait_until(lambda: emu.snapshot()['wpos'] == pytest.approx((0, 0, 0)), qtbot=qtbot)
    assert app.jogWidget.xPosTxt.text() == "0.0"
    assert dialogs.calls == []


def test_joystick_works_after_job_end(qtbot, app, emu, gcodefile):
    """The reported bug: after a job ends, the jog screen is shown but the joypad doesn't work"""
    load(qtbot, app, gcodefile)
    press(BTN[pycnc_config.BTN_OK])  # Run
    assert wait_until(lambda: app.currentWidget() is app.runWidget, qtbot=qtbot)
    assert joy().activeConsumer is app.runWidget.joy
    with qtbot.waitSignal(app.runWidget.end_event, timeout=30000):
        pass
    assert wait_until(lambda: app.currentWidget() is app.jogWidget, qtbot=qtbot)
    assert joystick_jogs(qtbot, emu, app)
    # and a second job can be started with the joypad
    press(BTN[pycnc_config.BTN_OK])
    assert wait_until(lambda: app.currentWidget() is app.runWidget, qtbot=qtbot)
    with qtbot.waitSignal(app.runWidget.end_event, timeout=30000):
        pass
    assert wait_until(lambda: app.currentWidget() is app.jogWidget, qtbot=qtbot)
    assert joystick_jogs(qtbot, emu, app)


def test_pause_jog_resume(qtbot, app, emu, gcodefile, dialogs):
    emu.time_scale = 3
    load(qtbot, app, gcodefile)
    app.jogWidget.RunButton.click()
    assert wait_until(lambda: app.runWidget.running and app.runWidget.runner.currentLine > 10, qtbot=qtbot)
    press(BTN[pycnc_config.BTN_CANCEL])  # pause
    assert wait_until(lambda: app.currentWidget() is app.jogWidget and app.paused, qtbot=qtbot)
    assert app.jogWidget.LoadButton.text().startswith("Resume")
    emu.time_scale = 20
    assert joystick_jogs(qtbot, emu, app)  # jogging during the pause
    press(BTN[pycnc_config.BTN_CANCEL])  # resume
    assert wait_until(lambda: app.currentWidget() is app.runWidget, qtbot=qtbot)
    assert joy().activeConsumer is app.runWidget.joy
    with qtbot.waitSignal(app.runWidget.end_event, timeout=30000):
        pass
    assert wait_until(lambda: app.currentWidget() is app.jogWidget, qtbot=qtbot)
    assert not app.paused and app.jogWidget.LoadButton.text().startswith("Load")
    assert emu.snapshot()['wpos'] == pytest.approx((0, 0, 5))
    assert joystick_jogs(qtbot, emu, app)
    assert dialogs.calls == []


def test_stop_reconnects(qtbot, app, emu, gcodefile, dialogs):
    emu.time_scale = 2
    load(qtbot, app, gcodefile)
    app.jogWidget.RunButton.click()
    assert wait_until(lambda: app.runWidget.running and emu.snapshot()['state'] == 'Run', qtbot=qtbot)
    press(BTN[pycnc_config.BTN_OK])  # stop
    # Grbl is reset during the motion: after reconnecting the user is asked to unlock
    assert wait_until(lambda: "Alarm" in dialogs.titles(), timeout=15, qtbot=qtbot)
    assert wait_until(lambda: app.currentWidget() is app.jogWidget, qtbot=qtbot)
    assert emu.snapshot()['state'] == 'Idle'
    emu.time_scale = 20
    assert joystick_jogs(qtbot, emu, app)


def test_cancel_during_pause(qtbot, app, emu, gcodefile, dialogs):
    emu.time_scale = 3
    load(qtbot, app, gcodefile)
    app.jogWidget.RunButton.click()
    assert wait_until(lambda: app.runWidget.running and app.runWidget.runner.currentLine > 10, qtbot=qtbot)
    app.runWidget.PauseButton.click()
    assert wait_until(lambda: app.paused, qtbot=qtbot)
    # the stop is reported to the main window (which then reconnects) through the RunWidget stop_event
    with qtbot.waitSignal(app.runWidget.stop_event, timeout=10000):
        app.jogWidget.RunButton.click()  # "Cancel"
    assert wait_until(lambda: app.currentWidget() is app.jogWidget and not app.connecting, timeout=15, qtbot=qtbot)
    assert not app.paused and not app.runWidget.running
    assert app.jogWidget.RunButton.text().startswith("Run")
    assert joystick_jogs(qtbot, emu, app)


def test_file_list_with_joypad(qtbot, app, emu, tmp_path):
    os.mkdir(tmp_path / "sub")
    (tmp_path / "sub" / "b.nc").write_text("G0 X1\nG0 X2\n(raspycnc checked)\n")
    (tmp_path / "ignored.txt").write_text("x")
    app.fileListWidget.path = str(tmp_path)
    press(BTN[pycnc_config.BTN_CANCEL])  # Load
    assert wait_until(lambda: app.currentWidget() is app.fileListWidget, qtbot=qtbot)
    fl = app.fileListWidget
    fl.path = str(tmp_path)
    fl.populateFiles()
    assert [os.path.basename(f) for f in fl.files] == ['..', 'sub']
    hat(HAT_Y, 1)  # down: select "sub"
    hat(HAT_Y, 0)
    press(BTN[pycnc_config.BTN_OK])  # OK on a directory opens it (it used to load an empty file name)
    assert app.currentWidget() is fl
    assert [os.path.basename(f) for f in fl.files] == ['..', 'b.nc']
    hat(HAT_Y, 1)
    hat(HAT_Y, 0)
    press(BTN[pycnc_config.BTN_OK])
    assert wait_until(lambda: app.currentWidget() is app.jogWidget and app.jogWidget.isFileLoaded, qtbot=qtbot)
    assert app.jogWidget.fileLabel.text() == "b.nc"
    assert app.jogWidget.xMaxBBoxTxt.text() == "2.0"
    assert joystick_jogs(qtbot, emu, app)


def test_file_list_cancel(qtbot, app, emu):
    app.jogWidget.LoadButton.click()
    assert app.currentWidget() is app.fileListWidget
    press(BTN[pycnc_config.BTN_CANCEL])
    assert app.currentWidget() is app.jogWidget
    assert joystick_jogs(qtbot, emu, app)


def test_check_gcode(qtbot, app, emu, tmp_path, dialogs):
    good = tmp_path / "good.nc"
    good.write_text("G90\nG1 X10 F500\nG0 Z1\n")
    load(qtbot, app, str(good))
    assert wait_until(lambda: "GCode checked" in dialogs.titles(), qtbot=qtbot)
    assert good.read_text().endswith("(raspycnc checked)\n")
    assert not emu.checkMode
    assert wait_until(lambda: not app.jogWidget.busy, qtbot=qtbot)
    assert app.jogWidget.RunButton.isEnabled()

    bad = tmp_path / "bad.nc"
    bad.write_text("G90\nG66\nG0 Z1\n")
    dialogs.answers["GCode error"] = SB.Abort
    load(qtbot, app, str(bad))
    assert wait_until(lambda: "GCode error" in dialogs.titles() and not app.jogWidget.busy, qtbot=qtbot)
    error = [c for c in dialogs.calls if c[1] == "GCode error"][0]
    assert "#2: G66" in error[2]
    assert "red" in app.jogWidget.fileLabel.styleSheet()
    assert "raspycnc checked" not in bad.read_text()
    assert not emu.checkMode
    assert joystick_jogs(qtbot, emu, app)


def open_probe(qtbot, app):
    app.jogWidget.ProbeButton.click()
    assert wait_until(lambda: app.currentWidget() is app.probeWidget, qtbot=qtbot)
    return app.probeWidget


def test_probing(qtbot, app, emu, gcodefile, dialogs):
    emu.time_scale = 500
    emu.probe_surface = lambda x, y: -5.0 + 0.01 * x
    jog = app.jogWidget
    assert not jog.GridCheck.isEnabled()
    probe = open_probe(qtbot, app)
    assert len(dialogs.calls) == 2  # safe Z, probe connected
    assert joy().activeConsumer is probe.joy
    assert not probe.GridProbeButton.isEnabled()  # no file
    probe.ZProbeButton.click()
    assert probe.busy and not probe.BackButton.isEnabled()
    press(BTN[pycnc_config.BTN_CANCEL])  # refused while probing
    assert wait_until(lambda: not probe.busy, timeout=20, qtbot=qtbot)
    assert app.currentWidget() is probe
    assert emu.snapshot()['wpos'][2] == pytest.approx(5.0)  # back to the start height, Z=0 on the surface
    press(BTN[pycnc_config.BTN_CANCEL])
    assert wait_until(lambda: app.currentWidget() is jog, qtbot=qtbot)
    assert joystick_jogs(qtbot, emu, app)

    load(qtbot, app, gcodefile)
    open_probe(qtbot, app)
    (x0, y0, _), (x1, y1, _) = jog.bBox
    text = probe.gridLabel.text()
    assert "X: %.1f to" % x0 in text and "Y: %.1f to" % y0 in text and "points" in text
    probe.GridProbeButton.click()
    assert wait_until(lambda: not probe.busy, timeout=60, qtbot=qtbot)
    probe.BackButton.click()
    assert jog.GridCheck.isEnabled() and jog.GridCheck.isChecked() and app.grblWriter.doZCompensation
    jog.GridCheck.click()
    assert wait_until(lambda: not jog.busy, qtbot=qtbot)
    assert not app.grblWriter.doZCompensation and jog.GridCheck.isEnabled()  # it can be turned on again
    jog.GridCheck.click()
    assert wait_until(lambda: not jog.busy, qtbot=qtbot)
    assert app.grblWriter.doZCompensation and jog.GridCheck.isChecked()
    assert "Error probing" not in dialogs.titles()
    assert joystick_jogs(qtbot, emu, app)


@pytest.mark.parametrize("question", [0, 1])
def test_probing_refused(qtbot, app, emu, monkeypatch, question):
    answers = [SB.Yes] * question + [SB.No]
    monkeypatch.setattr("JogWidget.JogWidget.QMessageBox.warning", lambda *a, **k: answers.pop(0))
    app.jogWidget.ProbeButton.click()
    assert not answers and app.currentWidget() is app.jogWidget
    assert joystick_jogs(qtbot, emu, app)


def test_z_backlash(qtbot, app, emu, dialogs):
    emu.time_scale = 500
    emu.probe_surface = lambda x, y: -5.0
    emu.z_backlash = 0.15
    jog = app.jogWidget
    assert not jog.BacklashCheck.isEnabled()
    probe = open_probe(qtbot, app)
    probe.BacklashButton.click()
    assert probe.busy and not probe.BacklashButton.isEnabled()
    assert wait_until(lambda: not probe.busy, timeout=20, qtbot=qtbot)
    text = [c for c in dialogs.calls if c[1] == "Z backlash"][0][2]
    assert "Average backlash: 0.150 mm" in text and text.count("min 0.1") == 2 and text.count("max 0.1") == 2
    assert "0.150" in probe.backlashLabel.text()
    probe.BackButton.click()
    assert jog.BacklashCheck.isEnabled() and not jog.BacklashCheck.isChecked()
    jog.BacklashCheck.click()
    assert wait_until(lambda: not jog.busy, qtbot=qtbot)
    assert jog.BacklashCheck.isChecked() and app.grblWriter.doBacklashCompensation
    jog.BacklashCheck.click()
    assert wait_until(lambda: not jog.busy, qtbot=qtbot)
    assert not jog.BacklashCheck.isChecked() and not app.grblWriter.doBacklashCompensation

    emu.z_backlash = 3.0
    open_probe(qtbot, app)
    probe.BacklashButton.click()
    assert wait_until(lambda: "Error probing" in dialogs.titles() and not probe.busy, timeout=20, qtbot=qtbot)
    if app.currentWidget() is probe:
        probe.BackButton.click()
    assert joystick_jogs(qtbot, emu, app)


def test_position_shown_after_probing(qtbot, app, emu, gcodefile):
    """Grbl acknowledges the final move up when it starts: the position must be read when it is finished"""
    emu.probe_surface = lambda x, y: -5.0
    emu.time_scale = 1  # the move up takes 0.3 s
    jog, probe = app.jogWidget, app.probeWidget
    oldFeed, pycnc_config.PROBING_FEED = pycnc_config.PROBING_FEED, 1000
    try:
        open_probe(qtbot, app)
        probe.ZProbeButton.click()
        assert wait_until(lambda: not probe.busy, timeout=20, qtbot=qtbot)
        assert jog.zPosTxt.text() == "5.0"
        assert emu.snapshot()['wpos'][2] == pytest.approx(5.0)
        probe.BackButton.click()
        emu.time_scale = 20
        load(qtbot, app, gcodefile)
        app.grblWriter.do_command("G0 Z15", wait=True)
        open_probe(qtbot, app)
        emu.time_scale = 4
        probe.GridProbeButton.click()
        assert wait_until(lambda: not probe.busy, timeout=60, qtbot=qtbot)
        assert float(jog.zPosTxt.text()) == pytest.approx(emu.snapshot()['wpos'][2], abs=0.06)
        assert emu.snapshot()['state'] == 'Idle' and emu.snapshot()['wpos'][2] == pytest.approx(15.0)
    finally:
        pycnc_config.PROBING_FEED = oldFeed


def test_grbl_error_dialog(qtbot, app, emu, dialogs):
    emu.inject_error(20)
    press(BTN[pycnc_config.BTN_HOME])  # absolute move -> error
    assert wait_until(lambda: "Grbl Error" in dialogs.titles(), qtbot=qtbot)
    assert app.currentWidget() is app.jogWidget
    assert joystick_jogs(qtbot, emu, app)


def test_run_button_refused_keeps_joggers(qtbot, app, emu):
    app.jogWidget.runEvent()  # no file loaded: the run is refused
    assert app.currentWidget() is app.jogWidget
    assert joystick_jogs(qtbot, emu, app)


def test_homing_at_startup(qtbot, dialogs):
    emu = GrblEmulator(version='0.9', homing=True, time_scale=20)
    emu.start()
    window = MainWindow(make_writer(emu))
    qtbot.addWidget(window)
    window.start_app()
    assert wait_until(lambda: window.currentWidget() is window.jogWidget, qtbot=qtbot)
    assert "Homing" in dialogs.titles()
    assert emu.snapshot()['state'] == 'Idle'
    assert window.jogWidget.grblVersion == 0
    assert joystick_jogs(qtbot, emu, window)
    window.close()
    emu.stop()


class HomingWindow(MainWindow):
    """Replaces the "Homing failed" dialog. Each time it is shown, the next function of `answers` gives the answer"""

    def __init__(self, writer):
        MainWindow.__init__(self, writer)
        self.homingErrors = []
        self.answers = []

    def askHomingFailed(self, error):
        self.homingErrors.append(error)
        assert self.currentWidget() is self.splash  # not the jog screen
        return self.answers.pop(0)() if self.answers else 'close'


@pytest.fixture(params=['1.1', '0.9'])
def homing(request, qtbot, dialogs):
    emu = GrblEmulator(version=request.param, homing=True, time_scale=10)
    emu.start()
    window = HomingWindow(make_writer(emu))
    qtbot.addWidget(window)
    window.show()

    def release(answer):
        def f():
            emu.emergency_stop(False)
            return answer
        return f

    yield emu, window, release
    window.close()
    emu.stop()


def test_homing_interrupted_and_retried(qtbot, homing, dialogs):
    emu, window, release = homing
    window.answers = [release('retry')]
    window.start_app()
    assert wait_until(lambda: emu.snapshot()['state'] == 'Home' and emu.snapshot()['tool'][0] > -100, qtbot=qtbot)
    emu.emergency_stop(True)
    assert wait_until(lambda: window.currentWidget() is window.jogWidget, timeout=15, qtbot=qtbot)
    assert len(window.homingErrors) == 1 and window.homingErrors[0].startswith("ALARM")
    assert emu.snapshot()['state'] == 'Idle' and emu.snapshot()['mpos'] == pytest.approx((-1, -1, -1))
    # the coordinates before the homing were meaningless: the tool must not be moved there
    assert "Restore coords" not in dialogs.titles()
    assert joystick_jogs(qtbot, emu, window)


def test_homing_refused_and_unlocked(qtbot, homing, dialogs):
    emu, window, release = homing
    emu.emergency_stop(True)
    # the first unlock is refused too, because the button is still pressed: the program asks again
    window.answers = [lambda: 'unlock', release('unlock')]
    window.start_app()
    assert wait_until(lambda: window.currentWidget() is window.jogWidget, qtbot=qtbot)
    assert len(window.homingErrors) == 2
    assert emu.snapshot()['state'] == 'Idle'
    assert joystick_jogs(qtbot, emu, window)
    # a later homing doesn't offer to go back to the unknown position either
    window.resetGrbl("Resetting...")
    assert wait_until(lambda: window.currentWidget() is window.jogWidget, timeout=15, qtbot=qtbot)
    assert not window.positionLost and "Restore coords" not in dialogs.titles()


def test_homing_failed_and_closed(qtbot, homing):
    emu, window, _ = homing
    emu.emergency_stop(True)
    window.answers = [lambda: 'close']
    window.start_app()
    assert wait_until(lambda: window.closing, qtbot=qtbot)


@pytest.mark.parametrize("button, answer", [("Retry", 'retry'), ("Unlock", 'unlock'), ("Close", 'close')])
def test_homing_failed_dialog(qtbot, app, button, answer):
    from PySide6.QtCore import QTimer
    texts = []

    def click():
        box = app.findChild(QMessageBox)
        texts.append(box.text())
        next(b for b in box.buttons() if b.text() == button).click()

    QTimer.singleShot(100, click)
    assert app.askHomingFailed("ALARM:9") == answer
    assert "limit switch was not found" in texts[0]


def test_emergency_stop_button_during_job(qtbot, dialogs, gcodefile):
    """The button on the machine is pressed during a job. After releasing it, homing makes the machine usable again"""
    emu = GrblEmulator(version='1.1', homing=True, time_scale=30)
    emu.start()
    window = HomingWindow(make_writer(emu))
    qtbot.addWidget(window)
    window.start_app()
    assert wait_until(lambda: window.currentWidget() is window.jogWidget, qtbot=qtbot)
    load(qtbot, window, gcodefile)
    emu.time_scale = 2
    dialogs.answers["GCode error"] = SB.Abort
    window.jogWidget.RunButton.click()
    assert wait_until(lambda: window.runWidget.running and emu.snapshot()['state'] == 'Run', qtbot=qtbot)
    tools = []

    def answer():
        tools.append(emu.snapshot()['tool'])
        emu.time_scale = 30
        emu.emergency_stop(False)
        return 'retry'

    window.answers = [answer]
    emu.emergency_stop(True)
    tool = emu.snapshot()['tool']
    # the job is aborted; the program tries to home the machine, which is refused until the button is released
    assert wait_until(lambda: window.currentWidget() is window.jogWidget and not window.connecting, timeout=25, qtbot=qtbot)
    assert "GCode error" in dialogs.titles()
    assert window.homingErrors == ["error:13"] and tools == [tool]
    assert emu.snapshot()['state'] == 'Idle'
    assert joystick_jogs(qtbot, emu, window)
    window.close()
    emu.stop()
