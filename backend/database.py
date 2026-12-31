"""
SQLite database layer for Sahitya Sangrah (साहित्य-संग्रह).
Stores imports, classified literary posts (गद्य, पद्य, फ़िल्टर), media references,
and supports fast multi-facet filtering, deduplication, and 10-year analytics.
"""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

DB_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
DB_PATH = os.path.join(DB_DIR, "sahitya_sangrah.db")
UPLOAD_DIR = os.path.join(DB_DIR, "uploads")


def ensure_dirs() -> None:
    os.makedirs(DB_DIR, exist_ok=True)
    os.makedirs(UPLOAD_DIR, exist_ok=True)


def get_conn() -> sqlite3.Connection:
    ensure_dirs()
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


def init_db() -> None:
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS imports (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source_name TEXT NOT NULL,
                source_type TEXT NOT NULL,
                total_records INTEGER DEFAULT 0,
                padya_count INTEGER DEFAULT 0,
                gadya_count INTEGER DEFAULT 0,
                filtered_count INTEGER DEFAULT 0,
                duplicate_count INTEGER DEFAULT 0,
                notes TEXT DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS posts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                import_id INTEGER REFERENCES imports(id) ON DELETE SET NULL,
                title TEXT NOT NULL,
                content TEXT NOT NULL,
                genre TEXT NOT NULL,              -- 'पद्य' | 'गद्य' | 'फ़िल्टर'
                category TEXT NOT NULL,           -- 'कविता', 'ग़ज़ल / शेर', 'कहानी / लघुकथा', etc.
                tags_json TEXT DEFAULT '[]',
                confidence REAL DEFAULT 0.75,
                reason TEXT DEFAULT '',
                word_count INTEGER DEFAULT 0,
                line_count INTEGER DEFAULT 0,
                is_filtered INTEGER DEFAULT 0,
                is_starred INTEGER DEFAULT 0,
                source_type TEXT DEFAULT 'paste', -- 'facebook' | 'pdf' | 'doc' | 'image' | 'text' | 'paste'
                source_name TEXT DEFAULT '',
                media_path TEXT,
                published_at TEXT,                -- ISO date YYYY-MM-DD or YYYY-MM-DDTHH:MM:SS
                year INTEGER,
                content_hash TEXT UNIQUE,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_posts_genre ON posts(genre);
            CREATE INDEX IF NOT EXISTS idx_posts_category ON posts(category);
            CREATE INDEX IF NOT EXISTS idx_posts_year ON posts(year);
            CREATE INDEX IF NOT EXISTS idx_posts_filtered ON posts(is_filtered);
            CREATE INDEX IF NOT EXISTS idx_posts_source ON posts(source_type);

            CREATE TABLE IF NOT EXISTS community_posts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                author_name TEXT NOT NULL,
                author_contact TEXT DEFAULT '',
                author_avatar TEXT DEFAULT '',
                title TEXT NOT NULL,
                content TEXT NOT NULL,
                genre TEXT NOT NULL,
                category TEXT NOT NULL,
                tags_json TEXT DEFAULT '[]',
                published_at TEXT,
                is_approved INTEGER DEFAULT 0,
                likes INTEGER DEFAULT 0,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS app_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS announcements (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                body TEXT NOT NULL,
                tag TEXT DEFAULT 'सूचना',
                link TEXT DEFAULT '',
                is_pinned INTEGER DEFAULT 0,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS contests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                theme TEXT DEFAULT '',
                rules TEXT DEFAULT '',
                genre TEXT DEFAULT 'दोनों',
                deadline TEXT DEFAULT '',
                prize TEXT DEFAULT '',
                status TEXT DEFAULT 'open',
                winner_note TEXT DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS contest_entries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                contest_id INTEGER NOT NULL REFERENCES contests(id) ON DELETE CASCADE,
                author_name TEXT NOT NULL,
                title TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS post_reactions (
                post_key TEXT PRIMARY KEY,
                likes INTEGER DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS post_comments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                post_key TEXT NOT NULL,
                author_name TEXT NOT NULL,
                is_admin INTEGER DEFAULT 0,
                body TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_comments_key ON post_comments(post_key);
            """
        )
        # Safe migrations for pre-existing databases
        cols = {r[1] for r in conn.execute("PRAGMA table_info(community_posts)").fetchall()}
        if "author_avatar" not in cols:
            conn.execute("ALTER TABLE community_posts ADD COLUMN author_avatar TEXT DEFAULT ''")
        if "is_approved" not in cols:
            conn.execute("ALTER TABLE community_posts ADD COLUMN is_approved INTEGER DEFAULT 0")
        if "likes" not in cols:
            conn.execute("ALTER TABLE community_posts ADD COLUMN likes INTEGER DEFAULT 0")


def _extract_year(published_at: Optional[str]) -> Optional[int]:
    if not published_at:
        return None
    if len(published_at) >= 4 and published_at[:4].isdigit():
        yr = int(published_at[:4])
        if 1950 <= yr <= 2035:
            return yr
    return None


def _row_to_post(row: sqlite3.Row) -> Dict[str, Any]:
    d = dict(row)
    try:
        d["tags"] = json.loads(d.get("tags_json") or "[]")
    except json.JSONDecodeError:
        d["tags"] = []
    d.pop("tags_json", None)
    d["is_filtered"] = bool(d.get("is_filtered"))
    d["is_starred"] = bool(d.get("is_starred"))
    return d


def create_import_record(
    source_name: str,
    source_type: str,
    notes: str = "",
) -> int:
    now = datetime.utcnow().isoformat(timespec="seconds")
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO imports (source_name, source_type, notes, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (source_name, source_type, notes, now),
        )
        return int(cur.lastrowid)


def finalize_import_record(
    import_id: int,
    total_records: int,
    padya_count: int,
    gadya_count: int,
    filtered_count: int,
    duplicate_count: int,
    notes: str = "",
) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE imports
            SET total_records = ?, padya_count = ?, gadya_count = ?,
                filtered_count = ?, duplicate_count = ?, notes = ?
            WHERE id = ?
            """,
            (total_records, padya_count, gadya_count, filtered_count, duplicate_count, notes, import_id),
        )


def insert_post(
    *,
    import_id: Optional[int],
    title: str,
    content: str,
    genre: str,
    category: str,
    tags: List[str],
    confidence: float,
    reason: str,
    word_count: int,
    line_count: int,
    is_filtered: bool,
    source_type: str,
    source_name: str,
    content_hash: str,
    media_path: Optional[str] = None,
    published_at: Optional[str] = None,
) -> Tuple[Optional[int], bool]:
    """Insert a post; returns (post_id, was_inserted). False means duplicate hash."""
    now = datetime.utcnow().isoformat(timespec="seconds")
    year = _extract_year(published_at) or datetime.utcnow().year
    pub = published_at or now[:10]

    with get_conn() as conn:
        try:
            cur = conn.execute(
                """
                INSERT INTO posts (
                    import_id, title, content, genre, category, tags_json,
                    confidence, reason, word_count, line_count, is_filtered,
                    is_starred, source_type, source_name, media_path,
                    published_at, year, content_hash, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    import_id,
                    title,
                    content,
                    genre,
                    category,
                    json.dumps(tags, ensure_ascii=False),
                    confidence,
                    reason,
                    word_count,
                    line_count,
                    1 if is_filtered else 0,
                    source_type,
                    source_name,
                    media_path,
                    pub,
                    year,
                    content_hash,
                    now,
                    now,
                ),
            )
            return int(cur.lastrowid), True
        except sqlite3.IntegrityError:
            return None, False


def list_posts(
    *,
    genre: Optional[str] = None,
    category: Optional[str] = None,
    source_type: Optional[str] = None,
    year: Optional[int] = None,
    tag: Optional[str] = None,
    starred: Optional[bool] = None,
    include_filtered: bool = False,
    only_filtered: bool = False,
    search: Optional[str] = None,
    sort: str = "newest",
    limit: int = 500,
    offset: int = 0,
) -> Dict[str, Any]:
    clauses: List[str] = []
    params: List[Any] = []

    if only_filtered:
        clauses.append("is_filtered = 1")
    elif not include_filtered:
        clauses.append("is_filtered = 0")

    if genre:
        clauses.append("genre = ?")
        params.append(genre)
    if category:
        clauses.append("category = ?")
        params.append(category)
    if source_type:
        clauses.append("source_type = ?")
        params.append(source_type)
    if year:
        clauses.append("year = ?")
        params.append(year)
    if starred:
        clauses.append("is_starred = 1")
    if tag:
        clauses.append("tags_json LIKE ?")
        params.append(f'%"{tag}"%')
    if search:
        s = f"%{search.strip()}%"
        clauses.append("(title LIKE ? OR content LIKE ? OR category LIKE ? OR tags_json LIKE ? OR source_name LIKE ?)")
        params.extend([s, s, s, s, s])

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""

    order_map = {
        "newest": "COALESCE(published_at, created_at) DESC, id DESC",
        "oldest": "COALESCE(published_at, created_at) ASC, id ASC",
        "title": "title ASC",
        "words_desc": "word_count DESC",
        "words_asc": "word_count ASC",
        "confidence": "confidence DESC",
    }
    order_sql = order_map.get(sort, order_map["newest"])

    with get_conn() as conn:
        total = conn.execute(f"SELECT COUNT(*) FROM posts {where_sql}", params).fetchone()[0]
        rows = conn.execute(
            f"SELECT * FROM posts {where_sql} ORDER BY {order_sql} LIMIT ? OFFSET ?",
            [*params, limit, offset],
        ).fetchall()

    return {
        "total": total,
        "posts": [_row_to_post(r) for r in rows],
    }


def get_post(post_id: int) -> Optional[Dict[str, Any]]:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM posts WHERE id = ?", (post_id,)).fetchone()
        return _row_to_post(row) if row else None


def update_post(post_id: int, fields: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    allowed = {
        "title",
        "content",
        "genre",
        "category",
        "is_filtered",
        "is_starred",
        "published_at",
    }
    updates: List[str] = []
    params: List[Any] = []

    for k, v in fields.items():
        if k in allowed:
            updates.append(f"{k} = ?")
            if k in ("is_filtered", "is_starred"):
                params.append(1 if v else 0)
            else:
                params.append(v)

    if "tags" in fields and isinstance(fields["tags"], list):
        updates.append("tags_json = ?")
        params.append(json.dumps(fields["tags"], ensure_ascii=False))

    if "content" in fields:
        text = fields["content"] or ""
        wc = len([w for w in text.split() if w.strip()])
        lc = len([ln for ln in text.split("\n") if ln.strip()])
        updates.extend(["word_count = ?", "line_count = ?"])
        params.extend([wc, lc])

    if "published_at" in fields:
        yr = _extract_year(fields["published_at"])
        if yr:
            updates.append("year = ?")
            params.append(yr)

    if not updates:
        return get_post(post_id)

    updates.append("updated_at = ?")
    params.append(datetime.utcnow().isoformat(timespec="seconds"))
    params.append(post_id)

    with get_conn() as conn:
        conn.execute(f"UPDATE posts SET {', '.join(updates)} WHERE id = ?", params)
    return get_post(post_id)


def delete_post(post_id: int) -> bool:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM posts WHERE id = ?", (post_id,))
        return cur.rowcount > 0


def clear_all_data() -> None:
    with get_conn() as conn:
        conn.execute("DELETE FROM posts")
        conn.execute("DELETE FROM imports")


def _row_to_community(row: sqlite3.Row) -> Dict[str, Any]:
    d = dict(row)
    try:
        d["tags"] = json.loads(d.pop("tags_json", "[]") or "[]")
    except json.JSONDecodeError:
        d["tags"] = []
    d["is_approved"] = bool(d.get("is_approved", 0))
    d["likes"] = int(d.get("likes", 0) or 0)
    return d


def insert_community_post(
    *,
    author_name: str,
    author_contact: str,
    author_avatar: str = "",
    title: str,
    content: str,
    genre: str,
    category: str,
    tags: List[str],
    published_at: Optional[str] = None,
    is_approved: bool = False,
) -> Dict[str, Any]:
    now = datetime.utcnow().isoformat(timespec="seconds")
    pub = published_at or now[:10]
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO community_posts (
                author_name, author_contact, author_avatar, title, content,
                genre, category, tags_json, published_at, is_approved, likes, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
            """,
            (
                author_name.strip() or "रचनाकार",
                author_contact.strip(),
                (author_avatar or "")[:120000],
                title.strip() or "अनाम रचना",
                content.strip(),
                genre,
                category,
                json.dumps(tags, ensure_ascii=False),
                pub,
                1 if is_approved else 0,
                now,
            ),
        )
        row = conn.execute("SELECT * FROM community_posts WHERE id = ?", (int(cur.lastrowid),)).fetchone()
    return _row_to_community(row)


def list_community_posts(only_approved: bool = False) -> List[Dict[str, Any]]:
    with get_conn() as conn:
        if only_approved:
            rows = conn.execute(
                "SELECT * FROM community_posts WHERE is_approved = 1 ORDER BY id DESC LIMIT 500"
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM community_posts ORDER BY id DESC LIMIT 500").fetchall()
    return [_row_to_community(r) for r in rows]


def approve_community_post(post_id: int, approved: bool = True) -> Optional[Dict[str, Any]]:
    with get_conn() as conn:
        cur = conn.execute(
            "UPDATE community_posts SET is_approved = ? WHERE id = ?",
            (1 if approved else 0, post_id),
        )
        if cur.rowcount == 0:
            return None
        row = conn.execute("SELECT * FROM community_posts WHERE id = ?", (post_id,)).fetchone()
    return _row_to_community(row)


def like_community_post(post_id: int) -> Optional[Dict[str, Any]]:
    with get_conn() as conn:
        cur = conn.execute(
            "UPDATE community_posts SET likes = COALESCE(likes, 0) + 1 WHERE id = ?",
            (post_id,),
        )
        if cur.rowcount == 0:
            return None
        row = conn.execute("SELECT * FROM community_posts WHERE id = ?", (post_id,)).fetchone()
    return _row_to_community(row)


def delete_community_post(post_id: int) -> bool:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM community_posts WHERE id = ?", (post_id,))
        return cur.rowcount > 0


DEFAULT_APP_VERSION: Dict[str, Any] = {
    "version_code": 18,
    "version_name": "8.0.0",
    "min_native_code": 18,
    "requires_apk": False,
    "ota_html_url": "https://amitn1sudhanshu-byte.github.io/sahitya/index.html",
    "release_notes": "अब बिना नया APK डाउनलोड किए 1 टैप में तुरंत लाइव अपडेट (Instant OTA), साहित्यिक ऐप आइकन/टैब आइकन, और YouTube/IG आदि लिंक व @हैंडल का स्थायी सेव व सुरक्षित ओपनिंग!",
    "apk_url": "https://amitn1sudhanshu-byte.github.io/sahitya/SahityaSangrah.apk",
    "web_url": "https://amitn1sudhanshu-byte.github.io/sahitya/",
    "force_update": False,
    "open_publishing": True,
    "updated_at": "",
}


def get_engagement_summary() -> Dict[str, Any]:
    with get_conn() as conn:
        l_rows = conn.execute("SELECT post_key, likes FROM post_reactions").fetchall()
        c_rows = conn.execute("SELECT post_key, COUNT(*) as cnt FROM post_comments GROUP BY post_key").fetchall()
    return {
        "likes": {r["post_key"]: int(r["likes"] or 0) for r in l_rows},
        "comment_counts": {r["post_key"]: int(r["cnt"] or 0) for r in c_rows},
    }


def get_post_engagement(post_key: str) -> Dict[str, Any]:
    with get_conn() as conn:
        lr = conn.execute("SELECT likes FROM post_reactions WHERE post_key = ?", (post_key,)).fetchone()
        cs = conn.execute(
            "SELECT * FROM post_comments WHERE post_key = ? ORDER BY id DESC LIMIT 200", (post_key,)
        ).fetchall()
    comments = []
    for r in cs:
        d = dict(r)
        d["is_admin"] = bool(d.get("is_admin"))
        comments.append(d)
    return {"post_key": post_key, "likes": int(lr["likes"]) if lr else 0, "comments": comments}


def toggle_post_like_db(post_key: str, delta: int = 1) -> int:
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO post_reactions (post_key, likes) VALUES (?, 0) ON CONFLICT(post_key) DO NOTHING",
            (post_key,),
        )
        if delta >= 0:
            conn.execute("UPDATE post_reactions SET likes = COALESCE(likes, 0) + 1 WHERE post_key = ?", (post_key,))
        else:
            conn.execute("UPDATE post_reactions SET likes = MAX(0, COALESCE(likes, 0) - 1) WHERE post_key = ?", (post_key,))
        row = conn.execute("SELECT likes FROM post_reactions WHERE post_key = ?", (post_key,)).fetchone()
    return int(row["likes"]) if row else 0


def add_post_comment_db(*, post_key: str, author_name: str, body: str, is_admin: bool = False) -> Dict[str, Any]:
    now = datetime.utcnow().isoformat(timespec="seconds")
    with get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO post_comments (post_key, author_name, is_admin, body, created_at) VALUES (?, ?, ?, ?, ?)",
            (post_key, author_name.strip() or "पाठक", 1 if is_admin else 0, body.strip(), now),
        )
        row = conn.execute("SELECT * FROM post_comments WHERE id = ?", (int(cur.lastrowid),)).fetchone()
    d = dict(row)
    d["is_admin"] = bool(d.get("is_admin"))
    return d


def delete_post_comment_db(comment_id: int) -> bool:
    with get_conn() as conn:
        return conn.execute("DELETE FROM post_comments WHERE id = ?", (comment_id,)).rowcount > 0


DEFAULT_ADMIN_PROFILE: Dict[str, Any] = {
    "name": "सुधांशु श्रीवास्तव",
    "tagline": "शिक्षक · कवि · गद्यकार · संपादक",
    "bio": "हिंदी गद्य एवं पद्य की विविध विधाओं—कविता, ग़ज़ल, मुक्तक, कहानी, लेख और जीवन-दर्शन—के माध्यम से समाज, संवेदना और समय के स्वर को शब्दबद्ध करने का विनम्र प्रयास।",
    "links": [],
    "updated_at": "",
}


def get_admin_profile() -> Dict[str, Any]:
    out = dict(DEFAULT_ADMIN_PROFILE)
    with get_conn() as conn:
        row = conn.execute("SELECT value, updated_at FROM app_meta WHERE key = 'admin_profile'").fetchone()
    if row:
        try:
            saved = json.loads(row["value"])
            if isinstance(saved, dict):
                out.update(saved)
        except json.JSONDecodeError:
            pass
        out["updated_at"] = row["updated_at"]
    return out


def set_admin_profile(payload: Dict[str, Any]) -> Dict[str, Any]:
    cur = get_admin_profile()
    for k in ("name", "tagline", "bio", "links"):
        if k in payload and payload[k] is not None:
            cur[k] = payload[k]
    now = datetime.utcnow().isoformat(timespec="seconds")
    cur["updated_at"] = now
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO app_meta (key, value, updated_at)
            VALUES ('admin_profile', ?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
            """,
            (json.dumps(cur, ensure_ascii=False), now),
        )
    return cur


def list_announcements() -> List[Dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM announcements ORDER BY is_pinned DESC, id DESC LIMIT 100").fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["is_pinned"] = bool(d.get("is_pinned"))
        out.append(d)
    return out


def add_announcement(*, title: str, body: str, tag: str = "सूचना", link: str = "", is_pinned: bool = False) -> Dict[str, Any]:
    now = datetime.utcnow().isoformat(timespec="seconds")
    with get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO announcements (title, body, tag, link, is_pinned, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (title.strip(), body.strip(), tag.strip() or "सूचना", link.strip(), 1 if is_pinned else 0, now),
        )
        row = conn.execute("SELECT * FROM announcements WHERE id = ?", (int(cur.lastrowid),)).fetchone()
    d = dict(row)
    d["is_pinned"] = bool(d.get("is_pinned"))
    return d


def delete_announcement(ann_id: int) -> bool:
    with get_conn() as conn:
        return conn.execute("DELETE FROM announcements WHERE id = ?", (ann_id,)).rowcount > 0


def list_contests() -> List[Dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT c.*, (SELECT COUNT(*) FROM contest_entries e WHERE e.contest_id = c.id) as entry_count
            FROM contests c
            ORDER BY CASE WHEN c.status = 'open' THEN 0 ELSE 1 END, c.id DESC
            LIMIT 100
            """
        ).fetchall()
    return [dict(r) for r in rows]


def add_contest(*, title: str, theme: str = "", rules: str = "", genre: str = "दोनों", deadline: str = "", prize: str = "") -> Dict[str, Any]:
    now = datetime.utcnow().isoformat(timespec="seconds")
    with get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO contests (title, theme, rules, genre, deadline, prize, status, winner_note, created_at) VALUES (?, ?, ?, ?, ?, ?, 'open', '', ?)",
            (title.strip(), theme.strip(), rules.strip(), genre.strip() or "दोनों", deadline.strip(), prize.strip(), now),
        )
        row = conn.execute("SELECT *, 0 as entry_count FROM contests WHERE id = ?", (int(cur.lastrowid),)).fetchone()
    return dict(row)


def update_contest(contest_id: int, fields: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    allowed = ("title", "theme", "rules", "genre", "deadline", "prize", "status", "winner_note")
    sets, params = [], []
    for k in allowed:
        if k in fields and fields[k] is not None:
            sets.append(f"{k} = ?")
            params.append(fields[k])
    if not sets:
        return None
    params.append(contest_id)
    with get_conn() as conn:
        conn.execute(f"UPDATE contests SET {', '.join(sets)} WHERE id = ?", params)
        row = conn.execute(
            "SELECT c.*, (SELECT COUNT(*) FROM contest_entries e WHERE e.contest_id = c.id) as entry_count FROM contests c WHERE c.id = ?",
            (contest_id,),
        ).fetchone()
    return dict(row) if row else None


def delete_contest(contest_id: int) -> bool:
    with get_conn() as conn:
        return conn.execute("DELETE FROM contests WHERE id = ?", (contest_id,)).rowcount > 0


def add_contest_entry(*, contest_id: int, author_name: str, title: str, content: str) -> Dict[str, Any]:
    now = datetime.utcnow().isoformat(timespec="seconds")
    with get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO contest_entries (contest_id, author_name, title, content, created_at) VALUES (?, ?, ?, ?, ?)",
            (contest_id, author_name.strip() or "रचनाकार", title.strip() or "अनाम रचना", content.strip(), now),
        )
        row = conn.execute("SELECT * FROM contest_entries WHERE id = ?", (int(cur.lastrowid),)).fetchone()
    return dict(row)


def list_contest_entries(contest_id: int) -> List[Dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM contest_entries WHERE contest_id = ? ORDER BY id DESC", (contest_id,)).fetchall()
    return [dict(r) for r in rows]


def get_app_version_meta() -> Dict[str, Any]:
    out = dict(DEFAULT_APP_VERSION)
    with get_conn() as conn:
        row = conn.execute("SELECT value, updated_at FROM app_meta WHERE key = 'app_version'").fetchone()
    if row:
        try:
            saved = json.loads(row["value"])
            if isinstance(saved, dict):
                out.update(saved)
        except json.JSONDecodeError:
            pass
        out["updated_at"] = row["updated_at"]
    return out


def set_app_version_meta(payload: Dict[str, Any]) -> Dict[str, Any]:
    current = get_app_version_meta()
    for k in ("version_code", "version_name", "release_notes", "apk_url", "web_url", "force_update", "open_publishing"):
        if k in payload and payload[k] is not None:
            current[k] = payload[k]
    now = datetime.utcnow().isoformat(timespec="seconds")
    current["updated_at"] = now
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO app_meta (key, value, updated_at)
            VALUES ('app_version', ?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
            """,
            (json.dumps(current, ensure_ascii=False), now),
        )
    return current



def get_stats() -> Dict[str, Any]:
    with get_conn() as conn:
        total_active = conn.execute("SELECT COUNT(*) FROM posts WHERE is_filtered = 0").fetchone()[0]
        total_padya = conn.execute("SELECT COUNT(*) FROM posts WHERE is_filtered = 0 AND genre = 'पद्य'").fetchone()[0]
        total_gadya = conn.execute("SELECT COUNT(*) FROM posts WHERE is_filtered = 0 AND genre = 'गद्य'").fetchone()[0]
        total_filtered = conn.execute("SELECT COUNT(*) FROM posts WHERE is_filtered = 1").fetchone()[0]
        total_starred = conn.execute("SELECT COUNT(*) FROM posts WHERE is_starred = 1").fetchone()[0]
        total_words = conn.execute("SELECT COALESCE(SUM(word_count), 0) FROM posts WHERE is_filtered = 0").fetchone()[0]

        cat_rows = conn.execute(
            """
            SELECT genre, category, COUNT(*) as count
            FROM posts
            WHERE is_filtered = 0
            GROUP BY genre, category
            ORDER BY count DESC
            """
        ).fetchall()

        year_rows = conn.execute(
            """
            SELECT year,
                   SUM(CASE WHEN genre = 'पद्य' THEN 1 ELSE 0 END) as padya,
                   SUM(CASE WHEN genre = 'गद्य' THEN 1 ELSE 0 END) as gadya,
                   COUNT(*) as total
            FROM posts
            WHERE is_filtered = 0 AND year IS NOT NULL
            GROUP BY year
            ORDER BY year ASC
            """
        ).fetchall()

        source_rows = conn.execute(
            """
            SELECT source_type, COUNT(*) as count
            FROM posts
            WHERE is_filtered = 0
            GROUP BY source_type
            ORDER BY count DESC
            """
        ).fetchall()

        tag_rows = conn.execute("SELECT tags_json FROM posts WHERE is_filtered = 0").fetchall()
        tag_counts: Dict[str, int] = {}
        for r in tag_rows:
            try:
                for t in json.loads(r[0] or "[]"):
                    tag_counts[t] = tag_counts.get(t, 0) + 1
            except json.JSONDecodeError:
                pass
        top_tags = [
            {"tag": k, "count": v}
            for k, v in sorted(tag_counts.items(), key=lambda x: x[1], reverse=True)[:20]
        ]

        import_rows = conn.execute(
            "SELECT * FROM imports ORDER BY id DESC LIMIT 12"
        ).fetchall()

    return {
        "totals": {
            "active": total_active,
            "padya": total_padya,
            "gadya": total_gadya,
            "filtered": total_filtered,
            "starred": total_starred,
            "words": total_words,
        },
        "categories": [dict(r) for r in cat_rows],
        "by_year": [dict(r) for r in year_rows],
        "by_source": [dict(r) for r in source_rows],
        "top_tags": top_tags,
        "recent_imports": [dict(r) for r in import_rows],
    }
