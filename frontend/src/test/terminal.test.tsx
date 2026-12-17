import { fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { DashboardWidgets } from "../components/DashboardWidgets";
import { OpenOrdersTable } from "../components/OpenOrdersTable";
import { OrderBookViews } from "../components/OrderBookViews";
import {
  computeBollinger,
  computeEMA,
  computeRSI,
  computeVWAP,
} from "../lib/indicators";
import type { CandleItem, L2BookSnapshot, L3BookSnapshot, OrderItem } from "../types/api";

function renderWithQuery(ui: React.ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>);
}

function makeCandles(count = 30): CandleItem[] {
  const out: CandleItem[] = [];
  const base = Date.UTC(2026, 0, 1, 9, 30, 0);
  for (let i = 0; i < count; i++) {
    const px = 100 + i * 0.5;
    out.push({
      timestamp: new Date(base + i * 60_000).toISOString(),
      open: (px - 0.2).toFixed(2),
      high: (px + 0.4).toFixed(2),
      low: (px - 0.4).toFixed(2),
      close: px.toFixed(2),
      volume: String(100 + i * 5),
      data_source: "SYNTHETIC",
    });
  }
  return out;
}

describe("Phase 7 Full Trading Terminal Components", () => {
  it("computes VWAP, EMA, Bollinger Bands, and RSI indicators accurately", () => {
    const candles = makeCandles(30);
    const ema = computeEMA(candles, 12);
    const vwap = computeVWAP(candles);
    const bb = computeBollinger(candles, 20, 2);
    const rsi = computeRSI(candles, 14);

    expect(ema).toHaveLength(30);
    expect(vwap).toHaveLength(30);
    expect(bb.upper).toHaveLength(11);
    expect(bb.upper[0].value).toBeGreaterThan(bb.middle[0].value);
    expect(bb.lower[0].value).toBeLessThan(bb.middle[0].value);
    expect(rsi).toHaveLength(16);
    // Strictly rising series should have RSI close to 100
    expect(rsi[rsi.length - 1].value).toBeGreaterThan(90);
  });

  it("switches cleanly between L1, L2, L3, Depth, and Heatmap order book views", () => {
    const l2: L2BookSnapshot = {
      symbol: "AAPL",
      data_source: "SIMULATED",
      bids: [{ price: "224.90", qty: "30", order_count: 2 }],
      asks: [{ price: "225.10", qty: "20", order_count: 1 }],
      last_trade_price: "225.00",
      sequence_number: 12,
      timestamp_ns: 1000,
    };
    const l3: L3BookSnapshot = {
      symbol: "AAPL",
      data_source: "SIMULATED",
      bids: [
        {
          order_id: "ord-bid-1",
          participant_id: "part-mm",
          price: "224.90",
          visible_qty: "30",
          sequence_number: 10,
        },
      ],
      asks: [
        {
          order_id: "ord-ask-1",
          participant_id: "part-mm",
          price: "225.10",
          visible_qty: "20",
          sequence_number: 11,
        },
      ],
      last_trade_price: "225.00",
      sequence_number: 12,
      timestamp_ns: 1000,
    };

    renderWithQuery(
      <OrderBookViews
        bookL2={l2}
        bookL3={l3}
        isLoadingL2={false}
        isLoadingL3={false}
        errorL2={null}
        errorL3={null}
      />
    );

    fireEvent.click(screen.getByRole("button", { name: "L1" }));
    expect(screen.getByText(/Best Bid/i)).toBeInTheDocument();
    expect(screen.getByText(/Bid Imbalance/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "L3" }));
    expect(screen.getAllByText(/FIFO Queue/i)).toHaveLength(2);
    expect(screen.getByText("ord-bid-1")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Depth" }));
    expect(screen.getByText(/Cumulative Depth Curve/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Heatmap" }));
    expect(screen.getByText(/Order Book Heatmap/i)).toBeInTheDocument();
  });

  it("renders DashboardWidgets and filters Open vs Order History with Amend toggle", () => {
    const orders: OrderItem[] = [
      {
        id: "o-open",
        symbol: "AAPL",
        account_id: "acct-usd",
        participant_id: "part-demo",
        side: "BUY",
        order_type: "LIMIT",
        tif: "GTC",
        status: "OPEN",
        price: "220.00",
        stop_price: null,
        qty: "10",
        filled_qty: "0",
        sequence_number: 1,
        is_duplicate: false,
        reject_reason: null,
        created_at: new Date().toISOString(),
      },
      {
        id: "o-filled",
        symbol: "RELIANCE",
        account_id: "acct-inr",
        participant_id: "part-demo",
        side: "SELL",
        order_type: "MARKET",
        tif: "IOC",
        status: "FILLED",
        price: null,
        stop_price: null,
        qty: "5",
        filled_qty: "5",
        sequence_number: 2,
        is_duplicate: false,
        reject_reason: null,
        created_at: new Date().toISOString(),
      },
    ];

    renderWithQuery(
      <>
        <DashboardWidgets
          instrument={{
            id: "i-aapl",
            symbol: "AAPL",
            exchange_code: "NASDAQ",
            market_code: "US",
            currency: "USD",
            tick_size: "0.01",
            lot_size: "1",
            price_band_pct: "0.20",
            is_halted: false,
            data_source_label: "SYNTHETIC",
          }}
          book={undefined}
          accounts={[]}
          simStatus={{
            running: false,
            speed_multiplier: 1,
            step_count: 5,
            seed: 42,
            scenario: "FLASH_CRASH",
            regime: "FLASH_CRASH",
            data_source: "SIMULATED",
          }}
        />
        <OpenOrdersTable orders={orders} isLoading={false} error={null} mode="open" />
      </>
    );

    expect(screen.getByText(/Scenario: FLASH_CRASH/i)).toBeInTheDocument();
    expect(screen.getByText("AAPL")).toBeInTheDocument();
    expect(screen.queryByText("RELIANCE")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Amend/i }));
    expect(screen.getByLabelText("Amend Qty")).toBeInTheDocument();
    expect(screen.getByLabelText("Amend Price")).toBeInTheDocument();
  });
});
