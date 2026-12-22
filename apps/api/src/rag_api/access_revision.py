import hashlib
import json

from fastapi import HTTPException


def revision(entries, restricted=None):
    """Hash the exact editable set, independent of database row order."""
    payload = json.dumps([restricted, sorted(entries)], separators=(',', ':'))
    return hashlib.sha256(payload.encode()).hexdigest()


def check_revision(expected, current):
    if expected != current:
        raise HTTPException(409)
