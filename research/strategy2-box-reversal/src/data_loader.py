"""Public US equity research panel loader (Yahoo Finance -> local gitignored cache).

Explicitly discloses:
- Yahoo Finance OHLC bars are split-adjusted (Adj Close also reflects dividends) and do NOT
  include delisted tickers. Thus this local panel retains residual survivorship bias compared
  to QuantConnect Cloud's point-in-time Morningstar / US Equity Security Master universe.
- To mitigate cherry-picking winners, the pre-registered 120-stock panel intentionally spans
  all major sectors, beta tiers, and prominent multi-year structural decliners/breakdowns.
- Raw market data is cached ONLY in `data_cache/` (gitignored) and never committed to git.
"""

from __future__ import annotations

from typing import Dict, List, Tuple
import os
import pickle
import sys

import numpy as np
import pandas as pd
import yfinance as yf

QC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "quantconnect"))
if QC_DIR not in sys.path:
    sys.path.insert(0, QC_DIR)

from box_models import Bar  # noqa: E402
from config import SECTOR_ETFS  # noqa: E402


# Pre-registered 120-stock multi-sector, multi-beta US equity research panel
# (deliberately including both resilient compounders and severe multi-year structural decliners)
RESEARCH_UNIVERSE_120: Tuple[str, ...] = (
    # Mega/Large Tech & Semis (incl. structural decliners INTC, PYPL, ZM, DOCU, SNAP)
    "AAPL", "MSFT", "NVDA", "AMD", "INTC", "MU", "QCOM", "TXN", "AMAT", "LRCX",
    "AVGO", "ORCL", "CRM", "ADBE", "CSCO", "IBM", "PYPL", "ZM", "DOCU", "SNAP",
    "SHOP", "ROKU", "U", "TWLO", "NET", "CRWD", "DDOG", "PANW", "PLTR", "NFLX",
    # Consumer Discretionary, Retail & Travel (incl. distressed/decliners PTON, VFC, M, KSS, AAL, CCL, NCLH, ETSY, CHWY, BYND)
    "AMZN", "TSLA", "HD", "LOW", "NKE", "SBUX", "MCD", "TGT", "WMT", "COST",
    "PTON", "VFC", "M", "KSS", "AAL", "DAL", "UAL", "CCL", "NCLH", "RCL",
    "ETSY", "CHWY", "BYND", "F", "GM", "RIVN", "LCID", "LULU", "EXPE", "ABNB",
    # Healthcare & Biotech (incl. structural breakdowns MRNA, NVAX, TDOC, WBA, BIIB)
    "UNH", "JNJ", "LLY", "PFE", "MRK", "ABBV", "BMY", "GILD", "AMGN", "BIIB",
    "MRNA", "NVAX", "TDOC", "WBA", "CVS", "ISRG", "DXCM", "ILMN", "REGN", "VRTX",
    # Financials & Fintech
    "JPM", "BAC", "WFC", "C", "GS", "MS", "SCHW", "BLK", "COF", "USB",
    "AIG", "MET", "SOFI", "COIN", "HOOD", "AFRM",
    # Energy, Materials, Clean Energy (incl. volatile/decliners PLUG, ENPH, FSLR)
    "XOM", "CVX", "COP", "SLB", "HAL", "OXY", "DVN", "EOG", "FCX", "NEM",
    "AA", "NUE", "PLUG", "ENPH", "FSLR",
    # Industrials, Defense, Telecom, Media (incl. BA, PARA, WBD, BABA)
    "BA", "CAT", "DE", "GE", "HON", "UPS", "FDX", "LMT", "RTX",
    "DIS", "PARA", "WBD", "T", "VZ", "BABA",
)


def load_research_panel(
    cache_path: Optional_str = None,
    start: str = "2015-01-01",
    end: str = "2026-01-01",
    force_refresh: bool = False,
) -> Tuple[List[str], Dict[str, Dict[str, Bar]], Dict[str, object]]:
    """Download or load cached daily OHLCV panel for SPY, 9 SPDR ETFs, and 120 US equities.

    Returns:
        (sorted_trading_dates, bars_by_date_then_symbol, metadata_dict)
    """
    if cache_path is None:
        base_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "data_cache"))
        os.makedirs(base_dir, exist_ok=True)
        cache_path = os.path.join(base_dir, "us_equity_panel_2015_2025.pkl")

    if os.path.exists(cache_path) and not force_refresh:
        with open(cache_path, "rb") as f:
            cached = pickle.load(f)
        return cached["dates"], cached["bars_by_date"], cached["meta"]

    all_tickers = sorted(set(["SPY"] + list(SECTOR_ETFS) + list(RESEARCH_UNIVERSE_120)))
    print(f"[data_loader] Downloading {len(all_tickers)} symbols from Yahoo Finance ({start} to {end})...")
    raw_df = yf.download(
        tickers=all_tickers,
        start=start,
        end=end,
        interval="1d",
        group_by="ticker",
        auto_adjust=False,
        progress=False,
        threads=True,
    )

    bars_by_date: Dict[str, Dict[str, Bar]] = {}
    loaded_symbols: List[str] = []
    failed_symbols: List[str] = []
    bar_counts: Dict[str, int] = {}

    for sym in all_tickers:
        try:
            if isinstance(raw_df.columns, pd.MultiIndex):
                if sym not in raw_df.columns.get_level_values(0):
                    failed_symbols.append(sym)
                    continue
                sdf = raw_df[sym].dropna(subset=["Open", "High", "Low", "Close", "Volume"])
            else:
                sdf = raw_df.dropna(subset=["Open", "High", "Low", "Close", "Volume"])
            if len(sdf) < 120:
                failed_symbols.append(sym)
                continue
            loaded_symbols.append(sym)
            bar_counts[sym] = len(sdf)
            for idx, (ts, row) in enumerate(sdf.iterrows()):
                o = float(row["Open"])
                h = float(row["High"])
                l = float(row["Low"])
                c = float(row["Close"])
                v = float(row["Volume"])
                if not (np.isfinite(o) and np.isfinite(h) and np.isfinite(l) and np.isfinite(c)):
                    continue
                if o <= 0.0 or h <= 0.0 or l <= 0.0 or c <= 0.0 or h < l:
                    continue
                d_str = pd.Timestamp(ts).strftime("%Y-%m-%d")
                if d_str not in bars_by_date:
                    bars_by_date[d_str] = {}
                bars_by_date[d_str][sym] = Bar(
                    date=d_str,
                    open=o,
                    high=h,
                    low=l,
                    close=c,
                    volume=max(0.0, v),
                    bar_index=idx,
                )
        except Exception:
            failed_symbols.append(sym)

    dates = sorted(d for d in bars_by_date.keys() if "SPY" in bars_by_date[d])
    bars_by_date = {d: bars_by_date[d] for d in dates}
    meta = {
        "source": "Yahoo Finance (yfinance, auto_adjust=False -> split-adjusted OHLC)",
        "start": dates[0] if dates else start,
        "end": dates[-1] if dates else end,
        "trading_days": len(dates),
        "requested_symbols": len(all_tickers),
        "loaded_symbols": len(loaded_symbols),
        "loaded_equities": len([s for s in loaded_symbols if s != "SPY" and s not in SECTOR_ETFS]),
        "failed_symbols": failed_symbols,
        "survivorship_note": (
            "Yahoo Finance excludes delisted tickers; local panel includes structural decliners "
            "but retains residual survivorship bias relative to QuantConnect Morningstar universe."
        ),
    }

    os.makedirs(os.path.dirname(cache_path), exist_ok=True)
    with open(cache_path, "wb") as f:
        pickle.dump({"dates": dates, "bars_by_date": bars_by_date, "meta": meta}, f)
    print(f"[data_loader] Loaded {meta['loaded_symbols']}/{meta['requested_symbols']} symbols across {len(dates)} days.")
    return dates, bars_by_date, meta


Optional_str = str | None
