"""База препаратів: читання db.json та імпорт з DOCX."""
from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from typing import Dict, List, Optional

SECTION_NAMES = [
    "Загальна патоморфологія", "Пухлини", "Серце та судини", "Органи дихання",
    "Шлунково-кишковий тракт", "Печінка, жовчні шляхи та підшлункова залоза",
    "Нирки та сечові шляхи", "Жіноча й чоловіча статева система, вагітність",
    "Ендокринна система", "Нервова система", "Кістково-м’язова система та суглоби",
    "Шкіра", "Кров, кістковий мозок та лімфоїдна тканина", "Інфекційні хвороби",
    "Імуногістохімічні та імунофлюоресцентні забарвлення", "Електронна мікроскопія",
]
FIELD_KEYS = ["Тип", "Орган", "Патологічний процес", "Забарвлення"]


def _norm(s: str) -> str:
    s = s.lower().replace("’", "'").replace("ʼ", "'")
    s = re.sub(r"\(.*?\)", " ", s)
    return re.sub(r"[^0-9a-zа-яіїєґ']+", " ", s).strip()


class Database:
    def __init__(self, folder: str) -> None:
        self.folder = folder
        with open(os.path.join(folder, "db.json"), encoding="utf-8") as f:
            data = json.load(f)
        self.entries: List[Dict] = data["entries"]
        self.by_id: Dict[str, Dict] = {e["id"]: e for e in self.entries}
        self.image_to_entries: Dict[str, List[str]] = {}
        for e in self.entries:
            for im in e["images"]:
                self.image_to_entries.setdefault(im["file"], []).append(e["id"])

    def image_path(self, file: str) -> str:
        return os.path.join(self.folder, "images", file)

    def index_items(self):
        return [(f, self.image_path(f)) for f in sorted(self.image_to_entries)
                if os.path.exists(self.image_path(f))]

    def image_label(self, entry_id: str, file: str) -> str:
        for im in self.by_id[entry_id]["images"]:
            if im["file"] == file:
                return im.get("label", "")
        return ""


# ---------------------------------------------------------------- імпорт DOCX
def parse_docx(path: str, out_dir: str, old: Optional[Database] = None) -> int:
    """Розбирає DOCX у out_dir/db.json + out_dir/images. Повертає кількість препаратів.

    Ознаки, описи з презентації та додані з неї препарати/фото переносяться зі старої бази.
    """
    import docx  # python-docx
    from docx.oxml.ns import qn

    d = docx.Document(path)
    tmp = tempfile.mkdtemp(prefix="prep_import_")
    img_dir = os.path.join(tmp, "images")
    os.makedirs(img_dir)
    blobs: Dict[str, str] = {}

    def save_image(rid: str) -> Optional[str]:
        if rid in blobs:
            return blobs[rid]
        try:
            part = d.part.related_parts[rid]
        except KeyError:
            return None
        name = os.path.basename(part.partname)
        with open(os.path.join(img_dir, name), "wb") as f:
            f.write(part.blob)
        blobs[rid] = name
        return name

    entries: List[Dict] = []
    section = ""
    cur: Optional[Dict] = None
    pending: List[Dict] = []
    head_re = re.compile(r"^(\d+)\.\s*(.*?)\s*(\[([^\]]+)\])?\s*$")
    field_re = re.compile(r"^(%s):\s*(.*)$" % "|".join(FIELD_KEYS))

    for p in d.element.body.iter(qn("w:p")):
        text = "".join(t.text or "" for t in p.iter(qn("w:t"))).strip()
        rids = [b.get(qn("r:embed")) for b in p.iter(qn("a:blip"))]
        if not text and not rids:
            continue
        if text in SECTION_NAMES:
            section = text
            continue
        m = head_re.match(text)
        if m and not rids:
            cur = {"id": m.group(1), "n": int(m.group(1)), "title": m.group(2).strip(),
                   "tag": (m.group(4) or "").strip(), "section": section,
                   "images": [], "fields": {}, "notes": [], "features": []}
            entries.append(cur)
            pending = []
            continue
        if cur is None:
            continue
        if rids:
            for rid in rids:
                name = save_image(rid)
                if name:
                    im = {"file": name, "label": ""}
                    cur["images"].append(im)
                    pending.append(im)
            if text:
                for im in pending:
                    im["label"] = text
                pending = []
            continue
        fm = field_re.match(text)
        if fm:
            cur["fields"][fm.group(1)] = fm.group(2)
            pending = []
            continue
        if text.startswith("⚠"):
            cur["notes"].append(text)
            continue
        if pending:
            for im in pending:
                im["label"] = text
            pending = []
            continue
        # невідомий заголовок розділу (новий у документі)
        if len(text) < 80 and text[:1].isupper():
            section = text

    # унікальні id
    seen: Dict[str, int] = {}
    for e in entries:
        k = e["id"]
        if k in seen:
            seen[k] += 1
            e["id"] = f"{k}_{seen[k]}"
        else:
            seen[k] = 0

    # перенос ознак, описів (з презентації) і доданих фото
    if old is not None:
        def key(oe):
            return _norm(oe.get("title_docx") or oe["title"])
        by_title: Dict[str, Dict] = {}
        for oe in old.entries:
            if oe.get("src") == "pdf":
                continue
            by_title.setdefault(key(oe) + "|" + oe.get("tag", ""), oe)
            by_title.setdefault(key(oe), oe)

        def carry(e: Dict, oe: Dict) -> None:
            e["features"] = oe.get("features", [])
            for k in ("desc", "title_docx"):
                if oe.get(k):
                    e[k] = oe[k]
            if oe.get("title_docx"):
                e["title"] = oe["title"]
                e["fields"] = dict(oe.get("fields", e["fields"]))
            for im in oe.get("images", []):
                if im.get("src") == "pdf" and os.path.exists(old.image_path(im["file"])):
                    shutil.copy2(old.image_path(im["file"]), os.path.join(img_dir, im["file"]))
                    e["images"].append(dict(im))

        for e in entries:
            oe = old.by_id.get(e["id"])
            if oe and oe.get("src") != "pdf" and key(oe) == _norm(e["title"]):
                carry(e, oe)
                continue
            oe = by_title.get(_norm(e["title"]) + "|" + e["tag"]) or by_title.get(_norm(e["title"]))
            if oe:
                carry(e, oe)
        # препарати, додані з презентації (у DOCX їх немає) — зберігаємо
        ids = {e["id"] for e in entries}
        nxt = max([int(re.match(r"\d+", i).group()) for i in ids if re.match(r"\d+", i)] + [0]) + 1
        for oe in old.entries:
            if oe.get("src") != "pdf":
                continue
            ne = json.loads(json.dumps(oe))
            if ne["id"] in ids:
                ne["id"] = str(nxt); ne["n"] = nxt; nxt += 1
            ids.add(ne["id"])
            for im in ne["images"]:
                if os.path.exists(old.image_path(im["file"])):
                    shutil.copy2(old.image_path(im["file"]), os.path.join(img_dir, im["file"]))
            entries.append(ne)

    entries = [e for e in entries if e["images"]]
    if not entries:
        shutil.rmtree(tmp, ignore_errors=True)
        raise ValueError("У документі не знайдено препаратів з картинками "
                         "(очікується формат «N. Назва» + картинка + «Тип/Орган/…»).")
    with open(os.path.join(tmp, "db.json"), "w", encoding="utf-8") as f:
        json.dump({"source": os.path.basename(path), "entries": entries}, f,
                  ensure_ascii=False, indent=1)
    if os.path.exists(out_dir):
        shutil.rmtree(out_dir)
    shutil.move(tmp, out_dir)
    return len(entries)
