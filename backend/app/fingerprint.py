"""Content fingerprinting and substantive-change detection.

Requirement: an answer must not be treated as "updated" because the HTML
changed, an image finished loading, or punctuation was tweaked. So we build a
*normalised body fingerprint* and compare semantics-bearing tokens.
"""
from __future__ import annotations

import difflib
import hashlib
import html
import re
import unicodedata
from dataclasses import dataclass, asdict
from typing import Iterable

TAG_RE = re.compile(r"<[^>]+>")
PLACEHOLDER_RE = re.compile(r"\[(图片|视频|公式|动图|image|video)\]", re.I)
URL_RE = re.compile(r"https?://[\w\-./%?=&#:+~@!$'()*,;]+", re.I)
NUM_RE = re.compile(r"\d+(?:[.,]\d+)*%?")
WS_RE = re.compile(r"\s+")
# punctuation (ASCII + CJK) is cosmetic for our purposes
PUNCT_RE = re.compile(
    r"[\s!-/:-@\[-`{-~\u2000-\u206f\u3000-\u303f\uff00-\uffef\u00b7\u2026]+"
)


def strip_markup(raw: str) -> str:
    text = raw or ""
    text = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", text)
    text = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>", "\n", text)
    text = TAG_RE.sub(" ", text)
    text = html.unescape(text)
    return text


def normalize_text(raw: str) -> str:
    """Normalised body text: markup, placeholders, punctuation and case removed."""
    text = strip_markup(raw)
    text = PLACEHOLDER_RE.sub(" ", text)
    text = unicodedata.normalize("NFKC", text)
    text = text.lower()
    text = PUNCT_RE.sub(" ", text)
    return WS_RE.sub(" ", text).strip()


def _tokens(norm: str) -> list[str]:
    """CJK -> per-character tokens, latin/digits -> word tokens."""
    return re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]", norm)


def _shingles(tokens: list[str], k: int = 4) -> set[str]:
    if len(tokens) <= k:
        return {"".join(tokens)} if tokens else set()
    return {"".join(tokens[i : i + k]) for i in range(len(tokens) - k + 1)}


def _simhash(shingles: Iterable[str], bits: int = 64) -> int:
    vec = [0] * bits
    for sh in shingles:
        h = int.from_bytes(hashlib.blake2b(sh.encode("utf-8"), digest_size=8).digest(), "big")
        for i in range(bits):
            vec[i] += 1 if (h >> i) & 1 else -1
    out = 0
    for i in range(bits):
        if vec[i] > 0:
            out |= 1 << i
    return out


def hamming(a: int, b: int) -> int:
    return bin(a ^ b).count("1")


@dataclass
class Fingerprint:
    sha256: str          # fingerprint of the *normalised* body
    raw_sha256: str      # fingerprint of the raw payload (diagnostics only)
    simhash: int
    char_len: int
    token_count: int
    url_count: int
    number_count: int
    normalized: str = ""

    def as_dict(self, include_text: bool = False) -> dict:
        d = asdict(self)
        d["simhash"] = str(self.simhash)
        if not include_text:
            d.pop("normalized", None)
        return d


def fingerprint(raw: str) -> Fingerprint:
    plain = strip_markup(raw)
    norm = normalize_text(raw)
    toks = _tokens(norm)
    return Fingerprint(
        sha256=hashlib.sha256(norm.encode("utf-8")).hexdigest(),
        raw_sha256=hashlib.sha256((raw or "").encode("utf-8")).hexdigest(),
        simhash=_simhash(_shingles(toks)),
        char_len=len(norm),
        token_count=len(toks),
        url_count=len(set(URL_RE.findall(plain))),
        number_count=len(NUM_RE.findall(plain)),
        normalized=norm,
    )


CHANGE_NONE = "none"
CHANGE_COSMETIC = "cosmetic"
CHANGE_SUBSTANTIVE = "substantive"


@dataclass
class ChangeReport:
    kind: str
    similarity: float
    char_delta: int
    url_delta: int
    number_delta: int
    reason: str

    @property
    def substantive(self) -> bool:
        return self.kind == CHANGE_SUBSTANTIVE

    def as_dict(self) -> dict:
        d = asdict(self)
        d["substantive"] = self.substantive
        return d


def compare(old: Fingerprint, new: Fingerprint, *, ratio_gate: float = 0.08,
            char_gate: int = 80, min_ratio_len: int = 120) -> ChangeReport:
    """Classify the difference between two fingerprints of the same answer.

    Rules (documented in docs/ALGORITHM.md):
      * identical raw payload                    -> none
      * identical normalised body, raw differs   -> cosmetic (punctuation/markup/images)
      * similarity below ratio_gate on a long enough body -> substantive
      * absolute length / citation / data changes -> substantive
      * on short bodies (< min_ratio_len) the ratio is not applied, because a
        one-character swap in a 60-char excerpt is not evidence of new information.
    """
    if old.sha256 == new.sha256 and old.raw_sha256 == new.raw_sha256:
        return ChangeReport(CHANGE_NONE, 1.0, 0, 0, 0, "内容完全一致，未发生任何变化")
    if old.sha256 == new.sha256:
        return ChangeReport(CHANGE_COSMETIC, 1.0, 0, 0, 0,
                            "原始 HTML 有变化但正文指纹一致（标点/格式/图片加载等非实质编辑）")

    sim = difflib.SequenceMatcher(None, old.normalized, new.normalized).ratio()
    char_delta = new.char_len - old.char_len
    url_delta = new.url_count - old.url_count
    number_delta = new.number_count - old.number_count

    triggers = []
    comparable = min(old.char_len, new.char_len) >= min_ratio_len
    if comparable and (1.0 - sim) >= ratio_gate:
        triggers.append(f"正文差异度 {1 - sim:.1%} ≥ 阈值 {ratio_gate:.0%}")
    if abs(char_delta) >= char_gate:
        triggers.append(f"正文长度变化 {char_delta:+d} 字符")
    if url_delta > 0:
        triggers.append(f"新增 {url_delta} 处引用链接")
    if number_delta >= (3 if comparable else 2):
        triggers.append(f"新增 {number_delta} 处数据/数字")

    if triggers:
        return ChangeReport(CHANGE_SUBSTANTIVE, sim, char_delta, url_delta,
                            number_delta, "；".join(triggers))
    if not comparable:
        return ChangeReport(
            CHANGE_COSMETIC, sim, char_delta, url_delta, number_delta,
            f"短文（<{min_ratio_len} 字）不适用比例判定，仅 {1 - sim:.2%} 的字符差异，"
            "视为编辑校对")
    return ChangeReport(
        CHANGE_COSMETIC, sim, char_delta, url_delta, number_delta,
        f"正文仅有 {1 - sim:.2%} 的微小差异，判定为非实质编辑",
    )


def near_duplicate(a: Fingerprint, b: Fingerprint, *, max_distance: int = 6) -> bool:
    """Cheap cross-answer duplicate check (used by the radar deduplicator)."""
    return hamming(a.simhash, b.simhash) <= max_distance
