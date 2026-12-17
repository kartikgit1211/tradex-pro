import type { L2BookSnapshot } from "../types/api";
import { useAuthStore } from "../store/useAuthStore";
import { Panel } from "./ui/Panel";

interface OrderBookLadderProps {
  book: L2BookSnapshot | undefined;
  isLoading: boolean;
  error: string | null;
}

export function OrderBookLadder({ book, isLoading, error }: OrderBookLadderProps) {
  const setTicketPrice = useAuthStore((s) => s.setTicketPrice);

  const asks = [...(book?.asks ?? [])].slice(0, 10).reverse();
  const bids = (book?.bids ?? []).slice(0, 10);
  const maxQty = Math.max(
    1,
    ...asks.map((a) => Number(a.qty)),
    ...bids.map((b) => Number(b.qty))
  );

  const bestBid = bids[0] ? Number(bids[0].price) : null;
  const bestAsk = book?.asks[0] ? Number(book.asks[0].price) : null;
  const spread = bestBid !== null && bestAsk !== null ? (bestAsk - bestBid).toFixed(2) : "—";

  return (
    <Panel
      title={`Order Book${book ? ` · ${book.symbol}` : ""}`}
      badge={book?.data_source ?? "SIMULATED"}
      rightSlot={
        book ? (
          <span className="font-mono-num text-[11px] text-slate-400">
            Seq #{book.sequence_number}
          </span>
        ) : null
      }
      isLoading={isLoading}
      error={error}
      isEmpty={!book || (asks.length === 0 && bids.length === 0)}
      emptyText="Order book is empty."
      className="h-full"
    >
      <div className="space-y-1 text-xs font-mono-num">
        <div className="grid grid-cols-3 border-b border-slate-800 pb-1 text-[10px] uppercase text-slate-400">
          <span>Price</span>
          <span className="text-right">Size</span>
          <span className="text-right">Orders</span>
        </div>

        {/* Asks (lowest ask closest to spread) */}
        <div className="space-y-0.5">
          {asks.map((lvl) => {
            const pct = Math.min(100, (Number(lvl.qty) / maxQty) * 100);
            return (
              <button
                key={`ask-${lvl.price}`}
                type="button"
                onClick={() => setTicketPrice(lvl.price)}
                className="relative grid w-full grid-cols-3 items-center rounded px-1.5 py-0.5 text-left hover:bg-slate-800/70"
              >
                <span
                  className="pointer-events-none absolute inset-y-0 right-0 bg-red-500/15"
                  style={{ width: `${pct}%` }}
                />
                <span className="relative text-red-400">{lvl.price}</span>
                <span className="relative text-right text-slate-200">{lvl.qty}</span>
                <span className="relative text-right text-slate-400">{lvl.order_count}</span>
              </button>
            );
          })}
        </div>

        {/* Spread Bar */}
        <div className="my-1 flex items-center justify-between rounded bg-slate-950 px-2 py-1 text-[11px] text-slate-300 border border-slate-800">
          <span>Spread: {spread}</span>
          <span>Last: {book?.last_trade_price ?? "—"}</span>
        </div>

        {/* Bids */}
        <div className="space-y-0.5">
          {bids.map((lvl) => {
            const pct = Math.min(100, (Number(lvl.qty) / maxQty) * 100);
            return (
              <button
                key={`bid-${lvl.price}`}
                type="button"
                onClick={() => setTicketPrice(lvl.price)}
                className="relative grid w-full grid-cols-3 items-center rounded px-1.5 py-0.5 text-left hover:bg-slate-800/70"
              >
                <span
                  className="pointer-events-none absolute inset-y-0 right-0 bg-emerald-500/15"
                  style={{ width: `${pct}%` }}
                />
                <span className="relative text-emerald-400">{lvl.price}</span>
                <span className="relative text-right text-slate-200">{lvl.qty}</span>
                <span className="relative text-right text-slate-400">{lvl.order_count}</span>
              </button>
            );
          })}
        </div>
      </div>
    </Panel>
  );
}
