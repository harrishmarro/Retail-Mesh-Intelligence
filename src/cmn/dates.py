"""Explicit business-calendar and UTC conversion helpers for prepared sample data."""
from datetime import datetime,timezone
from math import ceil
from zoneinfo import ZoneInfo
def _business_zone():
    """America/Vancouver from the pinned `tzdata` package (requirements.txt), not the OS.

    zoneinfo prefers the operating system's tz database, whose version varies by
    machine. tzdata 2026.x records British Columbia's move to permanent UTC-7 from
    2026-11-01, so an older OS database gives a different UTC time on and after that
    date. Loading the pinned package keeps the prepared data reproducible everywhere.
    """
    try:
        from importlib.resources import files
        with files('tzdata.zoneinfo.America').joinpath('Vancouver').open('rb') as f:
            return ZoneInfo.from_file(f, key='America/Vancouver')
    except (ImportError, FileNotFoundError, ModuleNotFoundError):
        return ZoneInfo('America/Vancouver')
BUSINESS_ZONE = _business_zone()
def parse_utc(value):
    stamp=datetime.fromisoformat(value.replace('Z','+00:00'))
    if stamp.tzinfo is None:raise ValueError('Timestamp requires an explicit timezone')
    return stamp.astimezone(timezone.utc)
def utc_text(value):return value.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
def business_date(value):return parse_utc(value).astimezone(BUSINESS_ZONE).date().isoformat()
def intended_local_to_utc(value):
    """Fixture correction assumption: old clock readings represent local business hours."""
    wall=datetime.fromisoformat(value.replace('Z','')).replace(tzinfo=BUSINESS_ZONE)
    return utc_text(wall)
def billable_days(start,end):
    seconds=(parse_utc(end)-parse_utc(start)).total_seconds()
    if seconds<=0:raise ValueError('Rental return must be after collection')
    return max(1,ceil(seconds/86400))
