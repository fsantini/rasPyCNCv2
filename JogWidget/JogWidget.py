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

import os.path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QMessageBox, QProgressDialog, QWidget

import pycnc_config
from Joggers.JoyJogThread import JoyJogThread
from Joggers.KeyboardJogger import KeyboardJogger
from Joggers.ShuttleJogger import ShuttleJogger
from JogWidget.jogWidget_ui import Ui_joyWidget
from gcode.GCodeLoader import GCodeLoader
from gcode.GCodeRunner import truncateGCode
from gcode.GrblWriter import showGrblErrorMessageBox
from gcode.JogHelper import JogHelper, JogHelper1_1
from paths import imagePath
from string_format import config_string_format


class JogWidget(Ui_joyWidget, QWidget):

    run_event = Signal()
    load_event = Signal()
    error_event = Signal(object)
    _check_progress = Signal(int)  # emitted by the worker thread during gcode checking

    def __init__(self, worker, parent=None):
        QWidget.__init__(self, parent)
        self.setupUi(self)
        self.exitButton.setIcon(QIcon(imagePath('x_btn.png')))
        self.worker = worker

        # convert placeholders into config values for the widgets
        self.RunButton.setText(config_string_format(self.RunButton.text()))
        self.LoadButton.setText(config_string_format(self.LoadButton.text()))
        self.label.setText(config_string_format(self.label.text()))
        self.posGroupTitle = self.posGroup.title()

        self.RunButton.clicked.connect(self.runEvent)
        self.LoadButton.clicked.connect(self.loadEvent)

        if pycnc_config.ENABLE_PROBING:
            self.ZProbeButton.clicked.connect(self.zProbeEvent)
            self.GridProbeButton.clicked.connect(self.gridProbeEvent)
            self.BacklashButton.clicked.connect(self.backlashEvent)
        else:
            self.ZProbeButton.setVisible(False)
            self.GridProbeButton.setVisible(False)
            self.BacklashButton.setVisible(False)

        self.grblWriter = None
        self.grblVersion = 0
        self.jogHelper = JogHelper(worker)
        self.jogHelper.error_event.connect(self.jogError)
        self.busy = False
        self.joggersActive = False
        self.loader = None
        self.file = None
        self.gcode = None
        self.times = None
        self.totalTime = None
        self.bBox = None
        self.checkProgress = None
        self._check_progress.connect(self._updateCheckProgress)
        self.setPosition([0, 0, 0])
        self.disableControls()
        self.isFileLoaded = False
        self.joggers = []

        if pycnc_config.JOG_JOYPAD_ENABLED:
            self.joyJog = JoyJogThread(self)
            self.installJogger(self.joyJog)

        if pycnc_config.JOG_KEYBOARD_ENABLED:
            self.keyJog = KeyboardJogger(self)
            self.installJogger(self.keyJog)

        if pycnc_config.JOG_SHUTTLE_ENABLED:
            self.shuttleJog = ShuttleJogger(self)
            self.installJogger(self.shuttleJog)

    # ---------------------------------------------------------------- busy state (long operations in the worker)

    def setBusy(self, busy, message=None):
        self.busy = busy
        self.LoadButton.setEnabled(not busy)
        self.RunButton.setEnabled(not busy and self.isFileLoaded)
        self.ZProbeButton.setEnabled(not busy)
        self.BacklashButton.setEnabled(not busy)
        self.GridProbeButton.setEnabled(not busy and self.isFileLoaded)
        self.exitButton.setEnabled(not busy)
        if busy:
            self.posGroup.setTitle("%s - %s" % (self.posGroupTitle, message or "Busy..."))
            self._pauseJoggers()
        else:
            self.posGroup.setTitle(self.posGroupTitle)
            self._resumeJoggers()

    def runTask(self, message, fn, on_done=None):
        """Runs a blocking grbl operation in the worker thread, disabling the controls meanwhile"""
        self.setBusy(True, message)

        def done(result):
            self.setBusy(False)
            if on_done is not None:
                on_done(result)

        def failed(e):
            self.setBusy(False)
            self.error_event.emit(e)

        self.worker.submit(fn, on_done=done, on_error=failed)

    def jogError(self, e):
        self.error_event.emit(e)

    # ---------------------------------------------------------------- probing

    def probeWarning(self):
        res = QMessageBox.warning(self, "Probe warning", "Are you at a safe Z?",
                                  QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if res != QMessageBox.StandardButton.Yes:
            return False

        res = QMessageBox.warning(self, "Probe warning", "Is the probe connected?",
                                  QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        return res == QMessageBox.StandardButton.Yes

    def probeFailed(self):
        res = QMessageBox.warning(self, "Error probing", "Error probing!\nUnlock the machine ($X)?",
                                  QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if res == QMessageBox.StandardButton.Yes:
            grbl = self.grblWriter
            self.runTask("Unlocking...", lambda: (grbl.unlock(), grbl.update_position()))

    def zProbeEvent(self):
        if not self.grblWriter or self.busy: return
        if not self.probeWarning():
            return
        grbl = self.grblWriter

        def probe():
            currentZ = grbl.probe_z_offset()
            if currentZ is not None:
                # go back to the starting height. Wait for the end of the move before reading the position
                grbl.do_command("G0 Z%.4f" % -currentZ, wait=True)
                grbl.update_position()
            return currentZ

        def done(currentZ):
            if currentZ is None:
                self.probeFailed()

        self.runTask("Probing...", probe, done)

    def gridProbeEvent(self):
        if not self.grblWriter or self.busy: return

        if self.grblWriter.zCompensation is not None:
            self.grblWriter.compensate_z(False)
            self.grblWriter.zCompensation = None
            self.GridProbeButton.setText("Grid Probe")
            return

        if not self.probeWarning(): return
        grbl = self.grblWriter
        bBox = self.bBox

        def probe():
            res = grbl.probe_grid((bBox[0][0], bBox[1][0]), (bBox[0][1], bBox[1][1]), pycnc_config.PROBING_SPACING)
            grbl.update_position()
            return res

        def done(res):
            if not res:
                self.probeFailed()
                return
            self.grblWriter.compensate_z(True)
            self.GridProbeButton.setText("Clear Grid")

        self.runTask("Grid probing...", probe, done)

    def backlashEvent(self):
        if not self.grblWriter or self.busy: return
        if not self.probeWarning(): return
        grbl = self.grblWriter

        def done(result):
            if result is None:
                self.probeFailed()
                return
            QMessageBox.information(
                self, "Z backlash",
                "Average backlash: %.3f mm\n\nDown to up: min %.3f, max %.3f mm\nUp to down: min %.3f, max %.3f mm"
                % (result.average, min(result.up), max(result.up), min(result.down), max(result.down)))

        self.runTask("Z backlash...", grbl.measure_z_backlash, done)

    # ---------------------------------------------------------------- joggers

    def installJogger(self, jogger):
        jogger.install(self)
        jogger.exit_event.connect(self.joyExitEvent)
        jogger.relative_move_event.connect(self.relativeMove)
        jogger.continuous_move_event.connect(self.continuousMove)
        jogger.absolute_move_event.connect(self.absoluteMove)
        jogger.home_update_event.connect(self.homeUpdate)
        self.joggers.append(jogger)

    def relativeMove(self, xyz, feed):
        if self.busy: return
        if feed is not None and feed <= 0: feed = None
        self.jogHelper.relative_move(xyz, feed)

    def continuousMove(self, xyz, feed):
        if self.busy and any(v != 0 for v in xyz): return
        self.jogHelper.continuous_move(xyz, feed)

    def absoluteMove(self, xyz, feed):
        if self.busy: return
        if feed is not None and feed <= 0: feed = None
        self.jogHelper.absolute_move(xyz, feed)

    def homeUpdate(self, xyz):
        if self.busy: return
        self.jogHelper.home_update(xyz)

    def startJoggers(self):
        self.joggersActive = True
        if not self.busy:
            self._resumeJoggers()

    def stopJoggers(self):
        self.joggersActive = False
        self._pauseJoggers()

    def _resumeJoggers(self):
        if self.joggersActive:
            for jogger in self.joggers:
                jogger.start()

    def _pauseJoggers(self):
        for jogger in self.joggers:
            jogger.stop()

    def setGrbl(self, grblWriter):
        self.grblWriter = grblWriter
        self.grblWriter.position_updated.connect(self.setPosition)
        self.setPosition(self.grblWriter.analyzer.getPosition())
        self.grblVersion = grblWriter.config.get('Major', 0)

        if self.grblVersion >= 1:
            self.jogHelper = JogHelper1_1(self.worker)
            self.jogHelper.error_event.connect(self.jogError)

        self.jogHelper.setGrbl(self.grblWriter)

    # ---------------------------------------------------------------- file loading and checking

    def fileLoaded(self):
        loader = self.loader
        if loader is None or loader.file != self.file:
            return
        self.isFileLoaded = True
        self.gcode = loader.gcode
        self.times = loader.times
        self.totalTime = loader.totalTime
        self.bBox = loader.bBox
        self.setBBox(loader.bBox)
        self.setEstTime(self.totalTime)
        self.RunButton.setEnabled(not self.busy)
        self.BBOxGroup.setEnabled(True)
        self.estTimeGroup.setEnabled(True)
        self.fileLabel.setText(os.path.basename(loader.file))
        self.fileLabel.setStyleSheet('')
        self.GridProbeButton.setEnabled(not self.busy)
        if pycnc_config.CHECK_GCODE:
            self.checkGCode()

    def checkGCode(self):
        if 'raspycnc checked' in self.gcode[-1].lower():
            # file was already checked
            return
        res = QMessageBox.question(self, "Check GCode", "GCode file was never checked. Run it in check mode?",
                                   QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if res != QMessageBox.StandardButton.Yes:
            return

        self.checkProgress = QProgressDialog("GCode checking in progress...", "Cancel", 0, len(self.gcode), self)
        self.checkProgress.setWindowModality(Qt.WindowModality.WindowModal)
        self.checkProgress.setMinimumDuration(0)
        self.checkCanceled = False
        self.checkProgress.canceled.connect(self._cancelCheck)
        self.checkProgress.show()
        self.setBusy(True, "Checking...")
        self._checkFrom(0)

    def _cancelCheck(self):
        self.checkCanceled = True

    def _updateCheckProgress(self, lnum):
        if self.checkProgress is not None:
            self.checkProgress.setValue(lnum)

    def _checkFrom(self, startLine):
        grbl = self.grblWriter
        gcode = self.gcode

        def check():
            for lnum in range(startLine, len(gcode)):
                if self.checkCanceled:
                    return 'canceled', lnum, None
                ok, err = grbl.check_gcode_line(truncateGCode(gcode[lnum]))
                if not ok:
                    return 'error', lnum, err
                if lnum % 20 == 0:
                    self._check_progress.emit(lnum)
            return 'ok', len(gcode), None

        def failed(e):
            self._finishCheck('failed', 0, e)

        self.worker.submit(check, on_done=self._checkResult, on_error=failed)

    def _checkResult(self, result):
        status, lnum, err = result
        if status == 'error':
            if showGrblErrorMessageBox(self, lnum, self.gcode[lnum], err):
                self._checkFrom(lnum + 1)  # ignore the error and continue
                return
        self._finishCheck(status, lnum, err)

    def _finishCheck(self, status, lnum, err):
        if self.checkProgress is not None:
            self.checkProgress.close()
            self.checkProgress = None
        grbl = self.grblWriter

        def done(_):
            self.setBusy(False)
            if status == 'ok':
                try:
                    with open(self.file, 'a') as f:
                        f.write('\n(raspycnc checked)\n')
                except OSError as e:
                    print("Cannot mark the file as checked:", e)
                QMessageBox.information(self, "GCode checked", "All OK")
            elif status == 'canceled':
                QMessageBox.warning(self, "Operation canceled", "Checking was canceled")
            elif status == 'failed':
                self.error_event.emit(err)
            else:
                QMessageBox.critical(self, "GCode error", "Error in GCode")
                self.fileLabel.setStyleSheet('background-color: red;')

        def failed(e):
            self.setBusy(False)
            self.error_event.emit(e)

        if status == 'failed':
            done(None)
            return
        self.worker.submit(lambda: grbl.set_check_mode(False), on_done=done, on_error=failed)  # get out of check mode

    def loadError(self, err):
        self.fileLabel.setText("Error loading: %s" % err)

    def loadFile(self, filename):
        self.file = filename
        self.isFileLoaded = False
        self.disableControls()
        if self.loader is not None:
            self.loader.wait()  # never delete a running thread
        self.loader = GCodeLoader(self)
        self.loader.g0_feed = self.grblWriter.g0_feed if self.grblWriter else pycnc_config.G0_FEED
        self.loader.load_finished.connect(self.fileLoaded)
        self.loader.load_error.connect(self.loadError)
        self.loader.load(filename)
        self.fileLabel.setText("Loading...")

    def displayError(self, err):
        if self.isFileLoaded:
            self.fileLabel.setText("Error: %s (%s)" % (err, self.file))
        else:
            self.fileLabel.setText("Error: %s" % err)

    def disableControls(self):
        self.RunButton.setEnabled(False)
        self.BBOxGroup.setEnabled(False)
        self.estTimeGroup.setEnabled(False)
        self.setBBox(None)
        self.setEstTime(None)
        self.GridProbeButton.setEnabled(False)

    def setBBox(self, BBox):
        if BBox is None:
            for txt in (self.xMaxBBoxTxt, self.yMaxBBoxTxt, self.zMaxBBoxTxt,
                        self.xMinBBoxTxt, self.yMinBBoxTxt, self.zMinBBoxTxt):
                txt.setText("")
            return

        self.xMinBBoxTxt.setText("%.1f" % BBox[0][0])
        self.yMinBBoxTxt.setText("%.1f" % BBox[0][1])
        self.zMinBBoxTxt.setText("%.1f" % BBox[0][2])

        self.xMaxBBoxTxt.setText("%.1f" % BBox[1][0])
        self.yMaxBBoxTxt.setText("%.1f" % BBox[1][1])
        self.zMaxBBoxTxt.setText("%.1f" % BBox[1][2])

    def setEstTime(self, timeSec):
        if timeSec is None:
            timeSec = 0
        hours = int(timeSec / 3600)
        mins = int((timeSec - hours * 3600) / 60)
        secs = timeSec - hours * 3600 - mins * 60

        self.estTimeTxt.setText("%02d:%02d:%02d" % (hours, mins, secs))

    def setPosition(self, posXYZ):
        self.xPosTxt.setText("%.1f" % posXYZ[0])
        self.yPosTxt.setText("%.1f" % posXYZ[1])
        self.zPosTxt.setText("%.1f" % posXYZ[2])

    def runEvent(self):
        self.stopJoggers()
        self.run_event.emit()

    def loadEvent(self):
        self.stopJoggers()
        self.load_event.emit()

    def joyExitEvent(self, exitCondition):
        if exitCondition:
            # Run was pressed
            if self.RunButton.isEnabled():
                self.runEvent()
        else:
            if self.LoadButton.isEnabled():
                self.loadEvent()
