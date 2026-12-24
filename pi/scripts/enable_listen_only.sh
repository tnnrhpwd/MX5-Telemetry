#!/bin/bash
# =============================================================================
# RETIRED: "Enable Listen-Only Mode for Production"
# =============================================================================
# This script used to overwrite /usr/local/bin/mx5-can-setup.sh with a version
# that put BOTH interfaces in listen-only mode (and used the old can0=HS
# mapping). That silently broke OBD-II MAF/ambient polling: the Pi must transmit
# 0x7DF on HS-CAN for those PIDs to answer.
#
# It is kept only so old notes fail safely instead of breaking the car.
# The canonical setup is pi/mx5-can-setup.sh, installed by deploy_remote.sh:
#   HS-CAN (can1): 500 kbps, listen-only OFF
#   MS-CAN (can0): 125 kbps, listen-only ON
# =============================================================================

set -u

echo "ERROR: enable_listen_only.sh is retired."
echo ""
echo "Production needs HS-CAN (can1) transmit enabled for OBD-II requests; only MS-CAN"
echo "(can0) is listen-only. This script no longer edits the CAN setup."
echo ""
echo "Install the canonical configuration with one of:"
echo "  sudo bash pi/setup_can_bus.sh           # first-time setup on the Pi"
echo "  sudo /usr/local/bin/mx5-can-setup.sh    # re-apply current config on the Pi"
echo "  .\\scripts\\push-hardware.ps1 -Targets pi  # deploy from the PC"
exit 1