#!/usr/bin/env python3
# rasPyCNCController - image for the Raspberry Pi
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
Creates a Raspberry Pi image, based on DietPi, that installs and starts rasPyCNC.

    python3 create_image.py                                      # graphical wizard
    python3 create_image.py --config my.json --output cnc.img    # without the wizard
    python3 create_image.py --config my.json --output cnc.img --write-sd    # and then write it to an SD card

The wizard can save its settings in a file for --config. Passwords are not saved: they are asked for, or read from the
environment variables RASPYCNC_PASSWORD, RASPYCNC_WIFI_PASSWORD and RASPYCNC_SHARE_PASSWORD_1, _2...
"""

import argparse
import getpass
import os
import shlex
import sys


def askPasswords(s):
    def ask(variable, text):
        value = os.environ.get(variable)
        return value if value is not None else getpass.getpass(text + ": ")

    s.password = s.password or ask("RASPYCNC_PASSWORD", "Password of the user " + s.username)
    if s.wifi:
        s.wifi_password = s.wifi_password or ask("RASPYCNC_WIFI_PASSWORD",
                                                 "Password of the WiFi network %s (empty: open)" % s.wifi_ssid)
    for n, share in enumerate(s.shares, 1):
        if share.username:
            share.password = share.password or ask("RASPYCNC_SHARE_PASSWORD_%d" % n, "Password for " + share.source)


def buildFromFile(config, output):
    from pi_image.builder import BuildError, build
    from pi_image.settings import ImageSettings

    last = [None]

    def progress(text, fraction):
        line = text if fraction is None else "%s: %d%%" % (text, fraction * 100)
        if line != last[0]:
            last[0] = line
            if sys.stdout.isatty():
                print("\r\033[K" + line, end="", flush=True)
            elif fraction in (None, 1.0):
                print(line, flush=True)

    try:
        s = ImageSettings.load(config)
        askPasswords(s)
        build(s, output, progress)
    except (BuildError, OSError, ValueError, TypeError) as e:
        print("\nError: %s" % e, file=sys.stderr)
        return 1
    print("\nCreated %s. To write it to an SD card: python3 write_sd_card.py %s" % (output, shlex.quote(output)))
    return 0


def main():
    parser = argparse.ArgumentParser(description="Create a Raspberry Pi image with rasPyCNC")
    parser.add_argument("--config", help="settings saved by the wizard")
    parser.add_argument("--output", help="image to create, without starting the wizard (needs --config)")
    parser.add_argument("--write-sd", action="store_true", help="then write the image to an SD card (needs --output)")
    args = parser.parse_args()
    if args.write_sd and not args.output:
        parser.error("--write-sd needs --output. In the wizard, use the button of the last page")
    if args.output:
        if not args.config:
            parser.error("--output needs --config")
        status = buildFromFile(args.config, args.output)
        if status == 0 and args.write_sd:
            import write_sd_card
            status = write_sd_card.interactive(args.output, graphical=True)
        return status
    from pi_image.wizard import runWizard
    return runWizard(args.config)


if __name__ == "__main__":
    sys.exit(main())
