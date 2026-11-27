"""Manajemen riwayat percakapan per-browser yang aman & terhubung ke thread_id LangGraph."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

import gradio as gr

from src.graph.observability import anonymize_payload

MAX_SAVED_SESSIONS = 30
MAX_TITLE_CHARS = 44
MAX_MESSAGES_PER_SESSION = 80


def _extract_text_content(content: Any) -> str:
    """Normalisasi konten pesan Gradio 6 (str atau list blok teks) menjadi string bersih."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                txt = item.get("text")
                if txt is not None:
                    parts.append(str(txt))
        return "\n".join(parts)
    if isinstance(content, dict) and "text" in content:
        return str(content["text"])
    return str(content)


def _redact_text(text: str) -> str:
    """Samarkan NIK/NPWP/email/telepon/API key sebelum disimpan ke BrowserState."""
    if not text:
        return ""
    redacted = anonymize_payload({"t": text})
    if isinstance(redacted, dict):
        return str(redacted.get("t", text))
    return text


def make_session_title(first_user_message: str) -> str:
    """Buat judul sesi ringkas dan bersih dari pesan pengguna pertama."""
    cleaned = re.sub(r"\s+", " ", _redact_text(first_user_message or "")).strip()
    if not cleaned:
        return "Percakapan PPh 21"
    if len(cleaned) <= MAX_TITLE_CHARS:
        return cleaned
    return cleaned[: MAX_TITLE_CHARS - 1].rstrip() + "…"


def serialize_chat_messages(messages: list[Any]) -> list[dict[str, Any]]:
    """Konversi daftar ChatMessage/dict Gradio 6 ke format JSON aman untuk BrowserState."""
    serialized: list[dict[str, Any]] = []
    for raw in messages[-MAX_MESSAGES_PER_SESSION:]:
        if isinstance(raw, gr.ChatMessage):
            role = str(raw.role)
            content = _redact_text(_extract_text_content(raw.content))
            meta = dict(raw.metadata) if raw.metadata else None
        elif isinstance(raw, dict):
            role = str(raw.get("role", "assistant"))
            content = _redact_text(_extract_text_content(raw.get("content", "")))
            raw_meta = raw.get("metadata")
            meta = dict(raw_meta) if isinstance(raw_meta, dict) and raw_meta else None
        else:
            continue

        if role not in ("user", "assistant", "system"):
            continue
        item: dict[str, Any] = {"role": role, "content": content}
        if meta:
            clean_meta: dict[str, Any] = {}
            for k in ("title", "status", "duration", "id", "parent_id"):
                if k in meta and meta[k] is not None:
                    v = meta[k]
                    clean_meta[k] = _redact_text(v) if isinstance(v, str) else v
            if clean_meta:
                item["metadata"] = clean_meta
        serialized.append(item)
    return serialized


def deserialize_chat_messages(messages: list[dict[str, Any]]) -> list[gr.ChatMessage]:
    """Pulihkan transkrip tersimpan menjadi daftar gr.ChatMessage untuk gr.Chatbot."""
    restored: list[gr.ChatMessage] = []
    for item in messages or []:
        if not isinstance(item, dict):
            continue
        role = item.get("role")
        if role not in ("user", "assistant", "system"):
            continue
        content = str(item.get("content") or "")
        meta = item.get("metadata")
        if isinstance(meta, dict) and meta:
            restored.append(gr.ChatMessage(role=role, content=content, metadata=meta))
        else:
            restored.append(gr.ChatMessage(role=role, content=content))
    return restored


def normalize_sessions(raw: Any) -> list[dict[str, Any]]:
    """Validasi defensif payload dari gr.BrowserState agar tahan terhadap data korup."""
    if not isinstance(raw, list):
        return []
    valid: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        tid = str(item.get("thread_id") or "").strip()
        if not tid or tid in seen_ids:
            continue
        seen_ids.add(tid)
        msgs = item.get("messages")
        safe_msgs = serialize_chat_messages(msgs) if isinstance(msgs, list) else []
        turns = int(item.get("turn_count") or sum(1 for m in safe_msgs if m["role"] == "user"))
        valid.append(
            {
                "thread_id": tid,
                "title": str(item.get("title") or "Percakapan PPh 21"),
                "updated_at": str(item.get("updated_at") or ""),
                "turn_count": turns,
                "messages": safe_msgs,
            }
        )
    return valid[:MAX_SAVED_SESSIONS]


def upsert_session(
    sessions: Any,
    *,
    thread_id: str,
    messages: list[Any],
    first_user_message: str | None = None,
    now_label: str | None = None,
) -> list[dict[str, Any]]:
    """Simpan atau perbarui satu sesi percakapan lalu pindahkan ke urutan teratas."""
    tid = (thread_id or "").strip()
    if not tid:
        return normalize_sessions(sessions)

    current = normalize_sessions(sessions)
    existing = next((s for s in current if s["thread_id"] == tid), None)
    others = [s for s in current if s["thread_id"] != tid]

    serialized = serialize_chat_messages(messages)
    turn_count = sum(1 for m in serialized if m["role"] == "user")
    if existing and existing.get("title"):
        title = str(existing["title"])
    else:
        seed_msg = first_user_message
        if not seed_msg:
            first_u = next((m["content"] for m in serialized if m["role"] == "user"), "")
            seed_msg = first_u
        title = make_session_title(seed_msg or "")

    stamp = now_label or datetime.now().strftime("%d %b · %H:%M")
    updated_entry = {
        "thread_id": tid,
        "title": title,
        "updated_at": stamp,
        "turn_count": turn_count,
        "messages": serialized,
    }
    return [updated_entry, *others][:MAX_SAVED_SESSIONS]


def filter_sessions(sessions: Any, query: str = "") -> list[dict[str, Any]]:
    """Saring daftar riwayat berdasarkan judul atau isi percakapan."""
    normalized = normalize_sessions(sessions)
    kw = (query or "").strip().lower()
    if not kw:
        return normalized
    matched: list[dict[str, Any]] = []
    for sess in normalized:
        if kw in sess["title"].lower():
            matched.append(sess)
            continue
        if any(kw in str(m.get("content", "")).lower() for m in sess.get("messages", [])):
            matched.append(sess)
    return matched


def build_history_radio_choices(sessions: Any, query: str = "") -> list[tuple[str, str]]:
    """Susun daftar pilihan (label_ringkas, thread_id) untuk komponen gr.Radio sidebar."""
    filtered = filter_sessions(sessions, query)
    choices: list[tuple[str, str]] = []
    for sess in filtered:
        stamp = f" · {sess['updated_at']}" if sess.get("updated_at") else ""
        turns = int(sess.get("turn_count") or 0)
        label = f"💬 {sess['title']} ({turns}×{stamp})"
        choices.append((label, sess["thread_id"]))
    return choices


def get_session_by_id(sessions: Any, thread_id: str | None) -> dict[str, Any] | None:
    """Ambil entri sesi berdasarkan thread_id."""
    tid = (thread_id or "").strip()
    if not tid:
        return None
    for sess in normalize_sessions(sessions):
        if sess["thread_id"] == tid:
            return sess
    return None


def delete_session(sessions: Any, thread_id: str | None) -> list[dict[str, Any]]:
    """Hapus satu sesi tertentu dari daftar riwayat."""
    tid = (thread_id or "").strip()
    if not tid:
        return normalize_sessions(sessions)
    return [s for s in normalize_sessions(sessions) if s["thread_id"] != tid]


def clear_all_sessions() -> list[dict[str, Any]]:
    """Kosongkan seluruh riwayat percakapan browser."""
    return []
