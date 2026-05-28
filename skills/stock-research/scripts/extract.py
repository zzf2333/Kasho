#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["yfinance>=0.2.40", "akshare"]
# ///
"""股票数据采集 — Finviz 为主 + yfinance/AKShare 补充。

美股：Finviz 单页采集（70+ 指标 / 机构持仓 / 内部人交易 / 评级 / 新闻 / 异动原因），
      deep 模式追加 yfinance 完整财务报表（IS/BS/CF）。
非美股：yfinance 为主 + AKShare A 股资金流。

# 美股输出字段（_source: "finviz"）

| 字段 | 来源 | 内容 |
|------|------|------|
| company | Finviz header | 公司名/行业/Sector/交易所/简介 |
| snapshot | Finviz snapshot table | 70+ 预计算指标（PE/PB/市值/EPS/Margins/Short/SMA…） |
| financials | Finviz fa-init-data | 年度+季度 EPS/Revenue/Shares 历史 |
| earnings_history | Finviz chart events | 近 4 季 EPS/Revenue actual vs estimate |
| ratings | Finviz ratings table | 分析师评级变动 |
| news | Finviz news table | 近期新闻标题+来源 |
| why_moving | Finviz why-stock-moving | AI 异动原因摘要 |
| peers | Finviz peers section | 同行公司列表+市值 |
| etf_holders | Finviz held-by section | 持有该股的 ETF 列表 |
| holders | Deep · Finviz institutional JSON | Top 机构+基金持仓比例 |
| insider | Deep · Finviz insider table | 内部人交易明细 |
| financial_all | Deep · yfinance 补充 | 近 4 期三大报表（IS/BS/CF） |

# 非美股输出字段（_source: "yfinance"，与改造前一致）

| 字段 | 来源 | 内容 |
|------|------|------|
| quote | ticker.info | 最新价/涨跌/成交量 |
| static | ticker.info | 公司名/交易所/EPS/BPS/总股本 |
| calc_index | ticker.info | PE/PB/市值/换手率/YTD涨跌 |
| financial_latest | quarterly statements | 最新季报指标 |
| valuation | info + history | 当前估值分位 |
| valuation_5y | info + 5y history | 5 年估值区间 |
| forecast_eps | earnings_estimate | 未来 EPS 预测 |
| consensus | estimate + trend | EPS/Revenue 预测 |
| institution_rating | recommendations | 评级分布/目标价 |
| news | ticker.news | 近 10 条新闻标题 |
| financial_all | Deep · 三大报表 | 近 4 期三表 |
| capital | AKShare (A股) | 资金流分布 |
| capital_flow | AKShare (A股) | 近 20 日资金流向 |
| dividend | Deep · ticker.dividends | 近 12 次分红 |
| rating_detail | Deep · upgrades_downgrades | 评级变动 |
| holders | Deep · major/institutional | 机构持仓 |
| insider | Deep · insider_transactions | 内部人交易 |

用法:
    uv run extract.py TSLA --mode deep
    uv run extract.py 0700.HK --mode focus
"""

import argparse
import json
import re
import sys
import urllib.request
from datetime import datetime, timedelta
from html import unescape


# ── 工具函数 ─────────────────────────────────────────────

def _strip_tags(s):
    return unescape(re.sub(r"<[^>]+>", "", s)).strip()


def _safe_float(v):
    if v is None:
        return None
    try:
        import math
        f = float(v)
        return None if math.isnan(f) or math.isinf(f) else f
    except (TypeError, ValueError):
        return None


def _safe_val(v):
    f = _safe_float(v)
    if f is None:
        return ""
    if f == int(f) and abs(f) < 1e15:
        return str(int(f))
    return str(f)


def _pct(current, previous):
    c, p = _safe_float(current), _safe_float(previous)
    if c is None or p is None or p == 0:
        return None
    return round((c - p) / abs(p) * 100, 2)


def _percentile_rank(value, series):
    if value is None or series is None or len(series) == 0:
        return None
    below = sum(1 for v in series if v is not None and v < value)
    return round(below / len(series) * 100, 1)


def _is_us_stock(symbol):
    if "." not in symbol:
        return True
    _, suffix = symbol.rsplit(".", 1)
    return suffix.upper() == "US"


def to_yfinance_symbol(symbol):
    if "." not in symbol:
        return symbol
    code, market = symbol.rsplit(".", 1)
    market = market.upper()
    if market == "US":
        return code
    if market == "HK":
        return code.zfill(4) + ".HK"
    if market in ("SH", "SS"):
        return code + ".SS"
    if market == "SZ":
        return code + ".SZ"
    return symbol


# ══════════════════════════════════════════════════════════
#  Finviz 数据采集（美股）
# ══════════════════════════════════════════════════════════

_FINVIZ_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


def _fetch_finviz(ticker):
    url = f"https://finviz.com/stock?t={ticker}"
    req = urllib.request.Request(url, headers={"User-Agent": _FINVIZ_UA})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.read().decode("utf-8", errors="replace")
    except Exception as e:
        print(f"Finviz 获取失败: {e}", file=sys.stderr)
        return None


# ── Finviz 解析 ──────────────────────────────────────────

def _fv_parse_header(html):
    info = {}
    m = re.search(
        r'quote-header_ticker-wrapper_company[^>]*>.*?>\s*(.+?)\s*</a>',
        html, re.DOTALL,
    )
    if m:
        info["name"] = _strip_tags(m.group(1))

    for m in re.finditer(
        r'<a href="screener\?v=111&f=(\w+)"[^>]*>([^<]+)</a>', html,
    ):
        param, text = m.group(1), m.group(2).strip()
        if param.startswith("sec_"):
            info["sector"] = text
        elif param.startswith("ind_"):
            info["industry"] = text
        elif param.startswith("geo_"):
            info["country"] = text
        elif param.startswith("cap_"):
            info["cap_size"] = text
        elif param.startswith("exch_"):
            info["exchange"] = text
    return info


def _fv_parse_snapshot(html):
    snapshot = {}
    labels = re.findall(r'<div class="snapshot-td-label">(.*?)</div>', html)
    contents = re.findall(r'<div class="snapshot-td-content">(.*?)</div>', html)
    for raw_l, raw_c in zip(labels, contents):
        label = _strip_tags(raw_l)
        value = _strip_tags(raw_c)
        if label:
            snapshot[label] = value
    return snapshot


def _fv_parse_json(html, script_id):
    pat = rf'<script id="{re.escape(script_id)}" type="application/json">(.*?)</script>'
    m = re.search(pat, html, re.DOTALL)
    if not m:
        return None
    try:
        return json.loads(m.group(1))
    except json.JSONDecodeError:
        return None


def _fv_parse_chart_data(html):
    m = re.search(
        r'var data = (\{"version":\d+,"ticker":"[A-Z]+".*?\});\s',
        html, re.DOTALL,
    )
    if not m:
        return None
    try:
        return json.loads(m.group(1))
    except json.JSONDecodeError:
        return None


def _fv_parse_ratings(html):
    ratings = []
    table_m = re.search(r'class="js-table-ratings.*?</table>', html, re.DOTALL)
    if not table_m:
        return ratings
    for row_m in re.finditer(
        r'<tr class="styled-row[^"]*"[^>]*>(.*?)</tr>',
        table_m.group(), re.DOTALL,
    ):
        cells = re.findall(r'<td[^>]*>(.*?)</td>', row_m.group(1), re.DOTALL)
        if len(cells) >= 5:
            ratings.append({
                "date": _strip_tags(cells[0]),
                "action": _strip_tags(cells[1]),
                "analyst": _strip_tags(cells[2]),
                "rating": _strip_tags(cells[3]),
                "target": _strip_tags(cells[4]),
            })
    return ratings


def _fv_parse_insider(html):
    insiders = []
    for m in re.finditer(
        r'<tr class="fv-insider-row[^"]*"[^>]*>(.*?)</tr>', html, re.DOTALL,
    ):
        cells = re.findall(r'<td[^>]*>(.*?)</td>', m.group(1), re.DOTALL)
        if len(cells) >= 8:
            insiders.append({
                "name": _strip_tags(cells[0]),
                "position": _strip_tags(cells[1]),
                "date": _strip_tags(cells[2]),
                "type": _strip_tags(cells[3]),
                "price": _strip_tags(cells[4]),
                "shares": _strip_tags(cells[5]),
                "value": _strip_tags(cells[6]),
                "total_shares": _strip_tags(cells[7]),
            })
    return insiders


def _fv_parse_news(html):
    news_m = re.search(r'id="news-table"(.*?)</table>', html, re.DOTALL)
    if not news_m:
        return []
    items = []
    for m in re.finditer(
        r"trackAndOpenNews\(event,\s*'([^']*)',\s*'[^']*'\).*?"
        r'class="tab-link-news"[^>]*>\s*(.*?)\s*</a>',
        news_m.group(1), re.DOTALL,
    ):
        title = _strip_tags(m.group(2))
        if title:
            items.append({"title": title, "source": m.group(1)})
    return items[:20]


def _fv_parse_profile(html):
    m = re.search(r'class="quote_profile-bio">(.*?)</div>', html, re.DOTALL)
    return _strip_tags(m.group(1)) if m else ""


def _fv_parse_peers(html):
    peers = []
    section = re.search(r">Peers</a>:(.*?)(?:</div>|&nbsp;)", html, re.DOTALL)
    if not section:
        return peers
    for m in re.finditer(
        r'data-boxover-ticker="(\w+)"\s+'
        r'data-boxover-company="([^"]+)"\s+'
        r'data-boxover-industry="([^"]+)"\s+'
        r'data-boxover-country="([^"]+)"\s+'
        r'data-boxover-value="([^"]+)"',
        section.group(1),
    ):
        peers.append({
            "ticker": m.group(1),
            "company": unescape(m.group(2)),
            "industry": m.group(3),
            "market_cap": m.group(5),
        })
    return peers


def _fv_parse_etf_holders(html):
    etfs = []
    section = re.search(r">Held by</a>:(.*?)</div>", html, re.DOTALL)
    if not section:
        return etfs
    for m in re.finditer(
        r'data-boxover-ticker="(\w+)"\s+'
        r'data-boxover-company="([^"]+)"[^>]*\s+'
        r'data-boxover-industry="[^"]*"\s+'
        r'data-boxover-country="[^"]*"\s+'
        r'data-boxover-value="([^"]+)"',
        section.group(1),
    ):
        etfs.append({
            "ticker": m.group(1),
            "name": unescape(m.group(2)),
            "aum": m.group(3),
        })
    return etfs


# ── Finviz 格式化 ────────────────────────────────────────

def _fv_fmt_financials(fa_data):
    if not fa_data:
        return None
    result = {}
    for period_type in ("annual", "quarterly"):
        vals = fa_data.get(period_type, {}).get("values", [])
        prefix = "a" if period_type == "annual" else "q"
        names = ["eps", "revenue", "shares"]
        for i, name in enumerate(names):
            if i < len(vals):
                result[f"{prefix}_{name}"] = vals[i]
    return result if result else None


def _fv_fmt_earnings(chart_data):
    if not chart_data:
        return None
    earnings = []
    for e in chart_data.get("chartEvents", []):
        if e.get("eventType") == "chartEvent/earnings":
            item = {}
            for k in ("fiscalPeriod", "epsActual", "epsEstimate",
                       "epsReportedActual", "salesActual", "salesEstimate"):
                if e.get(k) is not None:
                    item[k] = e[k]
            if item:
                earnings.append(item)
    return earnings if earnings else None


def _fv_fmt_why_moving(wm_data):
    wm = wm_data.get("whyMoving") if wm_data else None
    if not wm:
        return None
    return {
        "headline": wm.get("headline"),
        "summary": wm.get("summary"),
        "sentiment": wm.get("sentiment"),
    }


def _fv_fmt_holders(inst_data):
    if not inst_data:
        return None
    result = {}
    for src_key, out_key in [("managersOwnership", "managers"),
                              ("fundsOwnership", "funds")]:
        items = inst_data.get(src_key, [])
        if items:
            result[out_key] = [
                {"name": i["name"], "pct": round(i["percOwnership"], 2)}
                for i in items
            ]
    return result if result else None


# ── Finviz 主采集 ─────────────────────────────────────────

def _finviz_collect(ticker, mode):
    html = _fetch_finviz(ticker)
    if html is None:
        print("Finviz 不可用，回退到 yfinance", file=sys.stderr)
        return _yfinance_collect(ticker, mode)

    if 'class="snapshot-td-label"' not in html:
        print("Finviz 页面无效，回退到 yfinance", file=sys.stderr)
        return _yfinance_collect(ticker, mode)

    out = {"_symbol": ticker, "_mode": mode, "_source": "finviz"}

    out["company"] = _fv_parse_header(html)
    out["company"]["description"] = _fv_parse_profile(html)

    out["snapshot"] = _fv_parse_snapshot(html)

    fa = _fv_parse_json(html, "fa-init-data-0")
    out["financials"] = _fv_fmt_financials(fa) or "__unavailable__"

    chart = _fv_parse_chart_data(html)
    out["earnings_history"] = _fv_fmt_earnings(chart) or "__unavailable__"

    out["ratings"] = _fv_parse_ratings(html) or "__unavailable__"
    out["news"] = _fv_parse_news(html) or "__unavailable__"

    wm = _fv_parse_json(html, "why-stock-moving-init-data-0")
    out["why_moving"] = _fv_fmt_why_moving(wm) or "__unavailable__"

    out["peers"] = _fv_parse_peers(html) or "__unavailable__"
    out["etf_holders"] = _fv_parse_etf_holders(html) or "__unavailable__"

    if mode == "deep":
        inst = _fv_parse_json(html, "institutional-ownership-init-data-0")
        out["holders"] = _fv_fmt_holders(inst) or "__unavailable__"
        out["insider"] = _fv_parse_insider(html) or "__unavailable__"
        out["financial_all"] = _yf_financial_all(ticker) or "__unavailable__"

    return out


# ══════════════════════════════════════════════════════════
#  yfinance 数据采集（非美股 & deep 模式补充）
# ══════════════════════════════════════════════════════════

def _is_a_share(yf_symbol):
    return yf_symbol.endswith(".SS") or yf_symbol.endswith(".SZ")


def _to_akshare_params(yf_symbol):
    code, suffix = yf_symbol.rsplit(".", 1)
    market = "sh" if suffix == "SS" else "sz"
    return code, market


# ── yfinance 提取函数 ────────────────────────────────────

def extract_quote(info):
    last = _safe_float(info.get("currentPrice")) or _safe_float(info.get("regularMarketPrice"))
    prev = _safe_float(info.get("previousClose")) or _safe_float(info.get("regularMarketPreviousClose"))
    change_val = round(last - prev, 4) if last and prev else None
    change_pct = _pct(last, prev)
    volume = _safe_float(info.get("volume")) or _safe_float(info.get("regularMarketVolume"))

    out = {
        "last": last,
        "prev_close": prev,
        "change_percentage": change_pct,
        "change_value": change_val,
        "high": _safe_float(info.get("dayHigh")) or _safe_float(info.get("regularMarketDayHigh")),
        "low": _safe_float(info.get("dayLow")) or _safe_float(info.get("regularMarketDayLow")),
        "open": _safe_float(info.get("open")) or _safe_float(info.get("regularMarketOpen")),
        "volume": volume,
        "turnover": round(last * volume, 2) if last and volume else None,
        "status": "NORMAL",
    }

    pre = info.get("preMarketPrice")
    if pre:
        out["pre_market_quote"] = {
            "last": _safe_float(pre),
            "prev_close": _safe_float(info.get("regularMarketPrice")),
            "volume": _safe_float(info.get("preMarketVolume")),
        }

    post = info.get("postMarketPrice")
    if post:
        out["post_market_quote"] = {
            "last": _safe_float(post),
            "prev_close": _safe_float(info.get("regularMarketPrice")),
            "volume": _safe_float(info.get("postMarketVolume")),
        }

    return out


def extract_static(info):
    total_shares = _safe_float(info.get("sharesOutstanding"))
    circ_shares = _safe_float(info.get("floatShares"))
    return {
        "name": info.get("longName") or info.get("shortName"),
        "exchange": info.get("exchange"),
        "currency": info.get("currency"),
        "industry": info.get("industry"),
        "sector": info.get("sector"),
        "eps": _safe_float(info.get("trailingEps")),
        "eps_ttm": _safe_float(info.get("trailingEps")),
        "bps": _safe_float(info.get("bookValue")),
        "total_shares": total_shares,
        "circ._shares": circ_shares,
        "dividend": _safe_float(info.get("dividendRate")),
        "lot_size": None,
    }


def extract_calc_index(info, ticker):
    last = _safe_float(info.get("currentPrice")) or _safe_float(info.get("regularMarketPrice"))
    prev_close = _safe_float(info.get("previousClose"))
    change_rate = _pct(last, prev_close)

    vol = _safe_float(info.get("volume")) or _safe_float(info.get("regularMarketVolume"))
    shares_out = _safe_float(info.get("sharesOutstanding"))
    turnover_rate = round(vol / shares_out * 100, 4) if vol and shares_out and shares_out > 0 else None

    ytd_change = None
    try:
        import datetime as _dt
        year_start = _dt.date(_dt.date.today().year, 1, 1)
        ytd_hist = ticker.history(start=year_start.isoformat())
        if ytd_hist is not None and not ytd_hist.empty:
            first_close = _safe_float(ytd_hist["Close"].iloc[0])
            if last and first_close and first_close > 0:
                ytd_change = round((last - first_close) / first_close * 100, 2)
    except Exception:
        pass

    return {
        "pe": _safe_float(info.get("trailingPE")),
        "pb": _safe_float(info.get("priceToBook")),
        "dps_rate": _safe_float(info.get("dividendYield")),
        "turnover_rate": turnover_rate,
        "mktcap": _safe_float(info.get("marketCap")),
        "vol": vol,
        "change_rate": change_rate,
        "ytd_change_rate": ytd_change,
    }


def extract_financial_latest(ticker):
    try:
        qi = ticker.quarterly_income_stmt
        qb = ticker.quarterly_balance_sheet
    except Exception:
        return None

    if qi is None or qi.empty:
        return None

    period = qi.columns[0].strftime("%Y-%m-%d") if hasattr(qi.columns[0], "strftime") else str(qi.columns[0])

    def _get(df, *keys):
        if df is None or df.empty:
            return None
        for k in keys:
            if k in df.index:
                return _safe_float(df.iloc[df.index.get_loc(k), 0])
        return None

    revenue = _get(qi, "Total Revenue", "TotalRevenue")
    net_income = _get(qi, "Net Income", "NetIncome")
    gross_profit = _get(qi, "Gross Profit", "GrossProfit")
    op_income = _get(qi, "Operating Income", "OperatingIncome")
    total_equity = _get(qb, "Stockholders Equity", "StockholdersEquity", "Total Equity Gross Minority Interest")
    total_assets = _get(qb, "Total Assets", "TotalAssets")

    gm = round(gross_profit / revenue * 100, 2) if gross_profit and revenue and revenue != 0 else None
    om = round(op_income / revenue * 100, 2) if op_income and revenue and revenue != 0 else None
    nm = round(net_income / revenue * 100, 2) if net_income and revenue and revenue != 0 else None
    roe = round(net_income / total_equity * 100, 2) if net_income and total_equity and total_equity != 0 else None
    roa = round(net_income / total_assets * 100, 2) if net_income and total_assets and total_assets != 0 else None

    return {
        "report": period,
        "report_txt": period,
        "currency": None,
        "indicators": {
            "revenue": revenue,
            "net_income": net_income,
            "gross_profit": gross_profit,
            "operating_income": op_income,
            "gross_margin": gm,
            "operating_margin": om,
            "net_margin": nm,
            "roe": roe,
            "roa": roa,
        },
    }


def extract_valuation(info, ticker, period="1y"):
    pe = _safe_float(info.get("trailingPE"))
    pb = _safe_float(info.get("priceToBook"))
    ps = _safe_float(info.get("priceToSalesTrailing12Months"))
    eps = _safe_float(info.get("trailingEps"))
    bps = _safe_float(info.get("bookValue"))
    revenue_ps = None
    if ps and _safe_float(info.get("currentPrice")):
        price = _safe_float(info.get("currentPrice"))
        if price and ps:
            revenue_ps = price / ps if ps != 0 else None

    try:
        hist = ticker.history(period=period)
    except Exception:
        hist = None

    out = {}

    if hist is not None and not hist.empty and eps and eps > 0:
        pe_series = [_safe_float(p / eps) for p in hist["Close"] if _safe_float(p) is not None]
        pe_series = [v for v in pe_series if v is not None and v > 0]
        if pe_series:
            pct = _percentile_rank(pe, pe_series)
            out["pe"] = {
                "desc": f"当前 {pe:.1f}，{period} 分位 {pct:.0f}%" if pct is not None else f"当前 {pe:.1f}",
                "high": round(max(pe_series), 2),
                "low": round(min(pe_series), 2),
            }
            if period != "1y":
                import statistics
                out["pe"]["median"] = round(statistics.median(pe_series), 2)
    if "pe" not in out and pe is not None:
        out["pe"] = {"desc": f"当前 {pe:.1f}", "high": None, "low": None}

    if hist is not None and not hist.empty and bps and bps > 0:
        pb_series = [_safe_float(p / bps) for p in hist["Close"] if _safe_float(p) is not None]
        pb_series = [v for v in pb_series if v is not None and v > 0]
        if pb_series:
            pct = _percentile_rank(pb, pb_series)
            out["pb"] = {
                "desc": f"当前 {pb:.1f}，{period} 分位 {pct:.0f}%" if pct is not None else f"当前 {pb:.1f}",
                "high": round(max(pb_series), 2),
                "low": round(min(pb_series), 2),
            }
            if period != "1y":
                import statistics
                out["pb"]["median"] = round(statistics.median(pb_series), 2)
    if "pb" not in out and pb is not None:
        out["pb"] = {"desc": f"当前 {pb:.1f}", "high": None, "low": None}

    if hist is not None and not hist.empty and revenue_ps and revenue_ps > 0 and ps is not None:
        ps_series = [_safe_float(p / revenue_ps) for p in hist["Close"] if _safe_float(p) is not None]
        ps_series = [v for v in ps_series if v is not None and v > 0]
        if ps_series:
            pct = _percentile_rank(ps, ps_series)
            out["ps"] = {
                "desc": f"当前 {ps:.1f}，{period} 分位 {pct:.0f}%" if pct is not None else f"当前 {ps:.1f}",
                "high": round(max(ps_series), 2),
                "low": round(min(ps_series), 2),
            }
            if period != "1y":
                import statistics
                out["ps"]["median"] = round(statistics.median(ps_series), 2)
    if "ps" not in out and ps is not None:
        out["ps"] = {"desc": f"当前 {ps:.1f}", "high": None, "low": None}

    return out if out else None


def extract_forecast_eps(ticker):
    try:
        est = ticker.earnings_estimate
    except Exception:
        return None
    if est is None or est.empty:
        return None

    items = []
    for period_label, row in est.iterrows():
        avg_eps = _safe_float(row.get("avg"))
        high_eps = _safe_float(row.get("high"))
        low_eps = _safe_float(row.get("low"))
        if avg_eps is not None:
            items.append({
                "period": str(period_label),
                "forecast_eps_mean": avg_eps,
                "forecast_eps_highest": high_eps,
                "forecast_eps_lowest": low_eps,
            })
    return items[:3] if items else None


def extract_consensus(ticker):
    try:
        ee = ticker.earnings_estimate
        re_est = ticker.revenue_estimate
        et = ticker.eps_trend
        eh = ticker.earnings_history
    except Exception:
        ee = re_est = et = eh = None

    if (ee is None or ee.empty) and (re_est is None or re_est.empty):
        return None

    released = []
    upcoming = []

    if eh is not None and not eh.empty:
        for quarter_date, row in eh.iterrows():
            surprise = _safe_float(row.get("surprisePercent"))
            comp = "beat" if surprise and surprise > 0 else "miss" if surprise and surprise < 0 else "inline"
            period_obj = {
                "period_text": quarter_date.strftime("%Y-%m-%d") if hasattr(quarter_date, "strftime") else str(quarter_date),
                "eps": {
                    "actual": _safe_float(row.get("epsActual")),
                    "estimate": _safe_float(row.get("epsEstimate")),
                    "comp": comp,
                    "comp_value": _safe_float(row.get("epsDifference")),
                },
            }
            released.append(period_obj)
        released = released[-4:]

    if ee is not None and not ee.empty:
        for period_label, row in ee.iterrows():
            period_obj = {
                "period_text": str(period_label),
                "eps": {"estimate": _safe_float(row.get("avg"))},
            }
            if re_est is not None and not re_est.empty and period_label in re_est.index:
                period_obj["revenue"] = {"estimate": _safe_float(re_est.at[period_label, "avg"]) if "avg" in re_est.columns else None}
            upcoming.append(period_obj)

    eps_revisions = None
    if et is not None and not et.empty:
        eps_revisions = {}
        for period_label, row in et.iterrows():
            eps_revisions[str(period_label)] = {
                "current": _safe_float(row.get("current")),
                "7d_ago": _safe_float(row.get("7daysAgo")),
                "30d_ago": _safe_float(row.get("30daysAgo")),
            }

    return {
        "currency": None,
        "released": released,
        "upcoming": upcoming,
        "eps_revisions": eps_revisions,
    }


def extract_institution_rating(info, ticker):
    out = {}

    out["industry_name"] = info.get("industry")
    out["sector_name"] = info.get("sector")
    out["industry_rank"] = None
    out["industry_total"] = None

    try:
        rec = ticker.recommendations
    except Exception:
        rec = None

    if rec is not None and not rec.empty:
        latest = rec.iloc[-1] if len(rec) > 0 else None
        if latest is not None:
            out["evaluate_summary"] = {
                "strongBuy": int(latest.get("strongBuy", 0)),
                "buy": int(latest.get("buy", 0)),
                "hold": int(latest.get("hold", 0)),
                "sell": int(latest.get("sell", 0)),
                "strongSell": int(latest.get("strongSell", 0)),
            }

    try:
        targets = ticker.analyst_price_targets
    except Exception:
        targets = None

    if targets and isinstance(targets, dict):
        out["consensus_target"] = _safe_float(targets.get("mean"))
        out["target_high"] = _safe_float(targets.get("high"))
        out["target_low"] = _safe_float(targets.get("low"))
        out["target_median"] = _safe_float(targets.get("median"))
        out["target_current"] = _safe_float(targets.get("current"))

    rec_key = info.get("recommendationKey")
    if rec_key:
        out["recommend"] = rec_key

    return out


def extract_news(ticker):
    try:
        news = ticker.news
    except Exception:
        return None
    if not news:
        return None

    items = []
    for n in news[:10]:
        content = n.get("content", n)
        title = content.get("title") if isinstance(content, dict) else n.get("title")
        pub = content.get("pubDate") if isinstance(content, dict) else n.get("providerPublishTime")
        if title:
            items.append({"title": title, "published_at": str(pub) if pub else None})
    return items if items else None


def extract_financial_all(ticker):
    sheets_config = {
        "IS": ("income_stmt", "quarterly_income_stmt"),
        "BS": ("balance_sheet", "quarterly_balance_sheet"),
        "CF": ("cash_flow", "quarterly_cash_flow"),
    }

    out = {}

    for sheet_key, (annual_attr, quarterly_attr) in sheets_config.items():
        try:
            df = getattr(ticker, quarterly_attr, None)
        except Exception:
            df = None

        if df is None or df.empty:
            try:
                df = getattr(ticker, annual_attr, None)
            except Exception:
                continue
            if df is None or df.empty:
                continue

        df = df.iloc[:, :4]
        periods = []
        for col in df.columns:
            if hasattr(col, "strftime"):
                periods.append(col.strftime("%Y-%m-%d"))
            else:
                periods.append(str(col))

        sheet_obj = {"periods": periods}
        for field in df.index:
            vals = [_safe_val(df.loc[field, col]) for col in df.columns]
            sheet_obj[field] = vals

        out[sheet_key] = sheet_obj

    return out if out else None


def extract_dividend(ticker):
    try:
        divs = ticker.dividends
    except Exception:
        return None

    if divs is None or divs.empty:
        return None

    items = []
    for date, amount in divs.items():
        items.append({
            "date": date.strftime("%Y-%m-%d") if hasattr(date, "strftime") else str(date),
            "amount": _safe_float(amount),
        })

    return items[-12:] if items else None


def extract_rating_detail(ticker):
    try:
        ud = ticker.upgrades_downgrades
    except Exception:
        return None

    if ud is None or ud.empty:
        return None

    recent = ud.head(20)
    out = {}

    entries = []
    for date, row in recent.iterrows():
        entry = {
            "date": date.strftime("%Y-%m-%d") if hasattr(date, "strftime") else str(date),
            "firm": row.get("Firm"),
            "to_grade": row.get("ToGrade"),
            "from_grade": row.get("FromGrade"),
            "action": row.get("Action"),
        }
        entries.append(entry)
    out["recent_changes"] = entries

    _UP = ("up", "upgrade", "Upgrade", "Up")
    _DOWN = ("down", "downgrade", "Downgrade", "Down")
    _INIT = ("init", "initiated", "Initiated", "Init")
    upgrades = sum(1 for e in entries if e.get("action") in _UP)
    downgrades = sum(1 for e in entries if e.get("action") in _DOWN)
    initiations = sum(1 for e in entries if e.get("action") in _INIT)
    out["summary"] = {
        "total": len(entries),
        "upgrades": upgrades,
        "downgrades": downgrades,
        "initiations": initiations,
    }

    def _count_window(days):
        cutoff = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
        w = [e for e in entries if e.get("date") and e["date"] >= cutoff]
        return {
            "total": len(w),
            "upgrades": sum(1 for e in w if e.get("action") in _UP),
            "downgrades": sum(1 for e in w if e.get("action") in _DOWN),
        }

    t30 = _count_window(30)
    out["trend"] = {
        "30d": t30,
        "90d": _count_window(90),
        "sentiment": "improving" if t30["upgrades"] > t30["downgrades"] else "deteriorating" if t30["downgrades"] > t30["upgrades"] else "stable",
    }

    return out


def extract_holders(ticker):
    out = {}

    try:
        mh = ticker.major_holders
    except Exception:
        mh = None

    if mh is not None and not mh.empty:
        major = {}
        for _, row in mh.iterrows():
            val = row.iloc[0] if len(row) > 0 else None
            label = row.iloc[1] if len(row) > 1 else None
            if label and val is not None:
                label_lower = str(label).lower()
                if "insider" in label_lower:
                    major["insiders_pct"] = _safe_float(val)
                elif "institution" in label_lower and "float" in label_lower:
                    major["institutions_float_pct"] = _safe_float(val)
                elif "institution" in label_lower:
                    major["institutions_pct"] = _safe_float(val)
                elif "number" in label_lower or "count" in label_lower:
                    major["institutions_count"] = _safe_float(val)
        out["major"] = major

    try:
        ih = ticker.institutional_holders
    except Exception:
        ih = None

    if ih is not None and not ih.empty:
        top = []
        for _, row in ih.head(10).iterrows():
            top.append({
                "holder": row.get("Holder"),
                "shares": _safe_float(row.get("Shares")),
                "pct_held": _safe_float(row.get("pctHeld")),
                "value": _safe_float(row.get("Value")),
            })
        out["top_institutions"] = top

    return out if out else None


def extract_insider(ticker):
    try:
        it = ticker.insider_transactions
    except Exception:
        return None

    if it is None or it.empty:
        return None

    items = []
    for _, row in it.head(10).iterrows():
        items.append({
            "insider": row.get("Insider") or row.get("insider"),
            "position": row.get("Position") or row.get("position"),
            "transaction": row.get("Transaction") or row.get("Text") or row.get("transaction"),
            "shares": _safe_float(row.get("Shares") or row.get("shares")),
            "value": _safe_float(row.get("Value") or row.get("value")),
            "date": str(row.get("Start Date") or row.get("startDate") or ""),
        })

    return items if items else None


def extract_capital_akshare(yf_symbol):
    if not _is_a_share(yf_symbol):
        return None
    try:
        import akshare as ak
    except ImportError:
        return None
    try:
        code, market = _to_akshare_params(yf_symbol)
        df = ak.stock_individual_fund_flow(stock=code, market=market)
    except Exception:
        return None
    if df is None or df.empty:
        return None

    _COL_MAP = {
        "主力净流入-净额": "main_net_inflow",
        "主力净流入-净占比": "main_net_inflow_pct",
        "超大单净流入-净额": "super_large_net_inflow",
        "超大单净流入-净占比": "super_large_net_inflow_pct",
        "大单净流入-净额": "large_net_inflow",
        "大单净流入-净占比": "large_net_inflow_pct",
        "中单净流入-净额": "medium_net_inflow",
        "中单净流入-净占比": "medium_net_inflow_pct",
        "小单净流入-净额": "small_net_inflow",
        "小单净流入-净占比": "small_net_inflow_pct",
    }

    def _row_to_dict(row):
        d = {}
        date_val = row.get("日期")
        d["date"] = date_val.strftime("%Y-%m-%d") if hasattr(date_val, "strftime") else str(date_val)
        d["close"] = _safe_float(row.get("收盘价"))
        d["change_pct"] = _safe_float(row.get("涨跌幅"))
        for cn_col, en_key in _COL_MAP.items():
            d[en_key] = _safe_float(row.get(cn_col))
        return d

    rows = []
    for _, row in df.tail(20).iloc[::-1].iterrows():
        rows.append(_row_to_dict(row))

    if not rows:
        return None

    return {"capital": rows[0], "capital_flow": rows}


# ── yfinance 完整财务报表（美股 deep 补充）────────────────

def _yf_financial_all(symbol):
    try:
        import yfinance as yf
    except ImportError:
        return None

    ticker = yf.Ticker(symbol)
    return extract_financial_all(ticker)


# ── yfinance 完整采集（非美股）────────────────────────────

def _yfinance_collect(symbol, mode):
    import yfinance as yf

    yf_symbol = to_yfinance_symbol(symbol)
    ticker = yf.Ticker(yf_symbol)

    try:
        info = ticker.info
    except Exception:
        info = {}

    if not info or (info.get("regularMarketPrice") is None and info.get("currentPrice") is None):
        print(f"错误：无法获取 {symbol} ({yf_symbol}) 的数据", file=sys.stderr)
        sys.exit(1)

    out = {"_symbol": symbol, "_yf_symbol": yf_symbol, "_mode": mode, "_source": "yfinance"}

    out["quote"] = extract_quote(info) or "__unavailable__"
    out["static"] = extract_static(info) or "__unavailable__"
    out["calc_index"] = extract_calc_index(info, ticker) or "__unavailable__"
    out["financial_latest"] = extract_financial_latest(ticker) or "__unavailable__"
    out["valuation"] = extract_valuation(info, ticker, period="1y") or "__unavailable__"
    out["valuation_5y"] = extract_valuation(info, ticker, period="5y") or "__unavailable__"
    out["forecast_eps"] = extract_forecast_eps(ticker) or "__unavailable__"
    out["consensus"] = extract_consensus(ticker) or "__unavailable__"
    out["institution_rating"] = extract_institution_rating(info, ticker) or "__unavailable__"
    out["news"] = extract_news(ticker) or "__unavailable__"

    if mode == "deep":
        out["financial_all"] = extract_financial_all(ticker) or "__unavailable__"
        _ak_data = extract_capital_akshare(yf_symbol)
        out["capital"] = _ak_data["capital"] if _ak_data else "__unavailable__"
        out["capital_flow"] = _ak_data["capital_flow"] if _ak_data else "__unavailable__"
        out["dividend"] = extract_dividend(ticker) or "__unavailable__"
        out["rating_detail"] = extract_rating_detail(ticker) or "__unavailable__"
        out["holders"] = extract_holders(ticker) or "__unavailable__"
        out["insider"] = extract_insider(ticker) or "__unavailable__"

    return out


# ══════════════════════════════════════════════════════════
#  主流程
# ══════════════════════════════════════════════════════════

def collect(symbol, mode):
    if _is_us_stock(symbol):
        ticker = symbol.replace(".US", "").upper() if ".US" in symbol.upper() else symbol.upper()
        return _finviz_collect(ticker, mode)
    return _yfinance_collect(symbol, mode)


def main():
    parser = argparse.ArgumentParser(description="股票数据采集（Finviz + yfinance）")
    parser.add_argument("symbol", help="股票代码，如 TSLA、TSLA.US、0700.HK、600519.SS")
    parser.add_argument("--mode", choices=["deep", "focus"], default="deep")
    args = parser.parse_args()

    result = collect(args.symbol, args.mode)
    json.dump(result, sys.stdout, ensure_ascii=False, indent=2)
    print()


if __name__ == "__main__":
    main()
