"""
topics.py
=========
Maps the sections of every imported exam onto a fixed list of olympiad topics
("teemad"), so that questions on the same topic can be pooled across years.

How a section is matched to a topic
-----------------------------------
The olympiad papers always use the same section ORDER, numbered with Roman
numerals:

    I    Rakubioloogia ja biokeemia
    II   Evolutsioon ja biosüstemaatika
    III  Taimede anatoomia ja füsioloogia
    IV   Loomade anatoomia ja füsioloogia
    V    Geneetika
    VI   Ökoloogia ja etoloogia

The NAME of a section can change a little between years, so:

1. The Roman numeral decides the topic (I -> topic 1, II -> topic 2, ...).
2. The section name is used only as a cross-check: if the name clearly
   belongs to ONE other topic (e.g. section "II" is called "Taimefüsioloogia"),
   the name wins and a warning is recorded so you can check it.
3. A section number beyond the known list becomes its own new topic, named
   after the section.

Older sets that were imported before the Roman numeral was saved get it
reconstructed from the order in which the sections appear (first section = I,
second = II, ...), which is exactly the rule above.
"""

import re

ROMAN = ["I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X"]

# key, official name, keywords that identify the topic from a section name
TOPICS = [
    ("rakubioloogia", "Rakubioloogia ja biokeemia", ("rakk", "raku", "biokeem", "molekul")),
    ("evolutsioon", "Evolutsioon ja biosüstemaatika", ("evolutsio", "süstemaat", "taksonoom", "fülogenee")),
    ("taimed", "Taimede anatoomia ja füsioloogia", ("taim", "botaanika")),
    ("loomad", "Loomade anatoomia ja füsioloogia", ("loom", "inimese", "zooloog")),
    ("geneetika", "Geneetika", ("geneetika", "pärilik")),
    ("okoloogia", "Ökoloogia ja etoloogia", ("ökoloog", "etoloog", "käitumi", "keskkon")),
]
TOPIC_NAMES = {key: name for key, name, _ in TOPICS}
TOPIC_ORDER = {key: i for i, (key, _, _) in enumerate(TOPICS)}


def _keyword_matches(section_name):
    low = section_name.lower()
    return [key for key, _, words in TOPICS if any(w in low for w in words)]


def _slug(text):
    return re.sub(r"[^a-z0-9õäöüšž]+", "_", text.lower()).strip("_") or "muu"


def resolve_topic(roman, section_name):
    """
    Returns (topic_key, topic_name, warning_or_None) for one exam section.
    """
    pos = ROMAN.index(roman) if roman in ROMAN else None
    by_number = TOPICS[pos][0] if pos is not None and pos < len(TOPICS) else None
    by_name = _keyword_matches(section_name or "")

    if by_number and (not by_name or by_number in by_name):
        return by_number, TOPIC_NAMES[by_number], None
    if len(by_name) == 1:
        warn = None
        if by_number:
            warn = (f"Osa {roman} „{section_name}“ ei vasta tavapärasele teemale "
                    f"„{TOPIC_NAMES[by_number]}“ — paigutasin nime järgi teemasse "
                    f"„{TOPIC_NAMES[by_name[0]]}“.")
        return by_name[0], TOPIC_NAMES[by_name[0]], warn
    if by_number:
        return by_number, TOPIC_NAMES[by_number], None
    # Unknown extra section -> its own topic
    return "x_" + _slug(section_name), section_name, None


def section_romans(questions):
    """
    {section_name: roman} for one exam. Uses the saved "section_roman" when
    present, otherwise numbers the sections in order of appearance.
    """
    result = {}
    ordered = sorted(questions, key=lambda q: int(q["id"]))
    for q in ordered:
        name = q.get("section", "")
        if name in result:
            continue
        roman = q.get("section_roman")
        if not roman:
            n = len(result)
            roman = ROMAN[n] if n < len(ROMAN) else str(n + 1)
        result[name] = roman
    return result


def tag_questions(questions):
    """
    Adds "topic" and "topic_name" to every question (in place) and returns
    a list of warnings about sections whose name didn't match their number.
    """
    romans = section_romans(questions)
    resolved = {name: resolve_topic(r, name) for name, r in romans.items()}
    for q in questions:
        key, tname, _ = resolved[q.get("section", "")]
        q["topic"] = key
        q["topic_name"] = tname
        q.setdefault("section_roman", romans[q.get("section", "")])
    return [w for _, _, w in resolved.values() if w]


# --------------------------------------------------------------------------
# Questions that only make sense together with the previous one
# --------------------------------------------------------------------------
_REFERS_BACK_RE = re.compile(
    r"\b(eelmise|eelneva|eelnenud|eelmises|eelnevas|eespool toodud)\s+(küsimus|ülesan)",
    re.IGNORECASE,
)


def refers_to_previous(question):
    return bool(_REFERS_BACK_RE.search(question.get("question", "")))


def group_linked(questions):
    """
    Splits an exam's questions (in original order) into groups that must stay
    together: a question that says "eelmise küsimuse ..." is kept right after
    the question it refers to, even when the training set is shuffled.
    """
    groups = []
    for q in sorted(questions, key=lambda q: int(q["id"])):
        if groups and refers_to_previous(q) and int(groups[-1][-1]["id"]) == int(q["id"]) - 1:
            groups[-1].append(q)
        else:
            groups.append([q])
    return groups
