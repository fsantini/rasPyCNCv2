"""The emulator on a pseudo terminal, used through pyserial exactly like a real Grbl board"""
import os
import subprocess
import sys

import pytest

from conftest import wait_until
from emulator.grbl_core import GrblEmulator
from emulator.pty_link import PtyLink
from gcode.GrblWriter import GrblWriter

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture
def link(tmp_path):
    emu = GrblEmulator(version='1.1', time_scale=20)
    lnk = PtyLink(emu, str(tmp_path / "ttyGRBL"))
    lnk.open()
    emu.start()
    yield emu, lnk
    lnk.close()
    emu.stop()


def test_serial_connection(qapp, link):
    emu, lnk = link
    w = GrblWriter(lnk.linkPath)  # default transport: pyserial
    assert w.open()
    assert w.config['Major'] == 1
    assert w.do_command("G0 X3 Y4", wait=True) == "ok"
    w.update_position()
    assert w.analyzer.getPosition() == pytest.approx((3, 4, 0))
    w.close()


def test_unplug_and_reconnect(qtbot, link, monkeypatch):
    """The USB cable is pulled while the program runs: it must reconnect when the device comes back"""
    from PySide6.QtWidgets import QMessageBox
    from raspyCNC import MainWindow
    for name in ('question', 'information', 'warning', 'critical'):
        monkeypatch.setattr(QMessageBox, name, staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes))
    emu, lnk = link
    window = MainWindow(GrblWriter(lnk.linkPath))
    qtbot.addWidget(window)
    window.start_app()
    assert wait_until(lambda: window.currentWidget() is window.jogWidget, qtbot=qtbot)
    lnk.close()
    window.jogWidget.relativeMove([1, 0, 0], None)  # the next command fails
    assert wait_until(lambda: window.currentWidget() is window.splash, qtbot=qtbot)
    emu.power_cycle()
    lnk.open()
    assert wait_until(lambda: window.currentWidget() is window.jogWidget, timeout=15, qtbot=qtbot)
    window.jogWidget.relativeMove([2, 0, 0], None)
    assert wait_until(lambda: emu.snapshot()['mpos'][0] == pytest.approx(2), qtbot=qtbot)
    window.close()


def test_headless_emulator_process(qapp, tmp_path):
    linkPath = str(tmp_path / "ttyEMU")
    proc = subprocess.Popen([sys.executable, os.path.join(HERE, "emulator", "grbl_emulator_gui.py"), "--headless",
                             "--link", linkPath, "--grbl", "0.9", "--speed", "20", "--no-homing"],
                            stdout=subprocess.PIPE, text=True)
    try:
        assert "listening" in proc.stdout.readline()
        w = GrblWriter(linkPath)
        assert w.open()
        assert w.config['Major'] == 0
        assert w.do_command("G0 X1", wait=True) == "ok"
        w.close()
    finally:
        proc.terminate()
        proc.wait(5)
    assert not os.path.lexists(linkPath)  # the link is removed on exit
