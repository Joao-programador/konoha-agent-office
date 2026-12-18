#!/usr/bin/env python3
"""Konoha Agent Office HQ — servidor local HTTP/SSE + listener UDP multi-andar (Python stdlib)."""

from __future__ import annotations

import argparse
from collections import OrderedDict
from datetime import datetime
import hashlib
import json
import os
import queue
import re
import socket
import subprocess
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

DEFAULT_HTTP_PORT = int(os.environ.get("AGENT_OFFICE_PORT", "4321"))
DEFAULT_UDP_PORT = int(os.environ.get("AGENT_OFFICE_UDP_PORT", "4322"))
MAX_WATCH_FILES = 6000
MAX_RECENT_PROJECTS = 10
MAX_DIRTY_LIST = 40
MAX_CHAT_HISTORY = 60
MAX_LOGS_PER_FLOOR = 40
MAX_FLOORS = 12
MAX_TRACKED_TRANSCRIPTS = 16
MAX_TRANSCRIPT_TAIL_BYTES = 262_144
SESSION_TTL_SECONDS = 45.0
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

FLOOR_THEMES = ("konoha", "anbu", "cafe", "zen")
DEFAULT_THEME_SQUADS: dict[str, list[str]] = {
    "konoha": ["naruto", "kakashi", "konan", "itachi", "hinata", "sai"],
    "anbu": ["kakashi", "orochimaru", "tobirama", "sasuke", "minato", "karin"],
    "cafe": ["itachi", "gaara", "konan", "shikamaru", "rocklee", "killerbee"],
    "zen": ["sai", "jiraiya", "hashirama", "tsunade", "neji", "tenten"],
}

IGNORE_DIRS = {
    ".git",
    ".agent-office",
    ".planning",
    "__pycache__",
    ".venv",
    "venv",
    "env",
    "node_modules",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".tox",
    ".nox",
    "dist",
    "build",
    "target",
    "coverage",
    ".next",
    ".nuxt",
    ".idea",
    ".vscode",
    ".gemini",
}

GENERAL_AGENTS = ["naruto", "itachi", "sasuke", "kakashi", "shikamaru", "rocklee"]

# Mapeamento completo alinhado 1:1 com os 25 personagens de index.html
CHARACTER_ALIASES: dict[str, tuple[str, ...]] = {
    "naruto": ("01_naruto", "naruto"),
    "sasuke": ("02_sasuke", "sasuke"),
    "kakashi": ("03_kakashi", "kakashi"),
    "hashirama": ("04_hashirama", "hashirama"),
    "tsunade": ("05_tsunade", "tsunade"),
    "orochimaru": ("06_orochimaru", "orochimaru"),
    "minato": ("07_minato", "minato"),
    "gaara": ("08_gaara", "gaara"),
    "shikamaru": ("09_shikamaru", "shikamaru"),
    "hinata": ("10_hinata_lilas", "hinata_lilas", "hinata"),
    "rocklee": ("11_rock_lee", "rock_lee", "rock lee", "rocklee"),
    "sai": ("12_sai", "sai"),
    "itachi": ("13_akatsuki", "akatsuki", "itachi"),
    "tenten": ("14_hinata_bege", "hinata_bege", "hinata bege", "tenten"),
    "kabuto": ("15_kabuto", "kabuto"),
    "mightguy": ("16_might_guy", "might_guy", "might guy", "mightguy"),
    "tobirama": ("17_tobirama", "tobirama"),
    "jiraiya": ("18_sabio_pintura", "sabio", "sabio pintura", "jiraiya"),
    "konan": ("19_konan", "konan"),
    "neji": ("20_neji", "neji"),
    "kaguya": ("21_kaguya", "kaguya"),
    "yamato": ("22_tobirama_azul", "tobirama_azul", "tobirama azul", "yamato"),
    "obito": ("23_shinobi_faixa", "shinobi_faixa", "shinobi faixa", "obito"),
    "killerbee": ("24_killer_b", "killer_b", "killer b", "killerbee"),
    "karin": ("25_sarada", "sarada", "karin"),
}

ROSTER_FALLBACK_ORDER: list[str] = [
    "naruto",
    "itachi",
    "kakashi",
    "shikamaru",
    "rocklee",
    "hinata",
    "konan",
    "sasuke",
    *[
        a
        for a in CHARACTER_ALIASES
        if a not in {"naruto", "itachi", "kakashi", "shikamaru", "rocklee", "hinata", "konan", "sasuke"}
    ],
]

_RE_TEST_PATH = re.compile(
    r"(?:^|/)(?:tests?|__tests__|spec)(?:/|$)|(?:^|/)(?:test_[^/]+|[^/]+_test\.[^/]+|[^/]+\.(?:spec|test)\.[^/]+|conftest\.py|pytest\.ini)$"
)
_RE_SECURITY_PATH = re.compile(
    r"(?:^|[/._-])(?:auth|oauth|jwt|security|crypto|rbac|acl|perms?|permissions?|secrets?)(?:[/._-]|$)"
)
_RE_INFRA_PATH = re.compile(
    r"(?:^|/)(?:\.github|infra|deploy|ci|cd|k8s|helm|terraform|ansible)(?:/|$)"
)
_RE_UI_PATH = re.compile(
    r"(?:^|/)(?:ui|ux|views|templates|components|styles|frontend)(?:/|$)|(?:^|/)ui[_.-]"
)
_RE_ML_PATH = re.compile(
    r"(?:^|/)(?:ml|ai|data|datasets?|train|training|eval|notebooks?|analytics)(?:/|$)|(?:^|/|_)(?:train|predict|dataset|forecast)(?:_|\.)"
)
_RE_DB_PATH = re.compile(
    r"(?:^|/)(?:migrations?|alembic|db|database|schemas?|models?)(?:/|$)|(?:^|/)(?:schema|models|database)\."
)
_RE_DOCS_PATH = re.compile(
    r"(?:^|/)(?:docs?|documentation)(?:/|$)"
)

MANIFEST_JSON = json.dumps(
    {
        "name": "Konoha Agent Office HQ",
        "short_name": "Agent Office",
        "description": "Prédio multi-andar em pixel art para acompanhar múltiplas conversas no Antigravity.",
        "start_url": "/",
        "display": "standalone",
        "background_color": "#131210",
        "theme_color": "#C85A28",
        "icons": [
            {
                "src": "/icon.svg",
                "sizes": "any",
                "type": "image/svg+xml",
                "purpose": "any maskable",
            }
        ],
    },
    ensure_ascii=False,
).encode("utf-8")

ICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
    '<rect width="64" height="64" rx="14" fill="#1C1A18"/>'
    '<rect x="4" y="4" width="56" height="56" rx="11" fill="none" stroke="#C85A28" stroke-width="2.5"/>'
    '<path d="M32 32c0-3.5 2.8-6.2 6.2-6.2s6.3 2.7 6.3 6.2c0 7-5.6 12.5-12.5 12.5-9 0-16.2-7.3-16.2-16.2 '
    '0-10.4 8.4-18.8 18.8-18.8 11 0 19.9 8.9 19.9 19.9" '
    'fill="none" stroke="#E07340" stroke-width="4.5" stroke-linecap="round"/>'
    '<path d="M16 38.5L9.5 52.5 23.5 46" fill="none" stroke="#F5CAA3" stroke-width="4" '
    'stroke-linecap="round" stroke-linejoin="round"/>'
    "</svg>"
).encode("utf-8")


def _strip_accents(value: str) -> str:
    nfkd = unicodedata.normalize("NFKD", value)
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


def _build_alias_lookup() -> dict[str, str]:
    lookup: dict[str, str] = {}
    for canonical, aliases in CHARACTER_ALIASES.items():
        lookup[canonical] = canonical
        for raw in aliases:
            norm = _strip_accents(raw).strip().lower()
            lookup[norm] = canonical
            lookup[norm.replace(" ", "_")] = canonical
            lookup[norm.replace(" ", "").replace("_", "").replace("-", "")] = canonical
    return lookup


_ALIAS_LOOKUP = _build_alias_lookup()


def normalize_agent_id(ref: Any) -> str | None:
    """Resolve id, spriteId, alias ou nome de exibição para um dos 25 IDs canônicos."""
    if not ref:
        return None
    raw = _strip_accents(str(ref)).strip().lower()
    if not raw or raw == "auto":
        return None
    if raw in _ALIAS_LOOKUP:
        return _ALIAS_LOOKUP[raw]
    compact = raw.replace(" ", "").replace("_", "").replace("-", "")
    return _ALIAS_LOOKUP.get(compact)


def pick_agent_for_file(rel_path: str) -> str:
    """Escolhe um shinobi coerente com o caminho/extensão do arquivo alterado."""
    lower = rel_path.lower().replace("\\", "/")
    name = lower.rsplit("/", 1)[-1]
    ext = Path(name).suffix

    if _RE_TEST_PATH.search(lower):
        return "hinata"
    if _RE_SECURITY_PATH.search(lower):
        return "orochimaru"
    if (
        name in {"dockerfile", "makefile", "procfile", "jenkinsfile", "vagrantfile"}
        or name.startswith(("docker-compose", ".dockerignore"))
        or ext in {".ps1", ".bat", ".cmd", ".vbs", ".sh", ".bash", ".tf"}
        or _RE_INFRA_PATH.search(lower)
    ):
        return "minato"
    if (
        ext in {".css", ".scss", ".sass", ".less", ".html", ".htm", ".svg", ".jsx", ".tsx", ".vue", ".svelte"}
        or _RE_UI_PATH.search(lower)
    ):
        return "konan"
    if (
        ext in {".yml", ".yaml", ".toml", ".ini", ".cfg", ".conf", ".json", ".jsonc"}
        or name.startswith(".env")
        or name in {".gitignore", ".gitattributes", ".editorconfig"}
    ):
        return "tenten"
    if ext in {".ipynb", ".parquet", ".csv", ".tsv", ".feather", ".arrow"} or _RE_ML_PATH.search(lower):
        return "kaguya"
    if ext in {".sql", ".db", ".sqlite", ".sqlite3", ".prisma"} or _RE_DB_PATH.search(lower):
        return "gaara"
    if (
        ext in {".md", ".mdx", ".rst", ".txt", ".adoc"}
        or _RE_DOCS_PATH.search(lower)
        or name.split(".", 1)[0] in {"readme", "license", "changelog"}
    ):
        return "sai"

    idx = int(hashlib.md5(lower.encode("utf-8")).hexdigest(), 16) % len(GENERAL_AGENTS)
    return GENERAL_AGENTS[idx]


def _pick_theme_for_name(name: str, count_hint: int = 0) -> str:
    lower = _strip_accents(name or "").lower()
    if "agent-office" in lower or "konoha" in lower or "shinobi" in lower:
        return "konoha"
    if any(k in lower for k in ("auth", "sec", "oauth", "infra", "kernel", "cli", "mcp", "server")):
        return "anbu"
    if any(k in lower for k in ("bot", "chat", "api", "pay", "web", "app", "front", "ui")):
        return "cafe"
    if any(k in lower for k in ("doc", "zen", "plan", "study", "wiki", "note")):
        return "zen"
    return FLOOR_THEMES[count_hint % len(FLOOR_THEMES)]


def _is_broad_container(path: Path) -> bool:
    """Evita monitorar diretórios amplos demais (ex.: raiz do disco, HOME ou pasta pai de projetos)."""
    try:
        resolved = path.resolve()
    except OSError:
        return True
    home = Path.home().resolve()
    if resolved == resolved.parent or resolved == home:
        return True
    if resolved.name.lower() in {"desktop", "área de trabalho", "projetos", "projects", "documents", "documentos"}:
        if not (resolved / ".git").exists():
            return True
    return False


def resolve_project_root(candidate: str | Path | None, workspace_paths: list[str] | None = None) -> Path | None:
    """Encontra a raiz Git (ou pasta do workspace) a partir de cwd/workspacePaths."""
    candidates: list[Path] = []
    if workspace_paths:
        for wp in workspace_paths:
            if wp:
                candidates.append(Path(wp))
    if candidate:
        candidates.append(Path(candidate))

    for raw_path in candidates:
        try:
            p = raw_path.resolve()
        except OSError:
            continue
        if p.is_file():
            p = p.parent
        if not p.is_dir():
            continue

        cur = p
        home = Path.home().resolve()
        while cur != cur.parent and cur != home:
            if (cur / ".git").exists():
                return cur
            cur = cur.parent

        if not _is_broad_container(p):
            return p
    return None


_RE_USER_REQUEST = re.compile(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", re.DOTALL)
_RE_STRIP_BLOCKS = re.compile(
    r"<(?:ADDITIONAL_METADATA|USER_SETTINGS_CHANGE)>.*?</(?:ADDITIONAL_METADATA|USER_SETTINGS_CHANGE)>",
    re.DOTALL,
)
_RE_GOAL_MARKERS = re.compile(r"<!--\s*GOAL_(?:COMPLETE|CANCELLED)\s*-->")
_RE_SUBAGENT_MSG = re.compile(
    r"\[Message\][^\n]*?\bsender=([^\s\]]+)[^\n]*?\bcontent=(.*)",
    re.DOTALL,
)
_RE_MENTION = re.compile(r"@\[([^\]]+)\]")
_RE_SLASH_CMD = re.compile(r"^/[A-Za-z0-9][A-Za-z0-9_-]*(?:\s+(.*))?$")
_RE_TITLE_STRIP = re.compile(r"[`*_>#\[\]]+")


def _clean_user_text(raw: str) -> str:
    text = str(raw or "").strip()
    if not text or text.startswith("The following is a <SYSTEM_MESSAGE>"):
        return ""
    m = _RE_USER_REQUEST.search(text)
    if m:
        return m.group(1).strip()
    cleaned = _RE_STRIP_BLOCKS.sub("", text).strip()
    return cleaned


def _clean_assistant_text(raw: str) -> str:
    return _RE_GOAL_MARKERS.sub("", str(raw or "")).strip()


def _make_title_snippet(text: str, max_len: int = 38) -> str:
    for line in str(text or "").splitlines():
        raw = line.strip()
        if not raw:
            continue
        m_cmd = _RE_SLASH_CMD.match(raw)
        if m_cmd:
            raw = (m_cmd.group(1) or "").strip()
            if not raw:
                continue
        raw = _RE_MENTION.sub(
            lambda m: ""
            if m.group(1).strip().lower() == "quote"
            else m.group(1).replace("\\", "/").rstrip("/").rsplit("/", 1)[-1],
            raw,
        )
        s = _RE_TITLE_STRIP.sub("", raw).strip()
        s = re.sub(r"\s+", " ", s).strip(" :-.")
        if not s:
            continue
        if len(s) > max_len:
            return s[: max_len - 1].rstrip() + "…"
        return s
    return ""


def _root_key(path: Path | str | None) -> str:
    if path is None:
        return ""
    raw = str(path).strip()
    if not raw:
        return ""
    try:
        resolved = str(Path(raw).resolve())
    except OSError:
        resolved = raw
    return os.path.normcase(os.path.normpath(resolved))


def _extract_subagent_meta(raw: str) -> tuple[str, str] | None:
    """Detecta SYSTEM_MESSAGE enviado por um agente pai para um subagente (ignora task notifications)."""
    text = str(raw or "")
    m = _RE_SUBAGENT_MSG.search(text)
    if not m:
        return None
    sender = m.group(1).strip()
    if not sender or "/" in sender or sender.lower() in {"system", "user"}:
        return None
    content = m.group(2).replace("</SYSTEM_MESSAGE>", "").strip()
    if content.startswith(("Task id ", "[BROWSER_HOST_FACTS")):
        return None
    title_hint = _make_title_snippet(content, max_len=34) or "Subagente ativo"
    return sender, title_hint


def _parse_iso_ts(raw_ts: Any) -> float:
    if isinstance(raw_ts, (int, float)):
        return float(raw_ts)
    s = str(raw_ts or "").strip()
    if not s:
        return time.time()
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return time.time()


def _summarize_tool_calls(raw_calls: Any) -> list[str]:
    if not isinstance(raw_calls, list):
        return []
    out: list[str] = []
    for tc in raw_calls[:12]:
        if not isinstance(tc, dict):
            continue
        name = str(tc.get("name") or "").strip()
        if not name:
            continue
        args = tc.get("args")
        hint = ""
        if isinstance(args, dict):
            for key in ("Path", "path", "TargetFile", "CommandLine", "focus", "query", "Description"):
                val = args.get(key)
                if isinstance(val, str) and val.strip():
                    clean_v = val.strip()
                    if clean_v.startswith('"') and clean_v.endswith('"') and len(clean_v) >= 2:
                        try:
                            clean_v = json.loads(clean_v)
                        except json.JSONDecodeError:
                            clean_v = clean_v.strip('"')
                    if key in {"Path", "path", "TargetFile"}:
                        clean_v = Path(str(clean_v)).name or str(clean_v)
                    hint = str(clean_v)[:44]
                    break
        out.append(f"{name}: {hint}" if hint else name)
    return out


class TranscriptTailer:
    """Lê incrementalmente transcript_full.jsonl / transcript.jsonl por byte offset, isolado por floor_id."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._sources: dict[str, dict[str, Any]] = {}
        self._seen_keys: set[tuple[str, int, str]] = set()
        self._pending_thinking: dict[str, list[str]] = {}
        self._pending_tools: dict[str, list[str]] = {}

    def _resolve_target(self, raw_path: str) -> Path | None:
        if not raw_path:
            return None
        try:
            p = Path(raw_path)
        except OSError:
            return None
        if p.name == "transcript.jsonl":
            full_p = p.with_name("transcript_full.jsonl")
            if full_p.is_file():
                return full_p
        if p.is_file():
            return p
        return None

    def _parse_entry(self, entry: dict[str, Any], floor_id: str, conv_id: str, agent: str) -> dict[str, Any] | None:
        ev_type = str(entry.get("type") or "")
        step_idx = int(entry.get("step_index") or 0)
        ts = _parse_iso_ts(entry.get("created_at"))
        cid = conv_id or floor_id or "main"

        if ev_type == "SYSTEM_MESSAGE":
            if step_idx > 4:
                return None
            sub_meta = _extract_subagent_meta(entry.get("content") or "")
            if not sub_meta:
                return None
            parent_id, title_hint = sub_meta
            if conv_id and parent_id == conv_id:
                return None
            key = (cid, step_idx, "subagent_meta")
            if key in self._seen_keys:
                return None
            self._seen_keys.add(key)
            return {
                "id": f"{cid}:{step_idx}:meta",
                "kind": "floor_meta",
                "floor_id": floor_id,
                "conversation_id": conv_id,
                "is_subagent": True,
                "parent_conv_id": parent_id,
                "title_hint": title_hint,
                "timestamp": ts,
            }

        if ev_type == "USER_INPUT":
            text = _clean_user_text(entry.get("content") or "")
            if not text:
                return None
            key = (cid, step_idx, "user")
            if key in self._seen_keys:
                return None
            self._seen_keys.add(key)
            self._pending_thinking.pop(cid, None)
            self._pending_tools.pop(cid, None)
            return {
                "id": f"{cid}:{step_idx}:user",
                "kind": "chat",
                "role": "user",
                "floor_id": floor_id,
                "conversation_id": conv_id,
                "agent": "user",
                "text": text[:12000],
                "title_hint": _make_title_snippet(text),
                "is_subagent": False,
                "thinking": "",
                "tools": [],
                "timestamp": ts,
            }

        if ev_type == "PLANNER_RESPONSE":
            content = _clean_assistant_text(entry.get("content") or "")
            thinking = str(entry.get("thinking") or "").strip()
            tools = _summarize_tool_calls(entry.get("tool_calls"))

            if not content:
                if thinking:
                    buf = self._pending_thinking.setdefault(cid, [])
                    buf.append(thinking[:600])
                    if len(buf) > 8:
                        del buf[0 : len(buf) - 8]
                if tools:
                    tbuf = self._pending_tools.setdefault(cid, [])
                    for t in tools:
                        if t not in tbuf:
                            tbuf.append(t)
                    if len(tbuf) > 16:
                        del tbuf[0 : len(tbuf) - 16]
                if not thinking and not tools:
                    return None
                key = (cid, step_idx, "thought")
                if key in self._seen_keys:
                    return None
                self._seen_keys.add(key)
                return {
                    "id": f"{cid}:{step_idx}:thought",
                    "kind": "thought",
                    "role": "assistant",
                    "floor_id": floor_id,
                    "conversation_id": conv_id,
                    "agent": agent or "kakashi",
                    "text": "",
                    "thinking": thinking[:1500],
                    "tools": tools,
                    "timestamp": ts,
                }

            key = (cid, step_idx, "assistant")
            if key in self._seen_keys:
                return None
            self._seen_keys.add(key)
            prev_th = self._pending_thinking.pop(cid, [])
            prev_tl = self._pending_tools.pop(cid, [])
            if thinking:
                prev_th.append(thinking[:1200])
            for t in tools:
                if t not in prev_tl:
                    prev_tl.append(t)
            return {
                "id": f"{cid}:{step_idx}:assistant",
                "kind": "chat",
                "role": "assistant",
                "floor_id": floor_id,
                "conversation_id": conv_id,
                "agent": agent or "kakashi",
                "text": content[:24000],
                "thinking": "\n\n".join(prev_th)[:4000],
                "tools": prev_tl[:16],
                "timestamp": ts,
            }

        return None

    def _read_new_unlocked(self, src_key: str) -> tuple[list[dict[str, Any]], bool]:
        meta = self._sources.get(src_key)
        if not meta:
            return [], False
        path: Path = meta["path"]
        is_initial = not meta["initialized"]
        try:
            st = path.stat()
        except OSError:
            return [], False

        offset = int(meta["offset"])
        if st.st_size < offset:
            offset = 0
            meta["partial"] = ""

        head_meta_items: list[dict[str, Any]] = []
        tail_skip_head = is_initial and st.st_size > MAX_TRANSCRIPT_TAIL_BYTES
        if tail_skip_head:
            offset = st.st_size - MAX_TRANSCRIPT_TAIL_BYTES

        if st.st_size == offset:
            meta["initialized"] = True
            return [], is_initial

        try:
            with path.open("rb") as fh:
                if tail_skip_head:
                    fh.seek(0)
                    head_chunk = fh.read(32_768).decode("utf-8", errors="replace")
                    for raw_h in head_chunk.splitlines()[:12]:
                        hs = raw_h.strip()
                        if not hs:
                            continue
                        try:
                            hobj = json.loads(hs)
                        except json.JSONDecodeError:
                            continue
                        if not isinstance(hobj, dict):
                            continue
                        htype = str(hobj.get("type") or "")
                        if htype == "USER_INPUT":
                            htxt = _clean_user_text(hobj.get("content") or "")
                            if htxt:
                                head_meta_items.append(
                                    {
                                        "id": f"{meta['conversation_id']}:head:meta",
                                        "kind": "floor_meta",
                                        "floor_id": meta["floor_id"],
                                        "conversation_id": meta["conversation_id"],
                                        "is_subagent": False,
                                        "title_hint": _make_title_snippet(htxt),
                                        "timestamp": time.time(),
                                    }
                                )
                                break
                        elif htype == "SYSTEM_MESSAGE":
                            parsed_meta = self._parse_entry(hobj, meta["floor_id"], meta["conversation_id"], meta["agent"])
                            if parsed_meta and parsed_meta.get("kind") == "floor_meta":
                                head_meta_items.append(parsed_meta)
                                break
                fh.seek(offset)
                if tail_skip_head and offset > 0:
                    fh.readline()
                chunk = fh.read()
                new_offset = fh.tell()
        except OSError:
            return [], is_initial

        meta["offset"] = new_offset
        meta["last_seen"] = time.time()
        meta["initialized"] = True

        text = meta["partial"] + chunk.decode("utf-8", errors="replace")
        lines = text.splitlines(keepends=True)
        if lines and not lines[-1].endswith("\n"):
            meta["partial"] = lines.pop()
        else:
            meta["partial"] = ""

        parsed: list[dict[str, Any]] = list(head_meta_items)
        for raw_line in lines:
            s = raw_line.strip()
            if not s:
                continue
            try:
                obj = json.loads(s)
            except json.JSONDecodeError:
                continue
            if isinstance(obj, dict):
                item = self._parse_entry(obj, meta["floor_id"], meta["conversation_id"], meta["agent"])
                if item:
                    parsed.append(item)
        return parsed, is_initial

    def register_and_poll(
        self,
        raw_path: str,
        conversation_id: str,
        agent: str,
        floor_id: str = "",
    ) -> tuple[list[dict[str, Any]], bool]:
        target = self._resolve_target(raw_path)
        if not target:
            return [], False
        key = str(target)
        resolved_floor = floor_id or (f"conv:{conversation_id}" if conversation_id else "")
        with self._lock:
            existing = self._sources.get(key)
            if existing is None:
                if len(self._sources) >= MAX_TRACKED_TRANSCRIPTS:
                    oldest = min(self._sources.items(), key=lambda kv: kv[1].get("last_seen", 0.0))[0]
                    self._sources.pop(oldest, None)
                self._sources[key] = {
                    "path": target,
                    "floor_id": resolved_floor,
                    "conversation_id": conversation_id,
                    "agent": agent or "kakashi",
                    "offset": 0,
                    "partial": "",
                    "initialized": False,
                    "last_seen": time.time(),
                }
            else:
                if resolved_floor:
                    existing["floor_id"] = resolved_floor
                if conversation_id:
                    existing["conversation_id"] = conversation_id
                if agent:
                    existing["agent"] = agent
            return self._read_new_unlocked(key)

    def poll_all(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        with self._lock:
            keys = list(self._sources.keys())
            for k in keys:
                parsed, _ = self._read_new_unlocked(k)
                items.extend(parsed)
        return items

    def rebind_floor(self, old_floor_id: str, new_floor_id: str) -> None:
        with self._lock:
            for meta in self._sources.values():
                if meta.get("floor_id") == old_floor_id:
                    meta["floor_id"] = new_floor_id

    def remove_floor(self, floor_id: str) -> None:
        with self._lock:
            doomed = [k for k, meta in self._sources.items() if meta.get("floor_id") == floor_id]
            for k in doomed:
                self._sources.pop(k, None)

    def reset_seen(self, floor_id: str | None = None) -> None:
        with self._lock:
            if not floor_id:
                self._pending_thinking.clear()
                self._pending_tools.clear()
                return
            for meta in self._sources.values():
                if meta.get("floor_id") == floor_id:
                    cid = meta.get("conversation_id") or floor_id or "main"
                    self._pending_thinking.pop(cid, None)
                    self._pending_tools.pop(cid, None)


def _run_git(root: Path, args: list[str]) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
            creationflags=CREATE_NO_WINDOW,
        )
        return proc.returncode, proc.stdout
    except (OSError, subprocess.SubprocessError):
        return 1, ""


def inspect_git(root: Path | None) -> tuple[int, str, list[dict[str, str]]]:
    """Retorna (dirty_count, branch_name, dirty_list) do repositório ou (0, '', [])."""
    if not root or not root.is_dir():
        return 0, "", []
    rc, out = _run_git(root, ["status", "--porcelain"])
    if rc != 0:
        return 0, "", []
    lines = [line for line in out.splitlines() if line.strip()]
    dirty = len(lines)
    dirty_list: list[dict[str, str]] = []
    for line in lines[:MAX_DIRTY_LIST]:
        status = line[:2].strip() or "M"
        path = line[3:].strip() if len(line) > 3 else line.strip()
        if path:
            dirty_list.append({"status": status, "path": path})
    rc_br, out_br = _run_git(root, ["rev-parse", "--abbrev-ref", "HEAD"])
    branch = out_br.strip() if rc_br == 0 else ""
    return dirty, branch, dirty_list


class FloorState:
    """Representa um Andar (conversa ou projeto) completamente isolado dentro do Shinobi HQ."""

    def __init__(
        self,
        *,
        uid: str,
        kind: str,
        name: str,
        root: Path | None = None,
        branch: str = "",
        dirty_count: int = 0,
        dirty_list: list[dict[str, str]] | None = None,
        theme: str = "konoha",
        squad: list[str] | None = None,
        title: str = "",
        custom_title: bool = False,
        is_subagent: bool = False,
        parent_floor_id: str = "",
        conversation_id: str = "",
    ) -> None:
        self.uid = uid
        self.kind = kind
        self.name = name or "Aguardando projeto"
        self.title = title
        self.custom_title = custom_title
        self.is_subagent = is_subagent
        self.parent_floor_id = parent_floor_id
        self.conversation_id = conversation_id
        self.root = root.resolve() if root else None
        self.branch = branch
        self.dirty_count = dirty_count
        self.dirty_list: list[dict[str, str]] = list(dirty_list or [])
        self.theme = theme if theme in FLOOR_THEMES else "konoha"
        self.squad: list[str] = list(squad or DEFAULT_THEME_SQUADS.get(self.theme, DEFAULT_THEME_SQUADS["konoha"]))[:6]
        self.state = "idle"
        self.created_at = time.time()
        self.updated_at = self.created_at
        self.last_activity = 0.0
        self.turn_started_at = 0.0
        self.turn_duration_s = 0.0
        self.active_agents: dict[str, dict[str, Any]] = {}
        self.sessions: dict[str, dict[str, Any]] = {}
        self._conv_agents: dict[str, str] = {}
        self.chat_history: list[dict[str, Any]] = []
        self.live_thoughts: dict[str, dict[str, Any]] = {}
        self.logs: list[dict[str, Any]] = []
        self.last_message = "Andar pronto"
        self.last_agent = ""
        self.last_file = ""
        self.last_action_kind = ""

    def ensure_agent_in_squad(self, agent_id: str) -> None:
        if not agent_id or agent_id in self.squad:
            return
        if len(self.squad) < 6:
            self.squad.append(agent_id)
            return
        busy = {
            aid
            for aid, info in self.active_agents.items()
            if info.get("state") in {"working", "review"}
        }
        for i, existing in enumerate(self.squad):
            if existing not in busy:
                self.squad[i] = agent_id
                return
        self.squad[-1] = agent_id

    def append_log(self, agent: str, message: str, kind: str, source: str, ts: float | None = None) -> None:
        now = time.time() if ts is None else ts
        self.logs.insert(
            0,
            {
                "floor_id": self.uid,
                "agent": agent or "sistema",
                "message": str(message or "")[:120],
                "kind": kind or "idle",
                "source": source or "server",
                "ts": now,
            },
        )
        if len(self.logs) > MAX_LOGS_PER_FLOOR:
            del self.logs[MAX_LOGS_PER_FLOOR:]

    def prune_stale_sessions(self, now: float) -> list[dict[str, Any]]:
        stale_keys = [
            cid
            for cid, sess in self.sessions.items()
            if (now - float(sess.get("ts", 0.0))) > SESSION_TTL_SECONDS
        ]
        pruned: list[dict[str, Any]] = []
        for cid in stale_keys:
            sess = self.sessions.pop(cid, None)
            if sess:
                pruned.append(sess)
        if pruned:
            still_used = {s.get("agent") for s in self.sessions.values() if s.get("agent")}
            for sess in pruned:
                ag = sess.get("agent")
                if ag and ag not in still_used:
                    self.active_agents.pop(ag, None)
        return pruned

    def resolve_session_agent(self, conv_key: str | None, desired_agent: str) -> str:
        if conv_key is None:
            return desired_agent
        busy_by_others = {
            s.get("agent")
            for cid, s in self.sessions.items()
            if cid != conv_key and s.get("agent")
        }
        if desired_agent not in busy_by_others:
            return desired_agent
        existing = self.sessions.get(conv_key)
        if existing and existing.get("agent") and existing["agent"] not in busy_by_others:
            return str(existing["agent"])
        for cand in self.squad + ROSTER_FALLBACK_ORDER:
            if cand not in busy_by_others:
                return cand
        return desired_agent

    def active_sessions_list(self) -> list[dict[str, Any]]:
        return [
            {
                "floor_id": self.uid,
                "conversation_id": s["conversation_id"],
                "agent": s["agent"],
                "action_kind": s.get("action_kind", "code"),
                "message": s.get("message", ""),
                "file": s.get("file", ""),
                "ts": s.get("ts", 0.0),
            }
            for s in self.sessions.values()
        ]

    def build_agents_snapshot(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for aid in self.squad[:6]:
            info = self.active_agents.get(aid)
            out.append(
                {
                    "id": aid,
                    "state": info.get("state", "idle") if info else "idle",
                    "task": info.get("task", "") if info else "",
                    "file": info.get("file", "") if info else "",
                    "action_kind": info.get("action_kind", "") if info else "",
                    "ts": info.get("ts", 0.0) if info else 0.0,
                }
            )
        return out

    def to_dict(self, *, label: str = "1F", include_chat: bool = True) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "uid": self.uid,
            "kind": self.kind,
            "label": label,
            "name": self.name,
            "title": self.title,
            "is_subagent": self.is_subagent,
            "parent_floor_id": self.parent_floor_id,
            "conversation_id": self.conversation_id,
            "root": str(self.root) if self.root else "",
            "project": self.root.name if self.root else self.name,
            "branch": self.branch,
            "dirty_files": self.dirty_count,
            "dirty_list": list(self.dirty_list),
            "theme": self.theme,
            "squad": list(self.squad[:6]),
            "state": self.state,
            "agents": self.build_agents_snapshot(),
            "sessions": self.active_sessions_list(),
            "turn_started_at": self.turn_started_at,
            "turn_duration_s": self.turn_duration_s,
            "last_message": self.last_message,
            "last_agent": self.last_agent,
            "last_file": self.last_file,
            "last_action_kind": self.last_action_kind,
            "logs": list(self.logs[:30]),
            "chat_count": len(self.chat_history),
            "updated_at": self.updated_at,
        }
        if include_chat:
            payload["chat_messages"] = list(self.chat_history[-40:])
            payload["live_thoughts"] = dict(self.live_thoughts)
        return payload


class OfficeHub:
    """Gerencia múltiplos andares (conversas/projetos) isolados, clientes SSE e hooks."""

    def __init__(
        self,
        root: Path | None,
        data_dir: Path,
        idle_seconds: float = 15.0,
        auto_follow: bool = False,
    ) -> None:
        self.data_dir = data_dir
        self.idle_seconds = idle_seconds
        self.auto_follow = auto_follow
        self.started_at = time.time()
        self._lock = threading.Lock()
        self._clients: set[queue.Queue[str]] = set()
        self.tailer = TranscriptTailer()
        self.ignored_projects: list[str] = self._load_path_list(self._ignored_file(), require_dir=False, limit=None)
        self.recent_projects: list[str] = self._load_path_list(
            self._recent_file(),
            require_dir=True,
            limit=MAX_RECENT_PROJECTS,
            exclude_keys={_root_key(p) for p in self.ignored_projects},
        )
        self._custom_counter = 0

        # Ordem de visualização: índice 0 = andar mais alto (NF), último = térreo (1F)
        self.floors: OrderedDict[str, FloorState] = OrderedDict()
        self.selected_floor_id: str = ""

        resolved = root.resolve() if root else None
        if resolved and resolved.is_dir() and not self._is_ignored_unlocked(resolved):
            self._record_recent_unlocked(resolved)
            dirty, branch, dirty_list = inspect_git(resolved)
            theme = _pick_theme_for_name(resolved.name, 0)
            init_floor = FloorState(
                uid=f"proj:{resolved}",
                kind="proj",
                name=resolved.name or str(resolved),
                root=resolved,
                branch=branch,
                dirty_count=dirty,
                dirty_list=dirty_list,
                theme=theme,
            )
            init_floor.last_message = f"Monitorando {init_floor.name}"
            init_floor.append_log("sistema", f"Andar inicial ligado em {init_floor.name}", "idle", "server")
        else:
            init_floor = self._make_waiting_floor()

        self.floors[init_floor.uid] = init_floor
        self.selected_floor_id = init_floor.uid

    def _make_waiting_floor(self) -> FloorState:
        fl = FloorState(
            uid="lobby:waiting",
            kind="proj",
            name="Shinobi HQ",
            title="Aguardando Antigravity",
            theme="konoha",
        )
        fl.last_message = "Aguardando atividade do Antigravity"
        fl.append_log("sistema", "Aguardando primeira conversa ou projeto", "idle", "server")
        return fl

    def _recent_file(self) -> Path:
        return self.data_dir / "recent_projects.json"

    def _ignored_file(self) -> Path:
        return self.data_dir / "ignored_projects.json"

    def _load_path_list(
        self,
        file_path: Path,
        *,
        require_dir: bool,
        limit: int | None,
        exclude_keys: set[str] | None = None,
    ) -> list[str]:
        try:
            raw = file_path.read_text(encoding="utf-8")
            items = json.loads(raw)
            if isinstance(items, list):
                valid: list[str] = []
                seen: set[str] = set(exclude_keys or ())
                for item in items:
                    text = str(item or "").strip()
                    if not text:
                        continue
                    p = Path(text)
                    if require_dir and not p.is_dir():
                        continue
                    key = _root_key(p)
                    if key and key not in seen:
                        seen.add(key)
                        valid.append(str(p.resolve()) if p.exists() else text)
                return valid[:limit] if limit is not None else valid
        except (OSError, json.JSONDecodeError):
            pass
        return []

    def _save_path_list_unlocked(self, file_path: Path, items: list[str]) -> None:
        try:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            file_path.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass

    def _is_ignored_unlocked(self, path: Path | str | None) -> bool:
        key = _root_key(path)
        if not key:
            return False
        return any(_root_key(p) == key for p in self.ignored_projects)

    def _unignore_unlocked(self, path: Path | str | None) -> bool:
        key = _root_key(path)
        if not key:
            return False
        before = len(self.ignored_projects)
        self.ignored_projects = [p for p in self.ignored_projects if _root_key(p) != key]
        if len(self.ignored_projects) != before:
            self._save_path_list_unlocked(self._ignored_file(), self.ignored_projects)
            return True
        return False

    def _record_recent_unlocked(self, path: Path) -> None:
        resolved = path.resolve()
        if self._is_ignored_unlocked(resolved):
            return
        p_str = str(resolved)
        p_key = _root_key(p_str)
        self.recent_projects = [p for p in self.recent_projects if _root_key(p) != p_key]
        self.recent_projects.insert(0, p_str)
        self.recent_projects = self.recent_projects[:MAX_RECENT_PROJECTS]
        self._save_path_list_unlocked(self._recent_file(), self.recent_projects)

    def _floor_label_unlocked(self, uid: str) -> str:
        keys = list(self.floors.keys())
        if uid not in keys:
            return "1F"
        idx = keys.index(uid)
        return f"{len(keys) - idx}F"

    def _selected_floor_unlocked(self) -> FloorState:
        if self.selected_floor_id and self.selected_floor_id in self.floors:
            return self.floors[self.selected_floor_id]
        first = next(iter(self.floors.values()))
        self.selected_floor_id = first.uid
        return first

    def _evict_excess_floors_unlocked(self) -> list[str]:
        removed: list[str] = []
        while len(self.floors) > MAX_FLOORS:
            candidates = [
                f
                for f in self.floors.values()
                if f.uid != self.selected_floor_id
            ]
            if not candidates:
                break
            candidates.sort(
                key=lambda f: (
                    0 if f.state == "idle" else 1,
                    0 if f.is_subagent else 1,
                    f.updated_at,
                )
            )
            victim = candidates[0]
            self.floors.pop(victim.uid, None)
            self.tailer.remove_floor(victim.uid)
            removed.append(victim.uid)
        return removed

    def _insert_floor_on_top_unlocked(self, floor: FloorState) -> None:
        items = [(floor.uid, floor)] + [(k, v) for k, v in self.floors.items() if k != floor.uid]
        self.floors = OrderedDict(items)

    def _rekey_floor_unlocked(self, old_uid: str, new_uid: str) -> FloorState:
        items: list[tuple[str, FloorState]] = []
        target: FloorState | None = None
        for k, v in self.floors.items():
            if k == old_uid:
                v.uid = new_uid
                target = v
                items.append((new_uid, v))
            else:
                items.append((k, v))
        self.floors = OrderedDict(items)
        if self.selected_floor_id == old_uid:
            self.selected_floor_id = new_uid
        assert target is not None
        for l in target.logs:
            l["floor_id"] = new_uid
        return target

    def _serialize_floors_unlocked(self, *, include_chat: bool = True) -> list[dict[str, Any]]:
        total = len(self.floors)
        out: list[dict[str, Any]] = []
        for idx, floor in enumerate(self.floors.values()):
            lbl = f"{total - idx}F"
            out.append(floor.to_dict(label=lbl, include_chat=include_chat))
        return out

    def _all_active_sessions_unlocked(self) -> list[dict[str, Any]]:
        all_sess: list[dict[str, Any]] = []
        for floor in self.floors.values():
            all_sess.extend(floor.active_sessions_list())
        return all_sess

    def snapshot_payload(self) -> dict[str, Any]:
        now = time.time()
        with self._lock:
            for floor in self.floors.values():
                floor.prune_stale_sessions(now)
            sel = self._selected_floor_unlocked()
            floors_list = self._serialize_floors_unlocked(include_chat=True)
            overall_working = any(f.state == "working" for f in self.floors.values())
            overall_review = any(f.state == "review" for f in self.floors.values())
            global_state = "working" if overall_working else ("review" if overall_review else sel.state)
            return {
                "type": "snapshot",
                "selected_floor_id": sel.uid,
                "auto_follow": self.auto_follow,
                "floors": floors_list,
                "recent_projects": list(self.recent_projects),
                "ignored_projects": list(self.ignored_projects),
                # Campos agregados / compat do andar focado
                "state": global_state,
                "floor_state": sel.state,
                "project": sel.root.name if sel.root else sel.name,
                "branch": sel.branch,
                "root": str(sel.root) if sel.root else "",
                "dirty_files": sel.dirty_count,
                "dirty_list": list(sel.dirty_list),
                "turn_started_at": sel.turn_started_at,
                "turn_duration_s": sel.turn_duration_s,
                "active_sessions": self._all_active_sessions_unlocked(),
                "chat_messages": list(sel.chat_history[-40:]),
                "live_thoughts": dict(sel.live_thoughts),
                "timestamp": now,
            }

    def subscribe(self) -> queue.Queue[str]:
        q: queue.Queue[str] = queue.Queue(maxsize=96)
        with self._lock:
            self._clients.add(q)
        snap = self.snapshot_payload()
        q.put_nowait(json.dumps(snap, ensure_ascii=False))
        return q

    def unsubscribe(self, q: queue.Queue[str]) -> None:
        with self._lock:
            self._clients.discard(q)

    def _push_to_clients(self, clients: list[queue.Queue[str]], payload: str) -> None:
        for q in clients:
            try:
                q.put_nowait(payload)
            except queue.Full:
                try:
                    q.get_nowait()
                    q.put_nowait(payload)
                except queue.Empty:
                    pass

    def _broadcast_snapshot_unlocked(self, reason: str = "floors_snapshot") -> tuple[str, list[queue.Queue[str]]]:
        now = time.time()
        sel = self._selected_floor_unlocked()
        payload = json.dumps(
            {
                "type": reason,
                "selected_floor_id": sel.uid,
                "auto_follow": self.auto_follow,
                "floors": self._serialize_floors_unlocked(include_chat=True),
                "recent_projects": list(self.recent_projects),
                "ignored_projects": list(self.ignored_projects),
                "active_sessions": self._all_active_sessions_unlocked(),
                "timestamp": now,
            },
            ensure_ascii=False,
        )
        return payload, list(self._clients)

    def _broadcast_floor_event_unlocked(
        self,
        floor: FloorState,
        *,
        event_type: str,
        agent: str = "",
        file_rel: str = "",
        message: str = "",
        source: str = "server",
        conversation_id: str = "",
        action_kind: str = "",
        notify_sound: bool = False,
        now: float | None = None,
    ) -> tuple[str, list[queue.Queue[str]]]:
        now = time.time() if now is None else now
        lbl = self._floor_label_unlocked(floor.uid)
        sel = self._selected_floor_unlocked()
        overall_working = any(f.state == "working" for f in self.floors.values())
        overall_review = any(f.state == "review" for f in self.floors.values())
        global_state = "working" if overall_working else ("review" if overall_review else floor.state)
        payload = json.dumps(
            {
                "type": event_type,
                "floor_id": floor.uid,
                "selected_floor_id": sel.uid,
                "auto_follow": self.auto_follow,
                "state": global_state,
                "floor_state": floor.state,
                "agent": agent,
                "file": file_rel,
                "message": (message or floor.last_message)[:80],
                "source": source,
                "conversation_id": conversation_id or floor.conversation_id,
                "action_kind": action_kind,
                "notify_sound": notify_sound,
                "floor": floor.to_dict(label=lbl, include_chat=False),
                "recent_projects": list(self.recent_projects),
                "ignored_projects": list(self.ignored_projects),
                "active_sessions": self._all_active_sessions_unlocked(),
                "dirty_files": sel.dirty_count,
                "dirty_list": list(sel.dirty_list),
                "project": sel.root.name if sel.root else sel.name,
                "branch": sel.branch,
                "root": str(sel.root) if sel.root else "",
                "turn_started_at": sel.turn_started_at,
                "turn_duration_s": sel.turn_duration_s,
                "timestamp": now,
            },
            ensure_ascii=False,
        )
        return payload, list(self._clients)

    def _resolve_floor_for_event_unlocked(
        self,
        *,
        explicit_floor_id: str,
        raw_conv: str,
        detected_root: Path | None,
        floor_title: str = "",
        floor_theme: str = "",
    ) -> tuple[FloorState, bool]:
        """Resolve ou cria o andar exato sem misturar conversas ou projetos diferentes.

        Retorna (floor, structure_changed).
        """
        if explicit_floor_id and explicit_floor_id in self.floors:
            fl = self.floors[explicit_floor_id]
            if detected_root and fl.root is None:
                dirty, branch, dirty_list = inspect_git(detected_root)
                fl.root = detected_root
                fl.branch = branch
                fl.dirty_count = dirty
                fl.dirty_list = dirty_list
                self._record_recent_unlocked(detected_root)
            return fl, False

        if raw_conv:
            conv_uid = f"conv:{raw_conv}"
            if conv_uid in self.floors:
                fl = self.floors[conv_uid]
                if detected_root and fl.root is None:
                    dirty, branch, dirty_list = inspect_git(detected_root)
                    fl.root = detected_root
                    fl.name = detected_root.name or fl.name
                    fl.branch = branch
                    fl.dirty_count = dirty
                    fl.dirty_list = dirty_list
                    self._record_recent_unlocked(detected_root)
                return fl, False

            # Promove andar placeholder vazio de inicialização ("lobby:waiting" ou "proj:<same_root>")
            reusable: FloorState | None = None
            if "lobby:waiting" in self.floors and not self.floors["lobby:waiting"].chat_history:
                reusable = self.floors["lobby:waiting"]
            elif detected_root:
                proj_uid = f"proj:{detected_root}"
                cand = self.floors.get(proj_uid)
                if cand and not cand.chat_history and not cand.custom_title:
                    reusable = cand

            if reusable is not None:
                old_uid = reusable.uid
                reusable.kind = "conv"
                reusable.conversation_id = raw_conv
                if detected_root:
                    reusable.root = detected_root
                    reusable.name = detected_root.name or reusable.name
                    dirty, branch, dirty_list = inspect_git(detected_root)
                    reusable.branch = branch
                    reusable.dirty_count = dirty
                    reusable.dirty_list = dirty_list
                    if not floor_theme:
                        reusable.theme = _pick_theme_for_name(reusable.name, len(self.floors))
                    self._record_recent_unlocked(detected_root)
                if floor_title:
                    reusable.title = floor_title
                elif old_uid == "lobby:waiting":
                    reusable.title = ""
                reusable.updated_at = time.time()
                promoted = self._rekey_floor_unlocked(old_uid, conv_uid)
                self.tailer.rebind_floor(old_uid, conv_uid)
                return promoted, True

            # Cria um novo andar para esta conversa no topo do edifício
            dirty, branch, dirty_list = inspect_git(detected_root) if detected_root else (0, "", [])
            name = (detected_root.name if detected_root else "") or f"Conversa {raw_conv[:6]}"
            theme = floor_theme if floor_theme in FLOOR_THEMES else _pick_theme_for_name(name, len(self.floors))
            if detected_root:
                self._record_recent_unlocked(detected_root)
            nf = FloorState(
                uid=conv_uid,
                kind="conv",
                name=name,
                title=floor_title,
                root=detected_root,
                branch=branch,
                dirty_count=dirty,
                dirty_list=dirty_list,
                theme=theme,
                conversation_id=raw_conv,
            )
            self._insert_floor_on_top_unlocked(nf)
            self._evict_excess_floors_unlocked()
            return nf, True

        # Sem conversation_id (ex.: watcher de disco ou MCP sem conv) -> busca andar do mesmo root
        if detected_root:
            self._record_recent_unlocked(detected_root)
            sel = self._selected_floor_unlocked()
            if sel.root and sel.root == detected_root:
                return sel, False
            matching = [
                f
                for f in self.floors.values()
                if f.root and f.root == detected_root and not f.is_subagent
            ]
            if matching:
                matching.sort(key=lambda f: f.updated_at, reverse=True)
                return matching[0], False

            proj_uid = f"proj:{detected_root}"
            if proj_uid in self.floors:
                return self.floors[proj_uid], False

            # Promove lobby:waiting se ainda existir
            if "lobby:waiting" in self.floors and not self.floors["lobby:waiting"].chat_history:
                lobby = self.floors["lobby:waiting"]
                dirty, branch, dirty_list = inspect_git(detected_root)
                lobby.root = detected_root
                lobby.name = detected_root.name or str(detected_root)
                lobby.title = ""
                lobby.branch = branch
                lobby.dirty_count = dirty
                lobby.dirty_list = dirty_list
                lobby.theme = _pick_theme_for_name(lobby.name, 0)
                promoted = self._rekey_floor_unlocked("lobby:waiting", proj_uid)
                return promoted, True

            dirty, branch, dirty_list = inspect_git(detected_root)
            nf = FloorState(
                uid=proj_uid,
                kind="proj",
                name=detected_root.name or str(detected_root),
                root=detected_root,
                branch=branch,
                dirty_count=dirty,
                dirty_list=dirty_list,
                theme=_pick_theme_for_name(detected_root.name, len(self.floors)),
            )
            self._insert_floor_on_top_unlocked(nf)
            self._evict_excess_floors_unlocked()
            return nf, True

        return self._selected_floor_unlocked(), False

    def _emit_chat_items(self, items: list[dict[str, Any]], is_initial: bool = False) -> None:
        if not items:
            return

        by_floor_msgs: dict[str, list[dict[str, Any]]] = {}
        by_floor_thoughts: dict[str, dict[str, Any]] = {}
        meta_changed_floors: set[str] = set()

        with self._lock:
            for item in items:
                fid = str(item.get("floor_id") or "")
                cid = str(item.get("conversation_id") or "")
                floor = self.floors.get(fid)
                if floor is None and cid:
                    floor = self.floors.get(f"conv:{cid}")
                if floor is None:
                    floor = self._selected_floor_unlocked()
                fid = floor.uid

                kind = item.get("kind")
                if kind == "floor_meta":
                    if item.get("is_subagent"):
                        floor.is_subagent = True
                        p_cid = str(item.get("parent_conv_id") or "").strip()
                        if p_cid:
                            floor.parent_floor_id = f"conv:{p_cid}"
                        hint = str(item.get("title_hint") or "").strip()
                        if hint and not floor.custom_title and not floor.title:
                            floor.title = hint
                        meta_changed_floors.add(fid)
                    elif item.get("is_subagent") is False:
                        floor.is_subagent = False
                        floor.parent_floor_id = ""
                        hint = str(item.get("title_hint") or "").strip()
                        if hint and not floor.custom_title:
                            floor.title = hint
                        meta_changed_floors.add(fid)
                    continue

                if item.get("role") == "user":
                    hint = str(item.get("title_hint") or "").strip()
                    if hint and not floor.custom_title and not floor.title:
                        floor.title = hint
                        meta_changed_floors.add(fid)
                    if floor.is_subagent and item.get("is_subagent") is False:
                        floor.is_subagent = False
                        meta_changed_floors.add(fid)

                if item.get("role") == "assistant" and cid and cid in floor._conv_agents:
                    item["agent"] = floor._conv_agents[cid]

                if kind == "thought":
                    floor.live_thoughts[cid or "main"] = item
                    by_floor_thoughts[fid] = item
                else:
                    if item.get("role") == "assistant":
                        floor.live_thoughts.pop(cid or "main", None)
                    floor.chat_history.append(item)
                    if len(floor.chat_history) > MAX_CHAT_HISTORY:
                        del floor.chat_history[0 : len(floor.chat_history) - MAX_CHAT_HISTORY]
                    by_floor_msgs.setdefault(fid, []).append(item)

            clients = list(self._clients)
            snap_payloads: list[str] = []

            for fid in set(by_floor_msgs) | set(by_floor_thoughts) | meta_changed_floors:
                fl = self.floors[fid]
                lbl = self._floor_label_unlocked(fid)
                msgs = by_floor_msgs.get(fid, [])
                if fid in meta_changed_floors:
                    snap_payloads.append(
                        json.dumps(
                            {
                                "type": "floor_sync",
                                "floor_id": fid,
                                "selected_floor_id": self.selected_floor_id,
                                "auto_follow": self.auto_follow,
                                "floor": fl.to_dict(label=lbl, include_chat=False),
                                "timestamp": time.time(),
                            },
                            ensure_ascii=False,
                        )
                    )
                if is_initial or len(msgs) > 3:
                    snap_payloads.append(
                        json.dumps(
                            {
                                "type": "chat_sync",
                                "floor_id": fid,
                                "chat_messages": list(fl.chat_history[-40:]),
                                "live_thoughts": dict(fl.live_thoughts),
                                "title": fl.title,
                                "is_subagent": fl.is_subagent,
                                "timestamp": time.time(),
                            },
                            ensure_ascii=False,
                        )
                    )
                else:
                    for item in msgs:
                        snap_payloads.append(
                            json.dumps(
                                {
                                    "type": "chat_message",
                                    "floor_id": fid,
                                    "item": item,
                                    "live_thoughts": dict(fl.live_thoughts),
                                    "title": fl.title,
                                    "is_subagent": fl.is_subagent,
                                    "timestamp": time.time(),
                                },
                                ensure_ascii=False,
                            )
                        )
                    if fid in by_floor_thoughts and not msgs:
                        snap_payloads.append(
                            json.dumps(
                                {
                                    "type": "chat_thought",
                                    "floor_id": fid,
                                    "item": by_floor_thoughts[fid],
                                    "live_thoughts": dict(fl.live_thoughts),
                                    "timestamp": time.time(),
                                },
                                ensure_ascii=False,
                            )
                        )

        for payload in snap_payloads:
            self._push_to_clients(clients, payload)

    def clear_chat(self, floor_id: str | None = None) -> str:
        with self._lock:
            fl = self.floors.get(floor_id) if floor_id else None
            if fl is None:
                fl = self._selected_floor_unlocked()
            fl.chat_history.clear()
            fl.live_thoughts.clear()
            fid = fl.uid
            clients = list(self._clients)
        self.tailer.reset_seen(fid)
        self._push_to_clients(
            clients,
            json.dumps(
                {"type": "chat_sync", "floor_id": fid, "chat_messages": [], "live_thoughts": {}, "timestamp": time.time()},
                ensure_ascii=False,
            ),
        )
        return fid

    def select_floor(self, floor_id: str) -> dict[str, Any] | None:
        with self._lock:
            if floor_id not in self.floors:
                return None
            self.selected_floor_id = floor_id
            fl = self.floors[floor_id]
            lbl = self._floor_label_unlocked(floor_id)
            payload = json.dumps(
                {
                    "type": "floor_selected",
                    "selected_floor_id": floor_id,
                    "auto_follow": self.auto_follow,
                    "floor": fl.to_dict(label=lbl, include_chat=True),
                    "timestamp": time.time(),
                },
                ensure_ascii=False,
            )
            clients = list(self._clients)
            res = {"ok": True, "selected_floor_id": floor_id, "floor": fl.to_dict(label=lbl, include_chat=True)}
        self._push_to_clients(clients, payload)
        return res

    def create_floor(
        self,
        *,
        name: str,
        root_path: str = "",
        branch: str = "",
        theme: str = "konoha",
        squad: list[str] | None = None,
        select: bool = True,
    ) -> dict[str, Any]:
        resolved: Path | None = None
        if root_path:
            cand = Path(root_path)
            if cand.is_dir():
                resolved = cand.resolve()

        with self._lock:
            self._custom_counter += 1
            dirty, det_branch, dirty_list = inspect_git(resolved) if resolved else (0, "", [])
            if resolved:
                self._unignore_unlocked(resolved)
                self._record_recent_unlocked(resolved)
            uid = f"custom:{self._custom_counter}:{int(time.time())}"
            chosen_theme = theme if theme in FLOOR_THEMES else _pick_theme_for_name(name, len(self.floors))
            clean_squad = [s for s in (squad or []) if normalize_agent_id(s)]
            norm_squad = [normalize_agent_id(s) or "naruto" for s in clean_squad][:6]
            nf = FloorState(
                uid=uid,
                kind="custom",
                name=name[:28] or (resolved.name if resolved else f"Andar {len(self.floors) + 1}"),
                title=name[:40],
                custom_title=True,
                root=resolved,
                branch=branch or det_branch or "main",
                dirty_count=dirty,
                dirty_list=dirty_list,
                theme=chosen_theme,
                squad=norm_squad or None,
            )
            nf.append_log("sistema", f"Andar {nf.name} criado", "idle", "ui")
            self._insert_floor_on_top_unlocked(nf)
            self._evict_excess_floors_unlocked()
            if select:
                self.selected_floor_id = nf.uid
            payload, clients = self._broadcast_snapshot_unlocked("floors_snapshot")
            lbl = self._floor_label_unlocked(nf.uid)
            created_dict = nf.to_dict(label=lbl, include_chat=True)
        self._push_to_clients(clients, payload)
        return {"ok": True, "floor": created_dict, "selected_floor_id": self.selected_floor_id}

    def update_floor(
        self,
        floor_id: str,
        *,
        title: str | None = None,
        name: str | None = None,
        theme: str | None = None,
        squad: list[str] | None = None,
        root_path: str | None = None,
    ) -> dict[str, Any] | None:
        resolved: Path | None = None
        if root_path is not None and root_path.strip():
            cand = Path(root_path.strip())
            if not cand.is_dir():
                return {"error": f"Diretório inválido: {root_path}"}
            resolved = cand.resolve()

        with self._lock:
            fl = self.floors.get(floor_id) if floor_id else self._selected_floor_unlocked()
            if not fl:
                return None
            if name is not None and name.strip():
                fl.name = name.strip()[:28]
            if title is not None:
                fl.title = title.strip()[:42]
                fl.custom_title = bool(fl.title)
            if theme and theme in FLOOR_THEMES:
                fl.theme = theme
            if isinstance(squad, list):
                valid_sq: list[str] = []
                for ref in squad:
                    aid = normalize_agent_id(ref)
                    if aid and aid not in valid_sq:
                        valid_sq.append(aid)
                if valid_sq:
                    fl.squad = valid_sq[:6]
            if resolved is not None:
                dirty, branch, dirty_list = inspect_git(resolved)
                fl.root = resolved
                if name is None and fl.kind != "custom":
                    fl.name = resolved.name or fl.name
                fl.branch = branch
                fl.dirty_count = dirty
                fl.dirty_list = dirty_list
                self._record_recent_unlocked(resolved)
            fl.updated_at = time.time()
            lbl = self._floor_label_unlocked(fl.uid)
            payload, clients = self._broadcast_floor_event_unlocked(
                fl,
                event_type="floor_sync",
                message=f"Andar {lbl} atualizado",
                source="ui",
            )
            fl_dict = fl.to_dict(label=lbl, include_chat=False)
        self._push_to_clients(clients, payload)
        return {"ok": True, "floor": fl_dict}

    def remove_floor(self, floor_id: str) -> dict[str, Any]:
        with self._lock:
            if floor_id not in self.floors:
                return {"ok": False, "error": "Andar não encontrado"}
            if len(self.floors) <= 1 and floor_id == "lobby:waiting":
                fl = self.floors[floor_id]
                fl.state = "idle"
                fl.active_agents.clear()
                fl.sessions.clear()
                fl.chat_history.clear()
                fl.live_thoughts.clear()
                fl.logs.clear()
                fl.last_message = "Aguardando atividade do Antigravity"
                fl.updated_at = time.time()
            else:
                self.floors.pop(floor_id, None)
                self.tailer.remove_floor(floor_id)
                if not self.floors:
                    lobby = self._make_waiting_floor()
                    self.floors[lobby.uid] = lobby
                if self.selected_floor_id == floor_id or self.selected_floor_id not in self.floors:
                    self.selected_floor_id = next(iter(self.floors.keys()))
            payload, clients = self._broadcast_snapshot_unlocked("floors_snapshot")
            sel_id = self.selected_floor_id
        self._push_to_clients(clients, payload)
        return {"ok": True, "selected_floor_id": sel_id}

    def remove_recent_project(self, root_path: str) -> dict[str, Any]:
        key = _root_key(root_path)
        if not key:
            return {"ok": False, "error": "Caminho inválido"}
        with self._lock:
            self.recent_projects = [p for p in self.recent_projects if _root_key(p) != key]
            self._save_path_list_unlocked(self._recent_file(), self.recent_projects)
            payload, clients = self._broadcast_snapshot_unlocked("floors_snapshot")
            recent = list(self.recent_projects)
            ignored = list(self.ignored_projects)
        self._push_to_clients(clients, payload)
        return {"ok": True, "recent": recent, "ignored_projects": ignored}

    def ignore_project(self, root_path: str) -> dict[str, Any]:
        raw = str(root_path or "").strip()
        key = _root_key(raw)
        if not key:
            return {"ok": False, "error": "Caminho inválido"}
        p = Path(raw)
        norm_str = str(p.resolve()) if p.exists() else raw
        with self._lock:
            if not self._is_ignored_unlocked(norm_str):
                self.ignored_projects.insert(0, norm_str)
                self._save_path_list_unlocked(self._ignored_file(), self.ignored_projects)
            self.recent_projects = [item for item in self.recent_projects if _root_key(item) != key]
            self._save_path_list_unlocked(self._recent_file(), self.recent_projects)

            removed_ids = [
                fid for fid, fl in self.floors.items() if fl.root is not None and _root_key(fl.root) == key
            ]
            for fid in removed_ids:
                self.floors.pop(fid, None)
                self.tailer.remove_floor(fid)
            if not self.floors:
                lobby = self._make_waiting_floor()
                self.floors[lobby.uid] = lobby
            if self.selected_floor_id not in self.floors:
                self.selected_floor_id = next(iter(self.floors.keys()))
            payload, clients = self._broadcast_snapshot_unlocked("floors_snapshot")
            sel_id = self.selected_floor_id
            recent = list(self.recent_projects)
            ignored = list(self.ignored_projects)
        self._push_to_clients(clients, payload)
        return {
            "ok": True,
            "removed_floors": removed_ids,
            "selected_floor_id": sel_id,
            "recent": recent,
            "ignored_projects": ignored,
        }

    def unignore_project(self, root_path: str) -> dict[str, Any]:
        raw = str(root_path or "").strip()
        key = _root_key(raw)
        if not key:
            return {"ok": False, "error": "Caminho inválido"}
        with self._lock:
            self._unignore_unlocked(raw)
            cand = Path(raw)
            if cand.is_dir():
                self._record_recent_unlocked(cand)
            payload, clients = self._broadcast_snapshot_unlocked("floors_snapshot")
            recent = list(self.recent_projects)
            ignored = list(self.ignored_projects)
        self._push_to_clients(clients, payload)
        return {"ok": True, "recent": recent, "ignored_projects": ignored}

    def link_project(self, new_root: Path, *, floor_id: str | None = None, source: str = "ui") -> dict[str, Any] | None:
        try:
            resolved = new_root.resolve()
        except OSError:
            return None
        if not resolved.is_dir():
            return None

        dirty, branch, dirty_list = inspect_git(resolved)
        with self._lock:
            if source == "ui":
                self._unignore_unlocked(resolved)
            self._record_recent_unlocked(resolved)
            fl = self.floors.get(floor_id) if floor_id else None
            if fl is None:
                # Reaproveita andar existente desse repo ou cria novo andar se atual pertence a outro repo com chat
                matching = [f for f in self.floors.values() if f.root == resolved and not f.is_subagent]
                if matching:
                    fl = matching[0]
                else:
                    sel = self._selected_floor_unlocked()
                    if sel.root is None or not sel.chat_history:
                        fl = sel
                    else:
                        fl = FloorState(
                            uid=f"proj:{resolved}",
                            kind="proj",
                            name=resolved.name or str(resolved),
                            root=resolved,
                            branch=branch,
                            dirty_count=dirty,
                            dirty_list=dirty_list,
                            theme=_pick_theme_for_name(resolved.name, len(self.floors)),
                        )
                        self._insert_floor_on_top_unlocked(fl)
                        self._evict_excess_floors_unlocked()
            was_lobby = fl.uid == "lobby:waiting"
            if was_lobby:
                fl = self._rekey_floor_unlocked("lobby:waiting", f"proj:{resolved}")
                fl.title = ""
                fl.custom_title = False
                fl.theme = _pick_theme_for_name(resolved.name, 0)
            fl.root = resolved
            fl.name = resolved.name or str(resolved)
            fl.branch = branch
            fl.dirty_count = dirty
            fl.dirty_list = dirty_list
            fl.last_message = f"Monitorando {fl.name}"
            fl.updated_at = time.time()
            fl.append_log("sistema", f"Projeto vinculado: {fl.name}", fl.state, source)
            self.selected_floor_id = fl.uid
            payload, clients = self._broadcast_snapshot_unlocked("floors_snapshot")
        self._push_to_clients(clients, payload)
        return {"ok": True, "selected_floor_id": fl.uid, "root": str(resolved)}

    def handle_incoming_event(self, data: dict[str, Any]) -> dict[str, Any]:
        """Processa eventos recebidos via POST /event ou UDP :4322 roteando para o andar isolado correto."""
        source = str(data.get("source") or "mcp").lower()
        cwd = data.get("cwd")
        workspaces = data.get("workspacePaths")
        if not isinstance(workspaces, list):
            ws = data.get("workspace")
            workspaces = [ws] if isinstance(ws, str) and ws else None
        detected_root = resolve_project_root(cwd, workspaces) if (cwd or workspaces) else None

        explicit_floor = str(data.get("floor_id") or data.get("floor") or "").strip()
        raw_conv = str(data.get("conversation_id") or data.get("conversationId") or "").strip()
        transcript_path = str(data.get("transcript_path") or data.get("transcriptPath") or "").strip()
        ev_type = str(data.get("type") or "").lower()
        floor_title = str(data.get("title") or "").strip()[:42]
        floor_theme = str(data.get("theme") or "").strip().lower()

        now = time.time()

        with self._lock:
            if source not in {"ui", "sim"}:
                check_root = detected_root
                if check_root is None and explicit_floor and explicit_floor in self.floors:
                    check_root = self.floors[explicit_floor].root
                elif check_root is None and raw_conv and f"conv:{raw_conv}" in self.floors:
                    check_root = self.floors[f"conv:{raw_conv}"].root
                if check_root and self._is_ignored_unlocked(check_root):
                    return {"ok": True, "ignored": True, "root": str(check_root)}

            floor, struct_changed = self._resolve_floor_for_event_unlocked(
                explicit_floor_id=explicit_floor,
                raw_conv=raw_conv,
                detected_root=detected_root,
                floor_title=floor_title,
                floor_theme=floor_theme,
            )
            fid = floor.uid
            conv_key: str | None = raw_conv if raw_conv else ("" if source == "hook" else None)

            if self.auto_follow and source in {"hook", "mcp"} and not floor.is_subagent and ev_type != "turn_done":
                self.selected_floor_id = fid

            if ev_type == "session_start":
                floor.updated_at = now
                snap_p, clients = self._broadcast_snapshot_unlocked("floors_snapshot") if struct_changed else (
                    None,
                    list(self._clients),
                )
                cur_state = floor.state
            elif ev_type == "turn_done":
                dirty, branch, dirty_list = inspect_git(floor.root)
                floor.dirty_count = dirty
                floor.branch = branch
                floor.dirty_list = dirty_list
                floor.updated_at = now
                prev_state = floor.state
                floor.prune_stale_sessions(now)
                removed = floor.sessions.pop(raw_conv, None)
                removed_agent = str(removed.get("agent") or "") if removed else ""
                if removed_agent:
                    still_used = {s.get("agent") for s in floor.sessions.values() if s.get("agent")}
                    if removed_agent not in still_used:
                        floor.active_agents.pop(removed_agent, None)
                remaining = len(floor.sessions)
                if remaining > 0:
                    floor.state = "working"
                    floor.last_activity = now
                    msg = f"{removed_agent or 'Sessão'} concluiu etapa"
                    floor.last_message = msg
                    floor.append_log(removed_agent, msg, "working", source, now)
                    payload, clients = self._broadcast_floor_event_unlocked(
                        floor,
                        event_type="session_done",
                        agent=removed_agent,
                        message=msg,
                        source=source,
                        conversation_id=raw_conv,
                        action_kind="code",
                        now=now,
                    )
                elif dirty > 0:
                    if floor.turn_started_at > 0.0:
                        floor.turn_duration_s = round(max(0.0, now - floor.turn_started_at), 2)
                        floor.turn_started_at = 0.0
                    floor.state = "review"
                    floor.sessions.clear()
                    msg = f"{dirty} arquivo(s) para revisar"
                    floor.last_message = msg
                    floor.last_agent = "sasuke"
                    floor.ensure_agent_in_squad("sasuke")
                    floor.active_agents = {
                        "sasuke": {"agent": "sasuke", "state": "review", "task": msg, "file": "", "action_kind": "", "ts": now}
                    }
                    floor.append_log("sasuke", msg, "review", source, now)
                    payload, clients = self._broadcast_floor_event_unlocked(
                        floor,
                        event_type="review",
                        agent="sasuke",
                        message=msg,
                        source=source,
                        conversation_id=raw_conv,
                        notify_sound=True,
                        now=now,
                    )
                else:
                    if floor.turn_started_at > 0.0:
                        floor.turn_duration_s = round(max(0.0, now - floor.turn_started_at), 2)
                        floor.turn_started_at = 0.0
                    floor.state = "idle"
                    floor.active_agents.clear()
                    floor.sessions.clear()
                    msg = "Tarefa concluída · pausa para café"
                    floor.last_message = msg
                    if prev_state != "idle" or removed is not None:
                        floor.append_log("sistema", msg, "idle", source, now)
                    payload, clients = self._broadcast_floor_event_unlocked(
                        floor,
                        event_type="idle",
                        message=msg,
                        source=source,
                        conversation_id=raw_conv,
                        now=now,
                    )
                snap_p = None
                turn_dur = floor.turn_duration_s
                turn_rem = remaining
                cur_state = floor.state
            else:
                snap_p = None

        if ev_type == "session_start":
            if snap_p:
                self._push_to_clients(clients, snap_p)
            if transcript_path:
                items, is_init = self.tailer.register_and_poll(
                    transcript_path, raw_conv, floor._conv_agents.get(raw_conv, "kakashi"), floor_id=fid
                )
                self._emit_chat_items(items, is_initial=is_init)
            return {"ok": True, "floor_id": fid, "state": cur_state}

        if ev_type == "turn_done":
            if struct_changed:
                with self._lock:
                    sp, sc = self._broadcast_snapshot_unlocked("floors_snapshot")
                self._push_to_clients(sc, sp)
            self._push_to_clients(clients, payload)
            if transcript_path:
                items, is_init = self.tailer.register_and_poll(
                    transcript_path, raw_conv, floor._conv_agents.get(raw_conv, "kakashi"), floor_id=fid
                )
                self._emit_chat_items(items, is_initial=is_init)
            return {
                "ok": True,
                "floor_id": fid,
                "state": cur_state,
                "active_sessions": turn_rem,
                "dirty_files": dirty,
                "turn_duration_s": turn_dur,
            }

        # Eventos de atividade working / review / idle
        state = str(data.get("state") or ev_type or "working").lower()
        if state in {"file_change", "file_changed"}:
            state = "working"
        if state not in {"working", "review", "idle"}:
            state = "working"

        file_rel = str(data.get("file") or "").replace("\\", "/").strip()
        if file_rel:
            try:
                p = Path(file_rel)
                if p.is_absolute():
                    p_res = p.resolve()
                    if floor.root and p_res.is_relative_to(floor.root):
                        file_rel = p_res.relative_to(floor.root).as_posix()
                    else:
                        file_rel = p_res.name
            except (ValueError, OSError):
                pass

        desired_agent = normalize_agent_id(data.get("agent"))
        if not desired_agent:
            if file_rel:
                desired_agent = pick_agent_for_file(file_rel)
            elif state == "review":
                desired_agent = "sasuke"
            else:
                desired_agent = "kakashi"

        action_kind = str(data.get("action_kind") or "code").strip().lower()
        if action_kind not in {"code", "read", "search", "plan", "orchestrate"}:
            action_kind = "code"

        message = str(data.get("message") or "").strip()
        if not message:
            if file_rel:
                message = f"Editando {file_rel.rsplit('/', 1)[-1]}"
            elif state == "review":
                message = "Pronto para revisão"
            elif state == "idle":
                message = "Pausa para café"
            else:
                message = "Trabalhando..."

        with self._lock:
            floor.prune_stale_sessions(now)
            floor.updated_at = now
            if state == "working":
                agent = floor.resolve_session_agent(conv_key, desired_agent)
                floor.ensure_agent_in_squad(agent)
                prev_state = floor.state
                floor.state = "working"
                floor.last_activity = now
                if prev_state != "working" or floor.turn_started_at <= 0.0:
                    floor.turn_started_at = now
                    floor.turn_duration_s = 0.0
                if conv_key is not None:
                    prev_sess = floor.sessions.get(conv_key)
                    if prev_sess:
                        prev_ag = prev_sess.get("agent")
                        if prev_ag and prev_ag != agent:
                            still_used = {
                                s.get("agent")
                                for cid, s in floor.sessions.items()
                                if cid != conv_key and s.get("agent")
                            }
                            if prev_ag not in still_used:
                                floor.active_agents.pop(prev_ag, None)
                    floor.sessions[conv_key] = {
                        "floor_id": fid,
                        "conversation_id": conv_key,
                        "agent": agent,
                        "action_kind": action_kind,
                        "message": message[:80],
                        "file": file_rel,
                        "ts": now,
                    }
                    if raw_conv:
                        floor._conv_agents[raw_conv] = agent
                floor.active_agents[agent] = {
                    "agent": agent,
                    "state": "working",
                    "task": message[:80],
                    "file": file_rel,
                    "action_kind": action_kind,
                    "ts": now,
                }
            elif state == "review":
                agent = desired_agent
                floor.ensure_agent_in_squad(agent)
                if floor.turn_started_at > 0.0:
                    floor.turn_duration_s = round(max(0.0, now - floor.turn_started_at), 2)
                    floor.turn_started_at = 0.0
                floor.state = "review"
                floor.sessions.clear()
                floor.active_agents = {
                    agent: {"agent": agent, "state": "review", "task": message[:80], "file": file_rel, "action_kind": "", "ts": now}
                }
                if source == "mcp":
                    floor.last_activity = now
            else:
                agent = desired_agent
                if floor.turn_started_at > 0.0:
                    floor.turn_duration_s = round(max(0.0, now - floor.turn_started_at), 2)
                    floor.turn_started_at = 0.0
                floor.state = "idle"
                floor.active_agents.clear()
                floor.sessions.clear()
                if source == "mcp":
                    floor.last_activity = now

            floor.last_message = message[:80]
            floor.last_agent = agent
            floor.last_file = file_rel
            floor.last_action_kind = action_kind if state == "working" else ""
            floor.append_log(agent, message, state, source, now)

            if struct_changed:
                payload, clients = self._broadcast_snapshot_unlocked("floors_snapshot")
            else:
                payload, clients = self._broadcast_floor_event_unlocked(
                    floor,
                    event_type="file_change" if file_rel else state,
                    agent=agent,
                    file_rel=file_rel,
                    message=message,
                    source=source,
                    conversation_id=raw_conv,
                    action_kind=action_kind if state == "working" else "",
                    notify_sound=(state == "review"),
                    now=now,
                )
            cur_state = floor.state
            cur_sessions = len(floor.sessions)

        self._push_to_clients(clients, payload)
        if transcript_path:
            items, is_init = self.tailer.register_and_poll(transcript_path, raw_conv, agent, floor_id=fid)
            self._emit_chat_items(items, is_initial=is_init)
        return {"ok": True, "floor_id": fid, "state": cur_state, "agent": agent, "active_sessions": cur_sessions}

    def client_count(self) -> int:
        with self._lock:
            return len(self._clients)

    def health_payload(self, udp_port: int) -> dict[str, Any]:
        now = time.time()
        with self._lock:
            for floor in self.floors.values():
                floor.prune_stale_sessions(now)
            sel = self._selected_floor_unlocked()
            overall_working = any(f.state == "working" for f in self.floors.values())
            overall_review = any(f.state == "review" for f in self.floors.values())
            global_state = "working" if overall_working else ("review" if overall_review else sel.state)
            return {
                "status": "ok",
                "version": "2.1",
                "pid": os.getpid(),
                "state": global_state,
                "floor_state": sel.state,
                "selected_floor_id": sel.uid,
                "clients": len(self._clients),
                "root": str(sel.root) if sel.root else "",
                "project": sel.root.name if sel.root else sel.name,
                "branch": sel.branch,
                "dirty_files": sel.dirty_count,
                "dirty_list": list(sel.dirty_list),
                "turn_started_at": sel.turn_started_at,
                "turn_duration_s": sel.turn_duration_s,
                "active_sessions": self._all_active_sessions_unlocked(),
                "floors": self._serialize_floors_unlocked(include_chat=False),
                "auto_follow": self.auto_follow,
                "udp_port": udp_port,
                "uptime_s": round(now - self.started_at, 1),
            }


class RepoWatcher(threading.Thread):
    """Monitora arquivos por repositório único, atualiza Git por andar, timeouts e transcripts."""

    def __init__(self, hub: OfficeHub, poll_interval: float = 1.0) -> None:
        super().__init__(daemon=True)
        self.hub = hub
        self.poll_interval = poll_interval
        self._stop_event = threading.Event()
        self._repo_cache: dict[str, dict[str, Any]] = {}

    def stop(self) -> None:
        self._stop_event.set()

    def _scan_files(self, root: Path | None) -> dict[str, float]:
        if not root or not root.is_dir():
            return {}
        snapshot: dict[str, float] = {}
        root_str = str(root)
        count = 0
        for dirpath, dirnames, filenames in os.walk(root_str):
            dirnames[:] = [d for d in dirnames if d not in IGNORE_DIRS and not d.startswith(".git")]
            for fname in filenames:
                full_path = os.path.join(dirpath, fname)
                try:
                    mtime = os.path.getmtime(full_path)
                except OSError:
                    continue
                rel = os.path.relpath(full_path, root_str).replace("\\", "/")
                snapshot[rel] = mtime
                count += 1
                if count >= MAX_WATCH_FILES:
                    return snapshot
        return snapshot

    def run(self) -> None:
        while not self._stop_event.is_set():
            self._stop_event.wait(self.poll_interval)
            if self._stop_event.is_set():
                break

            now = time.time()
            with self.hub._lock:
                unique_roots: dict[str, Path] = {}
                for fl in self.hub.floors.values():
                    if fl.root and fl.root.is_dir() and not self.hub._is_ignored_unlocked(fl.root):
                        unique_roots[str(fl.root)] = fl.root

            # Limpa cache de raízes que não têm mais andares
            for stale_r in list(self._repo_cache.keys()):
                if stale_r not in unique_roots:
                    self._repo_cache.pop(stale_r, None)

            # 1) Varre mtimes e Git uma vez por repositório único
            for root_str, root_path in unique_roots.items():
                entry = self._repo_cache.get(root_str)
                if entry is None:
                    dirty, branch, dirty_list = inspect_git(root_path)
                    entry = {
                        "mtimes": self._scan_files(root_path),
                        "last_git": now,
                        "dirty": dirty,
                        "branch": branch,
                        "dirty_list": dirty_list,
                    }
                    self._repo_cache[root_str] = entry
                    changed: list[str] = []
                else:
                    current = self._scan_files(root_path)
                    prev_m = entry["mtimes"]
                    changed = [rel for rel, mt in current.items() if rel not in prev_m or mt > prev_m[rel]]
                    entry["mtimes"] = current

                    if (changed and (now - entry["last_git"]) >= 1.5) or ((now - entry["last_git"]) >= 4.0):
                        dirty, branch, dirty_list = inspect_git(root_path)
                        entry["dirty"] = dirty
                        entry["branch"] = branch
                        entry["dirty_list"] = dirty_list
                        entry["last_git"] = now

                if changed:
                    with self.hub._lock:
                        cands = [f for f in self.hub.floors.values() if f.root == root_path and not f.is_subagent]
                        if cands:
                            sel = self.hub._selected_floor_unlocked()
                            target_fl = sel if sel in cands else max(cands, key=lambda f: f.updated_at)
                            target_fid = target_fl.uid
                        else:
                            target_fid = ""
                    if target_fid:
                        for rel in changed[:4]:
                            agent = pick_agent_for_file(rel)
                            short_name = rel.rsplit("/", 1)[-1]
                            self.hub.handle_incoming_event(
                                {
                                    "floor_id": target_fid,
                                    "type": "file_change",
                                    "state": "working",
                                    "file": rel,
                                    "agent": agent,
                                    "action_kind": "code",
                                    "message": f"Editando {short_name}",
                                    "source": "watcher",
                                }
                            )

            # 2) Sincroniza Git por andar e avalia timeouts independentes por andar
            outgoing: list[tuple[list[queue.Queue[str]], str]] = []
            with self.hub._lock:
                for fl in list(self.hub.floors.values()):
                    if fl.root and str(fl.root) in self._repo_cache:
                        rcache = self._repo_cache[str(fl.root)]
                        d_cnt = int(rcache["dirty"])
                        br = str(rcache["branch"])
                        d_list = list(rcache["dirty_list"])
                        git_changed = (d_cnt != fl.dirty_count) or (br != fl.branch) or (d_list != fl.dirty_list)
                        prev_dirty = fl.dirty_count
                        fl.dirty_count = d_cnt
                        fl.branch = br
                        fl.dirty_list = d_list

                        if git_changed:
                            if fl.state == "review" and prev_dirty > 0 and d_cnt == 0:
                                fl.state = "idle"
                                fl.active_agents.clear()
                                fl.turn_started_at = 0.0
                                fl.last_message = "Repositório limpo · pausa para café"
                                fl.append_log("sistema", fl.last_message, "idle", "watcher", now)
                                p, cl = self.hub._broadcast_floor_event_unlocked(
                                    fl, event_type="idle", message=fl.last_message, source="watcher", now=now
                                )
                                outgoing.append((cl, p))
                                continue
                            p, cl = self.hub._broadcast_floor_event_unlocked(
                                fl,
                                event_type="git_sync",
                                agent=fl.last_agent,
                                message=f"{d_cnt} arquivo(s) pendentes" if d_cnt > 0 else "Repositório limpo",
                                source="watcher",
                                now=now,
                            )
                            outgoing.append((cl, p))

                    pruned = fl.prune_stale_sessions(now)
                    has_sess = len(fl.sessions) > 0
                    if pruned and has_sess:
                        for sess in pruned:
                            ag = str(sess.get("agent") or "")
                            cid = str(sess.get("conversation_id") or "")
                            p, cl = self.hub._broadcast_floor_event_unlocked(
                                fl,
                                event_type="session_done",
                                agent=ag,
                                conversation_id=cid,
                                action_kind="code",
                                message=f"{ag or 'Sessão'} expirou por inatividade",
                                source="watcher",
                                now=now,
                            )
                            outgoing.append((cl, p))

                    if fl.state == "working" and not has_sess and fl.last_activity > 0 and (now - fl.last_activity) >= self.hub.idle_seconds:
                        if fl.root:
                            d_now, br_now, dl_now = inspect_git(fl.root)
                            fl.dirty_count = d_now
                            fl.branch = br_now
                            fl.dirty_list = dl_now
                        if fl.turn_started_at > 0.0:
                            fl.turn_duration_s = round(max(0.0, now - fl.turn_started_at), 2)
                            fl.turn_started_at = 0.0
                        fl.sessions.clear()
                        if fl.dirty_count > 0:
                            fl.state = "review"
                            msg = f"{fl.dirty_count} arquivo(s) para revisar"
                            fl.last_message = msg
                            fl.last_agent = "sasuke"
                            fl.ensure_agent_in_squad("sasuke")
                            fl.active_agents = {
                                "sasuke": {"agent": "sasuke", "state": "review", "task": msg, "file": "", "action_kind": "", "ts": now}
                            }
                            fl.append_log("sasuke", msg, "review", "watcher", now)
                            p, cl = self.hub._broadcast_floor_event_unlocked(
                                fl,
                                event_type="review",
                                agent="sasuke",
                                message=msg,
                                source="watcher",
                                notify_sound=True,
                                now=now,
                            )
                            outgoing.append((cl, p))
                        else:
                            fl.state = "idle"
                            fl.active_agents.clear()
                            fl.last_message = "Pausa para o café"
                            fl.append_log("sistema", fl.last_message, "idle", "watcher", now)
                            p, cl = self.hub._broadcast_floor_event_unlocked(
                                fl, event_type="idle", message=fl.last_message, source="watcher", now=now
                            )
                            outgoing.append((cl, p))

            for cl, p in outgoing:
                self.hub._push_to_clients(cl, p)

            # 3) Faz polling incremental dos transcripts de todos os andares ativos
            new_chat = self.hub.tailer.poll_all()
            if new_chat:
                self.hub._emit_chat_items(new_chat, is_initial=False)


class UdpEventServer(threading.Thread):
    """Recebe datagramas UDP (<1ms) dos hooks do Antigravity e do MCP."""

    def __init__(self, hub: OfficeHub, port: int) -> None:
        super().__init__(daemon=True)
        self.hub = hub
        self.port = port
        self._stop_event = threading.Event()
        self._sock: socket.socket | None = None

    def start_bind(self) -> bool:
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.bind(("127.0.0.1", self.port))
            sock.settimeout(0.5)
            self._sock = sock
            return True
        except OSError:
            return False

    def stop(self) -> None:
        self._stop_event.set()
        if self._sock:
            try:
                self._sock.close()
            except OSError:
                pass

    def run(self) -> None:
        if not self._sock:
            return
        while not self._stop_event.is_set():
            try:
                raw, _ = self._sock.recvfrom(16_384)
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                data = json.loads(raw.decode("utf-8"))
                if isinstance(data, dict):
                    self.hub.handle_incoming_event(data)
            except (UnicodeDecodeError, json.JSONDecodeError):
                continue


def make_handler(hub: OfficeHub, html_path: Path, udp_port: int, server_ref: dict[str, ThreadingHTTPServer]):
    class OfficeHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def _send_bytes(self, code: int, content_type: str, raw: bytes, cache: str = "no-cache") -> None:
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", cache)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _send_json(self, code: int, body: dict[str, Any]) -> None:
            raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self._send_bytes(code, "application/json; charset=utf-8", raw)

        def _read_json_body(self) -> dict[str, Any] | None:
            length = int(self.headers.get("Content-Length", "0") or "0")
            raw = self.rfile.read(min(length, 65_536))
            try:
                parsed = json.loads(raw.decode("utf-8") or "{}")
                return parsed if isinstance(parsed, dict) else {}
            except (UnicodeDecodeError, json.JSONDecodeError):
                return None

        def do_OPTIONS(self) -> None:
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.end_headers()

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)

            if path in {"/", "/index.html"}:
                if not html_path.exists():
                    self._send_json(404, {"error": f"index.html não encontrado em {html_path}"})
                    return
                self._send_bytes(200, "text/html; charset=utf-8", html_path.read_bytes())
                return

            if path == "/manifest.json":
                self._send_bytes(200, "application/manifest+json; charset=utf-8", MANIFEST_JSON)
                return

            if path == "/icon.svg":
                self._send_bytes(200, "image/svg+xml; charset=utf-8", ICON_SVG, cache="public, max-age=3600")
                return

            if path == "/health":
                self._send_json(200, hub.health_payload(udp_port))
                return

            if path == "/floors":
                with hub._lock:
                    floors_list = hub._serialize_floors_unlocked(include_chat=False)
                    sel_id = hub.selected_floor_id
                    auto_follow = hub.auto_follow
                    ignored = list(hub.ignored_projects)
                self._send_json(
                    200,
                    {
                        "selected_floor_id": sel_id,
                        "auto_follow": auto_follow,
                        "floors": floors_list,
                        "ignored_projects": ignored,
                    },
                )
                return

            if path == "/chat":
                req_fid = (qs.get("floor_id") or [""])[0]
                with hub._lock:
                    fl = hub.floors.get(req_fid) if req_fid else hub._selected_floor_unlocked()
                    if not fl:
                        self._send_json(404, {"error": "Andar não encontrado"})
                        return
                    fid = fl.uid
                    msgs = list(fl.chat_history[-40:])
                    thoughts = dict(fl.live_thoughts)
                self._send_json(200, {"floor_id": fid, "chat_messages": msgs, "live_thoughts": thoughts})
                return

            if path == "/projects":
                with hub._lock:
                    now = time.time()
                    for fl in hub.floors.values():
                        fl.prune_stale_sessions(now)
                    sel = hub._selected_floor_unlocked()
                    recent = list(hub.recent_projects)
                    ignored = list(hub.ignored_projects)
                    auto_follow = hub.auto_follow
                    floors_list = hub._serialize_floors_unlocked(include_chat=False)
                    all_sess = hub._all_active_sessions_unlocked()
                self._send_json(
                    200,
                    {
                        "current": {
                            "floor_id": sel.uid,
                            "root": str(sel.root) if sel.root else "",
                            "project": sel.root.name if sel.root else sel.name,
                            "branch": sel.branch,
                            "dirty_files": sel.dirty_count,
                            "dirty_list": list(sel.dirty_list),
                        },
                        "dirty_list": list(sel.dirty_list),
                        "turn_started_at": sel.turn_started_at,
                        "turn_duration_s": sel.turn_duration_s,
                        "active_sessions": all_sess,
                        "floors": floors_list,
                        "selected_floor_id": sel.uid,
                        "auto_follow": auto_follow,
                        "recent": recent,
                        "ignored_projects": ignored,
                    },
                )
                return

            if path == "/events":
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "keep-alive")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()

                q = hub.subscribe()
                try:
                    while True:
                        try:
                            payload = q.get(timeout=15.0)
                            self.wfile.write(f"data: {payload}\n\n".encode("utf-8"))
                            self.wfile.flush()
                        except queue.Empty:
                            self.wfile.write(b": keepalive\n\n")
                            self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
                finally:
                    hub.unsubscribe(q)
                return

            self._send_json(404, {"error": "not found"})

        def do_POST(self) -> None:
            path = self.path.split("?", 1)[0]

            if path == "/event":
                data = self._read_json_body()
                if data is None:
                    self._send_json(400, {"error": "invalid json"})
                    return
                res = hub.handle_incoming_event(data)
                self._send_json(200, res)
                return

            if path == "/floor/select":
                data = self._read_json_body()
                if data is None:
                    self._send_json(400, {"error": "invalid json"})
                    return
                fid = str(data.get("floor_id") or "").strip()
                res = hub.select_floor(fid)
                if not res:
                    self._send_json(404, {"error": "Andar não encontrado"})
                    return
                self._send_json(200, res)
                return

            if path == "/floor/create":
                data = self._read_json_body()
                if data is None:
                    self._send_json(400, {"error": "invalid json"})
                    return
                name = str(data.get("name") or "").strip() or "Novo Andar"
                raw_root = str(data.get("root") or "").strip()
                if raw_root and not Path(raw_root).is_dir():
                    self._send_json(400, {"error": f"Diretório inválido: {raw_root}"})
                    return
                res = hub.create_floor(
                    name=name,
                    root_path=raw_root,
                    branch=str(data.get("branch") or "").strip(),
                    theme=str(data.get("theme") or "konoha").strip(),
                    squad=data.get("squad") if isinstance(data.get("squad"), list) else None,
                    select=bool(data.get("select", True)),
                )
                self._send_json(200, res)
                return

            if path == "/floor/update":
                data = self._read_json_body()
                if data is None:
                    self._send_json(400, {"error": "invalid json"})
                    return
                fid = str(data.get("floor_id") or "").strip()
                res = hub.update_floor(
                    fid,
                    title=str(data["title"]) if "title" in data else None,
                    name=str(data["name"]) if "name" in data else None,
                    theme=str(data["theme"]) if "theme" in data else None,
                    squad=data.get("squad") if isinstance(data.get("squad"), list) else None,
                    root_path=str(data["root"]) if "root" in data else None,
                )
                if res is None:
                    self._send_json(404, {"error": "Andar não encontrado"})
                    return
                if "error" in res:
                    self._send_json(400, res)
                    return
                self._send_json(200, res)
                return

            if path == "/floor/remove":
                data = self._read_json_body()
                if data is None:
                    self._send_json(400, {"error": "invalid json"})
                    return
                fid = str(data.get("floor_id") or "").strip()
                res = hub.remove_floor(fid)
                if not res.get("ok"):
                    self._send_json(400, res)
                    return
                self._send_json(200, res)
                return

            if path == "/project":
                data = self._read_json_body()
                if data is None:
                    self._send_json(400, {"error": "invalid json"})
                    return
                if "auto_follow" in data:
                    with hub._lock:
                        hub.auto_follow = bool(data["auto_follow"])
                        p, cl = hub._broadcast_snapshot_unlocked("floors_snapshot")
                    hub._push_to_clients(cl, p)
                raw_root = str(data.get("root") or "").strip()
                if raw_root:
                    target = Path(raw_root)
                    if not target.is_dir():
                        self._send_json(400, {"error": f"Diretório inválido: {raw_root}"})
                        return
                    fid = str(data.get("floor_id") or "").strip() or None
                    hub.link_project(target, floor_id=fid, source="ui")
                self._send_json(200, hub.health_payload(udp_port))
                return

            project_ops = {
                "/project/remove": hub.remove_recent_project,
                "/project/ignore": hub.ignore_project,
                "/project/unignore": hub.unignore_project,
            }
            if path in project_ops:
                data = self._read_json_body()
                if data is None:
                    self._send_json(400, {"error": "invalid json"})
                    return
                res = project_ops[path](str(data.get("root") or ""))
                self._send_json(200 if res.get("ok") else 400, res)
                return

            if path == "/chat/clear":
                data = self._read_json_body() or {}
                fid = str(data.get("floor_id") or "").strip() or None
                cleared_fid = hub.clear_chat(fid)
                self._send_json(200, {"ok": True, "floor_id": cleared_fid})
                return

            if path == "/shutdown":
                self._send_json(200, {"ok": True, "message": "Encerrando Agent Office"})
                srv = server_ref.get("instance")
                if srv:
                    threading.Thread(target=srv.shutdown, daemon=True).start()
                return

            self._send_json(404, {"error": "not found"})

    return OfficeHandler


class ReusableThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = os.name != "nt"
    daemon_threads = True

    def handle_error(self, request: Any, client_address: Any) -> None:
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionAbortedError, ConnectionResetError, BrokenPipeError)):
            return
        super().handle_error(request, client_address)


def _check_existing_instance(port: int) -> dict[str, Any] | None:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=0.6) as resp:
            if resp.status == 200:
                return json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, json.JSONDecodeError):
        return None
    return None


def _port_is_closed(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.2):
            return False
    except OSError:
        return True


def _request_shutdown(port: int) -> bool:
    req = urllib.request.Request(f"http://127.0.0.1:{port}/shutdown", data=b"{}", method="POST")
    try:
        with urllib.request.urlopen(req, timeout=1.0):
            pass
    except (urllib.error.URLError, OSError):
        return False
    for _ in range(30):
        time.sleep(0.1)
        if _port_is_closed(port):
            return True
    return False


def main() -> None:
    script_dir = Path(__file__).resolve().parent

    parser = argparse.ArgumentParser(description="Konoha Agent Office HQ server")
    parser.add_argument("--port", type=int, default=DEFAULT_HTTP_PORT)
    parser.add_argument("--udp-port", type=int, default=DEFAULT_UDP_PORT)
    parser.add_argument("--root", type=Path, default=None, help="Diretório inicial opcional do projeto")
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=Path(os.environ["AGENT_OFFICE_DATA_DIR"]) if os.environ.get("AGENT_OFFICE_DATA_DIR") else None,
        help="Diretório de persistência de dados",
    )
    parser.add_argument("--idle", type=float, default=15.0)
    parser.add_argument("--auto-follow", action="store_true", help="Alternar andar focado automaticamente ao receber hooks")
    parser.add_argument("--no-auto-follow", action="store_true", help="Manter andar focado fixo (padrão na v2.0)")
    parser.add_argument("--replace", action="store_true", help="Encerra instância anterior na porta antes de subir")
    args = parser.parse_args()

    existing = _check_existing_instance(args.port)
    if existing:
        if args.replace:
            _request_shutdown(args.port)
        else:
            print(
                f"Agent Office já está ativo em http://127.0.0.1:{args.port} (PID {existing.get('pid')}).",
                flush=True,
            )
            return

    initial_root: Path | None = None
    if args.root is not None:
        candidate = args.root.resolve()
        if candidate.is_dir():
            initial_root = candidate
    else:
        parent = script_dir.parent if script_dir.name == ".agent-office" else script_dir
        if (parent / ".git").exists():
            initial_root = parent

    if args.data_dir is not None:
        data_dir = args.data_dir.resolve()
    else:
        data_dir = Path.home() / ".agent-office"
        if not data_dir.exists() and script_dir.name == ".agent-office":
            data_dir = script_dir

    if sys.stdout is None or sys.stderr is None:
        try:
            data_dir.mkdir(parents=True, exist_ok=True)
            log_fh = open(data_dir / "office.log", "a", encoding="utf-8")
            if sys.stdout is None:
                sys.stdout = log_fh
            if sys.stderr is None:
                sys.stderr = log_fh
        except OSError:
            pass

    html_path = script_dir / "index.html"
    hub = OfficeHub(
        root=initial_root,
        data_dir=data_dir,
        idle_seconds=args.idle,
        auto_follow=bool(args.auto_follow and not args.no_auto_follow),
    )
    watcher = RepoWatcher(hub=hub)
    watcher.start()

    udp_server = UdpEventServer(hub=hub, port=args.udp_port)
    udp_active = udp_server.start_bind()
    if not udp_active and args.replace:
        for _ in range(20):
            time.sleep(0.1)
            udp_active = udp_server.start_bind()
            if udp_active:
                break
    if udp_active:
        udp_server.start()

    server_ref: dict[str, ThreadingHTTPServer] = {}
    handler_cls = make_handler(hub, html_path, args.udp_port if udp_active else 0, server_ref)
    server: ReusableThreadingHTTPServer | None = None
    for attempt in range(20):
        try:
            server = ReusableThreadingHTTPServer(("127.0.0.1", args.port), handler_cls)
            break
        except OSError:
            if not args.replace or attempt == 19:
                raise
            time.sleep(0.1)
    assert server is not None
    server_ref["instance"] = server

    root_label = str(initial_root) if initial_root else "multi-andar via Antigravity"
    print(
        f"Konoha Agent Office HQ v2.1 ativo em http://127.0.0.1:{args.port} "
        f"(UDP :{args.udp_port if udp_active else 'off'}, {root_label})",
        flush=True,
    )

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nEncerrando Agent Office HQ...", flush=True)
    finally:
        server.server_close()
        udp_server.stop()
        watcher.stop()


if __name__ == "__main__":
    main()
