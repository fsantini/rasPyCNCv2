"""The window of the Grbl emulator. The 3D scene is only built, not drawn: there may be no OpenGL here"""
import argparse

import pytest

from emulator import grbl_emulator_gui
from emulator.grbl_core import GrblEmulator


def run_moves(emu, lines):
    emu.receive(lines)
    emu.tick(1000)


@pytest.fixture
def emu():
    """No thread: moves are executed by tick()"""
    return GrblEmulator(probe_surface=lambda x, y: -10 + 0.1 * x)


@pytest.fixture
def view(qtbot, emu):
    pytest.importorskip("pyqtgraph")
    pytest.importorskip("OpenGL")
    from emulator.view3d import MachineView3D
    v = MachineView3D(emu)
    qtbot.addWidget(v)
    return v


def test_window_without_3d(qtbot, tmp_path):
    args = argparse.Namespace(grbl="1.1", homing=True, speed=1, probe_z=-10, link=str(tmp_path / "tty"), no_3d=True)
    window = grbl_emulator_gui.EmulatorWindow(args)
    qtbot.addWidget(window)
    window.show()
    window.emulator.receive(b"$H\n")
    qtbot.waitUntil(lambda: window.stateLabel.text() == "Home")
    assert window.view3d is None
    window.limitsCheck.click()
    assert window.emulator.settings[21] == 1
    window.estopButton.click()
    qtbot.waitUntil(lambda: window.stateLabel.text() == "Alarm (emergency stop)")
    window.emulator.settings[21] = 0
    qtbot.waitUntil(lambda: not window.limitsCheck.isChecked())
    window.estopButton.click()
    qtbot.waitUntil(lambda: window.stateLabel.text() == "Alarm")
    window.close()


def test_3d_path_and_spindle(view, emu):
    from emulator.view3d import COLORS
    run_moves(emu, b"G0 X10\nG1 Z-1 F500\nG1 Y20\nM3 S1000\n")
    view.refresh()
    assert [tuple(v) for v in view.vertices] == [(0, 0, 0), (10, 0, 0), (10, 0, 0), (10, 0, -1), (10, 0, -1), (10, 20, -1)]
    assert view.colors[0] == COLORS['rapid'] and view.colors[-1] == COLORS['cut']
    column = view.spindle.rotating[0].transform().column(3)
    assert (column.x(), column.y(), column.z()) == (10, 20, -1)
    angle = view.spindle.angle
    view.refresh()
    assert view.spindle.angle != angle
    emu.clear_toolpath()
    view.refresh()
    assert view.pathItems == []


def test_3d_long_path_is_split(view, emu, monkeypatch):
    monkeypatch.setattr("emulator.view3d.CHUNK", 10)
    for i in range(25):
        run_moves(emu, b"G91 G0 X1\n")
        view.refresh()
    assert len(view.pathItems) == 3
    assert [len(item.pos) for item in view.pathItems] == [20, 20, 10]


def test_3d_surface_follows_the_slope(view, emu):
    for x, y, z in view.surfaceKey:
        assert z == pytest.approx(-10 + 0.1 * x)
    emu.probe_surface = lambda x, y: -30
    view.refresh()
    assert all(z == -30 for _, _, z in view.surfaceKey)


def test_3d_mouse(view, emu, qtbot):
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent, QVector3D
    view.resize(400, 300)

    def drag(button):
        for etype, x, y in ((QEvent.Type.MouseButtonPress, 100, 100), (QEvent.Type.MouseMove, 140, 120)):
            p = QPointF(x, y)
            event = QMouseEvent(etype, p, p, button, button, Qt.KeyboardModifier.NoModifier)
            (view.mousePressEvent if etype == QEvent.Type.MouseButtonPress else view.mouseMoveEvent)(event)

    azimuth, center = view.opts['azimuth'], QVector3D(view.opts['center'])
    drag(Qt.MouseButton.LeftButton)
    assert view.opts['azimuth'] != azimuth and view.opts['center'] == center
    azimuth = view.opts['azimuth']
    drag(Qt.MouseButton.RightButton)
    assert view.opts['azimuth'] == azimuth and view.opts['center'] != center
    # the view doesn't move by itself anymore, until a double click
    center = QVector3D(view.opts['center'])
    run_moves(emu, b"G0 X500\n")
    view.refresh()
    assert view.opts['center'] == center
    view.mouseDoubleClickEvent(QMouseEvent(QEvent.Type.MouseButtonDblClick, QPointF(1, 1), QPointF(1, 1),
                                           Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
                                           Qt.KeyboardModifier.NoModifier))
    assert view.autoFit and view.opts['center'] != center
