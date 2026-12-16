#!/usr/bin/env python3
"""Hook de ciclo de vida do Antigravity para o Konoha Agent Office (UDP <1ms, zero tokens)."""

from __future__ import annotations

import json
import os
import socket
import sys
from pathlib import Path
from typing import Any

OFFICE_HOST = os.environ.get("AGENT_OFFICE_HOST", "127.0.0.1")
OFFICE_UDP_PORT = int(os.environ.get("AGENT_OFFICE_UDP_PORT", "4322"))


def send_udp(payload: dict[str, Any]) -> None:
    try:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.sendto(raw, (OFFICE_HOST, OFFICE_UDP_PORT))
    except OSError:
        pass


def _extract_file_path(args: dict[str, Any]) -> str:
    for key in ("Path", "path", "TargetFile", "targetFile", "file", "File", "ScriptPath"):
        val = args.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def _short_name(path_str: str) -> str:
    return Path(path_str).name or path_str


def build_event(hook_data: dict[str, Any]) -> dict[str, Any] | None:
    event_name = str(hook_data.get("hookEventName") or "")
    cwd = hook_data.get("cwd") or ""
    workspaces = hook_data.get("workspacePaths")
    conversation_id = str(hook_data.get("conversationId") or hook_data.get("conversation_id") or "")
    transcript_path = str(hook_data.get("transcriptPath") or hook_data.get("transcript_path") or "")
    base_ctx: dict[str, Any] = {
        "source": "hook",
        "cwd": cwd,
        "workspacePaths": workspaces if isinstance(workspaces, list) else [],
        "conversation_id": conversation_id,
        "transcript_path": transcript_path,
    }

    if event_name == "SessionStart":
        return {**base_ctx, "type": "session_start"}

    if event_name == "PreInvocation":
        inv_num = hook_data.get("invocationNum", 0)
        if inv_num != 0:
            return None
        return {
            **base_ctx,
            "type": "working",
            "state": "working",
            "action_kind": "plan",
            "agent": "kakashi",
            "message": "Analisando solicitação...",
        }

    if event_name == "Stop":
        return {
            **base_ctx,
            "type": "turn_done",
            "reason": str(hook_data.get("terminationReason") or ""),
        }

    if event_name == "PostToolUse":
        tool_call = hook_data.get("toolCall") or {}
        tool_name = str(tool_call.get("name") or "").lower()
        args = tool_call.get("args")
        if not isinstance(args, dict):
            args = {}

        if not tool_name or "office_update" in tool_name:
            return None

        has_error = bool(hook_data.get("error"))
        file_path = _extract_file_path(args)
        short = _short_name(file_path) if file_path else ""

        if any(k in tool_name for k in ("write_file", "write_to_file", "edit_file", "replace", "create_or_update")):
            msg = f"Erro em {short}" if (has_error and short) else (f"Editando {short}" if short else "Editando arquivo")
            return {
                **base_ctx,
                "type": "file_change" if file_path else "working",
                "state": "working",
                "action_kind": "code",
                "file": file_path,
                "message": msg,
            }

        if any(k in tool_name for k in ("read_file", "view_file", "list_dir", "find_by_name", "grep_search")):
            msg = f"Lendo {short}" if short else "Inspecionando código"
            return {
                **base_ctx,
                "type": "working",
                "state": "working",
                "action_kind": "read",
                "agent": "neji",
                "message": msg,
            }

        if "run_command" in tool_name:
            cmd = str(args.get("CommandLine") or args.get("command") or "").lower()
            if any(t in cmd for t in ("pytest", "unittest", "test")):
                agent, msg = "hinata", "Executando testes"
            elif "git " in cmd:
                agent, msg = "tenten", "Executando Git"
            elif "python" in cmd:
                agent, msg = "naruto", "Executando Python"
            else:
                agent, msg = "minato", "Executando terminal"
            if has_error:
                msg = f"Falha: {msg}"
            return {
                **base_ctx,
                "type": "working",
                "state": "working",
                "action_kind": "code",
                "agent": agent,
                "message": msg,
            }

        if any(k in tool_name for k in ("search_web", "read_url", "fetch", "browser")):
            return {
                **base_ctx,
                "type": "working",
                "state": "working",
                "action_kind": "search",
                "agent": "jiraiya",
                "message": "Pesquisando referências",
            }

        if any(k in tool_name for k in ("subagent", "workflow", "swarm")):
            return {
                **base_ctx,
                "type": "working",
                "state": "working",
                "action_kind": "orchestrate",
                "agent": "shikamaru",
                "message": "Orquestrando agentes",
            }

        if "mcp" in tool_name:
            return {
                **base_ctx,
                "type": "working",
                "state": "working",
                "action_kind": "code",
                "agent": "tobirama",
                "message": "Consultando MCP",
            }

        return {
            **base_ctx,
            "type": "working",
            "state": "working",
            "action_kind": "code",
            "agent": "kakashi",
            "message": f"Passo: {tool_name[:28]}",
        }

    return None


def main() -> None:
    try:
        sys.stdin.reconfigure(encoding="utf-8")
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    try:
        raw = sys.stdin.read()
        if raw.strip():
            data = json.loads(raw)
            if isinstance(data, dict):
                ev = build_event(data)
                if ev:
                    send_udp(ev)
    except Exception:
        pass

    sys.stdout.write("{}\n")
    sys.stdout.flush()


if __name__ == "__main__":
    main()
