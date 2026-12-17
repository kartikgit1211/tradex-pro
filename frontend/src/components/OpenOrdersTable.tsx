import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Check, Pencil, XCircle } from "lucide-react";
import { apiClient, ApiClientError } from "../lib/apiClient";
import type { OrderItem } from "../types/api";
import { Panel } from "./ui/Panel";

interface OpenOrdersTableProps {
  orders: OrderItem[];
  isLoading: boolean;
  error: string | null;
  mode?: "open" | "history";
}

const CANCELLABLE = new Set(["OPEN", "PARTIALLY_FILLED"]);

export function OpenOrdersTable({
  orders,
  isLoading,
  error,
  mode = "open",
}: OpenOrdersTableProps) {
  const queryClient = useQueryClient();
  const [editingId, setEditingId] = useState<string | null>(null);
  const [amendPrice, setAmendPrice] = useState("");
  const [amendQty, setAmendQty] = useState("");
  const [statusFilter, setStatusFilter] = useState<string>("ALL");

  const cancelMut = useMutation({
    mutationFn: (orderId: string) => apiClient.cancelOrder(orderId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["orders"] });
      void queryClient.invalidateQueries({ queryKey: ["accounts"] });
      void queryClient.invalidateQueries({ queryKey: ["book"] });
    },
  });

  const amendMut = useMutation({
    mutationFn: (vars: { orderId: string; new_price?: string; new_qty?: string }) =>
      apiClient.amendOrder(vars.orderId, {
        new_price: vars.new_price || undefined,
        new_qty: vars.new_qty || undefined,
      }),
    onSuccess: () => {
      setEditingId(null);
      void queryClient.invalidateQueries({ queryKey: ["orders"] });
      void queryClient.invalidateQueries({ queryKey: ["accounts"] });
      void queryClient.invalidateQueries({ queryKey: ["book"] });
    },
  });

  const activeErr = cancelMut.error || amendMut.error;
  const mutErrMsg =
    activeErr instanceof ApiClientError
      ? `${activeErr.code}: ${activeErr.message}`
      : activeErr
        ? (activeErr as Error).message
        : null;

  const filtered = orders.filter((o) => {
    if (mode === "open") return CANCELLABLE.has(o.status);
    if (statusFilter !== "ALL") return o.status === statusFilter;
    return true;
  });

  return (
    <Panel
      title={mode === "open" ? "Open Orders" : "Order History"}
      badge="SIMULATED"
      rightSlot={
        mode === "history" ? (
          <select
            aria-label="Order Status Filter"
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            className="rounded border border-slate-700 bg-slate-950 px-2 py-0.5 text-[11px] text-slate-200"
          >
            <option value="ALL">All Statuses</option>
            <option value="OPEN">OPEN</option>
            <option value="PARTIALLY_FILLED">PARTIALLY_FILLED</option>
            <option value="FILLED">FILLED</option>
            <option value="CANCELLED">CANCELLED</option>
            <option value="REJECTED">REJECTED</option>
          </select>
        ) : null
      }
      isLoading={isLoading}
      error={error || mutErrMsg}
      isEmpty={filtered.length === 0}
      emptyText={
        mode === "open" ? "No active open orders." : "No orders match current history filter."
      }
    >
      <div className="max-h-72 overflow-x-auto overflow-y-auto">
        <table className="w-full text-left text-xs font-mono-num">
          <thead>
            <tr className="border-b border-slate-800 text-[10px] uppercase text-slate-400">
              <th className="py-1.5 pr-2">Symbol</th>
              <th className="py-1.5 pr-2">Side</th>
              <th className="py-1.5 pr-2">Type</th>
              <th className="py-1.5 pr-2 text-right">Qty</th>
              <th className="py-1.5 pr-2 text-right">Filled</th>
              <th className="py-1.5 pr-2 text-right">Price</th>
              <th className="py-1.5 pr-2">Status</th>
              <th className="py-1.5 text-right">Action</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-800/60">
            {filtered.map((o) => {
              const isEditing = editingId === o.id;
              return (
                <tr key={o.id} className="hover:bg-slate-800/40">
                  <td className="py-1.5 pr-2 font-semibold text-slate-100">{o.symbol}</td>
                  <td
                    className={`py-1.5 pr-2 font-semibold ${
                      o.side === "BUY" ? "text-emerald-400" : "text-red-400"
                    }`}
                  >
                    {o.side}
                  </td>
                  <td className="py-1.5 pr-2 text-slate-300">
                    {o.order_type}/{o.tif}
                  </td>
                  <td className="py-1.5 pr-2 text-right text-slate-200">
                    {isEditing ? (
                      <input
                        aria-label="Amend Qty"
                        value={amendQty}
                        onChange={(e) => setAmendQty(e.target.value)}
                        className="w-16 rounded border border-cyan-700 bg-slate-950 px-1 text-right"
                      />
                    ) : (
                      o.qty
                    )}
                  </td>
                  <td className="py-1.5 pr-2 text-right text-slate-300">{o.filled_qty}</td>
                  <td className="py-1.5 pr-2 text-right text-slate-200">
                    {isEditing && o.price !== null ? (
                      <input
                        aria-label="Amend Price"
                        value={amendPrice}
                        onChange={(e) => setAmendPrice(e.target.value)}
                        className="w-20 rounded border border-cyan-700 bg-slate-950 px-1 text-right"
                      />
                    ) : (
                      o.price ?? "MKT"
                    )}
                  </td>
                  <td className="py-1.5 pr-2">
                    <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-200">
                      {o.status}
                    </span>
                  </td>
                  <td className="py-1.5 text-right">
                    {CANCELLABLE.has(o.status) ? (
                      <div className="inline-flex items-center gap-1">
                        {isEditing ? (
                          <button
                            type="button"
                            disabled={amendMut.isPending}
                            onClick={() =>
                              amendMut.mutate({
                                orderId: o.id,
                                new_price: o.price !== null ? amendPrice : undefined,
                                new_qty: amendQty,
                              })
                            }
                            className="inline-flex items-center gap-1 rounded border border-emerald-800 bg-emerald-950/60 px-2 py-0.5 text-[10px] text-emerald-300 hover:bg-emerald-900/60"
                          >
                            <Check className="h-3 w-3" />
                            Save
                          </button>
                        ) : (
                          <button
                            type="button"
                            onClick={() => {
                              setEditingId(o.id);
                              setAmendPrice(o.price ?? "");
                              setAmendQty(o.qty);
                            }}
                            className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-200 hover:bg-slate-700"
                          >
                            <Pencil className="h-3 w-3" />
                            Amend
                          </button>
                        )}
                        <button
                          type="button"
                          disabled={cancelMut.isPending}
                          onClick={() => cancelMut.mutate(o.id)}
                          className="inline-flex items-center gap-1 rounded border border-red-900/70 bg-red-950/50 px-2 py-0.5 text-[10px] text-red-300 hover:bg-red-900/60 disabled:opacity-50"
                        >
                          <XCircle className="h-3 w-3" />
                          Cancel
                        </button>
                      </div>
                    ) : (
                      <span className="text-[10px] text-slate-600">—</span>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </Panel>
  );
}
