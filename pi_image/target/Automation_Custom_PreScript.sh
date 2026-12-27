#!/bin/bash
# Run by DietPi at the first boot, before the network is up
set -eu
umask 077
mkdir -p /var/lib/raspycnc-setup
tar -xzf /boot/firmware/raspycnc-setup.tar.gz -C /var/lib/raspycnc-setup --no-same-owner
rm -f /boot/firmware/raspycnc-setup.tar.gz
bash /var/lib/raspycnc-setup/setup.sh user
