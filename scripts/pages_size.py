"""What the built Pages site consists of, as Markdown: python3 scripts/pages_size.py web/dist"""

from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

LIMIT_MB = 1000


def folder(parts: tuple[str, ...]) -> str:
    """The group of a file: two folders deep, the scores and api/v1 three, the AI files five."""
    folders = parts[:-1]
    depth = 3 if folders[:2] in (("data", "scores"), ("api", "v1")) else 2
    if folders[:3] == ("data", "scores", "ai"):
        depth = 5
    return "/".join(folders[:depth]) or "(root)"


def report(root: Path) -> str:
    folders: Counter[str] = Counter()
    types: Counter[str] = Counter()
    files: list[tuple[int, str]] = []
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        size = path.stat().st_size
        parts = path.relative_to(root).parts
        folders[folder(parts)] += size
        types[path.suffix or "(none)"] += size
        files.append((size, "/".join(parts)))
    total = sum(size for size, _ in files)
    lines = [
        f"### Pages site: {total / 1e6:.0f} MB in {len(files)} files, limit {LIMIT_MB} MB "
        f"({LIMIT_MB - total / 1e6:.0f} MB left)",
        "",
    ]
    for title, sizes, top in (("folder", folders, 25), ("type", types, 8)):
        lines += [f"| {title} | MB |", "|---|---:|"]
        lines += [f"| {name} | {size / 1e6:.1f} |" for name, size in sizes.most_common(top)]
        lines.append("")
    lines += ["Biggest files:", "```"]
    lines += [f"{size / 1e6:6.1f} MB  {name}" for size, name in sorted(files, reverse=True)[:15]]
    lines.append("```")
    return "\n".join(lines)


if __name__ == "__main__":
    print(report(Path(sys.argv[1])))
