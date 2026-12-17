import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiClient, ApiClientError } from "../lib/apiClient";
import { useAuthStore } from "../store/useAuthStore";
import type { Instrument } from "../types/api";
import { Panel } from "./ui/Panel";

export function AdminPanel({ instruments }: { instruments: Instrument[] }) {
  const queryClient = useQueryClient();
  const user = useAuthStore((s) => s.user);
  const isAdmin = user?.role === "ADMIN";

  const [feeExchange, setFeeExchange] = useState("NASDAQ");
  const [makerBps, setMakerBps] = useState("1.0");
  const [takerBps, setTakerBps] = useState("3.0");
  const [errMsg, setErrMsg] = useState<string | null>(null);

  const healthQ = useQuery({
    queryKey: ["admin-health"],
    enabled: isAdmin,
    queryFn: apiClient.getAdminHealth,
    refetchInterval: 5000,
  });

  const usersQ = useQuery({
    queryKey: ["admin-users"],
    enabled: isAdmin,
    queryFn: apiClient.getAdminUsers,
  });

  const auditQ = useQuery({
    queryKey: ["admin-audit"],
    enabled: isAdmin,
    queryFn: () => apiClient.getAuditLogs(30),
    refetchInterval: 8000,
  });

  const onErr = (e: unknown) =>
    setErrMsg(e instanceof ApiClientError ? `${e.code}: ${e.message}` : (e as Error).message);

  const toggleUserMut = useMutation({
    mutationFn: (v: { id: string; is_active: boolean }) =>
      apiClient.updateAdminUser(v.id, { is_active: v.is_active }),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ["admin-users"] }),
    onError: onErr,
  });

  const haltMut = useMutation({
    mutationFn: (v: { symbol: string; is_halted: boolean }) =>
      apiClient.toggleSymbolHalt(v.symbol, v.is_halted),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["instruments"] });
      void queryClient.invalidateQueries({ queryKey: ["admin-audit"] });
    },
    onError: onErr,
  });

  const feeMut = useMutation({
    mutationFn: () => apiClient.updateExchangeFees(feeExchange, makerBps, takerBps),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["admin-health"] });
      void queryClient.invalidateQueries({ queryKey: ["admin-audit"] });
    },
    onError: onErr,
  });

  if (!isAdmin) {
    return (
      <Panel
        title="Admin Control Panel"
        badge="RBAC PROTECTED"
        isEmpty={true}
        emptyText="Admin privileges required to manage users, halts, exchange fees, system health, and audit logs."
      >
        <div />
      </Panel>
    );
  }

  const h = healthQ.data;

  return (
    <div className="space-y-3">
      {errMsg ? (
        <div className="rounded border border-red-900 bg-red-950/60 px-3 py-1.5 text-xs text-red-300">
          {errMsg}
        </div>
      ) : null}

      <Panel
        title="System Health & Exchange Fees"
        badge={h?.status ?? "LOADING"}
        isLoading={healthQ.isLoading}
        error={healthQ.error ? (healthQ.error as Error).message : null}
        isEmpty={!h}
      >
        {h ? (
          <div className="space-y-3 text-xs">
            <div className="grid grid-cols-2 gap-2 font-mono-num sm:grid-cols-5">
              <div className="rounded border border-slate-800 bg-slate-950 p-2">
                <div className="text-[10px] text-slate-400">Database</div>
                <div className="font-semibold text-emerald-400">{h.database}</div>
              </div>
              <div className="rounded border border-slate-800 bg-slate-950 p-2">
                <div className="text-[10px] text-slate-400">Engine Events</div>
                <div className="font-semibold text-slate-100">{h.matching_events_count}</div>
              </div>
              <div className="rounded border border-slate-800 bg-slate-950 p-2">
                <div className="text-[10px] text-slate-400">Orders</div>
                <div className="font-semibold text-slate-100">{h.total_orders}</div>
              </div>
              <div className="rounded border border-slate-800 bg-slate-950 p-2">
                <div className="text-[10px] text-slate-400">Trades</div>
                <div className="font-semibold text-slate-100">{h.total_trades}</div>
              </div>
              <div className="rounded border border-slate-800 bg-slate-950 p-2">
                <div className="text-[10px] text-slate-400">Open Alerts</div>
                <div className="font-semibold text-amber-300">{h.open_surveillance_alerts}</div>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2 border-t border-slate-800 pt-2">
              <select
                aria-label="Fee Exchange"
                value={feeExchange}
                onChange={(e) => setFeeExchange(e.target.value)}
                className="rounded border border-slate-700 bg-slate-950 px-2 py-1"
              >
                <option value="NSE">NSE (INR)</option>
                <option value="NASDAQ">NASDAQ (USD)</option>
              </select>
              <label className="text-slate-400">Maker bps</label>
              <input
                aria-label="Maker Fee Bps"
                value={makerBps}
                onChange={(e) => setMakerBps(e.target.value)}
                className="font-mono-num w-16 rounded border border-slate-700 bg-slate-950 px-2 py-1"
              />
              <label className="text-slate-400">Taker bps</label>
              <input
                aria-label="Taker Fee Bps"
                value={takerBps}
                onChange={(e) => setTakerBps(e.target.value)}
                className="font-mono-num w-16 rounded border border-slate-700 bg-slate-950 px-2 py-1"
              />
              <button
                type="button"
                disabled={feeMut.isPending}
                onClick={() => feeMut.mutate()}
                className="rounded bg-cyan-600 px-3 py-1 font-semibold text-white hover:bg-cyan-500"
              >
                Update Fees
              </button>
            </div>
          </div>
        ) : null}
      </Panel>

      <div className="grid gap-3 lg:grid-cols-2">
        <Panel title="Trading Halts Control" badge="LIVE" isEmpty={instruments.length === 0}>
          <div className="grid max-h-60 grid-cols-2 gap-1.5 overflow-y-auto text-xs font-mono-num">
            {instruments.map((inst) => (
              <div
                key={inst.id}
                className="flex items-center justify-between rounded border border-slate-800 bg-slate-950 px-2 py-1"
              >
                <span>{inst.symbol}</span>
                <button
                  type="button"
                  onClick={() => haltMut.mutate({ symbol: inst.symbol, is_halted: !inst.is_halted })}
                  className={`rounded px-2 py-0.5 text-[10px] font-semibold ${
                    inst.is_halted
                      ? "bg-red-900/70 text-red-200 border border-red-700"
                      : "bg-emerald-950/70 text-emerald-300 border border-emerald-800"
                  }`}
                >
                  {inst.is_halted ? "HALTED (Resume)" : "ACTIVE (Halt)"}
                </button>
              </div>
            ))}
          </div>
        </Panel>

        <Panel
          title="Users Management"
          badge="RBAC"
          isLoading={usersQ.isLoading}
          isEmpty={!usersQ.data || usersQ.data.length === 0}
        >
          <div className="max-h-60 overflow-y-auto">
            <table className="w-full text-left text-[11px] font-mono-num">
              <thead>
                <tr className="border-b border-slate-800 text-[10px] uppercase text-slate-400">
                  <th className="py-1">User</th>
                  <th className="py-1">Role</th>
                  <th className="py-1 text-right">Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60">
                {(usersQ.data ?? []).map((u) => (
                  <tr key={u.id}>
                    <td className="py-1 text-slate-200">{u.username}</td>
                    <td className="py-1 text-cyan-300">{u.role}</td>
                    <td className="py-1 text-right">
                      <button
                        type="button"
                        onClick={() => toggleUserMut.mutate({ id: u.id, is_active: !u.is_active })}
                        className={`rounded px-2 py-0.5 text-[10px] ${
                          u.is_active ? "bg-emerald-950 text-emerald-300" : "bg-red-950 text-red-300"
                        }`}
                      >
                        {u.is_active ? "Active" : "Disabled"}
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Panel>
      </div>

      <Panel
        title="Immutable Operational Audit Log"
        badge="ADMIN"
        isLoading={auditQ.isLoading}
        isEmpty={!auditQ.data || auditQ.data.length === 0}
      >
        <div className="max-h-60 overflow-y-auto">
          <table className="w-full text-left text-[11px] font-mono-num">
            <thead>
              <tr className="border-b border-slate-800 text-[10px] uppercase text-slate-400">
                <th className="py-1 pr-2">Time</th>
                <th className="py-1 pr-2">Action</th>
                <th className="py-1 pr-2">Resource</th>
                <th className="py-1">Outcome</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/60">
              {(auditQ.data ?? []).map((log) => (
                <tr key={log.id}>
                  <td className="py-1 pr-2 text-slate-400">
                    {new Date(log.created_at).toLocaleTimeString()}
                  </td>
                  <td className="py-1 pr-2 text-cyan-300">{log.action}</td>
                  <td className="py-1 pr-2 text-slate-300">
                    {log.resource_type}:{log.resource_id}
                  </td>
                  <td className="py-1 text-emerald-300">{log.outcome}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Panel>
    </div>
  );
}
