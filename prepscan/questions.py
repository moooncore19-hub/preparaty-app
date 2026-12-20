"""База теоретичних питань і пошук їх у тексті з екрана (стійкий до помилок OCR)."""
from __future__ import annotations

import json
import math
import os
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

# --------------------------------------------------------------------------- нормалізація
# латинські двійники кирилиці (OCR часто їх плутає) → кирилиця
_LAT = str.maketrans({"a": "а", "e": "е", "o": "о", "p": "р", "c": "с", "x": "х", "y": "у",
                      "i": "і", "k": "к", "m": "м", "t": "т", "h": "н", "b": "в", "u": "и",
                      "n": "п", "r": "г", "g": "д", "d": "д", "f": "ф", "l": "і", "s": "с", "w": "ш",
                      "ï": "ї", "ё": "е"})
# «згортання» близьких літер: українська, російська і помилки OCR дають одне й те саме
_FOLD = str.maketrans({"і": "и", "ї": "и", "й": "и", "ы": "и", "є": "е", "э": "е", "ґ": "г",
                       "ъ": "", "ь": "", "'": "", "’": "", "ʼ": "", "`": "", "´": ""})
_WORD = re.compile(r"[а-яa-z0-9]+")

_STOP = {"та", "або", "при", "для", "від", "його", "їх", "що", "як", "і", "й", "в", "у", "з", "із",
         "зі", "на", "до", "по", "не", "це", "чи", "а", "но", "и", "с", "к", "о", "об", "за", "між",
         "під", "над", "через", "без", "їхні", "залежно"}
_STOP_F = {w.translate(_LAT).translate(_FOLD) for w in _STOP}
# закінчення (уже після «згортання» літер), найдовші першими
_ENDS = sorted({"ами", "ями", "ови", "еви", "ого", "ому", "ими", "ии", "ою", "ею", "ия", "ию", "ив",
                "ах", "ях", "ам", "ям", "ом", "ем", "ои", "еи", "ая", "ое", "ые", "ых",
                "а", "я", "у", "ю", "и", "е", "о"}, key=len, reverse=True)
STEM_MAX = 14


def _stem(w: str) -> str:
    for e in _ENDS:
        if len(w) - len(e) >= 3 and w.endswith(e):
            w = w[:-len(e)]
            break
    return w[:STEM_MAX]


_I_LIKE = re.compile(r"(?<=[^\W\d_])[!|/1l](?=[^\W\d_]|\b)|\b[!|/1](?=[^\W\d_]{2,})")


def fold(text: str) -> str:
    # «!», «/», «|», «1», «l» усередині слова — так російський OCR читає українські «і»/«ї»
    t = _I_LIKE.sub("і", text)
    t = t.lower().translate(_LAT).translate(_FOLD)
    return t


def stems(text: str, keep_stop: bool = False) -> List[str]:
    out = []
    for w in _WORD.findall(fold(text)):
        if not keep_stop and (w in _STOP_F or len(w) < 3):
            continue
        if w.isdigit():
            continue
        out.append(_stem(w))
    return out


def _del1(s: str) -> List[str]:
    return [s[:i] + s[i + 1:] for i in range(len(s))]


_CHEAP_SUB = {frozenset(p) for p in ("юи", "щц", "щш", "пн", "ин", "лд", "ьи")}


def _close(a: str, b: str) -> bool:
    """Однакові стеми або мала зважена відстань: типові помилки OCR коштують половину."""
    if a == b:
        return True
    m = min(len(a), len(b))
    if m < 5:
        return False
    sa, sb = (a, b) if len(a) <= len(b) else (b, a)
    if m >= 6 and sb.startswith(sa):           # різні закінчення
        return True
    if abs(len(a) - len(b)) > 2:
        return False
    lim = 4 if m >= 9 else (2 if m >= 6 else 1)   # у півкроках
    return _lev(a, b, lim) <= lim


def _lev(a: str, b: str, lim: int) -> int:
    """Відстань у півкроках: «и» пропущена/зайва та схожі літери — 1, решта — 2."""
    def ind(c: str) -> int:
        return 1 if c == "и" else 2
    prev = [0]
    for cb in b:
        prev.append(prev[-1] + ind(cb))
    for ca in a:
        cur = [prev[0] + ind(ca)]
        best = cur[0]
        for j, cb in enumerate(b, 1):
            if ca == cb:
                sub = 0
            elif frozenset((ca, cb)) in _CHEAP_SUB:
                sub = 1
            else:
                sub = 2
            v = min(prev[j] + ind(ca), cur[j - 1] + ind(cb), prev[j - 1] + sub)
            cur.append(v)
            best = min(best, v)
        if best > lim:
            return lim + 1
        prev = cur
    return prev[-1]


# --------------------------------------------------------------------------- база
@dataclass
class QItem:
    qid: str                 # «1-13.2» (частина-номер) або «1-13» для всього питання
    part: int
    number: str              # «13.2» або «13»
    text: str                # формулювання
    parent: Dict             # питання цілком
    sub: Optional[Dict]      # підпитання або None (якщо це саме питання)
    st: List[str] = field(default_factory=list)


class QuestionBank:
    def __init__(self, path: str) -> None:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        self.source = data.get("source", "")
        self.questions: List[Dict] = data["questions"]
        self.items: List[QItem] = []
        self.by_id: Dict[str, QItem] = {}
        for q in self.questions:
            parent = QItem(f'{q["part"]}-{q["n"]}', q["part"], str(q["n"]), q["title"], q, None)
            self._add(parent)
            for s in q["subs"]:
                self._add(QItem(f'{q["part"]}-{s["n"]}', q["part"], s["n"], s["q"], q, s))
        # IDF по стемах формулювань
        df: Dict[str, int] = {}
        for it in self.items:
            for s in set(it.st):
                df[s] = df.get(s, 0) + 1
        n = len(self.items)
        self.idf = {s: math.log(1 + n / c) for s, c in df.items()}
        self.n_subs = sum(len(q["subs"]) for q in self.questions)

    def _add(self, it: QItem) -> None:
        it.st = list(dict.fromkeys(stems(it.text)))
        self.items.append(it)
        self.by_id[it.qid] = it

    def catalog(self) -> str:
        """Стислий перелік для ШІ: id → формулювання."""
        rows = []
        for q in self.questions:
            rows.append(f'{q["part"]}-{q["n"]} {q["title"]}')
            for s in q["subs"]:
                rows.append(f'  {q["part"]}-{s["n"]} {s["q"]}')
        return "\n".join(rows)

    # ------------------------------------------------------------------ пошук
    def match(self, lines: Sequence[str], max_results: int = 6) -> List[Dict]:
        """lines — рядки тексту з екрана згори донизу. Повертає [{qid, score, line, kind}]."""
        L = [stems(t) for t in lines]
        if not any(L):
            return []
        # індекс: стем → рядки; нечіткий збіг — серед слів з тією самою першою літерою
        exact: Dict[str, set] = {}
        by_first: Dict[str, List[str]] = {}
        for i, ws in enumerate(L):
            for w in ws:
                if w not in exact:
                    exact[w] = set()
                    if len(w) >= 5:
                        by_first.setdefault(w[0], []).append(w)
                exact[w].add(i)

        def where(s: str) -> set:
            r = set(exact.get(s, ()))
            if len(s) >= 5:
                for w in by_first.get(s[0], ()):
                    if w != s and _close(s, w):
                        r |= exact[w]
            return r

        cache: Dict[str, set] = {}
        found = []
        n = len(L)
        for it in self.items:
            if not it.st:
                continue
            w_tot = sum(self.idf[s] for s in it.st)
            locs = []
            for s in it.st:
                if s not in cache:
                    cache[s] = where(s)
                locs.append(cache[s])
            cand_lines = set().union(*locs)
            if not cand_lines:
                continue
            best = (0.0, -1, 0)
            for i in sorted(cand_lines):
                for span in (1, 2, 3):
                    win = set(range(i, min(n, i + span)))
                    cov = sum(self.idf[s] for s, lc in zip(it.st, locs) if lc & win) / w_tot
                    if cov > best[0] + 1e-9:
                        best = (cov, i, span)
            cov, i, span = best
            if i < 0:
                continue
            k = len(it.st)
            rng = range(i, min(n, i + span))
            win_words = sum(len(L[j]) for j in rng)
            # «чистота»: яка частка слів вікна належить формулюванню (питання зазвичай стоїть окремо)
            hit_words = sum(1 for j in rng for w in L[j] if any(_close(w, s_) for s_ in it.st))
            purity = min(1.0, hit_words / max(1, win_words))
            # короткі формулювання (1–2 стеми) — лише якщо рядок майже ними й вичерпується
            if k <= 2:
                ok = cov >= 0.999 and win_words <= k + 3 and span == 1
            elif k == 3:
                ok = cov >= 0.999 and span <= 2 and win_words <= 3 * k + 4 and purity >= 0.5
            else:
                need = 0.8 if k <= 5 else 0.72
                ok = cov >= need and win_words <= 3 * k + 8 and purity >= 0.45
            if ok:
                found.append({"qid": it.qid, "score": round(cov, 3), "line": i, "span": span,
                              "weight": w_tot * cov, "kind": "sub" if it.sub else "question"})
        if not found:
            return []
        # один рядок — одне питання: лишаємо найважче (найспецифічніше) формулювання
        found.sort(key=lambda r: (-r["weight"], -r["score"], r["kind"] != "sub"))
        taken_lines: set = set()
        out = []
        for r in found:
            span = set(range(r["line"], r["line"] + r["span"]))
            if span & taken_lines:
                continue
            taken_lines |= span
            out.append(r)
        # підпитання + його батьківське питання → лишаємо обидва, але батька після
        out.sort(key=lambda r: r["line"])
        return out[:max_results]


# --------------------------------------------------------------------------- евристики
_Q_START = tuple(fold(w) for w in (
    "що ", "які ", "яка ", "який ", "яке ", "як ", "чому ", "чим ", "де ", "коли ", "скільки ",
    "назвіть", "перелічіть", "перерахуйте", "опишіть", "поясніть", "охарактеризуйте", "дайте визначення",
    "визначте", "наведіть", "розкажіть", "в чому", "у чому", "порівняйте", "обґрунтуйте",
    "что ", "какие ", "какая ", "какой ", "как ", "почему ", "назовите", "перечислите", "опишите",
    "объясните", "дайте определение", "охарактеризуйте", "приведите"))
_OPT = re.compile(r"^\s*[\(\[]?(?:[A-Ea-eАБВГДЕСОабвгдесо]|[1-5])\s*[\.\)\]]\s*\S")


def question_lines(lines: Sequence[str]) -> List[int]:
    """Індекси рядків, схожих на питання (знак питання або питальне/наказове слово на початку)."""
    out = []
    for i, t in enumerate(lines):
        s = t.strip()
        if len(_WORD.findall(fold(s))) < 3:
            continue
        f = fold(s)
        f = re.sub(r"^[\d\.\)\s№-]+", "", f)
        if s.rstrip().endswith("?") or f.startswith(_Q_START):
            out.append(i)
    return out


_NUM = re.compile(r"^\s*(?:\d{1,2}(?:\.\d{1,2})?[\.\)]|№\s*\d+)\s+\S")


def numbered_lines(lines: Sequence[str]) -> List[int]:
    """Пронумеровані рядки з ≥3 слів (білет: «1. Класифікація гіпоксії…») — кандидати в питання."""
    return [i for i, t in enumerate(lines)
            if _NUM.match(t) and len(_WORD.findall(fold(t))) >= 3 and not t.rstrip().endswith((".", ":", ";", ","))]


def has_mcq(lines: Sequence[str]) -> bool:
    """Тест з варіантами відповідей: щонайменше 3 рядки-варіанти (A. … / а) …) у межах 10 рядків."""
    idx = [i for i, t in enumerate(lines) if _OPT.match(t)]
    return any(idx[k + 2] - idx[k] <= 10 for k in range(len(idx) - 2))


def text_key(lines: Sequence[str]) -> str:
    """Ключ для кешу відповідей ШІ: стемовані питальні рядки (стійко до дрібних змін екрана)."""
    idx = question_lines(lines)
    pick = [lines[i] for i in idx] or list(lines)
    return " ".join(" ".join(stems(t)) for t in pick)[:2000]


def load_bank(folder: str) -> Optional[QuestionBank]:
    p = os.path.join(folder, "questions.json")
    if not os.path.exists(p):
        return None
    return QuestionBank(p)
