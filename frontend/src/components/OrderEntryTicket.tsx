import { useEffect, useState, type FormEvent } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { apiClient, ApiClientError } from "../lib/apiClient";
import { useAuthStore } from "../store/useAuthStore";
import type { AccountItem, Instrument } from "../types/api";
import { Panel } from "./ui/Panel";

interface OrderEntryTicketProps {
  instrument: Instrument | undefined;
  accounts: AccountItem[];
  lastPrice: string | null;
}

export function OrderEntryTicket({ instrument, accounts, lastPrice }: OrderEntryTicketProps) {
  const queryClient = useQueryClient();
  const ticketPrice = useAuthStore((s) => s.ticketPrice);
  const setTicketPrice = useAuthStore((s) => s.setTicketPrice);

  const [side, setSide] = useState<"BUY" | "SELL">("BUY");
  const [orderType, setOrderType] = useState<string>("LIMIT");
  const [tif, setTif] = useState<string>("GTC");
  const [qty, setQty] = useState("5");
  const [price, setPrice] = useState("");
  const [stopPrice, setStopPrice] = useState("");
  const [displayQty, setDisplayQty] = useState("");
  const [feedback, setFeedback] = useState<{ kind: "ok" | "err"; text: string } | null>(null);

  useEffect(() => {
    if (ticketPrice) {
      setPrice(ticketPrice);
    } else if (!price && lastPrice) {
      setPrice(lastPrice);
    }
  }, [ticketPrice, lastPrice]);

  useEffect(() => {
    if (orderType === "MARKET" && (tif === "GTC" || tif === "DAY")) {
      setTif("IOC");
    }
  }, [orderType, tif]);

  const matchingAccount = accounts.find((a) => a.currency === instrument?.currency);

  const submitMut = useMutation({
    mutationFn: async () => {
      if (!instrument) throw new Error("No instrument selected");
      const payload: Record<string, unknown> = {
        symbol: instrument.symbol,
        account_id: matchingAccount?.id,
        side,
        order_type: orderType,
        qty,
        tif,
      };
      if (orderType !== "MARKET" && orderType !== "STOP") {
        payload.price = price;
      }
      if (orderType === "STOP" || orderType === "STOP_LIMIT") {
        payload.stop_price = stopPrice;
      }
      if (orderType === "ICEBERG") {
        payload.display_qty = displayQty;
      }
      const idem = `ui-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      return apiClient.submitOrder(payload, idem);
    },
    onSuccess: (ord) => {
      setFeedback({
        kind: "ok",
        text: `${ord.side} ${ord.qty} ${ord.symbol} -> ${ord.status} (filled ${ord.filled_qty})`,
      });
      setTicketPrice("");
      void queryClient.invalidateQueries({ queryKey: ["orders"] });
      void queryClient.invalidateQueries({ queryKey: ["accounts"] });
      void queryClient.invalidateQueries({ queryKey: ["positions"] });
      void queryClient.invalidateQueries({ queryKey: ["book", instrument?.symbol] });
      void queryClient.invalidateQueries({ queryKey: ["trades", instrument?.symbol] });
    },
    onError: (err) => {
      if (err instanceof ApiClientError) {
        setFeedback({ kind: "err", text: `${err.code}: ${err.message}` });
      } else {
        setFeedback({ kind: "err", text: (err as Error).message || "Order rejected" });
      }
    },
  });

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setFeedback(null);
    submitMut.mutate();
  }

  return (
    <Panel
      title="Order Entry"
      badge={instrument ? `${instrument.currency} · ${instrument.exchange_code}` : "SIMULATED"}
      isEmpty={!instrument}
      emptyText="Select an instrument to place orders."
    >
      <form onSubmit={handleSubmit} className="space-y-2.5 text-xs">
        <div className="grid grid-cols-2 gap-1.5 rounded bg-slate-950 p-1">
          <button
            type="button"
            onClick={() => setSide("BUY")}
            className={`rounded py-1.5 font-semibold transition ${
              side === "BUY" ? "bg-emerald-600 text-white" : "text-slate-400 hover:text-slate-200"
            }`}
          >
            BUY
          </button>
          <button
            type="button"
            onClick={() => setSide("SELL")}
            className={`rounded py-1.5 font-semibold transition ${
              side === "SELL" ? "bg-red-600 text-white" : "text-slate-400 hover:text-slate-200"
            }`}
          >
            SELL
          </button>
        </div>

        <div className="grid grid-cols-2 gap-2">
          <div>
            <label className="mb-1 block text-[11px] text-slate-400">Order Type</label>
            <select
              value={orderType}
              onChange={(e) => setOrderType(e.target.value)}
              className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1.5 text-slate-100"
            >
              <option value="LIMIT">LIMIT</option>
              <option value="MARKET">MARKET</option>
              <option value="POST_ONLY">POST_ONLY</option>
              <option value="ICEBERG">ICEBERG</option>
              <option value="STOP">STOP</option>
              <option value="STOP_LIMIT">STOP_LIMIT</option>
            </select>
          </div>

          <div>
            <label className="mb-1 block text-[11px] text-slate-400">TIF</label>
            <select
              value={tif}
              onChange={(e) => setTif(e.target.value)}
              className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1.5 text-slate-100"
            >
              {orderType !== "MARKET" ? <option value="GTC">GTC</option> : null}
              <option value="IOC">IOC</option>
              <option value="FOK">FOK</option>
              {orderType !== "MARKET" ? <option value="DAY">DAY</option> : null}
            </select>
          </div>
        </div>

        <div>
          <label className="mb-1 block text-[11px] text-slate-400">
            Quantity (Lot {instrument?.lot_size ?? "1"})
          </label>
          <input
            aria-label="Order Quantity"
            type="text"
            required
            value={qty}
            onChange={(e) => setQty(e.target.value)}
            className="font-mono-num w-full rounded border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-slate-100"
          />
        </div>

        {orderType !== "MARKET" && orderType !== "STOP" ? (
          <div>
            <label className="mb-1 block text-[11px] text-slate-400">
              Limit Price ({instrument?.currency}, Tick {instrument?.tick_size})
            </label>
            <input
              aria-label="Order Limit Price"
              type="text"
              required
              value={price}
              onChange={(e) => setPrice(e.target.value)}
              placeholder={lastPrice ?? "0.00"}
              className="font-mono-num w-full rounded border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-slate-100"
            />
          </div>
        ) : null}

        {orderType === "STOP" || orderType === "STOP_LIMIT" ? (
          <div>
            <label className="mb-1 block text-[11px] text-slate-400">Stop Price</label>
            <input
              type="text"
              required
              value={stopPrice}
              onChange={(e) => setStopPrice(e.target.value)}
              className="font-mono-num w-full rounded border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-slate-100"
            />
          </div>
        ) : null}

        {orderType === "ICEBERG" ? (
          <div>
            <label className="mb-1 block text-[11px] text-slate-400">Display Qty</label>
            <input
              type="text"
              required
              value={displayQty}
              onChange={(e) => setDisplayQty(e.target.value)}
              className="font-mono-num w-full rounded border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-slate-100"
            />
          </div>
        ) : null}

        <div className="rounded border border-slate-800 bg-slate-950 px-2 py-1.5 text-[11px] text-slate-400">
          Account Buying Power:{" "}
          <span className="font-mono-num font-semibold text-slate-200">
            {matchingAccount ? `${matchingAccount.currency} ${matchingAccount.buying_power}` : "—"}
          </span>
        </div>

        {feedback ? (
          <div
            className={`rounded border p-2 text-[11px] ${
              feedback.kind === "ok"
                ? "border-emerald-900 bg-emerald-950/50 text-emerald-300"
                : "border-red-900 bg-red-950/50 text-red-300"
            }`}
          >
            {feedback.text}
          </div>
        ) : null}

        <button
          type="submit"
          disabled={submitMut.isPending}
          className={`w-full rounded py-2 font-semibold text-white transition disabled:opacity-50 ${
            side === "BUY" ? "bg-emerald-600 hover:bg-emerald-500" : "bg-red-600 hover:bg-red-500"
          }`}
        >
          {submitMut.isPending ? "Submitting..." : `Submit ${side} Order`}
        </button>
      </form>
    </Panel>
  );
}
