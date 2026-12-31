#!/bin/bash
# rasPyCNC setup on the Raspberry Pi (runs as root). Written into the image by create_image.py.
#
#   setup.sh user      first boot, before the network is up: create the user, prepare the retry service
#   setup.sh install   after DietPi's own setup: install the packages and the program, then restart
#
# "install" can be run again: if it fails (e.g. no internet), raspycnc-setup.service repeats it at the next boot.
set -eu
umask 022

HERE=$(cd "$(dirname "$0")" && pwd)
LOG=/var/log/raspycnc-setup.log
FILES=$HERE/files
# shellcheck source=/dev/null
. "$HERE/setup.conf"  # RPC_USER, RPC_PASSWORD_HASH, RPC_PACKAGES

create_user() {
    id -u "$RPC_USER" >/dev/null 2>&1 || useradd -m -s /bin/bash "$RPC_USER"
    local group
    for group in sudo dialout input video render tty; do
        ! getent group "$group" >/dev/null || usermod -aG "$group" "$RPC_USER"
    done
    printf '%s:%s\n' "$RPC_USER" "$RPC_PASSWORD_HASH" | chpasswd -e
    local home
    home=$(getent passwd "$RPC_USER" | cut -d: -f6)
    install -d -o "$RPC_USER" -g "$RPC_USER" "$home/gcode"
    if [ -s "$HERE/authorized_keys" ]; then
        install -d -m 700 -o "$RPC_USER" -g "$RPC_USER" "$home/.ssh"
        install -m 600 -o "$RPC_USER" -g "$RPC_USER" "$HERE/authorized_keys" "$home/.ssh/authorized_keys"
    fi
}

install_files() {
    install -d /opt/raspycnc /etc/raspycnc /media/usb /media/remote
    rm -rf /opt/raspycnc/app
    cp -r "$HERE/app" /opt/raspycnc/app
    chown -R root:root /opt/raspycnc/app
    chmod -R u+rwX,go+rX,go-w /opt/raspycnc/app
    python3 -m compileall -q /opt/raspycnc/app || true
    # the calibration of the touchscreen is saved here by the program's user
    install -d -o "$RPC_USER" -g "$RPC_USER" /var/lib/raspycnc

    install -m 755 "$FILES"/raspycnc-launch "$FILES"/raspycnc-after-exit "$FILES"/raspycnc-usb-mount \
        "$FILES"/raspycnc-remote-mounts "$FILES"/raspycnc-calibrate "$FILES"/raspycnc-update \
        "$FILES"/raspycnc-config /usr/local/bin/
    install -m 644 "$FILES"/raspycnc.service "$FILES"/raspycnc-usb@.service "$FILES"/raspycnc-remote-mounts.service \
        /etc/systemd/system/
    install -m 644 "$FILES"/99-raspycnc-usb.rules /etc/udev/rules.d/
    install -m 644 "$HERE"/config.json "$HERE"/launch.conf /etc/raspycnc/
    install -m 600 "$HERE"/remote-mounts /etc/raspycnc/
    rm -f /etc/raspycnc/credentials-*
    local file
    for file in "$HERE"/credentials-*; do
        [ ! -e "$file" ] || install -m 600 "$file" /etc/raspycnc/
    done
    # run the program as the chosen user
    install -d /etc/systemd/system/raspycnc.service.d
    # and open its file list in the folder for the G-code files
    printf '[Service]\nUser=%s\nWorkingDirectory=-%s/gcode\n' "$RPC_USER" "$(getent passwd "$RPC_USER" | cut -d: -f6)" \
        > /etc/systemd/system/raspycnc.service.d/user.conf
}

retry() {
    local n
    for n in 1 2 3 4; do
        "$@" && return 0
        echo "Attempt $n of '$*' failed"
        sleep "${RPC_RETRY_DELAY:-15}"
    done
    return 1
}

do_install() {
    export DEBIAN_FRONTEND=noninteractive
    echo "=== $(date): installing rasPyCNC"
    dpkg --configure -a
    retry apt-get update
    # shellcheck disable=SC2086
    retry apt-get install -y --no-install-recommends $RPC_PACKAGES
    create_user  # again: DietPi sets the password of the "dietpi" user after "setup.sh user"
    install_files
    systemctl daemon-reload || true
    systemctl enable raspycnc.service
    [ ! -s /etc/raspycnc/remote-mounts ] || systemctl enable raspycnc-remote-mounts.service
    # DietPi waits for the network at every boot: needed for its setup, but it would delay the start of the program
    [ ! -x /boot/dietpi/func/dietpi-set_software ] || /boot/dietpi/func/dietpi-set_software boot_wait_for_network 0 || true
    systemctl disable getty@tty1.service || true  # the program uses this console
    systemctl disable raspycnc-setup.service || true
    rm -f /etc/systemd/system/raspycnc-setup.service
    echo "=== $(date): rasPyCNC installed"
}

case "${1:-}" in
user)
    create_user
    cat > /etc/systemd/system/raspycnc-setup.service <<EOF
[Unit]
Description=Repeat the installation of rasPyCNC if it was not completed
Wants=network-online.target
After=network-online.target

[Service]
Type=oneshot
TimeoutStartSec=infinity
# during the first boot, DietPi itself starts the installation
ExecCondition=/bin/sh -c 'test "\$(cat /boot/dietpi/.install_stage)" = 2'
ExecStart=$HERE/setup.sh install

[Install]
WantedBy=multi-user.target
EOF
    systemctl enable raspycnc-setup.service
    ;;
install)
    exec 9> /run/raspycnc-setup.lock
    flock -n 9 || { echo "The installation is already running"; exit 0; }
    # Not "if do_install": that would turn off "set -e" inside the function
    set +e
    (set -e; do_install) 2>&1 | tee -a "$LOG"
    status=${PIPESTATUS[0]}
    set -e
    if [ "$status" -ne 0 ]; then
        echo "*** The installation of rasPyCNC failed: see $LOG"
        echo "*** Check the network. It is repeated at the next boot, or now with: sudo $HERE/setup.sh install"
        exit 1
    fi
    cp "$LOG" /var/lib/raspycnc/setup.log  # /var/log is in RAM on DietPi
    # restart when DietPi has finished its own setup
    systemd-run --collect --unit=raspycnc-first-start /bin/sh -c \
        'while pgrep -f "[d]ietpi/dietpi-software" >/dev/null; do sleep 2; done; sleep 3; systemctl reboot'
    rm -rf "$HERE"  # contains passwords
    ;;
*)
    echo "Usage: $0 user|install" >&2
    exit 2
    ;;
esac
