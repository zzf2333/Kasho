#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["yfinance>=0.2.40", "akshare"]
# ///
"""yfinance 数据采集 + 字段提取。

将 yfinance API 的输出精简为一个紧凑 JSON，只保留研报生成所需的字段。
输出字段名与原 Longbridge CLI 版本保持一致，确保分析 prompts 无需修改。

# 字段说明

| 字段 | 来源 | 内容 |
|------|------|------|
| quote | ticker.info | 最新价/涨跌/成交量 |
| static | ticker.info | 公司名/交易所/EPS/BPS/总股本 |
| calc_index | ticker.info | PE/PB/市值/换手率/YTD涨跌 |
| financial_latest | quarterly statements | 最新季报指标（营收/净利/ROE） |
| valuation | info + history | 当前估值分位（PE/PB 的 desc/high/low） |
| valuation_5y | info + 5y history | 5 年估值区间 |
| forecast_eps | earnings_estimate | 未来 EPS 预测 |
| consensus | estimate + trend | 已发布/未发布 EPS/Revenue 预测 |
| institution_rating | recommendations | 评级分布/目标价 |
| news | ticker.news | 近 10 条新闻标题 |
| financial_all | Deep · 三大报表 | 近 4 期三表（列式表达）|
| capital | AKShare (A股) | 最新日资金流分布（大单/中单/小单），美股港股不可用 |
| capital_flow | AKShare (A股) | 近 20 日资金流向明细，美股港股不可用 |
| dividend | Deep · ticker.dividends | 近 12 次分红记录 |
| rating_detail | Deep · upgrades_downgrades | 评级变动摘要 |
| holders | Deep · major/institutional | 机构持仓 |
| insider | Deep · insider_transactions | 内部人交易 |

用法:
    uv run extract.py TSLA --mode deep
    uv run extract.py 0700.HK --mode focus
"""

import argparse
import json
import sys
from datetime import datetime, timedelta

import yfinance as yf


def to_yfinance_symbol(symbol: str) -> str:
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


def _is_a_share(yf_symbol: str) -> bool:
    return yf_symbol.endswith(".SS") or yf_symbol.endswith(".SZ")


def _to_akshare_params(yf_symbol: str) -> tuple:
    code, suffix = yf_symbol.rsplit(".", 1)
    market = "sh" if suffix == "SS" else "sz"
    return code, market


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


# ── 提取函数 ──────────────────────────────────────────────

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
    field_names = {}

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
            field_names[field] = field

        out[sheet_key] = sheet_obj

    if field_names:
        out["_field_names"] = field_names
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


def extract_capital_akshare(yf_symbol: str):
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


# ── 主流程 ────────────────────────────────────────────────

def collect(symbol: str, mode: str) -> dict:
    yf_symbol = to_yfinance_symbol(symbol)
    ticker = yf.Ticker(yf_symbol)

    try:
        info = ticker.info
    except Exception:
        info = {}

    if not info or (info.get("regularMarketPrice") is None and info.get("currentPrice") is None):
        print(f"错误：无法获取 {symbol} ({yf_symbol}) 的数据", file=sys.stderr)
        sys.exit(1)

    out = {"_symbol": symbol, "_yf_symbol": yf_symbol, "_mode": mode}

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


def main():
    parser = argparse.ArgumentParser(description="yfinance 数据采集+提取")
    parser.add_argument("symbol", help="股票代码，如 TSLA、TSLA.US、0700.HK、600519.SS")
    parser.add_argument("--mode", choices=["deep", "focus"], default="deep")
    args = parser.parse_args()

    result = collect(args.symbol, args.mode)
    json.dump(result, sys.stdout, ensure_ascii=False, indent=2)
    print()


if __name__ == "__main__":
    main()
