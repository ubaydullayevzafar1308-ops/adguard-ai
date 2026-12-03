"""Нормализация текста — раздел 6.2 ТЗ (общая для всех модулей).

``normalize(text) -> NormalizedText`` с полями ``original``, ``clean``, ``flags`` (+ ``spans`` и ``changes``
для подсветки фрагментов в исходном тексте).

Порядок обработки каждого «слова» (последовательности непробельных символов) исходного текста:

1. склейка слов, разбитых пробелами/точками по одной букве: ``к а з и н о``, ``к.а.з.и.н.о`` (п. 3 ТЗ);
2. апострофы ``ʻ ʼ ' ‘ ’ ` ´`` -> ``'`` (п. 2), NFKC (полноширинные и «математические» буквы -> обычные);
3. удаление символов внутри слов: невидимые символы, ``* _ ~ ^ | • ·``, эмодзи между буквами;
   leet: ``k@zino`` -> ``kazino``, ``kaz1no`` -> ``kazino`` (п. 3);
4. гомоглифы: латинская ``a`` в кириллическом слове и наоборот приводятся к основному алфавиту слова (п. 3);
   ``flags.mixed_script`` — если в одном слове были и кириллица, и латиница (п. 4);
5. нижний регистр (п. 2);
6. транслитерация узбекской и русской кириллицы в узбекскую латиницу (п. 1): ў->o', қ->q, ғ->g', ҳ->h,
   ш->sh, ч->ch, ё->yo, ю->yu, я->ya, ц->ts, е->ye в начале слова и после гласной, ъ->', ь->"" …;
7. всё, кроме букв, цифр, внутрисловного апострофа и ведущего ``#``, становится пробелом.

``flags.obfuscated = True``, если шаги 1, 3 или 4 что-то изменили (п. 4).

Ссылки, домены, e-mail, @упоминания и имена ботов (…bot) не деобфусцируются: ``t.me/daryo``, ``1xbet.com``
остаются как есть (в нижнем регистре).

Термины словарей нормализуются той же функцией: ``normalize(term).clean`` (или ``normalize_term``),
поэтому русское «Казино», узбекское «казино» и «kazino» совпадают.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

# --------------------------------------------------------------------------- таблицы

APOSTROPHES = "ʻʼ'‘’`´ʹʽ′"
_APOS_TRANS = str.maketrans({ch: "'" for ch in APOSTROPHES})

_VOWELS_CYR = set("аеёиоуўэюяыі")

#: Кириллица -> узбекская латиница (общая таблица для узбекского и русского; оригинал хранится отдельно).
CYR_TO_LAT: dict[str, str] = {
    "а": "a", "б": "b", "в": "v", "г": "g", "ғ": "g'", "д": "d", "е": "e", "ё": "yo", "ж": "j",
    "з": "z", "и": "i", "й": "y", "к": "k", "қ": "q", "л": "l", "м": "m", "н": "n", "о": "o",
    "п": "p", "р": "r", "с": "s", "т": "t", "у": "u", "ў": "o'", "ф": "f", "х": "x", "ҳ": "h",
    "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sh", "ъ": "'", "ы": "i", "ь": "", "э": "e", "ю": "yu",
    "я": "ya",
    # соседние алфавиты (каракалпакский, казахский, украинский) — для устойчивости
    "і": "i", "ї": "yi", "є": "ye", "ґ": "g", "ә": "a", "ө": "o'", "ү": "u", "ұ": "u", "ң": "ng",
    "һ": "h", "ҷ": "j", "ӣ": "i", "ӯ": "u",
}  # fmt: skip

#: Латинская буква -> визуально такая же кириллическая (для кириллических слов).
LAT_TO_CYR_HOMO: dict[str, str] = {
    "a": "а", "c": "с", "e": "е", "o": "о", "p": "р", "x": "х", "y": "у", "k": "к", "i": "і",
    "A": "А", "B": "В", "C": "С", "E": "Е", "H": "Н", "K": "К", "M": "М", "O": "О", "P": "Р",
    "T": "Т", "X": "Х", "Y": "У",
}  # fmt: skip

#: Кириллическая буква -> визуально такая же латинская (для латинских слов).
CYR_TO_LAT_HOMO: dict[str, str] = {
    "а": "a", "с": "c", "е": "e", "о": "o", "р": "p", "х": "x", "у": "y", "к": "k", "і": "i",
    "ј": "j", "ѕ": "s", "ԁ": "d", "һ": "h", "ԛ": "q", "ԝ": "w",
    "А": "A", "В": "B", "С": "C", "Е": "E", "Н": "H", "К": "K", "М": "M", "О": "O", "Р": "P",
    "Т": "T", "Х": "X", "У": "Y", "Ѕ": "S", "Ј": "J", "І": "I",
}  # fmt: skip

#: leet-замены внутри слова (только между буквами / после буквы)
LEET_LAT = {"@": "a", "$": "s", "0": "o", "1": "i", "3": "e"}
LEET_CYR = {"@": "а", "$": "с", "0": "о", "3": "з"}

#: символы, которые удаляются, если стоят между буквами одного слова
INNER_NOISE = set("*~^|•·¦⋅∙")
#: разделители при «побуквенном» написании: к.а.з.и.н.о / k-a-z-i-n-o / к_а_з
SPELL_SEPARATORS = ".-_*·•|/\\"
_EDGE_PUNCT = "\"'«»„“”()[]{}<>,;:!?…—–"
_INVISIBLE_CATEGORIES = {"Cf"}  # zero-width space/joiner, soft hyphen, BOM и т.п.

_URL_RE = re.compile(r"^(?:[a-z][a-z0-9+.\-]*://|www\.)", re.IGNORECASE)
_EMAIL_RE = re.compile(r"^[\w.+\-]+@[\w\-]+(?:\.[\w\-]+)+$")
_DOMAIN_RE = re.compile(r"^[\w\-]+(?:\.[\w\-]+)*\.[a-z]{2,24}(?:[/?#:]\S*)?$", re.IGNORECASE)
_MENTION_RE = re.compile(r"^@[A-Za-z0-9_]{2,}$")
_BOTNAME_RE = re.compile(r"^@?[A-Za-z0-9_]{1,}bot$", re.IGNORECASE)
_TOKEN_RE = re.compile(r"\S+")


# --------------------------------------------------------------------------- результат


@dataclass(frozen=True, slots=True)
class TextFlags:
    mixed_script: bool = False
    obfuscated: bool = False


@dataclass(frozen=True, slots=True)
class TokenSpan:
    """Слово ``clean`` и диапазон ``original[start:end]``, из которого оно получено (для подсветки)."""

    start: int
    end: int
    clean: str


@dataclass(frozen=True, slots=True)
class NormalizedText:
    original: str
    clean: str
    flags: TextFlags = field(default_factory=TextFlags)
    spans: tuple[TokenSpan, ...] = ()
    #: что изменила деобфускация: пары (фрагмент оригинала, результат) — для объяснения признака obfuscation
    changes: tuple[tuple[str, str], ...] = ()

    @property
    def words(self) -> list[str]:
        return self.clean.split()

    def find_original(self, clean_fragment: str) -> tuple[int, int] | None:
        """Найти в ``original`` диапазон, соответствующий фрагменту ``clean`` (последовательность слов)."""
        target = clean_fragment.split()
        if not target:
            return None
        words = [s.clean for s in self.spans]
        n = len(target)
        for i in range(len(words) - n + 1):
            if words[i : i + n] == target:
                return self.spans[i].start, self.spans[i + n - 1].end
        return None


# --------------------------------------------------------------------------- вспомогательные


def _script(ch: str) -> str | None:
    """'cyr' / 'lat' / None для небуквенных и прочих алфавитов."""
    if not ch.isalpha():
        return None
    o = ord(ch)
    if 0x0400 <= o <= 0x052F or 0x1C80 <= o <= 0x1C8F or 0x2DE0 <= o <= 0x2DFF or 0xA640 <= o <= 0xA69F:
        return "cyr"
    if ch.isascii() or 0x00C0 <= o <= 0x024F or 0x1E00 <= o <= 0x1EFF:
        return "lat"
    return None


def _strip_edges(token: str) -> tuple[str, str, str]:
    """Отделить обрамляющую пунктуацию: ('«', 'слово', '»,')."""
    start, end = 0, len(token)
    while start < end and token[start] in _EDGE_PUNCT:
        start += 1
    while end > start and token[end - 1] in _EDGE_PUNCT:
        end -= 1
    return token[:start], token[start:end], token[end:]


def _letter_segments(core: str) -> list[str] | None:
    """Если слово состоит только из букв и разделителей побуквенного написания — список буквенных сегментов."""
    segments = [s for s in re.split(r"[" + re.escape(SPELL_SEPARATORS) + r"]+", core) if s]
    if not segments or any(not seg.isalpha() for seg in segments):
        return None
    return segments


def _is_strongly_protected(core: str) -> bool:
    """Ссылка, e-mail, @упоминание, имя бота — не трогаем вовсе."""
    return bool(_URL_RE.match(core) or _EMAIL_RE.match(core) or _MENTION_RE.match(core) or _BOTNAME_RE.match(core))


def _is_domain(core: str) -> bool:
    return bool(_DOMAIN_RE.match(core))


def _majority_script(letters: str) -> str | None:
    cyr = sum(1 for ch in letters if _script(ch) == "cyr")
    lat = sum(1 for ch in letters if _script(ch) == "lat")
    if not cyr and not lat:
        return None
    return "cyr" if cyr >= lat else "lat"


# --------------------------------------------------------------------------- шаг 1: склейка побуквенного написания


@dataclass
class _Tok:
    start: int
    end: int
    text: str
    obfuscated: bool = False
    merged: bool = False


#: однобуквенные самостоятельные слова (предлоги, союзы, местоимения): группа только из них — обычная речь
_SINGLE_LETTER_WORDS = frozenset("ивксуоаяaiou")
#: «т. д.», «т. п.», «т. е.», «т. к.», «т. ч.» — сокращения, а не побуквенное написание
_ABBREV_RE = re.compile(r"т[дпекч]")


def _token_shape(tok: _Tok) -> tuple[str, str, str]:
    """Форма токена: (префикс, тело с буквами -> «L», суффикс). ``к`` -> ('', 'L', ''), ``т.`` -> ('', 'L.', '')."""
    prefix, core, suffix = _strip_edges(tok.text)
    return prefix, "".join("L" if ch.isalpha() else ch for ch in core), suffix


def _is_spelled_word(letters: list[str], shape: str) -> bool:
    """Похожа ли последовательность однобуквенных сегментов на одно слово, написанное по буквам."""
    if len(letters) < 4:
        return False
    # регистр как у одного слова: «казино», «КАЗИНО», «Казино»; «в А и Б» — нет
    rest = letters[1:]
    if not (all(ch.islower() for ch in letters) or all(ch.isupper() for ch in letters)) and not (
        letters[0].isupper() and all(ch.islower() for ch in rest)
    ):
        return False
    lowered = [ch.lower() for ch in letters]
    if all(ch in _SINGLE_LETTER_WORDS for ch in lowered):
        return False  # «а я в и» — отдельные слова
    return not ("." in shape and _ABBREV_RE.search("".join(lowered)))


def _merge_spelled(tokens: list[_Tok]) -> list[_Tok]:
    """``к а з и н о`` (≥4 однобуквенных слова подряд) и ``к.а з.и н.о`` -> одно слово.

    Склеивается только группа с единым разделителем: все буквенные токены одной формы
    (``к а з и н о``, ``к. а. з. и. н. о.``, ``к.а з.и н.о``), у последнего допускается иной хвост
    (``к а з и н о!``). Не склеиваются обычные фразы: «и т. д. и т. п.», «т.е. и т.д.», «и в т. ч.»,
    «в А и Б» (смешанный регистр), группы только из однобуквенных слов («а я в и»).
    """
    out: list[_Tok] = []
    i = 0
    n = len(tokens)

    def single_letters(tok: _Tok) -> list[str] | None:
        _, core, _ = _strip_edges(tok.text)
        if not core:
            return []  # чистая пунктуация между буквами («к . а . з»)
        if all(ch in SPELL_SEPARATORS for ch in core):
            return []
        segs = _letter_segments(core)
        if segs is None or any(len(s) != 1 for s in segs):
            return None
        return segs

    while i < n:
        letters = single_letters(tokens[i])
        if letters:
            _, base_pattern, base_suffix = _token_shape(tokens[i])
            sep_shape: tuple[str, str, str] | None = None
            collected: list[str] = list(letters)
            last_letter_idx = i
            j = i + 1
            while j < n:
                segs = single_letters(tokens[j])
                if segs is None:
                    break
                shape = _token_shape(tokens[j])
                if not segs:  # токен-разделитель: все разделители группы одинаковы
                    if sep_shape is None:
                        sep_shape = shape
                    elif shape != sep_shape:
                        break
                    j += 1
                    continue
                prefix, pattern, suffix = shape
                if prefix or pattern != base_pattern:
                    break
                collected.extend(segs)
                last_letter_idx = j
                j += 1
                if suffix != base_suffix:
                    break  # иной хвост («о!», «д.» после «и») — конец группы
            group = tokens[i : last_letter_idx + 1]
            if len(group) >= 2 and _is_spelled_word(collected, base_pattern):
                out.append(
                    _Tok(
                        start=group[0].start,
                        end=group[-1].end,
                        text="".join(collected),
                        obfuscated=True,
                        merged=True,
                    )
                )
                i = last_letter_idx + 1
                continue
        out.append(tokens[i])
        i += 1
    return out


# --------------------------------------------------------------------------- шаги 2–4: одно слово


@dataclass
class _WordResult:
    text: str
    obfuscated: bool = False
    mixed: bool = False
    protected: bool = False


_VOWELS_LAT = set("aeiouy")


def _one_word_case(letters: str) -> bool:
    """Регистр как у одного слова: «казино», «КАЗИНО», «Казино» (но не «в А и Б», «Internet TV»)."""
    return letters.islower() or letters.isupper() or (letters[0].isupper() and letters[1:].islower())


def _is_spelled_inside_token(segs: list[str], core: str) -> bool:
    """Побуквенное / послоговое написание внутри одного токена (``к.а.з.и.н.о``, ``ka.zi.no``).

    Те же условия, что и для разрядки пробелами (CONVENTIONS §11): ≥4 однобуквенных сегмента в регистре
    одного слова, не сокращение. Послоговое написание (сегменты по 1–2 буквы, хотя бы один из двух букв):
    ≥3 сегмента, ≥4 букв суммарно, регистр одного слова, в каждом сегменте есть гласная («ул.д.кв» — нет).
    Сокращения «к.м.н.», «Ф.И.О.», «U.S.A.», «и.т.д.», «к.п.д.», «т.д.т.п.» не склеиваются.
    """
    if len(segs) < 3 or any(len(seg) > 2 for seg in segs):
        return False
    if all(len(seg) == 1 for seg in segs):
        return _is_spelled_word(segs, core)
    letters = "".join(segs)
    if len(letters) < 4 or not _one_word_case(letters):
        return False
    lowered = letters.lower()
    if "." in core and _ABBREV_RE.search(lowered):
        return False
    return all(any(ch in _VOWELS_CYR or ch in _VOWELS_LAT for ch in seg.lower()) for seg in segs)


def _is_word_break(chars: list[str], idx: int) -> bool:
    """Символ ``chars[idx]`` между буквами рвёт одно слово (а не разделяет два слова).

    Разрыв — если хотя бы один из соседних буквенных кусков короткий (≤3 букв) и правый кусок не начинается
    с заглавной сразу после строчной («Internet+TV», «Wi~Fi» — два слова).
    """
    left_end = idx
    left_start = idx
    while left_start > 0 and chars[left_start - 1].isalpha():
        left_start -= 1
    right_start = idx + 1
    right_end = right_start
    while right_end < len(chars) and chars[right_end].isalpha():
        right_end += 1
    left_len = left_end - left_start
    right_len = right_end - right_start
    if chars[left_end - 1].islower() and chars[right_start].isupper():
        return False
    return min(left_len, right_len) <= 3


def _deobfuscate_core(core: str) -> tuple[str, bool, bool]:
    """Шаг 3 для «тела» слова без обрамляющей пунктуации. Возвращает (текст, изменено, это_домен)."""
    # побуквенное написание внутри одного слова: к.а.з.и.н.о, ka.zi.no (сокращения «к.м.н.», «U.S.A.» — нет)
    segs = _letter_segments(core)
    if segs is not None and _is_spelled_inside_token(segs, core):
        return "".join(segs), True, False

    if _is_domain(core):
        return core, False, True

    changed = False
    chars = list(core)
    letters = "".join(ch for ch in chars if ch.isalpha())
    script = _majority_script(letters)
    leet = LEET_CYR if script == "cyr" else LEET_LAT
    out: list[str] = []
    n = len(chars)
    for idx, ch in enumerate(chars):
        prev_letter = idx > 0 and chars[idx - 1].isalpha()
        next_letter = idx + 1 < n and chars[idx + 1].isalpha()
        if ch in ("@", "$"):
            # '@' в начале — упоминание, а не leet; '$' допускаем и в конце слова (bonu$)
            if prev_letter and (next_letter or ch == "$"):
                out.append(leet[ch])
                changed = True
                continue
        elif ch.isdigit() and ch in leet:
            # одиночная цифра строго между буквами: kaz1no, b0nus (но не 1xbet, iphone14)
            if prev_letter and next_letter:
                out.append(leet[ch])
                changed = True
                continue
        elif prev_letter and next_letter and (ch in INNER_NOISE or unicodedata.category(ch) in {"So", "Sk", "Sm"}):
            if _is_word_break(chars, idx):
                changed = True  # разрыв одного слова: каз💰ино, ка*зи*но, ka🎰zino
            else:
                out.append(" ")  # символ между двумя словами: Доставка✅Гарантия, Internet+TV — разделитель
            continue
        out.append(ch)
    return "".join(out), changed, False


def _fix_homoglyphs(word: str) -> tuple[str, bool, bool]:
    """Шаг 4. Возвращает (слово, mixed_script, изменено). Слово = последовательность букв (с апострофами)."""
    scripts = {_script(ch) for ch in word} - {None}
    if scripts != {"cyr", "lat"}:
        return word, False, False
    # основной алфавит: по буквам, у которых нет двойника в другом алфавите; при равенстве — по всем буквам
    cyr_distinct = sum(1 for ch in word if _script(ch) == "cyr" and ch not in CYR_TO_LAT_HOMO)
    lat_distinct = sum(1 for ch in word if _script(ch) == "lat" and ch not in LAT_TO_CYR_HOMO)
    if cyr_distinct != lat_distinct:
        target = "cyr" if cyr_distinct > lat_distinct else "lat"
    else:
        target = _majority_script(word) or "cyr"
    table = LAT_TO_CYR_HOMO if target == "cyr" else CYR_TO_LAT_HOMO
    source = "lat" if target == "cyr" else "cyr"
    minority = [ch for ch in word if _script(ch) == source]
    if any(ch not in table for ch in minority):
        # «чужие» буквы без двойников (iPhoneлар, Samsungда) — это склейка, а не подмена гомоглифами
        return word, True, False
    fixed = "".join(table.get(ch, ch) if _script(ch) == source else ch for ch in word)
    return fixed, True, fixed != word


_LETTER_RUN_RE = re.compile(r"[^\W\d_]+(?:'[^\W\d_]+)*")


def _process_word(token: str) -> _WordResult:
    _lead, core, _trail = _strip_edges(token)
    obfuscated = False

    # невидимые символы (zero-width, soft hyphen) — сразу, до всего остального
    without_invisible = "".join(ch for ch in core if unicodedata.category(ch) not in _INVISIBLE_CATEGORIES)
    if without_invisible != core:
        obfuscated = True
        core = without_invisible

    # апострофы, затем NFKC (полноширинные / «математические» буквы — приём обфускации)
    core = core.translate(_APOS_TRANS)
    nfkc = unicodedata.normalize("NFKC", core)
    if nfkc != core and any(
        0xFF01 <= ord(ch) <= 0xFF5E or 0x1D400 <= ord(ch) <= 0x1D7FF or 0x24B6 <= ord(ch) <= 0x24E9 for ch in core
    ):
        obfuscated = True
    core = nfkc.translate(_APOS_TRANS)

    hashtag = core.startswith("#") and len(core) > 1
    if hashtag:
        core = core[1:]

    if not hashtag and _is_strongly_protected(core):
        return _WordResult(text=core.lower(), protected=True)

    core, changed, is_domain = _deobfuscate_core(core)
    if is_domain and not hashtag:
        return _WordResult(text=core.lower(), obfuscated=obfuscated, protected=True)
    obfuscated = obfuscated or changed

    mixed = False

    def _homo(m: re.Match[str]) -> str:
        nonlocal mixed, obfuscated
        fixed, is_mixed, was_changed = _fix_homoglyphs(m.group(0))
        mixed = mixed or is_mixed
        obfuscated = obfuscated or was_changed
        return fixed

    core = _LETTER_RUN_RE.sub(_homo, core)
    if hashtag:
        core = "#" + core
    return _WordResult(text=core, obfuscated=obfuscated, mixed=mixed)


# --------------------------------------------------------------------------- шаги 5–7


def transliterate(text: str) -> str:
    """Кириллица -> узбекская латиница (в нижнем регистре). Латиница и прочее не меняются."""
    lowered = text.lower()
    out: list[str] = []
    prev = ""
    for ch in lowered:
        if ch == "е" and (not prev or not prev.isalpha() or prev in _VOWELS_CYR or prev in "ъь"):
            out.append("ye")
        elif ch == "ъ" and out and out[-1].endswith("'"):
            pass  # «мўъжиза» -> mo'jiza: апостроф после o'/g' уже есть, второй порвал бы слово
        elif ch in CYR_TO_LAT:
            out.append(CYR_TO_LAT[ch])
        else:
            out.append(ch)
        prev = ch
    return "".join(out)


def _strip_diacritics(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return unicodedata.normalize("NFC", "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn"))


def _final_words(word: str) -> list[str]:
    """Шаг 7: оставить буквы/цифры, апостроф внутри слова или после o/g (o', g'), ведущий '#'."""
    hashtag = word.startswith("#")
    body = word[1:] if hashtag else word
    body = re.sub("'{2,}", "'", body)  # «mo''jiza» -> mo'jiza
    chars = list(body)
    buf: list[str] = []
    n = len(chars)
    for i, ch in enumerate(chars):
        if ch.isalnum():
            buf.append(ch)
        elif ch == "'":
            prev_alpha = i > 0 and chars[i - 1].isalpha()
            next_alpha = i + 1 < n and chars[i + 1].isalpha()
            if prev_alpha and (next_alpha or chars[i - 1] in "og"):
                buf.append(ch)
            else:
                buf.append(" ")
        else:
            buf.append(" ")
    parts = "".join(buf).split()
    if hashtag and parts:
        parts[0] = "#" + parts[0]
    return parts


# --------------------------------------------------------------------------- публичный API


def normalize(text: str | None) -> NormalizedText:
    """Нормализовать текст поста/OCR/термина словаря (раздел 6.2)."""
    original = text or ""
    tokens = [_Tok(m.start(), m.end(), m.group(0)) for m in _TOKEN_RE.finditer(original)]
    tokens = _merge_spelled(tokens)

    mixed_script = False
    obfuscated = False
    clean_words: list[str] = []
    spans: list[TokenSpan] = []
    changes: list[tuple[str, str]] = []

    for tok in tokens:
        result = _process_word(tok.text)
        tok_obf = tok.obfuscated or result.obfuscated
        mixed_script = mixed_script or result.mixed
        obfuscated = obfuscated or tok_obf
        if result.protected:
            words = [result.text.rstrip(".,;:!?")]
        else:
            words = _final_words(transliterate(_strip_diacritics(transliterate(result.text))))
        words = [w for w in words if w]
        if tok_obf and words:
            changes.append((original[tok.start : tok.end], " ".join(words)))
        for w in words:
            clean_words.append(w)
            spans.append(TokenSpan(tok.start, tok.end, w))

    return NormalizedText(
        original=original,
        clean=" ".join(clean_words),
        flags=TextFlags(mixed_script=mixed_script, obfuscated=obfuscated),
        spans=tuple(spans),
        changes=tuple(changes),
    )


def normalize_term(term: str) -> str:
    """Нормализованная форма термина словаря (для точного и нечёткого сравнения с ``normalize(text).clean``)."""
    return normalize(term).clean


def contains_term(normalized: NormalizedText | str, term: str) -> bool:
    """Точное вхождение нормализованного термина по границам слов."""
    clean = normalized.clean if isinstance(normalized, NormalizedText) else normalized
    needle = normalize_term(term)
    if not needle:
        return False
    return f" {needle} " in f" {clean} "
