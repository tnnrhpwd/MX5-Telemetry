#!/usr/bin/env python3
"""Verify the production CAN interface flags.

The production split is:
  can1 (HS-CAN, 500 kbps): UP and transmitting allowed (OBD-II requests need TX)
  can0 (MS-CAN, 125 kbps): UP and LISTEN-ONLY

This replaces the old "both interfaces listen-only" check, which described the
old can0=HS wiring and would have told you to break MAF/ambient polling.
"""

import subprocess
import sys

RED = '\033[91m'
GREEN = '\033[92m'
YELLOW = '\033[93m'
CYAN = '\033[96m'
RESET = '\033[0m'
BOLD = '\033[1m'


def check_interface(interface):
    """Return (exists, up, listen_only, error)."""
    try:
        result = subprocess.run(
            ['ip', '-details', 'link', 'show', interface],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if result.returncode != 0:
            return False, False, False, "Not found"
        output = result.stdout
        return True, ('UP' in output), ('LISTEN-ONLY' in output), ""
    except Exception as e:  # noqa: BLE001 - diagnostic helper
        return False, False, False, str(e)


def main():
    print(f"\n{CYAN}{BOLD}{'=' * 60}{RESET}")
    print(f"{CYAN}{BOLD}{'Production CAN Interface Verification'.center(60)}{RESET}")
    print(f"{CYAN}{BOLD}{'=' * 60}{RESET}\n")

    all_good = True
    checks = [
        ('can1', 'HS-CAN', False),
        ('can0', 'MS-CAN', True),
    ]
    for iface, label, want_listen_only in checks:
        exists, up, listen_only, error = check_interface(iface)
        if not exists:
            print(f"{RED}x {iface} ({label}): not found ({error}){RESET}")
            all_good = False
            continue
        if not up:
            print(f"{RED}x {iface} ({label}): DOWN{RESET}")
            all_good = False
            continue
        if listen_only == want_listen_only:
            mode = "listen-only" if want_listen_only else "transmit enabled"
            print(f"{GREEN}v {iface} ({label}): UP, {mode}{RESET}")
        else:
            want = "LISTEN-ONLY" if want_listen_only else "transmit enabled (not LISTEN-ONLY)"
            print(f"{RED}x {iface} ({label}): expected {want}{RESET}")
            all_good = False

    print()
    if all_good:
        print(f"{GREEN}{BOLD}Production CAN configuration is correct.{RESET}")
        print(f"{GREEN}  HS-CAN can1 can transmit OBD-II requests; MS-CAN can0 is listen-only.{RESET}\n")
        return 0

    print(f"{RED}{BOLD}Configuration needs update{RESET}")
    print(f"{YELLOW}  On the Pi run: sudo /usr/local/bin/mx5-can-setup.sh{RESET}")
    print(f"{YELLOW}  Or from the PC: .\\scripts\\push-hardware.ps1 -Targets pi{RESET}\n")
    return 1


if __name__ == '__main__':
    sys.exit(main())