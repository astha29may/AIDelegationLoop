#!/usr/bin/env python3
"""List every file that mentions a name. Usage: find_name.py <repo_dir> <name>"""
import sys
from pathlib import Path

if len(sys.argv) != 3:
    sys.exit(__doc__)
root, name = Path(sys.argv[1]), sys.argv[2]
hits = 0
for path in sorted(p for p in root.rglob("*") if p.is_file() and ".git" not in p.parts):
    try:
        lines = path.read_text().splitlines()
    except UnicodeDecodeError:
        continue
    for n, line in enumerate(lines, 1):
        if name in line:
            print(f"{path.relative_to(root)}:{n}: {line.strip()}")
            hits += 1
print(f"{hits} hit(s)")
