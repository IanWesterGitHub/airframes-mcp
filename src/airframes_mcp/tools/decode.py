"""decode_message: turn one ACARS message into readable fields (#5)."""

from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import MCPServer

from airframes_mcp.client import AirframesClient, AirframesError
from airframes_mcp.decoder import available, decode_many
from airframes_mcp.shaping import clean_flight_number
from airframes_mcp.tools import READ_ONLY


def register(mcp: MCPServer, api: AirframesClient) -> None:
    @mcp.tool(annotations=READ_ONLY)
    async def decode_message(
        message_id: int | None = None,
        label: str | None = None,
        text: str | None = None,
    ) -> dict[str, Any]:
        """Decode an ACARS message into readable fields, using Airframes' open-source
        ACARS decoder: e.g. a position report's position, altitude, route, temperature,
        wind and fuel; a progress report's destination, ETA and fuel; a flight plan's
        origin, destination and route.

        Args:
            message_id: An Airframes message id (the "id" in recent_messages,
                search_messages or flight_messages results). Or give label and text.
            label: ACARS label, e.g. "H1", "5Z", "16" (with text).
            text: The message text (with label).

        decodeLevel is "full", "partial" (some text left undecoded, shown as
        undecodedText) or "none" (the decoder doesn't know this message type; the raw
        text is still returned). Works without an API key.
        """
        ok, why = available()
        if not ok:
            return {"decoded": False, "error": why}
        msg: dict[str, Any] = {}
        if message_id is not None:
            try:
                raw = await api.get(f"/v1/messages/{int(message_id)}")
            except (AirframesError, ValueError) as e:
                return {"decoded": False, "error": str(e)}
            if not isinstance(raw, dict) or not raw.get("id"):
                return {"decoded": False, "error": f"Message {message_id} not found."}
            af = raw.get("airframe") if isinstance(raw.get("airframe"), dict) else {}
            msg = {"id": raw.get("id"), "timestamp": raw.get("timestamp"),
                   "tail": raw.get("tail") or af.get("tail"),
                   "flightNumber": clean_flight_number(raw.get("flightNumber")),
                   "label": raw.get("label"), "text": raw.get("text") or ""}
        elif label is not None and text is not None:
            msg = {"label": label.strip(), "text": text}
        else:
            return {"decoded": False, "error": "Give a message_id, or both label and text."}
        if not str(msg.get("text") or "").strip():
            return {"decoded": False, "message": msg, "note": "This message has no text to decode."}
        result = (await decode_many([msg]))[0]
        if result is None:
            return {"decoded": False, "message": msg, "error": "The decoder didn't respond."}
        out: dict[str, Any] = {
            "decoded": bool(result.get("decoded")),
            "decodeLevel": (result.get("decoder") or {}).get("level"),
            "decoder": (result.get("decoder") or {}).get("name"),
            "description": result.get("description"),
            "fields": [{"label": i.get("label"), "value": i.get("value")}
                       for i in result.get("items") or [] if i.get("label")],
            "message": {k: v for k, v in msg.items() if v not in (None, "")},
        }
        if result.get("remaining"):
            out["undecodedText"] = str(result["remaining"])[:600]
        if not out["decoded"]:
            out["note"] = "The decoder doesn't recognise this message type; the raw text is in message.text."
        return out
