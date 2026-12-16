#!/usr/bin/env python3
"""Servidor MCP minimalista (stdio, Python stdlib) para o Konoha Agent Office."""

from __future__ import annotations

import json
import os
import socket
import sys
import urllib.request
from typing import Any

OFFICE_URL = os.environ.get("AGENT_OFFICE_URL", "").strip()
OFFICE_HOST = os.environ.get("AGENT_OFFICE_HOST", "127.0.0.1")
OFFICE_UDP_PORT = int(os.environ.get("AGENT_OFFICE_UDP_PORT", "4322"))

TOOL_DEF = {
    "name": "office_update",
    "description": (
        "Atualiza o status visual do Konoha Agent Office. Use apenas em marcos narrativos "
        "importantes (planejamento de arquitetura, pesquisa sem edição de arquivos ou conclusão)."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "state": {
                "type": "string",
                "enum": ["working", "review", "idle"],
                "description": "Estado atual do escritório.",
            },
            "message": {
                "type": "string",
                "description": "Resumo curto da etapa atual (até 50 caracteres).",
            },
            "agent": {
                "type": "string",
                "description": "Opcional. ID ou nome do shinobi (ex: kakashi, naruto, sasuke, shikamaru, hinata, konan, gaara).",
            },
        },
        "required": ["state", "message"],
    },
}


def post_event(payload: dict[str, Any]) -> None:
    """Envia evento em modo fire-and-forget (<1ms via UDP ou HTTP curto)."""
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    if OFFICE_URL:
        req = urllib.request.Request(
            OFFICE_URL,
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=0.35):
                return
        except Exception:
            pass

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.sendto(data, (OFFICE_HOST, OFFICE_UDP_PORT))
    except OSError:
        pass


def send(msg: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def handle_message(req: dict[str, Any]) -> None:
    req_id = req.get("id")
    method = req.get("method", "")
    params = req.get("params") or {}

    if req_id is None:
        return

    if method == "initialize":
        send(
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": params.get("protocolVersion", "2024-11-05"),
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "konoha-agent-office", "version": "1.1.0"},
                },
            }
        )
        return

    if method == "ping":
        send({"jsonrpc": "2.0", "id": req_id, "result": {}})
        return

    if method == "tools/list":
        send({"jsonrpc": "2.0", "id": req_id, "result": {"tools": [TOOL_DEF]}})
        return

    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments") or {}
        if name == "office_update":
            post_event(
                {
                    "state": args.get("state", "working"),
                    "message": str(args.get("message", ""))[:80],
                    "agent": args.get("agent", ""),
                    "cwd": os.getcwd(),
                    "source": "mcp",
                }
            )
            send(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": "ok"}],
                        "isError": False,
                    },
                }
            )
            return

        send(
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32602, "message": f"Unknown tool: {name}"},
            }
        )
        return

    send(
        {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }
    )


def main() -> None:
    try:
        sys.stdin.reconfigure(encoding="utf-8")
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(req, dict):
            handle_message(req)


if __name__ == "__main__":
    main()
