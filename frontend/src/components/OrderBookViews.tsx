import { useEffect, useMemo, useState } from "react";
import type { L2BookSnapshot, L3BookSnapshot } from "../types/api";
import { OrderBookLadder } from "./OrderBookLadder";
import { Panel } from "./ui/Panel";

export type BookViewMode = "L1" | "L2" | "L3" | "DEPTH" | "HEATMAP";

interface OrderBookViewsProps {
  bookL2: L2BookSnapshot | undefined;
  bookL3: L3BookSnapshot | undefined;
  isLoadingL2: boolean;
  isLoadingL3: boolean;
  errorL2: string | null;
  errorL3: string | null;
}

interface HeatmapFrame {
  seq: number;
  levels: Map<string, { bidQty: number; askQty: number }>;
}

export function OrderBookViews({
  bookL2,
  bookL3,
  isLoadingL2,
  isLoadingL3,
  errorL2,
  errorL3,
}: OrderBookViewsProps) {
  const [mode, setMode] = useState<BookViewMode>("L2");
  const [history, setHistory] = useState<{ symbol: string; frames: HeatmapFrame[] }>({
    symbol: "",
    frames: [],
  });

  // Record incoming L2 snapshots into rolling heatmap buffer (reset cleanly on symbol switch)
  useEffect(() => {
    if (!bookL2) return;
    setHistory((prev) => {
      const baseFrames = prev.symbol === bookL2.symbol ? prev.frames : [];
      if (baseFrames.some((f) => f.seq === bookL2.sequence_number)) {
        return prev.symbol === bookL2.symbol ? prev : { symbol: bookL2.symbol, frames: [] };
      }
      const levels = new Map<string, { bidQty: number; askQty: number }>();
      for (const b of bookL2.bids.slice(0, 8)) {
        levels.set(b.price, { bidQty: Number(b.qty), askQty: 0 });
      }
      for (const a of bookL2.asks.slice(0, 8)) {
        const cur = levels.get(a.price) ?? { bidQty: 0, askQty: 0 };
        cur.askQty = Number(a.qty);
        levels.set(a.price, cur);
      }
      const next = [...baseFrames, { seq: bookL2.sequence_number, levels }].slice(-12);
      return { symbol: bookL2.symbol, frames: next };
    });
  }, [bookL2]);

  const depthCurves = useMemo(() => {
    if (!bookL2) return { bidPts: "", askPts: "", maxCum: 1, minP: 0, maxP: 1 };
    const bidsDesc = [...bookL2.bids].slice(0, 12);
    const asksAsc = [...bookL2.asks].slice(0, 12);
    const bidPrices = bidsDesc.map((b) => Number(b.price));
    const askPrices = asksAsc.map((a) => Number(a.price));
    const allPrices = [...bidPrices, ...askPrices];
    const minP = allPrices.length ? Math.min(...allPrices) : 0;
    const maxP = allPrices.length ? Math.max(...allPrices) : 1;
    const span = Math.max(0.01, maxP - minP);

    let cumB = 0;
    const bidPairs = bidsDesc.map((b) => {
      cumB += Number(b.qty);
      return { price: Number(b.price), cum: cumB };
    });
    let cumA = 0;
    const askPairs = asksAsc.map((a) => {
      cumA += Number(a.qty);
      return { price: Number(a.price), cum: cumA };
    });
    const maxCum = Math.max(1, cumB, cumA);

    const w = 300;
    const h = 150;
    const toX = (p: number) => ((p - minP) / span) * (w - 16) + 8;
    const toY = (c: number) => h - 12 - (c / maxCum) * (h - 24);

    const bidCoords = bidPairs.map((pt) => `${toX(pt.price).toFixed(1)},${toY(pt.cum).toFixed(1)}`);
    const askCoords = askPairs.map((pt) => `${toX(pt.price).toFixed(1)},${toY(pt.cum).toFixed(1)}`);

    const bidPts =
      bidPairs.length > 0
        ? `${toX(bidPairs[0].price).toFixed(1)},${h - 12} ${bidCoords.join(" ")} ${toX(bidPairs[bidPairs.length - 1].price).toFixed(1)},${h - 12}`
        : "";
    const askPts =
      askPairs.length > 0
        ? `${toX(askPairs[0].price).toFixed(1)},${h - 12} ${askCoords.join(" ")} ${toX(askPairs[askPairs.length - 1].price).toFixed(1)},${h - 12}`
        : "";

    return { bidPts, askPts, maxCum, minP, maxP };
  }, [bookL2]);

  const heatmapPrices = useMemo(() => {
    const pset = new Set<string>();
    for (const f of history.frames) {
      for (const p of f.levels.keys()) pset.add(p);
    }
    return [...pset].sort((a, b) => Number(b) - Number(a)).slice(0, 14);
  }, [history.frames]);

  const modeTabs: { id: BookViewMode; label: string }[] = [
    { id: "L1", label: "L1" },
    { id: "L2", label: "L2" },
    { id: "L3", label: "L3" },
    { id: "DEPTH", label: "Depth" },
    { id: "HEATMAP", label: "Heatmap" },
  ];

  const switcher = (
    <div className="mb-2 flex items-center gap-1 rounded border border-slate-800 bg-slate-950 p-1">
      {modeTabs.map((t) => (
        <button
          key={t.id}
          type="button"
          onClick={() => setMode(t.id)}
          className={`flex-1 rounded px-1.5 py-0.5 text-[10px] font-semibold transition ${
            mode === t.id ? "bg-cyan-600 text-white" : "text-slate-400 hover:text-slate-200"
          }`}
        >
          {t.label}
        </button>
      ))}
    </div>
  );

  if (mode === "L2") {
    return (
      <div className="space-y-1">
        {switcher}
        <OrderBookLadder book={bookL2} isLoading={isLoadingL2} error={errorL2} />
      </div>
    );
  }

  if (mode === "L1") {
    const bestBid = bookL2?.bids[0];
    const bestAsk = bookL2?.asks[0];
    const bQty = bestBid ? Number(bestBid.qty) : 0;
    const aQty = bestAsk ? Number(bestAsk.qty) : 0;
    const bidPct = bQty + aQty > 0 ? (bQty / (bQty + aQty)) * 100 : 50;
    const spread =
      bestBid && bestAsk ? (Number(bestAsk.price) - Number(bestBid.price)).toFixed(2) : "—";
    const mid =
      bestBid && bestAsk
        ? ((Number(bestAsk.price) + Number(bestBid.price)) / 2).toFixed(2)
        : "—";

    return (
      <div className="space-y-1">
        {switcher}
        <Panel
          title={`L1 Top of Book${bookL2 ? ` · ${bookL2.symbol}` : ""}`}
          badge={bookL2?.data_source ?? "SIMULATED"}
          isLoading={isLoadingL2}
          error={errorL2}
          isEmpty={!bookL2}
          emptyText="No L1 quote yet."
        >
          <div className="space-y-3 text-xs font-mono-num">
            <div className="grid grid-cols-2 gap-2">
              <div className="rounded border border-emerald-900/60 bg-emerald-950/30 p-2">
                <div className="text-[10px] uppercase text-slate-400">Best Bid</div>
                <div className="text-base font-bold text-emerald-400">
                  {bestBid?.price ?? "—"}
                </div>
                <div className="text-[11px] text-slate-300">Size: {bestBid?.qty ?? "0"}</div>
              </div>
              <div className="rounded border border-red-900/60 bg-red-950/30 p-2 text-right">
                <div className="text-[10px] uppercase text-slate-400">Best Ask</div>
                <div className="text-base font-bold text-red-400">{bestAsk?.price ?? "—"}</div>
                <div className="text-[11px] text-slate-300">Size: {bestAsk?.qty ?? "0"}</div>
              </div>
            </div>
            <div className="grid grid-cols-3 gap-2 rounded bg-slate-950 p-2 text-center border border-slate-800">
              <div>
                <div className="text-[10px] text-slate-400">Mid</div>
                <div className="font-semibold text-slate-100">{mid}</div>
              </div>
              <div>
                <div className="text-[10px] text-slate-400">Spread</div>
                <div className="font-semibold text-slate-100">{spread}</div>
              </div>
              <div>
                <div className="text-[10px] text-slate-400">Last Trade</div>
                <div className="font-semibold text-cyan-300">
                  {bookL2?.last_trade_price ?? "—"}
                </div>
              </div>
            </div>
            <div>
              <div className="mb-1 flex justify-between text-[10px] text-slate-400">
                <span>Bid Imbalance ({bidPct.toFixed(0)}%)</span>
                <span>Ask ({(100 - bidPct).toFixed(0)}%)</span>
              </div>
              <div className="flex h-2 overflow-hidden rounded bg-red-500/40">
                <div className="bg-emerald-500" style={{ width: `${bidPct}%` }} />
              </div>
            </div>
          </div>
        </Panel>
      </div>
    );
  }

  if (mode === "L3") {
    return (
      <div className="space-y-1">
        {switcher}
        <Panel
          title={`L3 Order Queue${bookL3 ? ` · ${bookL3.symbol}` : ""}`}
          badge={bookL3?.data_source ?? "SIMULATED"}
          isLoading={isLoadingL3}
          error={errorL3}
          isEmpty={!bookL3 || (bookL3.bids.length === 0 && bookL3.asks.length === 0)}
          emptyText="No resting individual orders."
        >
          <div className="max-h-[420px] space-y-2 overflow-y-auto text-[11px] font-mono-num">
            <div className="text-[10px] uppercase text-red-400">Asks (FIFO Queue)</div>
            <table className="w-full text-left">
              <thead>
                <tr className="border-b border-slate-800 text-[10px] text-slate-500">
                  <th>Order</th>
                  <th>Participant</th>
                  <th className="text-right">Price</th>
                  <th className="text-right">Qty</th>
                </tr>
              </thead>
              <tbody>
                {(bookL3?.asks ?? []).slice(0, 10).map((o) => (
                  <tr key={o.order_id} className="border-b border-slate-900">
                    <td className="py-0.5 text-slate-300">{o.order_id.slice(0, 10)}</td>
                    <td className="py-0.5 text-slate-400">{o.participant_id}</td>
                    <td className="py-0.5 text-right text-red-400">{o.price}</td>
                    <td className="py-0.5 text-right text-slate-200">{o.visible_qty}</td>
                  </tr>
                ))}
              </tbody>
            </table>

            <div className="text-[10px] uppercase text-emerald-400">Bids (FIFO Queue)</div>
            <table className="w-full text-left">
              <thead>
                <tr className="border-b border-slate-800 text-[10px] text-slate-500">
                  <th>Order</th>
                  <th>Participant</th>
                  <th className="text-right">Price</th>
                  <th className="text-right">Qty</th>
                </tr>
              </thead>
              <tbody>
                {(bookL3?.bids ?? []).slice(0, 10).map((o) => (
                  <tr key={o.order_id} className="border-b border-slate-900">
                    <td className="py-0.5 text-slate-300">{o.order_id.slice(0, 10)}</td>
                    <td className="py-0.5 text-slate-400">{o.participant_id}</td>
                    <td className="py-0.5 text-right text-emerald-400">{o.price}</td>
                    <td className="py-0.5 text-right text-slate-200">{o.visible_qty}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Panel>
      </div>
    );
  }

  if (mode === "DEPTH") {
    return (
      <div className="space-y-1">
        {switcher}
        <Panel
          title={`Cumulative Depth Curve${bookL2 ? ` · ${bookL2.symbol}` : ""}`}
          badge={bookL2?.data_source ?? "SIMULATED"}
          isLoading={isLoadingL2}
          error={errorL2}
          isEmpty={!bookL2 || (bookL2.bids.length === 0 && bookL2.asks.length === 0)}
          emptyText="No depth levels available."
        >
          <div className="space-y-2">
            <svg viewBox="0 0 300 150" className="w-full rounded border border-slate-800 bg-slate-950">
              {depthCurves.bidPts ? (
                <polygon
                  points={depthCurves.bidPts}
                  fill="rgba(16, 185, 129, 0.28)"
                  stroke="#10b981"
                  strokeWidth="1.5"
                />
              ) : null}
              {depthCurves.askPts ? (
                <polygon
                  points={depthCurves.askPts}
                  fill="rgba(239, 68, 68, 0.28)"
                  stroke="#ef4444"
                  strokeWidth="1.5"
                />
              ) : null}
            </svg>
            <div className="flex justify-between text-[10px] font-mono-num text-slate-400">
              <span>Low Bid: {depthCurves.minP.toFixed(2)}</span>
              <span>Max Cum Qty: {depthCurves.maxCum.toFixed(0)}</span>
              <span>High Ask: {depthCurves.maxP.toFixed(2)}</span>
            </div>
          </div>
        </Panel>
      </div>
    );
  }

  // HEATMAP view
  let maxHeatQty = 1;
  for (const f of history.frames) {
    for (const v of f.levels.values()) {
      maxHeatQty = Math.max(maxHeatQty, v.bidQty, v.askQty);
    }
  }

  return (
    <div className="space-y-1">
      {switcher}
      <Panel
        title={`Order Book Heatmap${bookL2 ? ` · ${bookL2.symbol}` : ""}`}
        badge={bookL2?.data_source ?? "SIMULATED"}
        isLoading={isLoadingL2}
        error={errorL2}
        isEmpty={heatmapPrices.length === 0}
        emptyText="Waiting for book snapshots to populate heatmap."
      >
        <div className="space-y-1 text-[10px] font-mono-num">
          <div className="text-slate-400">
            Last {history.frames.length} sequence snapshots (Emerald=Bid, Red=Ask intensity)
          </div>
          <div className="space-y-0.5">
            {heatmapPrices.map((px) => (
              <div key={px} className="flex items-center gap-1">
                <span className="w-14 shrink-0 text-right text-slate-300">{px}</span>
                <div className="grid flex-1 grid-cols-12 gap-0.5">
                  {history.frames.map((frame) => {
                    const cell = frame.levels.get(px);
                    const b = cell?.bidQty ?? 0;
                    const a = cell?.askQty ?? 0;
                    const alpha = Math.min(0.95, Math.max(0.08, Math.max(b, a) / maxHeatQty));
                    const bg =
                      b > 0
                        ? `rgba(16, 185, 129, ${alpha.toFixed(2)})`
                        : a > 0
                          ? `rgba(239, 68, 68, ${alpha.toFixed(2)})`
                          : "rgba(15, 23, 42, 0.7)";
                    return (
                      <div
                        key={`${px}-${frame.seq}`}
                        title={`Seq #${frame.seq} @ ${px}: Bid ${b} / Ask ${a}`}
                        className="h-3.5 rounded-xs border border-slate-900"
                        style={{ backgroundColor: bg }}
                      />
                    );
                  })}
                </div>
              </div>
            ))}
          </div>
        </div>
      </Panel>
    </div>
  );
}
