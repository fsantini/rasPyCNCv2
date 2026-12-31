# rasPyCNCController - wizard for the Raspberry Pi image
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

"""The graphical wizard of create_image.py. The settings and their checks are in settings.py, the work in builder.py"""

import copy
import os
import sys
import zoneinfo

from PySide6.QtCore import QLocale, QStandardPaths, Qt, QThread, QTimeZone, Signal
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
                               QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QSpinBox, QTabWidget,
                               QVBoxLayout, QWidget, QWizard, QWizardPage)

import pycnc_config
from pi_image import settings as st
from pi_image.builder import BuildError, Cancelled, build
from pi_image.joypad_setup import JoypadDialog
from pi_image.sd_card_dialog import WriteDialog


def passwordEdit():
    edit = QLineEdit()
    edit.setEchoMode(QLineEdit.EchoMode.Password)
    return edit


def combo(items, editable=False):
    """items: {value: label} or a list of values"""
    box = QComboBox()
    box.setEditable(editable)
    for value in items:
        box.addItem(items[value] if isinstance(items, dict) else value, value)
    return box


def select(box, value):
    index = box.findData(value)
    if index >= 0:
        box.setCurrentIndex(index)
    elif box.isEditable():
        box.setEditText(value)


def selected(box):
    return box.currentText().strip() if box.isEditable() else box.currentData()


def hint(text):
    label = QLabel(text)
    label.setWordWrap(True)
    return label


def fileRow(edit, button):
    row = QHBoxLayout()
    row.addWidget(edit)
    row.addWidget(button)
    return row


class SettingsPage(QWizardPage):
    """A page that shows and changes a part of the settings. The problems found by "check" are shown at the bottom"""

    title_ = ""
    subtitle = ""
    check = staticmethod(lambda s: [])

    def __init__(self, settings, parent=None):
        QWizardPage.__init__(self, parent)
        self.settings = settings
        self.setTitle(self.title_)
        self.setSubTitle(self.subtitle)
        self.content = QVBoxLayout(self)
        self.build()
        self.content.addStretch(1)
        self.errors = QLabel()
        self.errors.setWordWrap(True)
        self.errors.setStyleSheet("color: #c0392b")
        self.content.addWidget(self.errors)

    def build(self):
        raise NotImplementedError

    def load(self):
        """settings -> widgets"""

    def store(self):
        """widgets -> settings"""

    def extraErrors(self):
        return []

    def initializePage(self):
        self.errors.clear()

    def validatePage(self):
        self.store()
        errors = self.extraErrors() + type(self).check(self.settings)
        self.errors.setText("\n".join(errors))
        return not errors


class HardwarePage(SettingsPage):
    title_ = "Raspberry Pi and screen"
    subtitle = "Choose the hardware that will run rasPyCNC."
    check = staticmethod(st.checkScreen)

    def build(self):
        form = QFormLayout()
        self.model = combo({key: model.label for key, model in st.MODELS.items()})
        self.screen = combo({key: screen.label for key, screen in st.SCREENS.items()})
        self.rotated = QCheckBox("Turn the picture upside down")
        self.resolution = combo(st.RESOLUTIONS, editable=True)
        self.resolution.setToolTip('"auto" uses the resolution reported by the screen')
        form.addRow("Model", self.model)
        form.addRow("Screen", self.screen)
        form.addRow("", self.rotated)
        form.addRow("Resolution", self.resolution)
        self.content.addLayout(form)

        self.custom = QGroupBox("Lines for config.txt, from the instructions of the screen")
        layout = QVBoxLayout(self.custom)
        self.customConfig = QPlainTextEdit()
        self.customConfig.setPlaceholderText("dtoverlay=...")
        self.customConfig.setMaximumHeight(90)
        self.customOverlay = QLineEdit()
        self.customOverlay.setPlaceholderText("Overlay file of the manufacturer (.dtbo), if it needs one")
        browse = QPushButton("Browse...")
        browse.clicked.connect(self.browse)
        self.customCalibrate = QCheckBox("Calibrate the touchscreen at the first start")
        layout.addWidget(self.customConfig)
        layout.addLayout(fileRow(self.customOverlay, browse))
        layout.addWidget(self.customCalibrate)
        self.content.addWidget(self.custom)
        self.info = hint("")
        self.content.addWidget(self.info)
        self.screen.currentIndexChanged.connect(self.screenChanged)
        self.screenChanged()

    def browse(self):
        path = QFileDialog.getOpenFileName(self, "Overlay file", "", "Device tree overlays (*.dtbo)")[0]
        if path:
            self.customOverlay.setText(path)

    def screenChanged(self):
        key = selected(self.screen)
        screen = st.SCREENS[key]
        self.custom.setVisible(key == "custom")
        self.resolution.setEnabled(screen.size is None)
        self.rotated.setEnabled(screen.can_rotate)
        if not screen.can_rotate:
            self.rotated.setChecked(False)
        self.info.setText("This touchscreen is calibrated at the first start: tap the crosses shown on the screen."
                          if screen.calibrate else "")

    def load(self):
        s = self.settings
        select(self.model, s.model)
        select(self.screen, s.screen)
        self.rotated.setChecked(s.rotated)
        select(self.resolution, s.resolution)
        self.customConfig.setPlainText(s.custom_config)
        self.customOverlay.setText(s.custom_overlay)
        self.customCalibrate.setChecked(s.custom_calibrate)
        self.screenChanged()

    def store(self):
        s = self.settings
        s.model = selected(self.model)
        s.screen = selected(self.screen)
        s.rotated = self.rotated.isChecked()
        s.resolution = selected(self.resolution) if self.resolution.isEnabled() else "auto"
        s.custom_config = self.customConfig.toPlainText()
        s.custom_overlay = self.customOverlay.text().strip()
        s.custom_calibrate = self.customCalibrate.isChecked()


class SystemPage(SettingsPage):
    title_ = "User and system"
    subtitle = "This user runs rasPyCNC, can log in with SSH and can use sudo."
    check = staticmethod(st.checkSystem)

    def build(self):
        form = QFormLayout()
        self.username = QLineEdit()
        self.password = passwordEdit()
        self.password2 = passwordEdit()
        self.hostname = QLineEdit()
        self.timezone = combo(sorted(zoneinfo.available_timezones()), editable=True)
        self.keyboard = combo(["us", "gb", "ch", "de", "fr", "it", "es", "pt", "nl", "be", "dk", "no", "se", "fi", "pl"],
                              editable=True)
        self.ssh = QCheckBox("Allow remote access with SSH")
        self.sshKey = QLineEdit()
        self.sshKey.setPlaceholderText("Optional: ssh-ed25519 AAAA...")
        self.ssh.toggled.connect(self.sshKey.setEnabled)
        for label, widget in (("User name", self.username), ("Password", self.password),
                              ("Repeat the password", self.password2), ("Name on the network", self.hostname),
                              ("Time zone", self.timezone), ("Keyboard layout", self.keyboard), ("SSH", self.ssh),
                              ("SSH public key", self.sshKey)):
            form.addRow(label, widget)
        self.content.addLayout(form)

    def load(self):
        s = self.settings
        self.username.setText(s.username)
        self.password.setText(s.password)
        self.password2.setText(s.password)
        self.hostname.setText(s.hostname)
        select(self.timezone, s.timezone)
        select(self.keyboard, s.keyboard)
        self.ssh.setChecked(s.ssh)
        self.sshKey.setText(s.ssh_key)

    def store(self):
        s = self.settings
        s.username = self.username.text().strip()
        s.password = self.password.text()
        s.hostname = self.hostname.text().strip()
        s.timezone = selected(self.timezone)
        s.keyboard = selected(self.keyboard)
        s.ssh = self.ssh.isChecked()
        s.ssh_key = self.sshKey.text().strip()

    def extraErrors(self):
        return [] if self.password.text() == self.password2.text() else ["The two passwords are different"]


class NetworkPage(SettingsPage):
    title_ = "Network"
    subtitle = "The Raspberry Pi needs internet access at the first boot, to install the packages."
    check = staticmethod(st.checkNetwork)

    def build(self):
        self.wifi = QGroupBox("Use WiFi (otherwise, the network cable)")
        self.wifi.setCheckable(True)
        form = QFormLayout(self.wifi)
        self.ssid = QLineEdit()
        self.password = passwordEdit()
        self.password.setPlaceholderText("Empty for an open network")
        show = QCheckBox("Show the password")
        show.toggled.connect(lambda on: self.password.setEchoMode(
            QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password))
        self.country = combo("AT AU BE BR CA CH CN CZ DE DK ES FI FR GB GR HU IE IN IT JP NL NO NZ PL PT RO SE US".split(),
                             editable=True)
        self.country.setToolTip("Two-letter code: sets the radio channels that may be used")
        form.addRow("Network name (SSID)", self.ssid)
        form.addRow("Password (WPA2)", self.password)
        form.addRow("", show)
        form.addRow("Country", self.country)
        self.content.addWidget(self.wifi)

        address = QGroupBox("Address")
        form = QFormLayout(address)
        self.method = combo({False: "Automatic (DHCP)", True: "Static"})
        self.ip = QLineEdit()
        self.ip.setPlaceholderText("192.168.1.50/24")
        self.gateway = QLineEdit()
        self.gateway.setPlaceholderText("192.168.1.1")
        self.dns = QLineEdit()
        self.dns.setPlaceholderText("192.168.1.1")
        form.addRow("Configuration", self.method)
        form.addRow("IP address", self.ip)
        form.addRow("Gateway", self.gateway)
        form.addRow("DNS servers", self.dns)
        self.method.currentIndexChanged.connect(self.methodChanged)
        self.methodChanged()
        self.content.addWidget(address)

    def methodChanged(self):
        for widget in (self.ip, self.gateway, self.dns):
            widget.setEnabled(selected(self.method))

    def load(self):
        s = self.settings
        self.wifi.setChecked(s.wifi)
        self.ssid.setText(s.wifi_ssid)
        self.password.setText(s.wifi_password)
        select(self.country, s.wifi_country)
        select(self.method, s.static_ip)
        self.ip.setText(s.ip_address)
        self.gateway.setText(s.gateway)
        self.dns.setText(s.dns)

    def store(self):
        s = self.settings
        s.wifi = self.wifi.isChecked()
        s.wifi_ssid = self.ssid.text()
        s.wifi_password = self.password.text()
        s.wifi_country = selected(self.country).upper()
        s.static_ip = selected(self.method)
        s.ip_address = self.ip.text().strip()
        s.gateway = self.gateway.text().strip()
        s.dns = self.dns.text().strip()


class ShareDialog(QDialog):
    def __init__(self, share, parent=None):
        QDialog.__init__(self, parent)
        self.setWindowTitle("Remote folder")
        self.setMinimumWidth(460)
        form = QFormLayout(self)
        self.kind = combo({"smb": "Windows / Samba (SMB)", "nfs": "NFS"})
        self.source = QLineEdit(share.source)
        self.name = QLineEdit(share.name)
        self.name.setPlaceholderText("Shown in the file list as /media/remote/<name>")
        self.username = QLineEdit(share.username)
        self.username.setPlaceholderText("Empty: guest")
        self.password = passwordEdit()
        self.password.setText(share.password)
        self.domain = QLineEdit(share.domain)
        self.domain.setPlaceholderText("Usually empty")
        self.readOnly = QCheckBox("Read only")
        self.readOnly.setChecked(share.read_only)
        self.errors = QLabel()
        self.errors.setWordWrap(True)
        self.errors.setStyleSheet("color: #c0392b")
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        for label, widget in (("Type", self.kind), ("Address", self.source), ("Name", self.name),
                              ("User name", self.username), ("Password", self.password), ("Domain", self.domain),
                              ("", self.readOnly)):
            form.addRow(label, widget)
        form.addRow(self.errors)
        form.addRow(buttons)
        self.kind.currentIndexChanged.connect(self.kindChanged)
        select(self.kind, share.kind)
        self.kindChanged()

    def kindChanged(self):
        smb = selected(self.kind) == "smb"
        self.source.setPlaceholderText("//server/folder" if smb else "server:/folder")
        for widget in (self.username, self.password, self.domain):
            widget.setEnabled(smb)

    def share(self):
        smb = selected(self.kind) == "smb"
        return st.Share(kind=selected(self.kind), source=self.source.text().strip().replace("\\", "/"),
                        name=self.name.text().strip(), username=self.username.text().strip() if smb else "",
                        password=self.password.text() if smb else "", domain=self.domain.text().strip() if smb else "",
                        read_only=self.readOnly.isChecked())

    def accept(self):
        errors = st.checkShares(st.ImageSettings(shares=[self.share()]))
        self.errors.setText("\n".join(error.split(": ", 1)[1] for error in errors))
        if not errors:
            QDialog.accept(self)


class StoragePage(SettingsPage):
    title_ = "G-code files"
    subtitle = "Where rasPyCNC finds the files. All these places appear in its file list."
    check = staticmethod(st.checkShares)

    def build(self):
        self.usbWritable = QCheckBox("Allow writing to USB sticks")
        usb = QGroupBox("USB sticks")
        layout = QVBoxLayout(usb)
        layout.addWidget(hint("USB sticks are mounted automatically when they are plugged in. If they are read-only, "
                              "they can be unplugged at any time without damage."))
        layout.addWidget(self.usbWritable)
        self.content.addWidget(usb)

        remote = QGroupBox("Remote folders to mount at startup")
        layout = QHBoxLayout(remote)
        self.list = QListWidget()
        self.list.setMaximumHeight(130)
        self.list.itemDoubleClicked.connect(lambda item: self.edit())
        layout.addWidget(self.list)
        buttons = QVBoxLayout()
        for text, slot in (("Add...", self.add), ("Edit...", self.edit), ("Remove", self.remove)):
            button = QPushButton(text)
            button.clicked.connect(slot)
            buttons.addWidget(button)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        self.content.addWidget(remote)
        self.content.addWidget(hint('With SSH, files can also be copied to the folder "gcode" of the user.'))

    def refresh(self):
        self.list.clear()
        for share in self.settings.shares:
            self.list.addItem("%s   (%s%s)" % (share.name, share.source, ", read only" if share.read_only else ""))

    def add(self):
        dialog = ShareDialog(st.Share(), self)
        if dialog.exec():
            self.settings.shares.append(dialog.share())
            self.refresh()

    def edit(self):
        row = self.list.currentRow()
        if row >= 0:
            dialog = ShareDialog(self.settings.shares[row], self)
            if dialog.exec():
                self.settings.shares[row] = dialog.share()
                self.refresh()

    def remove(self):
        row = self.list.currentRow()
        if row >= 0:
            del self.settings.shares[row]
            self.refresh()

    def load(self):
        self.usbWritable.setChecked(self.settings.usb_writable)
        self.refresh()

    def store(self):
        self.settings.usb_writable = self.usbWritable.isChecked()


class RaspycncPage(SettingsPage):
    title_ = "rasPyCNC"
    subtitle = "Settings of the program. They can be changed later in /etc/raspycnc/config.json."
    check = staticmethod(st.checkRaspycnc)

    def build(self):
        tabs = QTabWidget()
        self.widgets = {}
        forms = {}
        for option in st.OPTIONS:
            if option.group not in forms:
                page = QWidget()
                forms[option.group] = QFormLayout(page)
                tabs.addTab(page, option.group)
            default = getattr(pycnc_config, option.name)
            if isinstance(default, bool):
                widget = QCheckBox(option.label)
                forms[option.group].addRow(widget)
            else:
                if isinstance(default, str):
                    widget = combo(list(option.choices), editable=True) if option.choices else QLineEdit()
                else:
                    widget = QDoubleSpinBox() if isinstance(default, float) else QSpinBox()
                    widget.setRange(option.minimum, option.maximum)
                    if isinstance(default, float):
                        widget.setSingleStep(0.05 if option.maximum <= 1 else 1)
                    widget.setSuffix(" " + option.unit if option.unit else "")
                forms[option.group].addRow(option.label, widget)
            self.widgets[option.name] = widget
        self.content.addWidget(tabs)
        self.joypad = {}  # the settings in st.JOYPAD_SETTINGS, if the joypad was set up
        self.joypadStatus = hint("")
        setup = QPushButton("Set up the joypad...")
        setup.setToolTip("Connect the joypad to this computer, and press its buttons when asked")
        setup.clicked.connect(self.setupJoypad)
        self.joypadReset = QPushButton("Use the standard buttons")
        self.joypadReset.clicked.connect(lambda: self.setJoypad({}))
        row = QHBoxLayout()
        row.addWidget(setup)
        row.addWidget(self.joypadReset)
        row.addStretch(1)
        forms["Input devices"].addRow(row)
        forms["Input devices"].addRow(self.joypadStatus)
        form = QFormLayout()
        self.onExit = combo(st.ON_EXIT)
        form.addRow("When the program is closed", self.onExit)
        self.content.addLayout(form)

    def setupJoypad(self):
        dialog = JoypadDialog(self)
        if dialog.exec():
            self.useJoypad(dialog.result_)

    def useJoypad(self, result):
        self.widgets["JOY_IDENTIFIER"].setText(result["JOY_IDENTIFIER"])
        self.widgets["JOG_JOYPAD_ENABLED"].setChecked(True)
        self.setJoypad({name: result[name] for name in st.JOYPAD_SETTINGS})

    def setJoypad(self, joypad):
        self.joypad = joypad
        self.joypadReset.setEnabled(bool(joypad))
        self.joypadStatus.setText("The buttons of your joypad are stored." if joypad else
                                  "The standard buttons are used: they may be wrong for your joypad.")

    def load(self):
        self.setJoypad({name: value for name, value in self.settings.raspycnc.items() if name in st.JOYPAD_SETTINGS})
        for name, widget in self.widgets.items():
            value = self.settings.raspycnc.get(name, getattr(pycnc_config, name))
            if isinstance(widget, QCheckBox):
                widget.setChecked(value)
            elif isinstance(widget, QComboBox):
                select(widget, value)
            elif isinstance(widget, QLineEdit):
                widget.setText(value)
            else:
                widget.setValue(value)
        select(self.onExit, self.settings.on_exit)

    def store(self):
        values = dict(self.joypad)
        for name, widget in self.widgets.items():
            if isinstance(widget, QCheckBox):
                value = widget.isChecked()
            elif isinstance(widget, QComboBox):
                value = selected(widget)
            elif isinstance(widget, QLineEdit):
                value = widget.text().strip()
            else:
                value = widget.value()
            if value != getattr(pycnc_config, name):
                values[name] = value
        self.settings.raspycnc = values
        self.settings.on_exit = selected(self.onExit)


class BuildThread(QThread):
    progress = Signal(str, float)  # the fraction is negative if not known
    failed = Signal(str)
    succeeded = Signal()

    def __init__(self, settings, output, parent=None):
        QThread.__init__(self, parent)
        self.settings = copy.deepcopy(settings)
        self.output = output

    def run(self):
        try:
            build(self.settings, self.output,
                  lambda text, fraction: self.progress.emit(text, -1.0 if fraction is None else fraction),
                  self.isInterruptionRequested)
        except Cancelled:
            self.failed.emit("")
        except BuildError as e:
            self.failed.emit(str(e))
        except Exception as e:  # don't leave the wizard waiting forever
            self.failed.emit("%s: %s" % (type(e).__name__, e))
        else:
            self.succeeded.emit()


class CreatePage(SettingsPage):
    title_ = "Create the image"
    subtitle = "The result is a file to write to an SD card."

    def build(self):
        self.thread_ = None
        self.done_ = False
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        self.content.addWidget(self.summary)
        folder = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation)
        self.output = QLineEdit(os.path.join(folder or os.path.expanduser("~"), "raspycnc.img"))
        self.browseButton = QPushButton("Browse...")
        self.browseButton.clicked.connect(self.browse)
        self.content.addWidget(QLabel("Image file"))
        self.content.addLayout(fileRow(self.output, self.browseButton))
        row = QHBoxLayout()
        self.createButton = QPushButton("Create the image")
        self.createButton.clicked.connect(self.create_)
        self.cancelButton = QPushButton("Stop")
        self.cancelButton.setEnabled(False)
        self.cancelButton.clicked.connect(self.stop)
        self.saveButton = QPushButton("Save the settings...")
        self.saveButton.setToolTip("To create the same image again. The passwords are not saved")
        self.saveButton.clicked.connect(self.save)
        self.writeButton = QPushButton("Write to an SD card...")
        self.writeButton.setEnabled(False)
        self.writeButton.clicked.connect(self.write)
        self.created = None  # path of the image
        for button in (self.createButton, self.cancelButton, self.saveButton, self.writeButton):
            row.addWidget(button)
        row.addStretch(1)
        self.content.addLayout(row)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.content.addWidget(self.bar)
        self.content.addWidget(self.status)

    def initializePage(self):
        s = self.settings
        changed = sorted(name for name in s.raspycnc if name not in st.JOYPAD_SETTINGS)
        if len(changed) < len(s.raspycnc):
            changed.append("buttons of the joypad")
        lines = [st.MODELS[s.model].label + ", " + st.SCREENS[s.screen].label,
                 "User %s on %s, SSH %s" % (s.username, s.hostname, "on" if s.ssh else "off"),
                 ("WiFi " + s.wifi_ssid if s.wifi else "Network cable") + ", " +
                 ("address " + s.ip_address if s.static_ip else "automatic address (DHCP)"),
                 "Remote folders: " + (", ".join(share.name for share in s.shares) or "none"),
                 "Changed rasPyCNC settings: " + (", ".join(changed) or "none")]
        self.summary.setText("\n".join(lines))
        self.done_ = False
        self.writeButton.setEnabled(False)
        self.bar.setValue(0)
        self.status.setText("The DietPi image (about 200 MB) is downloaded the first time.")

    def browse(self):
        path = QFileDialog.getSaveFileName(self, "Image file", self.output.text(), "Images (*.img)",
                                           options=QFileDialog.Option.DontConfirmOverwrite)[0]
        if path:
            self.output.setText(path if path.endswith(".img") else path + ".img")

    def save(self):
        path = QFileDialog.getSaveFileName(self, "Save the settings", "raspycnc-image.json", "Settings (*.json)")[0]
        if path:
            try:
                self.settings.save(path)
            except OSError as e:
                QMessageBox.warning(self, "Save the settings", str(e))

    def create_(self):
        path = self.output.text().strip()
        if not path:
            return
        if os.path.exists(path) and not os.path.isfile(path):  # e.g. /dev/sda
            QMessageBox.warning(self, "Create the image", "%s is not a file" % path)
            return
        if os.path.exists(path) and QMessageBox.question(
                self, "Create the image", "%s already exists. Replace it?" % path) != QMessageBox.StandardButton.Yes:
            return
        self.setRunning(True)
        self.done_ = False
        self.created = path
        self.thread_ = BuildThread(self.settings, path, self)
        self.thread_.progress.connect(self.showProgress)
        self.thread_.failed.connect(self.buildFailed)
        self.thread_.succeeded.connect(self.buildDone)
        self.thread_.start()

    def setRunning(self, running):
        for widget in (self.createButton, self.saveButton, self.output, self.browseButton):
            widget.setEnabled(not running)
        self.cancelButton.setEnabled(running)
        self.writeButton.setEnabled(False)
        self.wizard().button(QWizard.WizardButton.BackButton).setEnabled(not running)

    def write(self):
        WriteDialog(self.created, self).exec()

    def stop(self):
        if self.thread_ is not None:
            self.thread_.requestInterruption()

    def shutdown(self):
        if self.thread_ is not None and self.thread_.isRunning():
            self.stop()
            self.thread_.wait()

    def showProgress(self, text, fraction):
        self.status.setText(text + "...")
        self.bar.setRange(0, 0 if fraction < 0 else 100)
        if fraction >= 0:
            self.bar.setValue(int(fraction * 100))

    def buildFailed(self, message):
        self.setRunning(False)
        self.bar.setRange(0, 100)
        self.bar.setValue(0)
        self.status.setText("Stopped." if not message else "The image was not created. " + message)

    def buildDone(self):
        self.setRunning(False)
        self.bar.setRange(0, 100)
        self.bar.setValue(100)
        self.done_ = True
        self.writeButton.setEnabled(True)
        self.completeChanged.emit()
        self.status.setText(
            "Done. Now write it to an SD card, with the button above or e.g. with Raspberry Pi Imager (choose \"Use "
            "custom\" and don't apply its customization). At the first boot, the Raspberry Pi installs everything from the internet, which can take a "
            "while, and restarts by itself. Then rasPyCNC starts.\n"
            "The image contains your WiFi key and passwords: don't share it.")

    def isComplete(self):
        return self.done_


class ImageWizard(QWizard):
    PAGES = (HardwarePage, SystemPage, NetworkPage, StoragePage, RaspycncPage, CreatePage)

    def __init__(self, settings=None, parent=None):
        QWizard.__init__(self, parent)
        self.setWindowTitle("rasPyCNC - Raspberry Pi image")
        self.setWizardStyle(QWizard.WizardStyle.ModernStyle)
        self.setOption(QWizard.WizardOption.NoBackButtonOnStartPage)
        self.setOption(QWizard.WizardOption.IndependentPages)  # going back keeps what was entered
        self.setOption(QWizard.WizardOption.HaveCustomButton1)
        self.setButtonText(QWizard.WizardButton.CustomButton1, "Open settings...")
        self.customButtonClicked.connect(self.openSettings)
        self.settings = settings or defaultSettings()
        self.pages_ = [page(self.settings) for page in self.PAGES]
        for page in self.pages_:
            self.addPage(page)
            page.load()
        self.currentIdChanged.connect(
            lambda n: self.button(QWizard.WizardButton.CustomButton1).setVisible(n == self.startId()))
        self.resize(720, 620)

    def initializePage(self, pageId):
        self.page(pageId).initializePage()

    def openSettings(self, _=0):
        path = QFileDialog.getOpenFileName(self, "Open settings", "", "Settings (*.json)")[0]
        if path:
            try:
                self.replaceSettings(st.ImageSettings.load(path))
            except (OSError, ValueError, TypeError, AttributeError) as e:
                QMessageBox.warning(self, "Open settings", "%s can't be used: %s" % (path, e))

    def replaceSettings(self, settings):
        self.settings = settings
        for page in self.pages_:
            page.settings = settings
            page.load()

    def done(self, result):
        self.pages_[-1].shutdown()
        QWizard.done(self, result)


def defaultSettings():
    """The time zone and the country of this computer are good guesses"""
    s = st.ImageSettings()
    zone = bytes(QTimeZone.systemTimeZoneId().data()).decode()
    if zone in zoneinfo.available_timezones():
        s.timezone = zone
    country = QLocale.territoryToCode(QLocale.system().territory())
    if len(country) == 2 and country.isalpha():
        s.wifi_country = country
    return s


def runWizard(config=None):
    app = QApplication(sys.argv[:1])
    settings = None
    if config:
        try:
            settings = st.ImageSettings.load(config)
        except (OSError, ValueError, TypeError) as e:
            print("Error: %s: %s" % (config, e), file=sys.stderr)
            return 1
    wizard = ImageWizard(settings)
    wizard.show()
    return app.exec()
