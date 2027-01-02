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

            CREATE TABLE IF NOT EXISTS app_users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                device_id TEXT DEFAULT '',
                name TEXT NOT NULL,
                location TEXT DEFAULT '',
                contact TEXT NOT NULL UNIQUE,
                pin_hash TEXT NOT NULL,
                show_name INTEGER DEFAULT 1,
                lang TEXT DEFAULT 'hi',
                avatar TEXT DEFAULT '',
                login_count INTEGER DEFAULT 1,
                created_at TEXT NOT NULL,
                last_login_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_users_contact ON app_users(contact);

            CREATE TABLE IF NOT EXISTS admin_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_type TEXT NOT NULL,         -- 'install' | 'register' | 'login' | 'submission' | 'message'
                user_id INTEGER,
                user_name TEXT DEFAULT '',
                user_contact TEXT DEFAULT '',
                lang TEXT DEFAULT 'hi',
                device_info TEXT DEFAULT '',
                detail TEXT DEFAULT '',
                is_read INTEGER DEFAULT 0,
                is_cleared INTEGER DEFAULT 0,
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_events_type ON admin_events(event_type);

            CREATE TABLE IF NOT EXISTS device_ledger (
                device_id TEXT PRIMARY KEY,
                platform TEXT DEFAULT 'web',
                device_info TEXT DEFAULT '',
                lang TEXT DEFAULT 'hi',
                app_version TEXT DEFAULT '',
                user_name TEXT DEFAULT '',
                user_contact TEXT DEFAULT '',
                user_location TEXT DEFAULT '',
                is_registered INTEGER DEFAULT 0,
                login_count INTEGER DEFAULT 0,
                status TEXT DEFAULT 'active',
                first_installed_at TEXT NOT NULL,
                registered_at TEXT DEFAULT '',
                last_seen_at TEXT NOT NULL,
                left_at TEXT DEFAULT '',
                uninstalled_at TEXT DEFAULT '',
                is_test INTEGER DEFAULT 0
            );
            CREATE INDEX IF NOT EXISTS idx_ledger_platform ON device_ledger(platform);
            CREATE INDEX IF NOT EXISTS idx_ledger_status ON device_ledger(status);

            CREATE TABLE IF NOT EXISTS direct_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL,
                user_name TEXT DEFAULT '',
                user_contact TEXT DEFAULT '',
                sender_role TEXT NOT NULL,        -- 'user' | 'admin'
                body TEXT NOT NULL,
                is_read INTEGER DEFAULT 0,
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_dm_user ON direct_messages(user_id);

            CREATE TABLE IF NOT EXISTS recovery_requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                location TEXT DEFAULT '',
                contact_hint TEXT DEFAULT '',
                note TEXT DEFAULT '',
                device_info TEXT DEFAULT '',
                lang TEXT DEFAULT 'hi',
                status TEXT DEFAULT 'pending',
                resolved_at TEXT DEFAULT '',
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_rec_status ON recovery_requests(status);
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
        if "author_id" not in cols:
            conn.execute("ALTER TABLE community_posts ADD COLUMN author_id TEXT DEFAULT ''")
        if "show_name" not in cols:
            conn.execute("ALTER TABLE community_posts ADD COLUMN show_name INTEGER DEFAULT 1")
        if "lang" not in cols:
            conn.execute("ALTER TABLE community_posts ADD COLUMN lang TEXT DEFAULT 'hi'")
        if "images_json" not in cols:
            conn.execute("ALTER TABLE community_posts ADD COLUMN images_json TEXT DEFAULT '[]'")
        ucols = {r[1] for r in conn.execute("PRAGMA table_info(app_users)").fetchall()}
        if "status" not in ucols:
            conn.execute("ALTER TABLE app_users ADD COLUMN status TEXT DEFAULT 'active'")
        if "last_seen_at" not in ucols:
            conn.execute("ALTER TABLE app_users ADD COLUMN last_seen_at TEXT DEFAULT ''")
        if "left_at" not in ucols:
            conn.execute("ALTER TABLE app_users ADD COLUMN left_at TEXT DEFAULT ''")
        if "device_info" not in ucols:
            conn.execute("ALTER TABLE app_users ADD COLUMN device_info TEXT DEFAULT ''")
        if "location" not in ucols:
            conn.execute("ALTER TABLE app_users ADD COLUMN location TEXT DEFAULT ''")
        ecols = {r[1] for r in conn.execute("PRAGMA table_info(admin_events)").fetchall()}
        if "is_cleared" not in ecols:
            conn.execute("ALTER TABLE admin_events ADD COLUMN is_cleared INTEGER DEFAULT 0")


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
    try:
        d["images"] = json.loads(d.pop("images_json", "[]") or "[]")
    except json.JSONDecodeError:
        d["images"] = []
    d["is_approved"] = bool(d.get("is_approved", 0))
    d["show_name"] = bool(d.get("show_name", 1))
    d["lang"] = d.get("lang") or "hi"
    d["likes"] = int(d.get("likes", 0) or 0)
    return d


def insert_community_post(
    *,
    author_name: str,
    author_contact: str,
    author_avatar: str = "",
    author_id: str = "",
    show_name: bool = True,
    lang: str = "hi",
    title: str,
    content: str,
    genre: str,
    category: str,
    tags: List[str],
    images: Optional[List[str]] = None,
    published_at: Optional[str] = None,
    is_approved: bool = False,
) -> Dict[str, Any]:
    now = datetime.utcnow().isoformat(timespec="seconds")
    pub = published_at or now[:10]
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO community_posts (
                author_name, author_contact, author_avatar, author_id, show_name, lang,
                title, content, genre, category, tags_json, images_json, published_at, is_approved, likes, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
            """,
            (
                author_name.strip() or "रचनाकार",
                author_contact.strip(),
                (author_avatar or "")[:120000],
                str(author_id or ""),
                1 if show_name else 0,
                "en" if lang == "en" else "hi",
                title.strip() or "अनाम रचना",
                content.strip(),
                genre,
                category,
                json.dumps(tags, ensure_ascii=False),
                json.dumps([x for x in (images or [])[:4] if isinstance(x, str) and len(x) < 180000], ensure_ascii=False),
                pub,
                1 if is_approved else 0,
                now,
            ),
        )
        row = conn.execute("SELECT * FROM community_posts WHERE id = ?", (int(cur.lastrowid),)).fetchone()
    log_admin_event(
        event_type="submission",
        user_name=author_name.strip() or "रचनाकार",
        user_contact=author_contact.strip(),
        lang="en" if lang == "en" else "hi",
        detail=f"नई रचना: {title.strip() or 'अनाम रचना'} ({genre})",
    )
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


# ---- v8.2: Registered Users, Install/Login Notifications & Direct Messages ----
def _hash_user_pin(pin: str) -> str:
    import hashlib
    return hashlib.sha256(f"SAHITYA_USER:{pin.strip()}".encode("utf-8")).hexdigest()


def _row_to_user(row: sqlite3.Row) -> Dict[str, Any]:
    d = dict(row)
    d.pop("pin_hash", None)
    d["show_name"] = bool(d.get("show_name", 1))
    d["lang"] = d.get("lang") or "hi"
    d["location"] = d.get("location") or ""
    return d


def log_admin_event(
    *,
    event_type: str,
    user_id: Optional[int] = None,
    user_name: str = "",
    user_contact: str = "",
    lang: str = "hi",
    device_info: str = "",
    detail: str = "",
) -> Dict[str, Any]:
    now = datetime.utcnow().isoformat(timespec="seconds")
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO admin_events (
                event_type, user_id, user_name, user_contact, lang, device_info, detail, is_read, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?)
            """,
            (
                event_type,
                user_id,
                (user_name or "").strip(),
                (user_contact or "").strip(),
                "en" if lang == "en" else "hi",
                (device_info or "")[:200],
                (detail or "")[:400],
                now,
            ),
        )
        row = conn.execute("SELECT * FROM admin_events WHERE id = ?", (int(cur.lastrowid),)).fetchone()
    d = dict(row)
    d["is_read"] = bool(d.get("is_read"))
    return d


def list_admin_events(limit: int = 200) -> Dict[str, Any]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM admin_events WHERE COALESCE(is_cleared, 0) = 0 ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        unread = conn.execute("SELECT COUNT(*) FROM admin_events WHERE is_read = 0 AND COALESCE(is_cleared, 0) = 0").fetchone()[0]
        installs = conn.execute("SELECT COUNT(*) FROM admin_events WHERE event_type = 'install'").fetchone()[0]
        logins = conn.execute("SELECT COUNT(*) FROM admin_events WHERE event_type IN ('login', 'register')").fetchone()[0]
        left_cnt = conn.execute("SELECT COUNT(*) FROM admin_events WHERE event_type IN ('leave', 'uninstall')").fetchone()[0]
    events = []
    for r in rows:
        d = dict(r)
        d["is_read"] = bool(d.get("is_read"))
        d["is_cleared"] = bool(d.get("is_cleared"))
        events.append(d)
    return {"events": events, "unread_count": int(unread), "install_count": int(installs), "login_count": int(logins), "left_count": int(left_cnt)}


def mark_admin_events_read() -> None:
    with get_conn() as conn:
        conn.execute("UPDATE admin_events SET is_read = 1 WHERE is_read = 0")


def delete_app_user(user_id: int) -> bool:
    with get_conn() as conn:
        row = conn.execute("SELECT contact FROM app_users WHERE id = ?", (user_id,)).fetchone()
        cur = conn.execute("DELETE FROM app_users WHERE id = ?", (user_id,))
        if row and row["contact"]:
            conn.execute("DELETE FROM admin_events WHERE user_id = ? OR lower(user_contact) = ?", (user_id, str(row["contact"]).lower()))
        else:
            conn.execute("DELETE FROM admin_events WHERE user_id = ?", (user_id,))
        return cur.rowcount > 0


def delete_admin_event(event_id: int) -> bool:
    with get_conn() as conn:
        return conn.execute("DELETE FROM admin_events WHERE id = ?", (event_id,)).rowcount > 0


def clear_admin_events() -> int:
    with get_conn() as conn:
        return int(conn.execute("UPDATE admin_events SET is_read = 1, is_cleared = 1 WHERE COALESCE(is_cleared, 0) = 0").rowcount or 0)


def _detect_platform(device_info: str) -> str:
    return "apk" if "android apk" in (device_info or "").lower() else "web"


def _upsert_device_ledger(
    conn: sqlite3.Connection,
    *,
    device_id: str,
    device_info: str = "",
    lang: str = "hi",
    app_version: str = "",
    user_name: str = "",
    user_contact: str = "",
    user_location: str = "",
    is_registered: Optional[bool] = None,
    bump_login: bool = False,
    status: Optional[str] = None,
    now: Optional[str] = None,
) -> None:
    ts = now or datetime.utcnow().isoformat(timespec="seconds")
    did = (device_id or "").strip()[:120]
    ucontact = (user_contact or "").strip().lower()[:160]
    if not did and ucontact:
        did = f"usr:{ucontact}"[:120]
    if not did:
        return
    info = (device_info or "").strip()[:200]
    plat = _detect_platform(info) if info else "web"
    clean_lang = "en" if lang == "en" else "hi"
    uname = (user_name or "").strip()[:120]
    uloc = (user_location or "").strip()[:120]
    ver = (app_version or "").strip()[:40]
    existing = conn.execute("SELECT * FROM device_ledger WHERE device_id = ?", (did,)).fetchone()
    if not existing:
        reg_flag = 1 if is_registered else 0
        st = status or "active"
        conn.execute(
            """
            INSERT INTO device_ledger (
                device_id, platform, device_info, lang, app_version,
                user_name, user_contact, user_location, is_registered,
                login_count, status, first_installed_at, registered_at,
                last_seen_at, left_at, uninstalled_at, is_test
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
            """,
            (
                did, plat, info, clean_lang, ver,
                uname, ucontact, uloc, reg_flag,
                1 if (bump_login or reg_flag) else 0,
                st, ts, ts if reg_flag else "",
                ts,
                ts if st == "left" else "",
                ts if st == "uninstalled" else "",
            ),
        )
    else:
        ex = dict(existing)
        new_plat = "apk" if (ex.get("platform") == "apk" or plat == "apk") else "web"
        new_reg = 1 if (ex.get("is_registered") or is_registered) else 0
        new_reg_at = ex.get("registered_at") or (ts if is_registered else "")
        new_logins = int(ex.get("login_count") or 0) + (1 if bump_login else 0)
        if new_reg and new_logins == 0:
            new_logins = 1
        new_status = status if status is not None else ex.get("status") or "active"
        new_left = ts if new_status == "left" else (ex.get("left_at") or "")
        new_uninst = ts if new_status == "uninstalled" else (ex.get("uninstalled_at") or "")
        conn.execute(
            """
            UPDATE device_ledger SET
                platform = ?,
                device_info = COALESCE(NULLIF(?, ''), device_info),
                lang = ?,
                app_version = COALESCE(NULLIF(?, ''), app_version),
                user_name = COALESCE(NULLIF(?, ''), user_name),
                user_contact = COALESCE(NULLIF(?, ''), user_contact),
                user_location = COALESCE(NULLIF(?, ''), user_location),
                is_registered = ?,
                login_count = ?,
                status = ?,
                registered_at = ?,
                last_seen_at = ?,
                left_at = ?,
                uninstalled_at = ?
            WHERE device_id = ?
            """,
            (
                new_plat, info, clean_lang, ver,
                uname, ucontact, uloc,
                new_reg, new_logins, new_status,
                new_reg_at, ts, new_left, new_uninst, did,
            ),
        )


def register_app_user(
    *,
    name: str,
    location: str = "",
    contact: str,
    pin: str,
    show_name: bool = True,
    lang: str = "hi",
    device_id: str = "",
    device_info: str = "",
    avatar: str = "",
) -> Dict[str, Any]:
    now = datetime.utcnow().isoformat(timespec="seconds")
    clean_contact = contact.strip().lower()
    clean_name = name.strip() or "रचनाकार"
    clean_location = (location or "").strip()[:120]
    clean_lang = "en" if lang == "en" else "hi"
    ph = _hash_user_pin(pin)
    with get_conn() as conn:
        existing = conn.execute("SELECT * FROM app_users WHERE contact = ?", (clean_contact,)).fetchone()
        if existing:
            raise ValueError("यह मोबाइल / ईमेल पहले से पंजीकृत है — कृपया लॉगिन करें।")
        cur = conn.execute(
            """
            INSERT INTO app_users (device_id, name, location, contact, pin_hash, show_name, lang, avatar, login_count, created_at, last_login_at, status, last_seen_at, device_info)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, 'active', ?, ?)
            """,
            (device_id[:120], clean_name, clean_location, clean_contact, ph, 1 if show_name else 0, clean_lang, (avatar or "")[:120000], now, now, now, (device_info or "")[:200]),
        )
        row = conn.execute("SELECT * FROM app_users WHERE id = ?", (int(cur.lastrowid),)).fetchone()
        _upsert_device_ledger(
            conn,
            device_id=device_id,
            device_info=device_info,
            lang=clean_lang,
            user_name=clean_name,
            user_contact=clean_contact,
            user_location=clean_location,
            is_registered=True,
            bump_login=True,
            status="active",
            now=now,
        )
    user = _row_to_user(row)
    loc_txt = f" · 📍 {clean_location}" if clean_location else ""
    log_admin_event(
        event_type="register",
        user_id=user["id"],
        user_name=clean_name,
        user_contact=clean_contact,
        lang=clean_lang,
        device_info=device_info,
        detail=f"नया पंजीकरण ({'हिंदी' if clean_lang == 'hi' else 'English'}){loc_txt}",
    )
    return user


def login_app_user(*, contact: str, pin: str, device_info: str = "", device_id: str = "") -> Optional[Dict[str, Any]]:
    now = datetime.utcnow().isoformat(timespec="seconds")
    clean_contact = contact.strip().lower()
    ph = _hash_user_pin(pin)
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM app_users WHERE contact = ?", (clean_contact,)).fetchone()
        if not row or row["pin_hash"] != ph:
            return None
        conn.execute(
            "UPDATE app_users SET login_count = COALESCE(login_count, 0) + 1, last_login_at = ?, last_seen_at = ?, status = 'active', device_info = ?, device_id = COALESCE(NULLIF(?, ''), device_id) WHERE id = ?",
            (now, now, (device_info or "")[:200], (device_id or "")[:120], row["id"]),
        )
        row = conn.execute("SELECT * FROM app_users WHERE id = ?", (row["id"],)).fetchone()
        rd = dict(row)
        _upsert_device_ledger(
            conn,
            device_id=device_id or rd.get("device_id") or "",
            device_info=device_info or rd.get("device_info") or "",
            lang=rd.get("lang") or "hi",
            user_name=rd.get("name") or "",
            user_contact=clean_contact,
            user_location=rd.get("location") or "",
            is_registered=True,
            bump_login=True,
            status="active",
            now=now,
        )
    user = _row_to_user(row)
    loc_txt = f" · 📍 {user['location']}" if user.get("location") else ""
    log_admin_event(
        event_type="login",
        user_id=user["id"],
        user_name=user["name"],
        user_contact=user["contact"],
        lang=user["lang"],
        device_info=device_info,
        detail=f"यूज़र लॉगिन (#{user['login_count']}){loc_txt}",
    )
    return user


def update_app_user_profile(user_id: int, fields: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    allowed = []
    params: List[Any] = []
    if "name" in fields and fields["name"] is not None:
        allowed.append("name = ?")
        params.append(str(fields["name"]).strip() or "रचनाकार")
    if "location" in fields and fields["location"] is not None:
        allowed.append("location = ?")
        params.append(str(fields["location"]).strip()[:120])
    if "show_name" in fields and fields["show_name"] is not None:
        allowed.append("show_name = ?")
        params.append(1 if fields["show_name"] else 0)
    if "lang" in fields and fields["lang"] is not None:
        allowed.append("lang = ?")
        params.append("en" if fields["lang"] == "en" else "hi")
    if "avatar" in fields and fields["avatar"] is not None:
        allowed.append("avatar = ?")
        params.append(str(fields["avatar"])[:120000])
    if not allowed:
        return None
    params.append(user_id)
    with get_conn() as conn:
        conn.execute(f"UPDATE app_users SET {', '.join(allowed)} WHERE id = ?", params)
        row = conn.execute("SELECT * FROM app_users WHERE id = ?", (user_id,)).fetchone()
    return _row_to_user(row) if row else None


def list_app_users() -> List[Dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM app_users ORDER BY id DESC LIMIT 500").fetchall()
        p_rows = conn.execute(
            "SELECT author_contact, COUNT(*) as cnt FROM community_posts GROUP BY author_contact"
        ).fetchall()
    post_counts = {str(r["author_contact"] or "").lower(): int(r["cnt"]) for r in p_rows}
    out = []
    now_dt = datetime.utcnow()
    for r in rows:
        u = _row_to_user(r)
        rd = dict(r)
        u["post_count"] = post_counts.get(str(u.get("contact") or "").lower(), 0)
        st = (rd.get("status") or "active").lower()
        ls = rd.get("last_seen_at") or rd.get("last_login_at") or rd.get("created_at") or ""
        u["status"] = st
        u["last_seen_at"] = ls
        u["left_at"] = rd.get("left_at") or ""
        u["device_info"] = rd.get("device_info") or ""
        inferred = st
        if st == "active" and ls:
            try:
                dt = datetime.fromisoformat(ls[:19])
                if (now_dt - dt).days >= 14:
                    inferred = "inactive"
            except Exception:
                pass
        u["inferred_status"] = inferred
        out.append(u)
    return out


def add_direct_message(
    *,
    user_id: str,
    user_name: str,
    user_contact: str = "",
    sender_role: str = "user",
    body: str,
) -> Dict[str, Any]:
    now = datetime.utcnow().isoformat(timespec="seconds")
    role = "admin" if sender_role == "admin" else "user"
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO direct_messages (user_id, user_name, user_contact, sender_role, body, is_read, created_at)
            VALUES (?, ?, ?, ?, ?, 0, ?)
            """,
            (str(user_id), (user_name or "पाठक").strip(), (user_contact or "").strip(), role, body.strip(), now),
        )
        row = conn.execute("SELECT * FROM direct_messages WHERE id = ?", (int(cur.lastrowid),)).fetchone()
    if role == "user":
        log_admin_event(
            event_type="message",
            user_name=user_name.strip() or "पाठक",
            user_contact=user_contact.strip(),
            detail=f"सीधा संदेश: {body.strip()[:380]}",
        )
    d = dict(row)
    d["is_read"] = bool(d.get("is_read"))
    return d


def list_direct_messages_for_user(user_id: str) -> List[Dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM direct_messages WHERE user_id = ? ORDER BY id ASC LIMIT 300",
            (str(user_id),),
        ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["is_read"] = bool(d.get("is_read"))
        out.append(d)
    return out


def list_all_direct_messages() -> List[Dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM direct_messages ORDER BY id DESC LIMIT 500"
        ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["is_read"] = bool(d.get("is_read"))
        out.append(d)
    return out


DEFAULT_APP_VERSION: Dict[str, Any] = {
    "version_code": 51,
    "version_name": "10.9.0",
    "min_native_code": 18,
    "requires_apk": False,
    "ota_html_url": "https://amitn1sudhanshu-byte.github.io/sahitya/index.html",
    "release_notes": "v9.6.0 — अब एडमिन पैनल में अलग '📊 स्थायी लेखा' टैब: हर अद्वितीय Android APK इंस्टॉल, पंजीकृत यूज़र, सक्रिय, निष्क्रिय (14+ दिन), लॉग आउट व अनइंस्टॉल का ईमानदार लेखा — 'सूचनाएँ साफ़' से पूरी तरह अलग और स्थायी!",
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


def record_device_checkin(
    *,
    device_id: str,
    device_info: str = "",
    app_version: str = "",
    lang: str = "hi",
    user_name: str = "",
    user_contact: str = "",
    user_location: str = "",
) -> Dict[str, Any]:
    now = datetime.utcnow().isoformat(timespec="seconds")
    did = (device_id or "").strip()[:120]
    info = (device_info or did or "Device")[:200]
    clean_lang = "en" if lang == "en" else "hi"
    uname = (user_name or "").strip()[:120]
    ucontact = (user_contact or "").strip().lower()[:160]
    uloc = (user_location or "").strip()[:120]
    with get_conn() as conn:
        # 0) Permanent deduplicated ledger (NEVER touched by clear notifications!)
        _upsert_device_ledger(
            conn,
            device_id=did,
            device_info=info,
            lang=clean_lang,
            app_version=app_version or "9.6.0",
            user_name=uname,
            user_contact=ucontact,
            user_location=uloc,
            is_registered=True if (uname and ucontact) else None,
            bump_login=False,
            status="active",
            now=now,
        )
        # 1) Deduplicated install notification per device_id
        marker = f"[dev:{did}]" if did else ""
        existing_ev = None
        if marker:
            existing_ev = conn.execute(
                "SELECT id FROM admin_events WHERE event_type = 'install' AND detail LIKE ? ORDER BY id DESC LIMIT 1",
                (f"%{marker}%",),
            ).fetchone()
        if existing_ev:
            conn.execute(
                "UPDATE admin_events SET device_info = ?, lang = ?, created_at = ?, user_name = COALESCE(NULLIF(?, ''), user_name), user_contact = COALESCE(NULLIF(?, ''), user_contact) WHERE id = ?",
                (info, clean_lang, now, uname, ucontact, int(existing_ev["id"])),
            )
            ev_id = int(existing_ev["id"])
        else:
            det = f"ऐप डाउनलोड / सक्रिय (v{app_version or '9.6.0'})" + (f" {marker}" if marker else "")
            cur = conn.execute(
                "INSERT INTO admin_events (event_type, user_name, user_contact, lang, device_info, detail, is_read, created_at) VALUES ('install', ?, ?, ?, ?, ?, 0, ?)",
                (uname or "नया उपयोगकर्ता", ucontact, clean_lang, info, det[:400], now),
            )
            ev_id = int(cur.lastrowid)
        # 2) Ensure previously-registered member reappears if Render Free DB restarted
        user_restored = False
        if uname and ucontact:
            eu = conn.execute("SELECT id, location FROM app_users WHERE lower(contact) = ?", (ucontact,)).fetchone()
            if not eu:
                conn.execute(
                    "INSERT INTO app_users (device_id, name, location, contact, pin_hash, show_name, lang, avatar, login_count, created_at, last_login_at, status, last_seen_at, device_info) VALUES (?, ?, ?, ?, '', 1, ?, '', 1, ?, ?, 'active', ?, ?)",
                    (did, uname, uloc, ucontact, clean_lang, now, now, now, info),
                )
                user_restored = True
            else:
                if uloc:
                    conn.execute(
                        "UPDATE app_users SET name = ?, location = ?, status = 'active', last_seen_at = ?, device_info = ? WHERE id = ?",
                        (uname, uloc, now, info, int(eu["id"])),
                    )
                else:
                    conn.execute(
                        "UPDATE app_users SET name = ?, status = 'active', last_seen_at = ?, device_info = ? WHERE id = ?",
                        (uname, now, info, int(eu["id"])),
                    )
    return {"ok": True, "event_id": ev_id, "user_restored": user_restored}


def record_user_leave(
    *,
    device_id: str = "",
    device_info: str = "",
    lang: str = "hi",
    user_name: str = "",
    user_contact: str = "",
    action: str = "leave",
) -> Dict[str, Any]:
    now = datetime.utcnow().isoformat(timespec="seconds")
    act = "uninstall" if action == "uninstall" else "leave"
    st = "uninstalled" if act == "uninstall" else "left"
    did = (device_id or "").strip()[:120]
    info = (device_info or did or "Device")[:200]
    uname = (user_name or "").strip()[:120] or "उपयोगकर्ता"
    ucontact = (user_contact or "").strip().lower()[:160]
    clean_lang = "en" if lang == "en" else "hi"
    det = "ऐप अनइंस्टॉल किया (इन-ऐप से)" if act == "uninstall" else "लॉग आउट / ऐप छोड़ा"
    with get_conn() as conn:
        _upsert_device_ledger(
            conn,
            device_id=did,
            device_info=info,
            lang=clean_lang,
            user_name=uname if uname != "उपयोगकर्ता" else "",
            user_contact=ucontact,
            status=st,
            now=now,
        )
        if ucontact:
            conn.execute(
                "UPDATE app_users SET status = ?, left_at = ?, device_info = ? WHERE lower(contact) = ?",
                (st, now, info, ucontact),
            )
        elif did:
            conn.execute(
                "UPDATE app_users SET status = ?, left_at = ?, device_info = ? WHERE device_id = ?",
                (st, now, info, did),
            )
        cur = conn.execute(
            "INSERT INTO admin_events (event_type, user_name, user_contact, lang, device_info, detail, is_read, created_at) VALUES (?, ?, ?, ?, ?, ?, 0, ?)",
            (act, uname, ucontact, clean_lang, info, det, now),
        )
        ev_id = int(cur.lastrowid)
    return {"ok": True, "event_id": ev_id, "status": act}


SERVER_STARTED_AT = datetime.utcnow().isoformat(timespec="seconds")


def record_device_heartbeat(
    *,
    device_id: str,
    device_info: str = "",
    app_version: str = "",
    lang: str = "hi",
    user_name: str = "",
    user_contact: str = "",
    user_location: str = "",
    is_admin: bool = False,
) -> Dict[str, Any]:
    """Quietly update live session presence without inflating install/login event logs."""
    now = datetime.utcnow().isoformat(timespec="seconds")
    did = (device_id or "").strip()[:120]
    if not did:
        return {"ok": False, "reason": "missing_device_id"}
    info = (device_info or did or "Device")[:200]
    clean_lang = "en" if lang == "en" else "hi"
    uname = (user_name or ("Admin" if is_admin else "")).strip()[:120]
    ucontact = (user_contact or "").strip().lower()[:160]
    uloc = (user_location or "").strip()[:120]
    with get_conn() as conn:
        _upsert_device_ledger(
            conn,
            device_id=did,
            device_info=info,
            app_version=app_version,
            lang=clean_lang,
            user_name=uname,
            user_contact=ucontact,
            user_location=uloc,
            is_registered=bool(ucontact),
            status="active",
            now=now,
        )
        if ucontact:
            conn.execute(
                "UPDATE app_users SET last_seen_at = ?, status = 'active', device_info = ? WHERE lower(contact) = ?",
                (now, info, ucontact),
            )
    return {"ok": True, "last_seen_at": now}


def get_device_ledger_summary() -> Dict[str, Any]:
    """Permanent, clear-proof, deduplicated install / registration / online / logout ledger."""
    now_dt = datetime.utcnow()
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM device_ledger WHERE COALESCE(is_test, 0) = 0 ORDER BY last_seen_at DESC"
        ).fetchall()
        user_cnt = int(conn.execute("SELECT COUNT(*) FROM app_users").fetchone()[0] or 0)
    devices: List[Dict[str, Any]] = []
    apk_installs = 0
    web_visits = 0
    active_apk = 0
    inactive_apk = 0
    online_now = 0
    active_today = 0
    active_7d = 0
    left_cnt = 0
    uninst_cnt = 0
    reg_contacts = set()
    reg_anon = 0
    for r in rows:
        d = dict(r)
        d["is_registered"] = bool(d.get("is_registered"))
        st = (d.get("status") or "active").lower()
        ls = d.get("last_seen_at") or d.get("first_installed_at") or ""
        inferred = st
        is_online = False
        age_sec = None
        if ls:
            try:
                age_sec = max(0, int((now_dt - datetime.fromisoformat(ls[:19])).total_seconds()))
                if st == "active":
                    if age_sec <= 300:
                        is_online = True
                        online_now += 1
                    if age_sec <= 86400:
                        active_today += 1
                    if age_sec <= 7 * 86400:
                        active_7d += 1
                    if age_sec >= 14 * 86400:
                        inferred = "inactive"
            except Exception:
                pass
        d["inferred_status"] = inferred
        d["is_online"] = is_online
        d["seconds_ago"] = age_sec
        devices.append(d)
        if d.get("platform") == "apk":
            apk_installs += 1
            if inferred == "active":
                active_apk += 1
            elif inferred == "inactive":
                inactive_apk += 1
        else:
            web_visits += 1
        if st in ("left", "logout"):
            left_cnt += 1
        elif st == "uninstalled":
            uninst_cnt += 1
        if d["is_registered"]:
            c = str(d.get("user_contact") or "").strip().lower()
            if c:
                reg_contacts.add(c)
            else:
                reg_anon += 1
    reg_total = max(user_cnt, len(reg_contacts) + reg_anon)
    return {
        "summary": {
            "online_now": online_now,
            "active_today": active_today,
            "active_7d": active_7d,
            "apk_installs": apk_installs,
            "web_visits": web_visits,
            "total_devices": len(devices),
            "registered_users": reg_total,
            "active_apk": active_apk,
            "inactive_apk": inactive_apk,
            "left_count": left_cnt,
            "uninstalled_count": uninst_cnt,
            "server_started_at": SERVER_STARTED_AT,
        },
        "devices": devices,
    }


def create_recovery_request(
    *,
    name: str,
    location: str = "",
    contact_hint: str = "",
    note: str = "",
    device_info: str = "",
    lang: str = "hi",
) -> Dict[str, Any]:
    now = datetime.utcnow().isoformat(timespec="seconds")
    nm = (name or "").strip()[:120]
    loc = (location or "").strip()[:120]
    ch = (contact_hint or "").strip().lower()[:160]
    nt = (note or "").strip()[:400]
    info = (device_info or "Device")[:200]
    clean_lang = "en" if lang == "en" else "hi"
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO recovery_requests (name, location, contact_hint, note, device_info, lang, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, 'pending', ?)
            """,
            (nm, loc, ch, nt, info, clean_lang, now),
        )
        req_id = int(cur.lastrowid)
        row = conn.execute("SELECT * FROM recovery_requests WHERE id = ?", (req_id,)).fetchone()
    det = f"लॉगिन ID / PIN रिकवरी अनुरोध"
    if loc:
        det += f" · 📍 {loc}"
    if nt:
        det += f" · {nt[:80]}"
    log_admin_event(
        event_type="recovery",
        user_name=nm or "पाठक",
        user_contact=ch,
        lang=clean_lang,
        device_info=info,
        detail=det,
    )
    return dict(row)


def list_recovery_requests() -> List[Dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM recovery_requests ORDER BY CASE WHEN status = 'pending' THEN 0 ELSE 1 END, id DESC LIMIT 100"
        ).fetchall()
    return [dict(r) for r in rows]


def resolve_recovery_request(req_id: int) -> Optional[Dict[str, Any]]:
    now = datetime.utcnow().isoformat(timespec="seconds")
    with get_conn() as conn:
        cur = conn.execute(
            "UPDATE recovery_requests SET status = 'resolved', resolved_at = ? WHERE id = ?",
            (now, int(req_id)),
        )
        if cur.rowcount == 0:
            return None
        row = conn.execute("SELECT * FROM recovery_requests WHERE id = ?", (int(req_id),)).fetchone()
    return dict(row)


def admin_reset_user_pin(
    *,
    user_id: Optional[int] = None,
    contact: str = "",
    name: str = "",
    location: str = "",
    new_pin: str = "",
    lang: str = "hi",
) -> Dict[str, Any]:
    now = datetime.utcnow().isoformat(timespec="seconds")
    pin_clean = (new_pin or "").strip()
    if len(pin_clean) < 4:
        raise ValueError("PIN कम से कम 4 अंकों/अक्षरों का होना चाहिए।")
    clean_contact = (contact or "").strip().lower()[:160]
    ph = _hash_user_pin(pin_clean)
    created_new = False
    with get_conn() as conn:
        row = None
        if user_id is not None:
            row = conn.execute("SELECT * FROM app_users WHERE id = ?", (int(user_id),)).fetchone()
        if not row and clean_contact:
            row = conn.execute("SELECT * FROM app_users WHERE lower(contact) = ?", (clean_contact,)).fetchone()
        if row:
            conn.execute(
                "UPDATE app_users SET pin_hash = ?, status = 'active', last_seen_at = ? WHERE id = ?",
                (ph, now, int(row["id"])),
            )
            row = conn.execute("SELECT * FROM app_users WHERE id = ?", (int(row["id"]),)).fetchone()
        else:
            if not clean_contact or not (name or "").strip():
                raise ValueError("उपयोगकर्ता सर्वर पर नहीं मिला — नया लॉगिन बनाने के लिए नाम और ईमेल/मोबाइल दर्ज करें।")
            created_new = True
            cur = conn.execute(
                """
                INSERT INTO app_users (name, location, contact, pin_hash, show_name, lang, device_info, device_id, login_count, status, created_at, last_login_at, last_seen_at)
                VALUES (?, ?, ?, ?, 1, ?, 'Admin Issued', '', 0, 'active', ?, ?, ?)
                """,
                ((name or "").strip()[:120], (location or "").strip()[:120], clean_contact, ph, "en" if lang == "en" else "hi", now, now, now),
            )
            row = conn.execute("SELECT * FROM app_users WHERE id = ?", (int(cur.lastrowid),)).fetchone()
        user = _row_to_user(row)
    log_admin_event(
        event_type="pin_reset",
        user_name=user.get("name") or "उपयोगकर्ता",
        user_contact=user.get("contact") or "",
        lang=user.get("lang") or "hi",
        detail="एडमिन द्वारा नया खाता व PIN जारी किया गया" if created_new else "एडमिन द्वारा नया PIN जारी किया गया",
    )
    return {"ok": True, "user": user, "created_new": created_new}
