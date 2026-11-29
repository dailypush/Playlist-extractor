"""Restore the configured Pi NAS mount without rebooting or unmounting it."""
import argparse
from pathlib import Path
import re
import subprocess

from .recovery import nas_probe

MOUNT = Path('/mnt/playlist-videos')
MOUNT_UNIT = r'mnt-playlist\x2dvideos.mount'
AUTOMOUNT_UNIT = r'mnt-playlist\x2dvideos.automount'


def mounted(path, table=Path('/proc/mounts')):
    """Read kernel metadata only; stat/is_mount can block on an offline NAS."""
    rows = [line.split() for line in table.read_text().splitlines()]
    return any(len(row) >= 3 and row[2] in ('cifs', 'smb3') and
               re.sub(r'\\([0-7]{3})', lambda m: chr(int(m[1], 8)), row[1]) == str(path)
               for row in rows)


def command(*args, timeout=5):
    return subprocess.run(['systemctl', *args], check=True, capture_output=True,
                          text=True, timeout=timeout).stdout.strip()


def recover(host):
    # Respect manual stops and completed queues; never start the scanner here.
    if command('show', 'playlist-extractor.service', '-p', 'ActiveState', '--value') not in ('active', 'activating'):
        return 'scanner_inactive'
    if mounted(MOUNT):
        return 'mounted'
    states = {unit: command('show', unit, '-p', 'ActiveState', '--value')
              for unit in (MOUNT_UNIT, AUTOMOUNT_UNIT)}
    if any(state not in ('inactive', 'failed', 'active') for state in states.values()):
        return 'mount_busy'
    if nas_probe(host) is not True:
        return 'nas_unavailable'
    for unit, state in states.items():
        if state == 'failed':
            command('reset-failed', unit)
    command('start', AUTOMOUNT_UNIT)
    # The fstab mount timeout is 30s; let systemd finish before the CLI timeout.
    command('start', MOUNT_UNIT, timeout=40)
    return 'restored' if mounted(MOUNT) else 'mount_unavailable'


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--nas-host', required=True)
    args = parser.parse_args(argv)
    try:
        print(recover(args.nas_host), flush=True)
        return 0
    except (OSError, subprocess.SubprocessError) as error:
        print(f'NAS mount recovery failed: {error}', flush=True)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
