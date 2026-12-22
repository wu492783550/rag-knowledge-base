"""Compatibility entry for the original workspace launcher."""
import subprocess
from pathlib import Path

if __name__ == '__main__':
    launcher = Path(__file__).resolve().parents[1] / 'start-knowledge-base.cmd'
    raise SystemExit(subprocess.call([str(launcher)]))
