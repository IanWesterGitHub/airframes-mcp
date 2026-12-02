"""Tool modules. Each module exposes register(mcp, api) and is listed in all_modules().

To add a new group of tools: create tools/<name>.py with a register() function,
then add it to all_modules() below.
"""

from mcp.types import ToolAnnotations

READ_ONLY = ToolAnnotations(
    read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=True
)


def all_modules():
    # Imported here to avoid a circular import (modules import READ_ONLY from this package).
    from airframes_mcp.tools import airframes, alerts, decode, flights, live, messages, stations

    return [airframes, messages, flights, live, stations, alerts, decode]
