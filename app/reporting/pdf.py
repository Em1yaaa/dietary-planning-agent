"""Paginated A4 exports of immutable nutrition-report snapshots."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pymupdf as pdf

WIDTH, HEIGHT = 595, 842
LEFT, RIGHT, BOTTOM = 44, 551, 785
INK = (0.13, 0.20, 0.17)
MUTED = (0.31, 0.38, 0.33)
JADE = (0.08, 0.32, 0.25)
LEAF = (0.25, 0.48, 0.34)
OCHRE = (0.62, 0.39, 0.13)
PALE = (0.94, 0.96, 0.92)
PAPER = (0.97, 0.96, 0.93)
LINE = (0.83, 0.86, 0.82)
WHITE = (1, 1, 1)
SCOPE = {"PERSONAL": "个人营养报告", "HOUSEHOLD": "家庭营养报告", "MEMBER": "家庭成员营养报告"}


def joined(values: Any) -> str:
    return "、".join(str(value) for value in values or [] if value is not None and str(value).strip())


def generated_date(value: str) -> str:
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return value[:10]
    return (
        (moment if moment.tzinfo else moment.replace(tzinfo=UTC))
        .astimezone(timezone(timedelta(hours=8)))
        .strftime("%Y.%m.%d")
    )


class ReportLayout:
    def __init__(self, document: pdf.Document, subject: str) -> None:
        self.doc = document
        self.subject = subject
        # PyMuPDF ships this embeddable CJK font on Windows and Linux.
        self.font = pdf.Font("cjk")
        self.buffer = self.font.buffer
        self.page: pdf.Page
        self.y: float
        self.new_page()

    def text(self, x, y, value, size=10, color=INK, bold=False):
        self.page.insert_text(
            (x, y),
            str(value),
            fontname="Body",
            fontsize=size,
            color=color,
            render_mode=2 if bold else 0,
            border_width=0.025,
            fill=color,
        )

    def rect(self, x, y, w, h, color):
        self.page.draw_rect((x, y, x + w, y + h), color=None, fill=color)

    def line(self, x1, y1, x2, y2, color=LINE, width=0.7):
        self.page.draw_line((x1, y1), (x2, y2), color=color, width=width)

    def wrap(self, text: str, width: float, size: float) -> list[str]:
        lines, line, used = [], [], 0.0
        tokens = re.findall(
            r"[A-Za-z0-9]+(?:[./'-][A-Za-z0-9]+)*|\n|.", str(text).replace("\r", "").replace("\t", " ")
        )
        for token in tokens:
            units = [token] if self.font.text_length(token, fontsize=size) <= width else list(token)
            for unit in units:
                advance = self.font.text_length(unit, fontsize=size)
                if unit == "\n" or (line and used + advance > width):
                    lines.append("".join(line).rstrip())
                    line, used = [], 0.0
                if unit == "\n" or (not line and unit.isspace()):
                    continue
                line.append(unit)
                used += advance
        if line or not lines:
            lines.append("".join(line).rstrip())
        return lines

    def new_page(self):
        self.page = self.doc.new_page(width=WIDTH, height=HEIGHT)
        self.page.insert_font(fontname="Body", fontbuffer=self.buffer)
        self.rect(LEFT, 28, 4, 11, LEAF)
        self.text(LEFT + 12, 38, "方太膳食智研", 10.5, JADE, True)
        self.text(LEFT + 85, 38, "家庭营养档案", 9, MUTED)
        self.line(LEFT, 51, RIGHT, 51)
        self.y = 64

    def ensure(self, height):
        if self.y + height > BOTTOM:
            self.new_page()

    def heading(self, title, reserve=38):
        self.ensure(35 + reserve)
        self.y += 11
        self.rect(LEFT, self.y, 3, 15, LEAF)
        self.text(LEFT + 10, self.y + 13, title, 15, JADE, True)
        self.y += 26

    def paragraph(self, value, size=10.5, color=MUTED, indent=0):
        if not value:
            return
        for line in self.wrap(value, RIGHT - LEFT - indent, size):
            self.ensure(16)
            self.text(LEFT + indent, self.y + 11, line, size, color)
            self.y += 16
        self.y += 4

    def table(self, labels, widths, rows):
        def header():
            self.rect(LEFT, self.y, RIGHT - LEFT, 22, PALE)
            x = LEFT
            for label, width in zip(labels, widths):
                self.text(x + 7, self.y + 15, label, 9.2, JADE, True)
                x += width
            self.y += 22

        self.ensure(49)
        header()
        for row in rows:
            columns = [self.wrap(str(cell), width - 14, 10) for cell, width in zip(row, widths)]
            line_count = max(map(len, columns))
            offset = 0
            # Normal rows stay together; an unusually long user-entered value may span pages.
            if 8 + line_count * 15 <= BOTTOM - 64 - 22 and self.y + 8 + line_count * 15 > BOTTOM:
                self.new_page()
                header()
            while offset < line_count:
                available = int((BOTTOM - self.y - 9) // 15)
                if available < 1:
                    self.new_page()
                    header()
                    continue
                take = min(available, line_count - offset)
                x = LEFT
                for lines, width in zip(columns, widths):
                    for i, line in enumerate(lines[offset : offset + take]):
                        self.text(x + 7, self.y + 15 + i * 15, line, 10)
                    x += width
                self.y += 8 + take * 15
                self.line(LEFT, self.y, RIGHT, self.y)
                offset += take
        self.y += 5

    def banner(self, title, date, version):
        top = self.y
        names = self.wrap(self.subject, 339, 13)
        height = 104 + (len(names) - 1) * 17
        self.rect(LEFT, top, RIGHT - LEFT, height, JADE)
        self.text(LEFT + 21, top + 24, "营养与健康", 10, (0.84, 0.88, 0.73))
        self.text(LEFT + 20, top + 59, title, 27, WHITE, True)
        for i, name in enumerate(names):
            self.text(LEFT + 21, top + 84 + i * 17, name, 13, WHITE)
        cx, cy = RIGHT - 63, top + height / 2
        for radius, color in [(34, (0.34, 0.54, 0.41)), (29, (0.46, 0.62, 0.47)), (22, (0.34, 0.54, 0.41))]:
            self.page.draw_circle((cx, cy), radius, color=color, width=0.8)
        self.line(cx + 29, cy - 31, cx - 2, cy + 35, (0.87, 0.72, 0.40), 1.7)
        self.line(cx + 34, cy - 30, cx + 2, cy + 37, (0.87, 0.72, 0.40), 1.4)
        self.y = top + height + 18
        self.text(LEFT, self.y, "生成日期  " + date, 9.3, MUTED)
        self.text(RIGHT - 75, self.y, "报告版本  V" + str(version), 9.3, MUTED)
        self.y += 13

    def counts(self, items):
        self.rect(LEFT, self.y, RIGHT - LEFT, 52, PAPER)
        width = (RIGHT - LEFT) / len(items)
        for i, (label, value) in enumerate(items):
            x = LEFT + i * width
            if i:
                self.line(x, self.y + 9, x, self.y + 44)
            self.text(x + 12, self.y + 16, label, 9.2, MUTED)
            self.page.insert_text((x + 12, self.y + 40), str(value), fontsize=21, fontname="hebo", color=JADE)
        self.y += 61

    def scores(self, history, household):
        valid = [d for d in history if isinstance(d.get("score"), (int, float)) and d.get("date")]
        if not valid:
            return
        self.heading("健康看板评分", 96)
        self.ensure(96)
        last = valid[-1]
        self.rect(LEFT, self.y, RIGHT - LEFT, 85, PALE)
        self.text(LEFT + 12, self.y + 22, "家庭平均分" if household else "个人得分", 9, MUTED)
        self.page.insert_text(
            (LEFT + 12, self.y + 49), str(last["score"]), fontname="hebo", fontsize=23, color=JADE
        )
        self.text(LEFT + 12, self.y + 69, str(last["date"]), 8.5, MUTED)
        x0, x1 = LEFT + 115, RIGHT - 15
        lo = max(0, (min(d["score"] for d in valid) // 5) * 5 - 5)
        hi = min(100, (max(d["score"] for d in valid) // 5) * 5 + 5)
        y0, y1 = self.y + 12, self.y + 61
        for y, n in [(y0, hi), (y1, lo)]:
            self.text(x0 - 25, y + 3, str(int(n)), 8, MUTED)
            self.line(x0, y, x1, y)
        points = [
            (
                x0 + (x1 - x0) * i / max(len(valid) - 1, 1),
                y1 - (y1 - y0) * (d["score"] - lo) / max(1, hi - lo),
            )
            for i, d in enumerate(valid)
        ]
        if len(points) > 1:
            self.page.draw_polyline(points, color=LEAF, width=1.7)
        self.page.draw_circle(points[-1], 2.3, color=JADE, fill=JADE)
        self.text(x0, self.y + 76, str(valid[0]["date"]), 8, MUTED)
        self.text(x1 - 46, self.y + 76, str(last["date"]), 8, MUTED)
        self.y += 92
        dimensions = [
            ("营养", "nutrition"),
            ("运动", "exercise"),
            ("作息", "sleep"),
            ("身体", "body"),
            ("家庭协同", "coordination"),
        ]
        scores = [f"{label} {last[key]}" for label, key in dimensions if last.get(key) is not None]
        if scores:
            self.paragraph("分项得分　" + "　·　".join(scores), 9.5)

    def coverage(self, rows):
        self.ensure(19 * len(rows) + 12)
        for i, row in enumerate(rows):
            total = row.get("total") or 0
            covered = row.get("covered") or 0
            fill = min(1, max(0, covered / total)) if total else 0
            self.text(LEFT + 6, self.y + 12, row.get("name", ""), 10)
            self.rect(LEFT + 95, self.y + 5, 304, 7, PALE)
            if fill:
                self.rect(LEFT + 95, self.y + 5, 304 * fill, 7, (LEAF, OCHRE, JADE)[i % 3])
            self.text(RIGHT - 94, self.y + 12, f"{covered} / {total} 餐", 9, MUTED)
            self.y += 19
        self.y += 4

    def finish(self, title):
        total = len(self.doc)
        for number, page in enumerate(self.doc):
            self.page = page
            self.line(LEFT, 805, RIGHT, 805)
            self.text(LEFT, 822, title, 9, MUTED)
            self.text(RIGHT - 57, 822, f"第 {number + 1} / {total} 页", 8.5, MUTED)


def body_description(profile):
    parts = [
        (profile.get("sex"), ""),
        (profile.get("age"), " 岁"),
        (profile.get("height_cm"), " cm"),
        (profile.get("weight_kg"), " kg"),
    ]
    values = [
        (format(value, "g") if isinstance(value, (float, int)) else str(value)) + unit
        for value, unit in parts
        if value is not None and value != ""
    ]
    if profile.get("bmi") is not None:
        values.append("BMI " + str(profile["bmi"]))
    return " · ".join(values) or "暂未记录"


def profile_details(layout, people, household):
    if not people:
        layout.paragraph("当前家庭尚未添加成员档案。")
        return
    body_rows, metric_rows = [], []
    for person in people:
        profile = person.get("profile") or {}
        name = profile.get("display_name") or "本人"
        details = []
        for label, key in [
            ("健康目标", "goals"),
            ("过敏食材", "allergies"),
            ("忌口", "dislikes"),
            ("身体情况", "health_status"),
        ]:
            if profile.get(key):
                details.append(label + "  " + joined(profile[key]))
        identity = [name]
        if household:
            history = person.get("score_history") or []
            identity.append(str(history[-1]["score"]) if history else "未记录")
        body_rows.append([*identity, body_description(profile), "\n".join(details) or "暂未记录"])
        for label, value in (profile.get("reported_metrics") or {}).items():
            metric_rows.append((name, label, str(value), "档案记录"))
        for metric in person.get("metrics") or []:
            number = metric.get("value_numeric")
            if number is None:
                continue
            label = metric.get("metric_name") or metric.get("metric_code") or "体检指标"
            flag = {"HIGH": "偏高", "LOW": "偏低", "NORMAL": "范围内"}.get(metric.get("abnormal_flag"))
            reference = metric.get("reference_text")
            if not reference and (
                metric.get("reference_low") is not None or metric.get("reference_high") is not None
            ):
                low, high = metric.get("reference_low"), metric.get("reference_high")
                reference = (
                    f"{low} 至 {high}"
                    if low is not None and high is not None
                    else (f"至少 {low}" if low is not None else f"至多 {high}")
                )
            annotation = [metric.get("sample_date"), flag, "参考 " + str(reference) if reference else None]
            metric_rows.append(
                (
                    name,
                    label,
                    f"{number} {metric.get('unit') or ''}".strip(),
                    " · ".join(str(x) for x in annotation if x) or "已确认",
                )
            )
    if household:
        layout.table(["成员", "看板分", "身体档案", "健康目标与饮食边界"], [65, 50, 180, 212], body_rows)
    else:
        layout.table(["成员", "身体档案", "健康目标与饮食边界"], [90, 180, 237], body_rows)
    if metric_rows:
        layout.heading("身体指标记录")
        layout.table(["成员", "指标", "记录值", "日期与参考"], [77, 112, 116, 202], metric_rows)


def render_report_pdf(snapshot: dict[str, Any]) -> bytes:
    kind = snapshot["report_type"]
    title = SCOPE[kind]
    data = snapshot["snapshot_data"]
    household = kind == "HOUSEHOLD"
    people = data.get("members", []) if household else [data]
    subject = (
        snapshot.get("subject_name")
        or (data.get("household") or data.get("profile") or {}).get("name" if household else "display_name")
        or "本人"
    )
    structure = data.get("structure") or {}
    meals = data.get("meals") or (data.get("current_plan") or {}).get("meals") or []
    with pdf.open() as document:
        layout = ReportLayout(document, str(subject))
        layout.banner(
            title, generated_date(str(snapshot.get("generated_at", ""))), snapshot.get("version", 1)
        )
        counts = [("覆盖成员", len(people))] if household else []
        counts += [
            ("已分析餐次", structure.get("meal_count", 0)),
            ("菜品总道次", structure.get("dish_count", 0)),
            ("食材种类", structure.get("ingredient_count", 0)),
        ]
        layout.counts(counts)
        layout.scores(data.get("score_history") or [], household)
        layout.heading("膳食结构")
        layout.paragraph(structure.get("summary") or "当前报告范围内还没有可分析的餐次。")
        layout.coverage(structure.get("radar") or [])
        for label, key, unit in [
            ("菜品构成", "role_counts", "道次"),
            ("烹饪方式", "method_counts", "道次"),
            ("蛋白来源", "protein_sources", "道次"),
        ]:
            values = structure.get(key) or []
            if values:
                layout.paragraph(label + "　" + "、".join(f"{v['name']} {v['count']} {unit}" for v in values))
        layout.heading("家庭成员身体档案" if household else "身体与饮食档案", 72)
        profile_details(layout, people, household)
        if meals or data.get("execution_summary", {}).get("recorded"):
            layout.heading("餐次与执行")
            execution = data.get("execution_summary") or {}
            if execution.get("recorded"):
                layout.paragraph(
                    "已记录 {} 餐，完成 {} 餐，调整 {} 餐，跳过 {} 餐。".format(
                        execution["recorded"],
                        execution.get("completed", 0),
                        execution.get("adjusted", 0),
                        execution.get("skipped", 0),
                    )
                )
            if meals:
                order = {"早餐": 0, "午餐": 1, "晚餐": 2, "夜宵": 3}
                meal_rows = []
                for meal in sorted(
                    meals, key=lambda m: (str(m.get("date", "")), order.get(m.get("meal_type"), 9))
                ):
                    menu = meal.get("menu") or (meal.get("structure") or {}).get("recipes") or []
                    names = joined([dish if isinstance(dish, str) else dish.get("name") for dish in menu])
                    meal_rows.append(
                        (
                            meal.get("date") or "日期未记录",
                            meal.get("meal_type") or "共餐",
                            names or "未记录菜名",
                        )
                    )
                layout.table(["安排日期", "餐次", "菜品"], [101, 72, 334], meal_rows)
        issues = [
            (i["title"], i.get("evidence", ""), i.get("suggestion", "")) for i in structure.get("issues", [])
        ]
        for person in people:
            owner = person.get("profile", {}).get("display_name", "")
            for focus in person.get("focus", []):
                label = owner + " · " + focus["title"] if household else focus["title"]
                issues.append((label, focus.get("basis", ""), focus.get("suggestion", "")))
        if issues:
            layout.heading("膳食关注事项")
            layout.table(["关注项", "记录与依据", "饮食建议"], [143, 175, 189], issues)
        if data.get("data_note"):
            layout.heading("数据说明", 30)
            layout.paragraph(data["data_note"], 9)
        layout.finish(title)
        document.set_metadata({"title": title + " · " + str(subject), "author": "方太膳食智研"})
        document.subset_fonts()
        return document.tobytes(garbage=4, deflate=True)
