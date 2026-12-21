"""База теоретичних питань і пошук їх у тексті з екрана (стійкий до помилок OCR)."""
from __future__ import annotations

import difflib
import hashlib
import json
import math
import os
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence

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
    # NFC: «й», «ї» можуть прийти розкладеними (літера + окремий знак) — тоді слово розпадалося б на шматки
    t = _I_LIKE.sub("і", unicodedata.normalize("NFC", text))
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


_CHEAP_SUB = {frozenset(p) for p in ("юи", "щц", "щш", "пн", "ин", "лд", "ьи")}


def _close(a: str, b: str) -> bool:
    """Однакові стеми або мала зважена відстань: типові помилки OCR коштують половину."""
    if a == b:
        return True
    m = min(len(a), len(b))
    if m < 5:
        return False
    sa, sb = (a, b) if len(a) <= len(b) else (b, a)
    # різні закінчення того самого слова (а не довше слово з тим самим початком:
    # «тромбоцит» ≠ «тромбоцитопат», «гіпоксі» ≠ «гіпоксемі»)
    if m >= 6 and sb.startswith(sa) and len(sb) - len(sa) <= 1:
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


_LEAD_NUM = re.compile(r"^\W{0,3}(\d{1,3})(?:\s?[\.,]\s?(\d{1,2}))?\s?[\.\)]?(?=\s+\D|\s*$)")


def lead_number(line: str) -> Optional[str]:
    """Номер на початку рядка: «13.2. Класифікація…» → «13.2», «7) Шок» → «7»."""
    m = _LEAD_NUM.match(line)
    if not m:
        return None
    return f"{int(m.group(1))}.{int(m.group(2))}" if m.group(2) else str(int(m.group(1)))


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
    def verify(self, qid: str, text: str) -> bool:
        """Чи справді формулювання text (як його переписав ШІ) — це питання qid з бази.
        Захист від зіставлення «за номером»: потрібна суттєва спільність слів в обидва боки."""
        it = self.by_id.get(qid)
        if it is None:
            return False
        ts = stems(text)
        if not ts:
            return False
        own = list(it.st)
        if it.sub:
            ctx = set(own) | set(stems(it.parent["title"]))
        else:
            ctx = set(own)
            for sb in it.parent["subs"]:
                ctx |= set(stems(sb["q"]))

        def has(words, w):
            return any(_close(w, x) for x in words)

        w_own = sum(self.idf.get(x, 3.0) for x in own) or 1.0
        cov_item = sum(self.idf.get(x, 3.0) for x in own if has(ts, x)) / w_own
        w_txt = sum(self.idf.get(x, 3.0) for x in ts) or 1.0
        cov_text = sum(self.idf.get(x, 3.0) for x in ts if has(ctx, x)) / w_txt
        return cov_item >= 0.5 and cov_text >= 0.45

    def match(self, lines: Sequence[str], max_results: int = 12, with_hidden: bool = False) -> List[Dict]:
        """lines — рядки тексту з екрана в порядку читання. Повертає [{qid, score, line, span, kind}].
        with_hidden=True — разом із заголовками питань, які не показуються окремо (позначка "hidden"),
        бо на екрані є їхні підпитання: потрібні, щоб знати, які рядки вже «розпізнані»."""
        L = [stems(t) for t in lines]
        if not any(L):
            return []
        nums = [lead_number(t) for t in lines]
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

        vocab = self.idf

        def where(s: str) -> Dict[int, float]:
            """Рядки, де є стем s, з якістю збігу: 1.0 — точний, 0.92 — інше закінчення, 0.8 — помилка OCR."""
            r: Dict[int, float] = {i: 1.0 for i in exact.get(s, ())}
            if len(s) >= 5:
                for w in by_first.get(s[0], ()):
                    if w == s or not _close(s, w):
                        continue
                    sa, sb = (s, w) if len(s) <= len(w) else (w, s)
                    if sb.startswith(sa):
                        q = 0.92
                    elif w in vocab:
                        # слово прочитане правильно — це ІНШИЙ термін бази («гіпо…» ≠ «гіпер…»,
                        # «нефротичний» ≠ «нефритичний»), а не помилка розпізнавання
                        continue
                    else:
                        q = 0.8
                    for i in exact[w]:
                        if r.get(i, 0.0) < q:
                            r[i] = q
            return r

        cache: Dict[str, Dict[int, float]] = {}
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
                    win = range(i, min(n, i + span))
                    cov = sum(self.idf[s] for s, lc in zip(it.st, locs) if any(j in lc for j in win)) / w_tot
                    # рядок починається з номера саме цього питання — сильна підказка
                    if nums[i] == it.number:
                        cov += 1e-6
                    if cov > best[0] + 1e-9:
                        best = (cov, i, span)
            cov, i, span = best
            if i < 0:
                continue
            k = len(it.st)
            rng = range(i, min(n, i + span))
            win_words = sum(len(L[j]) for j in rng)
            # «чистота»: яка частка слів вікна належить формулюванню (питання зазвичай стоїть окремо)
            extra_w = 0.0
            hit_words = 0
            for j in rng:
                for w in L[j]:
                    if any(_close(w, s_) for s_ in it.st):
                        hit_words += 1
                    else:
                        extra_w += self.idf.get(w, 3.0)
            numbered = nums[i] == it.number
            n_hit = sum(1 for lc in locs if any(j in lc for j in rng))
            # «зайві» слова у вікні — ті, яких немає у формулюванні. Рядок має БУТИ цим питанням,
            # а не просто містити його слова: інакше «кропив'янка, набряк Квінке» стає питанням
            # «Набряки», а чуже питання з кількома спільними словами — питанням з бази
            extra = win_words - hit_words
            missing = k - n_hit
            # допуск для пронумерованого рядка: замість не знайденого слова формулювання в рядку
            # стоїть СХОЖЕ слово (спотворене розпізнаванням), а не просто інше слово
            garbled_ok = False
            if numbered and missing == 1 and extra <= 1:
                miss = [s_ for s_, lc in zip(it.st, locs) if not any(j in lc for j in rng)]
                others = [w for j in rng for w in L[j] if not any(_close(w, s_) for s_ in it.st)]
                garbled_ok = bool(miss) and any(
                    _lev(w, miss[0], max(3, int(len(miss[0]) * 0.9))) <= max(3, int(len(miss[0]) * 0.9))
                    for w in others)
            if k <= 2:
                ok = cov >= 0.999 and span == 1 and extra == 0
            elif k == 3:
                ok = (cov >= 0.999 and span <= 2 and extra <= 1) or (garbled_ok and span == 1 and cov >= 0.4)
            else:
                # пропущені слова формулювання + чужі слова в рядку: разом небагато
                # (одне слово могло не прочитатися, одне — прочитатися з помилкою)
                if k <= 5:
                    ok = cov >= 0.8 and missing <= 1 and missing + extra <= 2
                else:
                    ok = cov >= 0.72 and missing <= 2 and missing + extra <= 3
                # рядок починається саме з номера цього питання: одне слово з помилкою розпізнавання
                # замість правильного — допустимо (чуже питання з тим самим номером так не пройде:
                # у нього не збігаються більшість слів)
                ok = ok or (garbled_ok and cov >= 0.6)
            if ok:
                # наскільки формулювання і рядок збігаються як множини слів (з вагами):
                # точне й повне формулювання перемагає і довше «частково схоже», і коротше «вкладене»
                got = sum(self.idf[s] * max((lc.get(j, 0.0) for j in rng), default=0.0)
                          for s, lc in zip(it.st, locs))
                sim = got / (w_tot + extra_w)
                found.append({"qid": it.qid, "score": round(min(cov, 1.0), 3), "line": i, "span": span,
                              # номер рядка лише розв'язує нічию між однаковими формулюваннями
                              "weight": got, "sim": sim * (1.02 if numbered else 1.0),
                              "kind": "sub" if it.sub else "question",
                              "loose": False})
        if not found:
            return []
        # один рядок — одне питання: лишаємо формулювання, що найточніше збігається з рядком
        found.sort(key=lambda r: (-round(r["sim"], 3), -r["weight"], r["kind"] != "sub"))
        taken_lines: set = set()
        out = []
        for r in found:
            span = set(range(r["line"], r["line"] + r["span"]))
            if span & taken_lines:
                continue
            taken_lines |= span
            out.append(r)
        # заголовок питання разом з його ж підпитаннями — лишаємо тільки підпитання (без дубля)
        with_subs = {id(self.by_id[r["qid"]].parent) for r in out if r["kind"] == "sub"}
        for r in out:
            if r["kind"] != "sub" and id(self.by_id[r["qid"]].parent) in with_subs:
                r["hidden"] = True
        out.sort(key=lambda r: r["line"])
        # Документ «заголовок + підпитання», прокручений так, що внизу екрана вже видно заголовок
        # НАСТУПНОГО питання (без його підпитань): це край екрана, а не питання, на яке треба відповідати.
        if len(out) >= 3 and out[-1]["kind"] != "sub" and not out[-1].get("hidden"):
            per_parent: Dict[int, int] = {}
            for r in out[:-1]:
                if r["kind"] == "sub":
                    k = id(self.by_id[r["qid"]].parent)
                    per_parent[k] = per_parent.get(k, 0) + 1
            if per_parent and max(per_parent.values()) >= 2:
                out[-1]["hidden"] = True
                out[-1]["edge"] = True
        shown = [r for r in out if not r.get("hidden")][:max_results]
        if with_hidden:
            return shown + [r for r in out if r.get("hidden")]
        return shown


    def resolve(self, lines: Sequence[str]) -> Dict:
        """Усе, що на екрані з бази, і що лишилося для ШІ.
        {"found": збіги (як у match, with_hidden), "covered": рядки, що належать питанням з бази,
         "rest": [текст питання не з бази, …]}.
        Якщо питання вже впізнано (заголовок або хоч один його підпункт прочитано чисто), то інший рядок
        з номером підпункту ЦЬОГО Ж питання — теж з бази, навіть коли прочитався з помилками."""
        found = self.match(lines, with_hidden=True)
        nums = [_lead(t) for t in lines]
        covered: set = set()
        for m in found:
            covered |= set(range(m["line"], m["line"] + m["span"]))
        parents: Dict[str, Optional[QItem]] = {}
        clean: Dict[int, int] = {}             # скільки рядків кожного питання вже впізнано
        for m in found:
            k = id(self.by_id[m["qid"]].parent)
            clean[k] = clean.get(k, 0) + 1
        for m in found:
            it = self.by_id[m["qid"]]
            if m.get("edge") or (m["score"] < 0.9 and clean[id(it.parent)] < 2):
                continue
            if nums[m["line"]].split(".")[0] != str(it.parent["n"]):
                continue                       # у документі своя нумерація — на номери не спираємось
            k = str(it.parent["n"])
            if k in parents and parents[k] is not None and parents[k].parent is not it.parent:
                parents[k] = None              # питання з обох частин з одним номером — неоднозначно
            elif k not in parents:
                parents[k] = it
        # хвіст перенесеного заголовка («19. … лейкоцитів при / запаленні») схожий на назву іншого питання —
        # це не окреме питання
        for m in list(found):
            j = m["line"]
            if (m["kind"] != "sub" and not nums[j] and j > 0 and parents.get(nums[j - 1]) is not None
                    and parents[nums[j - 1]].parent is not self.by_id[m["qid"]].parent):
                found.remove(m)
        have = {m["qid"] for m in found}
        extra = []
        for i, t in enumerate(lines):
            if i in covered or not nums[i]:
                continue
            head, _, tail = nums[i].partition(".")
            ref = parents.get(head)
            if ref is None:
                continue
            if not tail:
                covered.add(i)                 # заголовок того самого питання
                continue
            it = next((x for x in self.items if x.sub and x.parent is ref.parent and x.number == nums[i]), None)
            if it is None or self._other_words(t, it) or not _alike(t, it.text, ALIKE if clean[id(it.parent)] < 2 else ALIKE_SURE):
                continue
            covered.add(i)
            if it.qid not in have:
                have.add(it.qid)
                extra.append({"qid": it.qid, "score": 0.5, "line": i, "span": 1, "weight": 0.0, "sim": 0.5,
                              "kind": "sub", "loose": True})
        # між впізнаними підпунктами одного питання пропущено один, а рядка з таким номером не прочитано —
        # він теж на екрані
        for ref in [x for x in parents.values() if x is not None]:
            subs = [x for x in self.items if x.sub and x.parent is ref.parent]
            on = [k for k, x in enumerate(subs) if x.qid in have]
            for k in range(on[0], on[-1]) if len(on) >= 2 else ():
                if subs[k].qid not in have and subs[k].number not in nums:
                    line = next(m["line"] for m in found + extra if m["qid"] == subs[k - 1].qid)
                    have.add(subs[k].qid)
                    extra.append({"qid": subs[k].qid, "score": 0.5, "line": line, "span": 0, "weight": 0.0,
                                  "sim": 0.5, "kind": "sub", "loose": True})
        if extra:
            # поруч із повністю показаним питанням окремі підпункти не потрібні; якщо ж їх видно на екрані —
            # показуємо саме підпункти, а не заголовок
            for m in found:
                if m["kind"] != "sub" and any(self.by_id[e["qid"]].parent is self.by_id[m["qid"]].parent
                                              for e in extra):
                    m["hidden"] = True
            found = sorted(found + extra, key=lambda r: r["line"])
        # продовження питання, перенесене на наступний рядок
        for m in found:
            st = self.by_id[m["qid"]].st
            for j in range(m["line"] + m["span"], min(len(lines), m["line"] + m["span"] + 2)):
                ws = stems(lines[j])
                if j in covered or nums[j] or not ws:
                    break
                if sum(any(_close(w, x) for x in st) for w in ws) * 2 < len(ws):
                    break
                covered.add(j)
        return {"found": found, "covered": covered, "rest": self._rest(lines, nums, found, covered)}

    def _other_words(self, line: str, it: QItem) -> bool:
        """У рядку є правильно прочитаний термін бази, якого немає у формулюванні it, — отже, це інше питання,
        а не помилка розпізнавання."""
        return any(len(w) >= 3 and w in self.idf and not any(_close(w, x) for x in it.st) for w in stems(line))

    def _rest(self, lines, nums, found, covered) -> List[str]:
        """Питання екрана, яких немає в базі (рядки перенесеного питання — разом, тест — разом із варіантами)."""
        ql = {i for i in question_lines(lines) if i not in covered}
        mc = [i for i in mcq_lines(lines) if i not in covered]
        groups: List[List[int]] = []
        for i in mc:
            if groups and i - groups[-1][-1] <= 1 and not (i in ql and len(groups[-1]) >= 3):
                groups[-1].append(i)
            else:
                groups.append([i])
        groups = [g for g in groups if len(g) >= 3]
        used = {i for g in groups for i in g}
        nl = [i for i in numbered_lines(lines) if i not in covered]
        if found:
            # поруч із питаннями з бази — лише рядки з такою ж нумерацією, як у них («48.1» або «7.»):
            # звичайні нумеровані списки в тексті документа питаннями не є
            kinds = {"." in nums[m["line"]] for m in found if not m.get("hidden") and nums[m["line"]]}
            nl = [i for i in nl if ("." in nums[i]) in kinds]
        for i in sorted((ql | set(nl)) - used):
            prev = groups[-1] if groups else None
            if (prev and prev[-1] == i - 1 and prev[-1] not in used and not nums[i]
                    and not lines[i - 1].rstrip().endswith("?")):
                prev.append(i)
            else:
                groups.append([i])
        groups.sort()
        return ["\n".join(lines[i].strip() for i in g) for g in groups]


_LEAD = re.compile(r"^\s*(\d{1,2}(?:\.\d{1,2})?)\s*[\.\)]\s")


def _lead(line: str) -> str:
    m = _LEAD.match(line)
    return lead_number(line) or (m.group(1) if m else "")


def _alike(line: str, text: str, limit: float) -> bool:
    """Чи може рядок бути цим формулюванням, прочитаним з помилками (номер і питання вже збіглися)."""
    letters = [c for c in line if c.isalpha()]
    if sum("\u0400" <= c <= "\u04ff" for c in letters) < 0.6 * len(letters):
        return True                            # замість кирилиці — «кракозябри»: лишається номер
    a = re.sub(r"^[\d\.\s]+|\(.*$", "", fold(line)).strip()
    b = re.sub(r"\(.*$", "", fold(text)).strip()
    if len(a) < 0.8 * len(b):
        b = b[:len(a) + 2]                     # питання перенесено — порівнюємо початок
    return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio() >= limit


ALIKE = 0.6               # впізнано лише один рядок питання
ALIKE_SURE = 0.5          # впізнано вже кілька рядків того самого питання


# --------------------------------------------------------------------------- евристики
_Q_START = tuple(fold(w) for w in (
    "що ", "які ", "яка ", "який ", "яке ", "як ", "чому ", "чим ", "де ", "коли ", "скільки ",
    "назвіть", "перелічіть", "перерахуйте", "опишіть", "поясніть", "охарактеризуйте", "дайте визначення",
    "визначте", "наведіть", "розкажіть", "в чому", "у чому", "порівняйте", "обґрунтуйте",
    "что ", "какие ", "какая ", "какой ", "как ", "почему ", "назовите", "перечислите", "опишите",
    "объясните", "дайте определение", "охарактеризуйте", "приведите"))
_OPT = re.compile(r"^\s*[\(\[]?(?:[A-Ea-eАБВГДЕСОабвгдесо]|[1-5])\s*[\.\)\]]\s*[^\s\d]")


_QMARK = re.compile(r"[^\W\d_][»\"”)\]]?\s?\?(?:\s|$)")
_CYR_WORD = re.compile(r"[а-яіїєґё]{2,}", re.I)


def question_lines(lines: Sequence[str]) -> List[int]:
    """Індекси рядків, схожих на питання: знак питання після слова або питальне/наказове слово на початку.
    Адреси сайтів («…/watch?v=…») і рядки без кирилиці не рахуються."""
    out = []
    for i, t in enumerate(lines):
        s = t.strip()
        if len(_WORD.findall(fold(s))) < 3 or len(_CYR_WORD.findall(s)) < 2:
            continue
        f = re.sub(r"^[\d\.\)\s№-]+", "", fold(s))
        if _QMARK.search(s) or f.startswith(_Q_START):
            out.append(i)
    return out


_NUM = re.compile(r"^\s*(?:\d{1,2}(?:\.\d{1,2})?[\.\)]|№\s*\d+)\s+\S")


def numbered_lines(lines: Sequence[str]) -> List[int]:
    """Пронумеровані рядки з ≥3 слів (білет: «1. Класифікація гіпоксії…») — кандидати в питання."""
    return [i for i, t in enumerate(lines)
            if _NUM.match(t) and len(_WORD.findall(fold(t))) >= 3 and not t.rstrip().endswith((".", ":", ";", ","))]


_OPT_DIGIT = re.compile(r"^\s*[\(\[]?[1-5]\s*[\.\)\]]\s*[^\s\d]")      # «1. …», але не «1.1. …»


def mcq_lines(lines: Sequence[str]) -> List[int]:
    """Рядки тесту з варіантами відповідей: ≥3 варіанти (A. … / а) …) у межах 8 рядків, разом із умовою
    (до 3 рядків перед першим варіантом). Варіанти з цифрами (1. 2. 3.) — лише якщо перед ними є питання:
    звичайний нумерований список тестом не вважається."""
    letter = [i for i, t in enumerate(lines) if _OPT.match(t) and not _OPT_DIGIT.match(t)]
    digit = [i for i, t in enumerate(lines) if _OPT_DIGIT.match(t)]
    ql = set(question_lines(lines))
    out: set = set()

    def blocks(idx: List[int]):
        k = 0
        while k + 2 < len(idx):
            if idx[k + 2] - idx[k] <= 8:
                e = k + 2
                while e + 1 < len(idx) and idx[e + 1] - idx[e] <= 3:
                    e += 1
                yield idx[k], idx[e]
                k = e + 1
            else:
                k += 1

    def head(a: int) -> int:
        """Початок умови тесту: найближчий питальний рядок у межах 3 над варіантами, інакше 2 рядки."""
        qs = [i for i in range(max(0, a - 3), a) if i in ql]
        if not qs:
            return max(0, a - 2)
        k = qs[-1]
        while k - 1 in qs and not lines[k - 1].rstrip().endswith(("?", ".")):
            k -= 1                                # умова, перенесена на кілька рядків
        return k

    for a, b in blocks(letter):
        heads = {lines[i].strip().lstrip("([")[:1].lower() for i in letter if a <= i <= b}
        if len(heads) >= 2:                       # «а) … а) … а) …» — не варіанти
            out |= set(range(head(a), b + 1))
    for a, b in blocks(digit):
        if any(i in ql for i in range(max(0, a - 3), a)):
            out |= set(range(head(a), b + 1))
    return sorted(out)


def has_mcq(lines: Sequence[str]) -> bool:
    return bool(mcq_lines(lines))


def text_key(lines: Sequence[str]) -> str:
    """Ключ для кешу відповідей ШІ: відбиток рядків-питань (питальні, пронумеровані, тести).
    Стійкий до дрібних змін решти екрана (годинник, чат); якщо таких рядків немає — увесь текст."""
    idx = sorted(set(question_lines(lines)) | set(numbered_lines(lines)) | set(mcq_lines(lines)))
    pick = [lines[i] for i in idx] or list(lines)
    rows = [" ".join(stems(t, keep_stop=True)) for t in pick]
    body = "\n".join(r for r in rows if r)
    return hashlib.sha1(body.encode("utf-8")).hexdigest()


def load_bank(folder: str) -> Optional[QuestionBank]:
    p = os.path.join(folder, "questions.json")
    if not os.path.exists(p):
        return None
    return QuestionBank(p)
