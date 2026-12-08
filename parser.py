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

# Matches "Küsimus <n>" markers
QUESTION_MARKER_RE = re.compile(r"Küsimus\s+(\d+)\s*\n")

# Matches an answer option starting a line: "A. text", "B. text", ...
OPTION_RE = re.compile(
    r"^([A-E])\.\s+(.*?)(?=\n[A-E]\.\s|\Z)", re.MULTILINE | re.DOTALL
)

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
            page_text = page.extract_text() or ""
            text_parts.append(page_text)
    return "\n".join(text_parts)


def split_into_sections(full_text: str):
    """
    Returns a list of (section_roman, section_title, section_text) tuples,
    where section_text is everything up to (but not including) the next
    section heading.
    """
    matches = list(SECTION_RE.finditer(full_text))
    sections = []
    for i, m in enumerate(matches):
        roman, title = m.group(1), m.group(2).strip()
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(full_text)
        sections.append((roman, title, full_text[start:end]))
    return sections


def parse_question_block(qnum: int, block: str, section_title: str, section_roman: str = None):
    """Parse a single question's text block into a structured dict."""
    block = block.strip()

    # Find where the options start (first "A. " at the beginning of a line)
    first_option_match = re.search(r"^A\.\s+", block, re.MULTILINE)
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
        text = re.sub(r"\s*\n\s*", " ", text).strip()
        options[letter] = text

    # Collapse internal newlines in the stem but keep it readable
    stem_clean = re.sub(r"\s*\n\s*", " ", stem).strip()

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

    sections = split_into_sections(full_text)
    if not sections:
        sys.exit("Could not find any section headings (I, II, III, ...) in the text.")

    questions = []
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
            parsed = parse_question_block(qnum, block, title, roman)
            if parsed:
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
        "questions": questions,
    }


if __name__ == "__main__":
    main()
