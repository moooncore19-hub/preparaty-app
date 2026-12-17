"""Будує готовий індекс бази (data/index.npz), щоб застосунок стартував миттєво."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from prepscan.db import Database  # noqa: E402
from prepscan.matcher import Matcher  # noqa: E402
from prepscan.paths import bundled_data_dir  # noqa: E402

db = Database(bundled_data_dir())
m = Matcher()
m.build(db.index_items())
out = os.path.join(bundled_data_dir(), "index.npz")
m.save(out, compressed=True)
print(f"index: {len(db.index_items())} зображень -> {out} ({os.path.getsize(out) // 1024} КБ)")
