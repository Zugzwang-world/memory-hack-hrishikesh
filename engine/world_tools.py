"""Static facts about the mock world's 29 tools: which app each belongs to, whether it only
reads or writes, and for writes whether other people can see the effect.

This is a table of facts, not a policy. Nothing here decides when to write, whom to message
or what to skip; callers read the table and decide. tests/test_world.py fails if this table
and the live world (tool names, and read/write kind from world/state.py) ever differ.

Audience of a tool:
  "none"      a read: the world is not changed
  "internal"  a write only the user sees (reminders, a ticket field change)
  "others"    a write other people can see: a message, email, invite, RSVP, cancel for
              everyone, or a comment

Unknown tool names are treated as writes that others can see (fail closed).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, FrozenSet, Iterable, Mapping, Optional, Tuple, Union

READ = "read"
WRITE = "write"

NONE = "none"
INTERNAL = "internal"
OTHERS = "others"


@dataclass(frozen=True)
class ToolInfo:
    name: str
    app: str
    kind: str                         # READ or WRITE
    audience: str                     # NONE for reads; INTERNAL or OTHERS for writes
    visible_args: Tuple[str, ...] = ()  # an INTERNAL write that becomes OTHERS when one of these args is non-empty


def _r(name: str, app: str) -> ToolInfo:
    return ToolInfo(name, app, READ, NONE)


def _w(name: str, app: str, audience: str, visible_args: Tuple[str, ...] = ()) -> ToolInfo:
    return ToolInfo(name, app, WRITE, audience, visible_args)


# Order matches the world's own tool order (GET /tools).
_ROWS: Tuple[ToolInfo, ...] = (
    # slack
    _r("slack_list_channels", "slack"),
    _r("slack_read_messages", "slack"),
    _r("slack_read_thread", "slack"),
    _r("slack_search_messages", "slack"),
    _w("slack_send_message", "slack", OTHERS),
    _w("slack_schedule_message", "slack", OTHERS),      # delivered to others later; DESIGN-ADJACENT, see notes/L5.md
    # calendar
    _r("calendar_list_events", "calendar"),
    _r("calendar_get_event", "calendar"),
    _r("calendar_find_free_slots", "calendar"),
    _w("calendar_create_event", "calendar", OTHERS),    # an invite when attendees are given; marked visible regardless
    _w("calendar_update_event", "calendar", OTHERS),    # attendees see changes; not in the brief's list, fail closed
    _w("calendar_cancel_event", "calendar", OTHERS),    # cancels for everyone
    _w("calendar_respond", "calendar", OTHERS),         # the organiser sees the RSVP
    # email
    _r("email_list", "email"),
    _r("email_search", "email"),
    _r("email_read_thread", "email"),
    _w("email_send", "email", OTHERS),
    _w("email_reply", "email", OTHERS),
    # docs
    _r("docs_search", "docs"),
    _r("docs_read", "docs"),
    _w("docs_comment", "docs", OTHERS),
    # tasks
    _r("tasks_list", "tasks"),
    _r("tasks_get", "tasks"),
    _r("tasks_search", "tasks"),
    _w("tasks_update", "tasks", INTERNAL, visible_args=("comment",)),  # internal, except a free-text comment
    # reminders
    _w("reminders_create", "reminders", INTERNAL),
    _r("reminders_list", "reminders"),
    _w("reminders_complete", "reminders", INTERNAL),
    # contacts
    _r("contacts_lookup", "contacts"),
)

TOOL_TABLE: Dict[str, ToolInfo] = {t.name: t for t in _ROWS}
TOOL_NAMES: Tuple[str, ...] = tuple(TOOL_TABLE)
APPS: Tuple[str, ...] = ("slack", "calendar", "email", "docs", "tasks", "reminders", "contacts")
READ_TOOLS: FrozenSet[str] = frozenset(n for n, t in TOOL_TABLE.items() if t.kind == READ)
WRITE_TOOLS: FrozenSet[str] = frozenset(n for n, t in TOOL_TABLE.items() if t.kind == WRITE)


def info(name: str) -> Optional[ToolInfo]:
    """The table row for `name`, or None when the name is not one of the 29 tools."""
    return TOOL_TABLE.get(name)


def is_known(name: str) -> bool:
    return name in TOOL_TABLE


def is_write(name: str) -> bool:
    """True for every write tool and for any name not in the table (fail closed)."""
    t = TOOL_TABLE.get(name)
    return t is None or t.kind == WRITE


def audience(name: str, args: Optional[Mapping[str, Any]] = None) -> str:
    """NONE for a read, INTERNAL or OTHERS for a write. Unknown names are OTHERS.

    When `args` is given, an INTERNAL write that carries free text other people would read
    (tasks_update with a comment) is reported as OTHERS.
    """
    t = TOOL_TABLE.get(name)
    if t is None:
        return OTHERS
    if t.audience == INTERNAL and args and any(args.get(k) for k in t.visible_args):
        return OTHERS
    return t.audience


def visible_to_others(name: str, args: Optional[Mapping[str, Any]] = None) -> bool:
    return audience(name, args) == OTHERS


def tools_for_apps(apps: Union[str, Iterable[str], None] = None) -> Tuple[str, ...]:
    """Tool names of the given apps (comma-separated string or iterable), in table order.
    None means all 29."""
    if apps is None:
        return TOOL_NAMES
    if isinstance(apps, str):
        apps = apps.split(",")
    want = {str(a).strip().lower() for a in apps if str(a).strip()}
    return tuple(n for n, t in TOOL_TABLE.items() if t.app in want)
