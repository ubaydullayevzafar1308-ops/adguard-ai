"""Нормализация текста — раздел 6.2 ТЗ."""

from __future__ import annotations

import pytest

from kuzatuv.core.text import contains_term, normalize, normalize_term, transliterate


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        # 1. узбекская кириллица -> латиница (таблица из ТЗ)
        ("Ўзбекистон", "o'zbekiston"),
        ("Қашқадарё", "qashqadaryo"),
        ("Ғалаба", "g'alaba"),
        ("ҳаёт", "hayot"),
        ("шахар чироқ", "shaxar chiroq"),
        ("юлдуз ярим", "yulduz yarim"),
        ("цирк", "tsirk"),
        ("маъно", "ma'no"),
        ("ер елка", "yer yelka"),  # е в начале слова -> ye
        ("Ёлка", "yolka"),
        # русский текст тоже транслитерируется
        ("Казино", "kazino"),
        ("Реклама", "reklama"),
        ("Гарантированный доход", "garantirovanniy doxod"),
        ("Щедрый объём", "shedriy ob'yom"),
        # 2. нижний регистр и апострофы ʻ ʼ ' ‘ ’ `
        ("Oʻzbekiston", "o'zbekiston"),
        ("Oʼzbekiston", "o'zbekiston"),
        ("O‘zbekiston", "o'zbekiston"),
        ("O’zbekiston", "o'zbekiston"),
        ("O`zbekiston", "o'zbekiston"),
        ("O'ZBEKISTON", "o'zbekiston"),
        ("G‘ALABA", "g'alaba"),
        ("e'lon", "e'lon"),
        # пунктуация -> пробелы, хештеги сохраняются
        ("Салом, дунё!", "salom dunyo"),
        ("#реклама", "#reklama"),
        ("#Reklama #ad", "#reklama #ad"),
        ("100% natija", "100 natija"),
        ("kafolatlangan_daromad", "kafolatlangan daromad"),
        ("  много   пробелов\n\tи строк  ", "mnogo probelov i strok"),
        ("", ""),
    ],
)
def test_clean(raw: str, clean: str) -> None:
    assert normalize(raw).clean == clean


@pytest.mark.parametrize(
    "raw",
    [
        "k@zino",  # leet
        "к@зино",
        "к.а.з.и.н.о",  # точки внутри слова
        "к-а-з-и-н-о",
        "к_а_з_и_н_о",
        "к а з и н о",  # пробелы между буквами
        "К А З И Н О",
        "k a z i n o",
        "к.а з.и н.о",
        "ka.zi.no",
        "kaz1no",
        "ка​зино",  # zero-width space
        "ка­зино",  # soft hyphen
        "ＫＡＺＩＮＯ",  # полноширинные буквы
        "𝐤𝐚𝐳𝐢𝐧𝐨",  # «математические» буквы
        "каз·ино",
        "ka🎰zino",
        "каз💰ино",  # эмодзи рвёт одно слово
        "ка*зи*но",
        "ка+зи+но",
        "Ка💰зино",
        "ка.зи.но",
        "КА.ЗИ.НО",
        "К.А.З.И.Н.О.",
    ],
)
def test_deobfuscation_gives_kazino(raw: str) -> None:
    result = normalize(raw)
    assert result.clean == "kazino", raw
    assert result.flags.obfuscated is True, raw


def test_homoglyph_latin_in_cyrillic_word() -> None:
    # латинские a и o внутри кириллического «казино»
    result = normalize("кaзинo")
    assert result.clean == "kazino"
    assert result.flags.mixed_script is True
    assert result.flags.obfuscated is True


def test_homoglyph_cyrillic_in_latin_word() -> None:
    # кириллическая «с» в латинском casino: без замены гомоглифа было бы «sasino»
    result = normalize("сasino")
    assert result.clean == "casino"
    assert result.flags.mixed_script is True
    assert result.flags.obfuscated is True


def test_homoglyph_uppercase() -> None:
    result = normalize("KAЗИНO")  # латинские K, A, O
    assert result.clean == "kazino"
    assert result.flags.mixed_script is True


def test_homoglyph_inside_credit() -> None:
    result = normalize("kpедит")  # латинские k, p в «кредит»
    assert result.clean == "kredit"
    assert result.flags.mixed_script is True


def test_mixed_script_without_homoglyph_replacement() -> None:
    # латинский бренд + кириллический суффикс в одном слове: смешение есть, подмены нет
    result = normalize("iPhoneлар")
    assert result.clean == "iphonelar"
    assert result.flags.mixed_script is True
    assert result.flags.obfuscated is False


def test_hyphen_splits_words_for_mixed_script() -> None:
    result = normalize("Samsung-да")
    assert result.clean == "samsung da"
    assert result.flags.mixed_script is False
    assert result.flags.obfuscated is False


@pytest.mark.parametrize(
    "raw",
    [
        "Казино — это запрещено",
        "а я в шоке",  # однобуквенные слова — не побуквенное написание
        "А. С. Пушкин",
        "Wi-Fi bepul",
        "1xbet",  # цифра не между буквами
        "iphone14 pro",
        "t.me/daryo",
        "https://t.me/s/daryo?before=10",
        "daryo.uz kun.uz",
        "@daryo_uz",
        "@syn_kazino_bot",
        "info@example.uz",
        "Narxi: 100 000 so'm",
        "Toshkent shahrida ob-havo",
        # сокращения и однобуквенные слова — не побуквенное написание (6.2, шаг 3)
        "и т. д. и т. п.",
        "т.е. и т.д.",
        "и в т. ч. скидки",
        "я и ты в А и Б классе",
        "а я в и",
        "т. д. т. п.",
        "Книги, тетради и т. д.",
        # сокращения с точками внутри одного токена (6.2, шаг 3; CONVENTIONS §11: нужно ≥4 однобуквенных)
        "Приём ведёт врач к.м.н. Каримова",
        "Укажите Ф.И.О. и телефон",
        "U.S.A.",
        "и.т.д.",
        "Shifokor t.f.n. Karimov",
        "страны С.Н.Г.",
        "высокий к.п.д.",
        "ул.д.кв",
        "т.д.т.п.",
        "к.а.з",
        # символ между двумя полными словами — разделитель, а не обфускация (6.2, шаги 3–4)
        "Доставка✅Гарантия",
        "Сифат✅Кафолат✅Арзон нарх",
        "Internet+TV paket",
        "Кофе+десерт=25 000",
        "Обучение+трудоустройство",
        "Казино🔥Бонус",
        "Wi~Fi bepul",
        # узбекское ўъ / ғъ — одно слово, без обфускации
        "мўъжиза",
        "мўътабар мўъжизавий дори",
    ],
)
def test_no_false_obfuscation(raw: str) -> None:
    flags = normalize(raw).flags
    assert flags.obfuscated is False, raw
    assert flags.mixed_script is False, raw


def test_links_and_mentions_kept_intact() -> None:
    clean = normalize("Подробнее: https://t.me/s/daryo, сайт 1xbet.com и @Kazino_Bonus_Bot").clean
    assert "https://t.me/s/daryo" in clean.split()
    assert "1xbet.com" in clean.split()
    assert "@kazino_bonus_bot" in clean.split()


def test_original_is_preserved() -> None:
    raw = "Ўзбек k@zino"
    result = normalize(raw)
    assert result.original == raw
    assert result.clean == "o'zbek kazino"


def test_spans_point_to_original_fragment() -> None:
    raw = "Bugun k@zino bonus! к а з и н о"
    result = normalize(raw)
    start, end = result.find_original("kazino bonus")  # type: ignore[misc]
    assert raw[start:end] == "k@zino bonus!"
    spans = [s for s in result.spans if s.clean == "kazino"]
    assert [raw[s.start : s.end] for s in spans] == ["k@zino", "к а з и н о"]
    assert result.find_original("net takogo") is None


def test_changes_explain_obfuscation() -> None:
    result = normalize("Играй в k@zino")
    assert ("k@zino", "kazino") in result.changes
    assert normalize("Обычный текст").changes == ()


def test_none_and_whitespace() -> None:
    assert normalize(None).clean == ""
    assert normalize("   ").clean == ""
    assert normalize("   ").flags.obfuscated is False


def test_dictionary_terms_match_across_scripts() -> None:
    # термины словарей нормализуются той же функцией
    assert normalize_term("Казино") == normalize_term("казино") == normalize_term("kazino") == "kazino"
    assert normalize_term("Кафолатланган даромад") == "kafolatlangan daromad"
    assert contains_term(normalize("Sizga KAFOLATLANGAN daromad!"), "кафолатланган даромад")
    assert contains_term(normalize("Ставки: к а з и н о"), "казино")
    assert not contains_term(normalize("kazinochi"), "kazino")  # только по границам слов
    assert not contains_term(normalize("что угодно"), "")


def test_transliterate_keeps_latin() -> None:
    assert transliterate("Toshkent Ташкент") == "toshkent tashkent"
    assert transliterate("Ўғил") == "o'g'il"


def test_reklama_marks_after_normalization() -> None:
    # пометка рекламы (7.1, п. 4) ищется после нормализации
    for raw in ("#reklama", "#реклама", "Реклама", "REKLAMA", "#ad", "р е к л а м а"):
        words = normalize(raw).words
        assert {"#reklama", "reklama", "#ad"} & set(words), raw


def test_spelled_word_after_single_letter_preposition() -> None:
    # Известное ограничение: однобуквенный предлог перед побуквенным словом приклеивается
    # («в к а з и н о» -> «vkazino»). Нечёткое сравнение классификатора (partial_ratio) его ловит.
    from rapidfuzz import fuzz

    result = normalize("Ставки в к а з и н о")
    assert result.flags.obfuscated is True
    assert fuzz.partial_ratio("kazino", result.clean) == 100


UZ_RU_ALPHABET = "абвгғдеёжзийкқлмнопрстуўфхҳцчшщъыьэюя"


def test_full_cyrillic_alphabet_transliterated() -> None:
    for text in (UZ_RU_ALPHABET, UZ_RU_ALPHABET.upper(), " ".join(UZ_RU_ALPHABET)):
        clean = normalize(text).clean
        assert not any("\u0400" <= ch <= "\u04ff" for ch in clean), clean
    expected = {
        "а": "a", "б": "b", "в": "v", "г": "g", "ғ": "g'", "д": "d", "ж": "j", "з": "z", "и": "i",
        "й": "y", "к": "k", "қ": "q", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r",
        "с": "s", "т": "t", "у": "u", "ў": "o'", "ф": "f", "х": "x", "ҳ": "h", "ц": "ts", "ч": "ch",
        "ш": "sh", "щ": "sh", "э": "e", "ы": "i", "ё": "yo", "ю": "yu", "я": "ya",
    }  # fmt: skip
    for cyr, lat in expected.items():
        assert transliterate("б" + cyr) == "b" + lat, cyr  # после согласной (е/ё — особые правила)
    assert transliterate("бе") == "be" and transliterate("е") == "ye" and transliterate("ае") == "aye"
    assert transliterate("объезд") == "ob'yezd" and transliterate("мебель") == "mebel"


def test_input_is_not_mutated() -> None:
    raw = "Ўзбек  K@ZINO"
    copy = str(raw)
    result = normalize(raw)
    assert raw == copy and result.original == copy


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("и т. д. и т. п.", "i t d i t p"),
        ("и в т. ч. скидки", "i v t ch skidki"),
        ("я и ты в А и Б классе", "ya i ti v a i b klasse"),
    ],
)
def test_abbreviations_not_glued(raw: str, expected: str) -> None:
    assert normalize(raw).clean == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("k a z i n o bonus", "kazino bonus"),
        ("Ставки: к а з и н о!", "stavki kazino"),
        ("«к а з и н о»", "kazino"),
        ("к. а. з. и. н. о.", "kazino"),
        ("к . а . з . и . н . о", "kazino"),
        ("K a z i n o", "kazino"),
    ],
)
def test_spelled_word_variants_still_merge(raw: str, expected: str) -> None:
    result = normalize(raw)
    assert result.clean == expected, raw
    assert result.flags.obfuscated is True, raw


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Приём ведёт врач к.м.н. Каримова", "priyom vedyot vrach k m n karimova"),
        ("Укажите Ф.И.О. и телефон", "ukajite f i o i telefon"),
        ("U.S.A.", "u s a"),
        ("и.т.д.", "i t d"),
        ("ул.д.кв", "ul d kv"),
        ("к.а.з", "k a z"),  # как и разрядка пробелами «к а з» — меньше 4 букв не склеивается
    ],
)
def test_dotted_abbreviations_stay_separate_words(raw: str, expected: str) -> None:
    result = normalize(raw)
    assert result.clean == expected, raw
    assert result.flags.obfuscated is False, raw
    assert result.changes == (), raw


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Доставка✅Гарантия", "dostavka garantiya"),
        ("Сифат✅Кафолат✅Арзон нарх", "sifat kafolat arzon narx"),
        ("Internet+TV paket", "internet tv paket"),
        ("Кофе+десерт=25 000", "kofe desert 25 000"),
        ("Обучение+трудоустройство", "obucheniye trudoustroystvo"),
        ("Казино🔥Бонус", "kazino bonus"),
        ("Wi~Fi", "wi fi"),
    ],
)
def test_symbol_between_two_words_is_separator(raw: str, expected: str) -> None:
    result = normalize(raw)
    assert result.clean == expected, raw
    assert result.flags.obfuscated is False, raw


def test_dictionary_term_found_across_symbol_separator() -> None:
    nt = normalize("Казино🔥Бонус каждый день")
    assert contains_term(nt, "казино")
    assert contains_term(nt, "бонус")
    assert nt.find_original("kazino") == (0, len("Казино🔥Бонус"))


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("каз💰ино", "kazino"),
        ("ка*зи*но", "kazino"),
        ("ка+зи+но", "kazino"),
        ("kaz🎰ino bonus", "kazino bonus"),
    ],
)
def test_symbol_inside_one_word_is_obfuscation(raw: str, expected: str) -> None:
    result = normalize(raw)
    assert result.clean == expected, raw
    assert result.flags.obfuscated is True, raw


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("мўъжиза", "mo'jiza"),
        ("мўъжизавий", "mo'jizaviy"),
        ("мўътабар", "mo'tabar"),
        ("мўътадил", "mo'tadil"),
        ("МЎЪЖИЗА", "mo'jiza"),
        ("mo'jiza", "mo'jiza"),
        ("moʻjiza", "mo'jiza"),
        ("mo''jiza", "mo'jiza"),
        ("маъно", "ma'no"),  # одиночный ъ по-прежнему даёт апостроф
    ],
)
def test_uzbek_o_with_hard_sign_is_one_word(raw: str, expected: str) -> None:
    assert normalize(raw).clean == expected


def test_uzbek_cyrillic_and_latin_terms_match() -> None:
    assert normalize_term("мўъжиза") == normalize_term("mo'jiza") == "mo'jiza"
    assert contains_term(normalize("мўътабар мўъжизавий дори"), "mo'jizaviy")
    assert contains_term(normalize("Mo'jizaviy dori"), "мўъжизавий")
