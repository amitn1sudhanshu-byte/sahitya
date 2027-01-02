"""
FastAPI backend for Sahitya Sangrah (साहित्य-संग्रह).
Serves REST APIs for bulk file/ZIP/Facebook/PDF/DOC/Image OCR ingestion,
automatic Hindi prose/poetry classification, editing, splitting, re-classifying,
analytics, and exports (Markdown ZIP, JSON, printable E-Book HTML).
"""

from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, File, Form, Header, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .classifier import (
    GADYA_CATEGORIES,
    PADYA_CATEGORIES,
    SKIPPED_CATEGORIES,
    classify_text,
    compute_content_hash,
    fix_facebook_mojibake,
    split_bulk_document,
)
from .database import (
    UPLOAD_DIR,
    add_announcement,
    add_contest,
    add_contest_entry,
    add_direct_message,
    add_post_comment_db,
    approve_community_post,
    clear_admin_events,
    clear_all_data,
    create_import_record,
    delete_admin_event,
    delete_announcement,
    delete_app_user,
    delete_community_post,
    delete_contest,
    delete_post,
    delete_post_comment_db,
    ensure_dirs,
    finalize_import_record,
    get_admin_profile,
    get_app_version_meta,
    get_device_ledger_summary,
    get_engagement_summary,
    get_post,
    get_post_engagement,
    get_stats,
    init_db,
    insert_community_post,
    insert_post,
    like_community_post,
    list_admin_events,
    list_all_direct_messages,
    list_announcements,
    list_app_users,
    list_community_posts,
    admin_reset_user_pin,
    create_recovery_request,
    list_recovery_requests,
    resolve_recovery_request,
    record_device_checkin,
    record_device_heartbeat,
    record_user_leave,
    list_contest_entries,
    list_contests,
    list_direct_messages_for_user,
    list_posts,
    log_admin_event,
    login_app_user,
    mark_admin_events_read,
    register_app_user,
    set_admin_profile,
    set_app_version_meta,
    toggle_post_like_db,
    update_app_user_profile,
    update_contest,
    update_post,
)
from .exporter import build_ebook_html, build_markdown_zip
from .parsers import RawRecord, parse_facebook_json, parse_uploaded_file
from .sample_data import SAMPLE_FACEBOOK_POSTS

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FRONTEND_DIR = os.path.join(BASE_DIR, "frontend")

ensure_dirs()
init_db()

app = FastAPI(title="साहित्य-संग्रह API", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.mount("/uploads", StaticFiles(directory=UPLOAD_DIR), name="uploads")


# ---------------------------------------------------------------------------
# Ingestion Helper
# ---------------------------------------------------------------------------

def ingest_records(
    records: List[RawRecord],
    source_name: str,
    source_type: str,
    force_keep: bool = False,
    notes: str = "",
) -> Dict[str, Any]:
    import_id = create_import_record(source_name=source_name, source_type=source_type, notes=notes)
    padya_count = 0
    gadya_count = 0
    filtered_count = 0
    duplicate_count = 0
    created_ids: List[int] = []

    for rec in records:
        if rec.split_needed:
            chunks = split_bulk_document(rec.text)
        else:
            chunks = [rec.text]

        for chunk in chunks:
            cleaned = fix_facebook_mojibake(chunk).strip()
            if not cleaned:
                continue
            classified = classify_text(
                cleaned,
                source_type=rec.source_type,
                source_name=rec.source_name,
                published_at=rec.published_at,
                media_path=rec.media_path,
                force_keep=force_keep,
            )
            content_hash = compute_content_hash(classified.content or cleaned)
            post_id, inserted = insert_post(
                import_id=import_id,
                title=classified.title,
                content=classified.content or cleaned,
                genre=classified.genre,
                category=classified.category,
                tags=classified.tags,
                confidence=classified.confidence,
                reason=classified.reason,
                word_count=classified.word_count,
                line_count=classified.line_count,
                is_filtered=classified.is_filtered,
                source_type=classified.source_type,
                source_name=classified.source_name,
                content_hash=content_hash,
                media_path=classified.media_path,
                published_at=classified.published_at,
            )
            if not inserted:
                duplicate_count += 1
                continue
            created_ids.append(post_id)
            if classified.is_filtered:
                filtered_count += 1
            elif classified.genre == "पद्य":
                padya_count += 1
            else:
                gadya_count += 1

    total = padya_count + gadya_count + filtered_count
    finalize_import_record(
        import_id=import_id,
        total_records=len(records),
        padya_count=padya_count,
        gadya_count=gadya_count,
        filtered_count=filtered_count,
        duplicate_count=duplicate_count,
        notes=notes,
    )
    return {
        "import_id": import_id,
        "source_name": source_name,
        "total_raw_records": len(records),
        "created_total": total,
        "padya_count": padya_count,
        "gadya_count": gadya_count,
        "filtered_count": filtered_count,
        "duplicate_count": duplicate_count,
        "created_ids": created_ids[:50],
    }


# ---------------------------------------------------------------------------
# Request Schemas
# ---------------------------------------------------------------------------

class PasteImportRequest(BaseModel):
    text: str
    source_name: str = "सीधा पेस्ट"
    source_type: str = "paste"
    auto_split: bool = True
    published_at: Optional[str] = None
    force_keep: bool = False


class UpdatePostRequest(BaseModel):
    title: Optional[str] = None
    content: Optional[str] = None
    genre: Optional[str] = None
    category: Optional[str] = None
    tags: Optional[List[str]] = None
    is_filtered: Optional[bool] = None
    is_starred: Optional[bool] = None
    published_at: Optional[str] = None


class SplitPostRequest(BaseModel):
    parts: List[str]


class ReclassifyRequest(BaseModel):
    text: Optional[str] = None


# ---------------------------------------------------------------------------
# API Routes
# ---------------------------------------------------------------------------

@app.get("/api/meta")
def api_meta():
    return {
        "padya_categories": PADYA_CATEGORIES,
        "gadya_categories": GADYA_CATEGORIES,
        "skipped_categories": SKIPPED_CATEGORIES,
    }


@app.get("/api/stats")
def api_stats():
    return get_stats()


@app.get("/api/posts")
def api_list_posts(
    genre: Optional[str] = Query(None),
    category: Optional[str] = Query(None),
    source_type: Optional[str] = Query(None),
    year: Optional[int] = Query(None),
    tag: Optional[str] = Query(None),
    starred: Optional[bool] = Query(None),
    only_filtered: bool = Query(False),
    include_filtered: bool = Query(False),
    search: Optional[str] = Query(None),
    sort: str = Query("newest"),
    limit: int = Query(500, ge=1, le=2000),
    offset: int = Query(0, ge=0),
):
    return list_posts(
        genre=genre,
        category=category,
        source_type=source_type,
        year=year,
        tag=tag,
        starred=starred,
        only_filtered=only_filtered,
        include_filtered=include_filtered,
        search=search,
        sort=sort,
        limit=limit,
        offset=offset,
    )


@app.get("/api/posts/{post_id}")
def api_get_post(post_id: int):
    post = get_post(post_id)
    if not post:
        raise HTTPException(status_code=404, detail="रचना नहीं मिली।")
    return post


@app.patch("/api/posts/{post_id}")
def api_update_post(post_id: int, req: UpdatePostRequest):
    payload = req.model_dump(exclude_none=True)
    # Keep is_filtered consistent if user moves post out of/into फ़िल्टर
    if "genre" in payload:
        if payload["genre"] == "फ़िल्टर":
            payload["is_filtered"] = True
        elif "is_filtered" not in payload:
            payload["is_filtered"] = False
    updated = update_post(post_id, payload)
    if not updated:
        raise HTTPException(status_code=404, detail="रचना नहीं मिली।")
    return updated


@app.delete("/api/posts/{post_id}")
def api_delete_post(post_id: int):
    if not delete_post(post_id):
        raise HTTPException(status_code=404, detail="रचना नहीं मिली।")
    return {"deleted": True, "id": post_id}


@app.post("/api/posts/{post_id}/reclassify")
def api_reclassify_post(post_id: int, req: ReclassifyRequest):
    existing = get_post(post_id)
    if not existing:
        raise HTTPException(status_code=404, detail="रचना नहीं मिली।")
    text_to_use = req.text if req.text is not None else existing["content"]
    classified = classify_text(
        text_to_use,
        source_type=existing["source_type"],
        source_name=existing["source_name"],
        published_at=existing.get("published_at"),
        media_path=existing.get("media_path"),
        force_keep=True,
    )
    updated = update_post(
        post_id,
        {
            "title": existing["title"] if existing["title"] and "अनाम" not in existing["title"] else classified.title,
            "content": classified.content,
            "genre": classified.genre,
            "category": classified.category,
            "tags": classified.tags,
            "is_filtered": False,
        },
    )
    return {"post": updated, "reason": classified.reason, "confidence": classified.confidence}


@app.post("/api/posts/{post_id}/split")
def api_split_post(post_id: int, req: SplitPostRequest):
    existing = get_post(post_id)
    if not existing:
        raise HTTPException(status_code=404, detail="रचना नहीं मिली।")
    parts = [p.strip() for p in req.parts if p and p.strip()]
    if len(parts) < 2:
        raise HTTPException(status_code=400, detail="कम से कम दो भाग आवश्यक हैं।")

    created_posts = []
    for idx, part in enumerate(parts):
        classified = classify_text(
            part,
            source_type=existing["source_type"],
            source_name=existing["source_name"],
            published_at=existing.get("published_at"),
            media_path=existing.get("media_path"),
            force_keep=True,
        )
        content_hash = compute_content_hash(f"{classified.content}:{post_id}:{idx}")
        new_id, inserted = insert_post(
            import_id=existing.get("import_id"),
            title=classified.title,
            content=classified.content,
            genre=classified.genre,
            category=classified.category,
            tags=classified.tags,
            confidence=classified.confidence,
            reason=classified.reason,
            word_count=classified.word_count,
            line_count=classified.line_count,
            is_filtered=False,
            source_type=existing["source_type"],
            source_name=existing["source_name"],
            content_hash=content_hash,
            media_path=existing.get("media_path"),
            published_at=existing.get("published_at"),
        )
        if inserted and new_id:
            created_posts.append(get_post(new_id))

    delete_post(post_id)
    return {"created": created_posts, "deleted_id": post_id}


@app.post("/api/import/files")
async def api_import_files(files: List[UploadFile] = File(...)):
    """Bulk upload multiple files (Facebook JSON/HTML/ZIP, PDF, DOCX, DOC, TXT, Images)."""
    overall = {
        "files_processed": [],
        "total_raw_records": 0,
        "created_total": 0,
        "padya_count": 0,
        "gadya_count": 0,
        "filtered_count": 0,
        "duplicate_count": 0,
        "errors": [],
    }

    for up in files:
        fname = up.filename or "untitled"
        try:
            content = await up.read()
            records = parse_uploaded_file(fname, content)
            if not records:
                overall["errors"].append(f"{fname}: कोई पठनीय पाठ नहीं मिला।")
                continue

            src_type = records[0].source_type
            res = ingest_records(
                records=records,
                source_name=fname,
                source_type=src_type,
                notes=f"{len(records)} कच्चे खंड पार्स किए गए",
            )
            overall["files_processed"].append(res)
            overall["total_raw_records"] += res["total_raw_records"]
            overall["created_total"] += res["created_total"]
            overall["padya_count"] += res["padya_count"]
            overall["gadya_count"] += res["gadya_count"]
            overall["filtered_count"] += res["filtered_count"]
            overall["duplicate_count"] += res["duplicate_count"]
        except Exception as exc:
            overall["errors"].append(f"{fname}: पार्स त्रुटि ({exc})")

    return overall


@app.post("/api/import/paste")
def api_import_paste(req: PasteImportRequest):
    if not req.text or not req.text.strip():
        raise HTTPException(status_code=400, detail="कृपया कुछ पाठ दर्ज करें।")
    rec = RawRecord(
        text=req.text,
        source_type=req.source_type,
        source_name=req.source_name,
        published_at=req.published_at,
        split_needed=req.auto_split,
    )
    return ingest_records(
        records=[rec],
        source_name=req.source_name,
        source_type=req.source_type,
        force_keep=req.force_keep,
    )


@app.post("/api/import/sample")
def api_import_sample():
    """Load curated 10-year sample Hindi Facebook archive (2016–2026)."""
    raw_bytes = json.dumps(SAMPLE_FACEBOOK_POSTS, ensure_ascii=False).encode("utf-8")
    records = parse_facebook_json(raw_bytes, "facebook_sample_2016_2026.json")
    return ingest_records(
        records=records,
        source_name="नमूना 10-वर्षीय फ़ेसबुक रिकॉर्ड (2016–2026)",
        source_type="facebook",
        notes="नमूना डेटासेट (कविता, ग़ज़ल, दोहा, कहानी, निबंध, मोज़ीबेक और फ़िल्टर किए गए अपडेट शामिल)",
    )


@app.post("/share-target")
async def api_share_target(
    title: Optional[str] = Form(None),
    text: Optional[str] = Form(None),
    url: Optional[str] = Form(None),
    files: List[UploadFile] = File(default=[]),
):
    """Android / PWA Web Share Target endpoint (receives files shared from WhatsApp/Files)."""
    imported = 0
    for up in files:
        if not up or not up.filename:
            continue
        try:
            content = await up.read()
            records = parse_uploaded_file(up.filename, content)
            if records:
                res = ingest_records(records=records, source_name=up.filename, source_type=records[0].source_type)
                imported += res["created_total"]
        except Exception:
            continue

    combined_text = "\n".join(x for x in [title, text, url] if x and x.strip()).strip()
    if combined_text and not files:
        rec = RawRecord(text=combined_text, source_type="paste", source_name="व्हाट्सएप / शेयर", split_needed=True)
        res = ingest_records(records=[rec], source_name="व्हाट्सएप / शेयर", source_type="paste")
        imported += res["created_total"]

    return RedirectResponse(url=f"/?shared={imported}", status_code=303)


class CommunitySubmitRequest(BaseModel):
    author_name: str
    author_contact: str = ""
    author_avatar: str = ""
    author_id: str = ""
    show_name: bool = True
    lang: str = "hi"
    title: str
    content: str
    genre: str = "गद्य"
    category: str = "डायरी / विचार"
    tags: List[str] = []
    images: List[str] = []
    published_at: Optional[str] = None


class ApproveRequest(BaseModel):
    approved: bool = True


class AppVersionUpdateRequest(BaseModel):
    version_code: Optional[int] = None
    version_name: Optional[str] = None
    release_notes: Optional[str] = None
    apk_url: Optional[str] = None
    web_url: Optional[str] = None
    force_update: Optional[bool] = None
    open_publishing: Optional[bool] = None


ADMIN_PIN = os.environ.get("SAHITYA_ADMIN_PIN", "2026")


def _verify_admin(pin: Optional[str]) -> None:
    if not pin or pin.strip() != ADMIN_PIN:
        raise HTTPException(status_code=403, detail="अमान्य एडमिन PIN।")


@app.get("/api/health")
def api_health():
    meta = get_app_version_meta()
    return {"ok": True, "version_code": meta["version_code"], "version_name": meta["version_name"]}


@app.get("/api/app/version")
def api_get_app_version():
    """Centralized update manifest checked by every installed APK and web app."""
    return get_app_version_meta()


@app.post("/api/app/version")
def api_set_app_version(req: AppVersionUpdateRequest, x_admin_pin: Optional[str] = Header(default=None)):
    """Admin-only: broadcast a new app update notice & link to all installed devices."""
    _verify_admin(x_admin_pin)
    return set_app_version_meta(req.model_dump(exclude_none=True))


class AdminProfileRequest(BaseModel):
    name: Optional[str] = None
    tagline: Optional[str] = None
    bio: Optional[str] = None
    links: Optional[List[Dict[str, str]]] = None


class AnnouncementRequest(BaseModel):
    title: str
    body: str
    tag: str = "सूचना"
    link: str = ""
    is_pinned: bool = False


class ContestCreateRequest(BaseModel):
    title: str
    theme: str = ""
    rules: str = ""
    genre: str = "दोनों"
    deadline: str = ""
    prize: str = ""


class ContestUpdateRequest(BaseModel):
    title: Optional[str] = None
    theme: Optional[str] = None
    rules: Optional[str] = None
    genre: Optional[str] = None
    deadline: Optional[str] = None
    prize: Optional[str] = None
    status: Optional[str] = None
    winner_note: Optional[str] = None


class ContestEntryRequest(BaseModel):
    author_name: str
    title: str
    content: str


@app.get("/api/admin/hub")
def api_get_admin_hub():
    """Public feed returning Editor Profile/Links, Announcements, and Contests."""
    return {
        "profile": get_admin_profile(),
        "announcements": list_announcements(),
        "contests": list_contests(),
    }


@app.post("/api/admin/profile")
def api_save_admin_profile(req: AdminProfileRequest, x_admin_pin: Optional[str] = Header(default=None)):
    _verify_admin(x_admin_pin)
    return set_admin_profile(req.model_dump(exclude_none=True))


@app.post("/api/admin/announcements")
def api_add_announcement(req: AnnouncementRequest, x_admin_pin: Optional[str] = Header(default=None)):
    _verify_admin(x_admin_pin)
    if not req.title.strip() or not req.body.strip():
        raise HTTPException(status_code=400, detail="शीर्षक और संदेश आवश्यक हैं।")
    return add_announcement(
        title=req.title, body=req.body, tag=req.tag, link=req.link, is_pinned=req.is_pinned
    )


@app.delete("/api/admin/announcements/{ann_id}")
def api_delete_announcement(ann_id: int, x_admin_pin: Optional[str] = Header(default=None)):
    _verify_admin(x_admin_pin)
    if not delete_announcement(ann_id):
        raise HTTPException(status_code=404, detail="घोषणा नहीं मिली।")
    return {"deleted": True}


@app.post("/api/admin/contests")
def api_add_contest(req: ContestCreateRequest, x_admin_pin: Optional[str] = Header(default=None)):
    _verify_admin(x_admin_pin)
    if not req.title.strip():
        raise HTTPException(status_code=400, detail="प्रतियोगिता का शीर्षक आवश्यक है।")
    return add_contest(
        title=req.title, theme=req.theme, rules=req.rules, genre=req.genre,
        deadline=req.deadline, prize=req.prize,
    )


@app.patch("/api/admin/contests/{contest_id}")
def api_update_contest(
    contest_id: int, req: ContestUpdateRequest, x_admin_pin: Optional[str] = Header(default=None)
):
    _verify_admin(x_admin_pin)
    updated = update_contest(contest_id, req.model_dump(exclude_none=True))
    if not updated:
        raise HTTPException(status_code=404, detail="प्रतियोगिता नहीं मिली।")
    return updated


@app.delete("/api/admin/contests/{contest_id}")
def api_delete_contest(contest_id: int, x_admin_pin: Optional[str] = Header(default=None)):
    _verify_admin(x_admin_pin)
    if not delete_contest(contest_id):
        raise HTTPException(status_code=404, detail="प्रतियोगिता नहीं मिली।")
    return {"deleted": True}


@app.post("/api/contests/{contest_id}/enter")
def api_enter_contest(contest_id: int, req: ContestEntryRequest):
    if not req.content.strip():
        raise HTTPException(status_code=400, detail="रचना का पाठ आवश्यक है।")
    return add_contest_entry(
        contest_id=contest_id, author_name=req.author_name, title=req.title, content=req.content
    )


@app.get("/api/contests/{contest_id}/entries")
def api_get_contest_entries(contest_id: int, x_admin_pin: Optional[str] = Header(default=None)):
    _verify_admin(x_admin_pin)
    return {"entries": list_contest_entries(contest_id)}


class LikeToggleRequest(BaseModel):
    delta: int = 1


class PostCommentRequest(BaseModel):
    author_name: str
    body: str


@app.get("/api/engagement")
def api_engagement_summary():
    return get_engagement_summary()


@app.get("/api/engagement/{post_key:path}")
def api_post_engagement(post_key: str):
    return get_post_engagement(post_key)


@app.post("/api/engagement/{post_key:path}/like")
def api_toggle_post_like(post_key: str, req: LikeToggleRequest):
    return {"post_key": post_key, "likes": toggle_post_like_db(post_key, req.delta)}


@app.post("/api/engagement/{post_key:path}/comments")
def api_add_post_comment(
    post_key: str, req: PostCommentRequest, x_admin_pin: Optional[str] = Header(default=None)
):
    if not req.body or not req.body.strip():
        raise HTTPException(status_code=400, detail="टिप्पणी आवश्यक है।")
    is_adm = bool(x_admin_pin and x_admin_pin.strip() == ADMIN_PIN)
    return add_post_comment_db(
        post_key=post_key, author_name=req.author_name, body=req.body, is_admin=is_adm
    )


@app.delete("/api/engagement/comments/{comment_id}")
def api_delete_post_comment(comment_id: int, x_admin_pin: Optional[str] = Header(default=None)):
    _verify_admin(x_admin_pin)
    if not delete_post_comment_db(comment_id):
        raise HTTPException(status_code=404, detail="टिप्पणी नहीं मिली।")
    return {"deleted": True}


@app.post("/api/community/submit")
def api_community_submit(req: CommunitySubmitRequest):
    """Any creative contributor can submit/publish their own creation."""
    if not req.content or not req.content.strip():
        raise HTTPException(status_code=400, detail="रचना का पाठ आवश्यक है।")
    meta = get_app_version_meta()
    auto_approve = bool(meta.get("open_publishing", True))
    created = insert_community_post(
        author_name=req.author_name,
        author_contact=req.author_contact,
        author_avatar=req.author_avatar,
        author_id=req.author_id,
        show_name=req.show_name,
        lang=req.lang,
        title=req.title,
        content=req.content,
        genre=req.genre,
        category=req.category,
        tags=req.tags,
        images=req.images,
        published_at=req.published_at,
        is_approved=auto_approve,
    )
    return {"saved": True, "published": auto_approve, "post": created}


@app.get("/api/community/showcase")
def api_community_showcase():
    """Public feed of approved creations contributed by all creative users."""
    return {"posts": list_community_posts(only_approved=True)}


@app.post("/api/community/posts/{post_id}/like")
def api_like_community(post_id: int):
    updated = like_community_post(post_id)
    if not updated:
        raise HTTPException(status_code=404, detail="रचना नहीं मिली।")
    return {"likes": updated["likes"], "id": post_id}


@app.post("/api/community/posts/{post_id}/approve")
def api_approve_community(
    post_id: int,
    req: ApproveRequest,
    x_admin_pin: Optional[str] = Header(default=None),
):
    _verify_admin(x_admin_pin)
    updated = approve_community_post(post_id, req.approved)
    if not updated:
        raise HTTPException(status_code=404, detail="रचना नहीं मिली।")
    return {"post": updated}


@app.get("/api/community/posts")
def api_list_community(x_admin_pin: Optional[str] = Header(default=None)):
    """Admin-only endpoint listing all reader/guest creations submitted across devices."""
    _verify_admin(x_admin_pin)
    return {"posts": list_community_posts(only_approved=False)}


@app.delete("/api/community/posts/{post_id}")
def api_delete_community(post_id: int, x_admin_pin: Optional[str] = Header(default=None)):
    _verify_admin(x_admin_pin)
    if not delete_community_post(post_id):
        raise HTTPException(status_code=404, detail="रचना नहीं मिली।")
    return {"deleted": True, "id": post_id}


# ---- v8.2: Install Telemetry, User Auth & Profiles, Admin Notifications & Direct Messages ----
class InstallTelemetryRequest(BaseModel):
    device_id: str = ""
    device_info: str = ""
    app_version: str = "8.2.0"
    lang: str = "hi"


class UserRegisterRequest(BaseModel):
    name: str
    location: str = ""
    contact: str
    pin: str
    show_name: bool = True
    lang: str = "hi"
    device_id: str = ""
    device_info: str = ""
    avatar: str = ""


class UserLoginRequest(BaseModel):
    contact: str
    pin: str
    device_id: str = ""
    device_info: str = ""


class UserUpdateRequest(BaseModel):
    name: Optional[str] = None
    location: Optional[str] = None
    show_name: Optional[bool] = None
    lang: Optional[str] = None
    avatar: Optional[str] = None


class DirectMessageRequest(BaseModel):
    user_id: str
    user_name: str
    user_contact: str = ""
    body: str


class DeviceCheckinRequest(BaseModel):
    device_id: str = ""
    device_info: str = ""
    app_version: str = ""
    lang: str = "hi"
    user_name: str = ""
    user_contact: str = ""
    user_location: str = ""


def _is_valid_contact(val: str) -> bool:
    import re
    s = (val or "").strip()
    if re.match(r"^[^\s@]+@[^\s@]+\.[^\s@]{2,}$", s):
        return True
    digits = re.sub(r"\D", "", s)
    return 10 <= len(digits) <= 15


@app.post("/api/telemetry/install")
def api_telemetry_install(req: InstallTelemetryRequest):
    return record_device_checkin(
        device_id=req.device_id,
        device_info=req.device_info,
        app_version=req.app_version,
        lang=req.lang,
    )


@app.post("/api/telemetry/checkin")
def api_telemetry_checkin(req: DeviceCheckinRequest):
    return record_device_checkin(
        device_id=req.device_id,
        device_info=req.device_info,
        app_version=req.app_version,
        lang=req.lang,
        user_name=req.user_name,
        user_contact=req.user_contact,
        user_location=req.user_location,
    )


class HeartbeatRequest(BaseModel):
    device_id: str = ""
    device_info: str = ""
    app_version: str = ""
    lang: str = "hi"
    user_name: str = ""
    user_contact: str = ""
    user_location: str = ""
    is_admin: bool = False


@app.post("/api/telemetry/heartbeat")
def api_telemetry_heartbeat(req: HeartbeatRequest):
    return record_device_heartbeat(
        device_id=req.device_id,
        device_info=req.device_info,
        app_version=req.app_version,
        lang=req.lang,
        user_name=req.user_name,
        user_contact=req.user_contact,
        user_location=req.user_location,
        is_admin=req.is_admin,
    )


class UserLeaveRequest(BaseModel):
    device_id: str = ""
    device_info: str = ""
    lang: str = "hi"
    user_name: str = ""
    user_contact: str = ""
    action: str = "leave"


@app.post("/api/telemetry/leave")
def api_telemetry_leave(req: UserLeaveRequest):
    return record_user_leave(
        device_id=req.device_id,
        device_info=req.device_info,
        lang=req.lang,
        user_name=req.user_name,
        user_contact=req.user_contact,
        action=req.action,
    )


@app.post("/api/users/register")
def api_user_register(req: UserRegisterRequest):
    if len(req.name.strip()) < 2:
        raise HTTPException(status_code=400, detail="कृपया अपना पूरा नाम दर्ज करें।")
    if len(req.location.strip()) < 2:
        raise HTTPException(status_code=400, detail="कृपया अपना स्थान (शहर / राज्य) दर्ज करें।")
    if not _is_valid_contact(req.contact):
        raise HTTPException(status_code=400, detail="कृपया मान्य ईमेल पता या 10 अंकों का मोबाइल नंबर दर्ज करें।")
    if len(req.pin.strip()) < 4:
        raise HTTPException(status_code=400, detail="कृपया कम से कम 4 अंकों का PIN दर्ज करें।")
    try:
        user = register_app_user(
            name=req.name,
            location=req.location,
            contact=req.contact,
            pin=req.pin,
            show_name=req.show_name,
            lang=req.lang,
            device_id=req.device_id,
            device_info=req.device_info,
            avatar=req.avatar,
        )
        return {"ok": True, "user": user}
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@app.post("/api/users/login")
def api_user_login(req: UserLoginRequest):
    if not req.contact.strip() or not req.pin.strip():
        raise HTTPException(status_code=400, detail="मोबाइल/ईमेल और PIN दर्ज करें।")
    user = login_app_user(contact=req.contact, pin=req.pin, device_info=req.device_info, device_id=req.device_id)
    if not user:
        raise HTTPException(status_code=401, detail="अमान्य मोबाइल/ईमेल या PIN।")
    return {"ok": True, "user": user}


@app.patch("/api/users/{user_id}")
def api_user_update(user_id: int, req: UserUpdateRequest):
    user = update_app_user_profile(user_id, req.model_dump(exclude_none=True))
    if not user:
        raise HTTPException(status_code=404, detail="उपयोगकर्ता नहीं मिला।")
    return {"ok": True, "user": user}


@app.get("/api/admin/users")
def api_admin_users(x_admin_pin: Optional[str] = Header(default=None)):
    _verify_admin(x_admin_pin)
    return {"users": list_app_users()}


class RecoveryRequestPayload(BaseModel):
    name: str
    location: str = ""
    contact_hint: str = ""
    note: str = ""
    device_info: str = ""
    lang: str = "hi"


class AdminResetPinPayload(BaseModel):
    user_id: Optional[int] = None
    contact: str = ""
    name: str = ""
    location: str = ""
    new_pin: str
    lang: str = "hi"


@app.post("/api/users/recovery-request")
def api_user_recovery_request(req: RecoveryRequestPayload):
    if len(req.name.strip()) < 2:
        raise HTTPException(status_code=400, detail="कृपया अपना नाम दर्ज करें।")
    rec = create_recovery_request(
        name=req.name,
        location=req.location,
        contact_hint=req.contact_hint,
        note=req.note,
        device_info=req.device_info,
        lang=req.lang,
    )
    return {"ok": True, "request": rec}


@app.get("/api/admin/recovery-requests")
def api_admin_recovery_requests(x_admin_pin: Optional[str] = Header(default=None)):
    _verify_admin(x_admin_pin)
    return {"requests": list_recovery_requests()}


@app.post("/api/admin/recovery-requests/{req_id}/resolve")
def api_admin_resolve_recovery(req_id: int, x_admin_pin: Optional[str] = Header(default=None)):
    _verify_admin(x_admin_pin)
    row = resolve_recovery_request(req_id)
    if not row:
        raise HTTPException(status_code=404, detail="अनुरोध नहीं मिला।")
    return {"ok": True, "request": row}


@app.post("/api/admin/users/reset-pin")
def api_admin_reset_pin(req: AdminResetPinPayload, x_admin_pin: Optional[str] = Header(default=None)):
    _verify_admin(x_admin_pin)
    try:
        return admin_reset_user_pin(
            user_id=req.user_id,
            contact=req.contact,
            name=req.name,
            location=req.location,
            new_pin=req.new_pin,
            lang=req.lang,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/admin/ledger")
def api_admin_ledger(x_admin_pin: Optional[str] = Header(default=None)):
    """Strictly read-only permanent install / registration / uninstall ledger (never cleared!)."""
    _verify_admin(x_admin_pin)
    return get_device_ledger_summary()


@app.get("/api/admin/events")
def api_admin_events(x_admin_pin: Optional[str] = Header(default=None)):
    _verify_admin(x_admin_pin)
    return list_admin_events()


@app.post("/api/admin/events/read")
def api_admin_events_read(x_admin_pin: Optional[str] = Header(default=None)):
    _verify_admin(x_admin_pin)
    mark_admin_events_read()
    return {"ok": True}


@app.delete("/api/admin/users/{user_id}")
def api_admin_delete_user(user_id: int, x_admin_pin: Optional[str] = Header(default=None)):
    _verify_admin(x_admin_pin)
    if not delete_app_user(user_id):
        raise HTTPException(status_code=404, detail="उपयोगकर्ता नहीं मिला।")
    return {"deleted": True, "id": user_id}


@app.delete("/api/admin/events/{event_id}")
def api_admin_delete_event(event_id: int, x_admin_pin: Optional[str] = Header(default=None)):
    _verify_admin(x_admin_pin)
    if not delete_admin_event(event_id):
        raise HTTPException(status_code=404, detail="सूचना नहीं मिली।")
    return {"deleted": True, "id": event_id}


@app.post("/api/admin/events/clear")
def api_admin_clear_events(x_admin_pin: Optional[str] = Header(default=None)):
    _verify_admin(x_admin_pin)
    removed = clear_admin_events()
    return {"ok": True, "removed": removed}


@app.post("/api/messages")
def api_send_message(req: DirectMessageRequest):
    if not req.body.strip():
        raise HTTPException(status_code=400, detail="कृपया संदेश लिखें।")
    msg = add_direct_message(
        user_id=req.user_id,
        user_name=req.user_name,
        user_contact=req.user_contact,
        sender_role="user",
        body=req.body,
    )
    return {"ok": True, "message": msg}


@app.get("/api/messages/{user_id}")
def api_get_user_messages(user_id: str):
    return {"messages": list_direct_messages_for_user(user_id)}


@app.get("/api/admin/messages")
def api_admin_all_messages(x_admin_pin: Optional[str] = Header(default=None)):
    _verify_admin(x_admin_pin)
    return {"messages": list_all_direct_messages()}


@app.post("/api/admin/messages/reply")
def api_admin_reply_message(req: DirectMessageRequest, x_admin_pin: Optional[str] = Header(default=None)):
    _verify_admin(x_admin_pin)
    if not req.body.strip():
        raise HTTPException(status_code=400, detail="कृपया उत्तर लिखें।")
    msg = add_direct_message(
        user_id=req.user_id,
        user_name="एडमिन (सुधांशु श्रीवास्तव)",
        user_contact=req.user_contact,
        sender_role="admin",
        body=req.body,
    )
    return {"ok": True, "message": msg}


@app.get("/api/public/admin-posts")
def api_public_admin_posts():
    """Read-only feed of Admin's original published works for guests."""
    res = list_posts(include_filtered=False, sort="newest", limit=2000)
    return {
        "author": "सुधांशु श्रीवास्तव",
        "read_only": True,
        "count": res["total"],
        "posts": res["posts"],
    }


@app.post("/api/reset")
def api_reset():
    clear_all_data()
    return {"reset": True}


# ---------------------------------------------------------------------------
# Export Routes
# ---------------------------------------------------------------------------

def _get_export_posts(genre: Optional[str], category: Optional[str], year: Optional[int], starred: Optional[bool]):
    res = list_posts(
        genre=genre,
        category=category,
        year=year,
        starred=starred,
        include_filtered=False,
        sort="oldest",
        limit=2000,
    )
    return res["posts"]


@app.get("/api/export/markdown-zip")
def api_export_md_zip(
    genre: Optional[str] = Query(None),
    category: Optional[str] = Query(None),
    year: Optional[int] = Query(None),
    starred: Optional[bool] = Query(None),
):
    posts = _get_export_posts(genre, category, year, starred)
    zip_bytes = build_markdown_zip(posts)
    return Response(
        content=zip_bytes,
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="sahitya-sangrah-markdown.zip"'},
    )


@app.get("/api/export/json")
def api_export_json(
    genre: Optional[str] = Query(None),
    category: Optional[str] = Query(None),
    year: Optional[int] = Query(None),
    starred: Optional[bool] = Query(None),
):
    posts = _get_export_posts(genre, category, year, starred)
    payload = json.dumps(
        {"app": "साहित्य-संग्रह", "count": len(posts), "posts": posts},
        ensure_ascii=False,
        indent=2,
    )
    return Response(
        content=payload.encode("utf-8"),
        media_type="application/json; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="sahitya-sangrah-backup.json"'},
    )


@app.get("/api/export/ebook", response_class=HTMLResponse)
def api_export_ebook(
    title: str = Query("साहित्य-संग्रह"),
    genre: Optional[str] = Query(None),
    category: Optional[str] = Query(None),
    year: Optional[int] = Query(None),
    starred: Optional[bool] = Query(None),
):
    posts = _get_export_posts(genre, category, year, starred)
    return HTMLResponse(content=build_ebook_html(posts, book_title=title))


# ---------------------------------------------------------------------------
# Serve Frontend
# ---------------------------------------------------------------------------

os.makedirs(FRONTEND_DIR, exist_ok=True)
app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")
