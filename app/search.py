"""Keyword search over the brain's pages, in Hebrew and English.

Hebrew attaches small words to the front of the next word (ו, ה, ב, ל, מ, כ, ש), so a query
word is also tried without those prefixes, and pages are matched by substring so that
"חינוך" finds "והחינוך". Vowel points and final letter forms are normalized away.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

_NIQQUD = re.compile(r"[֑-ׇ]")
_FINALS = str.maketrans("ךםןףץ", "כמנפצ")
_QUOTES = str.maketrans({"״": '"', "׳": "'", "“": '"', "”": '"', "‘": "'", "’": "'"})
_WORD = re.compile(r"[\w֐-׿]+(?:['\"][\w֐-׿]+)*")
_HEBREW = re.compile(r"[א-ת]")
_PREFIX_LETTERS = "והבלמכש"


def normalize(text: str) -> str:
    text = _NIQQUD.sub("", text).translate(_FINALS).translate(_QUOTES)
    return text.lower()


def variants(term: str) -> list[str]:
    """The term plus versions with up to two Hebrew prefix letters removed."""
    out = [term]
    if _HEBREW.search(term):
        stripped = term
        for _ in range(2):
            if len(stripped) >= 4 and stripped[0] in _PREFIX_LETTERS:
                stripped = stripped[1:]
                out.append(stripped)
            else:
                break
    return out


def parse_query(query: str) -> tuple[list[str], list[str]]:
    """Split a query into quoted phrases and single words, all normalized."""
    q = normalize(query)
    phrases = [p.strip() for p in re.findall(r'"([^"]+)"', q) if p.strip()]
    rest = re.sub(r'"[^"]*"', " ", q)
    words = [w for w in _WORD.findall(rest) if len(w) >= 2]
    return phrases, words


@dataclass
class Hit:
    path: str
    title: str
    score: float
    snippet: str
    line: int


def title_of(path: str, text: str) -> str:
    for line in text.splitlines()[:20]:
        if line.startswith("# "):
            return line[2:].strip()
    return path.rsplit("/", 1)[-1]


class Index:
    """A small in-memory index, refreshed per file when its git revision changes."""

    def __init__(self) -> None:
        self._docs: dict[str, tuple[str, str, str, str]] = {}  # path -> (rev, text, norm, title)

    def revision(self, path: str) -> str | None:
        cached = self._docs.get(path)
        return cached[0] if cached else None

    def update(self, path: str, revision: str, text: str) -> None:
        cached = self._docs.get(path)
        if cached and cached[0] == revision:
            return
        self._docs[path] = (revision, text, normalize(text), title_of(path, text))

    def retain(self, paths: set[str]) -> None:
        for path in list(self._docs):
            if path not in paths:
                del self._docs[path]

    def search(self, query: str, limit: int = 8) -> list[Hit]:
        phrases, words = parse_query(query)
        if not phrases and not words:
            return []
        terms = [[p] for p in phrases] + [variants(w) for w in words]
        n_docs = max(len(self._docs), 1)

        # How many pages each term appears in, to weight rare words higher.
        doc_freq = []
        for forms in terms:
            df = sum(1 for _, _, norm, _ in self._docs.values() if any(f in norm for f in forms))
            doc_freq.append(df)

        hits: list[Hit] = []
        for path, (_, text, norm, title) in self._docs.items():
            norm_title = normalize(title) + " " + normalize(path)
            score = 0.0
            matched = 0
            best_term = None
            best_weight = -1.0
            for forms, df in zip(terms, doc_freq):
                count = max(norm.count(f) for f in forms)
                if count == 0:
                    continue
                matched += 1
                idf = math.log(1 + n_docs / max(df, 1))
                score += idf * (1 + math.log(count))
                if any(f in norm_title for f in forms):
                    score += 3 * idf
                if idf > best_weight:
                    best_weight, best_term = idf, forms
            if matched == 0:
                continue
            score *= matched / len(terms)  # pages with all the words rank first
            snippet, line_no = _snippet(text, best_term or [])
            hits.append(Hit(path, title, round(score, 3), snippet, line_no))
        hits.sort(key=lambda h: h.score, reverse=True)
        return hits[:limit]


def _snippet(text: str, forms: list[str], width: int = 240) -> tuple[str, int]:
    lines = text.splitlines()
    for i, line in enumerate(lines):
        norm = normalize(line)
        for form in forms:
            pos = norm.find(form)
            if pos >= 0:
                start = max(0, pos - width // 3)
                piece = line[start : start + width].strip()
                prefix = "…" if start > 0 else ""
                suffix = "…" if start + width < len(line) else ""
                return f"{prefix}{piece}{suffix}", i + 1
    first = next((ln for ln in lines if ln.strip() and not ln.startswith("#")), "")
    return first[:width], 1
