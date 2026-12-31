# rasPyCNCController - settings of the Raspberry Pi image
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

"""
What can be chosen for the Raspberry Pi image: the models and screens supported, the settings, and their validation.
No Qt here: used by the wizard, the command line and the tests.
"""

import dataclasses
import ipaddress
import json
import os
import re
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Model:
    label: str
    image: str  # name on dietpi.com
    dsi: bool = True


MODELS = {
    "5": Model("Raspberry Pi 5", "DietPi_RPi5-ARMv8-Trixie"),
    "4": Model("Raspberry Pi 4", "DietPi_RPi234-ARMv8-Trixie"),
    "3": Model("Raspberry Pi 3", "DietPi_RPi234-ARMv8-Trixie"),
    "zero2": Model("Raspberry Pi Zero 2 W", "DietPi_RPi234-ARMv8-Trixie", dsi=False),
    "2": Model("Raspberry Pi 2", "DietPi_RPi2-ARMv7-Trixie"),
}

KMS = "dtoverlay=vc4-kms-v3d,noaudio"


@dataclass(frozen=True)
class Screen:
    label: str
    size: tuple = None  # pixels; None: chosen by the user or by the screen itself
    config: tuple = ()  # lines of config.txt
    config_rotated: tuple = None  # the same, with the picture upside down
    connector: str = None  # for the resolution or the rotation in cmdline.txt
    framebuffer: str = "vc4"  # regular expression for /sys/class/graphics/fb*/name
    calibrate: bool = False  # resistive touchscreen
    spi: bool = False
    dsi: bool = False
    can_rotate: bool = True


SCREENS = {
    "official7": Screen('Official 7" touchscreen, 800x480 (DSI), and compatible ones', (800, 480),
                        (KMS, "dtoverlay=vc4-kms-dsi-7inch"), connector="DSI-1", dsi=True),
    "waveshare43": Screen('Waveshare 4.3" touchscreen, 800x480 (DSI)', (800, 480),
                          (KMS, "dtoverlay=vc4-kms-dsi-waveshare-800x480"), connector="DSI-1", dsi=True),
    # in the "drm" driver, rotate=0 is already landscape
    "waveshare35a": Screen('3.5" SPI touchscreen, 480x320: Waveshare 3.5" (A) and similar (ILI9486)', (480, 320),
                           ("dtoverlay=piscreen,drm,speed=16000000,rotate=0",),
                           ("dtoverlay=piscreen,drm,speed=16000000,rotate=180",),
                           framebuffer="ili9486", calibrate=True, spi=True),
    "piscreen": Screen('3.5" SPI touchscreen, 480x320: OzzMaker PiScreen (older driver, also for ILI9486)', (480, 320),
                       ("dtoverlay=piscreen,speed=16000000,rotate=270",),
                       ("dtoverlay=piscreen,speed=16000000,rotate=90",),
                       framebuffer="ili9486", calibrate=True, spi=True),
    "pitft35": Screen('Adafruit PiTFT 3.5" resistive, 480x320 (SPI)', (480, 320),
                      ("dtoverlay=pitft35-resistive,rotate=90",), ("dtoverlay=pitft35-resistive,rotate=270",),
                      framebuffer="hx8357", calibrate=True, spi=True),
    "hdmi": Screen("HDMI screen (with a USB touchscreen, or a mouse)", None, (KMS,), connector="HDMI-A-1",
                   can_rotate=False),
    "custom": Screen("Other: enter the lines for config.txt", None, (), framebuffer=r"^(?!.*(vc4|BCM2708|simple))",
                     can_rotate=False),
}

RESOLUTIONS = ["auto", "480x320", "800x480", "1024x600", "1280x720", "1280x800", "1920x1080"]

ON_EXIT = {"poweroff": "Switch off the Raspberry Pi", "restart": "Start rasPyCNC again", "login": "Show a login prompt"}


@dataclass(frozen=True)
class Option:
    """A setting of pycnc_config.py that can be changed in the wizard"""
    name: str
    label: str
    group: str
    minimum: float = None
    maximum: float = None
    unit: str = ""
    choices: tuple = ()  # suggestions, other values are accepted


OPTIONS = [
    Option("SERIAL_PATTERN", "Serial port of the Grbl board", "Connection",
           choices=("/dev/ttyACM*", "/dev/ttyUSB*", "/dev/tty[AU][CS][MB]*", "/dev/serial0")),
    Option("BAUD", "Baud rate", "Connection", 1200, 1000000),
    Option("SERIAL_CONNECT_TIMEOUT", "Wait for Grbl's answer", "Connection", 1, 60, "s"),
    Option("CHECK_GCODE", "Offer to check new files before running them", "Connection"),
    Option("JOG_JOYPAD_ENABLED", "Joypad", "Input devices"),
    Option("JOY_IDENTIFIER", "Name of the joypad (or part of it)", "Input devices"),
    Option("JOY_AXIS_DEADZONE", "Joypad dead zone (0-1)", "Input devices", 0, 0.9),
    Option("JOG_KEYBOARD_ENABLED", "Numeric keypad", "Input devices"),
    Option("JOG_SHUTTLE_ENABLED", "ShuttleXpress", "Input devices"),
    Option("STD_FEED", "Standard X/Y speed", "Speeds", 1, 50000, "mm/min"),
    Option("MIN_FEED", "Slowest X/Y jog", "Speeds", 1, 50000, "mm/min"),
    Option("MAX_FEED", "Fastest X/Y jog", "Speeds", 1, 50000, "mm/min"),
    Option("STD_FEED_Z", "Standard Z speed", "Speeds", 1, 50000, "mm/min"),
    Option("MIN_FEED_Z", "Slowest Z jog", "Speeds", 1, 50000, "mm/min"),
    Option("MAX_FEED_Z", "Fastest Z jog", "Speeds", 1, 50000, "mm/min"),
    Option("G0_FEED", "Rapid speed for the time estimate", "Speeds", 1, 50000, "mm/min"),
    Option("ENABLE_PROBING", "Show the probing buttons", "Probing"),
    Option("PROBING_DISTANCE", "Longest search", "Probing", 1, 500, "mm"),
    Option("PROBING_FEED", "Probing speed", "Probing", 1, 5000, "mm/min"),
    Option("PROBING_SPACING", "Spacing of the grid probe", "Probing", 1, 500, "mm"),
    Option("BACKLASH_CYCLES", "Repetitions of the Z backlash measurement", "Probing", 1, 100),
    Option("BACKLASH_DISTANCE", "Largest measurable Z backlash", "Probing", 0.2, 10, "mm"),
]


# written by the joypad setup (joypad_setup.py), in addition to JOY_IDENTIFIER
JOYPAD_BUTTONS = ("BTN_ZERO", "BTN_ZEROZ", "BTN_HOME", "BTN_OK", "BTN_CANCEL", "BTN_SELECT")
JOYPAD_MAPS = ("JOY_XAXIS_MAP", "JOY_YAXIS_MAP", "JOY_ZAXIS_MAP")
JOYPAD_SETTINGS = ("JOY_BUTTONS", "JOY_HATS", "JOY_AXES") + JOYPAD_BUTTONS + JOYPAD_MAPS


@dataclass
class Share:
    kind: str = "smb"  # smb or nfs
    source: str = ""  # //server/share or server:/folder
    name: str = ""  # shown in /media/remote
    username: str = ""  # smb; empty: guest
    password: str = ""
    domain: str = ""
    read_only: bool = True


@dataclass
class ImageSettings:
    model: str = "4"
    screen: str = "official7"
    rotated: bool = False
    resolution: str = "auto"  # hdmi and custom
    custom_config: str = ""  # custom
    custom_overlay: str = ""  # custom: a .dtbo file to copy to the image
    custom_calibrate: bool = True

    username: str = "cnc"
    password: str = ""
    hostname: str = "raspycnc"
    timezone: str = "UTC"
    keyboard: str = "us"
    ssh: bool = True
    ssh_key: str = ""

    wifi: bool = True
    wifi_ssid: str = ""
    wifi_password: str = ""  # empty: open network
    wifi_country: str = ""
    static_ip: bool = False
    ip_address: str = ""  # with the prefix: 192.168.1.50/24
    gateway: str = ""
    dns: str = ""

    usb_writable: bool = False
    shares: list = field(default_factory=list)

    on_exit: str = "poweroff"
    raspycnc: dict = field(default_factory=dict)  # changed settings of pycnc_config.py

    # ------------------------------------------------------------ files

    def toDict(self, passwords=False):
        data = dataclasses.asdict(self)
        if not passwords:
            for entry in [data] + data["shares"]:
                for key in ("password", "wifi_password"):
                    if key in entry:
                        entry[key] = ""
        return data

    @classmethod
    def fromDict(cls, data):
        data = dict(data)
        for type_, entry in [(cls, data)] + [(Share, share) for share in data.get("shares", [])]:
            unknown = set(entry) - {f.name for f in dataclasses.fields(type_)}
            if unknown:
                raise ValueError("Unknown settings: " + ", ".join(sorted(unknown)))
        data["shares"] = [Share(**share) for share in data.get("shares", [])]
        return cls(**data)

    def save(self, path):
        """The passwords are not saved"""
        with open(path, "w") as f:
            json.dump(self.toDict(), f, indent=2)
            f.write("\n")

    @classmethod
    def load(cls, path):
        with open(path) as f:
            return cls.fromDict(json.load(f))

    # ------------------------------------------------------------ derived values

    def screenSize(self):
        """(width, height) in pixels, or None if not known"""
        screen = SCREENS[self.screen]
        if screen.size:
            return screen.size
        if self.resolution == "auto":
            return None
        return tuple(int(n) for n in self.resolution.split("x"))

    def calibrate(self):
        return self.custom_calibrate if self.screen == "custom" else SCREENS[self.screen].calibrate


# ---------------------------------------------------------------- validation

RESERVED_USERS = set("""root daemon bin sys sync games man lp mail news uucp proxy www-data backup list irc gnats nobody
systemd-network systemd-timesync systemd-resolve messagebus sshd dropbear avahi statd _apt _rpc polkitd sudo dialout
input video render tty audio cdrom floppy tape plugdev netdev users staff shadow utmp disk kmem adm fax voice operator src
sasl nogroup gpio i2c spi""".split())


def _oneLine(text):
    return not re.search(r"[\x00-\x1f\x7f]", text)


def checkScreen(s):
    errors = []
    if s.model not in MODELS:
        return ["Unknown Raspberry Pi model: %s" % s.model]
    if s.screen not in SCREENS:
        return ["Unknown screen: %s" % s.screen]
    screen = SCREENS[s.screen]
    if screen.dsi and not MODELS[s.model].dsi:
        errors.append("The %s has no DSI connector for this screen" % MODELS[s.model].label)
    if s.rotated and not screen.can_rotate:
        errors.append("The picture of this screen can't be rotated here")
    if s.resolution != "auto" and not re.fullmatch(r"[1-9]\d{2,3}x[1-9]\d{2,3}", s.resolution):
        errors.append("The resolution must be like 800x480")
    if s.screen == "custom":
        if not s.custom_config.strip():
            errors.append("Enter the lines for config.txt")
        if s.custom_overlay and not (s.custom_overlay.endswith(".dtbo") and os.path.isfile(s.custom_overlay)):
            errors.append("The overlay must be an existing .dtbo file")
    return errors


def checkSystem(s):
    errors = []
    if not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", s.username):
        errors.append("The user name must start with a letter and contain only lowercase letters, digits, - and _")
    elif s.username in RESERVED_USERS:
        errors.append('"%s" is used by the system: choose another user name' % s.username)
    if len(s.password) < 8 or len(s.password.encode()) > 100 or not _oneLine(s.password):
        errors.append("The password must have between 8 and 100 characters")
    if not re.fullmatch(r"[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?", s.hostname):
        errors.append("The host name can only contain letters, digits and -")
    if not re.fullmatch(r"[A-Za-z0-9_+-]+(/[A-Za-z0-9_+-]+)*", s.timezone):
        errors.append("Choose a time zone, like Europe/Zurich")
    if not re.fullmatch(r"[a-z]{2,8}", s.keyboard):
        errors.append("The keyboard layout must be a code like us, de or ch")
    if s.ssh_key and not re.fullmatch(r"(ssh-|ecdsa-|sk-)[a-z0-9@.-]+ [A-Za-z0-9+/=]+( [^\x00-\x1f]*)?", s.ssh_key.strip()):
        errors.append("The SSH key must be a public key on one line (ssh-ed25519 AAAA...)")
    return errors


def checkNetwork(s):
    errors = []
    if s.wifi:
        if not 1 <= len(s.wifi_ssid.encode()) <= 32 or not _oneLine(s.wifi_ssid):
            errors.append("Enter the name of the WiFi network (up to 32 characters)")
        if s.wifi_password and not re.fullmatch(r"[ -~]{8,63}|[0-9A-Fa-f]{64}", s.wifi_password):
            errors.append("The WiFi password must have 8 to 63 characters, without accents")
        if not re.fullmatch(r"[A-Z]{2}", s.wifi_country):
            errors.append("Enter the country of the WiFi network as two capital letters, like CH")
    if s.static_ip:
        interface = None
        try:
            if "/" not in s.ip_address:
                raise ValueError
            interface = ipaddress.IPv4Interface(s.ip_address)
        except ValueError:
            errors.append("The IP address must be like 192.168.1.50/24")
        try:
            gateway = ipaddress.IPv4Address(s.gateway)
            if interface and (gateway not in interface.network or gateway == interface.ip):
                errors.append("The gateway must be another address of the same network")
        except ValueError:
            errors.append("The gateway must be an IP address, like 192.168.1.1")
        try:
            if not [ipaddress.IPv4Address(address) for address in s.dns.split()]:
                raise ValueError
        except ValueError:
            errors.append("Enter one or more DNS server addresses, separated by spaces")
    return errors


def checkShares(s):
    errors = []
    names = set()
    for n, share in enumerate(s.shares, 1):
        prefix = "Remote folder %d: " % n
        if not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9._-]{0,63}", share.name):
            errors.append(prefix + "the name can only contain letters, digits, . - and _")
        elif share.name in names:
            errors.append(prefix + "the name is used twice")
        names.add(share.name)
        if share.kind == "smb":
            if not re.fullmatch(r"//[^/\s]+/[^/].*", share.source) or not _oneLine(share.source):
                errors.append(prefix + "the address must be like //server/folder")
        elif share.kind == "nfs":
            if not re.fullmatch(r"[^/\s:]+:/.*", share.source) or not _oneLine(share.source):
                errors.append(prefix + "the address must be like server:/folder")
        else:
            errors.append(prefix + "the type must be smb or nfs")
        if not all(_oneLine(text) for text in (share.username, share.password, share.domain)):
            errors.append(prefix + "invalid characters in the user name or password")
        if share.password and not share.username:
            errors.append(prefix + "enter a user name too")
    return errors


def _validJoypad(values):
    def isInt(value):
        return type(value) is int

    def isPair(value):
        return isinstance(value, (list, tuple)) and len(value) == 2 and all(map(isInt, value))

    buttons, hats, axes = values["JOY_BUTTONS"], values["JOY_HATS"], values["JOY_AXES"]
    if not isinstance(buttons, list) or not all(map(isInt, buttons)) or len(set(buttons)) != len(buttons):
        return False
    if not all(isinstance(pairs, list) and all(map(isPair, pairs)) for pairs in (hats, axes)):
        return False
    if not all(isInt(values[name]) and 0 <= values[name] < len(buttons) for name in JOYPAD_BUTTONS):
        return False
    for name in JOYPAD_MAPS:
        config = values[name]
        if not isinstance(config, dict) or set(config) != {"axes", "axesMult", "hats", "hatsMult", "btns", "btnsMult"}:
            return False
        if not all(isinstance(entry, list) for entry in config.values()):
            return False
        for kind in ("axes", "hats", "btns"):
            multipliers = config[kind + "Mult"]
            if len(multipliers) != len(config[kind]) or not all(type(m) in (int, float) for m in multipliers):
                return False
        for kind, pairs in (("axes", axes), ("hats", hats)):
            if not all(isPair(ref) and 0 <= ref[0] < len(pairs) and ref[1] in (0, 1) for ref in config[kind]):
                return False
        if not all(isInt(number) and 0 <= number < len(buttons) for number in config["btns"]):
            return False
    return True


def checkRaspycnc(s):
    import pycnc_config
    errors = []
    if s.on_exit not in ON_EXIT:
        errors.append("Unknown action when the program is closed: %s" % s.on_exit)
    known = {option.name: option for option in OPTIONS}
    values = {}
    for name, option in known.items():
        default = getattr(pycnc_config, name)
        value = values[name] = s.raspycnc.get(name, default)
        numbers = (int, float)
        ok = type(value) is type(default) or (type(default) in numbers and type(value) in numbers)
        if not ok or (isinstance(value, str) and (not value.strip() or not _oneLine(value))):
            errors.append("%s: invalid value" % option.label)
            values[name] = default
        elif option.minimum is not None and not option.minimum <= value <= option.maximum:
            errors.append("%s: must be between %g and %g" % (option.label, option.minimum, option.maximum))
    for name in s.raspycnc:
        if name not in known and name not in JOYPAD_SETTINGS:
            errors.append("Unknown setting of rasPyCNC: %s" % name)
    if not _validJoypad({name: s.raspycnc.get(name, getattr(pycnc_config, name)) for name in JOYPAD_SETTINGS}):
        errors.append("The buttons of the joypad are not valid: set up the joypad again")
    for low, high, text in (("MIN_FEED", "MAX_FEED", "X/Y"), ("MIN_FEED_Z", "MAX_FEED_Z", "Z")):
        if values[low] > values[high]:
            errors.append("The slowest %s jog must not be faster than the fastest" % text)
    return errors


def validate(s):
    """List of the problems found: empty if the image can be created"""
    return checkScreen(s) + checkSystem(s) + checkNetwork(s) + checkShares(s) + checkRaspycnc(s)
