"""
figure_extractor.py
===================
Pulls the pictures (figures, diagrams, chemical structures, tables drawn
with lines) out of the olympiad questions PDF and attaches them to the
question they belong to.

Why rendering instead of copying the raw image bytes?
-----------------------------------------------------
Images inside these PDFs are often stored in odd colour spaces, with masks,
or with labels ("1", "2", "A", arrows ...) drawn as text *on top* of the
picture. Copying the raw image stream loses all of that. Instead we find the
bounding box of every picture on the page and render that area of the page
to a PNG — exactly what the student would see in the PDF.

How a picture is matched to a question
--------------------------------------
Every "Küsimus <n>" heading is an anchor (page, y-position). A picture
belongs to the last anchor above it — on the same page, or on an earlier
page if the question continues onto a new page. Anything before the first
"Küsimus" (cover page logo etc.) is ignored.

Usage
-----
    python figure_extractor.py path/to/questions.pdf --set 2025_26
        -> renders the pictures and stores them in the database
           (data/content.db), attached to their questions

    python figure_extractor.py --set 2025_26
        -> same, but downloads the PDF from the set's source URL first
"""

import argparse
import json
import re
import shutil
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
SETS_DIR = BASE_DIR / "data" / "sets"
IMPORTS_TMP_DIR = BASE_DIR / "data" / "imports_tmp"

RENDER_DPI = 200
PADDING = 6            # pt of breathing room around each picture
MIN_IMAGE_SIZE = 25    # pt; smaller raster images are bullets/icons, skip
MIN_VECTOR_W = 40      # pt; minimum size of a vector drawing / table
MIN_VECTOR_H = 20
MIN_VECTOR_PARTS = 3   # a lone line is an underline, not a figure
MERGE_GAP = 8          # pt; graphics closer than this are one figure

QNUM_RE = re.compile(r"^(\d{1,3})(?:[-–]\d{1,3})?\.?$")


# --------------------------------------------------------------------------
# Geometry helpers
# --------------------------------------------------------------------------
def _bbox(obj):
    return (obj["x0"], obj["top"], obj["x1"], obj["bottom"])


def _near(a, b, gap=MERGE_GAP):
    return not (
        a[2] + gap < b[0] or b[2] + gap < a[0] or a[3] + gap < b[1] or b[3] + gap < a[1]
    )


def _union(a, b):
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


def _cluster(boxes):
    """Merge boxes that touch/overlap. Returns [(bbox, count_of_parts)]."""
    clusters = [[b, 1] for b in boxes]
    merged = True
    while merged:
        merged = False
        out = []
        for box, n in clusters:
            for c in out:
                if _near(c[0], box):
                    c[0] = _union(c[0], box)
                    c[1] += n
                    merged = True
                    break
            else:
                out.append([box, n])
        clusters = out
    return [(tuple(b), n) for b, n in clusters]


# --------------------------------------------------------------------------
# Finding pictures and question anchors
# --------------------------------------------------------------------------
def _reading_pos(page_index, gutter, x0, top):
    """Sort key in reading order; on two-column pages the left column comes
    before the right one."""
    column = 1 if gutter is not None and x0 >= gutter else 0
    return (page_index, column, top)


def find_question_anchors(pdf, gutters):
    """[(reading_pos, qnum)] for every 'Küsimus <n>' heading, in order."""
    anchors = []
    for pi, page in enumerate(pdf.pages):
        words = page.extract_words(keep_blank_chars=False, use_text_flow=True)
        for i, w in enumerate(words[:-1]):
            if w["text"].strip().lower() not in ("küsimus", "küsimused"):
                continue
            nxt = words[i + 1]
            m = QNUM_RE.match(nxt["text"].strip())
            if m and abs(nxt["top"] - w["top"]) < 4:
                anchors.append((_reading_pos(pi, gutters[pi], w["x0"], w["top"]), int(m.group(1))))
    anchors.sort()
    return anchors


def find_graphics(page):
    """Bounding boxes of the pictures on a page (raster images + vector art)."""
    W, H = page.width, page.height
    candidates = []

    for im in page.images:
        b = _bbox(im)
        if (b[2] - b[0]) >= MIN_IMAGE_SIZE and (b[3] - b[1]) >= MIN_IMAGE_SIZE:
            # Huge full-page images are usually scanned backgrounds/watermarks
            if (b[2] - b[0]) > 0.95 * W and (b[3] - b[1]) > 0.9 * H:
                continue
            # Raster images always count, even alone -> give them weight
            candidates.append((b, MIN_VECTOR_PARTS))

    vector_boxes = []
    for obj in list(page.rects) + list(page.lines) + list(page.curves):
        b = _bbox(obj)
        # Skip page borders / frames covering nearly the whole page
        if (b[2] - b[0]) > 0.9 * W and (b[3] - b[1]) > 0.8 * H:
            continue
        vector_boxes.append(b)
    for b, n in _cluster(vector_boxes):
        candidates.append((b, n))

    # Merge rasters with nearby vector parts (e.g. arrows drawn over a photo)
    merged = []
    for b, n in candidates:
        for m in merged:
            if _near(m[0], b):
                m[0] = _union(m[0], b)
                m[1] += n
                break
        else:
            merged.append([b, n])

    result = []
    for b, n in merged:
        w, h = b[2] - b[0], b[3] - b[1]
        if n >= MIN_VECTOR_PARTS and w >= MIN_VECTOR_W and h >= MIN_VECTOR_H:
            result.append(b)
    result.sort(key=lambda b: (b[1], b[0]))
    return result


def _owner(anchors, pos):
    """Question number owning a position (reading order), or None."""
    page_index, column, top = pos
    owner = None
    for apos, qnum in anchors:
        if apos <= (page_index, column, top + 2):
            owner = qnum
        else:
            break
    return owner


# --------------------------------------------------------------------------
# Main entry point
# --------------------------------------------------------------------------
def render_figures(pdf_path):
    """
    Render every picture in the PDF to PNG bytes.
    Returns {question_number: [("q8_1.png", b"<png bytes>"), ...]}.
    """
    import io

    import pdfplumber

    from parser import find_gutter

    figures = {}
    with pdfplumber.open(str(pdf_path)) as pdf:
        gutters = [find_gutter(p) for p in pdf.pages]
        anchors = find_question_anchors(pdf, gutters)
        if not anchors:
            return figures

        found = []
        for pi, page in enumerate(pdf.pages):
            for b in find_graphics(page):
                found.append((_reading_pos(pi, gutters[pi], b[0], b[1]), pi, b))
        found.sort(key=lambda f: f[0])
        for pos, pi, b in found:
            page = pdf.pages[pi]
            qnum = _owner(anchors, pos)
            if qnum is None:
                continue  # cover page / before first question
            box = (
                max(0, b[0] - PADDING),
                max(0, b[1] - PADDING),
                min(page.width, b[2] + PADDING),
                min(page.height, b[3] + PADDING),
            )
            items = figures.setdefault(qnum, [])
            buf = io.BytesIO()
            page.crop(box).to_image(resolution=RENDER_DPI).original.save(buf, format="PNG", optimize=True)
            items.append((f"q{qnum}_{len(items) + 1}.png", buf.getvalue()))
    return figures


def extract_figures(pdf_path, out_dir):
    """Render the pictures to PNG files in `out_dir` (for inspecting by hand).
    Returns {question_number: ["q8_1.png", ...]}."""
    out_dir = Path(out_dir)
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    names = {}
    for qnum, items in render_figures(pdf_path).items():
        for name, png in items:
            (out_dir / name).write_bytes(png)
            names.setdefault(qnum, []).append(name)
    return names


def extract_for_set(set_id, pdf_path):
    """Extract the figures of an existing set into the database."""
    import storage

    figures = render_figures(pdf_path)
    storage.save_figures(set_id, figures)
    return {q: [n for n, _ in items] for q, items in figures.items()}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pdf_path", nargs="?", help="Local questions PDF (optional if the set has a source URL)")
    ap.add_argument("--set", required=True, dest="set_id", help="Set id, i.e. the folder name in data/sets/")
    args = ap.parse_args()

    if args.pdf_path:
        pdf_path = Path(args.pdf_path)
    else:
        import storage

        meta = storage.load_index()["sets"].get(args.set_id)
        if not meta or not meta.get("questions_source_url"):
            sys.exit("No PDF given and the set has no questions_source_url.")
        from downloader import download_pdf

        pdf_path = download_pdf(meta["questions_source_url"], IMPORTS_TMP_DIR)

    figures = extract_for_set(args.set_id, pdf_path)
    total = sum(len(v) for v in figures.values())
    print(f"Extracted {total} figure(s) for {len(figures)} question(s): "
          + ", ".join(f"Q{k}({len(v)})" for k, v in sorted(figures.items())))


if __name__ == "__main__":
    main()
