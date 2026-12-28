"""Contact sheets: numbered PDF and self-contained web pages (Phase 2).

Each sheet includes numbered thumbnails, original filenames, ratings, the "pick" flag,
quality markers (soft, clipped highlights/shadows) and an optional QR code per photo
(OpenCV's QR encoder, no extra dependency). Thumbnails come from the cached previews,
so edits made in Develop are what the sheet shows. Originals are never touched.
"""

from __future__ import annotations

import base64
import html
import io
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from . import db, imaging, paths, pipeline
from .config import Settings

QR_TEMPLATE = "https://accurova.com/gallery/{project_id}?photo={asset_id}"
DEFAULTS = {
    "include_qr": True,
    "include_ratings": True,
    "include_markers": True,
    "qr_base_url": QR_TEMPLATE,
    "title": None,
    "dest_dir": None,
}
PDF_DPI = 140
PAGE_W, PAGE_H = 1654, 1169  # A4 landscape at 140 dpi
COLS, ROWS = 4, 3
MARGIN = 44
HEADER_H = 84
FOOTER_H = 30
AMS = ("AM", "PM")


class InvalidContactSheet(ValueError):
    pass


# ----------------------------------------------------------------------------- helpers


def _font(size: int):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # pragma: no cover - very old Pillow
        return ImageFont.load_default()


def qr_image(text: str) -> Image.Image:
    """An RGB QR code image with a white quiet zone, or None if OpenCV can't encode it."""
    try:
        import cv2

        matrix = cv2.QRCodeEncoder_create().encode(text)
    except Exception as exc:  # noqa: BLE001
        raise InvalidContactSheet(f"Could not encode QR text: {exc}") from exc
    if matrix is None:
        raise InvalidContactSheet("Could not encode QR text (too long?).")
    border = 4
    h, w = matrix.shape[:2]
    canvas = np.full((h + border * 2, w + border * 2), 255, dtype=np.uint8)
    canvas[border:border + h, border:border + w] = matrix
    rgb = np.stack([canvas, canvas, canvas], axis=-1)
    return Image.fromarray(rgb, "RGB")


def _qr_png_data_url(text: str) -> str:
    img = qr_image(text).resize((240, 240), Image.Resampling.NEAREST)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def _select_assets(conn: sqlite3.Connection, project_id: str, batch_id: str | None,
                   asset_ids: list[str] | None, only_picks: bool) -> list[dict[str, Any]]:
    clauses, args = ["a.project_id = ?", "a.flag != 'reject'"], [project_id]
    join = ""
    if batch_id:
        join = "JOIN batch_assets ba ON ba.asset_id = a.id AND ba.batch_id = ?"
        args.insert(0, batch_id)
    if asset_ids:
        clauses.append(f"a.id IN ({', '.join('?' for _ in asset_ids)})")
        args.extend(asset_ids)
    if only_picks:
        clauses.append("a.flag = 'pick'")
    rows = conn.execute(f"""
        SELECT a.*, c.sharpness, c.clipped_highlights, c.clipped_shadows, c.mean_luma
        FROM assets a {join}
        LEFT JOIN culling_results c ON c.asset_id = a.id AND c.analyser = 'basic-v1'
        WHERE {' AND '.join(clauses)}
        ORDER BY COALESCE(a.captured_at, ''), a.original_filename
    """, args).fetchall()
    return [dict(r) for r in rows]


def normalize_options(options: dict[str, Any] | None) -> dict[str, Any]:
    out = dict(DEFAULTS)
    for k, v in (options or {}).items():
        if k not in DEFAULTS:
            raise InvalidContactSheet(f"Unknown contact sheet option {k}.")
        out[k] = v
    for k in ("include_qr", "include_ratings", "include_markers"):
        out[k] = bool(out[k])
    out["qr_base_url"] = str(out["qr_base_url"] or "").strip() or QR_TEMPLATE
    if len(out["qr_base_url"]) > 500:
        raise InvalidContactSheet("QR base URL is too long (500 characters max).")
    out["title"] = (str(out["title"]).strip() or None) if out["title"] is not None else None
    out["dest_dir"] = (str(out["dest_dir"]).strip() or None) if out["dest_dir"] is not None else None
    return out


def _soft_limit(assets: list[dict[str, Any]]) -> float | None:
    vals = sorted(float(a["sharpness"]) for a in assets if a.get("sharpness") is not None)
    if len(vals) < 10:
        return None
    return vals[int(len(vals) * 0.1)]


def _markers(asset: dict[str, Any], soft: float | None) -> list[str]:
    markers = []
    if soft is not None and asset.get("sharpness") is not None and float(asset["sharpness"]) < soft:
        markers.append("SOFT")
    if float(asset.get("clipped_highlights") or 0.0) > 0.005:
        markers.append("HIGHLIGHTS")
    if float(asset.get("clipped_shadows") or 0.0) > 0.005:
        markers.append("SHADOWS")
    return markers


def _qr_text(template: str, project: dict[str, Any], asset: dict[str, Any]) -> str:
    values = {"project_id": project["id"], "asset_id": asset["id"],
              "filename": Path(asset["original_filename"]).stem}
    try:
        text = template.format(**values)
    except (KeyError, IndexError, ValueError) as exc:
        raise InvalidContactSheet(f"Bad QR base URL: {exc}") from exc
    if not (text.startswith("http://") or text.startswith("https://")):
        raise InvalidContactSheet("QR base URL must start with http:// or https://.")
    return text


def _thumbnail(settings: Settings, asset: dict[str, Any], size: int = 420) -> Image.Image:
    preview = pipeline.cache_paths(settings, asset["id"])["preview"]
    img = None
    try:
        if preview.is_file():
            with Image.open(preview) as im:
                img = im.convert("RGB")
        else:
            original = Path(asset["original_path"])
            if original.is_file():
                img = imaging.open_display_image(original, min_long_edge=min(320, size),
                                                 target_long_edge=size).convert("RGB")
    except Exception:  # noqa: BLE001 - a broken preview becomes a placeholder, not a failed sheet
        img = None
    if img is None:
        img = Image.new("RGB", (size * 4 // 3, size), (24, 28, 42))
        ImageDraw.Draw(img).text((20, size // 2 - 10), "Preview unavailable", font=_font(22), fill=(180, 190, 210))
    img.thumbnail((size, size), Image.Resampling.LANCZOS)
    return img.copy()


def _unique_stem(dest: Path) -> str:
    n, stem = 1, "contact_sheet"
    while (dest / f"{stem}.pdf").exists() or (dest / f"{stem}.html").exists():
        n += 1
        stem = f"contact_sheet-{n}"
    return stem


def _short(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: max(1, limit - 1)] + "…"


def _draw_pdf_page(items: list[dict[str, Any]], page_no: int, total_pages: int, title: str,
                   subtitle: str, include_qr: bool, include_ratings: bool, include_markers: bool) -> Image.Image:
    page = Image.new("RGB", (PAGE_W, PAGE_H), (255, 255, 255))
    d = ImageDraw.Draw(page)
    ink, muted, cyan, magenta = (12, 18, 32), (88, 98, 118), (0, 132, 150), (176, 24, 132)
    d.rectangle([0, 0, PAGE_W, 10], fill=cyan)
    d.text((MARGIN, 28), _short(title, 58), font=_font(34), fill=ink)
    d.text((MARGIN, 72), _short(subtitle, 110), font=_font(17), fill=muted)
    top = MARGIN + HEADER_H
    grid_w, grid_h = PAGE_W - 2 * MARGIN, PAGE_H - top - MARGIN - FOOTER_H
    cw, ch = grid_w / COLS, grid_h / ROWS
    for n, item in enumerate(items):
        r, c = divmod(n, COLS)
        x0, y0 = int(MARGIN + c * cw), int(top + r * ch)
        x1, y1 = int(x0 + cw - 12), int(y0 + ch - 12)
        d.rounded_rectangle([x0, y0, x1, y1], radius=10, outline=(218, 224, 234), width=2)
        qr_w = 68 if include_qr and item.get("qr") is not None else 0
        img_area_h = ch - 118
        img_area_w = cw - 36 - qr_w
        im = item["image"]
        scale = min(img_area_w / im.width, img_area_h / im.height, 1.0)
        tw, th = max(1, int(im.width * scale)), max(1, int(im.height * scale))
        shown = im if scale >= 1.0 else im.resize((tw, th), Image.Resampling.LANCZOS)
        ix = x0 + (int(img_area_w) - tw) // 2
        iy = y0 + 12 + (int(img_area_h) - th) // 2
        page.paste(shown, (ix, iy))
        d.rectangle([ix - 1, iy - 1, ix + tw, iy + th], outline=(230, 234, 240), width=1)
        # Number badge over the top-left of the thumbnail.
        bx, by = x0 + 26, y0 + 28
        d.ellipse([bx - 17, by - 17, bx + 17, by + 17], fill=ink)
        num = str(item["number"])
        nf = _font(17)
        nb = d.textbbox((0, 0), num, font=nf)
        d.text((bx - (nb[2] - nb[0]) / 2, by - (nb[3] - nb[1]) / 2 - 2), num, font=nf, fill=(0, 229, 255))
        if item.get("flag") == "pick":
            d.rounded_rectangle([bx + 22, by - 12, bx + 74, by + 12], radius=6, fill=(0, 132, 150))
            d.text((bx + 31, by - 9), "PICK", font=_font(12), fill=(255, 255, 255))
        # Info block.
        info_y = y0 + 12 + img_area_h + 8
        text_w = int(cw - 36 - qr_w)
        d.text((x0 + 14, info_y), _short(item["filename"], max(14, text_w // 9)), font=_font(16), fill=ink)
        line2 = []
        if include_ratings:
            line2.append(f"Rating {item['rating']}/5" if item.get("rating") else "Unrated")
        if include_markers:
            line2.extend(item["markers"])
        if line2:
            d.text((x0 + 14, info_y + 24), _short(" · ".join(line2), max(16, text_w // 8)), font=_font(13),
                   fill=magenta if item["markers"] and include_markers else muted)
        if include_qr and item.get("qr") is not None:
            qr = item["qr"].resize((62, 62), Image.Resampling.NEAREST)
            page.paste(qr, (x1 - 70, int(y0 + ch - 82)))
    d.text((MARGIN, PAGE_H - 30), _short(subtitle, 100), font=_font(12), fill=muted)
    pn = f"Page {page_no} / {total_pages}"
    pb = d.textbbox((0, 0), pn, font=_font(12))
    d.text((PAGE_W - MARGIN - (pb[2] - pb[0]), PAGE_H - 30), pn, font=_font(12), fill=muted)
    return page


def _render_html(title: str, project: dict[str, Any], items: list[dict[str, Any]], include_qr: bool,
                 include_ratings: bool, include_markers: bool, generated: str) -> str:
    cards = []
    for it in items:
        badges = ""
        if include_markers:
            for m in it["markers"]:
                cls = "badge badge--soft" if m == "SOFT" else "badge badge--clip"
                badges += f'<span class="{cls}">{html.escape(m)}</span>'
        rating = ""
        if include_ratings:
            stars = "★" * int(it.get("rating") or 0) + "☆" * (5 - int(it.get("rating") or 0))
            rating = f'<span class="rating" title="Rating {int(it.get("rating") or 0)}/5">{stars}</span>'
        flag = '<span class="badge badge--pick">PICK</span>' if it.get("flag") == "pick" else ""
        qr = ""
        if include_qr and it.get("qr_data"):
            qr = (f'<a class="qr" href="{html.escape(it["qr_text"])}" target="_blank" rel="noopener" '
                  f'title="{html.escape(it["qr_text"])}"><img src="{it["qr_data"]}" alt="QR code" width="74" height="74"></a>')
        cards.append(f'''<article class="card" id="photo-{it["number"]}">
  <div class="thumb"><img loading="lazy" src="data:image/jpeg;base64,{it["thumb_data"]}" alt="{html.escape(it["filename"])}"><span class="num">{it["number"]}</span></div>
  <div class="meta"><div class="name" title="{html.escape(it["filename"])}">{html.escape(it["filename"])}</div>
    <div class="row">{rating}{flag}{badges}</div></div>{qr}
</article>''')
    return f'''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)} — Contact sheet</title>
<style>
:root{{--bg:#05060d;--surface:#0b0e1a;--line:#1b2135;--ink:#edf2fb;--muted:#8b97ad;--cyan:#00e5ff;--magenta:#ff2bd6;--warn:#ffb020}}
*{{box-sizing:border-box}} body{{margin:0;background:radial-gradient(1200px 600px at 85% -10%,#16213d 0,var(--bg) 60%);color:var(--ink);font:14px/1.45 "IBM Plex Sans",system-ui,Segoe UI,sans-serif}}
header{{padding:30px 32px 18px;border-bottom:1px solid var(--line);display:flex;justify-content:space-between;gap:20px;flex-wrap:wrap;align-items:flex-end}}
h1{{margin:0;font:600 28px/1.15 "Chakra Petch",system-ui,sans-serif;letter-spacing:.02em}} h1 span{{color:var(--cyan)}}
.sub{{color:var(--muted);margin-top:6px}} .mono{{font-family:"JetBrains Mono",ui-monospace,Consolas,monospace;font-size:12px}}
.grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(235px,1fr));gap:16px;padding:22px 32px 44px}}
.card{{background:var(--surface);border:1px solid var(--line);border-radius:12px;overflow:hidden;display:flex;flex-direction:column;position:relative;transition:border-color .15s,transform .15s}}
.card:hover{{border-color:var(--cyan);transform:translateY(-2px)}}
.thumb{{position:relative;background:#02030a;aspect-ratio:4/3;display:flex;align-items:center;justify-content:center;overflow:hidden}}
.thumb img{{max-width:100%;max-height:100%;width:auto;height:auto;display:block}}
.num{{position:absolute;left:10px;top:10px;min-width:30px;height:30px;padding:0 8px;border-radius:99px;background:rgba(5,6,13,.88);border:1px solid var(--cyan);color:var(--cyan);font:600 13px/28px "JetBrains Mono",monospace;text-align:center}}
.meta{{padding:10px 12px;display:flex;flex-direction:column;gap:6px;min-width:0}}
.name{{font-family:"JetBrains Mono",monospace;font-size:12px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}}
.row{{display:flex;gap:6px;align-items:center;flex-wrap:wrap;min-height:20px}}
.rating{{color:#ffd166;letter-spacing:1px;font-size:13px}}
.badge{{font:600 10px/16px "JetBrains Mono",monospace;letter-spacing:.04em;padding:1px 6px;border-radius:4px;border:1px solid transparent}}
.badge--soft{{color:#05060d;background:var(--warn)}} .badge--clip{{color:var(--magenta);border-color:rgba(255,43,214,.5)}}
.badge--pick{{color:#05060d;background:var(--cyan)}}
.qr{{position:absolute;right:10px;bottom:10px;background:#fff;border-radius:6px;padding:3px;line-height:0;box-shadow:0 2px 10px rgba(0,0,0,.45)}}
.card:has(.qr) .meta{{padding-right:90px}}
@media print{{body{{background:#fff;color:#111}} header{{border-color:#ccc;padding:10px 0}} .grid{{padding:12px 0}} .card{{break-inside:avoid;border-color:#ccc;background:#fff}} .sub,.mono{{color:#555}} .num{{background:#fff;color:#000;border-color:#000}}}}
</style></head>
<body><header><div><h1>Contact sheet <span>·</span> {html.escape(title)}</h1>
<div class="sub">{html.escape(project.get("name") or "")} · {len(items)} photo{"s" if len(items) != 1 else ""} · numbered in capture order</div></div>
<div class="mono">Generated {html.escape(generated)} · Accurova Platinum</div></header>
<main class="grid">
{''.join(cards)}
</main></body></html>'''


def _atomic_write(path: Path, data: bytes) -> None:
    tmp = path.with_name(path.name + ".part")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def build(conn: sqlite3.Connection, settings: Settings, project_id: str, *,
          batch_id: str | None = None, asset_ids: list[str] | None = None, only_picks: bool = False,
          options: dict[str, Any] | None = None) -> dict[str, Any]:
    opts = normalize_options(options)
    row = conn.execute("SELECT p.*, c.name AS client_name FROM projects p LEFT JOIN clients c ON c.id = p.client_id"
                       " WHERE p.id = ?", (project_id,)).fetchone()
    if row is None:
        raise InvalidContactSheet("Project not found.")
    project = dict(row)
    batch_name = None
    if batch_id:
        b = conn.execute("SELECT name FROM batches WHERE id = ? AND project_id = ?", (batch_id, project_id)).fetchone()
        if b is None:
            raise InvalidContactSheet("Batch not found in this project.")
        batch_name = b["name"]
    assets = _select_assets(conn, project_id, batch_id, asset_ids, only_picks)
    if not assets:
        raise InvalidContactSheet("Nothing to put on the sheet: no photos match (rejects are skipped).")
    label = batch_name or ("Picks" if only_picks else "Selection" if asset_ids else project["name"])
    title = opts["title"] or f"{project['name']} · {label}" if batch_name else (opts["title"] or project["name"])
    dest = Path(paths.clean(opts["dest_dir"])).expanduser() if paths.clean(opts["dest_dir"]) else Path(
        _suggest_dest(assets, "Contact sheet"))
    if not dest.is_absolute():
        raise InvalidContactSheet("Choose a full folder path for the contact sheet.")

    soft = _soft_limit(assets)
    items: list[dict[str, Any]] = []
    for number, a in enumerate(assets, 1):
        thumb = _thumbnail(settings, a, 420)
        buf = io.BytesIO()
        thumb.save(buf, "JPEG", quality=80)
        qr = None
        qr_text = None
        qr_data = None
        if opts["include_qr"]:
            qr_text = _qr_text(opts["qr_base_url"], project, a)
            qr = qr_image(qr_text)
            qr_data = _qr_png_data_url(qr_text)
        items.append({
            "number": number, "asset_id": a["id"], "filename": a["original_filename"],
            "rating": int(a.get("rating") or 0), "flag": a.get("flag"), "markers": _markers(a, soft),
            "image": thumb, "thumb_data": base64.b64encode(buf.getvalue()).decode(),
            "qr": qr, "qr_text": qr_text, "qr_data": qr_data,
        })

    dest.mkdir(parents=True, exist_ok=True)
    stem = _unique_stem(dest)
    pdf_path, html_path = dest / f"{stem}.pdf", dest / f"{stem}.html"
    per_page = COLS * ROWS
    pages_items = [items[i:i + per_page] for i in range(0, len(items), per_page)]
    subtitle = f"{project['name']} · {label}" + (f" · {project['event_date']}" if project.get("event_date") else "")
    pages = [_draw_pdf_page(chunk, i + 1, len(pages_items), title, subtitle, opts["include_qr"],
                            opts["include_ratings"], opts["include_markers"])
             for i, chunk in enumerate(pages_items)]
    pdf_buf = io.BytesIO()
    pages[0].save(pdf_buf, "PDF", resolution=float(PDF_DPI), save_all=True, append_images=pages[1:])
    _atomic_write(pdf_path, pdf_buf.getvalue())

    generated = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    html_text = _render_html(title, project, items, opts["include_qr"], opts["include_ratings"],
                             opts["include_markers"], generated)
    _atomic_write(html_path, html_text.encode("utf-8"))

    sheet_id, now = db.new_id(), db.now_iso()
    db.insert(conn, "contact_sheets", {
        "id": sheet_id, "project_id": project_id, "batch_id": batch_id, "title": title,
        "dest_dir": str(dest), "pdf_path": str(pdf_path), "html_path": str(html_path),
        "count": len(items), "page_count": len(pages), "created_at": now})
    return get(conn, sheet_id)


def _suggest_dest(assets: list[dict[str, Any]], label: str) -> str:
    from . import export

    return export.suggest_dest(assets, label)


def get(conn: sqlite3.Connection, sheet_id: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM contact_sheets WHERE id = ?", (sheet_id,)).fetchone()
    if row is None:
        raise InvalidContactSheet("Contact sheet not found.")
    out = dict(row)
    out["pdf_url"] = f"/api/contact-sheets/{sheet_id}/pdf"
    out["html_url"] = f"/api/contact-sheets/{sheet_id}/html"
    return out


def list_sheets(conn: sqlite3.Connection, project_id: str | None = None) -> list[dict[str, Any]]:
    if project_id:
        rows = conn.execute("SELECT id FROM contact_sheets WHERE project_id = ? ORDER BY created_at DESC LIMIT 20",
                            (project_id,)).fetchall()
    else:
        rows = conn.execute("SELECT id FROM contact_sheets ORDER BY created_at DESC LIMIT 20").fetchall()
    return [get(conn, r["id"]) for r in rows]
