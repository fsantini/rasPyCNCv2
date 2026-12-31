#!/usr/bin/env python3

# rasPyCNCController
# Copyright 2016 Francesco Santini <francesco.santini@gmail.com>
#
# This file is part of rasPyCNCController.
#
# rasPyCNCController is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# rasPyCNCController is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with rasPyCNCController.  If not, see <http://www.gnu.org/licenses/>.

import argparse
import os
import sys

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMessageBox, QStackedWidget, QStyleFactory, QWidget

import pycnc_config
from JogWidget.JogWidget import JogWidget
from ProbeWidget.ProbeWidget import ProbeWidget
from RunWidget.RunWidget import RunWidget
from gcode.GrblWriter import GrblHomingError, GrblWriter, grblErrorDescription
from gcode.TaskWorker import TaskWorker
from pyFileList.JoyFileList import JoyFileList
from pyJoy.JoyEvdev import InputHub
from splash_ui import Ui_Splash
from string_format import config_string_format


class SplashWidget(QWidget, Ui_Splash):
    def __init__(self, parent=None):
        QWidget.__init__(self, parent)
        self.setupUi(self)

    def setText(self, txt):
        self.label.setText(txt)


class MainWindow(QStackedWidget):

    RECONNECT_INTERVAL = 1000  # ms

    def __init__(self, grblWriter, parent=None):
        QStackedWidget.__init__(self, parent)
        self.resize(480, 320)
        self.grblWriter = grblWriter
        self.worker = TaskWorker(self)  # executes all the blocking grbl operations outside the GUI thread
        self.initialized = False
        self.connecting = False
        self.closing = False
        self.positionLost = False  # homing failed: the coordinates are meaningless until the next homing
        self.paused = False
        self.errorDialogOpen = False

        self.splash = SplashWidget(self)
        self.addWidget(self.splash)
        self.splash.AbortButton.clicked.connect(self.close)

        self.jogWidget = JogWidget(self.worker)
        self.probeWidget = ProbeWidget(self.worker)
        self.runWidget = RunWidget()
        self.fileListWidget = JoyFileList()
        self.addWidget(self.jogWidget)
        self.addWidget(self.fileListWidget)
        self.addWidget(self.runWidget)
        self.addWidget(self.probeWidget)
        self.runOriginalText = self.jogWidget.RunButton.text()
        self.loadOriginalText = self.jogWidget.LoadButton.text()

        self.grblWriter.grbl_error.connect(self.ask_perform_reset)

        self.jogWidget.load_event.connect(self.jogLoadButton)
        self.jogWidget.run_event.connect(self.jogRunButton)
        self.jogWidget.probe_event.connect(self.showProbe)
        self.jogWidget.error_event.connect(self.grblError)
        self.probeWidget.exit_event.connect(self.showJog)
        self.probeWidget.error_event.connect(self.grblError)
        self.jogWidget.exitButton.clicked.connect(self.exitRequest)

        self.fileListWidget.ok_clicked.connect(self.fileSelected)
        self.fileListWidget.cancel_clicked.connect(self.cancelFileSelected)

        self.runWidget.end_event.connect(self.runEnd)
        self.runWidget.stop_event.connect(self.runStopped)
        self.runWidget.error_event.connect(self.grblError)
        self.runWidget.pause_event.connect(self.doPause)  # when this is called, the pause was already generated

        self.setCurrentWidget(self.splash)

    def start_app(self):
        self.connectGrbl("Waiting for CNC...")

    # ---------------------------------------------------------------- screen switching
    # Every switch first deactivates the input of the old screen and then activates the new one.

    def _stopAllInput(self):
        self.jogWidget.stopJoggers()
        self.fileListWidget.stopJoy()
        self.runWidget.stopJoy()
        self.probeWidget.stopJoy()

    def showJog(self):
        self._stopAllInput()
        self.setCurrentWidget(self.jogWidget)
        self.jogWidget.updateCompensation()
        self.jogWidget.startJoggers()

    def showProbe(self):
        self._stopAllInput()
        self.probeWidget.setBBox(self.jogWidget.bBox if self.jogWidget.isFileLoaded else None)
        self.setCurrentWidget(self.probeWidget)
        self.probeWidget.startJoy()

    def showFileList(self):
        self._stopAllInput()
        self.fileListWidget.populateDevices()  # reload devices
        self.setCurrentWidget(self.fileListWidget)
        self.fileListWidget.startJoy()

    def showRun(self):
        self._stopAllInput()
        self.setCurrentWidget(self.runWidget)
        self.runWidget.startJoy()

    # ---------------------------------------------------------------- connection

    def connectGrbl(self, message):
        self._stopAllInput()
        self.splash.setText(message)
        self.setCurrentWidget(self.splash)
        if self.connecting:
            return
        self.connecting = True
        self._tryConnect()

    def _tryConnect(self):
        if self.closing:
            return
        self.worker.submit(self.grblWriter.open, on_done=self._connectResult,
                           on_error=lambda e: self._connectResult(False))

    def _connectResult(self, ok):
        if self.closing:
            return
        if not ok:
            QTimer.singleShot(self.RECONNECT_INTERVAL, self._tryConnect)
            return

        self.splash.setText("Initializing...")
        grbl = self.grblWriter
        if grbl.homing_required():
            QMessageBox.information(self, "Homing", "Press OK to start the homing cycle", QMessageBox.StandardButton.Ok)
            self.splash.setText("Homing...")
            self.worker.submit(grbl.do_homing, on_done=self._homingDone, on_error=self._homingFailed)
        elif grbl.is_alarm():
            res = QMessageBox.question(self, "Alarm", "Grbl is in alarm state (e.g. after a stop during a job).\n"
                                                      "The machine position might be wrong. Unlock ($X)?",
                                       QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            if res == QMessageBox.StandardButton.Yes:
                self.worker.submit(lambda: (grbl.unlock(), grbl.update_position()),
                                   on_done=lambda _: self._connectionReady(), on_error=self._connectionFailed)
            else:
                self._connectionReady()
        else:
            self._connectionReady()

    def _homingDone(self, oldCoords):
        oldMachineCoords, oldWorkCoords = oldCoords
        positionLost, self.positionLost = self.positionLost, False
        if not positionLost and any(coord != 0 for coord in oldMachineCoords):
            res = QMessageBox.question(self, "Restore coords", "Move tool to previous position?",
                                       QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            if res == QMessageBox.StandardButton.Yes:
                self.splash.setText("Moving to previous position...")
                self.worker.submit(lambda: self.grblWriter.restore_coords(oldMachineCoords, oldWorkCoords),
                                   on_done=lambda _: self._connectionReady(), on_error=self._connectionFailed)
                return
        self._connectionReady()

    def _homingFailed(self, e):
        if self.closing:
            return
        if not isinstance(e, GrblHomingError):
            self._connectionFailed(e)
            return
        self.positionLost = True
        self.splash.setText("Homing failed")
        choice = self.askHomingFailed(str(e))
        if self.closing:
            return
        if choice == 'retry':
            self.splash.setText("Reconnecting...")
            self.grblWriter.emergency_stop()
            self._tryConnect()
        elif choice == 'unlock':
            self.worker.submit(self.grblWriter.unlock_after_homing, on_done=lambda _: self._connectionReady(),
                               on_error=self._homingFailed)
        else:
            self.close()

    def askHomingFailed(self, error):
        """Returns 'retry', 'unlock' or 'close'"""
        box = QMessageBox(QMessageBox.Icon.Critical, "Homing failed",
                          "Homing failed: %s\n%s\n\nIf you unlock without homing, the machine position is unknown."
                          % (error, grblErrorDescription(error) or ""), parent=self)
        retry = box.addButton("Retry", QMessageBox.ButtonRole.AcceptRole)
        unlock = box.addButton("Unlock", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("Close", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(retry)
        box.setEscapeButton(retry)
        box.exec()
        return {retry: 'retry', unlock: 'unlock'}.get(box.clickedButton(), 'close')

    def _connectionFailed(self, e):
        print("Connection failed:", e)
        self.grblWriter.close()
        QTimer.singleShot(self.RECONNECT_INTERVAL, self._tryConnect)

    def _connectionReady(self):
        self.connecting = False
        if not self.initialized:
            self.runWidget.setGrbl(self.grblWriter)
            self.jogWidget.setGrbl(self.grblWriter)
            self.probeWidget.setGrbl(self.grblWriter)
            self.initialized = True
        self.setPaused(False)
        self.showJog()

    def ask_perform_reset(self, errorLine):
        if self.connecting or self.closing or self.grblWriter.resetting:
            return
        if self.runWidget.running:  # the run widget deals with errors on its own
            return
        if self.jogWidget.checkProgress is not None:  # errors in check mode are handled by the check
            return
        if self.errorDialogOpen:
            return
        message = "%s\n" % errorLine
        description = grblErrorDescription(errorLine)
        if description:
            message += description + "\n"
        self.errorDialogOpen = True
        try:
            res = QMessageBox.critical(self, "Grbl Error", message + "Perform reset?",
                                       QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        finally:
            self.errorDialogOpen = False
        if res == QMessageBox.StandardButton.Yes:
            self.resetGrbl("Resetting...")

    def resetGrbl(self, message):
        if self.runWidget.runner is not None and self.runWidget.runner.isRunning():
            self.runWidget.stopJob()  # -> runStopped
        self.grblWriter.emergency_stop()
        self.connectGrbl(message)

    def grblError(self, err=None):
        # fatal error (e.g. connection lost): reconnect
        print("GRBL error:", err)
        if self.closing:
            return
        self.resetGrbl("GRBL Error. Reconnecting...")

    # ---------------------------------------------------------------- pause handling

    # changes the appearance of the jog widget to work during pause
    def setPaused(self, pauseFlag):
        self.paused = pauseFlag
        if pauseFlag:
            self.jogWidget.RunButton.setText(config_string_format("Cancel (%BTN_OK+1%)"))
            self.jogWidget.LoadButton.setText(config_string_format("Resume (%BTN_CANCEL+1%)"))
            self.jogWidget.RunButton.setEnabled(True)
        else:
            self.jogWidget.RunButton.setText(self.runOriginalText)
            self.jogWidget.LoadButton.setText(self.loadOriginalText)
            self.jogWidget.RunButton.setEnabled(self.jogWidget.isFileLoaded and not self.jogWidget.busy)

    def jogRunButton(self):
        if self.paused:
            self.cancelPause()
        else:
            self.runFile()

    def jogLoadButton(self):
        if self.paused:
            self.doResume()
        else:
            self.loadFile()

    # don't need to generate the pause, this is called when the system is already paused
    def doPause(self, pauseFlag):
        if not pauseFlag:
            return
        self.setPaused(True)
        self.showJog()

    def doResume(self):
        self.jogWidget.stopJoggers()
        # wait until the jog commands still in the queue are done, then go back to the job
        self.worker.submit(lambda: self.grblWriter.wait_idle(30), on_done=self._resumeRun, on_error=self.grblError)

    def _resumeRun(self, _):
        self.setPaused(False)
        self.showRun()
        self.runWidget.resume()

    def cancelPause(self):
        self.setPaused(False)
        self.runWidget.cancelPause()  # stops the job -> runStopped

    # ---------------------------------------------------------------- file loading

    def exitRequest(self):
        response = QMessageBox.question(self, "Question", "Do you really want to exit?",
                                        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if response == QMessageBox.StandardButton.Yes:
            self.close()

    # function called when the jog widget wants to select a file: activate the fileListWidget
    def loadFile(self):
        self.showFileList()

    # we get here from the listWidget: activate the jogwidget and load the file
    def fileSelected(self, filename):
        self.showJog()
        self.jogWidget.loadFile(filename)

    # reactivate jogWidget without changing anything
    def cancelFileSelected(self, filename):
        self.showJog()

    # ---------------------------------------------------------------- job

    def runFile(self):
        if not self.jogWidget.isFileLoaded or self.jogWidget.busy:
            self.jogWidget.startJoggers()  # the run was refused: the joggers were stopped by the run button
            return
        # the job starts when the queued jog commands are done and the machine is idle
        self.worker.submit(lambda: self.grblWriter.wait_idle(30), on_done=self._startRun, on_error=self.grblError)

    def _startRun(self, _):
        self.showRun()
        jw = self.jogWidget
        self.runWidget.runGCode(jw.file, jw.gcode, jw.times, jw.totalTime, jw.bBox)

    def runEnd(self):
        self.showJog()

    def runStopped(self):
        # the job was stopped with a soft reset: Grbl must be reconnected (and probably unlocked)
        self.setPaused(False)
        self.connectGrbl("Machine stopped. Reconnecting...")

    # ---------------------------------------------------------------- exit

    def closeEvent(self, event):
        self.closing = True
        self._stopAllInput()
        if self.runWidget.runner is not None and self.runWidget.runner.isRunning():
            self.runWidget.runner.stop()
        self.grblWriter.emergency_stop() if self.runWidget.running else self.grblWriter.close()
        self.worker.shutdown()
        if self.runWidget.runner is not None:
            self.runWidget.runner.wait(3000)
        if self.jogWidget.loader is not None:
            self.jogWidget.loader.wait(3000)
        InputHub.shutdownAll()
        event.accept()


def main(argv=None):
    argv = list(sys.argv if argv is None else argv)
    parser = argparse.ArgumentParser(description="A convenient GUI for CNC control")
    parser.add_argument("-f", "--fullscreen", action="store_true", help="make app fullscreen")
    parser.add_argument("-d", "--dummy", action="store_true",
                        help="use an internal Grbl emulator instead of the serial connection (debug)")
    parser.add_argument("--dummy-version", default="1.1", choices=["1.1", "0.9"], help="Grbl version of the internal emulator")
    parser.add_argument("-p", "--port", default=None,
                        help="serial port (glob pattern), e.g. the link created by the Grbl emulator. Default: %s"
                             % pycnc_config.SERIAL_PATTERN)
    parser.add_argument("--joypad", default=None, metavar="NAME",
                        help="use the joypad whose device name contains NAME. Default: %s" % pycnc_config.JOY_IDENTIFIER)
    args, qtArgs = parser.parse_known_args(argv[1:])  # unknown arguments are passed to Qt (e.g. -platform linuxfb)

    if args.joypad:
        pycnc_config.JOY_IDENTIFIER = args.joypad

    if "INVOCATION_ID" in os.environ:
        # Started by systemd: without this, Qt (linuxfb) catches SIGTERM and exits with status 1. systemd takes it for a
        # crash and starts the login prompt instead (OnFailure), which cancels "systemctl restart". systemd also resets the
        # console, so Qt doesn't have to
        os.environ.setdefault("QT_QPA_NO_SIGNAL_HANDLER", "1")
    # the interface is designed in pixels for a 480x320 screen: don't let Qt scale it
    os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "0")
    os.environ.setdefault("QT_FONT_DPI", "96")

    app = QApplication(argv[:1] + qtArgs)
    style = QStyleFactory.create(pycnc_config.UI_STYLE)
    if style is not None:
        app.setStyle(style)

    if args.dummy:
        from emulator.grbl_core import GrblEmulator, EmulatorTransport
        emulator = GrblEmulator(version=args.dummy_version)
        emulator.start()
        grblWriter = GrblWriter("emulator:dummy", lambda path: EmulatorTransport(emulator))
    else:
        grblWriter = GrblWriter(args.port)

    window = MainWindow(grblWriter)
    if args.fullscreen:
        window.showFullScreen()
    else:
        window.show()

    window.start_app()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
