"""Writing the image to an SD card. No disk is ever opened: the cards are files, or don't exist"""
import os
import stat
import sys

import pytest

import write_sd_card as sd


def disk(name, size=32 * 10 ** 9, **changes):
    values = dict(name=name, path="/dev/" + name, size=size, model="STORAGE DEVICE", vendor="Generic ", tran="usb", rm=True,
                  ro=False, type="disk", fstype=None, label=None, mountpoints=[None])
    values.update(changes)
    return values


def part(name, *mounts, **changes):
    return disk(name, **dict(dict(type="part", tran=None, mountpoints=list(mounts)), **changes))


SYSTEM = dict(tran="nvme", rm=False)


def read(path):
    return {"/sys/block/mmcblk0/device/type": "SD", "/sys/block/mmcblk1/device/type": "MMC"}.get(path, "7")


@pytest.mark.parametrize("device, offered", [
    (disk("sde"), True), (disk("sde", tran=None), True), (disk("mmcblk0", tran="mmc", rm=False), True),
    (disk("sde", children=[part("sde1", "/run/media/me/boot", "/media/x")]), True),
    (disk("sde", size=0), False), (disk("sde", ro=True), False), (disk("mmcblk1", tran="mmc"), False),
    (disk("mmcblk0boot0", tran="mmc"), False), (disk("nvme0n1", **SYSTEM), False), (disk("sda", tran="sata", rm=False), False),
    (disk("sr0", type="rom", tran="sata"), False), (disk("loop0", type="loop"), False), (disk("sde", size=10 ** 12), False),
    (disk("sde", children=[part("sde1", "/")]), False), (disk("sde", children=[part("sde1", "[SWAP]")]), False),
    (disk("sde", children=[part("sde1", None, children=[part("root", "/home", type="crypt")])]), False),
])
def test_only_cards_are_offered(device, offered):
    assert bool(sd.parseCards([device], read=read)) == offered


def test_card():
    device = disk("sde", children=[part("sde1", "/media/a", label="boot"), part("sde2", None, fstype="ext4"), part("sde3", None)])
    card, = sd.parseCards([device], read=read)
    assert str(card) == "/dev/sde, 32.0 GB, Generic STORAGE DEVICE (boot, ext4, unknown partition)"
    assert card.mounts == ("/media/a",) and card.identity == "sde:32000000000:7"
    assert sd.parseCards([disk("sde", size=10 ** 12)], large=True, read=read)


@pytest.fixture
def image(tmp_path):
    path = tmp_path / "x y.img"
    data = os.urandom(510) + b"\x55\xaa" + os.urandom(sd.CHUNK * 2)
    path.write_bytes(data)
    return path


def test_check_image(tmp_path, image):
    assert sd.checkImage(image) == sd.CHUNK * 2 + 512
    wrong = tmp_path / "x.xz"
    wrong.write_bytes(b"x" * 1000)
    for path in (wrong, tmp_path, tmp_path / "missing", "/dev/null"):
        with pytest.raises(sd.WriteError):
            sd.checkImage(path)


# ---------------------------------------------------------------- root's part, with a file as the card

@pytest.fixture
def raw(tmp_path, image, monkeypatch):
    """Runs rawWrite in this process. Returns (status, output)"""
    target = tmp_path / "card"
    target.write_bytes(b"old" * sd.CHUNK)
    card = sd.Card(str(target), sd.CHUNK * 3, "Fake", "", "id")
    monkeypatch.setattr(sd, "listCards", lambda large=False: [card])
    monkeypatch.setattr(sd.stat, "S_ISBLK", stat.S_ISREG)
    commands = []

    def run(command, **k):
        commands.append(command)
        return type("Result", (), dict(returncode=0, stderr=b""))
    monkeypatch.setattr(sd.subprocess, "run", run)
    said = []
    monkeypatch.setattr(sd, "_say", lambda kind, text: said.append((kind, text)))

    def start(identity="id"):
        saved = os.dup(0)
        with open(image, "rb") as f:
            os.dup2(f.fileno(), 0)
        try:
            return sd.rawWrite(str(target), identity), said
        finally:
            os.dup2(saved, 0)
            os.close(saved)
    start.target, start.commands = target, commands
    return start


def test_raw_write(raw, image):
    status, said = raw()
    data = image.read_bytes()
    assert status == 0 and said[-1][0] == "done" and ("progress", "check 1.0000") in said
    written = raw.target.read_bytes()
    assert written[:len(data)] == data and len(written) == 3 * sd.CHUNK
    assert raw.commands == [["eject", str(raw.target)]]


def test_raw_write_refuses_another_card(raw):
    before = raw.target.read_bytes()
    status, said = raw("other")
    assert status == 1 and said == [("error", "The card was changed or removed")] and raw.target.read_bytes() == before


def test_raw_write_finds_errors(raw, monkeypatch):
    pread = os.pread
    monkeypatch.setattr(sd.os, "pread", lambda fd, n, at: pread(fd, n, at) if fd == 0 else b"?" * n)
    status, said = raw()
    assert status == 1 and "damaged" in said[-1][1]


def test_raw_write_stops_if_nobody_listens(raw, monkeypatch):
    def broken(*args):
        raise BrokenPipeError
    monkeypatch.setattr(sd, "_say", broken)
    assert raw()[0] == 3


def test_raw_write_as_a_process_refuses_an_unknown_disk(image):
    """The real script, as root would run it"""
    with open(image, "rb") as f:
        result = sd.subprocess.run([sys.executable, "-I", sd.__file__, "--raw-write", "/dev/null", "--identity", "x"],
                                   stdin=f, stdout=sd.subprocess.PIPE)
    assert result.returncode == 1 and result.stdout == b"error The card was changed or removed\n"


# ---------------------------------------------------------------- the user's part

CARD = sd.Card("/dev/does-not-exist", 10 ** 9, "Fake", "", "id")


@pytest.fixture
def helper(tmp_path, monkeypatch):
    """Replaces pkexec with a script"""
    def install(code):
        path = tmp_path / "fake-pkexec"
        path.write_text("#!%s\nimport os, sys, time\n%s\n" % (sys.executable, code))
        path.chmod(0o755)
        monkeypatch.setattr(sd, "escalation", lambda graphical: ["pkexec"])
        popen = sd.subprocess.Popen
        monkeypatch.setattr(sd.subprocess, "Popen", lambda command, **k: popen([str(path)] + command[1:], **k))
    return install


def test_write_image(helper, image, tmp_path):
    helper("""
assert sys.argv[2:3] == ['-I'] and sys.argv[4:] == ['--raw-write', '/dev/does-not-exist', '--identity', 'id']
assert len(sys.stdin.buffer.read()) > 1000
print('progress write 0.5'); print('progress check 1.0'); print('done ')""")
    seen = []
    sd.writeImage(str(image), CARD, lambda *a: seen.append(a))
    assert seen == [("wait", 0.0), ("write", 0.5), ("check", 1.0)]


@pytest.mark.parametrize("code, error, text", [
    ("sys.exit(126)", sd.WriteCancelled, "password"), ("sys.exit(127)", sd.WriteError, "'"),
    ("print('error too bad'); sys.exit(1)", sd.WriteError, "too bad"), ("print('progress write 0.5')", sd.WriteError, "not written")])
def test_write_image_fails(helper, image, code, error, text):
    helper(code)
    with pytest.raises(sd.WriteError) as e:
        sd.writeImage(str(image), CARD, lambda *a: None)
    assert type(e.value) is error and text in str(e.value)


@pytest.mark.parametrize("ignoreTerm", [False, True])
def test_cancel(helper, image, ignoreTerm):
    """With the password window (can be terminated) and later (root: only notices that the pipe is closed)"""
    helper("import signal\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
           "while True:\n    os.write(1, b'progress write 0.1\\n'); time.sleep(0.05)" if ignoreTerm else "time.sleep(60)")
    calls = []
    with pytest.raises(sd.WriteCancelled):
        sd.writeImage(str(image), CARD, lambda *a: None, lambda: calls.append(1) or len(calls) > 3)


def test_escalation(monkeypatch):
    monkeypatch.setattr(sd.os, "geteuid", lambda: 1000)
    monkeypatch.setattr(sd.shutil, "which", lambda name: name)
    monkeypatch.setattr(sd.sys, "stdin", type("Tty", (), {"isatty": lambda self: True})())
    monkeypatch.setenv("DISPLAY", ":0")
    assert sd.escalation(True)[0] == "pkexec" and sd.escalation(False) == ["sudo"]
    monkeypatch.delenv("DISPLAY")
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    assert sd.escalation(True) == ["sudo"]
    monkeypatch.setattr(sd.sys, "stdin", None)
    with pytest.raises(sd.WriteError):
        sd.escalation(True)


def test_command_line(image, monkeypatch, capsys):
    written = []
    monkeypatch.setattr(sd, "listCards", lambda large=False: [CARD])
    monkeypatch.setattr(sd, "writeImage", lambda image, card, progress, graphical: written.append((card, graphical)))
    answers = iter(["1", "no", "", "7", "1", "yes", "yes"])
    monkeypatch.setattr("builtins.input", lambda text: next(answers))
    assert [sd.interactive(str(image)) for _ in range(3)] == [1, 1, 1] and written == []
    assert sd.interactive(str(image), graphical=True) == 0 and written == [(CARD, True)]
    assert sd.interactive(str(image), "/dev/sda") == 1
    assert sd.interactive(str(image), CARD.path) == 0


# ---------------------------------------------------------------- window

def test_dialog(qtbot, image, monkeypatch):
    from pi_image import sd_card_dialog as dlg
    cards = []
    monkeypatch.setattr(sd, "listCards", lambda large=False: list(cards))
    answer = [dlg.QMessageBox.StandardButton.No]
    monkeypatch.setattr(dlg.QMessageBox, "warning", staticmethod(lambda *a: answer[0]))
    results = [sd.WriteError("bad card"), None]
    started = []

    def fakeWrite(image, card, progress, cancelled, graphical):
        assert graphical
        started.append(card)
        progress("write", 0.5)
        if not results:
            while not cancelled():
                sd.select.select([], [], [], 0.01)
            raise sd.WriteCancelled("Stopped")
        error = results.pop(0)
        if error:
            raise error
    monkeypatch.setattr(sd, "writeImage", fakeWrite)
    d = dlg.WriteDialog(str(image))
    qtbot.addWidget(d)
    d.show()
    assert not d.writeButton.isEnabled()
    cards[:] = [CARD, sd.Card("/dev/other", 10 ** 9, "Fake", "", "id2")]
    d.refresh()
    assert not d.writeButton.isEnabled()  # must choose
    d.device.setCurrentIndex(2)
    cards.pop(0)
    d.refresh()
    assert d.device.currentData().path == "/dev/other"
    d.writeButton.click()
    assert started == []  # not confirmed
    answer[0] = dlg.QMessageBox.StandardButton.Yes
    for text in ("bad card", "Done"):
        d.writeButton.click()
        qtbot.waitUntil(lambda: not d.running())
        assert text in d.status.text()
    d.writeButton.click()
    qtbot.waitUntil(lambda: len(started) == 3)
    d.close()
    assert d.isVisible()
    qtbot.waitUntil(lambda: not d.running())
    assert d.status.text() == "Stopped" and d.closeButton.isEnabled()
    d.closeButton.click()
    assert not d.isVisible()
