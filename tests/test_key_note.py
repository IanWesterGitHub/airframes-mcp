from airframes_mcp.client import AirframesClient
from airframes_mcp.server import KEY_NOTE, NO_KEY_NOTE, build_server


def _instructions(api_key):
    return build_server(AirframesClient(api_key=api_key)).instructions


def test_instructions_say_live_tools_available_with_key():
    text = _instructions("placeholder-key")
    assert KEY_NOTE in text and NO_KEY_NOTE not in text


def test_instructions_say_live_tools_unavailable_without_key():
    text = _instructions("")
    assert NO_KEY_NOTE in text and KEY_NOTE not in text
