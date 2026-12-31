# Raspberry Pi image

`create_image.py` creates an SD card image based on [DietPi](https://dietpi.com) (Debian Trixie). The Raspberry Pi
starts rasPyCNC by itself on the touchscreen, mounts USB sticks and remote folders, and can be reached with SSH.

![Wizard](images/image-wizard.png)

## Creating the image

You need a Linux PC with rasPyCNC's requirements, `openssl`, and mtools:

    sudo apt install mtools
    pip install -r requirements.txt
    python3 create_image.py

No root permissions are needed. The official DietPi image (about 200 MB) is downloaded, its checksum is verified, and
it is kept in `~/.cache/raspycnc-image`. The result is an `.img` file of about 1.1 GB (a Raspberry Pi starts from this,
not from an ISO file).

The wizard asks for:

- **the model**: Raspberry Pi 5, 4, 3, Zero 2 W or 2. The Raspberry Pi 1 and Zero are not supported;
- **the screen**, see [below](#screens);
- **the user** and password, the name on the network, time zone, keyboard, and SSH (on by default);
- **the network**: WiFi (WPA2 or open) or cable, automatic address (DHCP) or static;
- **G-code files**: remote folders (Windows/Samba or NFS) to mount at startup, and whether USB sticks are writable;
- **the settings of rasPyCNC**: serial port, input devices, speeds, probing, and what to do when the program is closed.

### Joypad

The buttons of joypads have different codes. In the page *rasPyCNC*, tab *Input devices*, click **Set up the joypad...**:

1. Connect the joypad to this computer, with the cable or the USB receiver that you will use on the Raspberry Pi. Its name
   is found automatically. *Name to look for* contains the full name: you can shorten it, so that similar joypads work too,
   e.g. `Gamepad` instead of `Logitech Gamepad F310`. It must remain a part of the name, without gaps. A warning appears if
   other devices of this computer match too. The devices of the Raspberry Pi may be different, so don't make it too short.
2. A drawing shows what to press next: the directions of the D-pad and of the sticks, then a button for each function. The
   button in the drawing is only a suggestion. *My joypad doesn't have it* skips a control, *Back* repeats the last one.
3. Click *Use this joypad*.

The settings are written to `/etc/raspycnc/config.json` in the image, where they replace those of `pycnc_config.py`. Your
local `pycnc_config.py` is not changed. If the joypad has a mode switch (e.g. X/D), leave it in the same position. Analog
triggers can't be used as buttons, unless the joypad also sends a button code for them. If the joypad isn't found, your
user may need the permission to read it: `sudo usermod -aG input $USER`, then log in again.

*Save the settings* writes them to a file, without the passwords. It can be opened again in the wizard, or used without
it:

    python3 create_image.py --config raspycnc-image.json --output raspycnc.img

> The image contains a hash of your password, the WiFi key and the passwords of the remote folders. Don't share it.

### Writing the SD card

When the image is ready, click **Write to an SD card...**, choose the card (4 GB or more) and confirm. The administrator
password is asked for in a window of the desktop (`pkexec`). The card is written, then read again and compared with the
image. Without the wizard, add `--write-sd` to the command above, or write any image later:

    python3 write_sd_card.py raspycnc.img                      # choose the card from a list
    python3 write_sd_card.py raspycnc.img --device /dev/sdX
    python3 write_sd_card.py --list                            # only show the cards

Don't start it with `sudo`: it asks for the password by itself. **Everything on the card is lost.** Only USB disks and SD
cards that the system doesn't use are offered, up to 256 GB (larger ones with `--large`). Check the size and the content
shown in the list: USB sticks and small USB disks are offered too.

You can also use another program, e.g. Raspberry Pi Imager: *Use custom*, without its customization.

## First boot

1. [Write the image](#writing-the-sd-card) to an SD card (4 GB or more).
2. Start the Raspberry Pi **with internet access**. DietPi updates itself, then rasPyCNC and its packages are installed.
   This can take a while, and the Raspberry Pi restarts by itself. Some SPI screens stay white or black until then.
3. With a resistive touchscreen, tap the crosses to calibrate it. rasPyCNC only starts when the calibration is finished. If
   the touchscreen doesn't work, skip it over SSH with `sudo raspycnc-calibrate --skip`.

If the installation of rasPyCNC fails (e.g. the internet connection is lost), it is repeated at the next boot. If the
setup of DietPi itself fails, it asks what to do on the screen: connect a keyboard, or log in with SSH. The logs are
`/var/log/raspycnc-setup.log` and `/var/lib/dietpi/logs/dietpi-firstrun-setup.log`.

## Using it

| To...                                  | Do this                                                              |
|----------------------------------------|----------------------------------------------------------------------|
| Load files from a USB stick            | Plug it in: it appears in the file list as `/media/usb/<name>`.      |
| Copy files over the network            | `scp part.nc cnc@<address>:gcode/`                                   |
| Find the remote folders                | `/media/remote/<name>` in the file list. If the server is off, the Raspberry Pi tries again every 30 seconds. |
| Change the settings, the screen or the joypad | `sudo raspycnc-config` (see [below](#changing-the-settings))   |
| Calibrate the touchscreen again        | `sudo raspycnc-calibrate`                                            |
| Update rasPyCNC                        | `sudo raspycnc-update` (see [below](#updating))                      |
| See the messages of the program        | `journalctl -u raspycnc`                                             |
| Stop the program without switching off | `sudo systemctl stop raspycnc`                                       |

By default, closing the program with **X** switches the Raspberry Pi off. USB sticks are mounted read-only unless you
choose otherwise, so they can be unplugged at any time. FAT, exFAT, NTFS and ext4 are supported.

The users `root` and `dietpi` get a random password: log in with your own user, and use `sudo`.

## Changing the settings

Log in with SSH and start the text wizard:

    sudo raspycnc-config

It goes through these steps. Enter skips a step and keeps its settings:

- **the screen**: type of screen and driver, rotation by 180°, resolution (HDMI);
- **the calibration of the touchscreen**, which can be repeated at the next start;
- **the settings of rasPyCNC**: serial port, input devices, speeds and probing;
- **the joypad**: connect it to the Raspberry Pi, and press its buttons when asked. rasPyCNC must be stopped for this step,
  because it uses the joypad: the wizard asks first, and starts it again at the end;
- **the system**: what to do when the program is closed, and whether USB sticks are writable.

At the end it shows the changes and asks before it writes them: until then, Ctrl-C leaves everything as it was. The previous
files are kept with the extension `.bak`. A change of the screen needs a restart of the Raspberry Pi, the others only of
rasPyCNC. **A running job is interrupted by both.** If the new screen doesn't work, log in with SSH and choose another one.

Other settings of pycnc_config.py can be added to `/etc/raspycnc/config.json` by hand. The network, the time zone and the
keyboard are changed with `sudo dietpi-config`.

If your image was created before this wizard existed, run `sudo raspycnc-update` first, and start the wizard with
`cd /opt/raspycnc/app && sudo python3 -m pi_image.reconfigure`.

## Updating

`create_image.py` puts your local copy of rasPyCNC in the image, including changes that are not committed. On the
Raspberry Pi, this installs the latest version of the `main` branch on GitHub instead:

    sudo raspycnc-update              # asks before restarting the program
    sudo raspycnc-update --check      # only tells if there is a new version
    sudo raspycnc-update --rollback   # goes back to the version before the last update

Don't update during a job: the program is restarted, and the job is interrupted. The settings in `/etc/raspycnc` and the
calibration are kept. The new version is tried before the running one is replaced, and if it doesn't keep running, the
old one is restored. Your own changes are only in the update if you pushed them to GitHub.

Only the program is updated, not the scripts and services around it (`raspycnc-launch`, the USB and remote folders...):
for those, create a new image. Debian and DietPi are updated with `sudo apt upgrade` and `sudo dietpi-update`.

## Screens

| Screen                                   | Notes                                                                 |
|------------------------------------------|-----------------------------------------------------------------------|
| Official 7" (800x480, DSI)               | The first version. The Touch Display 2 is not supported: its picture would be sideways. |
| Waveshare 4.3" (800x480, DSI)            |                                                                       |
| 3.5" SPI, 480x320: Waveshare (A) and similar | ILI9486 controller with a resistive touchscreen. If the picture is wrong, try the *PiScreen* entry. |
| OzzMaker PiScreen 3.5"                   | The same connections, with the older driver.                          |
| Adafruit PiTFT 3.5" resistive            |                                                                       |
| HDMI                                     | The touchscreen must be connected by USB. Choose the resolution if the screen doesn't report it. |
| Other                                    | Enter the lines for `config.txt` from the manufacturer, and its overlay file (`.dtbo`) if there is one. |

With 480x320 the normal screens of rasPyCNC are used, otherwise the resizable ones.

## How it works

Only the FAT boot partition of the DietPi image is changed, with mtools: `dietpi.txt` and `dietpi-wifi.txt` (unattended
setup), `config.txt` and `cmdline.txt` (screen), and `raspycnc-setup.tar.gz` with rasPyCNC and the scripts in
`pi_image/target`:

- `Automation_Custom_PreScript.sh` is run by DietPi at the first boot. It moves the archive from the SD card's readable
  partition to `/var/lib/raspycnc-setup`, and creates the user.
- `Automation_Custom_Script.sh` is run at the end of DietPi's setup, and calls `setup.sh install`: packages, program
  (`/opt/raspycnc/app`), configuration (`/etc/raspycnc`), services. `/var/lib/raspycnc-setup` is then deleted.
- `raspycnc.service` starts `raspycnc-launch`, which finds the framebuffer of the screen by the name of its driver, runs
  the calibration if needed, and starts the program with Qt's `linuxfb` platform.
- `99-raspycnc-usb.rules` starts `raspycnc-usb@.service` for each USB partition; `raspycnc-remote-mounts.service` mounts
  the remote folders.
