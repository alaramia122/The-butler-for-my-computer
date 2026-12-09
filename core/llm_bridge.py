"""Stage 3-4: batched LLM classification via ctx.llm (no agent loop).

complete_fn is injected: production = ctx.llm.complete adapter, tests = fake.
TODO(integration): confirm ctx.llm.complete signature (prompt/messages kwargs).
"""

from __future__ import annotations

import json
import os
import re

BATCH_SIZE = 40
SNIPPET = 120


def build_classify_prompt(items: list[dict], categories: list[str], lang="ru") -> str:
    cats = ", ".join(categories[:60])
    lines = []
    for it in items:
        snip = (it.get("snippet") or "")[:SNIPPET].replace("\n", " ")
        lines.append(f"{it['id']}|{it['path']}|{it.get('ext', '')}|"
                     f"{it.get('size', 0)}|{snip}")
    return (
        "Ты классификатор файлов. Категории: " + cats + ".\n"
        "Для каждой строки верни JSON-массив объектов: "
        '{"id":int,"cat":str,"role":str(<=8 слов),"zone_hint":str,"conf":0..1,"new_cat":str?}.\n'
        "Только JSON, без пояснений.\n" + "\n".join(lines))


def parse_classify_response(text: str) -> list[dict]:
    m = re.search(r"\[.*\]", text, re.S)
    if not m:
        return []
    try:
        data = json.loads(m.group(0))
        return [d for d in data if isinstance(d, dict) and "id" in d]
    except json.JSONDecodeError:
        return []


def classify_pending(conn, complete_fn, budget=1500, categories=None,
                     batch_size=BATCH_SIZE) -> dict:
    """Process the 'unknown' queue in batches; promote confident answers."""
    from . import mapdb, cascade

    categories = categories or [
        "Документы", "Медиа/Фото", "Медиа/Видео", "Медиа/Аудио", "Архивы",
        "Код", "Приложения", "Мусор", "Данные приложений", "Разное"]
    rows = conn.execute(
        """SELECT n.id,n.path,n.ext,n.size FROM nodes n
           JOIN semantics s ON s.node_id=n.id
           WHERE s.confidence < 0.6 AND n.kind='file' LIMIT ?""", (budget,)).fetchall()
    stats = {"queued": len(rows), "classified": 0, "promoted": 0, "calls": 0}
    for i in range(0, len(rows), batch_size):
        batch = rows[i:i + batch_size]
        items = [{"id": r["id"], "path": r["path"], "ext": r["ext"],
                  "size": r["size"], "snippet": _snippet(r["path"])} for r in batch]
        prompt = build_classify_prompt(items, categories)
        resp = complete_fn(prompt=prompt)
        text = resp if isinstance(resp, str) else (
            resp.get("text") or resp.get("content") or json.dumps(resp))
        answers = parse_classify_response(text)
        stats["calls"] += 1
        by_id = {r["id"]: r for r in batch}
        for a in answers:
            r = by_id.get(a["id"])
            if r is None:
                continue
            conf = float(a.get("conf", 0))
            mapdb.set_semantics(conn, r["id"], a.get("cat", "Разное"),
                                a.get("role", ""), conf, "llm")
            stats["classified"] += 1
            ext = os.path.splitext(r["path"])[1].casefold()
            if ext and cascade.promote_rule(conn, ext, "ext", a.get("cat", "Разное"), conf):
                stats["promoted"] += 1
        conn.commit()
    return stats


def _snippet(path: str) -> str:
    try:
        with open(path, "rb") as f:
            head = f.read(512)
        return head.decode("utf-8", errors="ignore")
    except OSError:
        return ""
