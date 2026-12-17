import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Download } from "lucide-react";
import { apiClient } from "../lib/apiClient";
import type { AccountItem } from "../types/api";
import { Panel } from "./ui/Panel";

interface LedgerPanelProps {
  accounts: AccountItem[];
}

function triggerDownload(filename: string, content: string) {
  const blob = new Blob([content], { type: "text/csv;charset=utf-8;" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

export function LedgerPanel({ accounts }: LedgerPanelProps) {
  const [selectedAcctId, setSelectedAcctId] = useState<string>("");
  const activeId = selectedAcctId || accounts[0]?.id || "";
  const activeAcct = accounts.find((a) => a.id === activeId);

  const ledgerQ = useQuery({
    queryKey: ["ledger", activeId],
    enabled: Boolean(activeId),
    queryFn: () => apiClient.getLedger(activeId, 60),
    refetchInterval: 6000,
  });

  const [exportErr, setExportErr] = useState<string | null>(null);

  async function handleExport(kind: "trades" | "holdings" | "transactions") {
    if (!activeId) return;
    try {
      setExportErr(null);
      const csv = await apiClient.exportAccountCsvText(activeId, kind);
      triggerDownload(`${activeId}_${kind}.csv`, csv);
    } catch (err) {
      setExportErr((err as Error).message);
    }
  }

  return (
    <Panel
      title={`Double-Entry Ledger${activeAcct ? ` · ${activeAcct.market_code} (${activeAcct.currency})` : ""}`}
      badge="VIRTUAL"
      rightSlot={
        <div className="flex flex-wrap items-center gap-1.5">
          <select
            aria-label="Ledger Account"
            value={activeId}
            onChange={(e) => setSelectedAcctId(e.target.value)}
            className="rounded border border-slate-700 bg-slate-950 px-2 py-0.5 text-[11px] text-slate-200"
          >
            {accounts.map((a) => (
              <option key={a.id} value={a.id}>
                {a.market_code} · {a.currency} ({a.id})
              </option>
            ))}
          </select>
          {(["trades", "holdings", "transactions"] as const).map((kind) => (
            <button
              key={kind}
              type="button"
              onClick={() => void handleExport(kind)}
              className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-800 px-2 py-0.5 text-[10px] text-slate-200 hover:bg-slate-700"
            >
              <Download className="h-3 w-3" />
              CSV {kind}
            </button>
          ))}
        </div>
      }
      isLoading={ledgerQ.isLoading}
      error={exportErr || (ledgerQ.error ? (ledgerQ.error as Error).message : null)}
      isEmpty={!ledgerQ.data || ledgerQ.data.items.length === 0}
      emptyText="No ledger entries posted for this account."
    >
      <div className="max-h-72 overflow-x-auto overflow-y-auto">
        <table className="w-full text-left text-xs font-mono-num">
          <thead>
            <tr className="border-b border-slate-800 text-[10px] uppercase text-slate-400">
              <th className="py-1 pr-2">ID</th>
              <th className="py-1 pr-2">Type</th>
              <th className="py-1 pr-2">Ledger Account</th>
              <th className="py-1 pr-2 text-right">Debit</th>
              <th className="py-1 pr-2 text-right">Credit</th>
              <th className="py-1 pr-2">Reference</th>
              <th className="py-1 text-right">Time</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-800/60">
            {(ledgerQ.data?.items ?? []).map((row) => (
              <tr key={row.id} className="hover:bg-slate-800/40">
                <td className="py-1 pr-2 text-slate-400">#{row.id}</td>
                <td className="py-1 pr-2 text-cyan-300">{row.entry_type}</td>
                <td className="py-1 pr-2 text-slate-200">{row.ledger_account}</td>
                <td className="py-1 pr-2 text-right text-amber-300">{row.debit}</td>
                <td className="py-1 pr-2 text-right text-emerald-300">{row.credit}</td>
                <td className="py-1 pr-2 text-slate-400">{row.reference_id.slice(0, 14)}</td>
                <td className="py-1 text-right text-slate-400">
                  {new Date(row.created_at).toLocaleTimeString()}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Panel>
  );
}
