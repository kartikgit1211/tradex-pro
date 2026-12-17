import type {
  AccountItem,
  AdminHealthResponse,
  AdminUserItem,
  ApiErrorDetail,
  AuditLogItem,
  AuthTokenResponse,
  BacktestDetailResponse,
  BacktestRunResponse,
  BacktestSummaryItem,
  CandleItem,
  CombinedValuationResponse,
  ExternalQuotesResponse,
  Instrument,
  L2BookSnapshot,
  L3BookSnapshot,
  LedgerEntryItem,
  MarketProfileItem,
  NewsFeedResponse,
  OrderItem,
  PaginatedResponse,
  PositionItem,
  PriceAlertItem,
  RiskSummaryResponse,
  SimulationStatus,
  StrategiesListResponse,
  StrategyCycleResponse,
  SurveillanceAlertItem,
  SurveillanceEvaluationReport,
  TimeAwareMLResponse,
  TradeItem,
} from "../types/api";
import { useAuthStore } from "../store/useAuthStore";

const API_BASE = "/api/v1";

export class ApiClientError extends Error {
  readonly code: string;
  readonly status: number;

  constructor(status: number, detail: ApiErrorDetail) {
    super(detail.message);
    this.status = status;
    this.code = detail.code;
  }
}

async function rawRequest<T>(
  path: string,
  options: RequestInit = {},
  retryOnAuth = true
): Promise<T> {
  const state = useAuthStore.getState();
  const headers = new Headers(options.headers);
  if (!headers.has("Content-Type") && options.body) {
    headers.set("Content-Type", "application/json");
  }
  if (state.accessToken) {
    headers.set("Authorization", `Bearer ${state.accessToken}`);
  }

  const res = await fetch(`${API_BASE}${path}`, { ...options, headers });

  if (res.status === 401 && retryOnAuth && state.refreshToken && !path.startsWith("/auth/")) {
    const refreshed = await tryRefreshToken(state.refreshToken);
    if (refreshed) {
      return rawRequest<T>(path, options, false);
    }
    state.clearAuth();
  }

  if (!res.ok) {
    let errDetail: ApiErrorDetail = {
      code: `HTTP_${res.status}`,
      message: res.statusText || "Request failed",
    };
    try {
      const body = await res.json();
      if (body?.error?.message) {
        errDetail = body.error as ApiErrorDetail;
      }
    } catch {
      // keep default error detail
    }
    throw new ApiClientError(res.status, errDetail);
  }

  return (await res.json()) as T;
}

async function tryRefreshToken(refreshToken: string): Promise<boolean> {
  try {
    const res = await fetch(`${API_BASE}/auth/refresh`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ refresh_token: refreshToken }),
    });
    if (!res.ok) return false;
    const data = (await res.json()) as AuthTokenResponse;
    useAuthStore.getState().setAuth(data);
    return true;
  } catch {
    return false;
  }
}

export const apiClient = {
  login: (usernameOrEmail: string, password: string) =>
    rawRequest<AuthTokenResponse>("/auth/login", {
      method: "POST",
      body: JSON.stringify({ username_or_email: usernameOrEmail, password }),
    }),

  register: (email: string, username: string, password: string) =>
    rawRequest<AuthTokenResponse>("/auth/register", {
      method: "POST",
      body: JSON.stringify({ email, username, password }),
    }),

  logout: (refreshToken: string | null) =>
    rawRequest<{ status: string }>("/auth/logout", {
      method: "POST",
      body: JSON.stringify({ refresh_token: refreshToken }),
    }),

  getInstruments: () => rawRequest<Instrument[]>("/instruments"),

  getBook: (symbol: string, depth = 15) =>
    rawRequest<L2BookSnapshot>(`/instruments/${encodeURIComponent(symbol)}/book?depth=${depth}`),

  getBookL3: (symbol: string, depth = 30) =>
    rawRequest<L3BookSnapshot>(`/instruments/${encodeURIComponent(symbol)}/book/l3?depth=${depth}`),

  getTrades: (symbol: string, limit = 40) =>
    rawRequest<PaginatedResponse<TradeItem>>(
      `/instruments/${encodeURIComponent(symbol)}/trades?limit=${limit}`
    ),

  getCandles: (symbol: string, limit = 200) =>
    rawRequest<CandleItem[]>(
      `/instruments/${encodeURIComponent(symbol)}/candles?timeframe=1m&limit=${limit}`
    ),

  getOrders: (limit = 50, symbol?: string, statusFilter?: string) => {
    const qs = new URLSearchParams({ limit: String(limit) });
    if (symbol) qs.set("symbol", symbol);
    if (statusFilter) qs.set("status", statusFilter);
    return rawRequest<PaginatedResponse<OrderItem>>(`/orders?${qs.toString()}`);
  },

  getExecutions: (limit = 50) =>
    rawRequest<PaginatedResponse<TradeItem>>(`/executions?limit=${limit}`),

  submitOrder: (payload: Record<string, unknown>, idempotencyKey: string) =>
    rawRequest<OrderItem>("/orders", {
      method: "POST",
      headers: { "Idempotency-Key": idempotencyKey },
      body: JSON.stringify(payload),
    }),

  amendOrder: (orderId: string, payload: { new_price?: string; new_qty?: string }) =>
    rawRequest<OrderItem>(`/orders/${encodeURIComponent(orderId)}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),

  cancelOrder: (orderId: string) =>
    rawRequest<OrderItem>(`/orders/${encodeURIComponent(orderId)}`, {
      method: "DELETE",
    }),

  getAccounts: () => rawRequest<AccountItem[]>("/accounts"),

  getPositions: (accountId: string) =>
    rawRequest<PositionItem[]>(`/accounts/${encodeURIComponent(accountId)}/positions`),

  getLedger: (accountId: string, limit = 50) =>
    rawRequest<PaginatedResponse<LedgerEntryItem>>(
      `/accounts/${encodeURIComponent(accountId)}/ledger?limit=${limit}`
    ),

  exportAccountCsvText: async (
    accountId: string,
    exportType: "trades" | "holdings" | "transactions"
  ): Promise<string> => {
    const token = useAuthStore.getState().accessToken;
    const res = await fetch(
      `${API_BASE}/accounts/${encodeURIComponent(accountId)}/export?type=${exportType}`,
      { headers: token ? { Authorization: `Bearer ${token}` } : {} }
    );
    if (!res.ok) throw new Error(`Export failed (${res.status})`);
    return res.text();
  },

  getRiskSummary: () => rawRequest<RiskSummaryResponse>("/risk/summary"),

  updateRiskLimits: (payload: {
    account_id: string;
    max_order_qty: string;
    max_order_notional: string;
    max_position_qty: string;
    max_gross_exposure: string;
    price_band_pct: string;
    max_orders_per_window: number;
  }) =>
    rawRequest<Record<string, unknown>>("/risk/limits", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),

  getStrategies: () => rawRequest<StrategiesListResponse>("/strategies"),

  createStrategy: (payload: {
    name: string;
    strategy_type: "BUILTIN" | "SANDBOXED_USER";
    code_or_module: string;
    params: Record<string, unknown>;
  }) =>
    rawRequest<Record<string, unknown>>("/strategies", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  startStrategy: (strategyId: string, symbol: string) =>
    rawRequest<StrategyCycleResponse>(
      `/strategies/${encodeURIComponent(strategyId)}/start?symbol=${encodeURIComponent(symbol)}`,
      { method: "POST" }
    ),

  stepStrategy: (strategyId: string, symbol: string) =>
    rawRequest<StrategyCycleResponse>(
      `/strategies/${encodeURIComponent(strategyId)}/step?symbol=${encodeURIComponent(symbol)}`,
      { method: "POST" }
    ),

  stopStrategy: (strategyId: string) =>
    rawRequest<{ strategy_id: string; running: boolean }>(
      `/strategies/${encodeURIComponent(strategyId)}/stop`,
      { method: "POST" }
    ),

  getBacktests: () => rawRequest<BacktestSummaryItem[]>("/backtests"),

  getBacktestDetail: (backtestId: string) =>
    rawRequest<BacktestDetailResponse>(`/backtests/${encodeURIComponent(backtestId)}`),

  runBacktest: (payload: {
    strategy_id?: string;
    builtin_name?: string;
    symbols: string[];
    n_bars: number;
    seed: number;
    initial_capital: string;
    params: Record<string, unknown>;
  }) =>
    rawRequest<BacktestRunResponse>("/backtests", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  fetchBacktestReportHtml: async (backtestId: string): Promise<string> => {
    const token = useAuthStore.getState().accessToken;
    const res = await fetch(
      `${API_BASE}/backtests/${encodeURIComponent(backtestId)}/report`,
      { headers: token ? { Authorization: `Bearer ${token}` } : {} }
    );
    if (!res.ok) throw new Error(`Failed to fetch report (${res.status})`);
    return res.text();
  },

  getSimulationStatus: () => rawRequest<SimulationStatus>("/simulation/status"),

  getScenarios: () => rawRequest<{ code: string; name: string }[]>("/simulation/scenarios"),

  controlSimulation: (payload: {
    action: "play" | "pause" | "step" | "set_speed" | "reset";
    speed_multiplier?: number;
    seed?: number;
    scenario?: string;
    steps?: number;
  }) =>
    rawRequest<SimulationStatus>("/simulation/control", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  // Phase 8 Surveillance, Multi-Market, Price Alerts & Admin
  getSurveillanceAlerts: (filters?: {
    q?: string;
    alert_type?: string;
    severity?: string;
    status?: string;
  }) => {
    const qs = new URLSearchParams();
    if (filters?.q) qs.set("q", filters.q);
    if (filters?.alert_type) qs.set("alert_type", filters.alert_type);
    if (filters?.severity) qs.set("severity", filters.severity);
    if (filters?.status) qs.set("status", filters.status);
    return rawRequest<SurveillanceAlertItem[]>(`/surveillance/alerts?${qs.toString()}`);
  },

  scanSurveillance: () =>
    rawRequest<{ scanned_events: number; total_detected: number; newly_persisted: number }>(
      "/surveillance/scan",
      { method: "POST" }
    ),

  evaluateSurveillance: (seed = 42) =>
    rawRequest<SurveillanceEvaluationReport>(`/surveillance/evaluate?seed=${seed}`, {
      method: "POST",
    }),

  investigateAlert: (alertId: string, status: string, note: string) =>
    rawRequest<{ id: string; status: string; investigation_history: unknown[] }>(
      `/surveillance/alerts/${encodeURIComponent(alertId)}`,
      { method: "PATCH", body: JSON.stringify({ status, note }) }
    ),

  getMarketProfiles: () => rawRequest<MarketProfileItem[]>("/markets/profiles"),

  computeCombinedValuation: (payload: {
    target_currency: string;
    fx_base: string;
    fx_quote: string;
    fx_rate: string;
    fx_timestamp: string;
  }) =>
    rawRequest<CombinedValuationResponse>("/accounts/combined-valuation", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  getPriceAlerts: () => rawRequest<PriceAlertItem[]>("/price-alerts"),

  createPriceAlert: (payload: {
    symbol: string;
    condition: "ABOVE" | "BELOW";
    target_price: string;
  }) =>
    rawRequest<PriceAlertItem>("/price-alerts", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  evaluatePriceAlerts: () =>
    rawRequest<{ checked_at: string; triggered_ids: string[] }>("/price-alerts/evaluate", {
      method: "POST",
    }),

  deletePriceAlert: (alertId: string) =>
    rawRequest<{ deleted: string }>(`/price-alerts/${encodeURIComponent(alertId)}`, {
      method: "DELETE",
    }),

  getAdminHealth: () => rawRequest<AdminHealthResponse>("/admin/health"),

  getAdminUsers: () => rawRequest<AdminUserItem[]>("/admin/users"),

  updateAdminUser: (userId: string, payload: { is_active?: boolean; role?: string }) =>
    rawRequest<Record<string, unknown>>(`/admin/users/${encodeURIComponent(userId)}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),

  toggleSymbolHalt: (symbol: string, is_halted: boolean) =>
    rawRequest<{ symbol: string; is_halted: boolean }>(
      `/admin/instruments/${encodeURIComponent(symbol)}/halt`,
      { method: "POST", body: JSON.stringify({ is_halted }) }
    ),

  updateExchangeFees: (code: string, maker_fee_bps: string, taker_fee_bps: string) =>
    rawRequest<Record<string, unknown>>(
      `/admin/exchanges/${encodeURIComponent(code)}/fees`,
      { method: "PUT", body: JSON.stringify({ maker_fee_bps, taker_fee_bps }) }
    ),

  getAuditLogs: (limit = 50) => rawRequest<AuditLogItem[]>(`/admin/audit-logs?limit=${limit}`),

  // Phase 9 Stretch
  getExternalQuotes: (symbols = "AAPL,MSFT,RELIANCE") =>
    rawRequest<ExternalQuotesResponse>(
      `/stretch/providers/quotes?symbols=${encodeURIComponent(symbols)}`
    ),

  evaluateTimeAwareML: (payload: {
    symbol: string;
    model_name: "logistic_regression" | "random_forest" | "gradient_boosting";
    source: "SAMPLE_CSV" | "SYNTHETIC";
    n_bars: number;
    seed: number;
  }) =>
    rawRequest<TimeAwareMLResponse>("/stretch/ml/evaluate", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  getMarketNews: () => rawRequest<NewsFeedResponse>("/stretch/news"),
};

export function buildWsUrl(path: string, token: string): string {
  const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
  return `${proto}//${window.location.host}${path}?token=${encodeURIComponent(token)}`;
}
