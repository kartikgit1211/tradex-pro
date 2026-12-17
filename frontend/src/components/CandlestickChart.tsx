import { useEffect, useMemo, useRef, useState } from "react";
import { createChart, ColorType, type CandlestickData, type Time } from "lightweight-charts";
import { computeBollinger, computeEMA, computeRSI, computeVWAP } from "../lib/indicators";
import type { CandleItem } from "../types/api";
import { Panel } from "./ui/Panel";

interface CandlestickChartProps {
  symbol: string;
  currency: string;
  candles: CandleItem[];
  isLoading: boolean;
  error: string | null;
}

export function CandlestickChart({
  symbol,
  currency,
  candles,
  isLoading,
  error,
}: CandlestickChartProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const rsiRef = useRef<HTMLDivElement | null>(null);

  const [showVwap, setShowVwap] = useState(true);
  const [showEma, setShowEma] = useState(true);
  const [showBoll, setShowBoll] = useState(false);
  const [showRsi, setShowRsi] = useState(true);

  // Deduplicate ascending candles cleanly for lightweight-charts
  const orderedCandles = useMemo(() => {
    const map = new Map<number, CandleItem>();
    for (const c of candles) {
      const t = Math.floor(new Date(c.timestamp).getTime() / 1000);
      map.set(t, c);
    }
    return [...map.entries()]
      .sort((a, b) => a[0] - b[0])
      .map(([, c]) => c);
  }, [candles]);

  useEffect(() => {
    const el = containerRef.current;
    if (!el || orderedCandles.length === 0) return;

    const chart = createChart(el, {
      layout: {
        background: { type: ColorType.Solid, color: "#0b1220" },
        textColor: "#94a3b8",
      },
      grid: {
        vertLines: { color: "#1e293b" },
        horzLines: { color: "#1e293b" },
      },
      width: el.clientWidth,
      height: showRsi ? 240 : 300,
      timeScale: {
        timeVisible: true,
        secondsVisible: false,
        borderColor: "#1e293b",
      },
      rightPriceScale: { borderColor: "#1e293b" },
    });

    const series = chart.addCandlestickSeries({
      upColor: "#10b981",
      downColor: "#ef4444",
      borderVisible: false,
      wickUpColor: "#10b981",
      wickDownColor: "#ef4444",
    });

    const data: CandlestickData<Time>[] = orderedCandles.map((c) => ({
      time: Math.floor(new Date(c.timestamp).getTime() / 1000) as Time,
      open: Number(c.open),
      high: Number(c.high),
      low: Number(c.low),
      close: Number(c.close),
    }));
    series.setData(data);

    if (showVwap) {
      const vwapS = chart.addLineSeries({
        color: "#f59e0b",
        lineWidth: 1,
        title: "VWAP",
      });
      vwapS.setData(computeVWAP(orderedCandles).map((p) => ({ time: p.time as Time, value: p.value })));
    }

    if (showEma) {
      const ema12 = chart.addLineSeries({ color: "#38bdf8", lineWidth: 1, title: "EMA12" });
      ema12.setData(
        computeEMA(orderedCandles, 12).map((p) => ({ time: p.time as Time, value: p.value }))
      );
      const ema26 = chart.addLineSeries({ color: "#a855f7", lineWidth: 1, title: "EMA26" });
      ema26.setData(
        computeEMA(orderedCandles, 26).map((p) => ({ time: p.time as Time, value: p.value }))
      );
    }

    if (showBoll) {
      const boll = computeBollinger(orderedCandles, 20, 2);
      const upS = chart.addLineSeries({ color: "#64748b", lineWidth: 1, lineStyle: 2, title: "BB+" });
      const loS = chart.addLineSeries({ color: "#64748b", lineWidth: 1, lineStyle: 2, title: "BB-" });
      upS.setData(boll.upper.map((p) => ({ time: p.time as Time, value: p.value })));
      loS.setData(boll.lower.map((p) => ({ time: p.time as Time, value: p.value })));
    }

    chart.timeScale().fitContent();

    let rsiChart: ReturnType<typeof createChart> | null = null;
    if (showRsi && rsiRef.current) {
      const rsiPoints = computeRSI(orderedCandles, 14);
      rsiChart = createChart(rsiRef.current, {
        layout: {
          background: { type: ColorType.Solid, color: "#0b1220" },
          textColor: "#94a3b8",
        },
        grid: { vertLines: { color: "#1e293b" }, horzLines: { color: "#1e293b" } },
        width: rsiRef.current.clientWidth,
        height: 92,
        timeScale: { timeVisible: true, secondsVisible: false, borderColor: "#1e293b" },
        rightPriceScale: { borderColor: "#1e293b" },
      });
      const rsiSeries = rsiChart.addLineSeries({ color: "#22d3ee", lineWidth: 1, title: "RSI14" });
      rsiSeries.setData(rsiPoints.map((p) => ({ time: p.time as Time, value: p.value })));
      rsiChart.timeScale().fitContent();
    }

    const ro = new ResizeObserver(() => {
      if (containerRef.current) {
        chart.applyOptions({ width: containerRef.current.clientWidth });
      }
      if (rsiChart && rsiRef.current) {
        rsiChart.applyOptions({ width: rsiRef.current.clientWidth });
      }
    });
    ro.observe(el);

    return () => {
      ro.disconnect();
      chart.remove();
      if (rsiChart) rsiChart.remove();
    };
  }, [orderedCandles, symbol, showVwap, showEma, showBoll, showRsi]);

  const dataLabel = candles[0]?.data_source ?? "SYNTHETIC";

  const toggleBtn = (label: string, active: boolean, onClick: () => void, accent: string) => (
    <button
      type="button"
      onClick={onClick}
      className={`rounded border px-1.5 py-0.5 text-[10px] font-medium transition ${
        active
          ? `${accent} bg-slate-800`
          : "border-slate-800 bg-slate-950 text-slate-500 hover:text-slate-300"
      }`}
    >
      {label}
    </button>
  );

  return (
    <Panel
      title={`${symbol} · 1m Chart (${currency})`}
      badge={dataLabel}
      rightSlot={
        <div className="flex flex-wrap items-center gap-1">
          {toggleBtn("VWAP", showVwap, () => setShowVwap((v) => !v), "border-amber-600/70 text-amber-300")}
          {toggleBtn("EMA 12/26", showEma, () => setShowEma((v) => !v), "border-sky-600/70 text-sky-300")}
          {toggleBtn("BB(20,2)", showBoll, () => setShowBoll((v) => !v), "border-slate-500 text-slate-200")}
          {toggleBtn("RSI(14)", showRsi, () => setShowRsi((v) => !v), "border-cyan-600/70 text-cyan-300")}
        </div>
      }
      isLoading={isLoading}
      error={error}
      isEmpty={candles.length === 0}
      emptyText="No candle history available for this symbol."
      className="min-h-[370px]"
    >
      <div className="space-y-1">
        <div ref={containerRef} className="w-full" />
        {showRsi ? (
          <div>
            <div className="mb-0.5 flex items-center justify-between text-[10px] text-slate-400">
              <span>RSI (14) Oscillator</span>
              <span className="font-mono-num">Thresholds: 30 / 70</span>
            </div>
            <div ref={rsiRef} className="w-full min-h-[92px]" />
          </div>
        ) : null}
      </div>
    </Panel>
  );
}
