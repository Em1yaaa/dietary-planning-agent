"""把 CSS 里的 inset 简写展开成 top/right/bottom/left。

老浏览器（Safari < 14.1、Chrome < 87）不认识 inset 简写，声明被整体丢弃，
绝对定位元素会退回静态位置，造成卡片/头像互相重叠。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

INSET_DECL = re.compile(r"(?<![\w-])inset\s*:\s*([^;{}]+?)(\s*!important)?\s*(?=[;}])")


def split_values(raw: str) -> list[str]:
    values, depth, current = [], 0, ""
    for char in raw:
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        if char.isspace() and depth == 0:
            if current:
                values.append(current)
                current = ""
            continue
        current += char
    if current:
        values.append(current)
    return values


def expand(match: re.Match[str]) -> str:
    values = split_values(match.group(1).strip())
    if not values or len(values) > 4:
        return match.group(0)
    if len(values) == 1:
        top = right = bottom = left = values[0]
    elif len(values) == 2:
        top, bottom = values
        right = left = values[0]
        top, bottom = values[0], values[1]
        right = left = values[0]
    elif len(values) == 3:
        top, right, bottom = values
        left = values[1]
    else:
        top, right, bottom, left = values
    important = " !important" if match.group(2) else ""
    return (f"top: {top}{important}; right: {right}{important}; "
            f"bottom: {bottom}{important}; left: {left}{important}")


def transform(text: str) -> tuple[str, int]:
    return INSET_DECL.subn(expand, text)


def main(paths: list[str]) -> None:
    for raw_path in paths:
        path = Path(raw_path)
        original = path.read_text(encoding="utf-8")
        updated, count = transform(original)
        if count:
            path.write_text(updated, encoding="utf-8", newline="")
        print(f"{path}: replaced {count}, remaining {updated.count('inset:')}")


if __name__ == "__main__":
    main(sys.argv[1:])
