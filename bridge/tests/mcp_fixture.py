"""Disposable stdio MCP tool for the live server tests. No external services."""

import json
import sys


def send(**data):
    print(json.dumps({"jsonrpc": "2.0", **data}), flush=True)


def main(mode):
    if mode == "form":
        request = {
            "mode": "form",
            "message": "Choose sample",
            "requestedSchema": {
                "type": "object",
                "properties": {"count": {"type": "integer"}},
                "required": ["count"],
            },
        }
    else:
        request = {
            "mode": "url",
            "message": "Open external site",
            "url": "https://example.org/",
            "elicitationId": "00000000-0000-0000-0000-000000000001",
        }
    for line in sys.stdin:
        packet = json.loads(line)
        if "id" not in packet:
            continue
        method = packet.get("method")
        if method == "initialize":
            reply = {
                "protocolVersion": packet["params"]["protocolVersion"],
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "fixture", "version": "1"},
            }
        elif method == "tools/list":
            reply = {
                "tools": [
                    {
                        "name": "sample",
                        "description": "Request sample",
                        "inputSchema": {"type": "object", "properties": {}},
                        "annotations": {
                            "readOnlyHint": True,
                            "destructiveHint": False,
                            "openWorldHint": False,
                        },
                    }
                ]
            }
        elif method == "tools/call":
            pending = packet["id"]
            send(id="ask", method="elicitation/create", params=request)
            continue
        elif packet["id"] == "ask":
            send(
                id=pending,
                result={
                    "content": [
                        {"type": "text", "text": json.dumps(packet.get("result"))}
                    ]
                },
            )
            continue
        else:
            reply = {}
        send(id=packet["id"], result=reply)


if __name__ == "__main__":
    main(sys.argv[1])
