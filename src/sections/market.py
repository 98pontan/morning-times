"""Market data for the economy section. Swap YFinanceMarketData for another provider if needed."""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Quote:
    symbol: str
    price: float
    previous_close: float
    currency: str = ""
    # Trading day of `price`. On weekends and holidays it is the last trading day, so a move is
    # alerted once, not again every day until the market reopens.
    as_of: date | None = None

    @property
    def change_pct(self) -> float:
        return (self.price - self.previous_close) / self.previous_close * 100 if self.previous_close else 0.0


@dataclass(frozen=True)
class Bar:
    """One price point: a day's close (daily data) or a few minutes' close (intraday)."""
    t: datetime
    close: float
    volume: float = 0.0


class MarketData(ABC):
    @abstractmethod
    def quote(self, symbol: str) -> Quote | None: ...

    @abstractmethod
    def next_earnings_date(self, symbol: str) -> date | None: ...

    def history(self, symbols: list[str], period: str = "2y", interval: str = "1d") -> dict[str, list[Bar]]:
        """Price history per symbol, oldest first. Symbols without data are left out."""
        return {}

    def currency(self, symbol: str) -> str:
        return ""

    def analyst_view(self, symbol: str) -> dict:
        """What analysts expect: consensus, price targets, estimates for the coming report. {} if unknown."""
        return {}


class YFinanceMarketData(MarketData):
    """Yahoo Finance via yfinance. Unofficial, free, delayed ~15 min; good enough for alerts."""

    def quote(self, symbol: str) -> Quote | None:
        import yfinance as yf

        history = yf.Ticker(symbol).history(period="5d", interval="1d", auto_adjust=False)
        closes = history["Close"].dropna() if "Close" in history else []
        if len(closes) < 2:
            log.warning("Not enough price data for %s", symbol)
            return None
        currency = ""
        try:
            currency = yf.Ticker(symbol).fast_info.get("currency", "") or ""
        except Exception:
            pass
        return Quote(symbol, float(closes.iloc[-1]), float(closes.iloc[-2]), currency, as_of=closes.index[-1].date())

    def next_earnings_date(self, symbol: str) -> date | None:
        import yfinance as yf

        try:
            calendar = yf.Ticker(symbol).calendar or {}
        except Exception:
            log.warning("No earnings calendar for %s", symbol, exc_info=True)
            return None
        dates = calendar.get("Earnings Date") or []
        # Right after a report Yahoo still lists it, so drop dates that have passed.
        days = (d.date() if isinstance(d, datetime) else d for d in dates if d)
        upcoming = sorted(d for d in days if d >= date.today())
        return upcoming[0] if upcoming else None

    def history(self, symbols: list[str], period: str = "2y", interval: str = "1d") -> dict[str, list[Bar]]:
        import yfinance as yf

        if not symbols:
            return {}
        # One request for all symbols; group_by="ticker" gives a (symbol, field) column index.
        frame = yf.download(symbols, period=period, interval=interval, auto_adjust=False,
                            progress=False, group_by="ticker", threads=True)
        result: dict[str, list[Bar]] = {}
        for symbol in symbols:
            if symbol not in frame.columns.get_level_values(0):
                continue
            rows = frame[symbol].dropna(subset=["Close"])
            bars = [
                Bar(t=ts.to_pydatetime(), close=float(row["Close"]),
                    volume=float(row["Volume"]) if row["Volume"] == row["Volume"] else 0.0)  # NaN check
                for ts, row in rows.iterrows()
            ]
            if bars:
                result[symbol] = bars
        return result

    def currency(self, symbol: str) -> str:
        import yfinance as yf

        try:
            return yf.Ticker(symbol).fast_info.get("currency", "") or ""
        except Exception:
            return ""

    def analyst_view(self, symbol: str) -> dict:
        """Analyst data from Yahoo. Swedish small caps often lack parts of it; each part is optional."""
        import yfinance as yf

        ticker = yf.Ticker(symbol)
        view: dict = {}

        def part(name: str, load: Callable[[], object]) -> None:
            try:
                value = load()
            except Exception as exc:
                log.info("No %s for %s (%s)", name, symbol, exc)
                return
            if value not in (None, {}, []):
                view[name] = value

        def info() -> dict:
            data = ticker.info or {}
            keys = ("longName", "sector", "industry", "currency", "currentPrice", "recommendationKey",
                    "recommendationMean", "numberOfAnalystOpinions", "targetMeanPrice", "targetMedianPrice",
                    "targetHighPrice", "targetLowPrice", "forwardPE", "trailingPE", "marketCap")
            return {k: data[k] for k in keys if data.get(k) not in (None, "none")}

        def coming_quarter(frame) -> dict:
            if frame is None or frame.empty or "0q" not in frame.index:
                return {}
            return {k: _plain(v) for k, v in frame.loc["0q"].items() if v == v}  # v == v drops NaN

        def recommendations() -> dict:
            frame = ticker.recommendations_summary
            if frame is None or frame.empty:
                return {}
            now = frame.iloc[0].to_dict()
            ago = frame.iloc[-1].to_dict() if len(frame) > 1 else None
            counts = lambda row: {k: int(row[k]) for k in ("strongBuy", "buy", "hold", "sell", "strongSell") if k in row}
            return {"now": counts(now), **({f"{ago['period']}": counts(ago)} if ago else {})}

        def rating_changes() -> list[dict]:
            frame = ticker.upgrades_downgrades
            if frame is None or frame.empty:
                return []
            recent = frame[frame.index >= frame.index.max() - timedelta(days=120)].head(8)
            return [{"date": ts.date().isoformat(), **{k: _plain(v) for k, v in row.items() if v == v and v != ""}}
                    for ts, row in recent.iterrows()]

        def history() -> list[dict]:
            frame = ticker.earnings_history
            if frame is None or frame.empty:
                return []
            return [{"quarter_end": ts.date().isoformat(), "eps_actual": _plain(row.get("epsActual")),
                     "eps_estimate": _plain(row.get("epsEstimate")),
                     "surprise_pct": round(float(row["surprisePercent"]) * 100, 1)
                     if row.get("surprisePercent") == row.get("surprisePercent") else None}
                    for ts, row in frame.tail(4).iterrows()]

        part("company", info)
        part("eps_estimate_coming_quarter", lambda: coming_quarter(ticker.earnings_estimate))
        part("revenue_estimate_coming_quarter", lambda: coming_quarter(ticker.revenue_estimate))
        part("recommendations", recommendations)
        part("recent_rating_changes", rating_changes)
        part("earnings_history", history)
        return view


def _plain(value):
    """numpy/pandas scalars to plain Python, so the data can be sent as JSON."""
    if value is None:
        return None
    if hasattr(value, "item"):
        value = value.item()
    return round(value, 4) if isinstance(value, float) else value
