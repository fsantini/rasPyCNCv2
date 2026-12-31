import hashlib
import importlib.machinery
import importlib.util
import json
import lzma
import os
import re
import shutil
import struct
import subprocess
import sys
import tarfile

import pytest

import pycnc_config
from pi_image import builder, settings as st
from pi_image.builder import BootPartition, BuildError, Cancelled

APP_DIR = builder.APP_DIR
needs_mtools = pytest.mark.skipif(not (shutil.which("mcopy") and shutil.which("mkfs.vfat")), reason="needs mtools and mkfs.vfat")

DIETPI_TXT = """# comment
AUTO_SETUP_GLOBAL_PASSWORD=dietpi
AUTO_SETUP_TIMEZONE=UTC
AUTO_SETUP_NET_WIFI_ENABLED=0
#AUTO_SETUP_NET_HOSTNAME=x
AUTO_SETUP_AUTOMATED=0
"""


def settings(**changes):
    values = dict(password="secret pass", wifi_ssid="Work'shop", wifi_password="12345678", wifi_country="CH")
    values.update(changes)
    return st.ImageSettings(**values)


def load(name):
    """imports a script or module of pi_image/target"""
    path = os.path.join(builder.TARGET_DIR, name)
    loader = importlib.machinery.SourceFileLoader(re.sub(r"\W", "_", name), path)
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    dontWrite, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = dontWrite
    return module


# ---------------------------------------------------------------- settings

def test_default_settings_only_miss_passwords_and_network():
    assert st.validate(settings()) == []
    assert len(st.validate(st.ImageSettings())) == 3  # password, network name, country


@pytest.mark.parametrize("changes", [
    dict(username="Root"), dict(username="root"), dict(username="a b"), dict(password="short"), dict(password="with\nnewline"),
    dict(hostname="-x"), dict(hostname="a.b"), dict(timezone="$(reboot)"), dict(ssh_key="PRIVATE KEY"),
    dict(wifi_ssid=""), dict(wifi_ssid="x" * 33), dict(wifi_password="short"), dict(wifi_country="ch"),
    dict(static_ip=True, ip_address="192.168.1.5", gateway="192.168.1.1", dns="1.1.1.1"),
    dict(static_ip=True, ip_address="192.168.1.5/24", gateway="192.168.2.1", dns="1.1.1.1"),
    dict(static_ip=True, ip_address="192.168.1.5/24", gateway="192.168.1.1", dns=""),
    dict(model="zero2", screen="official7"), dict(screen="hdmi", rotated=True), dict(screen="custom"),
    dict(screen="hdmi", resolution="big"), dict(on_exit="explode"),
    dict(shares=[st.Share("smb", "nas/x", "nas")]), dict(shares=[st.Share("nfs", "//nas/x", "nas")]),
    dict(shares=[st.Share("smb", "//nas/x", "../etc")]), dict(shares=[st.Share("smb", "//nas/x\ty", "nas")]),
    dict(shares=[st.Share("smb", "//nas/x", "nas"), st.Share("smb", "//nas/y", "nas")]),
    dict(raspycnc={"MIN_FEED": 5000}), dict(raspycnc={"BAUD": "x"}), dict(raspycnc={"KEY_HOME": 1}),
    dict(raspycnc={"PROBING_FEED": 0}),
])
def test_invalid_settings(changes):
    assert len(st.validate(settings(**changes))) == 1


def test_valid_settings():
    for changes in [dict(static_ip=True, ip_address="10.0.0.5/8", gateway="10.0.0.1", dns="1.1.1.1  9.9.9.9"),
                    dict(wifi=False, wifi_ssid="", wifi_country=""), dict(wifi_password=""),
                    dict(ssh_key="ssh-ed25519 AAAAC3Nza me@pc"), dict(raspycnc={"MAX_FEED": 6000}),
                    dict(shares=[st.Share("smb", "//nas/my files", "nas"), st.Share("nfs", "nas:/data", "nfs")])]:
        assert st.validate(settings(**changes)) == []


def test_passwords_are_not_saved(tmp_path):
    s = settings(shares=[st.Share("smb", "//nas/x", "nas", "me", "sharepass")], raspycnc={"MAX_FEED": 3000})
    path = tmp_path / "s.json"
    s.save(path)
    text = path.read_text()
    assert "secret pass" not in text and "12345678" not in text and "sharepass" not in text
    loaded = st.ImageSettings.load(path)
    assert loaded.raspycnc == {"MAX_FEED": 3000} and loaded.shares[0].username == "me"
    with pytest.raises(ValueError):
        st.ImageSettings.fromDict({"unknown": 1})


def test_options_exist_in_the_configuration():
    for option in st.OPTIONS:
        assert hasattr(pycnc_config, option.name)


# ---------------------------------------------------------------- generated files

def test_dietpi_txt():
    text = builder.dietpiTxt(DIETPI_TXT, settings(static_ip=True, ip_address="192.168.1.5/24", gateway="192.168.1.1",
                                                  dns="1.1.1.1 9.9.9.9"), "rootpw")
    lines = text.splitlines()
    for line in ("AUTO_SETUP_GLOBAL_PASSWORD=rootpw", "AUTO_SETUP_NET_WIFI_ENABLED=1", "AUTO_SETUP_AUTOMATED=1",
                 "AUTO_SETUP_NET_HOSTNAME=raspycnc", "AUTO_SETUP_NET_USESTATIC=1", "AUTO_SETUP_NET_WIFI_COUNTRY_CODE=CH",
                 "AUTO_SETUP_NET_STATIC_IP=192.168.1.5/24", "AUTO_SETUP_NET_STATIC_DNS=1.1.1.1 9.9.9.9",
                 "AUTO_SETUP_SSH_SERVER_INDEX=-2"):
        assert lines.count(line) == 1
    assert "secret pass" not in text
    assert "AUTO_SETUP_SSH_SERVER_INDEX=0" in builder.dietpiTxt(DIETPI_TXT, settings(ssh=False), "x")


def test_wifi_key():
    # test vector of IEEE 802.11i
    assert builder.wifiKey("IEEE", "password") == "f42c6fc52df0ebef9ebb4b90b38a5f902e83fe1b135a70e23aed762e9710a12e"
    assert builder.wifiKey("x", "AB" * 32) == "ab" * 32


def test_wifi_file_is_valid_shell():
    original = "aWIFI_SSID[0]=''\naWIFI_KEY[0]=''\naWIFI_KEYMGR[0]='WPA-PSK'\naWIFI_SSID[1]=''\n"
    script = builder.wifiTxt(original, settings(wifi_ssid="a'b $(touch x) \\1")) + 'printf "%s|%s|%s" "${aWIFI_SSID[0]}" "${aWIFI_KEY[0]}" "${aWIFI_KEYMGR[0]}"'
    ssid, key, manager = subprocess.check_output(["bash", "-c", script]).decode().split("|")
    assert ssid == "a'b $(touch x) \\1" and len(key) == 64 and manager == "WPA-PSK"
    assert "aWIFI_KEYMGR[0]='NONE'" in builder.wifiTxt(original, settings(wifi_password=""))


def test_screen_configuration():
    config = builder.configTxt("a=1\n", settings(screen="waveshare35a"))
    assert config.startswith("a=1\n") and config.endswith(
        "[all]\ndtoverlay=piscreen,drm,speed=16000000,rotate=0\n" + builder.SCREEN_END + "\n")
    assert "rotate=180" in builder.configTxt("", settings(screen="waveshare35a", rotated=True))
    assert "dtoverlay=x\ndtparam=y\n" in builder.configTxt("", settings(screen="custom", custom_config="dtoverlay=x\ndtparam=y"))
    cmdline = "root=x console=tty1\n"
    assert builder.cmdlineTxt(cmdline, settings()) == cmdline
    assert builder.cmdlineTxt(cmdline, settings(rotated=True)).endswith(" video=DSI-1:800x480@60,rotate=180\n")
    assert builder.cmdlineTxt(cmdline, settings(screen="hdmi", resolution="800x480")).endswith(" video=HDMI-A-1:800x480M@60D\n")
    assert builder.launchConf(settings(rotated=True))["touch_matrix"] == "-1 0 1 0 -1 1"
    assert builder.launchConf(settings(screen="waveshare35a", rotated=True))["touch_matrix"] == ""


def test_remote_mounts():
    s = settings(shares=[st.Share("smb", "//nas/my files", "nas", "me", "p,w=d", "HOME"),
                         st.Share("smb", "//nas/public", "public", read_only=False), st.Share("nfs", "srv:/data", "data")])
    text, credentials = builder.remoteMounts(s)
    lines = [line.split("\t") for line in text.splitlines()]
    assert [line[:3] for line in lines] == [["cifs", "//nas/my files", "/media/remote/nas"],
                                            ["cifs", "//nas/public", "/media/remote/public"],
                                            ["nfs", "srv:/data", "/media/remote/data"]]
    assert "p,w=d" not in text and "credentials=/etc/raspycnc/credentials-0" in lines[0][3]
    assert credentials == {"credentials-0": "username=me\npassword=p,w=d\ndomain=HOME\n"}
    assert lines[1][3].startswith("rw,") and "guest" in lines[1][3] and lines[2][3].startswith("ro,")
    assert builder.packages(s)[-2:] == ["cifs-utils", "nfs-common"]


@pytest.mark.parametrize("screen", ["waveshare35a", "official7"])
def test_bundle_starts(tmp_path, screen):
    if screen == "official7" and builder.findUic() is None:
        pytest.skip("needs pyside6-uic")
    bundle = tmp_path / "b.tar.gz"
    s = settings(screen=screen, raspycnc={"MAX_FEED": 1234, "BAUD": pycnc_config.BAUD}, ssh_key="ssh-ed25519 AAAA",
                 shares=[st.Share("smb", "//nas/x", "nas", "me", "sharepass")])
    builder.createBundle(s, str(bundle))
    with tarfile.open(bundle) as tar:
        assert {info.uid for info in tar} == {0}
        tar.extractall(tmp_path / "x", filter="data")
    root = tmp_path / "x"
    conf = dict(line.split("=", 1) for line in (root / "setup.conf").read_text().splitlines())
    assert conf["RPC_USER"] == "'cnc'" and conf["RPC_PASSWORD_HASH"].startswith("'$6$")
    assert (root / "credentials-0").exists() and (root / "files" / "raspycnc-launch").exists()
    config = json.loads((root / "config.json").read_text())
    assert config == {"MAX_FEED": 1234, "EXTRA_MOUNTPOINTS": ["/home/cnc/gcode", "/media/remote/nas", "/media/gcode"]}
    help_ = subprocess.run([sys.executable, "-m", "pi_image.reconfigure", "--help"], cwd=root / "app", stdout=subprocess.PIPE)
    assert help_.returncode == 0 and b"raspycnc-config" in help_.stdout  # has all the modules it needs
    assert (root / "files" / "raspycnc-config").exists()
    # the program must run from the copy, with the settings
    code = """
import os, sys
sys.argv = ['raspyCNC.py', '-d', '-f']
import pycnc_config, raspyCNC
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from pyJoy.JoyEvdev import InputHub
InputHub.disableReaders = True
assert pycnc_config.MAX_FEED == 1234 and raspyCNC.__file__.startswith(%r)
old = QApplication.exec
def run(*args):
    assert os.environ['QT_QPA_NO_SIGNAL_HANDLER'] == '1'  # stopping the service must not look like a crash
    QTimer.singleShot(1500, lambda: [w.close() for w in QApplication.topLevelWidgets()])
    QTimer.singleShot(2500, QApplication.quit)
    return old()
QApplication.exec = run
raspyCNC.main()
""" % str(root)
    env = dict(os.environ, RASPYCNC_CONFIG=str(root / "config.json"), QT_QPA_PLATFORM="offscreen",
               INVOCATION_ID="x")
    result = subprocess.run([sys.executable, "-c", code], cwd=root / "app", env=env, timeout=40,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    assert result.returncode == 0, result.stdout.decode()


@pytest.mark.parametrize("content", ['{"NOPE": 1}', '{"BAUD": "fast"}', '{"Qt": 1}', '{'])
def test_wrong_configuration_file(tmp_path, content):
    path = tmp_path / "c.json"
    path.write_text(content)
    before = dict(vars(pycnc_config))
    with pytest.raises(ValueError):
        pycnc_config._load_overrides(str(path))
    assert vars(pycnc_config) == before


# ---------------------------------------------------------------- image

@pytest.fixture
def dietpi(tmp_path, monkeypatch):
    """A small image like those of DietPi, served instead of the download"""
    raw = tmp_path / "dietpi.img"
    start = 2048
    fat = tmp_path / "fat"
    with open(fat, "wb") as f:
        f.truncate(40 * 1024 * 1024)
    subprocess.check_call(["mkfs.vfat", "-F", "32", str(fat)], stdout=subprocess.DEVNULL)
    with open(raw, "wb") as f:
        mbr = bytearray(512)
        mbr[446 + 4] = 0x0c
        mbr[446 + 8:446 + 16] = struct.pack("<II", start, 40 * 2048)
        mbr[510:] = b"\x55\xaa"
        f.write(mbr)
        f.seek(start * 512)
        f.write(fat.read_bytes())
    boot = BootPartition(str(raw))
    boot._run("mmd", "-i", boot.drive, "::overlays")
    for name, text in (("dietpi.txt", DIETPI_TXT), ("dietpi-wifi.txt", "aWIFI_SSID[0]=''\n"), ("config.txt", "x=1\n"),
                       ("cmdline.txt", "root=y\n")):
        boot.write(name, text)
    files = {}
    data = lzma.compress(raw.read_bytes(), preset=0)
    for model in st.MODELS.values():
        files[model.image + ".img.xz"] = data
        files[model.image + ".img.xz.sha256"] = (hashlib.sha256(data).hexdigest() + "  x\n").encode()

    class Response:
        def __init__(self, content):
            self.content, self.headers = content, {"Content-Length": str(len(content))}

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def read(self, n=-1):
            result, self.content = (self.content[:n], self.content[n:]) if n >= 0 else (self.content, b"")
            return result

    requests = []

    def fakeOpen(url):
        name = url.rsplit("/", 1)[1]
        requests.append(name)
        if name not in files:
            raise BuildError("offline")
        return Response(files[name])
    monkeypatch.setattr(builder, "_open", fakeOpen)
    files["requests"] = requests
    return files


@needs_mtools
def test_build(tmp_path, dietpi):
    output, cache = str(tmp_path / "out.img"), str(tmp_path / "cache")
    overlay = tmp_path / "lcd.dtbo"
    overlay.write_bytes(b"overlay")
    s = settings(screen="custom", custom_config="dtoverlay=lcd", custom_overlay=str(overlay), resolution="480x320")
    steps = []
    builder.build(s, output, lambda text, fraction: steps.append(text), cache=cache)
    assert steps[-1] == "Done" and os.stat(output).st_mode & 0o777 == 0o600
    boot = BootPartition(output)
    assert "AUTO_SETUP_AUTOMATED=1" in boot.read("dietpi.txt")
    assert "dtoverlay=lcd" in boot.read("config.txt") and boot.read("overlays/lcd.dtbo") == "overlay"
    assert boot.read("Automation_Custom_Script.sh").startswith("#!/bin/bash")
    boot._run("mcopy", "-i", boot.drive, "::raspycnc-setup.tar.gz", str(tmp_path / "b.tar.gz"))
    with tarfile.open(tmp_path / "b.tar.gz") as tar:
        assert {"setup.sh", "setup.conf", "app/raspyCNC.py", "files/raspycnc.service"} <= set(tar.getnames())
    # the second time, only the checksum is downloaded; without a connection, nothing
    del dietpi["requests"][:]
    builder.build(s, output, cache=cache)
    assert [name for name in dietpi["requests"] if name.endswith(".xz")] == []
    for name in [name for name in dietpi if name != "requests"]:
        del dietpi[name]
    builder.build(s, output, cache=cache)


@needs_mtools
def test_failed_build_leaves_nothing(tmp_path, dietpi):
    output, cache = tmp_path / "out.img", tmp_path / "cache"
    output.write_text("old")
    s = settings(screen="waveshare35a")
    with pytest.raises(Cancelled):
        builder.build(s, str(output), cancelled=lambda: True, cache=str(cache))
    name = st.MODELS[s.model].image + ".img.xz"
    dietpi[name] = b"damaged"
    with pytest.raises(BuildError, match="checksum"):
        builder.build(s, str(output), cache=str(cache))
    assert output.read_text() == "old" and os.listdir(cache) == [] and not os.path.exists(str(output) + ".part")


def test_missing_mtools(tmp_path, monkeypatch):
    monkeypatch.setattr(builder.shutil, "which", lambda name: None)
    with pytest.raises(BuildError, match="apt install mtools"):
        builder.build(settings(), str(tmp_path / "x.img"))


# ---------------------------------------------------------------- scripts for the Raspberry Pi

def test_shell_scripts_syntax():
    for name in os.listdir(builder.TARGET_DIR):
        path = os.path.join(builder.TARGET_DIR, name)
        if not os.path.isfile(path):
            continue
        with open(path) as f:
            first = f.readline()
        if "sh" in first and first.startswith("#!"):
            subprocess.check_call(["bash", "-n", path])


def test_find_framebuffer():
    find = load("raspycnc-launch").findFramebuffer
    screens = [[("BCM2708 FB", "/dev/fb0")], [("BCM2708 FB", "/dev/fb0"), ("ili9486drmfb", "/dev/fb1")]]
    calls = []

    def list_():
        return screens[min(len(calls), 1)]
    assert find(st.SCREENS["waveshare35a"].framebuffer, list_=list_, sleep=calls.append) == "/dev/fb1" and len(calls) == 1
    assert find(st.SCREENS["custom"].framebuffer, list_=list_, sleep=calls.append) == "/dev/fb1"
    assert find("vc4", timeout=1, list_=lambda: screens[0], sleep=calls.append) == "/dev/fb0"  # better than nothing
    assert find("vc4", timeout=1, list_=lambda: [], sleep=calls.append) is None


def test_calibration(qtbot, tmp_path):
    from PySide6.QtCore import QTimer
    module = load("touch_calibration.py")
    path = tmp_path / "matrix"
    widget = module.CalibrationWidget(str(path))
    qtbot.addWidget(widget)
    widget.resize(480, 320)

    def touch(target):  # a screen with swapped axes, mirrored x and margins
        x, y = target
        return 0.95 - 0.9 * y, 0.05 + 0.88 * x
    widget.show()
    assert not widget.findChildren(QTimer)  # it waits for the user, without a time limit
    for wrong in [(0.5, 0.5)] * 4:  # always the same point
        widget.addTouch(wrong)
    assert widget.touched == [] and "try again" in widget.message
    for _ in range(4):
        widget.addTouch(touch(widget.target()))
    widget.addTouch((0.1, 0.1))  # wrong check
    assert widget.matrix is None and not path.exists()
    for _ in range(5):
        widget.addTouch(touch(widget.target()))
    assert widget.saved and not widget.isVisible()
    matrix = [float(value) for value in path.read_text().split()]
    assert len(matrix) == 6
    for target in [(0, 0), (1, 1), (0.3, 0.8)]:
        assert module.applyMatrix(matrix, touch(target)) == pytest.approx(target, abs=1e-4)


# ---------------------------------------------------------------- raspycnc-update

@pytest.fixture
def pi(tmp_path, monkeypatch):
    """raspycnc-update with temporary folders, this copy of the program as the download, and no systemd"""
    module = load("raspycnc-update")
    base, etc = tmp_path / "opt", tmp_path / "etc"
    (base / "app").mkdir(parents=True)
    etc.mkdir()
    (base / "app" / "VERSION").write_text("oldcommit\n")
    (etc / "launch.conf").write_text('{"resizable": false}')
    (etc / "config.json").write_text('{"MAX_FEED": 1234}')
    source = tmp_path / "source" / "rasPyCNCv2-main"
    source.mkdir(parents=True)
    for name in builder.APP_FILES:
        shutil.copy(os.path.join(APP_DIR, name), source)
    for name in builder.APP_DIRS + ["pi_image"]:
        shutil.copytree(os.path.join(APP_DIR, name), source / name, ignore=shutil.ignore_patterns("__pycache__"))
    archive = tmp_path / "main.tar.gz"

    def pack():
        with tarfile.open(archive, "w:gz", format=tarfile.PAX_FORMAT, pax_headers={"comment": "newcommit"}) as tar:
            tar.add(source, source.name)

    def fakeOpen(path, *args):
        return open(str(tmp_path / "lock") if path == "/run/raspycnc-update.lock" else path, *args)

    def fakeRestart(wait=15):
        module.restarts.append(wait)
        return module.healthy

    def fakeRun(*command, **options):
        return "" if command[-1] == "packages" else realRun(*command, **options)  # don't look for Debian packages

    def update(*args):
        monkeypatch.setattr(sys, "argv", ["raspycnc-update"] + list(args))
        return module.main()

    pack()
    programs = tmp_path / "bin"  # dpkg-query only exists on Debian
    programs.mkdir()
    (programs / "dpkg-query").write_text("#!/bin/sh\n")
    (programs / "dpkg-query").chmod(0o755)
    monkeypatch.setenv("PATH", "%s:%s" % (programs, os.environ["PATH"]))
    realRun = module.run
    module.restarts, module.healthy = [], True
    monkeypatch.setattr(module, "BASE", str(base))
    monkeypatch.setattr(module, "ETC", str(etc))
    monkeypatch.setattr(module, "open", fakeOpen, raising=False)
    monkeypatch.setattr(module, "restart", fakeRestart)
    monkeypatch.setattr(module, "run", fakeRun)
    monkeypatch.setattr(module.os, "geteuid", lambda: 0)
    monkeypatch.setattr(module.os, "umask", lambda mask: None)
    monkeypatch.setattr(module.urllib.request, "urlopen", lambda url, timeout: open(archive, "rb"))
    module.update, module.pack, module.source = update, pack, source
    module.versions = lambda: [module.version(str(base / name)) for name in ("app", "app.old")]
    module.leftovers = lambda: [name for name in os.listdir(base) if name.startswith(".")]
    return module


def test_update_and_rollback(pi, capsys):
    assert pi.update("--check") == 0 and pi.versions() == ["oldcommit", "unknown"] and not pi.restarts
    assert pi.update("-y") == 0
    assert pi.versions() == ["newcommit", "oldcommit"]
    assert os.path.exists(os.path.join(pi.BASE, "app", "touch_calibration.py"))
    assert pi.update("-y") == 0 and "up to date" in capsys.readouterr().out and len(pi.restarts) == 1
    assert pi.update("--rollback", "-y") == 0
    assert pi.versions() == ["oldcommit", "newcommit"] and pi.leftovers() == []


def test_update_is_confirmed(pi, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda text: "")
    assert pi.update() == 1
    assert pi.versions()[0] == "oldcommit" and not pi.restarts and pi.leftovers() == []


def test_update_that_does_not_load(pi, capsys):
    with open(os.path.join(pi.ETC, "config.json"), "w") as f:
        f.write('{"REMOVED_SETTING": 1}')
    assert pi.update("-y") == 1
    assert "REMOVED_SETTING" in capsys.readouterr().err
    assert pi.versions()[0] == "oldcommit" and not pi.restarts and pi.leftovers() == []


def test_update_that_does_not_run(pi):
    pi.healthy = False
    assert pi.update("-y") == 1
    assert pi.versions()[0] == "oldcommit" and len(pi.restarts) == 2 and pi.leftovers() == []


def test_update_to_a_version_without_image_support(pi, capsys):
    shutil.rmtree(pi.source / "pi_image")
    pi.pack()
    assert pi.update("-y") == 1 and "doesn't support" in capsys.readouterr().err
    assert pi.versions()[0] == "oldcommit" and not pi.restarts


# ---------------------------------------------------------------- wizard

def test_wizard(qtbot, tmp_path, monkeypatch):
    from pi_image import wizard as wz
    s = settings(password="", wifi_country="CH")
    w = wz.ImageWizard(s)
    qtbot.addWidget(w)
    w.show()
    hardware, system, network, storage, raspycnc, create = w.pages_
    wz.select(hardware.screen, "waveshare35a")
    w.next()
    w.next()
    assert w.currentPage() is system and "password" in system.errors.text()
    system.password.setText("long enough")
    w.next()
    assert w.currentPage() is system and "different" in system.errors.text()
    system.password2.setText("long enough")
    w.next()
    wz.select(network.method, True)
    w.next()
    assert w.currentPage() is network and "gateway" in network.errors.text()
    wz.select(network.method, False)
    w.next()
    s.shares.append(st.Share("nfs", "nas:/x", "nas"))
    storage.refresh()
    w.next()
    raspycnc.widgets["MAX_FEED"].setValue(4500)
    raspycnc.widgets["CHECK_GCODE"].setChecked(False)
    w.next()
    assert w.currentPage() is create and st.validate(s) == []
    assert s.screen == "waveshare35a" and s.raspycnc == {"MAX_FEED": 4500, "CHECK_GCODE": False}

    built = []

    def fakeBuild(s, output, progress, cancelled):
        progress("Working", 0.5)
        if not built:
            built.append(None)
            raise BuildError("no internet")
        built.append((s, output))
    monkeypatch.setattr(wz, "build", fakeBuild)
    create.output.setText(str(tmp_path / "x.img"))
    create.createButton.click()
    qtbot.waitUntil(lambda: "no internet" in create.status.text())
    assert not create.isComplete() and not create.writeButton.isEnabled()
    create.createButton.click()
    qtbot.waitUntil(create.isComplete)
    opened = []
    monkeypatch.setattr(wz.WriteDialog, "exec", lambda dialog: opened.append(dialog.image))
    create.writeButton.click()
    assert opened == [str(tmp_path / "x.img")]
    assert built[1][0] == s and built[1][1].endswith("x.img")


def test_share_dialog(qtbot):
    from pi_image import wizard as wz
    dialog = wz.ShareDialog(st.Share())
    qtbot.addWidget(dialog)
    dialog.accept()
    assert not dialog.result() and dialog.errors.text()
    dialog.source.setText("\\\\nas\\gcode")
    dialog.name.setText("nas")
    dialog.accept()
    assert dialog.result() and dialog.share() == st.Share("smb", "//nas/gcode", "nas")


def test_command_line(tmp_path, monkeypatch, capsys):
    import create_image
    built = []
    monkeypatch.setattr(builder, "build", lambda s, output, progress: built.append(s))
    s = settings(shares=[st.Share("smb", "//nas/x", "nas", "me")])
    s.save(tmp_path / "s.json")
    monkeypatch.setenv("RASPYCNC_PASSWORD", "p1p1p1p1")
    monkeypatch.setenv("RASPYCNC_WIFI_PASSWORD", "p2")
    monkeypatch.setenv("RASPYCNC_SHARE_PASSWORD_1", "p3")
    assert create_image.buildFromFile(str(tmp_path / "s.json"), "x.img") == 0
    assert (built[0].password, built[0].wifi_password, built[0].shares[0].password) == ("p1p1p1p1", "p2", "p3")
    assert create_image.buildFromFile(str(tmp_path / "missing.json"), "x.img") == 1
