# rasPyCNCController - window that writes the image to an SD card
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

"""The graphical version of write_sd_card.py, opened by the wizard when the image is ready"""

import os

from PySide6.QtCore import QThread, QTimer, Signal
from PySide6.QtWidgets import (QComboBox, QDialog, QHBoxLayout, QLabel, QMessageBox, QProgressBar, QPushButton,
                               QVBoxLayout)

import write_sd_card as sd


class WriteThread(QThread):
    progress = Signal(str, float)
    finished_ = Signal(str)  # empty, or what went wrong

    def __init__(self, image, card, parent=None):
        QThread.__init__(self, parent)
        self.image = image
        self.card = card

    def run(self):
        try:
            sd.writeImage(self.image, self.card, self.progress.emit, self.isInterruptionRequested, graphical=True)
        except Exception as e:  # don't leave the window waiting forever
            self.finished_.emit(str(e) or type(e).__name__)
        else:
            self.finished_.emit("")


class WriteDialog(QDialog):
    def __init__(self, image, parent=None):
        QDialog.__init__(self, parent)
        self.setWindowTitle("Write to an SD card")
        self.setMinimumWidth(560)
        self.image = image
        self.cards = None
        self.thread_ = None
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Image: " + os.path.basename(image)))
        self.device = QComboBox()
        self.device.currentIndexChanged.connect(self.updateButtons)
        layout.addWidget(self.device)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        layout.addWidget(self.bar)
        self.status = QLabel("All the data on the card will be lost. You will be asked for the administrator password.")
        self.status.setWordWrap(True)
        self.status.setMinimumHeight(self.status.fontMetrics().height() * 3)
        layout.addWidget(self.status)
        row = QHBoxLayout()
        self.writeButton = QPushButton("Write")
        self.writeButton.setAutoDefault(False)
        self.writeButton.clicked.connect(self.write)
        self.closeButton = QPushButton("Close")
        self.closeButton.clicked.connect(self.reject)
        row.addStretch(1)
        row.addWidget(self.writeButton)
        row.addWidget(self.closeButton)
        layout.addLayout(row)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(2000)
        self.refresh()

    def running(self):
        return self.thread_ is not None

    def refresh(self):
        if self.running():
            return
        try:
            cards = sd.listCards()
        except sd.WriteError as e:
            cards = []
            self.status.setText(str(e))
        if cards == self.cards:
            return
        selected = self.device.currentData()
        self.cards = cards
        self.device.clear()
        if len(cards) != 1:  # with more cards, the user must choose
            self.device.addItem("Choose the card" if cards else "Insert the SD card", None)
        for card in cards:
            self.device.addItem(str(card), card)
            if selected is not None and card.identity == selected.identity:
                self.device.setCurrentIndex(self.device.count() - 1)
        self.updateButtons()

    def updateButtons(self):
        self.device.setEnabled(not self.running())
        self.writeButton.setEnabled(not self.running() and self.device.currentData() is not None)
        self.closeButton.setText("Stop" if self.running() else "Close")

    def write(self):
        card = self.device.currentData()
        if QMessageBox.warning(self, "Write to an SD card", "All the data on this disk will be lost:\n\n%s\n\nContinue?" % card,
                               QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                               QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        self.thread_ = WriteThread(self.image, card, self)
        self.thread_.progress.connect(self.showProgress)
        self.thread_.finished_.connect(self.writeFinished)
        self.updateButtons()
        self.thread_.start()

    def showProgress(self, phase, fraction):
        self.bar.setRange(0, 0 if phase == "wait" else 100)
        if phase != "wait":
            self.bar.setValue(int(fraction * 100))
        self.status.setText(sd.PHASES[phase] + "...")

    def writeFinished(self, error):
        self.thread_.wait()
        self.thread_ = None
        self.closeButton.setEnabled(True)
        self.bar.setRange(0, 100)
        self.bar.setValue(0 if error else 100)
        self.status.setText(error or "Done: the card was written and checked. Put it in the Raspberry Pi, and switch it on.")
        self.updateButtons()

    def reject(self):
        """Also called when the window is closed. While writing, it stops, and the window stays open to say so"""
        if self.running():
            self.closeButton.setEnabled(False)
            self.status.setText("Stopping...")
            self.thread_.requestInterruption()
            return
        self.timer.stop()
        QDialog.reject(self)
