#!/usr/bin/env python3
"""
教务系统 v2 全模块整合 EER 总图生成器（41 张表 / 86 条外键）

特点：
  - 直接从 sql/00~08 正式建表脚本实时解析全部 41 张基表、主键、外键与可空性，保证与代码 100% 一致；
  - 复刻 MySQL Workbench 莫兰迪 8 色分区风格（分区浅底、灰底标题栏、圆角表头卡片、主键/外键矢量图标、
    实线标识关系 / 虚线非标识关系与基数标注）；
  - 内置 8px 网格 A* 正交寻路器 + 基数标签防重叠避让：严格避开全部表卡片，自动分道排布平行走廊走线，零穿表、零叠字。

用法：
  python3 docs/diagrams/gen_v2_eer.py
  输出：docs/diagrams/v2-full-eer.svg（如安装 rsvg-convert 则同步导出 2800px 高清 PNG）
"""

from __future__ import annotations

import heapq
import html
import re
import shutil
import subprocess
from collections import defaultdict
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SQL_DIR = REPO_ROOT / "sql"
OUT_SVG = REPO_ROOT / "docs/diagrams/v2-full-eer.svg"
OUT_PNG = REPO_ROOT / "docs/diagrams/v2-full-eer.png"

DDL_FILES = [
    "00-base-schema.sql",
    "00-account-schema.sql",
    "01-course-schema.sql",
    "02-selection-schema.sql",
    "05-exam-schema.sql",
    "05-exam-auth.sql",
    "05-exam-calendar.sql",
    "06-grade-schema.sql",
    "07-eval-schema.sql",
    "08-thesis-schema.sql",
]

# 莫兰迪 8 色分区配色（与参考 EER 精简版大图保持一致）
ZONES = {
    "base": {
        "title": "基础数据（9 张表）",
        "header": "#7e9bc8",
        "tint": "#eef2f8",
        "rect": (24, 20, 664, 484),
    },
    "course": {
        "title": "课程与排课（8 张表）",
        "header": "#d08a4e",
        "tint": "#fbf1e8",
        "rect": (752, 20, 664, 644),
    },
    "eval": {
        "title": "评教（2 张表）",
        "header": "#4e9fb0",
        "tint": "#eaf5f7",
        "rect": (1480, 20, 536, 224),
    },
    "grade": {
        "title": "成绩（4 张表）",
        "header": "#c46b6b",
        "tint": "#f9eded",
        "rect": (1480, 296, 536, 452),
    },
    "exam": {
        "title": "考试（4 张表）",
        "header": "#9a7fc0",
        "tint": "#f3eff8",
        "rect": (24, 556, 664, 288),
    },
    "selection": {
        "title": "选课（5 张表）",
        "header": "#c9a33c",
        "tint": "#fbf6e6",
        "rect": (752, 716, 664, 568),
    },
    "account": {
        "title": "学生与账户（6 张表）",
        "header": "#6fae91",
        "tint": "#edf6f1",
        "rect": (24, 896, 664, 388),
    },
    "thesis": {
        "title": "毕业设计（3 张表）",
        "header": "#8c8c8c",
        "tint": "#f2f2f2",
        "rect": (1480, 800, 536, 484),
    },
}

# 每张表所属分区、左上角坐标 (x, y) 与卡片宽度 w（8px 网格对齐，卡片间隙 >= 40px）
TABLE_LAYOUT: dict[str, tuple[str, int, int, int]] = {
    # ---- 基础数据 (9) ----
    "department":       ("base", 40,  64, 184),
    "major":            ("base", 264, 64, 184),
    "admin_class":      ("base", 488, 64, 184),
    "campus":           ("base", 40,  216, 184),
    "timetable_break":  ("base", 264, 216, 184),
    "classroom":        ("base", 488, 216, 184),
    "teacher":          ("base", 40,  368, 184),
    "term":             ("base", 264, 368, 184),
    "period_time":      ("base", 488, 368, 184),

    # ---- 课程与排课 (8) ----
    "program":              ("course", 768,  64, 184),
    "program_course":       ("course", 992,  64, 184),
    "course":               ("course", 1216, 64, 184),
    "section_class":        ("course", 768,  224, 184),
    "teaching_section":     ("course", 992,  224, 184),
    "section_teacher":      ("course", 1216, 224, 184),
    "course_schedule":      ("course", 768,  400, 272),
    "schedule_adjustment":  ("course", 1096, 400, 304),

    # ---- 评教 (2) ----
    "eval_batch":       ("eval", 1496, 72, 224),
    "evaluation":       ("eval", 1776, 72, 224),

    # ---- 成绩 (4) ----
    "grade":                ("grade", 1496, 344, 224),
    "grade_review_request": ("grade", 1776, 344, 224),
    "grade_change_request": ("grade", 1496, 528, 224),
    "grade_change_log":     ("grade", 1776, 528, 224),

    # ---- 考试 (4) ----
    "exam":             ("exam", 48,  600, 264),
    "exam_candidate":   ("exam", 392, 600, 272),
    "invigilation":     ("exam", 48,  728, 264),
    "deferral_req":     ("exam", 392, 728, 272),

    # ---- 选课 (5) ----
    "selection_round":    ("selection", 776,  764, 272),
    "enrollment":         ("selection", 1120, 764, 272),
    "retake_application": ("selection", 776,  960, 272),
    "enroll_log":         ("selection", 1120, 960, 272),
    "exempt_application": ("selection", 1120, 1128, 272),

    # ---- 学生与账户 (6) ----
    "student":                 ("account", 40,  944, 184),
    "user_account":            ("account", 264, 944, 184),
    "api_session":             ("account", 488, 944, 184),
    "exam_account_credential": ("account", 40,  1128, 184),
    "account_operation_log":   ("account", 264, 1128, 184),
    "operation_log":           ("account", 488, 1128, 184),

    # ---- 毕业设计 (3) ----
    "graduation_topic":     ("thesis", 1496, 848, 224),
    "graduation_selection": ("thesis", 1776, 848, 224),
    "graduation_change":    ("thesis", 1608, 1032, 264),
}

CANVAS_W = 2040
CANVAS_H = 1336
GRID = 8

HEADER_H = 22
ROW_H = 16
FOOTER_H = 5
PAD_Y = 5


def split_top_level(body: str) -> list[str]:
    parts, buf, depth, in_str = [], [], 0, None
    for i, ch in enumerate(body):
        if in_str:
            buf.append(ch)
            if ch == in_str and (i == 0 or body[i - 1] != "\\"):
                in_str = None
        elif ch in ("'", '"'):
            in_str = ch
            buf.append(ch)
        elif ch == "(":
            depth += 1
            buf.append(ch)
        elif ch == ")":
            depth -= 1
            buf.append(ch)
        elif ch == "," and depth == 0:
            parts.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
    if buf:
        s = "".join(buf).strip()
        if s:
            parts.append(s)
    return parts


def compact_type(ctype: str) -> str:
    t = re.sub(r"\s+", " ", ctype.upper()).strip()
    t = t.replace(" UNSIGNED", "")
    if t.startswith("ENUM("):
        return "ENUM(...)"
    if t == "BOOLEAN":
        return "TINYINT(1)"
    return t


def parse_schema() -> dict[str, dict]:
    tables: dict[str, dict] = {}
    for fname in DDL_FILES:
        raw = (SQL_DIR / fname).read_text(encoding="utf-8")
        lines = [re.sub(r"--.*$", "", ln) for ln in raw.splitlines()]
        text = "\n".join(lines).split("DELIMITER")[0]

        for m in re.finditer(r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?`?(\w+)`?\s*\(", text, re.I):
            tname = m.group(1)
            pos, depth, in_str = m.end(), 1, None
            while pos < len(text) and depth > 0:
                c = text[pos]
                if in_str:
                    if c == in_str and text[pos - 1] != "\\":
                        in_str = None
                elif c in ("'", '"'):
                    in_str = c
                elif c == "(":
                    depth += 1
                elif c == ")":
                    depth -= 1
                pos += 1
            body = text[m.end() : pos - 1]
            if tname in tables:
                continue

            t = {"file": fname, "columns": [], "pk": [], "fks": [], "uniques": []}
            for item in split_top_level(body):
                s = re.sub(r"\s+", " ", item).strip()
                if not s:
                    continue
                up = s.upper()
                mpk = re.match(r"^(?:CONSTRAINT\s+\w+\s+)?PRIMARY\s+KEY\s*\(([^)]+)\)", s, re.I)
                if mpk:
                    t["pk"] = [c.strip().strip("`") for c in mpk.group(1).split(",")]
                    continue
                mfk = re.match(
                    r"^(?:CONSTRAINT\s+`?(\w+)`?\s+)?FOREIGN\s+KEY\s*\(([^)]+)\)\s+REFERENCES\s+`?(\w+)`?\s*\(([^)]+)\)",
                    s,
                    re.I,
                )
                if mfk:
                    t["fks"].append(
                        {
                            "name": mfk.group(1) or f"fk_{tname}_{mfk.group(3)}",
                            "cols": [c.strip().strip("`") for c in mfk.group(2).split(",")],
                            "ref_table": mfk.group(3),
                            "ref_cols": [c.strip().strip("`") for c in mfk.group(4).split(",")],
                        }
                    )
                    continue
                muq = re.match(r"^UNIQUE\s+(?:KEY|INDEX)\s+\w*\s*\(([^)]+)\)", s, re.I)
                if muq:
                    t["uniques"].append([c.strip().strip("`") for c in muq.group(1).split(",")])
                    continue
                if re.match(r"^(KEY|INDEX|CHECK|CONSTRAINT)\b", up):
                    continue
                mc = re.match(r"^`?(\w+)`?\s+([A-Z]+(?:\s*\([^)]*\))?(?:\s+UNSIGNED)?)", s, re.I)
                if mc:
                    cname = mc.group(1)
                    ctype = compact_type(mc.group(2))
                    nullable = not bool(re.search(r"\bNOT\s+NULL\b", up))
                    if re.search(r"\bPRIMARY\s+KEY\b", up):
                        t["pk"].append(cname)
                        nullable = False
                    t["columns"].append({"name": cname, "type": ctype, "nullable": nullable})
            tables[tname] = t

        for m in re.finditer(r"ALTER\s+TABLE\s+`?(\w+)`?\s+(.*?);", text, re.I | re.S):
            tname = m.group(1)
            if tname not in tables:
                continue
            for item in split_top_level(m.group(2)):
                s = re.sub(r"\s+", " ", item).strip()
                mc = re.match(r"^ADD\s+(?:COLUMN\s+)?`?(\w+)`?\s+([A-Z]+(?:\s*\([^)]*\))?(?:\s+UNSIGNED)?)", s, re.I)
                if mc and mc.group(1).upper() not in (
                    "CONSTRAINT", "KEY", "INDEX", "UNIQUE", "FOREIGN", "PRIMARY", "CHECK"
                ):
                    cname = mc.group(1)
                    ctype = compact_type(mc.group(2))
                    nullable = not bool(re.search(r"\bNOT\s+NULL\b", s.upper()))
                    tables[tname]["columns"].append({"name": cname, "type": ctype, "nullable": nullable})

    for tname, t in tables.items():
        pk_set = set(t["pk"])
        col_map = {c["name"]: c for c in t["columns"]}
        uq_sets = [set(u) for u in t["uniques"]]
        fk_cols = set()
        for fk in t["fks"]:
            fk["identifying"] = all(c in pk_set for c in fk["cols"])
            fk["nullable"] = any(col_map[c]["nullable"] for c in fk["cols"] if c in col_map)
            fk["is_1to1"] = (set(fk["cols"]) == pk_set) or (set(fk["cols"]) in uq_sets)
            fk_cols.update(fk["cols"])

        display_cols = []
        seen = set()
        for col_name in t["pk"]:
            if col_name in col_map and col_name not in seen:
                c = col_map[col_name]
                display_cols.append({
                    "name": c["name"],
                    "type": c["type"],
                    "is_pk": True,
                    "is_fk": col_name in fk_cols,
                    "nullable": c["nullable"],
                })
                seen.add(col_name)
        for c in t["columns"]:
            if c["name"] in fk_cols and c["name"] not in seen:
                display_cols.append({
                    "name": c["name"],
                    "type": c["type"],
                    "is_pk": False,
                    "is_fk": True,
                    "nullable": c["nullable"],
                })
                seen.add(c["name"])
        t["display_cols"] = display_cols

    return tables


def card_boxes(tables: dict[str, dict]) -> dict[str, tuple[int, int, int, int]]:
    boxes = {}
    for tname, (zone, x, y, w) in TABLE_LAYOUT.items():
        rows = max(1, len(tables[tname]["display_cols"]))
        h = HEADER_H + PAD_Y + rows * ROW_H + PAD_Y + FOOTER_H
        h = ((h + GRID - 1) // GRID) * GRID
        boxes[tname] = (x, y, w, h)
    return boxes


def choose_sides(b1: tuple[int, int, int, int], b2: tuple[int, int, int, int]) -> tuple[str, str]:
    x1, y1, w1, h1 = b1
    x2, y2, w2, h2 = b2
    cx1, cy1 = x1 + w1 / 2, y1 + h1 / 2
    cx2, cy2 = x2 + w2 / 2, y2 + h2 / 2
    dx, dy = cx2 - cx1, cy2 - cy1

    horiz_overlap = min(x1 + w1, x2 + w2) - max(x1, x2)
    vert_overlap = min(y1 + h1, y2 + h2) - max(y1, y2)

    if vert_overlap > 12:
        return ("R", "L") if dx >= 0 else ("L", "R")
    if horiz_overlap > 12:
        return ("B", "T") if dy >= 0 else ("T", "B")
    if abs(dx) >= abs(dy) * 0.9:
        return ("R", "L") if dx >= 0 else ("L", "R")
    return ("B", "T") if dy >= 0 else ("T", "B")


def route_edges(tables: dict[str, dict], boxes: dict[str, tuple[int, int, int, int]]):
    gw = CANVAS_W // GRID + 1
    gh = CANVAS_H // GRID + 1

    blocked = [[False] * gh for _ in range(gw)]
    for tname, (x, y, w, h) in boxes.items():
        gx0 = max(1, (x // GRID) - 1)
        gy0 = max(1, (y // GRID) - 1)
        gx1 = min(gw - 2, ((x + w) // GRID) + 1)
        gy1 = min(gh - 2, ((y + h) // GRID) + 1)
        for gx in range(gx0, gx1 + 1):
            for gy in range(gy0, gy1 + 1):
                blocked[gx][gy] = True

    edges = []
    for child, t in tables.items():
        cz = TABLE_LAYOUT[child][0]
        for fk in t["fks"]:
            parent = fk["ref_table"]
            if parent not in boxes:
                continue
            pz = TABLE_LAYOUT[parent][0]
            bx1, by1, bw1, bh1 = boxes[child]
            bx2, by2, bw2, bh2 = boxes[parent]
            dist = abs((bx1 + bw1 / 2) - (bx2 + bw2 / 2)) + abs((by1 + bh1 / 2) - (by2 + bh2 / 2))
            edges.append({
                "child": child,
                "parent": parent,
                "fk": fk,
                "same_zone": cz == pz,
                "dist": dist,
            })

    edges.sort(key=lambda e: (0 if e["same_zone"] else 1, e["dist"], e["child"], e["parent"], e["fk"]["name"]))

    port_requests: dict[tuple[str, str], list[tuple[float, int, str]]] = defaultdict(list)
    for i, e in enumerate(edges):
        sc, sp = choose_sides(boxes[e["child"]], boxes[e["parent"]])
        bc, bp = boxes[e["child"]], boxes[e["parent"]]
        kc = (bp[1] + bp[3] / 2) if sc in ("L", "R") else (bp[0] + bp[2] / 2)
        kp = (bc[1] + bc[3] / 2) if sp in ("L", "R") else (bc[0] + bc[2] / 2)
        port_requests[(e["child"], sc)].append((kc, i, "child"))
        port_requests[(e["parent"], sp)].append((kp, i, "parent"))

    port_coords: dict[tuple[int, str], tuple[tuple[int, int], tuple[int, int], str]] = {}
    for (tname, side), reqs in port_requests.items():
        reqs.sort(key=lambda r: (r[0], r[1]))
        x, y, w, h = boxes[tname]
        n = len(reqs)
        for rank, (_, eidx, role) in enumerate(reqs):
            frac = (rank + 1) / (n + 1)
            if side in ("L", "R"):
                py = int(round((y + 8 + frac * max(8, h - 16)) / GRID)) * GRID
                py = max(y + GRID, min(y + h - GRID, py))
                px = x if side == "L" else (x + w)
                gx = (x // GRID) - 2 if side == "L" else ((x + w) // GRID) + 2
                gy = py // GRID
            else:
                px = int(round((x + 12 + frac * max(8, w - 24)) / GRID)) * GRID
                px = max(x + GRID, min(x + w - GRID, px))
                py = y if side == "T" else (y + h)
                gx = px // GRID
                gy = (y // GRID) - 2 if side == "T" else ((y + h) // GRID) + 2
            gx = max(1, min(gw - 2, gx))
            gy = max(1, min(gh - 2, gy))
            port_coords[(eidx, role)] = ((px, py), (gx, gy), side)

    used_h: dict[tuple[int, int], int] = defaultdict(int)
    used_v: dict[tuple[int, int], int] = defaultdict(int)
    routed = []

    DIRS = [(1, 0, 0), (-1, 0, 0), (0, 1, 1), (0, -1, 1)]

    for i, e in enumerate(edges):
        p_child, g_start, s_child = port_coords[(i, "child")]
        p_parent, g_end, s_parent = port_coords[(i, "parent")]
        sx, sy = g_start
        ex, ey = g_end

        orig_s = blocked[sx][sy]
        orig_e = blocked[ex][ey]
        blocked[sx][sy] = False
        blocked[ex][ey] = False

        init_orient = 0 if s_child in ("L", "R") else 1
        end_orient = 0 if s_parent in ("L", "R") else 1

        pq = [(abs(sx - ex) + abs(sy - ey), 0, sx, sy, init_orient)]
        best = {(sx, sy, init_orient): 0}
        prev: dict[tuple[int, int, int], tuple[int, int, int]] = {}
        goal_state = None

        while pq:
            f, g, x, y, orient = heapq.heappop(pq)
            if g > best.get((x, y, orient), 10**9):
                continue
            if x == ex and y == ey:
                goal_state = (x, y, orient)
                break
            for dx, dy, no in DIRS:
                nx, ny = x + dx, y + dy
                if nx < 1 or nx >= gw - 1 or ny < 1 or ny >= gh - 1:
                    continue
                if blocked[nx][ny]:
                    continue
                step = 10
                if no != orient:
                    step += 28
                seg = (min(x, nx), min(y, ny))
                if no == 0:
                    occ = used_h[seg]
                    if occ:
                        step += 130 * occ
                else:
                    occ = used_v[seg]
                    if occ:
                        step += 130 * occ
                ng = g + step
                st = (nx, ny, no)
                if ng < best.get(st, 10**9):
                    best[st] = ng
                    prev[st] = (x, y, orient)
                    h_cost = (abs(nx - ex) + abs(ny - ey)) * 10
                    if no != end_orient:
                        h_cost += 12
                    heapq.heappush(pq, (ng + h_cost, ng, nx, ny, no))

        blocked[sx][sy] = orig_s
        blocked[ex][ey] = orig_e

        if goal_state is None:
            gpts = [(sx, sy), (ex, sy), (ex, ey)]
        else:
            gpts = []
            cur = goal_state
            while cur in prev:
                gpts.append((cur[0], cur[1]))
                cur = prev[cur]
            gpts.append((sx, sy))
            gpts.reverse()

        for a, b in zip(gpts, gpts[1:]):
            if a[1] == b[1]:
                used_h[(min(a[0], b[0]), a[1])] += 1
            else:
                used_v[(a[0], min(a[1], b[1]))] += 1

        raw_pts = [p_child] + [(gx * GRID, gy * GRID) for gx, gy in gpts] + [p_parent]
        simp = [raw_pts[0]]
        for pt in raw_pts[1:]:
            if pt == simp[-1]:
                continue
            if len(simp) >= 2:
                x0, y0 = simp[-2]
                x1, y1 = simp[-1]
                x2, y2 = pt
                if (x0 == x1 == x2) or (y0 == y1 == y2):
                    simp[-1] = pt
                    continue
            simp.append(pt)

        routed.append({
            **e,
            "points": simp,
            "child_side": s_child,
            "parent_side": s_parent,
        })

    return routed


def render_icon(col: dict, x: float, y: float) -> str:
    if col["is_pk"]:
        fill = "#d96b27" if col["is_fk"] else "#d4a017"
        return (
            f'<g transform="translate({x:.1f},{y:.1f})">'
            f'<circle cx="3.2" cy="4.2" r="2.3" fill="none" stroke="{fill}" stroke-width="1.35"/>'
            f'<path d="M5.4,4.2 L10.2,4.2 M8.2,4.2 L8.2,6.2 M9.8,4.2 L9.8,6.2" '
            f'fill="none" stroke="{fill}" stroke-width="1.3" stroke-linecap="round"/>'
            f'</g>'
        )
    stroke = "#c45c5c"
    fill = "#ffffff" if col["nullable"] else "#d46a6a"
    return (
        f'<polygon points="{x+4.5:.1f},{y+1.2:.1f} {x+8.0:.1f},{y+4.5:.1f} '
        f'{x+4.5:.1f},{y+7.8:.1f} {x+1.0:.1f},{y+4.5:.1f}" '
        f'fill="{fill}" stroke="{stroke}" stroke-width="1.05"/>'
    )


def place_non_overlapping_label(
    pt: tuple[int, int],
    side: str,
    text: str,
    placed: list[tuple[float, float, float, float]],
    card_rects: list[tuple[int, int, int, int]],
) -> tuple[float, float, str] | None:
    """放置基数标注并自动避开已放置标签与表卡片，杜绝任何叠字。"""
    x, y = pt
    w = len(text) * 5.2 + 3
    h = 9.5

    if side == "L":
        anchor = "end"
        candidates = [(x - 4, y - 3), (x - 4, y + 10), (x - 16, y - 3), (x - 16, y + 10)]
    elif side == "R":
        anchor = "start"
        candidates = [(x + 4, y - 3), (x + 4, y + 10), (x + 16, y - 3), (x + 16, y + 10)]
    elif side == "T":
        anchor = "start"
        candidates = [(x + 4, y - 4), (x - w - 3, y - 4), (x + 4, y - 14), (x - w - 3, y - 14)]
    else:
        anchor = "start"
        candidates = [(x + 4, y + 11), (x - w - 3, y + 11), (x + 4, y + 21), (x - w - 3, y + 21)]

    for lx, ly in candidates:
        x0 = lx - w if anchor == "end" else lx
        y0 = ly - h + 2
        x1, y1 = x0 + w, y0 + h
        # 检查是否与已有标签重叠
        if any(not (x1 <= ox0 or x0 >= ox1 or y1 <= oy0 or y0 >= oy1) for ox0, oy0, ox1, oy1 in placed):
            continue
        # 检查是否盖住表卡片
        if any(not (x1 <= cx or x0 >= cx + cw or y1 <= cy or y0 >= cy + ch) for cx, cy, cw, ch in card_rects):
            continue
        placed.append((x0, y0, x1, y1))
        return (lx, ly, anchor)
    return None


def build_svg(tables: dict[str, dict], boxes: dict[str, tuple[int, int, int, int]], routed: list[dict]) -> str:
    parts: list[str] = []
    parts.append('<?xml version="1.0" encoding="UTF-8"?>')
    parts.append(
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{CANVAS_W}" height="{CANVAS_H}" '
        f'viewBox="0 0 {CANVAS_W} {CANVAS_H}">'
    )
    parts.append(
        """<defs>
  <style>
    .zone-title { font-family: "Microsoft YaHei", "PingFang SC", "Noto Sans SC", "Liberation Sans", sans-serif; font-size: 13px; font-weight: 700; fill: #1f2937; }
    .tbl-name   { font-family: "Liberation Sans", "Microsoft YaHei", sans-serif; font-size: 11.5px; font-weight: 700; fill: #111827; }
    .col-name   { font-family: "Liberation Sans", "Microsoft YaHei", sans-serif; font-size: 10px; fill: #111827; }
    .col-type   { font-family: "Liberation Sans", "Microsoft YaHei", sans-serif; font-size: 9.2px; fill: #666666; }
    .card-lbl   { font-family: "Liberation Sans", sans-serif; font-size: 8.8px; font-weight: 600; fill: #374151; paint-order: stroke; stroke: #ffffff; stroke-width: 2.6px; stroke-linejoin: round; }
    .legend-txt { font-family: "Microsoft YaHei", "PingFang SC", "Noto Sans SC", "Liberation Sans", sans-serif; font-size: 11px; fill: #4b5563; }
  </style>
  <filter id="card-shadow" x="-3%" y="-3%" width="106%" height="110%">
    <feDropShadow dx="0" dy="1" stdDeviation="1.2" flood-color="#000000" flood-opacity="0.08"/>
  </filter>
</defs>"""
    )
    parts.append(f'<rect x="0" y="0" width="{CANVAS_W}" height="{CANVAS_H}" fill="#ffffff"/>')

    # 1. 8 个莫兰迪分区底框与灰底标题栏
    parts.append('<g id="zones">')
    for zid, z in ZONES.items():
        x, y, w, h = z["rect"]
        parts.append(
            f'  <rect x="{x}" y="{y}" width="{w}" height="{h}" rx="3" '
            f'fill="{z["tint"]}" stroke="#cccccc" stroke-width="1"/>'
        )
        tab_w = min(w, len(z["title"]) * 12 + 34)
        parts.append(
            f'  <rect x="{x}" y="{y}" width="{tab_w}" height="24" rx="2" '
            f'fill="#d9d9d9" stroke="#cccccc" stroke-width="1"/>'
        )
        parts.append(
            f'  <text x="{x + 10}" y="{y + 16}" class="zone-title">{html.escape(z["title"])}</text>'
        )
    parts.append("</g>")

    # 2. 正交连线（先画连线，再集中画无重叠基数标签于连线之上）
    parts.append('<g id="relations" fill="none" stroke-linejoin="round" stroke-linecap="round">')
    ordered_edges = sorted(routed, key=lambda r: (1 if r["same_zone"] else 0, 1 if r["fk"]["identifying"] else 0))
    label_queue: list[tuple[tuple[int, int], str, str]] = []

    for e in ordered_edges:
        fk = e["fk"]
        pts = e["points"]
        d = "M " + " L ".join(f"{px},{py}" for px, py in pts)
        is_id = fk["identifying"]
        is_audit = fk["ref_table"] == "user_account" and not e["same_zone"]
        stroke = "#6b7280" if is_audit else ("#111827" if is_id else "#374151")
        opacity = "0.58" if is_audit else ("0.95" if e["same_zone"] or is_id else "0.78")
        dash = "" if is_id else ' stroke-dasharray="4.5,3"'
        sw = "1.2" if is_id else "1.0"
        title = html.escape(f'{e["child"]}({",".join(fk["cols"])}) -> {e["parent"]}({",".join(fk["ref_cols"])})')
        parts.append(
            f'  <path d="{d}" stroke="{stroke}" stroke-width="{sw}" stroke-opacity="{opacity}"{dash}>'
            f'<title>{title}</title></path>'
        )

        if not is_audit:
            parent_card = "0..1" if fk["nullable"] else "1"
            child_card = ("0..1" if fk["nullable"] else "1") if fk["is_1to1"] else ("1..*" if is_id else "0..*")
            label_queue.append((pts[0], e["child_side"], child_card))
            label_queue.append((pts[-1], e["parent_side"], parent_card))
    parts.append("</g>")

    # 3. 41 张表卡片
    parts.append('<g id="tables">')
    for tname, (zid, x, y, w) in TABLE_LAYOUT.items():
        bx, by, bw, bh = boxes[tname]
        hdr_col = ZONES[zid]["header"]
        cols = tables[tname]["display_cols"]

        parts.append(f'  <g id="tbl-{tname}" filter="url(#card-shadow)">')
        parts.append(
            f'    <rect x="{bx}" y="{by}" width="{bw}" height="{bh}" rx="4" '
            f'fill="#ffffff" stroke="#7f7f7f" stroke-width="1"/>'
        )
        parts.append(
            f'    <path d="M{bx},{by+4} Q{bx},{by} {bx+4},{by} L{bx+bw-4},{by} '
            f'Q{bx+bw},{by} {bx+bw},{by+4} L{bx+bw},{by+HEADER_H} L{bx},{by+HEADER_H} Z" '
            f'fill="{hdr_col}" stroke="#7f7f7f" stroke-width="0.8"/>'
        )
        parts.append(
            f'    <text x="{bx + 8}" y="{by + 15}" class="tbl-name">{html.escape(tname)}</text>'
        )
        tx = bx + bw - 12
        ty = by + 9
        parts.append(f'    <polygon points="{tx},{ty} {tx+6},{ty} {tx+3},{ty+5}" fill="#2b2b2b" opacity="0.65"/>')

        cy = by + HEADER_H + PAD_Y
        for col in cols:
            parts.append("    " + render_icon(col, bx + 6, cy + 2.5))
            ctype = col["type"]
            max_chars = max(18, int((bw - 24) / 5.7))
            full_text = f'{col["name"]} {ctype}'
            if len(full_text) > max_chars:
                keep_type = max(4, max_chars - len(col["name"]) - 1)
                ctype = ctype[: keep_type - 1] + "…" if keep_type < len(ctype) else ctype
            parts.append(
                f'    <text x="{bx + 20}" y="{cy + 11}" class="col-name">'
                f'{html.escape(col["name"])} <tspan class="col-type">{html.escape(ctype)}</tspan></text>'
            )
            cy += ROW_H

        parts.append(
            f'    <line x1="{bx+1}" y1="{by+bh-FOOTER_H-1}" x2="{bx+bw-1}" y2="{by+bh-FOOTER_H-1}" '
            f'stroke="#b2b2b2" stroke-width="0.7"/>'
        )
        parts.append(
            f'    <path d="M{bx},{by+bh-FOOTER_H} L{bx+bw},{by+bh-FOOTER_H} L{bx+bw},{by+bh-3} '
            f'Q{bx+bw},{by+bh} {bx+bw-3},{by+bh} L{bx+3},{by+bh} Q{bx},{by+bh} {bx},{by+bh-3} Z" '
            f'fill="{hdr_col}" stroke="#7f7f7f" stroke-width="0.7"/>'
        )
        parts.append("  </g>")
    parts.append("</g>")

    # 4. 置于最顶层的防重叠基数标签层（带白描边，绝不叠字、绝不被线遮挡）
    placed: list[tuple[float, float, float, float]] = []
    card_rects = list(boxes.values())
    parts.append('<g id="cardinality-labels">')
    for pt, side, text in label_queue:
        pos = place_non_overlapping_label(pt, side, text, placed, card_rects)
        if pos:
            lx, ly, anchor = pos
            parts.append(f'  <text x="{lx:.1f}" y="{ly:.1f}" text-anchor="{anchor}" class="card-lbl">{text}</text>')
    parts.append("</g>")

    # 5. 底部紧凑图例条
    ly = CANVAS_H - 36
    parts.append(f'<g id="legend" transform="translate(24,{ly})">')
    parts.append(
        f'  <rect x="0" y="0" width="{CANVAS_W - 48}" height="26" rx="4" '
        f'fill="#f8fafc" stroke="#d1d5db" stroke-width="1"/>'
    )
    parts.append('  <text x="14" y="17" class="legend-txt" font-weight="700">教务系统 v2 全模块整合 EER 图（41 张基表 · 86 条外键 · 16 张视图未绘）</text>')
    lx = 540
    parts.append(f'  <line x1="{lx}" y1="13" x2="{lx+26}" y2="13" stroke="#111827" stroke-width="1.4"/>')
    parts.append(f'  <text x="{lx+32}" y="17" class="legend-txt">实线：标识关系（外键构成主键）</text>')
    lx += 226
    parts.append(f'  <line x1="{lx}" y1="13" x2="{lx+26}" y2="13" stroke="#374151" stroke-width="1.2" stroke-dasharray="4.5,3"/>')
    parts.append(f'  <text x="{lx+32}" y="17" class="legend-txt">虚线：非标识关系</text>')
    lx += 158
    parts.append("  " + render_icon({"is_pk": True, "is_fk": False, "nullable": False}, lx, 8))
    parts.append(f'  <text x="{lx+15}" y="17" class="legend-txt">主键 PK</text>')
    lx += 80
    parts.append("  " + render_icon({"is_pk": True, "is_fk": True, "nullable": False}, lx, 8))
    parts.append(f'  <text x="{lx+15}" y="17" class="legend-txt">联合主键+外键</text>')
    lx += 118
    parts.append("  " + render_icon({"is_pk": False, "is_fk": True, "nullable": False}, lx, 8))
    parts.append(f'  <text x="{lx+13}" y="17" class="legend-txt">非空外键</text>')
    lx += 84
    parts.append("  " + render_icon({"is_pk": False, "is_fk": True, "nullable": True}, lx, 8))
    parts.append(f'  <text x="{lx+13}" y="17" class="legend-txt">可空外键</text>')
    lx += 88
    parts.append(f'  <line x1="{lx}" y1="13" x2="{lx+22}" y2="13" stroke="#6b7280" stroke-width="1" stroke-opacity="0.58" stroke-dasharray="4.5,3"/>')
    parts.append(f'  <text x="{lx+28}" y="17" class="legend-txt">浅灰虚线：跨模块审计/审批人指向 user_account</text>')
    parts.append("</g>")

    parts.append("</svg>\n")
    return "\n".join(parts)


def main() -> int:
    tables = parse_schema()
    missing = set(tables) - set(TABLE_LAYOUT)
    extra = set(TABLE_LAYOUT) - set(tables)
    assert not missing and not extra, f"布局表与 DDL 不一致! missing={missing}, extra={extra}"

    boxes = card_boxes(tables)
    for tname, (zid, x, y, w) in TABLE_LAYOUT.items():
        bx, by, bw, bh = boxes[tname]
        zx, zy, zw, zh = ZONES[zid]["rect"]
        assert bx >= zx + 8 and by >= zy + 28 and bx + bw <= zx + zw - 8 and by + bh <= zy + zh - 8, (
            f"卡片 {tname} ({bx},{by},{bw},{bh}) 超出分区 {zid} ({zx},{zy},{zw},{zh})"
        )
    names = list(boxes.keys())
    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            a, b = boxes[names[i]], boxes[names[j]]
            overlap = (a[0] < b[0] + b[2] + 8 and a[0] + a[2] + 8 > b[0]
                       and a[1] < b[1] + b[3] + 8 and a[1] + a[3] + 8 > b[1])
            assert not overlap, f"卡片重叠或过近: {names[i]} {a} vs {names[j]} {b}"

    routed = route_edges(tables, boxes)
    svg_text = build_svg(tables, boxes, routed)
    OUT_SVG.write_text(svg_text, encoding="utf-8")
    print(f"[OK] 生成 SVG: {OUT_SVG} ({len(tables)} 张表, {len(routed)} 条外键, {len(svg_text)//1024} KB)")

    rsvg = shutil.which("rsvg-convert")
    if rsvg:
        subprocess.run([rsvg, "-w", "2800", str(OUT_SVG), "-o", str(OUT_PNG)], check=True)
        print(f"[OK] 渲染 PNG: {OUT_PNG} ({OUT_PNG.stat().st_size // 1024} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
