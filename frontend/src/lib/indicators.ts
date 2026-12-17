import type { CandleItem } from "../types/api";

export interface IndicatorPoint {
  time: number;
  value: number;
}

export function computeEMA(candles: CandleItem[], period: number): IndicatorPoint[] {
  if (candles.length === 0) return [];
  const k = 2 / (period + 1);
  let ema = Number(candles[0].close);
  return candles.map((c, idx) => {
    const close = Number(c.close);
    ema = idx === 0 ? close : close * k + ema * (1 - k);
    return {
      time: Math.floor(new Date(c.timestamp).getTime() / 1000),
      value: Number(ema.toFixed(4)),
    };
  });
}

export function computeVWAP(candles: CandleItem[]): IndicatorPoint[] {
  let cumPV = 0;
  let cumV = 0;
  return candles.map((c) => {
    const typical = (Number(c.high) + Number(c.low) + Number(c.close)) / 3;
    const vol = Math.max(0.0001, Number(c.volume));
    cumPV += typical * vol;
    cumV += vol;
    return {
      time: Math.floor(new Date(c.timestamp).getTime() / 1000),
      value: Number((cumPV / cumV).toFixed(4)),
    };
  });
}

export function computeBollinger(
  candles: CandleItem[],
  period = 20,
  numStd = 2
): { upper: IndicatorPoint[]; middle: IndicatorPoint[]; lower: IndicatorPoint[] } {
  const upper: IndicatorPoint[] = [];
  const middle: IndicatorPoint[] = [];
  const lower: IndicatorPoint[] = [];
  const closes = candles.map((c) => Number(c.close));

  for (let i = period - 1; i < candles.length; i++) {
    const slice = closes.slice(i - period + 1, i + 1);
    const mean = slice.reduce((a, b) => a + b, 0) / period;
    const variance = slice.reduce((a, b) => a + (b - mean) ** 2, 0) / period;
    const std = Math.sqrt(variance);
    const time = Math.floor(new Date(candles[i].timestamp).getTime() / 1000);
    upper.push({ time, value: Number((mean + numStd * std).toFixed(4)) });
    middle.push({ time, value: Number(mean.toFixed(4)) });
    lower.push({ time, value: Number((mean - numStd * std).toFixed(4)) });
  }
  return { upper, middle, lower };
}

export function computeRSI(candles: CandleItem[], period = 14): IndicatorPoint[] {
  if (candles.length <= period) return [];
  const closes = candles.map((c) => Number(c.close));
  let avgGain = 0;
  let avgLoss = 0;
  for (let i = 1; i <= period; i++) {
    const diff = closes[i] - closes[i - 1];
    if (diff >= 0) avgGain += diff;
    else avgLoss += Math.abs(diff);
  }
  avgGain /= period;
  avgLoss /= period;

  const out: IndicatorPoint[] = [];
  for (let i = period; i < candles.length; i++) {
    if (i > period) {
      const diff = closes[i] - closes[i - 1];
      const gain = diff > 0 ? diff : 0;
      const loss = diff < 0 ? Math.abs(diff) : 0;
      avgGain = (avgGain * (period - 1) + gain) / period;
      avgLoss = (avgLoss * (period - 1) + loss) / period;
    }
    const rs = avgLoss === 0 ? 100 : avgGain / avgLoss;
    const rsi = avgLoss === 0 ? 100 : 100 - 100 / (1 + rs);
    out.push({
      time: Math.floor(new Date(candles[i].timestamp).getTime() / 1000),
      value: Number(rsi.toFixed(2)),
    });
  }
  return out;
}
