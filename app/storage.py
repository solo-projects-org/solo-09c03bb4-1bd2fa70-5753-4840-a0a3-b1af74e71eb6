# -*- coding: utf-8 -*-
"""SQLite 存储层。

表结构：
- meta    ：单文档工作区的两侧字幕行数与当前对应关系原文
- pairs   ：当前生效的对应关系（整表替换）
- segments：最近一次有效计算出的段、指纹与确认状态、确认时文本快照
"""
from __future__ import annotations

import json
import sqlite3
from typing import List, Optional, Sequence, Tuple

from .alignment import Pair

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    l1_text TEXT NOT NULL DEFAULT '',
    l2_text TEXT NOT NULL DEFAULT '',
    n1 INTEGER NOT NULL DEFAULT 0,
    n2 INTEGER NOT NULL DEFAULT 0,
    pairs_text TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
INSERT OR IGNORE INTO meta (id, l1_text, l2_text) VALUES (1, '', '');

CREATE TABLE IF NOT EXISTS pairs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    l1_no INTEGER NOT NULL,
    l2_no INTEGER NOT NULL,
    UNIQUE (l1_no, l2_no)
);

CREATE TABLE IF NOT EXISTS segments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    seg_no INTEGER NOT NULL,
    l1_lo INTEGER NOT NULL,
    l1_hi INTEGER NOT NULL,
    l2_lo INTEGER NOT NULL,
    l2_hi INTEGER NOT NULL,
    pairs_json TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    l1_text TEXT NOT NULL,
    l2_text TEXT NOT NULL,
    confirmed INTEGER NOT NULL DEFAULT 0,
    confirmed_at TEXT
);

-- 出题记录：每套题固定保存出题时点的快照信息，改稿/再次出题均不影响旧套题
CREATE TABLE IF NOT EXISTS quiz_sets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    n1 INTEGER NOT NULL,
    n2 INTEGER NOT NULL,
    segment_total INTEGER NOT NULL,
    segment_confirmed INTEGER NOT NULL,
    eligible_sources INTEGER NOT NULL,
    question_count INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS quiz_questions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    set_id INTEGER NOT NULL REFERENCES quiz_sets(id),
    seq INTEGER NOT NULL,
    source_seg_no INTEGER NOT NULL,
    source_l1_no INTEGER NOT NULL,
    source_text TEXT NOT NULL,
    positive_l2_no INTEGER NOT NULL,
    positive_text TEXT NOT NULL,
    distractor_seg_no INTEGER NOT NULL,
    distractor_l2_no INTEGER NOT NULL,
    distractor_text TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_quiz_questions_set ON quiz_questions(set_id, seq);
"""


def get_db(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    # 多 worker 下允许读写并发；忙时等待而非立刻报 locked
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def init_db(path: str) -> None:
    conn = get_db(path)
    try:
        conn.executescript(SCHEMA)
        conn.commit()
    finally:
        conn.close()


def get_meta(conn: sqlite3.Connection) -> sqlite3.Row:
    return conn.execute("SELECT * FROM meta WHERE id = 1").fetchone()


def update_subtitles(conn: sqlite3.Connection, l1_lines: Sequence[str],
                     l2_lines: Sequence[str], l1_text: str, l2_text: str) -> None:
    """整表替换两侧字幕，并清空段确认（对应关系保留，由调用方保证仍有效）。"""
    conn.execute(
        "UPDATE meta SET l1_text = ?, l2_text = ?, n1 = ?, n2 = ?, "
        "updated_at = datetime('now') WHERE id = 1",
        (l1_text, l2_text, len(l1_lines), len(l2_lines)),
    )
    conn.execute("DELETE FROM segments")
    conn.commit()


def replace_pairs(conn: sqlite3.Connection, pairs: Sequence[Pair], pairs_text: str) -> None:
    """整表替换对应关系，并使所有段回到待确认状态。"""
    conn.execute("DELETE FROM pairs")
    conn.executemany(
        "INSERT INTO pairs (l1_no, l2_no) VALUES (?, ?)",
        [(a, b) for a, b in pairs],
    )
    conn.execute(
        "UPDATE meta SET pairs_text = ?, updated_at = datetime('now') WHERE id = 1",
        (pairs_text,),
    )
    conn.execute("DELETE FROM segments")
    conn.commit()


def save_segments(conn: sqlite3.Connection, segments: Sequence[dict]) -> None:
    conn.execute("DELETE FROM segments")
    conn.executemany(
        "INSERT INTO segments (seg_no, l1_lo, l1_hi, l2_lo, l2_hi, pairs_json, "
        "fingerprint, l1_text, l2_text, confirmed, confirmed_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, NULL)",
        [
            (
                seg["seg_no"], seg["l1_lo"], seg["l1_hi"], seg["l2_lo"], seg["l2_hi"],
                json.dumps(seg["pairs"], ensure_ascii=False),
                seg["fingerprint"], seg["l1_text"], seg["l2_text"],
            )
            for seg in segments
        ],
    )
    conn.commit()


def list_segments(conn: sqlite3.Connection) -> List[sqlite3.Row]:
    return conn.execute("SELECT * FROM segments ORDER BY seg_no").fetchall()


def find_segment_by_fingerprint(conn: sqlite3.Connection, fingerprint: str) -> Optional[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM segments WHERE fingerprint = ?", (fingerprint,)
    ).fetchone()


def confirm_segment(conn: sqlite3.Connection, segment_id: int) -> None:
    conn.execute(
        "UPDATE segments SET confirmed = 1, confirmed_at = datetime('now') WHERE id = ?",
        (segment_id,),
    )
    conn.commit()


def confirmed_segments(conn: sqlite3.Connection) -> List[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM segments WHERE confirmed = 1 ORDER BY seg_no"
    ).fetchall()


def reset_all(conn: sqlite3.Connection) -> None:
    conn.execute("DELETE FROM quiz_questions")
    conn.execute("DELETE FROM quiz_sets")
    conn.execute("DELETE FROM pairs")
    conn.execute("DELETE FROM segments")
    conn.execute(
        "UPDATE meta SET l1_text = '', l2_text = '', n1 = 0, n2 = 0, "
        "pairs_text = '', updated_at = datetime('now') WHERE id = 1"
    )
    conn.commit()


# ---------------------------------------------------------------- 出题相关


def workspace_snapshot(conn: sqlite3.Connection) -> dict:
    """读取出题时点的整份工作区快照：字幕、对应表、分段确认状态。"""
    meta = get_meta(conn)
    lines1 = split_subtitle_text(meta["l1_text"])
    lines2 = split_subtitle_text(meta["l2_text"])
    pair_rows = conn.execute(
        "SELECT l1_no, l2_no FROM pairs ORDER BY l1_no, l2_no"
    ).fetchall()
    pairs = [(r["l1_no"], r["l2_no"]) for r in pair_rows]
    seg_rows = conn.execute(
        "SELECT seg_no, l1_lo, l1_hi, l2_lo, l2_hi, confirmed "
        "FROM segments ORDER BY seg_no"
    ).fetchall()
    segments = [dict(r) for r in seg_rows]
    return {"lines1": lines1, "lines2": lines2, "pairs": pairs, "segments": segments}


def insert_quiz_set(conn: sqlite3.Connection, snapshot: dict, result) -> int:
    """在调用方已开启的事务内写入一套题，返回新套题 id（本函数不提交事务）。

    快照的字幕/对应表/确认状态由参数带入：写入的每行题目都内嵌源文、正例、
    干扰的完整文本与行号，之后工作区被改稿也不影响本套题的页面与 CSV。
    """
    cur = conn.execute(
        "INSERT INTO quiz_sets (n1, n2, segment_total, segment_confirmed, "
        "eligible_sources, question_count) VALUES (?, ?, ?, ?, ?, ?)",
        (
            len(snapshot["lines1"]),
            len(snapshot["lines2"]),
            result.stats["segment_total"],
            result.stats["segment_confirmed"],
            result.stats["eligible_sources"],
            result.stats["question_count"],
        ),
    )
    set_id = cur.lastrowid
    conn.executemany(
        "INSERT INTO quiz_questions (set_id, seq, source_seg_no, source_l1_no, "
        "source_text, positive_l2_no, positive_text, distractor_seg_no, "
        "distractor_l2_no, distractor_text) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (
                set_id, q.seq, q.source_seg_no, q.source_l1_no, q.source_text,
                q.positive_l2_no, q.positive_text, q.distractor_seg_no,
                q.distractor_l2_no, q.distractor_text,
            )
            for q in result.questions
        ],
    )
    return set_id


def list_quiz_sets(conn: sqlite3.Connection) -> List[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM quiz_sets ORDER BY id DESC"
    ).fetchall()


def get_quiz_set(conn: sqlite3.Connection, set_id: int) -> Optional[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM quiz_sets WHERE id = ?", (set_id,)
    ).fetchone()


def list_quiz_questions(conn: sqlite3.Connection, set_id: int) -> List[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM quiz_questions WHERE set_id = ? ORDER BY seq", (set_id,)
    ).fetchall()


def split_subtitle_text(text: str) -> List[str]:
    """按行拆分字幕，去除整行首尾空白，丢弃完全空白的行。"""
    return [line.strip() for line in text.splitlines() if line.strip()]
