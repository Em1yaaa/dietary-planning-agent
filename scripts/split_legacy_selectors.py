"""拆分含 :focus-visible 的选择器列表，兼容不支持该伪类的旧内核。

旧浏览器（Chrome <86 / Safari <15.4）遇到选择器列表里有一个无法识别的伪类时，
会把**整条规则**丢弃（不像 :is() 那样容错）。例如

    .nav-links a.pill, .nav-links a.pill:hover, .nav-links a.pill:focus-visible { color:#FFFDF9 }

在老内核里整条失效，导航按钮文字就退回到 `.nav-links a` 的深色。

本脚本把列表按「是否含 :focus-visible」拆成两条规则，声明体内容完全相同：
 - 基础规则：所有老内核也认识的选择器 → 样式不再丢失
 - 焦点规则：只含 :focus-visible → 现代浏览器行为不变

用法：
    python scripts/split_legacy_selectors.py frontend/public/home.html frontend/src/style.css

对 HTML 会处理内联 <style> 块，对 .css 文件直接处理全文。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

PSEUDO = ":focus-visible"
RULE = re.compile(r"([^{}@][^{}]*?)\{([^{}]*)\}", re.S)


def split_rule(match: re.Match[str]) -> str:
    selector, body = match.group(1), match.group(2)
    if PSEUDO not in selector:
        return match.group(0)
    parts = [part.strip() for part in selector.split(",") if part.strip()]
    base = [part for part in parts if PSEUDO not in part]
    focus = [part for part in parts if PSEUDO in part]
    chunks: list[str] = []
    if base:
        chunks.append(", ".join(base) + " {" + body + "}")
    if focus:
        chunks.append(", ".join(focus) + " {" + body + "}")
    return "\n".join(chunks)


def process_css(css: str) -> tuple[str, int]:
    counter = 0

    def replace(match: re.Match[str]) -> str:
        nonlocal counter
        if PSEUDO not in match.group(1):
            return match.group(0)
        counter += 1
        return split_rule(match)

    return RULE.sub(replace, css), counter


def process_html(text: str) -> tuple[str, int]:
    total = 0

    def replace_style(match: re.Match[str]) -> str:
        nonlocal total
        inner, count = process_css(match.group(2))
        total += count
        return match.group(1) + inner + match.group(3)

    result = re.sub(r"(<style[^>]*>)(.*?)(</style>)", replace_style, text, flags=re.S)
    return result, total


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 1
    for raw in argv:
        path = Path(raw)
        if not path.is_file():
            print(f"跳过（不存在）：{path}")
            continue
        original = path.read_text(encoding="utf-8", errors="replace")
        if path.suffix.lower() in {".html", ".htm"}:
            updated, count = process_html(original)
        else:
            updated, count = process_css(original)
        if count == 0:
            print(f"无需处理：{path}")
            continue
        path.write_text(updated, encoding="utf-8", newline="")
        print(f"已拆分 {count} 条规则：{path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
