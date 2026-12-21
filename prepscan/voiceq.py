"""Пошук питання бази за почутою фразою (українською або російською, з помилками розпізнавання).

Відмінність від пошуку за текстом екрана: формулювання ніколи не збігається дослівно, до питання
додаються зайві слова («розкажіть мені, будь ласка…»), а більшість почутого взагалі не є питанням.
Тому тут — зважений нечіткий пошук за темою, а потім окреме рішення: показувати чи промовчати.
Режим «строго» (автопідказки) показує картку лише для впевнених збігів; для кнопки «що сказали?»
досить слабшого збігу — людина сама просить знайти.
"""
from __future__ import annotations

import json
import math
import os
import re
from typing import Dict, List, Optional, Sequence, Tuple

from .questions import QuestionBank

_MAP = str.maketrans({"і": "и", "ї": "и", "й": "и", "є": "е", "ґ": "г", "ы": "и", "э": "е", "ё": "е",
                      "a": "а", "b": "в", "c": "с", "e": "е", "k": "к", "o": "о", "p": "р", "x": "х"})


def norm(s: str) -> str:
    s = re.sub(r"[’'ʼ`´]", "", str(s).lower()).replace("₁₂", "12")
    return re.sub(r"[^a-zа-я0-9]+", " ", s.translate(_MAP)).strip()


_PH = str.maketrans({"о": "а", "я": "а", "е": "и", "ю": "у", "б": "п", "в": "ф", "г": "к", "д": "т", "ж": "ш",
                     "з": "с", "х": "к", "щ": "ш", "ч": "ш", "ц": "с", "ь": None, "ъ": None})


def phon(x: str) -> str:
    """Фонетичний ключ: голосні зведені, дзвінкі = глухі, подвоєні злиті («гепоксия» = «гіпоксія»)."""
    return re.sub(r"(.)\1+", r"\1", x.translate(_PH).replace("тс", "с"))


_END = re.compile(r"(ами|ями|ого|ему|ому|ими|ая|яя|ое|ее|ие|ии|ои|ую|юю|ою|ею|ня|ну|ни|ов|ев|ам|ах|ях|еи|ия|ию|ья|"
                  r"а|я|у|ю|о|е|и|ь)$")


def stem(w: str) -> str:
    return w if len(w) < 5 else _END.sub("", w.replace("ическ", "ичн").replace("еск", "ичн"))


def _lev(a: str, b: str) -> int:
    p = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        q = [i]
        for j, cb in enumerate(b, 1):
            q.append(min(p[j] + 1, q[j - 1] + 1, p[j - 1] + (ca != cb)))
        p = q
    return p[-1]


def _pref(a: str, b: str) -> int:
    n = 0
    for x, y in zip(a, b):
        if x != y:
            break
        n += 1
    return n


class _T:
    __slots__ = ("w", "s", "p")

    def __init__(self, w: str) -> None:
        self.w, self.s, self.p = w, stem(w), phon(w)


# корені-двійники: схожі на слух, але різні за змістом — помилка тут гірша за промах
_ANTI = [("гипо", "гипер"), ("ацидоз", "алкалоз"), ("нефрит", "нефрот"), ("цитоз", "пени"), ("прото", "анти")]


def sim(q: _T, d: _T) -> float:
    """Схожість слова із запиту і слова бази: 0…1."""
    a, b = q.w, d.w
    if a == b:
        return 1.0
    if len(q.s) >= 3 and q.s == d.s:
        return 0.95
    for x, y in _ANTI:
        if (x in a and y in b and y not in a) or (y in a and x in b and x not in a):
            return 0.0
    la, lb = len(a), len(b)
    m, mx = min(la, lb), max(la, lb)
    p = _pref(a, b)
    if p >= 4 and p >= m - 2 and p >= mx - 3:
        return 0.9                                     # інше закінчення
    if p == la and la >= 5 and lb - la <= 8:
        return 0.72                                    # обірване слово
    A, B = q.p, d.p
    if len(A) >= 4 and len(B) >= 4:
        if A == B:
            return 0.9
        mp = max(len(A), len(B))
        pp = _pref(A, B)
        if pp >= 6 and pp >= mp - 2:
            return 0.85
        th = 0.7 if mp >= 9 else 0.75 if mp >= 7 else 0.84
        if abs(len(A) - len(B)) <= (1 - th) * mp:
            sc = 1 - _lev(A, B) / mp
            if sc >= th:
                return min(0.82, sc - 0.08)
    return 0.0


# ---- слова, які нічого не кажуть про тему
_STOP = set(norm(
    "розкажіть розкажи розкажете розповідайте розповісти розповідь розкажіть про що таке такий така які який яка "
    "яке яких якого якій якому яким какие какой какая какое каких какова каковы каков назвіть назви назовите опишіть "
    "опиши опишите поясніть поясни поясните объясните объясни дайте дай будь ласка будьласка пожалуйста расскажите "
    "расскажи рассказать расскажете поговорим поговоримо обсудим скажите перечислите перелічіть перерахуйте "
    "охарактеризуйте охарактеризуй характеризуйте как каким какими такие такое такой такая чем чим об питання "
    "питанням вопрос вопроса вопросе тема тему теме наступне наступна наступний следующий следующая следующее далі "
    "дальше тепер теперь давайте давай добре хорошо отже итак значить значит можете можна можно треба надо потрібно "
    "нужно скажіть скажи відповідь ответ відповідайте отвечайте слухаю слушаю тобто то есть ось вот ну так також "
    "также або или чи як коли когда чому почему где для при без від от після после між между через щодо його її его "
    "ее вони они він вона она это этот эта эти цей ця ці той там тут вас вам нам мені мне мене меня студент "
    "студенте колего коллега ещё еще уже вже цього этого цієї этой этом цьому всі все всё весь вся було было був был "
    "буде будет мати иметь ще котрий который которая которые тоже тож щось чтото навіть даже дуже очень зараз сейчас "
    "потім потом спочатку сначала перше первое друге второе білет билет номер короче посмотрим посмотреть "
    "посмотрите будут ладно окей типа вообще просто понятно отлично спасибо дякую сідайте садитесь подивимось "
    "я ж ти зрозуміло гаразд ясно знаешь знаете знаете знаєте слушай слухай смотрите дивіться смотри здравствуйте добрий "
    "день доброго з до на по за під над або и і й у в с а о та к не да нет ні так же ж бы б ли кто хто если якщо "
    "чтобы щоб мы ми вы ви ты ти они нас вас них ним ней нею ним своими своїми свой свій могут може может могли "
    "например наприклад именно саме только тільки лише уметь вміти знать знати говорить говорити говорим сказать "
    "сказати отвечать відповісти начнем почнемо продолжим продовжимо пункт частина часть перша первая друга вторая "
    "что шо оце наш наша ваш ваша ваше нужен нужно хочу хочет давай этом том тому той такое либо лише ведь адже "
    "поки пока снова знову ничего нічого никто нихто больше більше меньше менше одна один два две три чотири четыре пять шесть семь восемь девять десять").split())
# прохання відповісти — у будь-якій формі й з будь-якою помилкою розпізнавання («назовіть», «расскажи-ка»)
_ASK = tuple(norm(w) for w in ("назов", "назви", "назве", "розкаж", "расскаж", "роскаж", "поясн", "объясн", "опиш",
                               "охаракт", "переліч", "перечисл", "перерах", "скаж", "поговор", "відповід", "отвеч",
                               "подскаж", "підкаж", "продовж", "продолж", "запитан", "спрош", "спрашив"))
# ---- загальні слова курсу: вибирають підпункт, але самі не є темою
_GEN = tuple(norm(w) for w in (
    "визнач", "определ", "понят", "класиф", "классиф", "види", "вид", "типи", "тип", "форм", "стад", "період", "периі",
    "период", "ступен", "степен", "фаз", "етап", "этап", "причин", "умов", "услови", "чинник", "фактор", "механізм",
    "механизм", "патоген", "етіолог", "этиолог", "ознак", "признак", "прояв", "наслід", "последств", "ускладн",
    "осложн", "приклад", "пример", "особлив", "особенн", "відмін", "отлич", "зміни", "змін", "изменен", "порушен",
    "нарушен", "показник", "показател", "значен", "роль", "вплив", "влия", "методи", "метод", "загальн", "общ",
    "характерист", "хвороб", "болезн", "заболев", "захворюв", "хвор", "больн", "пациент", "пацієнт", "організм",
    "организм", "синдром", "патолог", "процес", "процесс", "гостр", "остр", "хроніч", "хронич", "основн", "главн",
    "функц", "систем", "ротов", "рота", "порожнин", "полост", "стомат", "розвит", "развит", "розлад", "расстрой",
    "недостатн", "недостаточн", "кров", "клітин", "клеток", "клетк", "тканин", "тканей", "рівн", "уров", "дія",
    "действ", "реакц", "норм", "лечен", "лікув", "диагност", "діагност", "допомог", "помощ", "картин", "ураж",
    "пораж", "визначенн", "зубів", "зубов", "зуб", "відомо", "известн"))
# ---- мовні ознаки питання: без них у «строгому» режимі одного слова з назви замало
_CUE = re.compile(r"\b(" + "|".join(norm(w) for w in (
    "розкаж", "расскаж", "поясн", "объясн", "назв", "назов", "опиш", "охарактериз", "перелі", "перечисл", "перерах",
    "дайте", "визначенн", "определени", "класиф", "классиф", "питанн", "вопрос", "тема", "тему",
    "що таке", "что такое", "чим відр", "чем отлич", "патогенез",
    "етіолог", "этиолог", "механізм", "механизм", "види", "виды", "причин", "прояв", "стаді", "стади", "ознак",
    "признак", "форми", "формы", "ускладн", "осложн", "наслід", "последств", "відмінн", "отличи", "роль", "дальше",
    "поговор")) + r")")
_WEAK = re.compile(r"\b(яки|яка|якии|какие|какая|какои|чему|чим|чем|как|як|что|що|дали|дальше|следующ|наступн)")


def _gen(w: str) -> bool:
    return w.startswith(_GEN)


# ---- числівники словами
_NUMS = {norm(k): v for k, v in {
    "один": 1, "одна": 1, "одне": 1, "одно": 1, "перше": 1, "перший": 1, "первый": 1, "первое": 1, "первая": 1,
    "перша": 1, "першої": 1, "первой": 1, "два": 2, "две": 2, "дві": 2, "друге": 2, "другий": 2, "друга": 2,
    "второй": 2, "второе": 2, "вторая": 2, "три": 3, "третє": 3, "третій": 3, "третий": 3, "третье": 3,
    "чотири": 4, "четыре": 4, "четверте": 4, "четвертий": 4, "четвертый": 4, "четвертое": 4, "п'ять": 5, "пять": 5,
    "п'яте": 5, "п'ятий": 5, "пятый": 5, "пятое": 5, "шість": 6, "шесть": 6, "шосте": 6, "шостий": 6, "шестой": 6,
    "шестое": 6, "сім": 7, "семь": 7, "сьоме": 7, "сьомий": 7, "седьмой": 7, "седьмое": 7, "вісім": 8, "восемь": 8,
    "восьме": 8, "восьмий": 8, "восьмой": 8, "восьмое": 8, "дев'ять": 9, "девять": 9, "дев'яте": 9, "дев'ятий": 9,
    "девятый": 9, "девятое": 9, "десять": 10, "десяте": 10, "десятий": 10, "десятый": 10, "десятое": 10,
    "одинадцять": 11, "одиннадцать": 11, "одинадцяте": 11, "одиннадцатый": 11, "одиннадцатое": 11, "дванадцять": 12,
    "двенадцать": 12, "дванадцяте": 12, "двенадцатый": 12, "двенадцатое": 12, "тринадцять": 13, "тринадцать": 13,
    "тринадцяте": 13, "тринадцатый": 13, "тринадцатое": 13, "чотирнадцять": 14, "четырнадцать": 14,
    "чотирнадцяте": 14, "четырнадцатый": 14, "четырнадцатое": 14, "п'ятнадцять": 15, "пятнадцать": 15,
    "п'ятнадцяте": 15, "пятнадцатый": 15, "пятнадцатое": 15, "шістнадцять": 16, "шестнадцать": 16,
    "шістнадцяте": 16, "шестнадцатый": 16, "шестнадцатое": 16, "сімнадцять": 17, "семнадцать": 17,
    "сімнадцяте": 17, "семнадцатый": 17, "семнадцатое": 17, "вісімнадцять": 18, "восемнадцать": 18,
    "вісімнадцяте": 18, "восемнадцатый": 18, "восемнадцатое": 18, "дев'ятнадцять": 19, "девятнадцать": 19,
    "дев'ятнадцяте": 19, "девятнадцатый": 19, "девятнадцатое": 19, "двадцять": 20, "двадцать": 20, "двадцяте": 20,
    "двадцатый": 20, "двадцатое": 20, "тридцять": 30, "тридцать": 30, "тридцяте": 30, "тридцатый": 30,
    "тридцатое": 30, "сорок": 40, "сорокове": 40, "сороковой": 40, "сороковое": 40, "п'ятдесят": 50,
    "пятьдесят": 50, "п'ятдесяте": 50, "пятидесятый": 50, "пятидесятое": 50}.items()}


def _digits(n: str) -> str:
    """Числівники словами → цифри: «сорок восьме» → «48»."""
    out: List[str] = []
    ws = n.split()
    i = 0
    while i < len(ws):
        v = _NUMS.get(ws[i])
        if v is None:
            out.append(ws[i])
        elif v in (20, 30, 40) and i + 1 < len(ws) and 1 <= _NUMS.get(ws[i + 1], 0) <= 9:
            out.append(str(v + _NUMS[ws[i + 1]]))
            i += 1
        else:
            out.append(str(v))
        i += 1
    return " ".join(out)


class VoiceIndex:
    """Індекс формулювань (укр. + рос. + розмовні синоніми) для пошуку за голосом."""

    def __init__(self, bank: QuestionBank, extra: Dict[str, Sequence[str]]) -> None:
        self.bank = bank
        self.groups: List[Dict] = []        # питання: {"q": QItem, "subs": [QItem]}
        by_parent: Dict[int, Dict] = {}
        for it in bank.items:
            g = by_parent.get(id(it.parent))
            if g is None:
                g = by_parent[id(it.parent)] = {"q": None, "subs": [], "part": it.part, "n": it.parent["n"]}
                self.groups.append(g)
            if it.sub:
                g["subs"].append(it)
            else:
                g["q"] = it
        # терм → {(група, підпункт|-1): вага поля}
        self.post: Dict[str, Dict[Tuple[int, int], float]] = {}
        self.raw: Dict[str, str] = {}
        self.heads: List[List[_T]] = []
        for gi, g in enumerate(self.groups):
            ru, syn = extra.get(g["q"].qid, ("", ""))
            for text, w in ((g["q"].text, 3.0), (ru, 3.0), (syn, 2.6)):
                self._put(text, (gi, -1), w)
            self.heads.append([h for h in ([_T(x) for x in self._head(t)] for t in (g["q"].text, ru)) if h])
            title = {stem(w) for t in (g["q"].text, ru) for w in self.words(t)}
            g["own"] = []                                   # тематичні слова підпункту: усі (укр.; рос.) і власні
            for si, s in enumerate(g["subs"]):
                ru, syn = extra.get(s.qid, ("", ""))
                g["own"].append([([_T(w) for w in ws], [_T(w) for w in ws if stem(w) not in title])
                                 for ws in ([w for w in self.words(t) if not _gen(w)] for t in (s.text, ru)) if ws])
                for text, w in ((s.text, 3.0), (ru, 3.0), (syn, 2.6)):
                    self._put(text, (gi, si), w)
        self.terms: Dict[str, _T] = {w: _T(w) for w in self.post}
        self._memo: Dict[str, List[Tuple[str, float]]] = {}
        # слова відповідей — щоб упізнати, що студент читає вголос відповідь, яка вже на екрані
        self._ans: Dict[str, set] = {}

    # ---------------------------------------------------------- побудова
    @staticmethod
    def words(text: str) -> List[str]:
        return [w for w in norm(text).split() if (len(w) >= 3 or w in ("ад", "вч")) and w not in _STOP
                and not w.isdigit() and not w.startswith(_ASK)]

    def _head(self, title: str) -> List[str]:
        h = re.split(r"[:.;(]|\s[–—-]\s", title)[0]
        return [w for w in self.words(h) if not _gen(w)]

    def _put(self, text: str, key: Tuple[int, int], w: float) -> None:
        for raw in re.findall(r"[^\W\d_][\w’'ʼ-]*", text):
            for x in self.words(raw):
                self.raw.setdefault(x, raw)
                d = self.post.setdefault(x, {})
                if d.get(key, 0.0) < w:
                    d[key] = w

    def keywords(self, limit: int = 400) -> List[str]:
        """Терміни-підказки для розпізнавання мови: спершу рідкісні й довгі."""
        out, seen = [], set()
        for w in sorted(self.post, key=lambda x: (len({k[0] for k in self.post[x]}), -len(x))):
            r = self.raw.get(w, w)
            if len(w) < 5 or _gen(w) or stem(w) in seen:
                continue
            seen.add(stem(w))
            out.append(r)
            if len(out) >= limit:
                break
        return out

    # ---------------------------------------------------------- пошук
    def _near(self, t: str) -> List[Tuple[str, float]]:
        r = self._memo.get(t)
        if r is None:
            q = _T(t)
            r = [(w, s) for w, d in self.terms.items() if (s := sim(q, d)) > 0]
            if len(self._memo) > 5000:
                self._memo.clear()
            self._memo[t] = r
        return r

    def _toks(self, text: str) -> List[str]:
        w = self.words(text)
        out = list(dict.fromkeys(w))
        raw = norm(text).split()
        for a, b in zip(raw, raw[1:]):               # «ги поксия» → «гипоксия»
            if (len(a) <= 4 or len(b) <= 4) and a not in _STOP and b not in _STOP and len(a + b) >= 6 \
                    and not (a in self.terms and b in self.terms):
                j = a + b
                if j not in out and any(s >= 0.85 for _w, s in self._near(j)) \
                        and not any(s >= 0.85 for x in (a, b) if len(x) >= 3 for _w, s in self._near(x)):
                    out.append(j)
        return out[:60]

    def by_number(self, text: str, strict: bool = False) -> List:
        """«питання 48», «вопрос сорок восемь второй части», «48.1» → питання або підпункт.
        Номери 1–50 є в обох частинах: якщо частину не названо, повертаються обидва питання."""
        n = _digits(norm(re.sub(r"(\d)\s*[.,]\s*(\d)", r"\1 точка \2", text)))
        part = None
        m = re.search(r"\b(?:част\w*|модул\w*)\s+([12])\b|\b([12])\s+(?:част\w*|модул\w*)", n)
        if m:
            part = int(m.group(1) or m.group(2))
            n = n[:m.start()] + " " + n[m.end():]
        m = re.search(r"\b(?:питан\w*|вопрос\w*|номер\w*)\s+(?:номер\w*\s+)?(\d{1,2})(?:\s+(?:точка|крапка|пункт\w*|"
                      r"пидпункт\w*|подпункт\w*)\s+(\d))?\b", n) \
            or re.search(r"\b(\d{1,2})\s+(?:питан\w*|вопрос\w*)()\b", n) \
            or re.fullmatch(r"\s*(\d{1,2})\s+(?:точка|крапка)\s+(\d)\s*", n)
        if not m:
            return []
        num, sub = int(m.group(1)), m.group(2)
        if strict and num <= 5 and not part and not sub and "номер" not in m.group(0):
            return []                 # «перше питання», «вопрос два» — зазвичай порядок у білеті, а не номер у списку
        out = []
        for g in self.groups:
            if g["n"] != num or (part and g["part"] != part):
                continue
            it = g["q"]
            if sub:
                it = next((s for s in g["subs"] if s.number == f"{num}.{sub}"), None)
            if it is not None:
                out.append(it)
        return out

    def find(self, text: str, strict: bool) -> Optional[Dict]:
        """{"items": [QItem…], "score", "why"} або None."""
        toks = self._toks(text)
        nums = self.by_number(text, strict)
        topical = [t for t in toks if not _gen(t)]
        if nums and len(topical) <= 2:
            return {"items": nums, "score": 99.0, "why": "number"}
        if not toks:
            return None
        NG = len(self.groups)
        acc = [0.0] * NG                                   # докази теми
        hit: List[Dict[str, float]] = [dict() for _ in range(NG)]    # тематичне слово → сила збігу
        loc: List[Dict[int, Dict[str, float]]] = [dict() for _ in range(NG)]
        for t in toks:
            best: Dict[Tuple[int, int], float] = {}
            for w, s in self._near(t):
                for key, fw in self.post[w].items():
                    x = s * s * fw
                    if x > best.get(key, 0.0):
                        best[key] = x
            if not best:
                continue
            grp: Dict[int, float] = {}
            for (gi, si), x in best.items():
                y = x if si < 0 else 0.86 * x              # слово з назви питання важить трохи більше
                if y > grp.get(gi, 0.0):
                    grp[gi] = y
                loc[gi].setdefault(si, {})[t] = x
            df = sum(1 for x in grp.values() if x >= 1.0)
            idf = math.log(1 + NG / max(1, df))
            g_w = 0.3 if _gen(t) else 1.0
            for gi, x in grp.items():
                acc[gi] += x * idf * g_w
                if g_w == 1.0 and x >= 1.2:
                    hit[gi][t] = x
        order = []
        for gi in range(NG):
            if acc[gi] <= 0 or not hit[gi]:
                continue
            cov = max((self._cov(h, topical) for h in self.heads[gi]), default=0.0)
            one = max((len(v) for si, v in loc[gi].items()), default=0)    # слова зібрані в одному формулюванні
            order.append((acc[gi] * (1 + 0.3 * cov) * (1 + 0.07 * one), gi, cov))
        if not order:
            return None
        order.sort(key=lambda r: (-round(r[0], 2), r[1]))
        s0, gi, cov = order[0]
        s1 = order[1][0] if len(order) > 1 else 0.0
        items, sub_cov = self._pick(gi, toks, loc[gi])
        n_top = len(topical)
        explained = len(hit[gi]) / max(1, n_top)
        strong = sum(1 for x in hit[gi].values() if x >= 1.8)
        why = f"s={s0:.1f} next={s1:.1f} expl={explained:.2f} hits={len(hit[gi])}/{n_top} cov={max(cov, sub_cov):.2f}"
        if strict:
            n = norm(text)
            cue = 2 if _CUE.search(n) else 1 if _WEAK.search(n) else 0
            full = max(cov, sub_cov) >= 0.99
            nh = len(hit[gi])
            ok = s0 >= 7.5 and strong >= 1 and explained >= 0.34 and (
                (nh >= 2 and strong >= 2 and (explained >= 0.5 or cue == 2))
                or (cue == 2 and explained >= 0.6)
                or (full and (cue or n_top <= 2) and explained >= 0.6))
        else:
            # людина сама натиснула «що сказали?»: досить слабшого збігу, але більшість теми має збігтися —
            # інакше краще чесно передати питання ШІ, ніж показати чужу відповідь
            ok = s0 >= 7.5 and strong >= 1 and explained >= 0.5 and (
                len(hit[gi]) >= 2 or explained >= 0.67 or max(cov, sub_cov) >= 0.5)
            # …або серед балаканини чітко прозвучала рівно одна тема бази («подагра і щось там ще»)
            ok = ok or (s0 >= 7.5 and max(cov, sub_cov) >= 0.99 and max(hit[gi].values()) >= 2.3 and s1 <= 0.6 * s0)
        if not ok:
            return None
        return {"items": items, "score": s0, "why": why}

    @staticmethod
    def _cov(head: List[_T], toks: Sequence[str]) -> float:
        if not head:
            return 0.0
        qs = [_T(t) for t in toks]
        return sum(1 for h in head if any(sim(q, h) >= 0.72 for q in qs)) / len(head)

    def find_all(self, text: str) -> Optional[Dict]:
        """Як find(…, True), але якщо поспіль поставлено кілька РІЗНИХ питань — повертає всі (останнє — першим)."""
        whole = self.find(text, True)
        parts = [p for p in re.split(r"[.?!;\n]+", text) if len(p.split()) >= 2]
        if len(parts) < 2:
            return whole
        got = [r for p in parts if (r := self.find(p, True)) and r["why"] != "number"]
        groups: List[Dict] = []
        for r in got:                               # уточнення тієї самої теми — не окреме питання
            if not any(r["items"][0].parent is g["items"][0].parent for g in groups):
                groups.append(r)
        if len(groups) < 2:
            return whole or (groups[0] if groups else None)
        groups = groups[::-1][:3]
        return {"items": [i for g in groups for i in g["items"]], "score": groups[0]["score"],
                "why": " | ".join(g["why"] for g in groups)}

    def _pick(self, gi: int, toks: List[str], loc: Dict[int, Dict[str, float]]) -> Tuple[List, float]:
        """Усе питання чи окремий підпункт: підпункт — лише коли у фразі є слова саме про нього."""
        g = self.groups[gi]
        title = loc.get(-1, {})
        n = len(g["subs"])
        df = {t: sum(1 for si in range(n) if loc.get(si, {}).get(t, 0) >= 1.0) for t in toks}
        sc = []
        for si in range(n):
            v = 0.0
            for t, x in loc.get(si, {}).items():
                if x < 1.0 or (title.get(t, 0) >= x and not _gen(t)):
                    continue                                # це слово є і в назві — підпункт не вибирає
                v += x * math.log(1 + n / max(1, df[t])) * (0.8 if _gen(t) else 1.0)
            sc.append(v)
        best = max(sc) if sc else 0.0
        if best <= 0:
            return [g["q"]], 0.0
        si = sc.index(best)
        if sum(1 for x in title.values() if x >= 1.0) > sum(1 for x in loc.get(si, {}).values() if x >= 1.0):
            return [g["q"]], 0.0                            # названо все питання цілком, а не один його підпункт
        second = max((x for i, x in enumerate(sc) if i != si), default=0.0)
        if second >= 0.93 * best:
            return [g["q"]], 0.0                            # підпункти рівноцінні — показуємо все питання
        own = g["own"][si]
        if own and all(o[1] for o in own) and max(self._cov(o[1], toks) for o in own) == 0:
            return [g["q"]], 0.0        # у підпункту є власна тема, а її не назвали — показуємо все питання
        return [g["subs"][si]], max((self._cov(o[0], toks) for o in own), default=0.0)

    # ---------------------------------------------------------- читання вголос
    def is_reading(self, text: str, items: Sequence) -> bool:
        """Фраза — це уривок відповіді, яка зараз на екрані (студент читає її вголос), а не нове питання."""
        toks = [stem(t) for t in self.words(text)]
        if len(toks) < 5 or not items:
            return False
        bag: set = set()
        for it in items:
            if it.qid not in self._ans:
                subs = [it.sub] if it.sub else it.parent["subs"]
                self._ans[it.qid] = {stem(w) for s in subs
                                     for w in self.words(" ".join((s["a"], s.get("m") or "", s.get("s") or "", s["q"])))}
            bag |= self._ans[it.qid]
        return sum(1 for t in toks if t in bag) >= 0.6 * len(toks)


def load_index(bank: Optional[QuestionBank], folder: str) -> Optional[VoiceIndex]:
    if bank is None:
        return None
    extra: Dict[str, Sequence[str]] = {}
    try:
        with open(os.path.join(folder, "voice.json"), encoding="utf-8") as f:
            extra = json.load(f)
    except (OSError, ValueError):
        pass
    return VoiceIndex(bank, extra)
