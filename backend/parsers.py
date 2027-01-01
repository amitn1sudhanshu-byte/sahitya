"""
Multi-format Bulk Document & Archive Parser for Sahitya Sangrah (साहित्य-संग्रह).

Supports:
- Facebook JSON exports (your_posts_1.json, posts_1.json, etc.) with automatic UTF-8 mojibake fix
- Facebook HTML exports (your_posts_1.html)
- PDF files (.pdf) via pypdf
- Word documents (.docx via python-docx, .doc via catdoc)
- Plain text / Markdown / CSV (.txt, .md, .csv)
- Images (.jpg, .jpeg, .png, .webp, .bmp, .tiff) via Tesseract OCR (hin+eng)
- Bulk ZIP archives (.zip) containing any combination of the above!
"""

from __future__ import annotations

import csv
import io
import json
import os
import re
import subprocess
import tempfile
import uuid
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import List, Optional

from bs4 import BeautifulSoup
from PIL import Image, ImageEnhance, ImageOps
import pypdf
import docx
try:
    import pytesseract
except ImportError:
    pytesseract = None

from .classifier import fix_facebook_mojibake, normalize_whitespace, split_bulk_document
from .database import UPLOAD_DIR, ensure_dirs


@dataclass
class RawRecord:
    text: str
    source_type: str       # 'facebook' | 'pdf' | 'doc' | 'image' | 'text' | 'paste'
    source_name: str
    published_at: Optional[str] = None
    media_path: Optional[str] = None
    split_needed: bool = False


IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tiff", ".tif"}
TEXT_EXTS = {".txt", ".md", ".markdown", ".text"}


def _timestamp_to_iso(ts) -> Optional[str]:
    if ts is None:
        return None
    try:
        val = float(ts)
        if val > 1e12:
            val /= 1000.0
        dt = datetime.fromtimestamp(val, tz=timezone.utc)
        return dt.strftime("%Y-%m-%d")
    except (ValueError, TypeError, OSError):
        return None


def _parse_date_string(s: str) -> Optional[str]:
    if not s:
        return None
    s = s.strip()
    # Try ISO directly
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        return m.group(0)
    # Try DD/MM/YYYY or DD-MM-YYYY
    m = re.search(r"(\d{1,2})[/\-](\d{1,2})[/\-](\d{4})", s)
    if m:
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 1 <= mo <= 12 and 1 <= d <= 31:
            return f"{y:04d}-{mo:02d}-{d:02d}"
    # Common Facebook HTML format: "Mar 14, 2021 7:35:00 pm" or "14 March 2021"
    for fmt in (
        "%b %d, %Y %I:%M:%S %p",
        "%b %d, %Y, %I:%M %p",
        "%B %d, %Y %I:%M:%S %p",
        "%B %d, %Y %I:%M %p",
        "%d %b %Y %I:%M:%S %p",
        "%d %b %Y %I:%M %p",
        "%d %B %Y %I:%M:%S %p",
        "%d %B %Y %I:%M %p",
        "%d %b %Y %H:%M:%S",
        "%d %b %Y %H:%M",
        "%b %d, %Y",
        "%B %d, %Y",
        "%d %b, %Y",
        "%d %B, %Y",
        "%d %b %Y",
        "%d %B %Y",
    ):
        try:
            dt = datetime.strptime(re.sub(r"\s+", " ", s), fmt)
            return dt.strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def parse_facebook_json(content_bytes: bytes, source_name: str) -> List[RawRecord]:
    """Parse Meta/Facebook JSON post archives and recover Devanagari mojibake."""
    text_raw = content_bytes.decode("utf-8", errors="replace")
    data = json.loads(text_raw)

    items = []
    if isinstance(data, list):
        items = data
    elif isinstance(data, dict):
        # Some exports wrap posts in keys like "posts_v2", "status_updates_v2", "wall_posts", "data"
        for key in ("posts_v2", "posts", "status_updates_v2", "wall_posts", "notes_v2", "articles", "records"):
            if key in data and isinstance(data[key], list):
                items = data[key]
                break
        if not items:
            items = [data]

    records: List[RawRecord] = []
    for entry in items:
        if not isinstance(entry, dict):
            continue

        pub_date = _timestamp_to_iso(entry.get("timestamp")) or _parse_date_string(
            str(entry.get("published_at") or entry.get("date") or entry.get("created_time") or "")
        )

        # Gather post body from Meta's nested structure
        texts: List[str] = []

        # Standard Meta export: entry["data"] = [{"post": "..."}, {"update_timestamp": ...}]
        if isinstance(entry.get("data"), list):
            for d in entry["data"]:
                if isinstance(d, dict):
                    for field_key in ("post", "text", "description", "comment", "note"):
                        if d.get(field_key) and isinstance(d[field_key], str):
                            texts.append(fix_facebook_mojibake(d[field_key]))

        # Flat / Graph API style: message, story, body, text, content
        for field_key in ("message", "text", "content", "body", "post", "note"):
            if entry.get(field_key) and isinstance(entry[field_key], str):
                texts.append(fix_facebook_mojibake(entry[field_key]))

        # Facebook Notes export (title + text)
        fb_title = fix_facebook_mojibake(str(entry.get("title") or ""))

        # Attachments (external links, photo captions, memories)
        attachment_texts: List[str] = []
        if isinstance(entry.get("attachments"), list):
            for att in entry["attachments"]:
                if not isinstance(att, dict):
                    continue
                for sub in att.get("data", []) if isinstance(att.get("data"), list) else []:
                    if not isinstance(sub, dict):
                        continue
                    for nested_key in ("media", "external_context"):
                        nested = sub.get(nested_key)
                        if isinstance(nested, dict):
                            desc = nested.get("description") or nested.get("name") or nested.get("url")
                            if desc and isinstance(desc, str):
                                attachment_texts.append(fix_facebook_mojibake(desc))

        body = "\n\n".join(t.strip() for t in texts if t.strip()).strip()
        if not body and attachment_texts:
            # Avoid turning raw URLs into giant posts, keep captions if present
            body = "\n".join(t.strip() for t in attachment_texts if t.strip())
        if not body and fb_title:
            body = fb_title
        elif fb_title and body and "updated his" not in fb_title.lower() and "shared a" not in fb_title.lower() and "wrote a note" not in fb_title.lower():
            # Include meaningful title (e.g., Facebook Notes title)
            if len(fb_title) < 90 and fb_title not in body[:120]:
                body = f"# {fb_title}\n\n{body}"

        if body:
            records.append(
                RawRecord(
                    text=normalize_whitespace(body),
                    source_type="facebook",
                    source_name=source_name,
                    published_at=pub_date,
                    split_needed=False,
                )
            )
    return records


def parse_facebook_html(content_bytes: bytes, source_name: str) -> List[RawRecord]:
    """Parse Meta/Facebook HTML exports (your_posts_1.html) with BeautifulSoup."""
    html = content_bytes.decode("utf-8", errors="replace")
    soup = BeautifulSoup(html, "html.parser")
    records: List[RawRecord] = []

    # Meta's newer HTML exports use <section class="_a6-g"> or <div class="pam _3-95">
    containers = soup.select("section._a6-g, div.pam._3-95, div._a6-g, article")
    if not containers:
        # Fallback: split by <hr> or paragraphs
        plain = soup.get_text("\n")
        return [
            RawRecord(
                text=chunk,
                source_type="facebook",
                source_name=source_name,
                split_needed=False,
            )
            for chunk in split_bulk_document(plain)
        ]

    for block in containers:
        # Extract date footer if present
        date_node = block.select_one("footer, div._3-94, div._a72d, time")
        pub_date = _parse_date_string(date_node.get_text(" ", strip=True)) if date_node else None

        # Extract main text body excluding footer & header system titles
        body_node = block.select_one("div._2pin, div._a6-p, div._2let, p")
        if body_node:
            # Preserve <br> as newlines for poetry without duplicating newlines
            for br in body_node.find_all("br"):
                br.replace_with("\n")
            for p_tag in body_node.find_all("p"):
                p_tag.append("\n\n")
            text = body_node.get_text("", strip=False)
        else:
            for br in block.find_all("br"):
                br.replace_with("\n")
            text = block.get_text("", strip=False)

        text = normalize_whitespace(fix_facebook_mojibake(text))
        if text and len(text) >= 6:
            records.append(
                RawRecord(
                    text=text,
                    source_type="facebook",
                    source_name=source_name,
                    published_at=pub_date,
                    split_needed=False,
                )
            )
    return records


def parse_pdf(content_bytes: bytes, source_name: str) -> List[RawRecord]:
    """Extract text from PDF files and split into individual literary works."""
    reader = pypdf.PdfReader(io.BytesIO(content_bytes))
    pages_text: List[str] = []
    for page in reader.pages:
        try:
            extracted = page.extract_text() or ""
            if extracted.strip():
                pages_text.append(extracted.strip())
        except Exception:
            continue

    if not pages_text:
        return []

    combined = "\n\n---\n\n".join(pages_text)
    chunks = split_bulk_document(combined)
    return [
        RawRecord(
            text=chunk,
            source_type="pdf",
            source_name=source_name,
            split_needed=False,
        )
        for chunk in chunks
    ]


_DOCX_DATE_HEADER_RE = re.compile(
    r"^(?:post\s*#?\s*\d+|पोस्ट\s*#?\s*[0-9०-९]+|posted\s+on|date|दिनांक|तारीख)?\s*[:\-–—]?\s*"
    r"(?:\d{4}-\d{2}-\d{2}|\d{1,2}\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec|january|february|march|april|june|july|august|september|october|november|december)[a-z]*,?\s+\d{4}|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\s+\d{1,2},?\s+\d{4}|\d{1,2}[/\-]\d{1,2}[/\-]\d{4})"
    r"(?:\s+[\d:]+\s*(?:am|pm|ist|utc)?)?\s*$",
    re.IGNORECASE,
)

_DOCX_DIVIDER_RE = re.compile(r"^[\s\-_=*~•✦❖━─═]{3,}$")


def _para_has_bottom_border(para) -> bool:
    pPr = para._p.find("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}pPr")
    if pPr is None:
        return False
    pBdr = pPr.find("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}pBdr")
    if pBdr is None:
        return False
    return pBdr.find("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}bottom") is not None


def _is_para_bold_header(para, txt: str) -> bool:
    if len(txt) > 90 or len(txt) < 3:
        return False
    runs = [r for r in para.runs if r.text.strip()]
    if not runs:
        return False
    return all(bool(r.bold) for r in runs)


_FB_MENTION_RE = re.compile(r"@\[\d+:\d+:([^\]]+)\]")

_SKIP_ACTION_KEYWORDS = (
    "shared a link",
    "shared a post",
    "shared a reel",
    "shared a memory",
    "shared a photo",
    "shared a video",
    "shared a page",
    "answers",
    "whoisnear",
    "is feeling",
    "was with ",
    "wrote on ",
    "updated his profile picture",
    "updated his cover photo",
    "changed his profile picture",
    "checked in",
    "added a life event",
    "started a poll",
    "created an event",
    "went live",
)


def _clean_fb_text(text: str) -> str:
    text = fix_facebook_mojibake(text)
    text = _FB_MENTION_RE.sub(r"@\1", text)
    return normalize_whitespace(text)


def _parse_structured_fb_readable_docx(doc, source_name: str) -> Optional[List[RawRecord]]:
    """
    Parse structured Hindi 'Facebook Posts — Readable Text Export' DOCX files:
      Heading 2: '1. Author Name updated his status.'
      तारीख: 21-06-2026 06:07 PM
      पोस्ट टेक्स्ट:
      <original text>
      लिंक: / मीडिया फ़ाइल पथ:
      ——————————————————————————————
    """
    probe_text = "\n".join(p.text.strip() for p in doc.paragraphs[:40])
    if "तारीख:" not in probe_text or (
        "पोस्ट टेक्स्ट:" not in probe_text and "लिंक:" not in probe_text and "मीडिया फ़ाइल पथ:" not in probe_text
    ):
        return None

    entries: List[dict] = []
    cur: Optional[dict] = None
    mode: Optional[str] = None

    for para in doc.paragraphs:
        raw_t = para.text
        t = raw_t.strip()
        if not t:
            if cur and mode == "text" and cur["text"] and cur["text"][-1] != "":
                cur["text"].append("")
            continue
        if _DOCX_DIVIDER_RE.match(t) or set(t) <= {"—", "-", "_", "=", "─", "━"}:
            if cur:
                entries.append(cur)
            cur = None
            mode = None
            continue
        style_name = (para.style.name or "") if para.style else ""
        if style_name == "Heading 2":
            if cur:
                entries.append(cur)
            cur = {"header": t, "date": None, "text": [], "links": [], "media": []}
            mode = None
            continue
        if cur is None:
            continue
        if t.startswith("तारीख:") or t.startswith("दिनांक:"):
            raw_d = t.split(":", 1)[1].strip()
            cur["date"] = _parse_date_string(raw_d)
            mode = None
        elif t in ("पोस्ट टेक्स्ट:", "टेक्स्ट:", "Post Text:"):
            mode = "text"
        elif t in ("लिंक:", "Link:", "URL:"):
            mode = "link"
        elif t in ("मीडिया फ़ाइल पथ:", "मीडिया:", "Media:"):
            mode = "media"
        elif mode == "text":
            cur["text"].append(raw_t.rstrip())
        elif mode == "link":
            cur["links"].append(t)
        elif mode == "media":
            cur["media"].append(t)

    if cur:
        entries.append(cur)

    if len(entries) < 2:
        return None

    records: List[RawRecord] = []
    for e in entries:
        header_low = e["header"].lower()
        body = _clean_fb_text("\n".join(e["text"]))
        has_link = bool(e["links"])
        is_action_noise = any(kw in header_low for kw in _SKIP_ACTION_KEYWORDS)
        is_reshare_action = any(
            kw in header_low for kw in ("shared a post", "shared a link", "shared a reel", "shared a memory", "shared a photo", "shared a video")
        )
        # Keep genuine status/photo/video/original posts; tag non-original/link actions cleanly
        if is_action_noise:
            if not body:
                if has_link:
                    records.append(RawRecord(
                        text=e["links"][0],
                        source_type="facebook",
                        source_name=source_name,
                        published_at=e["date"],
                    ))
                else:
                    # Sticker / empty share / quiz app -> represent briefly so it lands in फ़िल्टर
                    clean_hdr = re.sub(r"^\d+\.\s*", "", fix_facebook_mojibake(e["header"])).strip()
                    records.append(RawRecord(
                        text=clean_hdr,
                        source_type="facebook",
                        source_name=source_name,
                        published_at=e["date"],
                    ))
            elif is_reshare_action:
                # Explicitly tag shared posts/links so classifier places them in फ़िल्टर
                link_suffix = f"\n{e['links'][0]}" if has_link else ""
                if "यह मेरी पोस्ट नही है" in body or "यह मेरी पोस्ट नहीं है" in body or "फैला दो" in body or len(body.split()) < 38:
                    records.append(RawRecord(
                        text=f"shared a post: {body}{link_suffix}",
                        source_type="facebook",
                        source_name=source_name,
                        published_at=e["date"],
                    ))
                else:
                    records.append(RawRecord(
                        text=body,
                        source_type="facebook",
                        source_name=source_name,
                        published_at=e["date"],
                    ))
            elif "wrote on " in header_low or "was with " in header_low or "is feeling " in header_low:
                # Only promote to original archive if it's genuinely substantial writing (>= 35 words)
                if len(body.split()) >= 35:
                    records.append(RawRecord(text=body, source_type="facebook", source_name=source_name, published_at=e["date"]))
                else:
                    clean_hdr = re.sub(r"^\d+\.\s*", "", fix_facebook_mojibake(e["header"])).strip()
                    records.append(RawRecord(
                        text=f"{clean_hdr} — {body}" if len(body.split()) <= 18 else body,
                        source_type="facebook",
                        source_name=source_name,
                        published_at=e["date"],
                    ))
            else:
                records.append(RawRecord(text=body, source_type="facebook", source_name=source_name, published_at=e["date"]))
        else:
            # Pure original post (updated his status, added a new photo with caption, etc.)
            if body:
                records.append(RawRecord(
                    text=body,
                    source_type="facebook",
                    source_name=source_name,
                    published_at=e["date"],
                ))
            elif has_link:
                records.append(RawRecord(
                    text=e["links"][0],
                    source_type="facebook",
                    source_name=source_name,
                    published_at=e["date"],
                ))

    return records


def parse_docx(content_bytes: bytes, source_name: str) -> List[RawRecord]:
    """
    Extract individual works from DOCX files — including converted readable
    Facebook archives like `facebook_posts_readable.docx`.
    Splits on Heading styles, horizontal lines/borders, `Post #N`, bold/standalone
    date headers, and preserves each post's date!
    """
    doc = docx.Document(io.BytesIO(content_bytes))

    # 1. Try specialized structured Facebook Readable Export parser first
    structured = _parse_structured_fb_readable_docx(doc, source_name)
    if structured is not None:
        return structured

    is_fb_docx = "facebook" in source_name.lower() or "fb_" in source_name.lower() or "posts" in source_name.lower()
    src_type = "facebook" if is_fb_docx else "doc"

    # 2. General DOCX fallback: group paragraphs into dated post blocks
    blocks: List[tuple[Optional[str], List[str]]] = []
    current_date: Optional[str] = None
    current_lines: List[str] = []

    def _flush() -> None:
        nonlocal current_lines
        joined = normalize_whitespace("\n".join(current_lines))
        if joined and len(joined) >= 6:
            blocks.append((current_date, current_lines[:]))
        current_lines = []

    for para in doc.paragraphs:
        raw_txt = _clean_fb_text(para.text)
        txt = raw_txt.strip()
        style_name = (para.style.name or "").lower() if para.style else ""
        has_border = _para_has_bottom_border(para)

        if not txt:
            if current_lines and current_lines[-1] != "":
                current_lines.append("")
            if has_border and current_lines:
                _flush()
                current_date = None
            continue

        # Explicit visual divider line (---, ━━━, ===, ***)
        if _DOCX_DIVIDER_RE.match(txt):
            _flush()
            current_date = None
            continue

        # Standalone date / Facebook post header line (e.g., "14 May 2021 7:35 pm" or "Post 12 - 2020-04-08")
        if _DOCX_DATE_HEADER_RE.match(txt) or (
            re.match(r"^(?:post|पोस्ट)\s*#?\s*[\d०-९]+(?:\s*[\|\-–—:]|$)", txt, re.I) and len(txt) <= 85
        ):
            _flush()
            current_date = _parse_date_string(txt)
            is_fb_docx = True
            src_type = "facebook"
            continue

        # Heading style -> likely a new work/date section
        if "heading" in style_name or "title" in style_name:
            extracted_d = _parse_date_string(txt)
            if extracted_d and len(txt) <= 45:
                _flush()
                current_date = extracted_d
                continue
            if current_lines:
                _flush()
            current_lines.append(f"# {txt}")
            if has_border:
                _flush()
            continue

        # Inline metadata line like "Date: 12 Mar 2022" or "दिनांक: 2021-07-04"
        if re.match(r"^(?:date|posted on|timestamp|दिनांक|तारीख)\s*[:\-–]\s*", txt, re.I) and len(txt) <= 65:
            extracted_d = _parse_date_string(txt)
            if extracted_d:
                if current_lines and len("\n".join(current_lines).strip()) >= 20:
                    _flush()
                current_date = extracted_d
                continue

        # Bold short standalone title after previous content
        if _is_para_bold_header(para, txt):
            d_in_bold = _parse_date_string(txt)
            if d_in_bold and len(txt) <= 40:
                _flush()
                current_date = d_in_bold
                is_fb_docx = True
                src_type = "facebook"
                continue

        current_lines.append(txt)
        if has_border and len("\n".join(current_lines).strip()) >= 25:
            _flush()
            current_date = None

    _flush()

    records: List[RawRecord] = []
    for block_date, blines in blocks:
        block_text = normalize_whitespace("\n".join(blines))
        if not block_text:
            continue
        if len(blocks) == 1:
            chunks = split_bulk_document(block_text)
            for ch in chunks:
                records.append(RawRecord(text=ch, source_type=src_type, source_name=source_name, published_at=block_date))
        else:
            records.append(
                RawRecord(
                    text=block_text,
                    source_type=src_type,
                    source_name=source_name,
                    published_at=block_date,
                )
            )
    return records


def parse_doc_legacy(content_bytes: bytes, source_name: str) -> List[RawRecord]:
    """Extract text from legacy binary .doc files via catdoc."""
    with tempfile.NamedTemporaryFile(suffix=".doc", delete=False) as tmp:
        tmp.write(content_bytes)
        tmp_path = tmp.name
    try:
        res = subprocess.run(
            ["catdoc", "-w", tmp_path],
            capture_output=True,
            text=True,
            timeout=30,
        )
        text = res.stdout if res.returncode == 0 else ""
    except Exception:
        text = ""
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass

    if not text.strip():
        return []
    chunks = split_bulk_document(text)
    return [
        RawRecord(
            text=chunk,
            source_type="doc",
            source_name=source_name,
            split_needed=False,
        )
        for chunk in chunks
    ]


def parse_plain_text(content_bytes: bytes, source_name: str) -> List[RawRecord]:
    text = content_bytes.decode("utf-8", errors="replace")
    text = fix_facebook_mojibake(text)
    chunks = split_bulk_document(text)
    return [
        RawRecord(
            text=chunk,
            source_type="text",
            source_name=source_name,
            split_needed=False,
        )
        for chunk in chunks
    ]


def parse_csv(content_bytes: bytes, source_name: str) -> List[RawRecord]:
    text = content_bytes.decode("utf-8", errors="replace")
    reader = csv.DictReader(io.StringIO(text))
    records: List[RawRecord] = []
    for row in reader:
        body = ""
        for k in ("content", "text", "post", "message", "body", "रचना", "पाठ"):
            if row.get(k):
                body = row[k]
                break
        if not body and row:
            # Longest cell
            body = max(row.values(), key=lambda v: len(str(v or "")), default="")
        title = row.get("title") or row.get("शीर्षक") or ""
        pub = _parse_date_string(row.get("date") or row.get("published_at") or row.get("दिनांक") or "")
        body = normalize_whitespace(fix_facebook_mojibake(str(body or "")))
        if body:
            if title:
                body = f"# {title.strip()}\n\n{body}"
            records.append(
                RawRecord(
                    text=body,
                    source_type="facebook" if "facebook" in source_name.lower() else "text",
                    source_name=source_name,
                    published_at=pub,
                )
            )
    return records


def parse_image_ocr(content_bytes: bytes, source_name: str) -> List[RawRecord]:
    """
    Save image for side-by-side preview and run Tesseract OCR with Hindi + English.
    Preprocesses image (grayscale + contrast boost) for better Devanagari recognition.
    """
    ensure_dirs()
    ext = os.path.splitext(source_name)[1].lower() or ".png"
    safe_ext = ext if ext in IMAGE_EXTS else ".png"
    saved_name = f"{uuid.uuid4().hex}{safe_ext}"
    saved_path = os.path.join(UPLOAD_DIR, saved_name)

    with open(saved_path, "wb") as f:
        f.write(content_bytes)

    extracted = ""
    try:
        img = Image.open(io.BytesIO(content_bytes))
        # Upscale small images for crisper OCR
        if img.width < 1200:
            scale = min(2.5, 1400 / max(img.width, 1))
            img = img.resize((int(img.width * scale), int(img.height * scale)), Image.Resampling.LANCZOS)
        gray = ImageOps.grayscale(img)
        enhanced = ImageEnhance.Contrast(gray).enhance(1.6)
        extracted = pytesseract.image_to_string(enhanced, lang="hin+eng", config="--psm 6")
    except Exception:
        try:
            img = Image.open(io.BytesIO(content_bytes))
            extracted = pytesseract.image_to_string(img, lang="eng")
        except Exception:
            extracted = ""

    extracted = normalize_whitespace(extracted)
    if not extracted:
        extracted = f"[छवि से स्वचालित टेक्स्ट नहीं पढ़ा जा सका — {source_name}। आप दाईं ओर छवि देखकर रचना यहाँ टाइप कर सकते हैं।]"

    return [
        RawRecord(
            text=extracted,
            source_type="image",
            source_name=source_name,
            media_path=f"/uploads/{saved_name}",
            split_needed=False,
        )
    ]


def parse_uploaded_file(filename: str, content_bytes: bytes) -> List[RawRecord]:
    """Route any uploaded file or bulk ZIP archive to the right parser."""
    ext = os.path.splitext(filename)[1].lower()

    if ext == ".zip":
        records: List[RawRecord] = []
        with zipfile.ZipFile(io.BytesIO(content_bytes)) as zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                inner_name = info.filename
                if os.path.basename(inner_name).startswith(".") or "__MACOSX" in inner_name:
                    continue
                inner_ext = os.path.splitext(inner_name)[1].lower()
                if inner_ext in (
                    {".json", ".html", ".htm", ".pdf", ".docx", ".doc", ".csv"}
                    | IMAGE_EXTS
                    | TEXT_EXTS
                ):
                    try:
                        inner_bytes = zf.read(info)
                        records.extend(parse_uploaded_file(os.path.basename(inner_name), inner_bytes))
                    except Exception:
                        continue
        return records

    if ext == ".json":
        return parse_facebook_json(content_bytes, filename)
    if ext in (".html", ".htm"):
        return parse_facebook_html(content_bytes, filename)
    if ext == ".pdf":
        return parse_pdf(content_bytes, filename)
    if ext == ".docx":
        return parse_docx(content_bytes, filename)
    if ext == ".doc":
        return parse_doc_legacy(content_bytes, filename)
    if ext == ".csv":
        return parse_csv(content_bytes, filename)
    if ext in IMAGE_EXTS:
        return parse_image_ocr(content_bytes, filename)
    if ext in TEXT_EXTS or not ext:
        return parse_plain_text(content_bytes, filename)

    # Fallback: attempt UTF-8 text decode
    return parse_plain_text(content_bytes, filename)
