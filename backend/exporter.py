"""
Exporters for Sahitya Sangrah (साहित्य-संग्रह).
Generates folder-organized Markdown ZIP bundles, JSON backups, and
beautiful printable literary E-Book HTML ready for PDF printing.
"""

from __future__ import annotations

import html
import io
import json
import re
import zipfile
from typing import Any, Dict, List


def _safe_slug(name: str, fallback: str = "kriti") -> str:
    cleaned = re.sub(r'[\\/:*?"<>|]+', "", name).strip()
    cleaned = re.sub(r"\s+", "-", cleaned)[:60]
    return cleaned or fallback


def build_markdown_zip(posts: List[Dict[str, Any]]) -> bytes:
    """Create a ZIP organized into folders: पद्य/कविता/, गद्य/कहानी/, etc."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        index_lines = [
            "# साहित्य-संग्रह — अनुक्रमणिका\n",
            f"कुल संकलित कृतियाँ: **{len(posts)}**\n",
        ]
        by_group: Dict[str, List[Dict[str, Any]]] = {}
        for p in posts:
            grp = f"{p['genre']} / {p['category']}"
            by_group.setdefault(grp, []).append(p)

        for grp, items in sorted(by_group.items()):
            index_lines.append(f"\n## {grp} ({len(items)})\n")
            for p in items:
                genre_dir = _safe_slug(p["genre"], "other")
                cat_dir = _safe_slug(p["category"], "misc")
                file_slug = f"{p.get('year') or '0000'}-{p['id']}-{_safe_slug(p['title'])}.md"
                rel_path = f"{genre_dir}/{cat_dir}/{file_slug}"

                tags_str = ", ".join(f"#{t}" for t in p.get("tags", []))
                frontmatter = [
                    "---",
                    f'title: "{p["title"].replace(chr(34), "")}"',
                    f'genre: "{p["genre"]}"',
                    f'category: "{p["category"]}"',
                    f'date: "{p.get("published_at") or ""}"',
                    f'source: "{p.get("source_name") or p.get("source_type")}"',
                    f'tags: [{", ".join(json.dumps(t, ensure_ascii=False) for t in p.get("tags", []))}]',
                    "---\n",
                ]
                body_md = "\n".join(frontmatter) + f"# {p['title']}\n\n{p['content']}\n"
                if tags_str:
                    body_md += f"\n---\n*{tags_str}*\n"
                zf.writestr(rel_path, body_md.encode("utf-8"))
                index_lines.append(f"- [{p['title']}]({rel_path}) — {p.get('published_at') or ''}")

        zf.writestr("INDEX.md", "\n".join(index_lines).encode("utf-8"))

    buf.seek(0)
    return buf.read()


def build_ebook_html(posts: List[Dict[str, Any]], book_title: str = "साहित्य-संग्रह") -> str:
    """Generate a self-contained printable literary E-Book HTML with Table of Contents."""
    padya = [p for p in posts if p["genre"] == "पद्य"]
    gadya = [p for p in posts if p["genre"] == "गद्य"]

    def group_by_cat(items: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
        g: Dict[str, List[Dict[str, Any]]] = {}
        for item in items:
            g.setdefault(item["category"], []).append(item)
        return g

    toc_parts: List[str] = []
    body_parts: List[str] = []

    for section_title, section_items in [("खंड एक — पद्य (काव्य संकलन)", padya), ("खंड दो — गद्य (कथा, निबंध व विचार)", gadya)]:
        if not section_items:
            continue
        toc_parts.append(f'<div class="toc-section"><h3>{html.escape(section_title)}</h3>')
        body_parts.append(f'<section class="book-section-divider"><h2>{html.escape(section_title)}</h2></section>')

        for cat, items in group_by_cat(section_items).items():
            toc_parts.append(f'<div class="toc-cat">{html.escape(cat)} ({len(items)})</div><ul>')
            body_parts.append(f'<h3 class="cat-heading">{html.escape(cat)}</h3>')
            for p in items:
                anchor = f"post-{p['id']}"
                toc_parts.append(
                    f'<li><a href="#{anchor}">{html.escape(p["title"])}</a>'
                    f'<span>{html.escape(str(p.get("published_at") or ""))}</span></li>'
                )
                is_poetry = p["genre"] == "पद्य"
                cls = "work poetry" if is_poetry else "work prose"
                escaped_content = html.escape(p["content"])
                if is_poetry:
                    content_html = f'<div class="work-body poetry-lines">{escaped_content}</div>'
                else:
                    paras = [para.strip() for para in escaped_content.split("\n\n") if para.strip()]
                    content_html = '<div class="work-body prose-paras">' + "".join(
                        f"<p>{para.replace(chr(10), '<br>')}</p>" for para in paras
                    ) + "</div>"
                tags_html = "".join(
                    f'<span class="tag">#{html.escape(t)}</span>' for t in p.get("tags", [])
                )
                body_parts.append(
                    f'<article id="{anchor}" class="{cls}">'
                    f'<header><h4>{html.escape(p["title"])}</h4>'
                    f'<div class="meta">{html.escape(p["category"])} · {html.escape(str(p.get("published_at") or ""))}</div>'
                    f"</header>"
                    f"{content_html}"
                    f'<footer class="work-tags">{tags_html}</footer>'
                    f"</article>"
                )
            toc_parts.append("</ul>")
        toc_parts.append("</div>")

    return f"""<!DOCTYPE html>
<html lang="hi">
<head>
<meta charset="UTF-8">
<title>{html.escape(book_title)} — संकलित पुस्तक</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Noto+Serif+Devanagari:wght@400;600;700&family=Tiro+Devanagari+Hindi:ital@0;1&display=swap" rel="stylesheet">
<style>
  :root {{ --paper: #faf7f0; --ink: #241d17; --muted: #6c5d4f; --accent: #b0432d; --teal: #1f5a5b; }}
  * {{ box-sizing: border-box; }}
  body {{
    font-family: 'Noto Serif Devanagari', 'Tiro Devanagari Hindi', serif;
    background: var(--paper); color: var(--ink);
    margin: 0; padding: 0; line-height: 1.9;
  }}
  .page {{ max-width: 780px; margin: 0 auto; padding: 48px 42px; background: #fffdf8; min-height: 100vh; }}
  .cover {{
    text-align: center; padding: 120px 24px 90px;
    border: 2px double rgba(36,29,23,0.22); margin-bottom: 56px;
    page-break-after: always;
  }}
  .cover .ornament {{ color: var(--accent); font-size: 28px; letter-spacing: 8px; margin-bottom: 24px; }}
  .cover h1 {{ font-family: 'Tiro Devanagari Hindi', serif; font-size: 46px; margin: 0 0 16px; color: var(--ink); }}
  .cover p {{ color: var(--muted); font-size: 18px; margin: 8px 0; }}
  .print-btn {{
    position: fixed; top: 18px; right: 22px; background: var(--accent); color: #fff;
    border: none; padding: 10px 18px; border-radius: 999px; cursor: pointer;
    font-family: inherit; font-size: 14px; box-shadow: 0 4px 14px rgba(176,67,45,0.28);
  }}
  .toc {{ page-break-after: always; margin-bottom: 56px; }}
  .toc h2 {{ text-align: center; font-size: 28px; border-bottom: 1px solid rgba(36,29,23,0.18); padding-bottom: 12px; }}
  .toc-section h3 {{ color: var(--accent); margin-top: 28px; font-size: 20px; }}
  .toc-cat {{ font-weight: 600; color: var(--teal); margin: 14px 0 6px; font-size: 15px; }}
  .toc ul {{ list-style: none; padding: 0; margin: 0; }}
  .toc li {{ display: flex; justify-content: space-between; border-bottom: 1px dotted rgba(36,29,23,0.18); padding: 4px 0; font-size: 15px; }}
  .toc a {{ color: var(--ink); text-decoration: none; }}
  .toc span {{ color: var(--muted); font-size: 13px; }}
  .book-section-divider {{
    text-align: center; padding: 64px 0 36px; margin-top: 40px;
    border-top: 2px solid var(--accent); page-break-before: always;
  }}
  .book-section-divider h2 {{ font-family: 'Tiro Devanagari Hindi', serif; font-size: 32px; color: var(--accent); margin: 0; }}
  .cat-heading {{ color: var(--teal); font-size: 20px; border-bottom: 1px solid rgba(31,90,91,0.22); padding-bottom: 6px; margin: 38px 0 24px; }}
  .work {{ margin-bottom: 48px; padding-bottom: 32px; border-bottom: 1px solid rgba(36,29,23,0.1); page-break-inside: avoid; }}
  .work header h4 {{ font-size: 22px; margin: 0 0 4px; color: var(--ink); }}
  .work .meta {{ font-size: 13px; color: var(--muted); margin-bottom: 18px; }}
  .poetry-lines {{ white-space: pre-wrap; font-size: 17px; line-height: 2.05; padding-left: 16px; border-left: 2px solid rgba(176,67,45,0.28); }}
  .prose-paras p {{ text-align: justify; font-size: 16.5px; margin: 0 0 14px; text-indent: 1.5em; }}
  .prose-paras p:first-child {{ text-indent: 0; }}
  .work-tags {{ margin-top: 14px; }}
  .tag {{ font-size: 12px; color: var(--muted); margin-right: 10px; }}
  @media print {{
    .print-btn {{ display: none; }}
    body {{ background: #fff; }}
    .page {{ padding: 0; max-width: 100%; }}
  }}
</style>
</head>
<body>
  <button class="print-btn" onclick="window.print()">प्रिंट / PDF सेव करें</button>
  <div class="page">
    <div class="cover">
      <div class="ornament">✦ ❖ ✦</div>
      <h1>{html.escape(book_title)}</h1>
      <p>चयनित गद्य एवं पद्य कृतियों का स्व-संकलित ग्रंथ</p>
      <p style="margin-top:32px;font-size:15px;">कुल कृतियाँ: {len(posts)} &nbsp;|&nbsp; पद्य: {len(padya)} &nbsp;|&nbsp; गद्य: {len(gadya)}</p>
    </div>
    <div class="toc">
      <h2>विषय-सूची</h2>
      {"".join(toc_parts)}
    </div>
    {"".join(body_parts)}
  </div>
</body>
</html>"""
