"""
answer_key_parser.py
=====================
Extracts the official answer key (question number -> correct letter) from
the "vastuste leht" (answer sheet) PDFs published by TÜ Teaduskool, such as:

    TK_EBO_GÜMN_PV_vastused_2024_25.pdf

That document lays the 50 answers out as a two-column table:

    Küsimuse   VASTUS   Punktide arv    Küsimuse   VASTUS   Punktide arv
    number     (täht)   (0 või 1)       number     (täht)   (0 või 1)
    1. A                                26. C
    2. C                                27. C
    ...

When pdfplumber extracts the text, the two columns interleave line by line
(e.g. "1. A 26. C"), and a few stray labels ("Punkte kokku:", "Parandaja
nimi ja allkiri:") get mixed in near the bottom because of their position on
the page. The parser below simply looks for every "<number>. <letter A-E>"
pattern in the extracted text, which is robust to that noise, then keeps
results within the expected question range.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

# "12. C", "7.  A", etc. Requires the letter to be followed by a
# non-letter (space, newline, end of string) so we don't match inside words.
QA_PATTERN = re.compile(r"(?<!\d)(\d{1,3})\.\s*([A-J])(?![A-Za-z])")  # F-J: one 2018/19 question


def parse_answer_key_text(text: str, num_questions: int | None = None) -> dict:
    """
    Returns {"1": "A", "2": "C", ...} extracted from raw answer-sheet text.
    If num_questions is given, matches for question numbers outside
    1..num_questions are discarded (they're almost always noise, e.g. a
    year number like "2025" never matches since it requires a following
    'A'-'E' letter, but this is an extra safety net).
    """
    text = text.replace("\r\n", "\n").replace("\u00a0", " ")
    answers = {}
    for match in QA_PATTERN.finditer(text):
        qnum_str, letter = match.group(1), match.group(2)
        qnum = int(qnum_str)
        if num_questions and not (1 <= qnum <= num_questions):
            continue
        # Keep the first occurrence found for a given question number.
        if qnum_str not in answers:
            answers[qnum_str] = letter
    return answers


def parse_answer_key_pdf(pdf_path, num_questions: int | None = None) -> dict:
    try:
        import pdfplumber
    except ImportError:
        sys.exit(
            "pdfplumber is required to parse a PDF.\n"
            "Install it with:  pip install pdfplumber --break-system-packages"
        )

    text_parts = []
    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            text_parts.append(page.extract_text() or "")
    full_text = "\n".join(text_parts)
    return parse_answer_key_text(full_text, num_questions=num_questions)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("pdf_path", nargs="?", help="Path to the official answer-key PDF")
    ap.add_argument("--text", help="Path to a plain-text dump to parse instead of a PDF")
    ap.add_argument("--num-questions", type=int, default=None)
    ap.add_argument("--out", help="Write result as JSON to this path instead of stdout")
    args = ap.parse_args()

    if args.text:
        full_text = Path(args.text).read_text(encoding="utf-8")
        answers = parse_answer_key_text(full_text, num_questions=args.num_questions)
    elif args.pdf_path:
        answers = parse_answer_key_pdf(args.pdf_path, num_questions=args.num_questions)
    else:
        sys.exit("Provide either a PDF path or --text <path>. See --help.")

    result = json.dumps(answers, ensure_ascii=False, indent=2, sort_keys=True)
    if args.out:
        Path(args.out).write_text(result, encoding="utf-8")
        print(f"Parsed {len(answers)} answers -> {args.out}")
    else:
        print(result)
        print(f"\nParsed {len(answers)} answers.", file=sys.stderr)


if __name__ == "__main__":
    main()
