# rasPyCNCController - creation of the Raspberry Pi image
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
Creates a DietPi image that installs and starts rasPyCNC.

The official image is downloaded and checked, and only its boot partition (FAT) is changed, with mtools: no root
permissions are needed. It receives DietPi's settings for an unattended setup, the configuration of the screen, and an
archive with rasPyCNC and the scripts in "target". The packages are installed by the Raspberry Pi at the first boot.
"""

import argparse
import hashlib
import json
import lzma
import os
import re
import secrets
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import urllib.error
import urllib.request

import pycnc_config
from pi_image.settings import MODELS, SCREENS, validate

HERE = os.path.dirname(os.path.abspath(__file__))
APP_DIR = os.path.dirname(HERE)
TARGET_DIR = os.path.join(HERE, "target")
IMAGES_URL = "https://dietpi.com/downloads/images/"
CACHE_DIR = os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "raspycnc-image")

APP_FILES = ["raspyCNC.py", "pycnc_config.py", "paths.py", "string_format.py", "splash_ui.py", "splash.ui", "splash_expand.ui",
             "LICENSE.txt"]
APP_DIRS = ["Joggers", "JogWidget", "ProbeWidget", "RunWidget", "emulator", "gcode", "images", "pyFileList", "pyJoy"]
CONFIG_FILES = ["__init__.py", "settings.py", "builder.py", "joypad_learner.py", "reconfigure.py"]  # for raspycnc-config
APP_EXTENSIONS = (".py", ".png", ".nc", ".ui")  # .ui: raspycnc-config generates the modules for another screen
UI_FILES = ["JogWidget/jogWidget", "ProbeWidget/probeWidget", "pyFileList/filelist", "RunWidget/runWidget", "splash"]  # + .ui, _expand.ui, _ui.py

PACKAGES = ["python3", "python3-pyside6.qtwidgets", "python3-serial", "python3-evdev", "python3-psutil",
            "fonts-dejavu-core",
            "qt6-base-dev-tools", "ca-certificates"]  # uic and HTTPS, for raspycnc-update
DEBIAN_UIC = "/usr/lib/qt6/libexec/uic"


class BuildError(Exception):
    pass


class Cancelled(BuildError):
    pass


# ---------------------------------------------------------------- the content of the configuration files

def replaceKeys(text, values):
    """Sets KEY=value lines, also where they are commented out. Unknown keys are added at the end"""
    for key, value in values.items():
        line = "%s=%s" % (key, value)
        text, count = re.subn(r"(?m)^[ \t]*%s=.*$" % re.escape(key), lambda m: line, text, count=1)
        if not count:
            text, count = re.subn(r"(?m)^#[ \t]*%s=.*$" % re.escape(key), lambda m: line, text, count=1)
        if not count:
            text = text.rstrip("\n") + "\n" + line + "\n"
    return text


def dietpiTxt(original, s, rootPassword):
    values = {
        # password of the users "root" and "dietpi". The chosen user is created by setup.sh
        "AUTO_SETUP_GLOBAL_PASSWORD": rootPassword,
        "AUTO_SETUP_AUTOMATED": 1,
        "AUTO_SETUP_TIMEZONE": s.timezone,
        "AUTO_SETUP_KEYBOARD_LAYOUT": s.keyboard,
        "AUTO_SETUP_NET_HOSTNAME": s.hostname,
        "AUTO_SETUP_NET_ETHERNET_ENABLED": 1,  # used by DietPi if the WiFi doesn't work
        "AUTO_SETUP_NET_WIFI_ENABLED": int(s.wifi),
        "AUTO_SETUP_NET_USESTATIC": int(s.static_ip),
        "AUTO_SETUP_SSH_SERVER_INDEX": -2 if s.ssh else 0,  # OpenSSH
        "AUTO_SETUP_AUTOSTART_TARGET_INDEX": 0,
        "AUTO_SETUP_CUSTOM_SCRIPT_EXEC": 0,
        "CONFIG_SERIAL_CONSOLE_ENABLE": 0,  # leaves the serial port of the GPIO connector free for Grbl
        "SURVEY_OPTED_IN": 0,
    }
    if s.wifi:
        values["AUTO_SETUP_NET_WIFI_COUNTRY_CODE"] = s.wifi_country
    if s.static_ip:
        values.update({"AUTO_SETUP_NET_STATIC_IP": s.ip_address, "AUTO_SETUP_NET_STATIC_GATEWAY": s.gateway,
                       "AUTO_SETUP_NET_STATIC_DNS": " ".join(s.dns.split())})
    return replaceKeys(original, values)


def wifiKey(ssid, password):
    """The WPA key: works like the password for this network only, but doesn't reveal it"""
    if re.fullmatch(r"[0-9A-Fa-f]{64}", password):
        return password.lower()
    return hashlib.pbkdf2_hmac("sha1", password.encode(), ssid.encode(), 4096, 32).hex()


def shellQuote(text):
    return "'" + text.replace("'", "'\\''") + "'"


def wifiTxt(original, s):
    key = wifiKey(s.wifi_ssid, s.wifi_password) if s.wifi_password else ""
    return replaceKeys(original, {
        "aWIFI_SSID[0]": shellQuote(s.wifi_ssid),
        "aWIFI_KEY[0]": shellQuote(key),
        "aWIFI_KEYMGR[0]": shellQuote("WPA-PSK" if key else "NONE"),
    })


SCREEN_START = "#-------rasPyCNC: screen-------"
SCREEN_END = "#-------rasPyCNC: end-------"
# the options written by cmdlineTxt
SCREEN_OPTION = re.compile(r"video=DSI-1:\d+x\d+@60,rotate=180|video=HDMI-A-1:\d+x\d+M@60D|fbcon=map:10")


def splitConfigTxt(text):
    """(config.txt without the part written by configTxt, the lines of that part or None)"""
    lines = text.splitlines()
    if SCREEN_START not in lines:
        return text, None
    start = lines.index(SCREEN_START)
    rest = lines[start + 1:]
    if SCREEN_END in rest:
        end = rest.index(SCREEN_END)
        after = rest[end + 1:]
    else:  # the first images had no end mark
        end = rest.index("") if "" in rest else len(rest)
        after = rest[end:]
    before = "\n".join(lines[:start]).rstrip("\n")
    return "\n".join([before] + after).rstrip("\n") + "\n", [line for line in rest[:end] if line != "[all]"]


def detectScreen(configLines, cmdline):
    """The settings "screen", "rotated", "resolution" and "custom_config" that gave these files, or None"""
    if configLines is None:
        return None
    options = [option for option in cmdline.split() if SCREEN_OPTION.fullmatch(option)]
    for key, screen in SCREENS.items():
        if key == "custom":
            continue
        for lines, rotated in ((screen.config, False), (screen.config_rotated, True)):
            if lines is not None and list(lines) == configLines:
                found = dict(screen=key, rotated=rotated, resolution="auto", custom_config="")
                for option in options:
                    if screen.connector and option.startswith("video=%s:" % screen.connector):
                        found["rotated"] = option.endswith("rotate=180")
                        if key == "hdmi":
                            found["resolution"] = re.search(r"\d+x\d+", option).group()
                return found
    return dict(screen="custom", rotated=False, resolution="auto", custom_config="\n".join(configLines))


def configTxt(original, s):
    original = splitConfigTxt(original)[0]
    screen = SCREENS[s.screen]
    if s.screen == "custom":
        lines = s.custom_config.strip().splitlines()
    else:
        lines = screen.config_rotated if s.rotated and screen.config_rotated else screen.config
    return original.rstrip("\n") + "\n\n" + "\n".join([SCREEN_START, "[all]", *lines, SCREEN_END]) + "\n"


def cmdlineTxt(original, s):
    screen = SCREENS[s.screen]
    options = [option for option in original.split() if not SCREEN_OPTION.fullmatch(option)]
    if screen.connector and s.rotated:
        options.append("video=%s:%dx%d@60,rotate=180" % ((screen.connector,) + screen.size))
    elif s.screen == "hdmi" and s.resolution != "auto":
        options.append("video=%s:%sM@60D" % (screen.connector, s.resolution))
    if screen.spi and s.model != "5":
        options.append("fbcon=map:10")  # shows the console on the second framebuffer: the first is HDMI
    return " ".join(options) + "\n"


def launchConf(s):
    screen = SCREENS[s.screen]
    turned = s.rotated and not s.calibrate()  # otherwise, the calibration takes care of it
    return {
        "framebuffer": screen.framebuffer,
        "calibrate": s.calibrate(),
        "touch_matrix": "-1 0 1 0 -1 1" if turned else "",
        "on_exit": s.on_exit,
        "resizable": s.screenSize() != (480, 320),
        "usb_options": "rw" if s.usb_writable else "ro",
    }


def raspycncConfig(s):
    """The settings that replace those of pycnc_config.py"""
    config = {name: value for name, value in s.raspycnc.items() if value != getattr(pycnc_config, name)}
    config["EXTRA_MOUNTPOINTS"] = (["/home/%s/gcode" % s.username] + ["/media/remote/" + share.name for share in s.shares]
                                   + pycnc_config.EXTRA_MOUNTPOINTS)
    return config


def remoteMounts(s):
    """The list for raspycnc-remote-mounts, and the credential files"""
    lines, credentials = [], {}
    for n, share in enumerate(s.shares):
        options = ["ro" if share.read_only else "rw", "nosuid", "nodev", "noexec"]
        if share.kind == "smb":
            options += ["uid=" + s.username, "gid=" + s.username]
            if share.username:
                name = "credentials-%d" % n
                credentials[name] = "username=%s\npassword=%s\n" % (share.username, share.password)
                if share.domain:
                    credentials[name] += "domain=%s\n" % share.domain
                options.append("credentials=/etc/raspycnc/" + name)
            else:
                options.append("guest")
        else:
            options += ["soft", "timeo=50", "retrans=2", "nolock"]
        lines.append("\t".join([{"smb": "cifs", "nfs": "nfs"}[share.kind], share.source,
                                "/media/remote/" + share.name, ",".join(options)]) + "\n")
    return "".join(lines), credentials


def packages(s):
    kinds = {share.kind for share in s.shares}
    return PACKAGES + ["cifs-utils"] * ("smb" in kinds) + ["nfs-common"] * ("nfs" in kinds)


def hashPassword(password):
    try:
        result = subprocess.run(["openssl", "passwd", "-6", "-stdin"], input=password.encode() + b"\n",
                                stdout=subprocess.PIPE, check=True)
    except (OSError, subprocess.CalledProcessError):
        raise BuildError("The program openssl is needed to encrypt the password")
    return result.stdout.decode().strip()


# ---------------------------------------------------------------- the archive with the program

def findUic():
    """The command that generates Python code from .ui files"""
    for path in (os.path.join(os.path.dirname(sys.executable), "pyside6-uic"), shutil.which("pyside6-uic")):
        if path and os.path.exists(path):
            return [path]
    if os.path.exists(DEBIAN_UIC):  # used by raspycnc-update on the Raspberry Pi
        return [DEBIAN_UIC, "-g", "python"]
    return None


def copyApp(destination, resizable):
    """Copies the program. "resizable": with the screens for displays larger than 480x320"""
    os.makedirs(destination)
    for name in APP_FILES:
        shutil.copy(os.path.join(APP_DIR, name), destination)
    for folder in APP_DIRS:
        os.makedirs(os.path.join(destination, folder))
        for name in os.listdir(os.path.join(APP_DIR, folder)):
            if name.endswith(APP_EXTENSIONS):
                shutil.copy(os.path.join(APP_DIR, folder, name), os.path.join(destination, folder))
    os.makedirs(os.path.join(destination, "pi_image"))
    for name in CONFIG_FILES:
        shutil.copy(os.path.join(HERE, name), os.path.join(destination, "pi_image"))
    shutil.copy(os.path.join(TARGET_DIR, "touch_calibration.py"), destination)
    if resizable:
        generateScreens(destination, resizable)


def generateScreens(app, resizable):
    """Replaces the *_ui.py modules in a copy of the program. If something fails, none is replaced"""
    uic = findUic()
    if uic is None:
        raise BuildError("pyside6-uic is needed for screens other than 480x320: pip install PySide6-Essentials")
    done = []
    try:
        for name in UI_FILES:
            module = os.path.join(app, name + "_ui.py")
            done.append(module)
            result = subprocess.run(
                uic + ["-o", module + ".new", os.path.join(app, name + ("_expand.ui" if resizable else ".ui"))],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            if result.returncode:
                raise BuildError("pyside6-uic failed: " + result.stdout.decode(errors="replace"))
        for module in done:
            os.chmod(module + ".new", 0o644)
            os.replace(module + ".new", module)
    finally:
        for module in done:
            if os.path.exists(module + ".new"):
                os.remove(module + ".new")


def currentVersion():
    """The commit of this copy of the program, for raspycnc-update"""
    def git(*args):
        return subprocess.run(("git", "-C", APP_DIR) + args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              check=True).stdout.decode().strip()
    try:
        return git("rev-parse", "HEAD") + ("-modified" if git("status", "--porcelain") else "")
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def writeFile(path, content):
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)


def createBundle(s, path):
    """Everything setup.sh needs on the Raspberry Pi"""
    with tempfile.TemporaryDirectory() as folder:
        copyApp(os.path.join(folder, "app"), resizable=s.screenSize() != (480, 320))
        writeFile(os.path.join(folder, "app", "VERSION"), currentVersion() + "\n")
        files = os.path.join(folder, "files")
        os.makedirs(files)
        for name in os.listdir(TARGET_DIR):
            if name.startswith(("raspycnc", "99-")):
                shutil.copy(os.path.join(TARGET_DIR, name), files)
        shutil.copy(os.path.join(TARGET_DIR, "setup.sh"), folder)
        mounts, credentials = remoteMounts(s)
        contents = dict(credentials)
        contents["remote-mounts"] = mounts
        contents["config.json"] = json.dumps(raspycncConfig(s), indent=2) + "\n"
        contents["launch.conf"] = json.dumps(launchConf(s), indent=2) + "\n"
        contents["authorized_keys"] = s.ssh_key.strip() + "\n" if s.ssh_key.strip() else ""
        contents["setup.conf"] = "RPC_USER=%s\nRPC_PASSWORD_HASH=%s\nRPC_PACKAGES=%s\n" % (
            shellQuote(s.username), shellQuote(hashPassword(s.password)), shellQuote(" ".join(packages(s))))
        for name, content in contents.items():
            writeFile(os.path.join(folder, name), content)

        def asRoot(info):
            info.uid = info.gid = 0
            info.uname = info.gname = "root"
            return info
        with tarfile.open(path, "w:gz") as tar:
            for name in sorted(os.listdir(folder)):
                tar.add(os.path.join(folder, name), name, filter=asRoot)


# ---------------------------------------------------------------- the image

def _open(url):
    try:
        return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "image-builder"}), timeout=30)
    except (urllib.error.URLError, OSError) as e:
        raise BuildError("Can't download %s: %s" % (url, e))


def _sha256(path, check):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            check()
            digest.update(block)
    return digest.hexdigest()


def download(name, progress, check, cache=CACHE_DIR):
    """Returns the path of the compressed image. It is downloaded only if there is a new one"""
    os.makedirs(cache, exist_ok=True)
    path = os.path.join(cache, name + ".img.xz")
    try:
        with _open(IMAGES_URL + name + ".img.xz.sha256") as response:
            expected = response.read(1000).decode().split()[0].lower()
    except BuildError:
        if not os.path.exists(path + ".sha256"):
            raise
        progress("No connection: using the image downloaded before", None)
        with open(path + ".sha256") as f:
            expected = f.read().strip()
    if os.path.exists(path):
        progress("Checking the DietPi image downloaded before", None)
        if _sha256(path, check) == expected:
            writeFile(path + ".sha256", expected + "\n")
            return path
    digest = hashlib.sha256()
    partial = path + ".part"
    try:
        with _open(IMAGES_URL + name + ".img.xz") as response, open(partial, "wb") as f:
            size = int(response.headers.get("Content-Length") or 0)
            done = 0
            for block in iter(lambda: response.read(1 << 18), b""):
                check()
                f.write(block)
                digest.update(block)
                done += len(block)
                progress("Downloading %s" % name, done / size if size else None)
        if digest.hexdigest() != expected:
            raise BuildError("The downloaded image is damaged (wrong checksum). Try again")
        os.replace(partial, path)
        writeFile(path + ".sha256", expected + "\n")
    except OSError as e:
        raise BuildError("The download failed: %s" % e)
    finally:
        if os.path.exists(partial):
            os.remove(partial)
    return path


def extract(source, destination, progress, check):
    size = os.path.getsize(source)
    with open(source, "rb") as raw, lzma.open(raw) as compressed:
        with open(os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f:  # contains passwords
            for block in iter(lambda: compressed.read(1 << 22), b""):
                check()
                f.write(block)
                progress("Extracting the image", raw.tell() / size)


class BootPartition:
    """Reads and writes files in the FAT partition of an image, with mtools"""

    def __init__(self, image):
        if shutil.which("mcopy") is None:
            raise BuildError("The program mcopy is missing. Install it with: sudo apt install mtools")
        with open(image, "rb") as f:
            mbr = f.read(512)
        kind, start = mbr[450] if len(mbr) == 512 else 0, struct.unpack("<I", mbr[454:458])[0] if len(mbr) == 512 else 0
        if mbr[510:] != b"\x55\xaa" or kind not in (0x0b, 0x0c, 0x0e) or not start:
            raise BuildError("The image has an unexpected format: no boot partition found")
        self.drive = "%s@@%d" % (image, start * 512)

    def _run(self, *command):
        # MTOOLSRC: ignore the configuration of the user
        env = dict(os.environ, MTOOLS_SKIP_CHECK="1", MTOOLSRC=os.devnull)
        result = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
        if result.returncode:
            raise BuildError("Can't access the boot partition: " + result.stderr.decode(errors="replace").strip())
        return result.stdout

    def read(self, name):
        return self._run("mtype", "-i", self.drive, "::" + name).decode("utf-8")

    def copy(self, path, name):
        self._run("mcopy", "-o", "-i", self.drive, path, "::" + name)

    def write(self, name, content):
        with tempfile.NamedTemporaryFile() as f:
            f.write(content.encode("utf-8"))
            f.flush()
            self.copy(f.name, name)


def customize(image, s):
    """Changes the boot partition of an extracted DietPi image"""
    boot = BootPartition(image)
    rootPassword = secrets.token_hex(16)  # nobody needs it: the chosen user can use sudo
    boot.write("dietpi.txt", dietpiTxt(boot.read("dietpi.txt"), s, rootPassword))
    if s.wifi:
        boot.write("dietpi-wifi.txt", wifiTxt(boot.read("dietpi-wifi.txt"), s))
    boot.write("config.txt", configTxt(boot.read("config.txt"), s))
    boot.write("cmdline.txt", cmdlineTxt(boot.read("cmdline.txt"), s))
    if s.screen == "custom" and s.custom_overlay:
        boot.copy(s.custom_overlay, "overlays/" + os.path.basename(s.custom_overlay))
    for name in ("Automation_Custom_PreScript.sh", "Automation_Custom_Script.sh"):
        boot.copy(os.path.join(TARGET_DIR, name), name)
    with tempfile.TemporaryDirectory() as folder:
        bundle = os.path.join(folder, "raspycnc-setup.tar.gz")
        createBundle(s, bundle)
        boot.copy(bundle, "raspycnc-setup.tar.gz")


def build(s, output, progress=lambda text, fraction: None, cancelled=lambda: False, cache=CACHE_DIR):
    """Creates the image. progress(text, fraction or None) is called often; cancelled() is polled"""
    def check():
        if cancelled():
            raise Cancelled("Cancelled")

    errors = validate(s)
    if errors:
        raise BuildError("\n".join(errors))
    if shutil.which("mcopy") is None:  # before a long download
        raise BuildError("The program mcopy is missing. Install it with: sudo apt install mtools")
    if s.screenSize() != (480, 320) and findUic() is None:
        raise BuildError("pyside6-uic is needed for screens other than 480x320: pip install PySide6-Essentials")
    partial = output + ".part"
    try:
        source = download(MODELS[s.model].image, progress, check, cache)
        extract(source, partial, progress, check)
        progress("Adding rasPyCNC", None)
        customize(partial, s)
        check()
        os.replace(partial, output)
    except (OSError, lzma.LZMAError) as e:
        raise BuildError(str(e))
    finally:
        if os.path.exists(partial):
            os.remove(partial)
    progress("Done", 1.0)


def main(argv=None):
    """Used by raspycnc-update, which runs this file from the new version"""
    parser = argparse.ArgumentParser(prog="pi_image.builder")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("packages", help="print the Debian packages needed by the program")
    app = commands.add_parser("app", help="copy the program to a folder")
    app.add_argument("destination")
    app.add_argument("--resizable", action="store_true")
    args = parser.parse_args(argv)
    if args.command == "packages":
        print(" ".join(PACKAGES))
    else:
        try:
            copyApp(args.destination, args.resizable)
        except (BuildError, OSError) as e:
            sys.exit(str(e))


if __name__ == "__main__":
    main()
