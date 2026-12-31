"""Copies the bot's databases while it runs, checks each copy, keeps the newest N days.  backup.py LIVE-FOLDER TARGET N"""
import shutil, sqlite3, sys, time
from pathlib import Path

src, dst, keep = Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3])
out = dst / time.strftime("%Y-%m-%d", time.gmtime())
out.mkdir(parents=True, exist_ok=True)
dbs = sorted(src.glob("*.db"))
if not dbs:
    sys.exit(f"nothing to copy in {src}")
for f in dbs:
    a, b = sqlite3.connect(f"file:{f}?mode=ro", uri=True), sqlite3.connect(out / f.name)
    a.backup(b)
    if b.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        sys.exit(f"copy of {f.name} is damaged")
    a.close(); b.close()
for old in sorted(d for d in dst.iterdir() if d.is_dir())[:-keep]:
    shutil.rmtree(old)
print(f"copied {len(dbs)} databases to {out}")
