"""原文から用語の候補を取り出し、訳語の案を付ける（翻訳の質の改善 A、2026-11-21）。

長い文書は、並列のパートごとに別々の履歴で訳すため、同じ語の訳し方がパートによって変わることがある。
翻訳を始める前に、文書の中で何度も出てくる語を取り出して訳語を決めておき、用語集としてモデルに渡す。

取り出し方（すべて原文の中の数え方だけで決める。外部の辞書は使わない）:
- 略語の定義：「Multi-Factor Authentication (MFA)」の長い形
- 大文字で始まる語が続く名前：「Conditional Access」「White Rabbit」（文の途中で2回以上）
- 人名など、文の途中でも大文字で始まる1語：「Alice」「Mara」（3回以上）
- ハイフンでつないだ語：「self-attention」「dead-letter」（2回以上）
- 機能語を含まない2〜3語の並び：「clearance program」「upstream server」（3回以上）
- 冠詞のあとによく出てくる1語の名詞：「the sequence」「the recommendation」（6回以上）
"""
from __future__ import annotations

import asyncio
import re
from collections import Counter
from dataclasses import dataclass

from app.translation.engines.base import (
    Delta,
    Done,
    GlossaryEntry,
    KvCacheFull,
    TranslateRequest,
    TranslationEngine,
)
from app.translation.postprocess import _FUNCTION_WORDS, clean

MAX_TERMS = 30

# 冠詞のあとによく出るが、用語ではない語
_COMMON = frozenset(
    "same other first last next following previous rest end beginning way time number case cases use part parts "
    "example examples order fact result results point side top bottom left right new old one two three whole "
    "most more less many much few several various different given above below each own only same "
    "little great large small good long short high low full certain possible important main general "
    "specific single entire whole real best better least second third "
    "thing things moment question questions word words pardon matter sort kind lot bit day days minute minutes "
    "hand hands head eyes voice place world people person life idea reason answer course while".split()
)
_DETERMINERS = frozenset("the a an this that these those each every its their our your".split())
# 名詞句の前に来る語（「the clearance program」「of long-range dependencies」）。不定詞の to は含めない
_BEFORE_NOUN = _DETERMINERS | frozenset("of in on at by for with from into about his her my".split())
# 文の区切りの判定から漏れて（ダッシュや引用符のあと）、文の途中でも大文字で始まることがある語
_SENTENCE_WORDS = frozenset(
    "however then there well oh yes now still perhaps indeed also yet thus therefore instead please why "
    "what come let just even only after before once while because although though since".split()
)
_HYPHEN_COMMON = frozenset("so-called well-known up-to-date long-term short-term built-in".split())

_CODE_SPAN = re.compile(r"`[^`]*`")
_URL = re.compile(r"https?://\S+|<[^>]+>|\[\^[^\]]+\]|§\d+§|\$[^$]*\$")
_MD_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_MD_MARKS = re.compile(r"[*_#>|]+")
_SENT_SPLIT = re.compile(r"(?<=[.!?:;])\s+|\n+")
_TOKEN = re.compile(r"[A-Za-z][A-Za-z'’-]*[A-Za-z]|[A-Za-z]")
_OPENERS = "\"“‘'([{"
_ACRONYM_DEF = re.compile(r"((?:[A-Za-z][A-Za-z-]*\s+){1,7})\(([A-Z][A-Za-z]{1,7}?)s?\)")
_HYPHENATED = re.compile(r"\b[a-z]+(?:-[a-z]+)+\b")


@dataclass
class TermCandidate:
    source: str
    count: int
    kind: str  # acronym / name / hyphen / phrase / noun


def _plain(text: str) -> str:
    text = _CODE_SPAN.sub(" ", text)
    text = _MD_LINK.sub(r"\1", text)
    text = _URL.sub(" ", text)
    return _MD_MARKS.sub(" ", text)


def _is_word(w: str) -> bool:
    return w.lower() not in _FUNCTION_WORDS


def _long_form(words: list[str], acronym: str) -> str | None:
    """「Enable Multi-Factor Authentication」と「MFA」→「Multi-Factor Authentication」。"""
    want = acronym.upper()
    for k in range(1, len(words) + 1):
        tail = words[-k:]
        initials = "".join(part[0] for w in tail for part in w.split("-") if part).upper()
        if initials == want and tail[0].lower() not in _FUNCTION_WORDS:
            return " ".join(tail)
        if len(initials) > len(want):
            break
    return None


def extract_terms(texts: list[str], limit: int = MAX_TERMS) -> list[TermCandidate]:
    """訳す範囲のブロック（見出しを除く）の原文から、用語の候補を多い順に返す。"""
    plain = [_plain(t) for t in texts]
    joined = "\n".join(plain)
    found: dict[str, TermCandidate] = {}

    def add(src: str, count: int, kind: str) -> None:
        key = src.lower()
        if key not in found or found[key].count < count:
            found[key] = TermCandidate(src, count, kind)

    # 略語の定義：かっこの前の語のうち、頭文字が略語と一致する部分を長い形とする
    for m in _ACRONYM_DEF.finditer(joined):
        long = _long_form(m.group(1).split(), m.group(2))
        if long:
            n = len(re.findall(rf"\b{re.escape(long)}\b", joined, re.I)) + len(
                re.findall(rf"\b{re.escape(m.group(2))}\b", joined))
            add(long, n, "acronym")

    caps_phrase: Counter[str] = Counter()
    caps_word: Counter[str] = Counter()
    caps_mid: Counter[str] = Counter()  # 文の途中で大文字で始まっていた回数
    lower_word: Counter[str] = Counter()
    after_det: Counter[str] = Counter()
    ngrams: Counter[str] = Counter()
    phrase_ok: set[str] = set()  # 冠詞・前置詞のあとに出てきたことのある語の並び
    for sent in (s for p in plain for s in _SENT_SPLIT.split(p)):
        ms = list(_TOKEN.finditer(sent))
        toks = [m.group(0) for m in ms]
        # 文頭、かっこ・引用符の直後は、名前でなくても大文字で始まるため数えない
        start = [k == 0 or sent[: ms[k].start()].rstrip()[-1:] in _OPENERS for k in range(len(ms))]

        def cap(k: int) -> bool:
            t = toks[k]
            return (t[0].isupper() and _is_word(t) and len(t) > 1 and "’" not in t and "'" not in t
                    and t.lower() not in _SENTENCE_WORDS)

        # 大文字で始まる語の並び
        i = 0
        while i < len(toks):
            if cap(i) and not start[i]:
                j = i
                while j + 1 < len(toks) and cap(j + 1):
                    j += 1
                run = toks[i : j + 1]
                if 2 <= len(run) <= 4:
                    caps_phrase[" ".join(run)] += 1
                elif len(run) == 1 and not run[0].isupper():
                    caps_mid[run[0]] += 1
                i = j + 1
            else:
                i += 1
        for k, t in enumerate(toks):
            if cap(k) and not t.isupper():
                caps_word[t] += 1  # 文頭も含めて数える（人名は文頭にもよく出てくる）
        for k, t in enumerate(toks):
            if t.islower():
                lower_word[t] += 1
                if k > 0 and toks[k - 1].lower() in _DETERMINERS and len(t) >= 5 and _is_word(t) \
                        and t not in _COMMON and "-" not in t:
                    after_det[t] += 1
        low = [t if t.islower() and _is_word(t) and t not in _COMMON and len(t) >= 3 else None for t in toks]
        for n in (2, 3):
            for k in range(len(low) - n + 1):
                gram = low[k : k + n]
                if all(gram):
                    key = " ".join(gram)  # type: ignore[arg-type]
                    ngrams[key] += 1
                    if k > 0 and toks[k - 1].lower() in _BEFORE_NOUN:
                        phrase_ok.add(key)

    for phrase, n in caps_phrase.items():
        if n >= 2:
            add(phrase, n, "name")
    # 人名など：文の途中でも大文字で始まり、小文字で書かれることがほとんどない語
    for w, n in caps_mid.items():
        total = caps_word[w]
        if total >= 3 and n >= 1 and total >= 2 * lower_word.get(w.lower(), 0):
            add(w, total, "name")
    for w, n in Counter(_HYPHENATED.findall(joined)).items():
        if n >= 2 and w not in _HYPHEN_COMMON:
            add(w, n, "hyphen")
    for g, n in ngrams.items():
        if n >= 3 and g in phrase_ok:
            add(g, n, "phrase")
    for w, n in after_det.items():
        if n >= 6:
            add(w, n, "noun")

    # 複数形は、単数形があればまとめる（「models」→「model」）
    for key in list(found):
        for sing in (key[:-1], key[:-2]) if key.endswith("es") else (key[:-1],) if key.endswith("s") else ():
            if sing in found and sing != key:
                found[sing].count += found.pop(key).count
                break

    # 似た候補を1つにする。別々に訳すと訳語がそろわないため（「self-attention」が「自己注意機構」、
    # 「self-attention layers」が「セルフアテンション層」になった）。多い順に見て、
    # - すでに選んだ候補を含む長い候補は除く（モデルは「self-attention」の訳語から組み立てる）
    # - 長い候補に含まれ、ほとんど同じ回数しか出てこない短い候補は除く（「dead-letter」と「dead-letter queue」）
    items = sorted(found.values(), key=lambda c: (-c.count, -len(c.source)))
    kept: list[TermCandidate] = []

    def inside(short: str, long: str) -> bool:
        return short.lower() != long.lower() and re.search(rf"\b{re.escape(short)}\b", long, re.I) is not None

    for c in items:
        # 名前（大文字で始まる語の並び）は、短い名前を含んでいても別の名前として残す（「White Rabbit」と「Rabbit」）
        if c.kind != "name" and any(inside(k.source, c.source) for k in kept):
            continue
        if any(inside(c.source, k.source) and k.count >= c.count * 0.8 for k in kept):
            continue
        kept.append(c)
    return kept[:limit]


# --- 訳語の案 ----------------------------------------------------------------

_JA = re.compile(r"[぀-ヿ㐀-䶿一-鿿]")
_ITEM = re.compile(r"^\s*(?:[-*・]|\d+[.)])\s*(.+?)\s*$")


async def _complete(engine: TranslationEngine, req: TranslateRequest) -> str:
    for attempt in range(4):
        out: list[str] = []
        try:
            async for ev in engine.stream(req):
                if isinstance(ev, Delta):
                    out.append(ev.text)
                elif isinstance(ev, Done):
                    break
            return clean("".join(out))
        except KvCacheFull:
            if attempt == 3:
                raise
            await asyncio.sleep(3)
    return ""


def _strip_target(t: str) -> str:
    return t.strip().rstrip("。．.、,").strip("「」\"'")


def pick_sample(texts: list[str], terms: list[str], max_chars: int = 1500) -> str:
    """用語が多く出てくる段落を、原文の順に選ぶ（用語の訳語を、文書の中での訳し方に合わせるための見本）。

    まだ見本に含まれていない用語を最も多く含む段落から選び、max_chars に達するか、すべての用語が含まれたら止める。
    表とコードは除く。長すぎる段落（max_chars の半分を超える）も除く。
    """
    pats = {t: re.compile(rf"(?<![A-Za-z0-9]){re.escape(t)}(?![A-Za-z0-9])", re.I) for t in terms}
    cands = [(k, x) for k, x in enumerate(texts)
             if not x.lstrip().startswith(("|", "```", "~~~")) and 40 <= len(x) <= max_chars // 2]
    chosen: list[int] = []
    covered: set[str] = set()
    used = 0
    while True:
        best, best_gain = None, 0
        for k, x in cands:
            if k in chosen or used + len(x) > max_chars:
                continue
            gain = sum(1 for t, p in pats.items() if t not in covered and p.search(x))
            if gain > best_gain:
                best, best_gain = k, gain
        if best is None:
            break
        chosen.append(best)
        used += len(texts[best])
        covered |= {t for t, p in pats.items() if p.search(texts[best])}
    return "\n\n".join(texts[k] for k in sorted(chosen))


async def suggest_translations(
    engine: TranslationEngine,
    terms: list[str],
    target_lang: str,
    source_lang: str | None,
    context: str | None,
    batch: int = MAX_TERMS,  # 一度に訳すと、関連する語の訳語がそろいやすい
    keep_as_is: set[str] | None = None,
    sample: str | None = None,
) -> list[GlossaryEntry]:
    """用語の一覧を箇条書きにして訳し、訳語の案を付ける。行の数が合わなければ、1語ずつ訳す。

    sample（用語が出てくる原文の段落）があれば、先にそれを訳し、その対訳を履歴にして用語を訳す。
    用語だけを訳すと、文書の中での訳し方と食い違うことがあるため（評価で、文書の中では「セルフアテンション」
    と訳すモデルが、用語だけでは「自己注意機構」と訳し、用語集を使った訳文で訳し方が混ざった。2026-11-21）。

    日本語に訳すとき、訳語の案が英語のまま返ってきた語は、1語だけで訳し直す。それでも英語のままなら、
    名前・略語（keep_as_is）はそのまま、それ以外は訳語を空にする（評価で、英語のままの訳語を用語集に入れると、
    「service」「dead-letter」が訳文でも英語のまま残った）。訳語が空の用語は、用語集に入れない。
    """
    keep = keep_as_is or set()
    history: list[tuple[str, str]] = []
    if sample:
        done = await _complete(engine, TranslateRequest(
            text=sample, target_lang=target_lang, source_lang=source_lang, context=context,
            max_tokens=len(sample) // 2 + 128))
        if done and (target_lang != "ja" or _JA.search(done)):
            history = [(sample, done)]

    async def one(term: str) -> str:
        r = await _complete(engine, TranslateRequest(text=term, target_lang=target_lang, source_lang=source_lang,
                                                     context=context, history=history, max_tokens=48))
        return _strip_target(r.splitlines()[0] if r else "")

    out: list[GlossaryEntry] = []
    for i in range(0, len(terms), batch):
        group = terms[i : i + batch]
        text = "\n".join(f"- {t}" for t in group)
        req = TranslateRequest(text=text, target_lang=target_lang, source_lang=source_lang, context=context,
                               history=history, max_tokens=64 + 24 * len(group))
        lines = [m.group(1) for ln in (await _complete(engine, req)).splitlines() if (m := _ITEM.match(ln))]
        if len(lines) == len(group):
            out += [GlossaryEntry(source=s, target=_strip_target(t)) for s, t in zip(group, lines)]
        else:
            out += [GlossaryEntry(source=s, target=await one(s)) for s in group]

    if target_lang == "ja":
        for e in out:
            if _JA.search(e.target) or e.source in keep:
                continue
            again = await one(e.source)
            e.target = again if _JA.search(again) else ""
    return out
