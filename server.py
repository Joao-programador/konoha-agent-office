#!/usr/bin/env python3
"""Konoha Agent Office — servidor local HTTP/SSE + listener UDP (Python stdlib)."""

from __future__ import annotations

import argparse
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
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

DEFAULT_HTTP_PORT = int(os.environ.get("AGENT_OFFICE_PORT", "4321"))
DEFAULT_UDP_PORT = int(os.environ.get("AGENT_OFFICE_UDP_PORT", "4322"))
MAX_WATCH_FILES = 6000
MAX_RECENT_PROJECTS = 8
MAX_DIRTY_LIST = 40
MAX_CHAT_HISTORY = 60
MAX_TRACKED_TRANSCRIPTS = 6
MAX_TRANSCRIPT_TAIL_BYTES = 262_144
SESSION_TTL_SECONDS = 45.0
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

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
    *[a for a in CHARACTER_ALIASES if a not in {"naruto", "itachi", "kakashi", "shikamaru", "rocklee", "hinata", "konan", "sasuke"}],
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
        "name": "Konoha Agent Office",
        "short_name": "Agent Office",
        "description": "Escritório pixel art em tempo real para acompanhar agentes no Antigravity.",
        "start_url": "/",
        "display": "standalone",
        "background_color": "#141312",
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
    if ext in {".css", ".scss", ".sass", ".less", ".html", ".htm", ".svg", ".jsx", ".tsx", ".vue", ".svelte"} or _RE_UI_PATH.search(lower):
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
    if ext in {".md", ".mdx", ".rst", ".txt", ".adoc"} or _RE_DOCS_PATH.search(lower) or name.split(".", 1)[0] in {"readme", "license", "changelog"}:
        return "sai"

    idx = int(hashlib.md5(lower.encode("utf-8")).hexdigest(), 16) % len(GENERAL_AGENTS)
    return GENERAL_AGENTS[idx]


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

        # Sobe até encontrar .git (parando antes da raiz/HOME)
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
    """Lê incrementalmente transcript_full.jsonl / transcript.jsonl por byte offset."""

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

    def _parse_entry(self, entry: dict[str, Any], conv_id: str, agent: str) -> dict[str, Any] | None:
        ev_type = str(entry.get("type") or "")
        step_idx = int(entry.get("step_index") or 0)
        ts = _parse_iso_ts(entry.get("created_at"))
        cid = conv_id or "main"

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
                "conversation_id": conv_id,
                "agent": "user",
                "text": text[:12000],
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

        if is_initial and st.st_size > MAX_TRANSCRIPT_TAIL_BYTES:
            offset = st.st_size - MAX_TRANSCRIPT_TAIL_BYTES

        if st.st_size == offset:
            meta["initialized"] = True
            return [], is_initial

        try:
            with path.open("rb") as fh:
                fh.seek(offset)
                if is_initial and offset > 0:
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

        parsed: list[dict[str, Any]] = []
        for raw_line in lines:
            s = raw_line.strip()
            if not s:
                continue
            try:
                obj = json.loads(s)
            except json.JSONDecodeError:
                continue
            if isinstance(obj, dict):
                item = self._parse_entry(obj, meta["conversation_id"], meta["agent"])
                if item:
                    parsed.append(item)
        return parsed, is_initial

    def register_and_poll(self, raw_path: str, conversation_id: str, agent: str) -> tuple[list[dict[str, Any]], bool]:
        target = self._resolve_target(raw_path)
        if not target:
            return [], False
        key = str(target)
        with self._lock:
            existing = self._sources.get(key)
            if existing is None:
                if len(self._sources) >= MAX_TRACKED_TRANSCRIPTS:
                    oldest = min(self._sources.items(), key=lambda kv: kv[1].get("last_seen", 0.0))[0]
                    self._sources.pop(oldest, None)
                self._sources[key] = {
                    "path": target,
                    "conversation_id": conversation_id,
                    "agent": agent or "kakashi",
                    "offset": 0,
                    "partial": "",
                    "initialized": False,
                    "last_seen": time.time(),
                }
            else:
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

    def reset_seen(self) -> None:
        with self._lock:
            self._pending_thinking.clear()
            self._pending_tools.clear()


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


class OfficeHub:
    """Gerencia clientes SSE conectados, projeto ativo e estado do escritório."""

    def __init__(
        self,
        root: Path | None,
        data_dir: Path,
        idle_seconds: float = 15.0,
        auto_follow: bool = True,
    ) -> None:
        self.root = root.resolve() if root else None
        self.data_dir = data_dir
        self.idle_seconds = idle_seconds
        self.auto_follow = auto_follow
        self.started_at = time.time()
        self._lock = threading.Lock()
        self._clients: set[queue.Queue[str]] = set()
        self.state = "idle"
        self.last_activity = 0.0
        self.dirty_count, self.branch, self.dirty_list = inspect_git(self.root)
        self.root_generation = 0
        self.active_agents: dict[str, dict[str, Any]] = {}
        self.sessions: dict[str, dict[str, Any]] = {}
        self._conv_agents: dict[str, str] = {}
        self.chat_history: list[dict[str, Any]] = []
        self.live_thoughts: dict[str, dict[str, Any]] = {}
        self.tailer = TranscriptTailer()
        self.turn_started_at = 0.0
        self.turn_duration_s = 0.0
        self.recent_projects: list[str] = self._load_recent_projects()
        if self.root:
            self._record_recent_unlocked(self.root)
        self.last_event: dict[str, Any] = self._build_event(
            event_type="snapshot",
            state="idle",
            message="Escritório conectado" if self.root else "Aguardando atividade do Antigravity",
            source="server",
        )
        self.last_event["dirty_files"] = self.dirty_count
        self.last_event["dirty_list"] = list(self.dirty_list)
        self.last_event["project"] = self.project_name()
        self.last_event["branch"] = self.branch
        self.last_event["root"] = str(self.root) if self.root else ""
        self.last_event["turn_started_at"] = 0.0
        self.last_event["turn_duration_s"] = 0.0
        self.last_event["active_sessions"] = []

    def _recent_file(self) -> Path:
        return self.data_dir / "recent_projects.json"

    def _load_recent_projects(self) -> list[str]:
        try:
            raw = self._recent_file().read_text(encoding="utf-8")
            items = json.loads(raw)
            if isinstance(items, list):
                valid = []
                for item in items:
                    p = Path(str(item))
                    if p.is_dir() and str(p) not in valid:
                        valid.append(str(p))
                return valid[:MAX_RECENT_PROJECTS]
        except (OSError, json.JSONDecodeError):
            pass
        return []

    def _save_recent_projects_unlocked(self) -> None:
        try:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            self._recent_file().write_text(
                json.dumps(self.recent_projects, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except OSError:
            pass

    def _record_recent_unlocked(self, path: Path) -> None:
        p_str = str(path.resolve())
        if p_str in self.recent_projects:
            self.recent_projects.remove(p_str)
        self.recent_projects.insert(0, p_str)
        self.recent_projects = self.recent_projects[:MAX_RECENT_PROJECTS]
        self._save_recent_projects_unlocked()

    def project_name(self) -> str:
        if not self.root:
            return "Aguardando projeto"
        return self.root.name or str(self.root)

    def _active_sessions_unlocked(self) -> list[dict[str, Any]]:
        return [
            {
                "conversation_id": s["conversation_id"],
                "agent": s["agent"],
                "action_kind": s.get("action_kind", "code"),
                "message": s.get("message", ""),
                "file": s.get("file", ""),
                "ts": s.get("ts", 0.0),
            }
            for s in self.sessions.values()
        ]

    def _prune_stale_sessions_unlocked(self, now: float) -> list[dict[str, Any]]:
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

    def _resolve_session_agent_unlocked(self, conv_key: str | None, desired_agent: str) -> str:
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
        for cand in ROSTER_FALLBACK_ORDER:
            if cand not in busy_by_others:
                return cand
        return desired_agent

    def _build_event(
        self,
        *,
        event_type: str,
        state: str,
        message: str,
        source: str,
        agent: str = "",
        file_rel: str = "",
        conversation_id: str = "",
        action_kind: str = "",
    ) -> dict[str, Any]:
        return {
            "type": event_type,
            "state": state,
            "agent": agent,
            "file": file_rel,
            "message": message[:80],
            "source": source,
            "conversation_id": conversation_id,
            "action_kind": action_kind,
            "timestamp": time.time(),
        }

    def snapshot_payload(self) -> dict[str, Any]:
        with self._lock:
            self._prune_stale_sessions_unlocked(time.time())
            return {
                "type": "snapshot",
                "state": self.state,
                "agent": self.last_event.get("agent", ""),
                "file": self.last_event.get("file", ""),
                "message": self.last_event.get("message", "Escritório conectado"),
                "action_kind": self.last_event.get("action_kind", ""),
                "conversation_id": self.last_event.get("conversation_id", ""),
                "source": "server",
                "dirty_files": self.dirty_count,
                "dirty_list": list(self.dirty_list),
                "project": self.project_name(),
                "branch": self.branch,
                "root": str(self.root) if self.root else "",
                "auto_follow": self.auto_follow,
                "recent_projects": list(self.recent_projects),
                "turn_started_at": self.turn_started_at,
                "turn_duration_s": self.turn_duration_s,
                "active_sessions": self._active_sessions_unlocked(),
                "chat_messages": list(self.chat_history[-40:]),
                "live_thoughts": dict(self.live_thoughts),
                "timestamp": time.time(),
            }

    def subscribe(self) -> queue.Queue[str]:
        q: queue.Queue[str] = queue.Queue(maxsize=64)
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

    def _broadcast_unlocked(self, event: dict[str, Any], now: float | None = None) -> tuple[str, list[queue.Queue[str]]]:
        now = time.time() if now is None else now
        event.setdefault("timestamp", now)
        ev_type = str(event.get("type") or "").lower()
        state = str(event.get("state") or ev_type or "idle").lower()

        is_meta_sync = ev_type in {"git_sync", "project_change"}
        if not is_meta_sync:
            if ev_type == "session_done":
                self.state = "working"
                self.last_activity = now
            elif state in {"working", "file_change", "file_changed"}:
                prev_state = self.state
                self.state = "working"
                self.last_activity = now
                if prev_state != "working" or self.turn_started_at <= 0.0:
                    self.turn_started_at = now
                    self.turn_duration_s = 0.0
                ag = event.get("agent")
                if ag:
                    self.active_agents[ag] = {"task": event.get("message", ""), "ts": now}
            elif state == "review":
                if self.turn_started_at > 0.0:
                    self.turn_duration_s = round(max(0.0, now - self.turn_started_at), 2)
                    self.turn_started_at = 0.0
                self.state = "review"
                self.sessions.clear()
                if event.get("source") == "mcp":
                    self.last_activity = now
            elif state == "idle":
                if self.turn_started_at > 0.0:
                    self.turn_duration_s = round(max(0.0, now - self.turn_started_at), 2)
                    self.turn_started_at = 0.0
                self.state = "idle"
                self.active_agents.clear()
                self.sessions.clear()
                if event.get("source") == "mcp":
                    self.last_activity = now

        event.setdefault("dirty_files", self.dirty_count)
        event.setdefault("dirty_list", list(self.dirty_list))
        event.setdefault("project", self.project_name())
        event.setdefault("branch", self.branch)
        event.setdefault("root", str(self.root) if self.root else "")
        event.setdefault("turn_started_at", self.turn_started_at)
        event.setdefault("turn_duration_s", self.turn_duration_s)
        event.setdefault("active_sessions", self._active_sessions_unlocked())
        if not is_meta_sync:
            self.last_event = event
        payload = json.dumps(event, ensure_ascii=False)
        clients = list(self._clients)
        return payload, clients

    def broadcast(self, event: dict[str, Any]) -> None:
        now = time.time()
        with self._lock:
            payload, clients = self._broadcast_unlocked(event, now=now)
        self._push_to_clients(clients, payload)

    def set_root(self, new_root: Path, *, source: str = "server", announce: bool = True) -> bool:
        try:
            resolved = new_root.resolve()
        except OSError:
            return False
        if not resolved.is_dir():
            return False

        with self._lock:
            changed = self.root != resolved
            self.root = resolved
            self._record_recent_unlocked(resolved)
            if changed:
                self.root_generation += 1
        if not changed:
            return False

        dirty, branch, dirty_list = inspect_git(resolved)
        with self._lock:
            self.dirty_count = dirty
            self.branch = branch
            self.dirty_list = dirty_list

        if announce:
            self.broadcast(
                self._build_event(
                    event_type="project_change",
                    state=self.state,
                    agent="kakashi",
                    message=f"Projeto ativo: {resolved.name}",
                    source=source,
                )
            )
        return True

    def _emit_chat_items(self, items: list[dict[str, Any]], is_initial: bool = False) -> None:
        if not items:
            return
        chat_items: list[dict[str, Any]] = []
        latest_thought: dict[str, Any] | None = None

        with self._lock:
            for item in items:
                cid = item.get("conversation_id") or ""
                if item.get("role") == "assistant" and cid and cid in self._conv_agents:
                    item["agent"] = self._conv_agents[cid]
                if item.get("kind") == "thought":
                    self.live_thoughts[cid or "main"] = item
                    latest_thought = item
                else:
                    if item.get("role") == "assistant":
                        self.live_thoughts.pop(cid or "main", None)
                    self.chat_history.append(item)
                    chat_items.append(item)
            if len(self.chat_history) > MAX_CHAT_HISTORY:
                del self.chat_history[0 : len(self.chat_history) - MAX_CHAT_HISTORY]
            recent_snapshot = list(self.chat_history[-40:])
            live_thoughts_copy = dict(self.live_thoughts)
            clients = list(self._clients)

        if is_initial or len(chat_items) > 3:
            self._push_to_clients(
                clients,
                json.dumps(
                    {
                        "type": "chat_sync",
                        "chat_messages": recent_snapshot,
                        "live_thoughts": live_thoughts_copy,
                        "timestamp": time.time(),
                    },
                    ensure_ascii=False,
                ),
            )
            return

        for item in chat_items:
            self._push_to_clients(
                clients,
                json.dumps(
                    {
                        "type": "chat_message",
                        "item": item,
                        "live_thoughts": live_thoughts_copy,
                        "timestamp": time.time(),
                    },
                    ensure_ascii=False,
                ),
            )
        if latest_thought and not chat_items:
            self._push_to_clients(
                clients,
                json.dumps(
                    {
                        "type": "chat_thought",
                        "item": latest_thought,
                        "live_thoughts": live_thoughts_copy,
                        "timestamp": time.time(),
                    },
                    ensure_ascii=False,
                ),
            )

    def clear_chat(self) -> None:
        with self._lock:
            self.chat_history.clear()
            self.live_thoughts.clear()
            clients = list(self._clients)
        self.tailer.reset_seen()
        self._push_to_clients(
            clients,
            json.dumps(
                {"type": "chat_sync", "chat_messages": [], "live_thoughts": {}, "timestamp": time.time()},
                ensure_ascii=False,
            ),
        )

    def handle_incoming_event(self, data: dict[str, Any]) -> dict[str, Any]:
        """Processa eventos recebidos via POST /event ou UDP :4322."""
        source = str(data.get("source") or "mcp").lower()
        cwd = data.get("cwd")
        workspaces = data.get("workspacePaths")
        if not isinstance(workspaces, list):
            ws = data.get("workspace")
            workspaces = [ws] if isinstance(ws, str) and ws else None

        if (self.auto_follow or self.root is None) and (cwd or workspaces):
            detected = resolve_project_root(cwd, workspaces)
            if detected:
                self.set_root(detected, source=source, announce=(self.root is None or detected != self.root))

        raw_conv = str(data.get("conversation_id") or data.get("conversationId") or "").strip()
        conv_key: str | None = raw_conv if raw_conv else ("" if source == "hook" else None)
        transcript_path = str(data.get("transcript_path") or data.get("transcriptPath") or "").strip()

        ev_type = str(data.get("type") or "").lower()
        if ev_type == "session_start":
            if transcript_path:
                items, is_init = self.tailer.register_and_poll(
                    transcript_path, raw_conv, self._conv_agents.get(raw_conv, "kakashi")
                )
                self._emit_chat_items(items, is_initial=is_init)
            snap = self.snapshot_payload()
            with self._lock:
                clients = list(self._clients)
            self._push_to_clients(clients, json.dumps(snap, ensure_ascii=False))
            return {"ok": True, "state": self.state}

        if ev_type == "turn_done":
            dirty, branch, dirty_list = inspect_git(self.root)
            now = time.time()
            payload: str | None = None
            clients: list[queue.Queue[str]] = []
            with self._lock:
                self.dirty_count = dirty
                self.branch = branch
                self.dirty_list = dirty_list
                prev_state = self.state
                self._prune_stale_sessions_unlocked(now)
                removed = self.sessions.pop(raw_conv, None)
                removed_agent = str(removed.get("agent") or "") if removed else ""
                if removed_agent:
                    still_used = {s.get("agent") for s in self.sessions.values() if s.get("agent")}
                    if removed_agent not in still_used:
                        self.active_agents.pop(removed_agent, None)
                remaining = len(self.sessions)
                if remaining > 0:
                    payload, clients = self._broadcast_unlocked(
                        self._build_event(
                            event_type="session_done",
                            state="working",
                            agent=removed_agent,
                            message=f"{removed_agent or 'Sessão'} concluiu etapa",
                            source=source,
                            conversation_id=raw_conv,
                            action_kind="code",
                        ),
                        now=now,
                    )
                elif dirty > 0:
                    payload, clients = self._broadcast_unlocked(
                        self._build_event(
                            event_type="review",
                            state="review",
                            agent="sasuke",
                            message=f"{dirty} arquivo(s) para revisar",
                            source=source,
                            conversation_id=raw_conv,
                        ),
                        now=now,
                    )
                elif prev_state != "idle" or removed is not None:
                    payload, clients = self._broadcast_unlocked(
                        self._build_event(
                            event_type="idle",
                            state="idle",
                            message="Tarefa concluída · pausa para café",
                            source=source,
                            conversation_id=raw_conv,
                        ),
                        now=now,
                    )
                cur_state = self.state
                cur_duration = self.turn_duration_s
            if payload is not None:
                self._push_to_clients(clients, payload)
            if transcript_path:
                items, is_init = self.tailer.register_and_poll(
                    transcript_path, raw_conv, removed_agent or self._conv_agents.get(raw_conv, "kakashi")
                )
                self._emit_chat_items(items, is_initial=is_init)
            return {
                "ok": True,
                "state": cur_state,
                "active_sessions": remaining,
                "dirty_files": dirty,
                "turn_duration_s": cur_duration,
            }

        state = str(data.get("state") or ev_type or "working").lower()
        if state in {"file_change", "file_changed"}:
            state = "working"
        if state not in {"working", "review", "idle"}:
            state = "working"

        file_rel = str(data.get("file") or "").replace("\\", "/").strip()
        if file_rel and self.root:
            try:
                p = Path(file_rel)
                if p.is_absolute():
                    file_rel = os.path.relpath(p, self.root).replace("\\", "/")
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

        now = time.time()
        with self._lock:
            self._prune_stale_sessions_unlocked(now)
            if state == "working":
                agent = self._resolve_session_agent_unlocked(conv_key, desired_agent)
                if conv_key is not None:
                    prev_sess = self.sessions.get(conv_key)
                    if prev_sess:
                        prev_ag = prev_sess.get("agent")
                        if prev_ag and prev_ag != agent:
                            still_used = {
                                s.get("agent")
                                for cid, s in self.sessions.items()
                                if cid != conv_key and s.get("agent")
                            }
                            if prev_ag not in still_used:
                                self.active_agents.pop(prev_ag, None)
                    self.sessions[conv_key] = {
                        "conversation_id": conv_key,
                        "agent": agent,
                        "action_kind": action_kind,
                        "message": message[:80],
                        "file": file_rel,
                        "ts": now,
                    }
                    if raw_conv:
                        self._conv_agents[raw_conv] = agent
            else:
                agent = desired_agent

            payload, clients = self._broadcast_unlocked(
                self._build_event(
                    event_type="file_change" if file_rel else state,
                    state=state,
                    agent=agent,
                    file_rel=file_rel,
                    message=message,
                    source=source,
                    conversation_id=raw_conv,
                    action_kind=action_kind if state == "working" else "",
                ),
                now=now,
            )
            cur_state = self.state
            cur_sessions = len(self.sessions)

        self._push_to_clients(clients, payload)
        if transcript_path:
            items, is_init = self.tailer.register_and_poll(transcript_path, raw_conv, agent)
            self._emit_chat_items(items, is_initial=is_init)
        return {"ok": True, "state": cur_state, "agent": agent, "active_sessions": cur_sessions}

    def client_count(self) -> int:
        with self._lock:
            return len(self._clients)

    def health_payload(self, udp_port: int) -> dict[str, Any]:
        with self._lock:
            self._prune_stale_sessions_unlocked(time.time())
            return {
                "status": "ok",
                "pid": os.getpid(),
                "state": self.state,
                "clients": len(self._clients),
                "root": str(self.root) if self.root else "",
                "project": self.project_name(),
                "branch": self.branch,
                "dirty_files": self.dirty_count,
                "dirty_list": list(self.dirty_list),
                "turn_started_at": self.turn_started_at,
                "turn_duration_s": self.turn_duration_s,
                "active_sessions": self._active_sessions_unlocked(),
                "auto_follow": self.auto_follow,
                "udp_port": udp_port,
                "uptime_s": round(time.time() - self.started_at, 1),
            }


class RepoWatcher(threading.Thread):
    """Monitora arquivos do projeto ativo e transições working <-> review <-> idle."""

    def __init__(self, hub: OfficeHub, poll_interval: float = 1.0) -> None:
        super().__init__(daemon=True)
        self.hub = hub
        self.poll_interval = poll_interval
        self._stop_event = threading.Event()
        self._mtimes: dict[str, float] = {}
        self._tracked_generation = -1
        self._last_git_check = 0.0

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
                root = self.hub.root
                gen = self.hub.root_generation
                state = self.hub.state
                last_activity = self.hub.last_activity
                prev_dirty = self.hub.dirty_count
                prev_branch = self.hub.branch
                prev_dirty_list = list(self.hub.dirty_list)

            if gen != self._tracked_generation:
                self._mtimes = self._scan_files(root)
                self._tracked_generation = gen
                self._last_git_check = 0.0

            if root:
                current = self._scan_files(root)
                changed = [
                    rel
                    for rel, mtime in current.items()
                    if rel not in self._mtimes or mtime > self._mtimes[rel]
                ]
                self._mtimes = current

                if changed and (now - self._last_git_check) >= 1.5:
                    dirty, branch, dirty_list = inspect_git(root)
                    with self.hub._lock:
                        self.hub.dirty_count = dirty
                        self.hub.branch = branch
                        self.hub.dirty_list = dirty_list
                    self._last_git_check = now

                for rel in changed[:6]:
                    agent = pick_agent_for_file(rel)
                    short_name = rel.rsplit("/", 1)[-1]
                    self.hub.broadcast(
                        {
                            "type": "file_change",
                            "state": "working",
                            "file": rel,
                            "agent": agent,
                            "action_kind": "code",
                            "message": f"Editando {short_name}",
                            "source": "watcher",
                        }
                    )

                if now - self._last_git_check >= 4.0:
                    dirty, branch, dirty_list = inspect_git(root)
                    with self.hub._lock:
                        self.hub.dirty_count = dirty
                        self.hub.branch = branch
                        self.hub.dirty_list = dirty_list
                    self._last_git_check = now

                    # Se estava em revisão e o usuário fez commit/limpeza, volta para idle
                    if state == "review" and prev_dirty > 0 and dirty == 0:
                        self.hub.broadcast(
                            {
                                "type": "idle",
                                "state": "idle",
                                "dirty_files": 0,
                                "dirty_list": [],
                                "message": "Repositório limpo · pausa para café",
                                "source": "watcher",
                            }
                        )
                        continue
                    if dirty != prev_dirty or branch != prev_branch or dirty_list != prev_dirty_list:
                        self.hub.broadcast(
                            {
                                "type": "git_sync",
                                "state": state,
                                "agent": self.hub.last_event.get("agent", ""),
                                "dirty_files": dirty,
                                "dirty_list": dirty_list,
                                "message": (
                                    f"{dirty} arquivo(s) pendentes"
                                    if dirty > 0
                                    else "Repositório limpo"
                                ),
                                "source": "watcher",
                            }
                        )

            pruned_to_notify: list[dict[str, Any]] = []
            with self.hub._lock:
                pruned = self.hub._prune_stale_sessions_unlocked(now)
                state = self.hub.state
                last_activity = self.hub.last_activity
                dirty_now = self.hub.dirty_count
                has_sessions = len(self.hub.sessions) > 0
                if pruned and has_sessions:
                    pruned_to_notify = pruned

            for sess in pruned_to_notify:
                ag = str(sess.get("agent") or "")
                cid = str(sess.get("conversation_id") or "")
                self.hub.broadcast(
                    {
                        "type": "session_done",
                        "state": "working",
                        "agent": ag,
                        "conversation_id": cid,
                        "action_kind": "code",
                        "message": f"{ag or 'Sessão'} expirou por inatividade",
                        "source": "watcher",
                    }
                )

            if state == "working" and not has_sessions and last_activity > 0 and (now - last_activity) >= self.hub.idle_seconds:
                if root:
                    dirty_now, branch_now, dirty_list_now = inspect_git(root)
                    with self.hub._lock:
                        self.hub.dirty_count = dirty_now
                        self.hub.branch = branch_now
                        self.hub.dirty_list = dirty_list_now
                if dirty_now > 0:
                    self.hub.broadcast(
                        {
                            "type": "review",
                            "state": "review",
                            "agent": "sasuke",
                            "dirty_files": dirty_now,
                            "message": f"{dirty_now} arquivo(s) para revisar",
                            "source": "watcher",
                        }
                    )
                else:
                    self.hub.broadcast(
                        {
                            "type": "idle",
                            "state": "idle",
                            "dirty_files": 0,
                            "dirty_list": [],
                            "message": "Pausa para o café",
                            "source": "watcher",
                        }
                    )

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
            path = self.path.split("?", 1)[0]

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

            if path == "/chat":
                with hub._lock:
                    msgs = list(hub.chat_history[-40:])
                self._send_json(200, {"chat_messages": msgs})
                return

            if path == "/projects":
                with hub._lock:
                    hub._prune_stale_sessions_unlocked(time.time())
                    recent = list(hub.recent_projects)
                    current_root = str(hub.root) if hub.root else ""
                    auto_follow = hub.auto_follow
                    branch = hub.branch
                    dirty = hub.dirty_count
                    dirty_list = list(hub.dirty_list)
                    turn_started_at = hub.turn_started_at
                    turn_duration_s = hub.turn_duration_s
                    active_sessions = hub._active_sessions_unlocked()
                self._send_json(
                    200,
                    {
                        "current": {
                            "root": current_root,
                            "project": hub.project_name(),
                            "branch": branch,
                            "dirty_files": dirty,
                            "dirty_list": dirty_list,
                        },
                        "dirty_list": dirty_list,
                        "turn_started_at": turn_started_at,
                        "turn_duration_s": turn_duration_s,
                        "active_sessions": active_sessions,
                        "auto_follow": auto_follow,
                        "recent": recent,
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

            if path == "/project":
                data = self._read_json_body()
                if data is None:
                    self._send_json(400, {"error": "invalid json"})
                    return
                if "auto_follow" in data:
                    with hub._lock:
                        hub.auto_follow = bool(data["auto_follow"])
                raw_root = str(data.get("root") or "").strip()
                if raw_root:
                    target = Path(raw_root)
                    if not target.is_dir():
                        self._send_json(400, {"error": f"Diretório inválido: {raw_root}"})
                        return
                    hub.set_root(target, source="ui", announce=True)
                self._send_json(200, hub.health_payload(udp_port))
                return

            if path == "/shutdown":
                self._send_json(200, {"ok": True, "message": "Encerrando Agent Office"})
                srv = server_ref.get("instance")
                if srv:
                    threading.Thread(target=srv.shutdown, daemon=True).start()
                return

            if path == "/chat/clear":
                hub.clear_chat()
                self._send_json(200, {"ok": True})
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

    parser = argparse.ArgumentParser(description="Konoha Agent Office server")
    parser.add_argument("--port", type=int, default=DEFAULT_HTTP_PORT)
    parser.add_argument("--udp-port", type=int, default=DEFAULT_UDP_PORT)
    parser.add_argument("--root", type=Path, default=None, help="Diretório inicial opcional do projeto")
    parser.add_argument("--idle", type=float, default=15.0)
    parser.add_argument("--no-auto-follow", action="store_true", help="Não trocar de projeto automaticamente via hooks")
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
        # Se rodar dentro de um projeto específico (não em ~/.agent-office nem na pasta pai Projetos), auto-vincula
        parent = script_dir.parent if script_dir.name == ".agent-office" else script_dir
        if (parent / ".git").exists():
            initial_root = parent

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
        auto_follow=not args.no_auto_follow,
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

    root_label = str(initial_root) if initial_root else "auto-follow via Antigravity"
    print(
        f"Konoha Agent Office ativo em http://127.0.0.1:{args.port} "
        f"(UDP :{args.udp_port if udp_active else 'off'}, {root_label})",
        flush=True,
    )

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nEncerrando Agent Office...", flush=True)
    finally:
        server.server_close()
        udp_server.stop()
        watcher.stop()


if __name__ == "__main__":
    main()
