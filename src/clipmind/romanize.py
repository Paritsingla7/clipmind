"""Turn Devanagari words into casual Roman Hinglish ("क्या बात है भाई" -> "kya baat hai bhai").

Primary: one LLM call per job with the de-duplicated vocabulary. Fallback: a small rule-based
transliterator (inherent 'a' + final-schwa deletion), good enough to stay readable.
"""
from __future__ import annotations

import logging
import re
import unicodedata

from .models import Candidate

log = logging.getLogger(__name__)
DEV = re.compile(r"[ऀ-ॿ]")
DEV_RUN = re.compile(r"[ऀ-ॿ]+")

_V = {"अ": "a", "आ": "aa", "इ": "i", "ई": "ee", "उ": "u", "ऊ": "oo", "ऋ": "ri", "ए": "e", "ऐ": "ai",
      "ओ": "o", "औ": "au", "ऑ": "o", "ऍ": "e"}
_M = {"ा": "aa", "ि": "i", "ी": "ee", "ु": "u", "ू": "oo", "ृ": "ri", "े": "e", "ै": "ai", "ो": "o",
      "ौ": "au", "ॉ": "o", "ॅ": "e"}
_C = {"क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "n", "च": "ch", "छ": "chh", "ज": "j", "झ": "jh",
      "ञ": "n", "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n", "त": "t", "थ": "th", "द": "d",
      "ध": "dh", "न": "n", "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m", "य": "y", "र": "r",
      "ल": "l", "व": "v", "श": "sh", "ष": "sh", "स": "s", "ह": "h", "क़": "q", "ख़": "kh", "ग़": "gh",
      "ज़": "z", "ड़": "d", "ढ़": "rh", "फ़": "f", "य़": "y"}
_NUKTA, _VIRAMA = "़", "्"
_SIGNS = {"ं": "n", "ँ": "n", "ः": "h", "।": ".", "॥": "."}


def rule_based(word: str) -> str:
    out: list[str] = []
    # one spelling per letter: precomposed nukta letters (U+0958-095F, e.g. the "d" in padega) become
    # base letter + nukta, which is what the tables use
    chars = list(unicodedata.normalize("NFD", word))
    i = 0
    while i < len(chars):
        ch = chars[i]
        if i + 1 < len(chars) and chars[i + 1] == _NUKTA:
            ch, i = ch + _NUKTA, i + 1
        if ch in _C:
            out.append(_C[ch])
            nxt = chars[i + 1] if i + 1 < len(chars) else ""
            if nxt in _M:
                out.append(_M[nxt])
                i += 1
            elif nxt == _VIRAMA:
                i += 1
            else:
                out.append("a")  # inherent vowel, trimmed below at word end
        elif ch in _V:
            out.append(_V[ch])
        elif ch in _SIGNS:
            out.append(_SIGNS[ch])
        elif ch in _M:
            out.append(_M[ch])
        else:
            out.append(ch)
        i += 1
    s = "".join(out)
    s = re.sub(r"(?<=[^aeiou\W])a(?=\W*$)", "", s) if len(s) > 2 else s  # final schwa deletion
    for a, b in (("aaee", "ai"), ("aae", "aaye"), ("ee$", "i"), ("een$", "in"), ("yaa$", "ya"),
                 ("(?<=..)aa$", "a")):
        s = re.sub(a, b, s)
    return s


def _run(run: str, mapping: dict[str, str] | None = None) -> str:
    """One run of Devanagari letters in Roman script. A lone consonant inside a Latin word carries no vowel
    of its own ("laड़ki" -> "ladki")."""
    return (mapping or {}).get(run) or _C.get(run) or rule_based(run)


_JUNK = re.compile(r"[\u2047\u2048\u2049\ufffd]")


def clean_word(text: str) -> str:
    """Strip leading punctuation and odd glyphs; transliterate any Devanagari left over."""
    t = _JUNK.sub("", text).lstrip(".,;:!?।")
    t = t.replace("।", ".")
    if DEV.search(t):
        t = DEV_RUN.sub(lambda m: _run(m.group(0)), unicodedata.normalize("NFD", t))
    return t


def romanize_candidates(cands: list[Candidate], judge=None) -> bool:
    """Rewrite Devanagari words in place. Returns True if anything was romanized."""
    # each run of Devanagari letters is romanized where it stands, so Latin letters around it keep their place
    vocab = sorted({run for c in cands for w in c.words
                    for run in DEV_RUN.findall(unicodedata.normalize("NFD", w.text))})
    if not vocab:
        for c in cands:
            for w in c.words:
                w.text = clean_word(w.text)
            c.words = [w for w in c.words if w.text]
            c.transcript = " ".join(w.text for w in c.words)
        return False
    mapping: dict[str, str] = {}
    if judge is not None and getattr(judge, "enabled", False):
        for i in range(0, len(vocab), 400):
            chunk = vocab[i:i + 400]
            mapping.update(judge.romanize_words(chunk))
    for c in cands:
        for w in c.words:
            if DEV.search(w.text):
                text = DEV_RUN.sub(lambda m: _run(m.group(0), mapping), unicodedata.normalize("NFD", w.text))
                # the AI's answer can still hold Devanagari ("laड़ki"); clean_word removes what is left
                w.text = clean_word(text)
        c.transcript = " ".join(w.text for w in c.words)
    return True
