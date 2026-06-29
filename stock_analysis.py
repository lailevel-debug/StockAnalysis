#!/usr/bin/env python3
"""A股股票走势分析工具 (A-share stock trend analyzer).

数据来源：腾讯财经公开行情接口（无需 API Key）。
功能：
  - 拉取实时行情与历史日线（前复权）
  - 计算 MA / MACD / RSI / 波动率 / 区间涨跌幅 / 最大回撤
  - 输出一份纯文本的走势分析报告

用法:
    python stock_analysis.py 600745
    python stock_analysis.py sh600745 --days 250
    python stock_analysis.py 000001 --days 120

注意: 本工具仅用于技术性数据分析与学习，不构成任何投资建议。
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.request
from dataclasses import dataclass
from typing import List, Optional

TENCENT_RT = "https://qt.gtimg.cn/q={code}"
TENCENT_KLINE = (
    "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
    "?param={code},day,,,{days},qfq"
)
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko)"


def normalize_code(raw: str) -> str:
    """把 600745 / sh600745 / 000001 等统一成带交易所前缀的代码。"""
    raw = raw.strip().lower()
    if raw.startswith(("sh", "sz", "bj")):
        return raw
    if raw.startswith(("60", "68", "11", "5", "9")):  # 沪市/科创/可转债/基金
        return "sh" + raw
    if raw.startswith(("00", "30", "12", "20", "15", "16")):  # 深市
        return "sz" + raw
    if raw.startswith(("83", "87", "43", "92")):  # 北交所
        return "bj" + raw
    return "sh" + raw


def _http_get(url: str, encoding: str = "utf-8") -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return resp.read().decode(encoding, errors="ignore")


@dataclass
class Quote:
    name: str
    price: float
    prev_close: float
    open_: float
    high: float
    low: float
    change_pct: float
    turnover_rate: float
    pe: float
    total_mv: float  # 总市值（亿元）
    time: str


@dataclass
class Bar:
    date: str
    open_: float
    close: float
    high: float
    low: float
    volume: float


def fetch_quote(code: str) -> Quote:
    text = _http_get(TENCENT_RT.format(code=code), encoding="gbk")
    payload = text.split('"', 1)[1].rsplit('"', 1)[0]
    f = payload.split("~")
    return Quote(
        name=f[1],
        price=float(f[3]),
        prev_close=float(f[4]),
        open_=float(f[5]),
        high=float(f[33]),
        low=float(f[34]),
        change_pct=float(f[32]),
        turnover_rate=float(f[38]) if f[38] else 0.0,
        pe=float(f[39]) if f[39] else 0.0,
        total_mv=float(f[45]) if f[45] else 0.0,
        time=f[30],
    )


def fetch_klines(code: str, days: int) -> List[Bar]:
    text = _http_get(TENCENT_KLINE.format(code=code, days=days))
    data = json.loads(text)["data"][code]
    rows = data.get("qfqday") or data.get("day") or []
    bars = []
    for r in rows:
        bars.append(
            Bar(
                date=r[0],
                open_=float(r[1]),
                close=float(r[2]),
                high=float(r[3]),
                low=float(r[4]),
                volume=float(r[5]),
            )
        )
    return bars


def sma(values: List[float], window: int) -> Optional[float]:
    if len(values) < window:
        return None
    return sum(values[-window:]) / window


def ema_series(values: List[float], window: int) -> List[float]:
    if not values:
        return []
    k = 2 / (window + 1)
    out = [values[0]]
    for v in values[1:]:
        out.append(v * k + out[-1] * (1 - k))
    return out


def macd(closes: List[float]):
    if len(closes) < 35:
        return None
    ema12 = ema_series(closes, 12)
    ema26 = ema_series(closes, 26)
    dif = [a - b for a, b in zip(ema12, ema26)]
    dea = ema_series(dif, 9)
    hist = [(d - e) * 2 for d, e in zip(dif, dea)]
    return dif[-1], dea[-1], hist[-1]


def rsi(closes: List[float], window: int = 14) -> Optional[float]:
    if len(closes) <= window:
        return None
    gains, losses = [], []
    for i in range(1, len(closes)):
        diff = closes[i] - closes[i - 1]
        gains.append(max(diff, 0))
        losses.append(max(-diff, 0))
    avg_gain = sum(gains[-window:]) / window
    avg_loss = sum(losses[-window:]) / window
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100 - 100 / (1 + rs)


def max_drawdown(closes: List[float]) -> float:
    peak = closes[0]
    mdd = 0.0
    for c in closes:
        peak = max(peak, c)
        mdd = min(mdd, c / peak - 1)
    return mdd * 100


def annualized_vol(closes: List[float]) -> Optional[float]:
    if len(closes) < 2:
        return None
    rets = [closes[i] / closes[i - 1] - 1 for i in range(1, len(closes))]
    n = len(rets)
    mean = sum(rets) / n
    var = sum((r - mean) ** 2 for r in rets) / (n - 1) if n > 1 else 0.0
    return (var ** 0.5) * (252 ** 0.5) * 100


def pct_change(closes: List[float], lookback: int) -> Optional[float]:
    if len(closes) <= lookback:
        return None
    return (closes[-1] / closes[-1 - lookback] - 1) * 100


def trend_label(price: float, ma20: Optional[float], ma60: Optional[float]) -> str:
    if ma20 is None or ma60 is None:
        return "数据不足，无法判断中长期趋势"
    if price > ma20 > ma60:
        return "多头排列：价格 > MA20 > MA60，中短期偏强"
    if price < ma20 < ma60:
        return "空头排列：价格 < MA20 < MA60，中短期偏弱"
    return "均线缠绕：方向不明，处于震荡/转折区间"


def build_report(code: str, days: int) -> str:
    quote = fetch_quote(code)
    bars = fetch_klines(code, days)
    if not bars:
        return f"未获取到 {code} 的历史数据。"

    closes = [b.close for b in bars]
    vols = [b.volume for b in bars]
    last = bars[-1]

    ma5, ma10, ma20, ma60 = (sma(closes, w) for w in (5, 10, 20, 60))
    macd_vals = macd(closes)
    rsi14 = rsi(closes, 14)
    mdd = max_drawdown(closes)
    vol = annualized_vol(closes[-min(len(closes), 60):])
    avg_vol5 = sum(vols[-5:]) / min(5, len(vols))
    avg_vol20 = sum(vols[-20:]) / min(20, len(vols))
    vol_ratio = (avg_vol5 / avg_vol20) if avg_vol20 else 0.0

    lines: List[str] = []
    w = lines.append
    w("=" * 60)
    w(f"  {quote.name} ({code.upper()})  走势分析报告")
    w(f"  数据区间: {bars[0].date} ~ {last.date} (共 {len(bars)} 个交易日)")
    w("=" * 60)
    w("")
    w("【最新行情】")
    w(f"  最新价      : {quote.price:.2f}   涨跌幅: {quote.change_pct:+.2f}%")
    w(f"  今开/昨收   : {quote.open_:.2f} / {quote.prev_close:.2f}")
    w(f"  最高/最低   : {quote.high:.2f} / {quote.low:.2f}")
    if quote.total_mv:
        w(f"  总市值      : {quote.total_mv:.2f} 亿元")
    if quote.turnover_rate:
        w(f"  换手率      : {quote.turnover_rate:.2f}%")
    w(f"  市盈率(TTM) : {quote.pe:.2f}" + ("  (亏损)" if quote.pe < 0 else ""))
    w("")
    w("【均线系统 (前复权)】")
    for name, val in (("MA5", ma5), ("MA10", ma10), ("MA20", ma20), ("MA60", ma60)):
        w(f"  {name:<5}: {val:.2f}" if val is not None else f"  {name:<5}: 数据不足")
    w(f"  趋势判断: {trend_label(quote.price, ma20, ma60)}")
    w("")
    w("【动量与波动】")
    for label, lb in (("近5日", 5), ("近20日", 20), ("近60日", 60)):
        chg = pct_change(closes, lb)
        w(f"  {label}涨跌幅 : {chg:+.2f}%" if chg is not None else f"  {label}涨跌幅 : 数据不足")
    if rsi14 is not None:
        zone = "超买" if rsi14 >= 70 else "超卖" if rsi14 <= 30 else "中性"
        w(f"  RSI(14)    : {rsi14:.1f}  ({zone})")
    if macd_vals:
        dif, dea, hist = macd_vals
        w(f"  MACD       : DIF={dif:.3f} DEA={dea:.3f} 柱={hist:+.3f} "
          f"({'金叉/红柱' if hist > 0 else '死叉/绿柱'})")
    if vol is not None:
        w(f"  年化波动率 : {vol:.1f}%  (近60日)")
    w(f"  区间最大回撤: {mdd:.1f}%")
    w(f"  量能(5/20日): 量比 {vol_ratio:.2f} "
      f"({'放量' if vol_ratio > 1.2 else '缩量' if vol_ratio < 0.8 else '平稳'})")
    w("")
    w("【免责声明】本报告基于公开行情数据自动生成，仅供技术分析参考，不构成任何投资建议。")
    w("=" * 60)
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="A股股票走势分析工具")
    parser.add_argument("code", help="股票代码，如 600745 或 sh600745")
    parser.add_argument("--days", type=int, default=120, help="历史日线数量 (默认120)")
    args = parser.parse_args(argv)

    code = normalize_code(args.code)
    try:
        print(build_report(code, args.days))
    except Exception as exc:  # noqa: BLE001
        print(f"分析失败: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
