#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = [
#     "jinja2>=3.1",
#     "markdown-it-py>=3.0",
#     "playwright>=1.40",
# ]
# ///
"""研报导出：Markdown → PDF"""

import argparse
import re
import sys
from pathlib import Path

from jinja2 import Environment, FileSystemLoader
from markdown_it import MarkdownIt

TEMPLATE_DIR = Path(__file__).parent.parent / "templates"
md_parser = MarkdownIt("commonmark", {"typographer": True}).enable("table")
jinja_env = Environment(loader=FileSystemLoader(str(TEMPLATE_DIR)), autoescape=False)

CN_ORDINALS = {
    "〇": "00",
    "一": "01", "二": "02", "三": "03", "四": "04",
    "五": "05", "六": "06", "七": "07", "八": "08",
    "九": "09", "十": "10", "十一": "11", "十二": "12",
    "十三": "13", "十四": "14", "十五": "15", "十六": "16",
}

DEEP_SUBTITLES = {
    "核心矛盾": "CORE TENSION",
    "公司定位与产业控制权": "POSITIONING & CONTROL",
    "技术路线战争": "TECH ROUTE WAR",
    "护城河与替代路径": "MOAT & SUBSTITUTION",
    "增长路径与第二曲线": "GROWTH & 2ND CURVE",
    "增长空间与渗透率": "TAM & PENETRATION",
    "周期位置识别": "CYCLE POSITIONING",
    "商业模式与单位经济学": "BIZ MODEL & UNIT ECON",
    "财务质量": "FINANCIAL QUALITY",
    "估值框架": "VALUATION FRAMEWORK",
    "市场定价与隐含假设": "NARRATIVE & IMPLIED",
    "资金结构分析": "FUND STRUCTURE",
    "预期差与赔率": "ALPHA & ODDS",
    "Thesis 状态机": "THESIS STATE",
    "跟踪指标体系": "TRACKING METRICS",
    "投资结论": "INVESTMENT CONCLUSION",
}


def _note_parens(s: str) -> str:
    return re.sub(r"[（(](.+?)[）)]", r'<span class="note">(\1)</span>', s)


jinja_env.filters["note"] = _note_parens


def _colorize_trends(html: str) -> str:
    html = html.replace("↑", '<span class="trend-up">↑</span>')
    html = html.replace("↓", '<span class="trend-down">↓</span>')
    html = html.replace("→", '<span class="trend-flat">→</span>')
    return html


jinja_env.filters["trends"] = _colorize_trends


def _strip_bold(s: str) -> str:
    return re.sub(r"\*\*(.+?)\*\*", r"\1", s)


def _extract_section(text: str, heading_pattern: str) -> str:
    m = re.search(
        rf"##\s*{heading_pattern}\s*\n(.+?)(?=\n##\s|\Z)",
        text, re.DOTALL,
    )
    return m.group(1).strip() if m else ""


def _parse_md_table(table_text: str) -> list[list[str]]:
    rows = []
    for line in table_text.strip().split("\n"):
        if "---" in line:
            continue
        cells = [c.strip() for c in line.split("|")[1:-1]]
        if cells and cells[0]:
            rows.append(cells)
    return rows


def _extract_list_items(section_text: str) -> list[dict]:
    items = []
    for m in re.finditer(r"[-•]\s*(.+?)：(.+?)$", section_text, re.MULTILINE):
        items.append({"label": m.group(1).strip(), "value": _strip_bold(m.group(2).strip())})
    return items


def _split_deep_sections(text: str) -> list[dict]:
    first_h2 = re.search(r'\n## ', text)
    if not first_h2:
        return [{"number": "", "title": "内容", "subtitle": "",
                 "html_content": md_parser.render(text)}]

    body = text[first_h2.start():]
    chunks = re.split(r'\n(?=## )', body)

    sections = []
    for chunk in chunks:
        chunk = chunk.strip()
        if not chunk:
            continue

        heading_m = re.match(r'## (?:([〇一二三四五六七八九十]+)、)?(.+)', chunk)
        if not heading_m:
            continue

        cn_num = heading_m.group(1) or ""
        title = heading_m.group(2).strip()
        number = CN_ORDINALS.get(cn_num, "")
        subtitle = DEEP_SUBTITLES.get(title, "")

        body_start = chunk.index('\n') + 1 if '\n' in chunk else len(chunk)
        section_body = chunk[body_start:].strip()
        html_content = md_parser.render(section_body)

        sections.append({
            "number": number,
            "title": title,
            "subtitle": subtitle,
            "html_content": html_content,
        })

    return sections


def parse_report_data(text: str) -> dict:
    data = {
        "company": "", "ticker": "", "nickname": "",
        "price": "", "change": "", "market_cap": "",
        "industry": "", "date": "",
        "conclusion": "", "thesis_killer": "",
        "metrics": [],
        "positioning": [],
        "narrative": [],
        "rating": None,
        "growth_rows": [],
        "key_assumptions": [],
        "valuation_text": [],
        "alpha_positive": None,
        "alpha_negative": None,
        "tracking": [],
        "next_event": None,
    }

    header_match = re.search(r"^>.*?(?=\n\n|\n---|\n##)", text, re.DOTALL | re.MULTILINE)
    if header_match:
        h = header_match.group()
        for key, pat in [
            ("company", r"\*\*公司\*\*:\s*(.+?)\s*\|"),
            ("ticker", r"\*\*代码\*\*:\s*(.+?)\s*[\|\n]"),
            ("nickname", r"\*\*昵称\*\*:\s*(.+?)$"),
            ("price", r"\*\*(?:价格|当前价格)\*\*:\s*\$?([\d,.]+)"),
            ("market_cap", r"\*\*市值\*\*:\s*(\$?[\d,.]+\s*[BMK]?)"),
            ("industry", r"\*\*行业\*\*:\s*(.+?)\s*(?:\||$)"),
            ("date", r"\*\*日期\*\*:\s*([\d-]+)"),
        ]:
            m = re.search(pat, h, re.MULTILINE)
            if m:
                data[key] = m.group(1).strip()

    for pat in [
        r"##\s*(?:一、)?投资结论\s*\n+(.+?)(?=\n\n|\n---|\n##)",
        r"##\s*十[五六]、投资结论\s*\n+(?:###.*?\n+)?(.+?)(?=\n\n|\n---|\n##)",
    ]:
        m = re.search(pat, text, re.DOTALL)
        if m:
            data["conclusion"] = _strip_bold(m.group(1).strip().split("\n")[0])
            break

    pos_section = _extract_section(text, r"(?:二、)?公司定位\s*[×x]\s*当前交易逻辑")
    if pos_section:
        pos_part = re.search(r"###\s*定位\s*\n(.+?)(?=\n###|\Z)", pos_section, re.DOTALL)
        if pos_part:
            data["positioning"] = _extract_list_items(pos_part.group(1))

        narr_part = re.search(r"###\s*当前(?:市场)?交易逻辑\s*\n(.+?)(?=\n###|\n---|\Z)", pos_section, re.DOTALL)
        if narr_part:
            narr_text = narr_part.group(1)
            data["narrative"] = _extract_list_items(narr_text)
            rating_m = re.search(
                r"Strong Buy:\s*(\d+).*?Buy:\s*(\d+).*?Hold:\s*(\d+).*?Sell:\s*(\d+)",
                narr_text,
            )
            if rating_m:
                data["rating"] = {
                    "buy": f"{int(rating_m.group(1)) + int(rating_m.group(2))}",
                    "hold": rating_m.group(3),
                    "sell": rating_m.group(4),
                }
                target_m = re.search(r"目标价[：:]\s*(\$?[\d,.]+)", narr_text)
                if target_m:
                    data["rating"]["target"] = target_m.group(1)

    growth_section = _extract_section(text, r"(?:三、)?核心增长路径")
    if growth_section:
        table_m = re.search(r"(\|[^\n]+\|(?:\n\|[^\n]+\|)+)", growth_section)
        if table_m:
            rows = _parse_md_table(table_m.group(1))
            for row in rows:
                if len(row) >= 4 and not row[0].startswith("时间"):
                    data["growth_rows"].append({
                        "period": row[0], "driver": row[1],
                        "visibility": row[2], "verification": row[3],
                    })
        assumptions_m = re.search(r"###\s*关键假设\s*\n(.+?)(?=\n##|\n---|\Z)", growth_section, re.DOTALL)
        if assumptions_m:
            for line in assumptions_m.group(1).strip().split("\n"):
                line = line.strip()
                if line.startswith("-") or line.startswith("•"):
                    data["key_assumptions"].append(_strip_bold(line.lstrip("-•").strip()))

    fin_section = _extract_section(text, r"(?:四、)?财务质量\s*[×x]\s*当前估值")
    if fin_section:
        table_m = re.search(r"###\s*财务快照\s*\n+(\|[^\n]+\|(?:\n\|[^\n]+\|)+)", fin_section)
        if not table_m:
            table_m = re.search(r"(\|[^\n]+\|(?:\n\|[^\n]+\|)+)", fin_section)
        if table_m:
            rows = _parse_md_table(table_m.group(1))
            for row in rows:
                if len(row) >= 3 and not row[0].startswith("指标"):
                    trend = ""
                    for t in ["↑", "↓", "→"]:
                        if t in "|".join(row):
                            trend = t
                            break
                    signal = row[3].strip() if len(row) >= 4 else ""
                    data["metrics"].append({"label": row[0], "value": row[1], "trend": trend, "signal": signal})

        val_m = re.search(r"###\s*估值定位\s*\n(.+?)(?=\n##|\n---|\Z)", fin_section, re.DOTALL)
        if val_m:
            for line in val_m.group(1).strip().split("\n"):
                line = line.strip()
                if line.startswith("-") or line.startswith("•"):
                    data["valuation_text"].append(_strip_bold(line.lstrip("-•").strip()))

    alpha_section = _extract_section(text, r"(?:五、)?预期差")
    if alpha_section:
        for direction, key in [("正向", "alpha_positive"), ("负向", "alpha_negative")]:
            block_m = re.search(
                rf"###\s*{direction}预期差.+?\n(.+?)(?=\n###|\n---|\n##|\Z)",
                alpha_section, re.DOTALL,
            )
            if block_m:
                block = block_m.group(1)
                market = re.search(r"\*\*市场认为\*\*[：:]\s*(.+?)$", block, re.MULTILINE)
                reality = re.search(r"\*\*但实际可能\*\*[：:]\s*(.+?)$", block, re.MULTILINE)
                verify = re.search(r"\*\*验证时间\*\*[：:]\s*(.+?)$", block, re.MULTILINE)
                if market and reality:
                    data[key] = {
                        "market": market.group(1).strip(),
                        "reality": reality.group(1).strip(),
                        "verify": verify.group(1).strip() if verify else "",
                    }

    tk = re.search(r"###\s*Thesis Killer\s*\n+>\s*(.+?)(?=\n\n|\n###|\n---|\n##)", text, re.DOTALL)
    if tk:
        data["thesis_killer"] = _strip_bold(tk.group(1)).replace("\n", " ").strip()

    track_section = _extract_section(text, r"(?:六、)?Thesis Killer\s*[×x]\s*核心跟踪")
    if track_section:
        track_table = re.search(r"###\s*核心跟踪指标\s*\n+(\|[^\n]+\|(?:\n\|[^\n]+\|)+)", track_section)
        if track_table:
            rows = _parse_md_table(track_table.group(1))
            for row in rows:
                if len(row) >= 3 and not row[0].startswith("指标"):
                    data["tracking"].append({
                        "label": row[0], "value": row[1],
                        "trend": row[2] if len(row) > 2 else "",
                        "significance": row[3].strip() if len(row) > 3 else "",
                    })

        event_m = re.search(r"###\s*下一个关键验证节点\s*\n(.+?)(?=\n##|\n---|\Z)", track_section, re.DOTALL)
        if event_m:
            ev = event_m.group(1)
            date_m = re.search(r"\*\*日期\*\*[：:]\s*(.+?)$", ev, re.MULTILINE)
            event_m2 = re.search(r"\*\*事件\*\*[：:]\s*(.+?)$", ev, re.MULTILINE)
            focus_m = re.search(r"\*\*观察重点\*\*[：:]\s*(.+?)$", ev, re.MULTILINE)
            if date_m:
                data["next_event"] = {
                    "date": date_m.group(1).strip(),
                    "event": event_m2.group(1).strip() if event_m2 else "",
                    "focus": focus_m.group(1).strip() if focus_m else "",
                }

    return data


def render_pdf(md_path: Path, output_path: Path) -> None:
    text = md_path.read_text(encoding="utf-8")
    data = parse_report_data(text)
    if "_focus" in md_path.stem:
        data["mode"] = "Focus"
    else:
        data["mode"] = "Deep"

    data["deep_sections"] = _split_deep_sections(text)

    css = (TEMPLATE_DIR / "report.css").read_text(encoding="utf-8")
    template = jinja_env.get_template("report.html.j2")
    html = template.render(css=css, **data)

    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 794, "height": 1123})
        page.set_content(html, wait_until="networkidle")
        page.pdf(
            path=str(output_path),
            format="A4",
            print_background=True,
            display_header_footer=True,
            margin={"top": "20mm", "bottom": "10mm", "left": "0mm", "right": "0mm"},
            header_template=f"""
                <div style="font-family:PingFang SC,Heiti SC,sans-serif;
                            position:absolute;top:0;left:0;
                            width:100%;height:50px;
                            background-color:#1a365d;color:white;
                            padding:0 25mm;
                            display:flex;justify-content:space-between;align-items:center;
                            box-sizing:border-box;
                            border-bottom:3px solid #3182ce;
                            -webkit-print-color-adjust:exact;
                            print-color-adjust:exact;">
                    <div style="display:flex;align-items:center;gap:8px;">
                        <svg width="18" height="18" viewBox="0 0 22 22" fill="none">
                            <rect x="2" y="14" width="4" height="7" rx="1" fill="rgba(255,255,255,0.5)"/>
                            <rect x="9" y="8" width="4" height="13" rx="1" fill="rgba(255,255,255,0.7)"/>
                            <rect x="16" y="2" width="4" height="19" rx="1" fill="rgba(255,255,255,1)"/>
                        </svg>
                        <div>
                            <div style="font-size:12px;font-weight:700;letter-spacing:1px;">{data['company']}（{data['ticker']}）</div>
                            <div style="font-size:8px;opacity:0.7;margin-top:1px;">Kasho · AI-Powered Equity Research</div>
                        </div>
                    </div>
                    <div style="font-size:10px;font-weight:600;opacity:0.8;">{data['date']}</div>
                </div>
            """,
            footer_template="""
                <div style="font-family:PingFang SC,sans-serif;font-size:8px;
                            width:100%;text-align:center;color:#a0aec0;
                            margin-top:-4px;">
                    <span class="pageNumber"></span> / <span class="totalPages"></span>
                </div>
            """,
        )
        browser.close()


def main():
    parser = argparse.ArgumentParser(description="研报导出：Markdown → PDF")
    parser.add_argument("md_path", help="Markdown 研报路径")
    args = parser.parse_args()

    md_path = Path(args.md_path)
    if not md_path.exists():
        print(f"错误：文件不存在 {md_path}", file=sys.stderr)
        sys.exit(1)

    stem = md_path.stem
    data = parse_report_data(md_path.read_text(encoding="utf-8"))
    ticker = data["ticker"] or stem.split("_")[0]

    if md_path.parent.name == ticker:
        out_dir = md_path.parent
    else:
        out_dir = md_path.parent / ticker
        out_dir.mkdir(exist_ok=True)

    new_md = out_dir / md_path.name
    if md_path.resolve() != new_md.resolve():
        import shutil
        shutil.move(str(md_path), str(new_md))

    pdf_path = out_dir / f"{stem}.pdf"

    try:
        render_pdf(new_md, pdf_path)
        print(f"PDF: {pdf_path}")
    except Exception as e:
        print(f"PDF 导出失败: {e}", file=sys.stderr)
        print(f"MD:  {new_md}")
        sys.exit(1)

    print(f"MD:  {new_md}")


if __name__ == "__main__":
    main()
