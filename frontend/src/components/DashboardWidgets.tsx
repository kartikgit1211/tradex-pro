import type { AccountItem, Instrument, L2BookSnapshot, SimulationStatus } from "../types/api";

interface DashboardWidgetsProps {
  instrument: Instrument | undefined;
  book: L2BookSnapshot | undefined;
  accounts: AccountItem[];
  simStatus: SimulationStatus | undefined;
}

export function DashboardWidgets({
  instrument,
  book,
  accounts,
  simStatus,
}: DashboardWidgetsProps) {
  const bestBid = book?.bids[0]?.price ?? "—";
  const bestAsk = book?.asks[0]?.price ?? "—";
  const spread =
    book?.bids[0] && book?.asks[0]
      ? (Number(book.asks[0].price) - Number(book.bids[0].price)).toFixed(2)
      : "—";

  const inrAcct = accounts.find((a) => a.currency === "INR");
  const usdAcct = accounts.find((a) => a.currency === "USD");

  return (
    <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4 text-xs">
      <div className="rounded-md border border-slate-800 bg-slate-900 p-2.5">
        <div className="flex items-center justify-between text-[10px] uppercase text-slate-400">
          <span>
            {instrument?.symbol ?? "AAPL"} ({instrument?.exchange_code ?? "NASDAQ"})
          </span>
          <span className="rounded border border-cyan-800/70 bg-cyan-950/60 px-1 text-[9px] text-cyan-300">
            {book?.data_source ?? "SIMULATED"}
          </span>
        </div>
        <div className="mt-1 flex items-baseline justify-between font-mono-num">
          <span className="text-base font-bold text-slate-100">
            {book?.last_trade_price ?? bestBid} {instrument?.currency ?? "USD"}
          </span>
          <span className="text-[11px] text-slate-400">Spread {spread}</span>
        </div>
        <div className="mt-0.5 flex justify-between font-mono-num text-[11px]">
          <span className="text-emerald-400">Bid {bestBid}</span>
          <span className="text-red-400">Ask {bestAsk}</span>
        </div>
      </div>

      <div className="rounded-md border border-slate-800 bg-slate-900 p-2.5">
        <div className="text-[10px] uppercase text-slate-400">India Account (INR)</div>
        <div className="mt-1 font-mono-num text-base font-bold text-slate-100">
          ₹{inrAcct ? Number(inrAcct.equity).toLocaleString() : "—"}
        </div>
        <div className="mt-0.5 font-mono-num text-[11px] text-slate-400">
          BP: ₹{inrAcct ? Number(inrAcct.buying_power).toLocaleString() : "—"} · PnL:{" "}
          {inrAcct?.total_realized_pnl ?? "0"}
        </div>
      </div>

      <div className="rounded-md border border-slate-800 bg-slate-900 p-2.5">
        <div className="text-[10px] uppercase text-slate-400">US Account (USD)</div>
        <div className="mt-1 font-mono-num text-base font-bold text-slate-100">
          ${usdAcct ? Number(usdAcct.equity).toLocaleString() : "—"}
        </div>
        <div className="mt-0.5 font-mono-num text-[11px] text-slate-400">
          BP: ${usdAcct ? Number(usdAcct.buying_power).toLocaleString() : "—"} · PnL:{" "}
          {usdAcct?.total_realized_pnl ?? "0"}
        </div>
      </div>

      <div className="rounded-md border border-slate-800 bg-slate-900 p-2.5">
        <div className="flex items-center justify-between text-[10px] uppercase text-slate-400">
          <span>Market Regime</span>
          <span className="rounded bg-slate-800 px-1 text-[9px] text-slate-300">
            Seed {simStatus?.seed ?? 42}
          </span>
        </div>
        <div className="mt-1 font-mono-num text-base font-bold text-cyan-300">
          {simStatus?.regime ?? "NORMAL"}
        </div>
        <div className="mt-0.5 font-mono-num text-[11px] text-slate-400">
          Scenario: {simStatus?.scenario ?? "NORMAL"} · Step {simStatus?.step_count ?? 0}
        </div>
      </div>
    </div>
  );
}
