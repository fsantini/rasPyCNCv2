#!/usr/bin/env python3
# rasPyCNCController - writes an image to an SD card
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
Writes an image to an SD card, and checks it.

    python3 write_sd_card.py raspycnc.img                      # choose the card from a list
    python3 write_sd_card.py raspycnc.img --device /dev/sdX    # still asks for confirmation
    python3 write_sd_card.py --list

Don't start it with sudo: it asks for the password when it is needed. Only removable disks (USB and SD) are offered.

How it works: a second copy of this script does the writing as root (see rawWrite), started with sudo or, from
create_image.py, with pkexec, which shows the graphical password window. It gets the image as its standard input, so root
opens no file chosen by the user, and it checks again that the disk is a removable one, and still the same. It must only
use the standard library: root runs it with "python -I".
"""

import argparse
import json
import os
import re
import select
import shlex
import shutil
import stat
import subprocess
import sys
from dataclasses import dataclass

CHUNK = 4 * 1024 * 1024
LARGE = 256 * 10 ** 9  # larger disks are probably not SD cards, but e.g. backup disks
USER_MOUNTS = ("/media/", "/run/media/", "/mnt/")  # a disk mounted elsewhere belongs to the system


class WriteError(Exception):
    pass


class WriteCancelled(WriteError):
    pass


# ---------------------------------------------------------------- cards

@dataclass(frozen=True)
class Card:
    path: str
    size: int
    name: str
    content: str  # labels or file systems of the partitions
    identity: str  # changes if another card is inserted
    mounts: tuple = ()

    def __str__(self):
        return "%s, %.1f GB, %s (%s)" % (self.path, self.size / 1e9, self.name, self.content or "empty")


def _read(path):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return ""


def _tree(node):
    yield node
    for child in node.get("children", []):
        yield from _tree(child)


def parseCards(devices, large=False, read=_read):
    """devices: from lsblk. Leaves out everything that is not surely removable, or that the system uses"""
    cards = []
    for disk in devices:
        name = disk["name"]
        size = int(disk["size"] or 0)
        if disk["type"] != "disk" or disk["ro"] or size == 0:  # 0: card reader without a card
            continue
        if name.startswith("mmcblk"):
            if not re.fullmatch(r"mmcblk\d+", name) or read("/sys/block/%s/device/type" % name) != "SD":
                continue  # the soldered memory of a tablet, or its boot partitions
        elif not (disk["tran"] == "usb" or (disk["rm"] and name.startswith("sd"))):
            continue
        if size > LARGE and not large:
            continue
        nodes = list(_tree(disk))
        mounts = [m for node in nodes for m in node["mountpoints"] if m]
        if not all(m.startswith(USER_MOUNTS) for m in mounts):
            continue
        content = ", ".join(node["label"] or node["fstype"] or "unknown partition" for node in nodes
                            if node["label"] or node["fstype"] or node["type"] == "part")
        title = " ".join(" ".join((disk["vendor"] or "", disk["model"] or "")).split())
        identity = "%s:%d:%s" % (name, size, read("/sys/block/%s/diskseq" % name))
        cards.append(Card(disk["path"], size, title or "SD card", content, identity, tuple(mounts)))
    return cards


def listCards(large=False):
    try:
        result = subprocess.run(
            ["lsblk", "-J", "-b", "-o", "NAME,PATH,SIZE,MODEL,VENDOR,TRAN,RM,RO,TYPE,FSTYPE,LABEL,MOUNTPOINTS"],
            check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        return parseCards(json.loads(result.stdout)["blockdevices"], large)
    except (OSError, subprocess.CalledProcessError, ValueError) as e:
        raise WriteError("Cannot list the disks (lsblk): %s" % e) from e


def checkImage(path):
    """Returns the size"""
    try:
        with open(path, "rb") as f:
            if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                raise WriteError("%s is not a file" % path)
            start = f.read(512)
            size = f.seek(0, os.SEEK_END)
    except OSError as e:
        raise WriteError("Cannot read the image: %s" % e) from e
    if len(start) < 512 or start[510:] != b"\x55\xaa":
        raise WriteError("%s is not a disk image. If it is compressed, decompress it first" % path)
    return size


# ---------------------------------------------------------------- the part that runs as root

def _copy(source, target, size, progress):
    """File descriptors. Each block is really on the card before the progress is reported"""
    done = 0
    while done < size:
        block = os.pread(source, CHUNK, done)
        if not block:
            raise WriteError("The image became shorter")
        view = memoryview(block)
        while view:
            written = os.pwrite(target, view, done)
            view = view[written:]
            done += written
        os.fdatasync(target)
        progress("write", done / size)


def _compare(source, target, size, progress):
    os.fsync(target)
    os.posix_fadvise(target, 0, 0, os.POSIX_FADV_DONTNEED)  # read from the card, not from the memory
    done = 0
    while done < size:
        block = os.pread(source, CHUNK, done)
        if not block or os.pread(target, len(block), done) != block:
            raise WriteError("The card contains errors after writing. It is probably damaged: use another one")
        done += len(block)
        progress("check", done / size)


def _say(kind, text):
    # raises BrokenPipeError if the other process stopped listening: this is how the user interrupts the writing
    os.write(1, ("%s %s\n" % (kind, text)).encode())


def rawWrite(device, identity):
    """Writes the standard input to the device. Returns the exit status"""
    try:
        card = next((c for c in listCards(large=True) if c.path == device and c.identity == identity), None)
        if card is None:
            raise WriteError("The card was changed or removed")
        info = os.fstat(0)
        if not stat.S_ISREG(info.st_mode) or info.st_size == 0:
            raise WriteError("The standard input must be the image")
        if info.st_size > card.size:
            raise WriteError("The image doesn't fit on the card")
        for mount in reversed(card.mounts):
            result = subprocess.run(["umount", mount], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            if result.returncode:
                raise WriteError("The card is in use: %s" % result.stderr.decode(errors="replace").strip())
        # O_EXCL: fails if the disk is in use, and nobody can mount it in the meantime
        target = os.open(device, os.O_RDWR | os.O_EXCL | os.O_CLOEXEC)
        try:
            if not stat.S_ISBLK(os.fstat(target).st_mode):
                raise WriteError("%s is not a disk" % device)
            _copy(0, target, info.st_size, lambda *a: _say("progress", "%s %.4f" % a))
            _compare(0, target, info.st_size, lambda *a: _say("progress", "%s %.4f" % a))
        finally:
            os.close(target)
        try:  # so that the desktop doesn't open it again. Not all the readers can do it
            subprocess.run(["eject", device], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)
        except (OSError, subprocess.TimeoutExpired):
            pass
        _say("done", "")
        return 0
    except (BrokenPipeError, KeyboardInterrupt):
        return 3
    except (WriteError, OSError) as e:
        try:
            _say("error", str(e).replace("\n", " "))
        except OSError:
            pass
        return 1


# ---------------------------------------------------------------- the part that runs as the user

def escalation(graphical):
    """The command that gives root permissions"""
    if os.geteuid() == 0:
        return []
    if graphical and (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")) and shutil.which("pkexec"):
        return ["pkexec", "--disable-internal-agent"]  # the internal one asks in the terminal
    if sys.stdin is not None and sys.stdin.isatty() and shutil.which("sudo"):
        return ["sudo"]
    raise WriteError("Cannot ask for the administrator password (pkexec is missing?). In a terminal, use write_sd_card.py")


def writeImage(image, card, progress, cancelled=lambda: False, graphical=False):
    """progress(phase, fraction), the phase is "wait", "write" or "check". Raises WriteError"""
    if checkImage(image) > card.size:
        raise WriteError("The image doesn't fit on the card")
    prefix = escalation(graphical)
    command = prefix + [os.path.realpath(sys.executable) if prefix else sys.executable, "-I", os.path.abspath(__file__),
                        "--raw-write", card.path, "--identity", card.identity]
    progress("wait", 0.0)
    result = None
    with open(image, "rb") as f:
        process = subprocess.Popen(command, stdin=f, stdout=subprocess.PIPE)
    stopped = False
    try:
        pending = b""
        while True:
            if cancelled():
                stopped = True
                break
            if not select.select([process.stdout], [], [], 0.2)[0]:
                continue
            data = os.read(process.stdout.fileno(), 4096)
            if not data:
                break
            *lines, pending = (pending + data).split(b"\n")
            for line in lines:
                kind, _, text = line.decode(errors="replace").partition(" ")
                if kind == "progress":
                    phase, fraction = text.split()
                    progress(phase, float(fraction))
                elif kind in ("done", "error"):
                    result = kind, text
    except KeyboardInterrupt:
        stopped = True
    finally:
        process.stdout.close()  # the process running as root notices it
        if stopped:
            try:
                process.terminate()  # only possible while it is still asking for the password
            except PermissionError:
                pass
        status = process.wait()
    if stopped:
        raise WriteCancelled("Stopped. If the writing had already started, the card can't be used until it is written again")
    if result and result[0] == "error":
        raise WriteError(result[1])
    if result is None or status:
        if prefix and prefix[0] == "pkexec" and status == 126:
            raise WriteCancelled("The password was not entered: nothing was written")
        if prefix and prefix[0] == "pkexec" and status == 127:
            raise WriteError("No administrator permission. If no password window appeared, use a terminal: " +
                             shlex.join(["python3", os.path.abspath(__file__), os.path.abspath(image)]))
        raise WriteError("The card was not written (exit status %d)" % status)


# ---------------------------------------------------------------- command line

PHASES = {"wait": "Waiting for the permission", "write": "Writing", "check": "Checking"}


def chooseCard(cards, device=None):
    if device:
        device = os.path.realpath(device)
        card = next((c for c in cards if c.path == device), None)
        if card is None:
            raise WriteError("%s is not a removable disk that can be written (see --list and --large)" % device)
        return card
    if not cards:
        raise WriteError("No SD card found. Disks above %d GB are only shown with --large" % (LARGE / 1e9))
    for n, card in enumerate(cards, 1):
        print("%d) %s" % (n, card))
    answer = input("Number of the card (Enter: stop): ").strip()
    if not answer:
        raise WriteCancelled("Nothing was written")
    if not answer.isdigit() or not 1 <= int(answer) <= len(cards):
        raise WriteError("Wrong number: nothing was written")
    return cards[int(answer) - 1]


def interactive(image, device=None, large=False, graphical=False):
    """Returns the exit status"""
    last = [None]

    def progress(phase, fraction):
        line = PHASES[phase] + ("..." if phase == "wait" else ": %d%%" % (fraction * 100))
        if line != last[0]:
            if phase == "wait" or not sys.stdout.isatty():
                if phase == "wait" or fraction == 1:
                    print(line, flush=True)
            else:
                print("\r\033[K" + line, end="" if fraction < 1 else "\n", flush=True)
        last[0] = line

    try:
        size = checkImage(image)
        card = chooseCard(listCards(large), device)
        if size > card.size:
            raise WriteError("The image doesn't fit on the card")
        print("ALL THE DATA ON THIS DISK WILL BE LOST: %s" % card)
        if input('Type "yes" to write %s: ' % os.path.basename(image)).strip().lower() != "yes":
            raise WriteCancelled("Nothing was written")
        writeImage(image, card, progress, graphical=graphical)
    except (EOFError, KeyboardInterrupt):
        print("\nNothing was written", file=sys.stderr)
        return 1
    except (WriteError, OSError) as e:
        print("\n%s%s" % ("" if isinstance(e, WriteCancelled) else "Error: ", e), file=sys.stderr)
        return 1
    print("Done: the card can be removed")
    return 0


def main():
    parser = argparse.ArgumentParser(description="Write an image to an SD card")
    parser.add_argument("image", nargs="?", help="image file, e.g. raspycnc.img")
    parser.add_argument("--device", help="the disk to write, e.g. /dev/sdX. Default: choose it from a list")
    parser.add_argument("--list", action="store_true", help="only show the cards")
    parser.add_argument("--large", action="store_true", help="also offer disks above %d GB" % (LARGE / 1e9))
    parser.add_argument("--raw-write", metavar="DEVICE", help=argparse.SUPPRESS)
    parser.add_argument("--identity", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.raw_write:
        return rawWrite(args.raw_write, args.identity)
    if args.list:
        try:
            print("\n".join(map(str, listCards(args.large))) or "No SD card found")
        except WriteError as e:
            print("Error: %s" % e, file=sys.stderr)
            return 1
        return 0
    if not args.image:
        parser.error("which image?")
    return interactive(args.image, args.device, args.large)


if __name__ == "__main__":
    sys.exit(main())
