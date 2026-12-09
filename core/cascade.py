"""Classification cascade — stages 0-2 are deterministic (0 tokens).

Stage 3 (LLM batches) lives in llm_bridge; stage 4 promotes confident LLM
answers into rules here (add_rule origin='llm_promoted').
"""

from __future__ import annotations

import os

# (match_type, pattern, category, zone_hint, confidence)
BUILTIN_RULES = [
    ("ext", ".jpg", "Медиа/Фото", None, 0.95),
    ("ext", ".jpeg", "Медиа/Фото", None, 0.95),
    ("ext", ".png", "Медиа/Изображения", None, 0.9),
    ("ext", ".heic", "Медиа/Фото", None, 0.95),
    ("ext", ".mp4", "Медиа/Видео", None, 0.95),
    ("ext", ".mkv", "Медиа/Видео", None, 0.95),
    ("ext", ".mp3", "Медиа/Аудио", None, 0.95),
    ("ext", ".flac", "Медиа/Аудио", None, 0.95),
    ("ext", ".pdf", "Документы/PDF", None, 0.9),
    ("ext", ".docx", "Документы/Тексты", None, 0.9),
    ("ext", ".doc", "Документы/Тексты", None, 0.9),
    ("ext", ".xlsx", "Документы/Таблицы", None, 0.9),
    ("ext", ".pptx", "Документы/Презентации", None, 0.9),
    ("ext", ".txt", "Документы/Заметки", None, 0.7),
    ("ext", ".md", "Документы/Заметки", None, 0.8),
    ("ext", ".zip", "Архивы", None, 0.9),
    ("ext", ".rar", "Архивы", None, 0.9),
    ("ext", ".7z", "Архивы", None, 0.9),
    ("ext", ".py", "Код/Python", None, 0.95),
    ("ext", ".js", "Код/JavaScript", None, 0.9),
    ("ext", ".srt", "Медиа/Субтитры", None, 0.95),
    ("ext", ".exe", "Приложения/Исполняемые", "APP_MANAGED", 0.9),
    ("ext", ".dll", "Приложения/Библиотеки", "APP_MANAGED", 0.9),
    ("ext", ".msi", "Приложения/Установщики", None, 0.9),
    ("ext", ".lnk", "Ссылки/Ярлыки", None, 0.95),
    ("ext", ".tmp", "Мусор/Временные", "AUTO_CANDIDATE", 0.9),
    ("name", "thumbs.db", "Мусор/Системный кэш", "AUTO_CANDIDATE", 0.99),
    ("name", ".ds_store", "Мусор/Системный кэш", "AUTO_CANDIDATE", 0.99),
]

JUNK_NAMES = {"thumbs.db", ".ds_store"}
MAGIC = [(b"%PDF", "Документы/PDF"), (b"PK\x03\x04", "Архивы/ZIP-контейнер"),
         (b"MZ", "Приложения/Исполняемые"), (b"\x89PNG", "Медиа/Изображения"),
         (b"\xff\xd8\xff", "Медиа/Фото"), (b"Rar!", "Архивы")]


def peek_magic(path: str, nbytes: int = 4096) -> str | None:
    try:
        with open(path, "rb") as f:
            head = f.read(nbytes)
    except OSError:
        return None
    for magic, cat in MAGIC:
        if head.startswith(magic):
            return cat
    return None


def classify(node: dict, rules=None, peek: bool = False) -> dict:
    """Stages 0-2. Returns {category, role, conf, source, stage}."""
    ext = (node.get("ext") or os.path.splitext(node["path"])[1]).casefold()
    name = os.path.basename(node["path"]).casefold()
    all_rules = BUILTIN_RULES + [
        (r["match_type"], r["pattern"].casefold(), r["category"],
         r.get("zone_hint"), r["confidence"]) for r in rules or []]
    for mt, pat, cat, zh, conf in all_rules:
        if (mt == "ext" and ext == pat) or (mt == "name" and name == pat):
            return {"category": cat, "role": "", "conf": conf,
                    "source": "rule", "stage": 1, "zone_hint": zh}
    if peek and node.get("size", 0) > 0:
        cat = peek_magic(node["path"])
        if cat:
            return {"category": cat, "role": "", "conf": 0.75,
                    "source": "heuristic", "stage": 2}
    return {"category": "Неопознано", "role": "", "conf": 0.0,
            "source": "none", "stage": 3}


def needs_llm(result: dict, threshold: float = 0.6) -> bool:
    return result["conf"] < threshold


def promote_rule(conn, pattern: str, match_type: str, category: str,
                 confidence: float):
    """Stage 4: compile a confident LLM answer into a deterministic rule."""
    from . import mapdb
    if confidence >= 0.9:
        mapdb.add_rule(conn, pattern, match_type, category,
                       confidence=confidence, origin="llm_promoted")
        return True
    return False
