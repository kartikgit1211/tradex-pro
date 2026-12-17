import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Activity, LogOut, Wifi, WifiOff } from "lucide-react";
import { apiClient, buildWsUrl } from "../lib/apiClient";
import { useAuthStore } from "../store/useAuthStore";
import type { L2BookSnapshot } from "../types/api";
import { CandlestickChart } from "./CandlestickChart";
import { DashboardWidgets } from "./DashboardWidgets";
import { ExecutionsTable } from "./ExecutionsTable";
import { LedgerPanel } from "./LedgerPanel";
import { OpenOrdersTable } from "./OpenOrdersTable";
import { OrderBookViews } from "./OrderBookViews";
import { OrderEntryTicket } from "./OrderEntryTicket";
import { PortfolioPanel } from "./PortfolioPanel";
import { RiskAnalyticsPanel } from "./RiskAnalyticsPanel";
import { SettingsPanel } from "./SettingsPanel";
import { SimulationToolbar } from "./SimulationToolbar";
import { StrategyConsoleAndBacktests } from "./StrategyConsoleAndBacktests";
import { StretchLabPanel } from "./StretchLabPanel";
import { SurveillancePanel } from "./SurveillancePanel";
import { TimeAndSales } from "./TimeAndSales";
import { AdminPanel } from "./AdminPanel";
import { AlertsAndMarketsPanel } from "./AlertsAndMarketsPanel";

type WorkspaceTab =
  | "TERMINAL"
  | "RISK"
  | "STRATEGY_LAB"
  | "SURVEILLANCE"
  | "ALERTS_MARKETS"
  | "STRETCH_LAB"
  | "ADMIN"
  | "SETTINGS";
type DockTab = "OPEN_ORDERS" | "ORDER_HISTORY" | "EXECUTIONS" | "LEDGER";

export function TradingDashboard() {
  const queryClient = useQueryClient();
  const user = useAuthStore((s) => s.user);
  const accessToken = useAuthStore((s) => s.accessToken);
  const refreshToken = useAuthStore((s) => s.refreshToken);
  const clearAuth = useAuthStore((s) => s.clearAuth);
  const selectedSymbol = useAuthStore((s) => s.selectedSymbol);
  const setSelectedSymbol = useAuthStore((s) => s.setSelectedSymbol);

  const [wsConnected, setWsConnected] = useState(false);
  const [workspaceTab, setWorkspaceTab] = useState<WorkspaceTab>("TERMINAL");
  const [dockTab, setDockTab] = useState<DockTab>("OPEN_ORDERS");

  const instrumentsQ = useQuery({
    queryKey: ["instruments"],
    queryFn: apiClient.getInstruments,
  });

  const bookQ = useQuery({
    queryKey: ["book", selectedSymbol],
    queryFn: () => apiClient.getBook(selectedSymbol, 15),
    refetchInterval: wsConnected ? false : 3000,
  });

  const bookL3Q = useQuery({
    queryKey: ["book-l3", selectedSymbol],
    queryFn: () => apiClient.getBookL3(selectedSymbol, 30),
    refetchInterval: 3000,
  });

  const candlesQ = useQuery({
    queryKey: ["candles", selectedSymbol],
    queryFn: () => apiClient.getCandles(selectedSymbol, 200),
    refetchInterval: 10000,
  });

  const tradesQ = useQuery({
    queryKey: ["trades", selectedSymbol],
    queryFn: () => apiClient.getTrades(selectedSymbol, 40),
    refetchInterval: 3000,
  });

  const ordersQ = useQuery({
    queryKey: ["orders"],
    queryFn: () => apiClient.getOrders(100),
    refetchInterval: 4000,
  });

  const executionsQ = useQuery({
    queryKey: ["executions"],
    queryFn: () => apiClient.getExecutions(60),
    refetchInterval: 4000,
  });

  const accountsQ = useQuery({
    queryKey: ["accounts"],
    queryFn: apiClient.getAccounts,
    refetchInterval: 4000,
  });

  const positionsQ = useQuery({
    queryKey: ["positions", accountsQ.data?.map((a) => a.id).join(",")],
    enabled: (accountsQ.data?.length ?? 0) > 0,
    queryFn: async () => {
      const lists = await Promise.all(
        (accountsQ.data ?? []).map((a) => apiClient.getPositions(a.id))
      );
      return lists.flat();
    },
    refetchInterval: 4000,
  });

  const simStatusQ = useQuery({
    queryKey: ["sim-status"],
    queryFn: apiClient.getSimulationStatus,
    refetchInterval: 2000,
  });

  const scenariosQ = useQuery({
    queryKey: ["scenarios"],
    queryFn: apiClient.getScenarios,
  });

  useEffect(() => {
    if (!accessToken || !selectedSymbol) return;
    let closed = false;
    const mktWs = new WebSocket(
      buildWsUrl(`/ws/v1/market/${encodeURIComponent(selectedSymbol)}`, accessToken)
    );
    mktWs.onopen = () => {
      if (!closed) setWsConnected(true);
    };
    mktWs.onclose = () => {
      if (!closed) setWsConnected(false);
    };
    mktWs.onmessage = (evt) => {
      try {
        const msg = JSON.parse(evt.data);
        if (msg.type === "book_l2" && msg.symbol === selectedSymbol) {
          queryClient.setQueryData<L2BookSnapshot>(["book", selectedSymbol], msg as L2BookSnapshot);
          void queryClient.invalidateQueries({ queryKey: ["book-l3", selectedSymbol] });
        } else if (msg.type === "sim_status") {
          queryClient.setQueryData(["sim-status"], msg);
        } else if (msg.type === "ping") {
          mktWs.send("ping");
        }
      } catch {
        // ignore malformed frames
      }
    };

    const privWs = new WebSocket(buildWsUrl("/ws/v1/private", accessToken));
    privWs.onmessage = (evt) => {
      try {
        const msg = JSON.parse(evt.data);
        if (msg.type === "order_update" || msg.type === "fill") {
          void queryClient.invalidateQueries({ queryKey: ["orders"] });
          void queryClient.invalidateQueries({ queryKey: ["executions"] });
          void queryClient.invalidateQueries({ queryKey: ["accounts"] });
          void queryClient.invalidateQueries({ queryKey: ["positions"] });
          void queryClient.invalidateQueries({ queryKey: ["trades", selectedSymbol] });
          void queryClient.invalidateQueries({ queryKey: ["risk-summary"] });
        } else if (msg.type === "ping") {
          privWs.send("ping");
        }
      } catch {
        // ignore
      }
    };

    return () => {
      closed = true;
      setWsConnected(false);
      mktWs.close();
      privWs.close();
    };
  }, [accessToken, selectedSymbol, queryClient]);

  async function handleLogout() {
    try {
      await apiClient.logout(refreshToken);
    } catch {
      // ignore if token expired
    } finally {
      clearAuth();
    }
  }

  const instruments = instrumentsQ.data ?? [];
  const activeInstrument = instruments.find((i) => i.symbol === selectedSymbol);

  const navItems: { id: WorkspaceTab; label: string }[] = [
    { id: "TERMINAL", label: "Trading Terminal" },
    { id: "RISK", label: "Risk Analytics" },
    { id: "STRATEGY_LAB", label: "Strategy & Backtest Lab" },
    { id: "SURVEILLANCE", label: "Surveillance" },
    { id: "ALERTS_MARKETS", label: "Alerts & Markets" },
    { id: "STRETCH_LAB", label: "Stretch Lab" },
    { id: "ADMIN", label: "Admin" },
    { id: "SETTINGS", label: "Settings" },
  ];

  const dockItems: { id: DockTab; label: string }[] = [
    { id: "OPEN_ORDERS", label: "Open Orders" },
    { id: "ORDER_HISTORY", label: "Order History" },
    { id: "EXECUTIONS", label: "Executions" },
    { id: "LEDGER", label: "Ledger & CSV" },
  ];

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100">
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 bg-slate-900 px-4 py-2">
        <div className="flex flex-wrap items-center gap-3">
          <div className="flex items-center gap-2">
            <Activity className="h-5 w-5 text-cyan-400" />
            <span className="text-sm font-bold tracking-wider text-slate-100">TRADEX PRO</span>
            <span className="rounded border border-amber-700/70 bg-amber-950/60 px-1.5 py-0.5 text-[10px] font-semibold text-amber-300">
              SIMULATED · VIRTUAL MONEY
            </span>
          </div>

          <select
            aria-label="Active Symbol"
            value={selectedSymbol}
            onChange={(e) => setSelectedSymbol(e.target.value)}
            className="rounded border border-slate-700 bg-slate-950 px-2.5 py-1 text-xs font-semibold text-slate-100"
          >
            {(instruments.length > 0
              ? instruments
              : [{ symbol: "AAPL", exchange_code: "NASDAQ", currency: "USD" }]
            ).map((inst) => (
              <option key={inst.symbol} value={inst.symbol}>
                {inst.symbol} ({inst.exchange_code} · {inst.currency})
              </option>
            ))}
          </select>

          <nav className="flex flex-wrap items-center gap-1 rounded border border-slate-800 bg-slate-950 p-0.5 text-xs">
            {navItems.map((item) => (
              <button
                key={item.id}
                type="button"
                onClick={() => setWorkspaceTab(item.id)}
                className={`rounded px-2.5 py-1 font-medium transition ${
                  workspaceTab === item.id
                    ? "bg-cyan-600 text-white"
                    : "text-slate-400 hover:text-slate-100"
                }`}
              >
                {item.label}
              </button>
            ))}
          </nav>
        </div>

        <div className="flex items-center gap-3 text-xs">
          <span
            className={`inline-flex items-center gap-1 rounded px-2 py-0.5 text-[11px] ${
              wsConnected ? "bg-emerald-950/60 text-emerald-300" : "bg-slate-800 text-slate-400"
            }`}
          >
            {wsConnected ? <Wifi className="h-3.5 w-3.5" /> : <WifiOff className="h-3.5 w-3.5" />}
            {wsConnected ? "WS Live" : "Polling"}
          </span>
          <span className="text-slate-300">
            {user?.username} ({user?.role})
          </span>
          <button
            type="button"
            onClick={handleLogout}
            className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-800 px-2.5 py-1 text-slate-200 hover:bg-slate-700"
          >
            <LogOut className="h-3.5 w-3.5" />
            Logout
          </button>
        </div>
      </header>

      <main className="mx-auto max-w-[1640px] space-y-3 p-3">
        <SimulationToolbar status={simStatusQ.data} scenarios={scenariosQ.data ?? []} />

        <DashboardWidgets
          instrument={activeInstrument}
          book={bookQ.data}
          accounts={accountsQ.data ?? []}
          simStatus={simStatusQ.data}
        />

        {workspaceTab === "TERMINAL" ? (
          <>
            <div className="grid gap-3 lg:grid-cols-12">
              <div className="lg:col-span-3">
                <OrderBookViews
                  bookL2={bookQ.data}
                  bookL3={bookL3Q.data}
                  isLoadingL2={bookQ.isLoading}
                  isLoadingL3={bookL3Q.isLoading}
                  errorL2={bookQ.error ? (bookQ.error as Error).message : null}
                  errorL3={bookL3Q.error ? (bookL3Q.error as Error).message : null}
                />
              </div>

              <div className="space-y-3 lg:col-span-6">
                <CandlestickChart
                  symbol={selectedSymbol}
                  currency={activeInstrument?.currency ?? "USD"}
                  candles={candlesQ.data ?? []}
                  isLoading={candlesQ.isLoading}
                  error={candlesQ.error ? (candlesQ.error as Error).message : null}
                />
                <PortfolioPanel
                  accounts={accountsQ.data ?? []}
                  positions={positionsQ.data ?? []}
                  isLoading={accountsQ.isLoading}
                  error={accountsQ.error ? (accountsQ.error as Error).message : null}
                />
              </div>

              <div className="space-y-3 lg:col-span-3">
                <OrderEntryTicket
                  instrument={activeInstrument}
                  accounts={accountsQ.data ?? []}
                  lastPrice={bookQ.data?.last_trade_price ?? null}
                />
                <TimeAndSales
                  symbol={selectedSymbol}
                  trades={tradesQ.data?.items ?? []}
                  isLoading={tradesQ.isLoading}
                  error={tradesQ.error ? (tradesQ.error as Error).message : null}
                />
              </div>
            </div>

            <div className="space-y-2">
              <div className="flex flex-wrap gap-1 rounded border border-slate-800 bg-slate-900 p-1 text-xs">
                {dockItems.map((tab) => (
                  <button
                    key={tab.id}
                    type="button"
                    onClick={() => setDockTab(tab.id)}
                    className={`rounded px-3 py-1 font-medium transition ${
                      dockTab === tab.id
                        ? "bg-slate-800 text-cyan-300 border border-slate-700"
                        : "text-slate-400 hover:text-slate-200"
                    }`}
                  >
                    {tab.label}
                  </button>
                ))}
              </div>

              {dockTab === "OPEN_ORDERS" ? (
                <OpenOrdersTable
                  orders={ordersQ.data?.items ?? []}
                  isLoading={ordersQ.isLoading}
                  error={ordersQ.error ? (ordersQ.error as Error).message : null}
                  mode="open"
                />
              ) : dockTab === "ORDER_HISTORY" ? (
                <OpenOrdersTable
                  orders={ordersQ.data?.items ?? []}
                  isLoading={ordersQ.isLoading}
                  error={ordersQ.error ? (ordersQ.error as Error).message : null}
                  mode="history"
                />
              ) : dockTab === "EXECUTIONS" ? (
                <ExecutionsTable
                  executions={executionsQ.data?.items ?? []}
                  isLoading={executionsQ.isLoading}
                  error={executionsQ.error ? (executionsQ.error as Error).message : null}
                />
              ) : (
                <LedgerPanel accounts={accountsQ.data ?? []} />
              )}
            </div>
          </>
        ) : workspaceTab === "RISK" ? (
          <RiskAnalyticsPanel />
        ) : workspaceTab === "STRATEGY_LAB" ? (
          <StrategyConsoleAndBacktests selectedSymbol={selectedSymbol} />
        ) : workspaceTab === "SURVEILLANCE" ? (
          <SurveillancePanel />
        ) : workspaceTab === "ALERTS_MARKETS" ? (
          <AlertsAndMarketsPanel instruments={instruments} selectedSymbol={selectedSymbol} />
        ) : workspaceTab === "STRETCH_LAB" ? (
          <StretchLabPanel selectedSymbol={selectedSymbol} />
        ) : workspaceTab === "ADMIN" ? (
          <AdminPanel instruments={instruments} />
        ) : (
          <SettingsPanel instruments={instruments} wsConnected={wsConnected} />
        )}
      </main>
    </div>
  );
}
