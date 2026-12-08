"""ساخت app/data/hafez.txt از دیتابیس آفلاین گنجور (ganjoor.s3db).

استفاده:
    python tools/import_hafez.py ganjoor.s3db app/data/hafez.txt

فایل s3db را از بخش «دانلود» سایت گنجور (ganjoor.net) بگیرید. فقط کتابخانهٔ استاندارد پایتون لازم است.
اسکریپت دنبال شاعری با نام «حافظ» می‌گردد و غزل‌های او را (دسته‌ای که نامش «غزلیات» است) استخراج می‌کند."""
import sqlite3
import sys


def descendants(cur, root):
    ids, stack = [], [root]
    while stack:
        c = stack.pop()
        ids.append(c)
        stack.extend(r[0] for r in cur.execute("SELECT id FROM cat WHERE parent_id = ?", (c,)))
    return ids


def main(src: str, dst: str) -> None:
    cur = sqlite3.connect(src).cursor()
    row = cur.execute("SELECT id, cat_id FROM poet WHERE name LIKE '%حافظ%' LIMIT 1").fetchone()
    if not row:
        raise SystemExit("شاعری با نام «حافظ» در این دیتابیس پیدا نشد.")
    _, root = row
    cats = descendants(cur, root)
    ghazal_cats = [c for c in cats if (cur.execute("SELECT text FROM cat WHERE id = ?", (c,)).fetchone() or [""])[0].strip() == "غزلیات"]
    pool = []
    for g in ghazal_cats or [root]:
        pool.extend(descendants(cur, g))
    marks = ",".join("?" * len(pool))
    poems = cur.execute(f"SELECT id, title FROM poem WHERE cat_id IN ({marks}) ORDER BY id", pool).fetchall()
    blocks = []
    for pid, title in poems:
        verses = [v[0].strip() for v in cur.execute(
            "SELECT text FROM verse WHERE poem_id = ? AND position IN (0, 1) ORDER BY vorder, position", (pid,)) if v[0] and v[0].strip()]
        if verses:
            blocks.append(f"# {title}\n" + "\n".join(verses))
    with open(dst, "w", encoding="utf-8") as f:
        f.write("\n---\n".join(blocks) + "\n")
    print(f"{len(blocks)} غزل در {dst} نوشته شد.")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    main(sys.argv[1], sys.argv[2])
