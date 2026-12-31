"""Opt-in policy for Deskrawl field pickups and the town merchant's second pass."""
from contextlib import contextmanager

from . import automation
from .device import DATA


def enabled():
    # Both scheduler workers and the standalone gray-4 loop use this saved
    # setting. Never infer consent from a missing file or an older session.
    if (DATA / 'DISABLE_CHESTS').exists():
        return False
    try:
        return automation.config(automation.ROOT)['settings'].get('deskrawl_auto_chests') is True
    except (ValueError, OSError):
        return False


def pending(farm):
    """Drop unsent work when disabled, but never erase a possible click receipt."""
    s = farm.session
    ctx = s.get('field_burst')
    intent = (ctx or {}).get('intent')
    if intent and intent.get('sent') != 0:
        return True
    if not (ctx or s.get('chest_check')):
        return False
    if enabled():
        return bool(s.get('chest_check'))
    s.pop('chest_check', None)
    s.pop('field_burst', None)
    # new_slots, pickup records and the separate warehouse job are retained.
    farm.persist()
    return False


@contextmanager
def permit_click():
    """Order the final opt-in check and dispatch against concurrent preference saves."""
    with automation.locked(automation.ROOT):
        yield enabled()
