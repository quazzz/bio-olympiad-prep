"""
parser.py
=========
Extracts the multiple-choice questions of the Estonian National Biology
Olympiad (Eesti koolinoorte bioloogiaolümpiaad) regional round from the
official PDF published by TÜ Teaduskool, and turns them into a structured
questions.json file that the Flask quiz app can serve.

Usage
-----
    python parser.py path/to/olympiad.pdf                # parse a local PDF
    python parser.py --url https://.../questions_2024_25.pdf   # download + parse
    python parser.py --text source_pdf/extracted_text.txt # parse plain text
                                                           # (useful when you
                                                           # already have the
                                                           # text, or for
                                                           # testing without
                                                           # poppler/pdfplumber)

Output
------
    data/questions.json

Notes on the source document
-----------------------------
The PDF has this layout, which the regexes below rely on:

    I <Section title>

    Küsimus <n>
    <question stem, possibly spanning several lines / referencing a figure>
    A. <option text>
    B. <option text>
    C. <option text>
    D. <option text>
    E. <option text>

Sections are numbered with Roman numerals (I, II, III, IV, V, VI, ...).
Some question stems contain their own numbered sub-lists (1), 2), 3) ...)
that are NOT answer options -- those are left inside the stem text, and only
the final "A./B./C./D./E." block is treated as the answer choices.
"""

import argparse
import json
import re
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"

# Matches a section heading like "I Rakubioloogia ja biokeemia"
SECTION_RE = re.compile(
    r"^(I{1,3}|IV|V|VI|VII|VIII)\s+([A-ZÕÄÖÜŠŽ][^\n]*)$", re.MULTILINE
)

# Matches "Küsimus <n>" markers. Variants seen in the papers:
# "Küsimus 25." (trailing period), "Küsimused 11-12" (a shared intro/figure
# for several questions) and "Küsimused 23".
QUESTION_MARKER_RE = re.compile(
    r"^\s*Küsimus(?:ed)?\s+(\d+)(?:\s*[-–]\s*(\d+))?\s*[.:]?\s*\n",
    re.MULTILINE,
)

# Matches an answer option starting a line: "A. text", "B. text", ...
# (A-E normally; one 2018/19 question uses F-J)
# An option may be empty when the answer choices are pictures ("A." alone).
OPTION_RE = re.compile(
    r"^([A-J])\.[ \t]*(.*?)(?=\n[A-J]\.(?:[ \t]|\n|$)|\Z)", re.MULTILINE | re.DOTALL
)

# Bump when parsing changes so the app re-parses already imported exams
PARSER_VERSION = 4  # 3: two-column papers; 4: better column detection, real 2017-2023 layouts

FIGURE_HINT_WORDS = ("joonis", "pilt", "pildil", "skeem", "graafik", "tabel")


def extract_text_from_pdf(pdf_path: Path) -> str:
    """Extract raw text from the PDF using pdfplumber."""
    try:
        import pdfplumber
    except ImportError:
        sys.exit(
            "pdfplumber is required to parse a real PDF file.\n"
            "Install it with:  pip install pdfplumber --break-system-packages"
        )

    text_parts = []
    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            mark_sub_superscripts(page)
            text_parts.append(page_text_in_reading_order(page))
    return "\n".join(text_parts)


_SCRIPT_CHARS = "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎ᵢ⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿ"


def _text(page_like):
    # y_tolerance 5 (default 3) keeps lowered subscripts on their line
    text = page_like.extract_text(y_tolerance=5) or ""
    # "PP ᵢ" -> "PPᵢ": no space in front of a sub/superscript
    # (also when it was pushed onto a line of its own)
    return re.sub(rf"(?<=\S)[ \t]*\n?[ \t]*(?=[{_SCRIPT_CHARS}]+(?:\s|$))", "", text)


def find_gutter(page):
    """
    Older papers (2017/18 ... 2022/23) are printed in TWO columns. Reading
    such a page straight across mixes the two columns line by line. Returns
    the x position of the empty gap between the columns, or None for a
    normal single-column page.

    The page is cut into horizontal strips. A column gap is an x position
    that (almost) no word crosses in any strip, while plenty of strips have
    text on both sides of it. In single-column text most strips have a word
    running across any x in the middle of the page.
    """
    words = page.extract_words()
    if len(words) < 40:
        return None
    strip_h = 12
    strips = {}
    for w in words:
        strips.setdefault(int(w["top"] // strip_h), []).append(w)
    strips = list(strips.values())
    width = page.width

    def stats(x):
        spanning = crossing = 0
        for ws in strips:
            cross = any(w["x0"] < x - 0.5 and w["x1"] > x + 0.5 for w in ws)
            left = any(w["x1"] < x - 4 for w in ws)
            right = any(w["x0"] > x + 4 for w in ws)
            if cross:
                crossing += 1
            elif left and right:
                spanning += 1
        return spanning, crossing

    candidates = []
    for i in range(int(width * 0.3), int(width * 0.7), 2):
        x = float(i)
        spanning, crossing = stats(x)
        clean = spanning >= 4 and crossing == 0          # short page, perfectly empty gap
        mostly = spanning >= 8 and crossing <= max(2, 0.1 * (spanning + crossing))
        if clean or mostly:
            candidates.append((crossing, -spanning, abs(x - width / 2), x))
    if not candidates:
        return None
    # the gap must be a real empty band, at least ~6 pt wide
    xs = sorted(c[3] for c in candidates)
    best = min(candidates)
    run = [x for x in xs if abs(x - best[3]) <= 6]
    if len(run) < 3:
        return None
    return sum(run) / len(run)


def page_text_in_reading_order(page):
    """Text of one page; two-column pages are read left column first, then
    the right one. Lines running across the gap (page title, a full-width
    heading or table) are kept as full-width bands in between."""
    gutter = find_gutter(page)
    if gutter is None:
        return _text(page)

    # Full-width lines: words that cross the gap
    rows = []
    for w in page.extract_words(y_tolerance=5):
        if w["x0"] < gutter - 1 and w["x1"] > gutter + 1:
            rows.append([w["top"] - 1, w["bottom"] + 1])
    rows.sort()
    merged = []
    for r in rows:
        if merged and r[0] <= merged[-1][1] + 2:
            merged[-1][1] = max(merged[-1][1], r[1])
        else:
            merged.append(r)

    def region(x0, x1, y0, y1):
        def keep(obj):
            if obj.get("object_type") != "char":
                return True
            cx = (obj["x0"] + obj["x1"]) / 2
            cy = (obj["top"] + obj["bottom"]) / 2
            return x0 <= cx < x1 and y0 <= cy < y1
        return _text(page.filter(keep))

    parts, y = [], 0.0
    for top, bottom in merged + [[page.height + 1, page.height + 1]]:
        if top > y:  # two-column stretch above this full-width line
            parts.append(region(0, gutter, y, top))
            parts.append(region(gutter, page.width + 1, y, top))
        if bottom <= page.height:
            parts.append(region(0, page.width + 1, top, bottom))
        y = max(y, bottom)
    return "\n".join(p for p in parts if p.strip())


_SUB = str.maketrans("0123456789+-=()i", "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎ᵢ")
_SUP = str.maketrans("0123456789+-−=()n", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁻⁼⁽⁾ⁿ")


def mark_sub_superscripts(page):
    """
    Chemical formulas are typeset with small, shifted characters (CO2, Pi,
    Ca2+). Turn them into real Unicode sub/superscripts (CO₂, Pᵢ, Ca²⁺) so
    they read correctly once the text is flattened. Works in place on the
    page's cached character list, which extract_text() then uses.
    """
    chars = page.chars
    if not chars:
        return
    sizes = sorted(round(c["size"], 1) for c in chars)
    body = sizes[len(sizes) // 2]  # median = body text size
    base = None      # last normal-size character
    run_end = None   # right edge of the current run of small characters
    for c in chars:  # content-stream order = writing order
        if c["size"] >= body * 0.85:
            base, run_end = c, None
            continue
        edge = run_end if run_end is not None else (base["x1"] if base else None)
        if base is None or edge is None or not (-0.5 <= c["x0"] - edge < 2.5):
            base, run_end = None, None   # small text on its own, not a formula
            continue
        run_end = c["x1"]
        if c["bottom"] < base["bottom"] - 1.5:
            c["text"] = c["text"].translate(_SUP)     # raised: Ca²⁺, NADP⁺
        else:
            c["text"] = c["text"].translate(_SUB)     # same or lower baseline: CO₂, Pᵢ


ROMAN_ORDER = ["I", "II", "III", "IV", "V", "VI", "VII", "VIII"]
# Words that identify the usual olympiad section titles (see topics.py)
SECTION_KEYWORDS = ("rakk", "raku", "biokeem", "evolutsio", "süstemaat", "taim",
                    "loom", "inimese", "geneetika", "pärilik", "ökoloog", "etoloog")


def split_into_sections(full_text: str):
    """
    Returns a list of (section_roman, section_title, section_text) tuples,
    where section_text is everything up to (but not including) the next
    section heading.

    A line like "II Kõrgem ..." inside a question (a stem listing I, II, III)
    must not start a new section, so a heading only counts when its numeral is
    the NEXT one in order (I, then II, ...) and its title looks like a
    section title.
    """
    accepted = []
    for m in SECTION_RE.finditer(full_text):
        roman, title = m.group(1), m.group(2).strip()
        expected = ROMAN_ORDER[len(accepted)] if len(accepted) < len(ROMAN_ORDER) else None
        if roman != expected:
            continue
        low = title.lower()
        known = any(k in low for k in SECTION_KEYWORDS)
        extra = len(accepted) >= 6 and len(title) < 60 and not re.search(r"\d", title)
        if known or extra:
            accepted.append(m)

    sections = []
    for i, m in enumerate(accepted):
        start = m.end()
        end = accepted[i + 1].start() if i + 1 < len(accepted) else len(full_text)
        sections.append((m.group(1), m.group(2).strip(), full_text[start:end]))
    return sections


_OPTION_LINE_RE = re.compile(r"^([A-J])\.\s+", re.MULTILINE)


def split_headless_questions(block: str):
    """
    Some papers have a question whose "Küsimus N" heading is missing or
    printed elsewhere (2017/18: Q14 follows Q13's options directly). Such a
    block contains TWO runs of options (A. B. C. ... then A. B. C. ...).
    Returns the block split into one piece per question.
    """
    lines = block.split("\n")
    letters = [( i, m.group(1)) for i, l in enumerate(lines) if (m := _OPTION_LINE_RE.match(l))]
    # indexes of option lines that restart at "A" after a run of >= 3 options
    restarts = []
    run = 0
    for i, letter in letters:
        if letter == "A" and run >= 3:
            restarts.append(i)
            run = 1
        elif letter == "A":
            run = 1
        else:
            run += 1
    if not restarts:
        return [block]

    pieces, prev_cut = [], 0
    for a_line in restarts:
        # Last option line of the previous run
        last_opt = max(i for i, _ in letters if i < a_line)
        # The previous option may wrap onto lowercase continuation lines; the
        # next question's stem starts at the first line that begins with an
        # uppercase letter or a numbered statement ("1." / "1)").
        cut = a_line
        for j in range(last_opt + 1, a_line):
            if re.match(r"^\s*([A-ZÕÄÖÜŠŽ]|\d+[.)]\s)", lines[j]):
                cut = j
                break
        pieces.append("\n".join(lines[prev_cut:cut]))
        prev_cut = cut
    pieces.append("\n".join(lines[prev_cut:]))
    return pieces


_SUSPENDED_HYPHEN_NEXT = {"ja", "või", "ning", "ega", "kui", "and", "or"}


def flatten(text: str) -> str:
    """
    Join a multi-line text into one line. A word broken across lines with a
    hyphen ("kromo-" / "somaalne") is joined back together, but a real
    hyphen is kept: "3-" / "pöördtranskriptsioon" -> "3-pöördtranskriptsioon",
    "taime-" / "ja loomarakk" -> "taime- ja loomarakk".
    """
    def join(m):
        before, after = m.group(1), m.group(2)
        next_word = re.match(r"\w+", after)
        if next_word and next_word.group(0).lower() in _SUSPENDED_HYPHEN_NEXT:
            return before + "- " + after
        word_after = re.match(r"[^\W\d_]+", after)
        if (before.isalpha() and before[:1].islower() and word_after
                and word_after.group(0).islower() and len(word_after.group(0)) > 1):
            return before + after          # hyphenation break
        return before + "-" + after        # e.g. "3-pöörd..."
    text = re.sub(r"(\w+)-[ \t]*\n\s*(\S+)", join, text)
    return re.sub(r"\s*\n\s*", " ", text).strip()


def parse_question_block(qnum: int, block: str, section_title: str, section_roman: str = None):
    """Parse a single question's text block into a structured dict."""
    block = block.strip()

    # Find where the options start (first "A. " at the beginning of a line)
    first_option_match = re.search(r"^A\.(?:[ \t]|$)", block, re.MULTILINE) or re.search(
        r"^F\.(?:[ \t]|$)", block, re.MULTILINE
    )
    if not first_option_match:
        # No options found -- malformed block, skip gracefully
        return None

    stem = block[: first_option_match.start()].strip()
    options_text = block[first_option_match.start():]

    options = {}
    for opt_match in OPTION_RE.finditer(options_text):
        letter = opt_match.group(1)
        text = opt_match.group(2).strip()
        # Collapse internal newlines/extra whitespace in option text
        # picture-only choices ("A." with no text): the picture is shown above
        options[letter] = flatten(text) or "(vaata joonist)"

    # 2018/19 Q26 prints its options as F-J (a typo in the paper; the answer
    # sheet uses A-E). Relabel any run not starting at A to A, B, C, ...
    if options and next(iter(options)) != "A":
        options = {"ABCDEFGHIJ"[i]: text for i, text in enumerate(options.values())}

    # Collapse internal newlines in the stem but keep it readable
    stem_clean = flatten(stem)

    has_figure = any(word in stem_clean.lower() for word in FIGURE_HINT_WORDS)

    return {
        "id": qnum,
        "section": section_title,
        "section_roman": section_roman,  # I, II, ... -> topic (see topics.py)
        "question": stem_clean,
        "options": options,          # {"A": "...", "B": "...", ...}
        "has_figure_reference": has_figure,
    }


def parse_full_text(full_text: str):
    """Parse the whole document text into a list of question dicts."""
    # Normalize a few characters PDF extraction sometimes mangles
    full_text = full_text.replace("\r\n", "\n").replace("\u00a0", " ")

    # 2017/18 prints "Küsimus 1" ABOVE the first section title; move such a
    # heading below the section title so the question lands in that section.
    full_text = re.sub(
        r"^([ \t]*Küsimus(?:ed)?[ \t]+\d+[^\n]*)\n((?:I{1,3}|IV|V|VI|VII|VIII)[ \t]+[A-ZÕÄÖÜŠŽ][^\n]*)$",
        r"\2\n\1", full_text, flags=re.MULTILINE,
    )

    sections = split_into_sections(full_text)
    if not sections:
        sys.exit("Could not find any section headings (I, II, III, ...) in the text.")

    questions = []
    taken = set()
    # Intro text of a "Küsimused 11-12" block and the last question it covers
    carry, carry_until = "", 0
    for roman, title, section_text in sections:
        # Split this section's text on "Küsimus N" markers
        marker_iter = list(QUESTION_MARKER_RE.finditer(section_text))
        for i, marker in enumerate(marker_iter):
            qnum = int(marker.group(1))
            start = marker.end()
            end = (
                marker_iter[i + 1].start()
                if i + 1 < len(marker_iter)
                else len(section_text)
            )
            block = section_text[start:end]
            plural = marker.group(0).strip().lower().startswith("küsimused")

            pieces = split_headless_questions(block)
            for k, piece in enumerate(pieces):
                num = qnum + k  # a headless question takes the next number
                parsed = parse_question_block(num, piece, title, roman)
                if not parsed:
                    if plural and piece.strip():
                        # Shared intro without options ("Küsimused 11-12")
                        carry = flatten(piece)
                        carry_until = int(marker.group(2) or qnum + 1)
                    # a lone heading printed out of place is simply ignored
                    continue
                if carry and num <= carry_until:
                    parsed["question"] = carry + " " + parsed["question"]
                if num in taken:
                    continue  # duplicate number (layout glitch) -- keep first
                taken.add(num)
                questions.append(parsed)

    questions.sort(key=lambda q: q["id"])
    return questions


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "pdf_path", nargs="?", help="Path to the official olympiad PDF file"
    )
    parser.add_argument(
        "--url",
        help="Download the questions PDF from this URL first, then parse it",
    )
    parser.add_argument(
        "--text",
        help="Path to a plain-text file to parse instead of a PDF "
        "(e.g. source_pdf/extracted_text.txt)",
    )
    parser.add_argument(
        "--out",
        default=str(DATA_DIR / "questions.json"),
        help="Output JSON path (default: data/questions.json)",
    )
    args = parser.parse_args()

    source_url = None
    if args.text:
        full_text = Path(args.text).read_text(encoding="utf-8")
    elif args.url:
        from downloader import download_pdf

        source_url = args.url
        tmp_dir = BASE_DIR / "data" / "imports_tmp"
        local_path = download_pdf(args.url, tmp_dir)
        full_text = extract_text_from_pdf(local_path)
    elif args.pdf_path:
        full_text = extract_text_from_pdf(Path(args.pdf_path))
    else:
        sys.exit("Provide a PDF path, --url <link>, or --text <path>. See --help.")

    questions = parse_full_text(full_text)
    question_set = build_question_set(questions, source_url=source_url)

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8") as f:
        json.dump(question_set, f, ensure_ascii=False, indent=2)

    print(f"Parsed {len(questions)} questions -> {out_path}")
    missing_options = [q["id"] for q in questions if len(q["options"]) != 5]
    if missing_options:
        print(f"WARNING: questions with != 5 options: {missing_options}")


def build_question_set(questions, source_url=None, title=None, time_limit_minutes=120):
    """Wrap a parsed question list in the top-level structure the app expects."""
    return {
        "title": title
        or "Eesti koolinoorte bioloogiaolümpiaad — Piirkonnavoor (gümnaasium)",
        "source_url": source_url,
        "time_limit_minutes": time_limit_minutes,
        "parser_version": PARSER_VERSION,
        "questions": questions,
    }


if __name__ == "__main__":
    main()
