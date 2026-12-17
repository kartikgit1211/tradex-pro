export interface ApiErrorDetail {
  code: string;
  message: string;
  request_id?: string;
  details?: Record<string, unknown>;
}

export interface UserProfile {
  id: string;
  email: string;
  username: string;
  role: string;
  is_active: boolean;
  participant_id?: string | null;
}

export interface AuthTokenResponse {
  access_token: string;
  refresh_token: string;
  token_type: string;
  expires_in: number;
  user: UserProfile;
}

export interface Instrument {
  id: string;
  symbol: string;
  exchange_code: string;
  market_code: string;
  currency: string;
  tick_size: string;
  lot_size: string;
  price_band_pct: string;
  is_halted: boolean;
  data_source_label: string;
}

export interface BookLevel {
  price: string;
  qty: string;
  order_count: number;
}

export interface L2BookSnapshot {
  symbol: string;
  data_source: string;
  bids: BookLevel[];
  asks: BookLevel[];
  last_trade_price: string | null;
  sequence_number: number;
  timestamp_ns: number;
}

export interface TradeItem {
  id: string;
  symbol: string;
  price: string;
  qty: string;
  side?: string | null;
  maker_order_id: string;
  taker_order_id: string;
  sequence_number: number;
  executed_at: string;
  data_source: string;
}

export interface CandleItem {
  timestamp: string;
  open: string;
  high: string;
  low: string;
  close: string;
  volume: string;
  data_source: string;
}

export interface OrderItem {
  id: string;
  symbol: string;
  account_id: string;
  participant_id: string;
  side: "BUY" | "SELL";
  order_type: string;
  tif: string;
  status: string;
  price: string | null;
  stop_price: string | null;
  qty: string;
  filled_qty: string;
  sequence_number: number;
  is_duplicate: boolean;
  reject_reason: string | null;
  created_at: string;
}

export interface AccountItem {
  id: string;
  participant_id: string;
  market_code: string;
  currency: string;
  cash_balance: string;
  reserved_cash: string;
  buying_power: string;
  equity: string;
  total_realized_pnl: string;
  total_unrealized_pnl: string;
  total_fees: string;
  is_margin_enabled: boolean;
}

export interface PositionItem {
  symbol: string;
  currency: string;
  qty: string;
  reserved_qty: string;
  avg_cost: string;
  mark_price: string;
  unrealized_pnl: string;
  realized_pnl: string;
}

export interface SimulationStatus {
  running: boolean;
  speed_multiplier: number;
  step_count: number;
  seed: number;
  scenario: string;
  regime: string;
  data_source: string;
}

export interface PaginatedResponse<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
}

export interface L3OrderItem {
  order_id: string;
  participant_id: string;
  price: string;
  visible_qty: string;
  sequence_number: number;
}

export interface L3BookSnapshot {
  symbol: string;
  data_source: string;
  bids: L3OrderItem[];
  asks: L3OrderItem[];
  last_trade_price: string | null;
  sequence_number: number;
  timestamp_ns: number;
}

export interface LedgerEntryItem {
  id: number;
  tx_group_id: string;
  account_id: string;
  entry_type: string;
  ledger_account: string;
  debit: string;
  credit: string;
  currency: string;
  reference_id: string;
  created_at: string;
}

export interface RiskLimitsItem {
  max_order_qty: string;
  max_order_notional: string;
  max_position_qty: string;
  max_gross_exposure: string;
  price_band_pct: string;
  max_orders_per_window: number;
}

export interface AccountRiskSummary {
  account_id: string;
  currency: string;
  equity: string;
  gross_exposure: string;
  net_exposure: string;
  leverage: string;
  max_single_symbol_weight: string;
  concentration_hhi: string;
  limits: RiskLimitsItem;
}

export interface RiskEventItem {
  id: string;
  account_id: string;
  rule_name: string;
  severity: string;
  action_taken: string;
  details: string;
  created_at: string;
}

export interface RiskSummaryResponse {
  accounts: AccountRiskSummary[];
  recent_risk_events: RiskEventItem[];
}

export interface UserStrategyItem {
  id: string;
  name: string;
  strategy_type: "BUILTIN" | "SANDBOXED_USER";
  code_or_module: string;
  params: Record<string, unknown>;
  running: boolean;
  symbol?: string | null;
  live_pnl: string;
  equity: string;
  position_qty: string;
  trades_count: number;
  logs: string[];
  created_at: string;
}

export interface StrategiesListResponse {
  builtins: string[];
  user_strategies: UserStrategyItem[];
}

export interface StrategyCycleResponse {
  strategy_id: string;
  running: boolean;
  symbol: string;
  live_pnl: string;
  equity: string;
  position_qty: string;
  trades_count: number;
  unrealized_pnl?: string;
  logs: string[];
}

export interface BacktestSummaryItem {
  id: string;
  strategy_id: string;
  status: string;
  data_source: string;
  seed: number | null;
  metrics: Record<string, string | number>;
  created_at: string;
}

export interface BacktestRunResponse {
  id: string;
  strategy_name: string;
  data_source: string;
  symbols: string[];
  metrics: Record<string, string | number>;
  equity_curve: { timestamp: string; equity: string; drawdown_pct: number }[];
  n_trades: number;
  assumptions: Record<string, string>;
}

export interface BacktestDetailResponse {
  id: string;
  status: string;
  data_source: string;
  config: { symbols: string[]; params: Record<string, unknown> };
  metrics: Record<string, string | number>;
  trades: {
    id: string;
    symbol: string;
    side: string;
    qty: string;
    price: string;
    slippage: string;
    fee: string;
    pnl: string;
    executed_at: string;
  }[];
}

export interface SurveillanceAlertItem {
  id: string;
  event_id: string;
  participant_id: string;
  symbol: string;
  alert_type: string;
  rule_name: string;
  severity: "LOW" | "MEDIUM" | "HIGH" | "CRITICAL" | string;
  status: "OPEN" | "INVESTIGATING" | "DISMISSED" | "ESCALATED" | string;
  evidence: Record<string, unknown>;
  investigation_history: {
    timestamp: string;
    actor: string;
    status: string;
    note: string;
  }[];
  detected_at: string;
}

export interface SurveillanceEvaluationReport {
  seed: number;
  data_source: string;
  total_events: number;
  honest_participants_evaluated: number;
  overall_precision: number;
  overall_recall: number;
  overall_f1: number;
  overall_false_positive_rate: number;
  per_rule: {
    alert_type: string;
    true_positives: number;
    false_positives: number;
    false_negatives: number;
    precision: number;
    recall: number;
    f1_score: number;
    false_positive_rate: number;
  }[];
  disclaimer: string;
}

export interface MarketProfileItem {
  market_code: string;
  name: string;
  exchanges: string[];
  currency: string;
  timezone: string;
  local_time: string;
  session_status: string;
  is_open: boolean;
  pre_open: string;
  regular_hours: string;
  holidays: string[];
  data_source: string;
}

export interface PriceAlertItem {
  id: string;
  symbol: string;
  condition: "ABOVE" | "BELOW";
  target_price: string;
  status: "ACTIVE" | "TRIGGERED";
  triggered_price: string | null;
  triggered_at: string | null;
  created_at: string;
}

export interface CombinedValuationResponse {
  target_currency: string;
  native_balances: Record<string, string>;
  converted_components: Record<string, string>;
  combined_total: string;
  fx_rates_used: Record<string, { rate: string; as_of: string; source: string }>;
}

export interface AdminUserItem {
  id: string;
  email: string;
  username: string;
  role: string;
  is_active: boolean;
  created_at: string;
}

export interface AdminHealthResponse {
  status: string;
  database: string;
  sim_running: boolean;
  sim_step_count: number;
  sim_scenario: string;
  matching_events_count: number;
  total_orders: number;
  total_trades: number;
  open_surveillance_alerts: number;
  exchanges: { code: string; maker_fee_bps: string; taker_fee_bps: string }[];
  data_source: string;
}

export interface AuditLogItem {
  id: string;
  actor_user_id: string | null;
  action: string;
  resource_type: string;
  resource_id: string;
  ip_address: string;
  outcome: string;
  metadata: string;
  created_at: string;
}

export interface ExternalQuoteItem {
  symbol: string;
  price: string;
  as_of: string;
  data_source: string;
  attribution: string;
  age_seconds: number;
  is_stale: boolean;
  from_cache: boolean;
  execution_note: string;
}

export interface ExternalQuotesResponse {
  quotes: ExternalQuoteItem[];
  health: {
    provider_name: string;
    status: string;
    attribution: string;
    last_success_iso: string | null;
    last_error: string | null;
    cache_hits: number;
    cache_misses: number;
    rate_limit_blocks: number;
    retry_count: number;
    freshness_max_age_sec: number;
  };
}

export interface TimeAwareMLResponse {
  symbol: string;
  model_name: string;
  data_source: string;
  split_method: string;
  n_train: number;
  n_test: number;
  accuracy: number;
  balanced_accuracy: number;
  baseline_majority_accuracy: number;
  precision: number;
  recall: number;
  f1_score: number;
  roc_auc: number | null;
  brier_score: number;
  cv_accuracy_mean: number;
  cv_accuracy_std: number;
  feature_importance: Record<string, number>;
  latest_prob_up: number;
  latest_prediction: string;
  latest_entropy_uncertainty: number;
  latest_confidence: number;
  mean_test_entropy: number;
  disclaimer: string;
}

export interface NewsFeedResponse {
  status: "AVAILABLE" | "UNAVAILABLE";
  attribution: string;
  fetched_at: string;
  reason: string | null;
  headlines: { title: string; source: string; url: string; published_at: string }[];
}
