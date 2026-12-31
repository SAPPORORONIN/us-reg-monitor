"""Compare two builds of the dashboard and show that only the presentation changed (page upgrade, 2026-12-31).

    python tools/site_text_diff.py OLD_SITE_DIR NEW_SITE_DIR [--report report.md]

For every page in both builds it compares:
  1. the visible text: every text node outside <script>/<style>, whitespace collapsed, counted as a multiset
     (so moving a block, or wrapping it in a new box, changes nothing; a word added or removed shows up);
  2. the hover text: every title="" attribute;
  3. the links: every <a href> with its text, counted as a multiset.
Every other file (data/*.json, calendar/*, .nojekyll) must be byte-identical. Pages that exist in one build only,
text or links that disappeared, and text that changed are failures (exit code 1). Text and links that only appear in
the new build are listed as "new interface text" for the repo owner to read; they are not failures by themselves.
The stylesheet and the script (assets/) are expected to change and are only listed.
"""
from __future__ import annotations

import argparse
import re
import sys
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path

WS = re.compile(r"\s+")


class _Page(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.text: Counter = Counter()
        self.titles: Counter = Counter()
        self.links: Counter = Counter()
        self._skip = 0
        self._a: list[list] = []  # open <a>: [href, text parts]

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in ("script", "style"):
            self._skip += 1
        if a.get("title"):
            self.titles[WS.sub(" ", a["title"]).strip()] += 1
        if tag == "a" and a.get("href") is not None:
            self._a.append([a["href"], []])

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self._skip:
            self._skip -= 1
        if tag == "a" and self._a:
            href, parts = self._a.pop()
            self.links[(href, WS.sub(" ", "".join(parts)).strip())] += 1

    def handle_data(self, data):
        if self._skip:
            return
        t = WS.sub(" ", data).strip()
        if t:
            self.text[t] += 1
        for open_a in self._a:
            open_a[1].append(data)


def parse(path: Path) -> _Page:
    p = _Page()
    p.feed(path.read_text(encoding="utf-8"))
    return p


def compare(old: Path, new: Path) -> dict:
    old_files = {p.relative_to(old).as_posix() for p in old.rglob("*") if p.is_file()}
    new_files = {p.relative_to(new).as_posix() for p in new.rglob("*") if p.is_file()}
    res = {"only_old": sorted(old_files - new_files), "only_new": sorted(new_files - old_files), "pages": 0,
           "lost": [], "added": Counter(), "added_links": Counter(), "added_titles": Counter(), "other_changed": [],
           "assets_changed": [], "same_bytes": 0}
    for rel in sorted(old_files & new_files):
        a, b = old / rel, new / rel
        if not rel.endswith(".html"):
            if a.read_bytes() != b.read_bytes():
                (res["assets_changed"] if rel.startswith("assets/") else res["other_changed"]).append(rel)
            continue
        res["pages"] += 1
        if a.read_bytes() == b.read_bytes():
            res["same_bytes"] += 1
        pa, pb = parse(a), parse(b)
        for kind, x, y in (("文字", pa.text, pb.text), ("悬停文字", pa.titles, pb.titles), ("链接", pa.links, pb.links)):
            lost = x - y
            if lost:
                res["lost"].append((rel, kind, lost))
        res["added"].update(pb.text - pa.text)
        res["added_titles"].update(pb.titles - pa.titles)
        res["added_links"].update(pb.links - pa.links)
    return res


def report(res: dict) -> tuple[str, bool]:
    ok = not (res["only_old"] or res["only_new"] or res["lost"] or res["other_changed"])
    out = ["# 看板升级前后内容对比", "",
           f"- 比较页面：{res['pages']} 个（其中字节完全相同 {res['same_bytes']} 个）",
           f"- 只在旧版的文件：{len(res['only_old'])}；只在新版的文件：{len(res['only_new'])}",
           f"- 丢失或改动的文字、悬停文字、链接：{sum(sum(c.values()) for _, _, c in res['lost'])} 处",
           f"- 数据和日历文件（data/、calendar/ 等）有变化的：{len(res['other_changed'])} 个",
           f"- 样式和脚本（assets/）有变化的：{', '.join(res['assets_changed']) or '无'}",
           f"- 结论：{'通过，只有呈现变化' if ok else '不通过，见下'}", ""]
    for name in ("only_old", "only_new", "other_changed"):
        if res[name]:
            out += [f"## {name}", ""] + [f"- {x}" for x in res[name]] + [""]
    if res["lost"]:
        out += ["## 丢失或改动", ""]
        for rel, kind, c in res["lost"]:
            for item, n in sorted(c.items(), key=str):
                out.append(f"- {rel}（{kind}）×{n}：{item}")
        out.append("")
    out += ["## 新增界面文字（全站合计，按出现次数）", ""]
    out += [f"- ×{n}：{t}" for t, n in sorted(res["added"].items(), key=lambda kv: (-kv[1], kv[0]))] or ["- 无"]
    out += ["", "## 新增悬停文字", ""]
    out += [f"- ×{n}：{t}" for t, n in sorted(res["added_titles"].items(), key=lambda kv: (-kv[1], kv[0]))] or ["- 无"]
    out += ["", "## 新增链接", ""]
    out += [f"- ×{n}：{h} 「{t}」" for (h, t), n in sorted(res["added_links"].items(), key=lambda kv: (-kv[1], kv[0]))] or ["- 无"]
    return "\n".join(out) + "\n", ok


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("old", type=Path)
    ap.add_argument("new", type=Path)
    ap.add_argument("--report", type=Path)
    args = ap.parse_args(argv)
    text, ok = report(compare(args.old, args.new))
    if args.report:
        args.report.write_text(text, encoding="utf-8")
    print(text)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
