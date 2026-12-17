import { render, screen, fireEvent } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AuthView } from "../components/AuthView";
import { OrderBookLadder } from "../components/OrderBookLadder";
import { PortfolioPanel } from "../components/PortfolioPanel";
import { useAuthStore } from "../store/useAuthStore";

function renderWithQuery(ui: React.ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>);
}

describe("Phase 5 Minimal Dashboard Components", () => {
  beforeEach(() => {
    useAuthStore.getState().clearAuth();
  });

  it("renders AuthView login/register toggle and demo credentials helper", () => {
    renderWithQuery(<AuthView />);
    expect(screen.getByText("TRADEX PRO")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Login to Terminal/i })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Register/i }));
    expect(screen.getByRole("button", { name: /Create Demo Account/i })).toBeInTheDocument();
  });

  it("renders OrderBookLadder loading, error, empty, and click-to-fill price states", () => {
    const { rerender } = renderWithQuery(
      <OrderBookLadder book={undefined} isLoading={true} error={null} />
    );
    expect(screen.getByText(/Loading/i)).toBeInTheDocument();

    rerender(
      <QueryClientProvider client={new QueryClient()}>
        <OrderBookLadder book={undefined} isLoading={false} error="Book unavailable" />
      </QueryClientProvider>
    );
    expect(screen.getByText("Book unavailable")).toBeInTheDocument();

    rerender(
      <QueryClientProvider client={new QueryClient()}>
        <OrderBookLadder
          book={{
            symbol: "AAPL",
            data_source: "SIMULATED",
            bids: [{ price: "224.95", qty: "25", order_count: 1 }],
            asks: [{ price: "225.05", qty: "25", order_count: 1 }],
            last_trade_price: "225.00",
            sequence_number: 10,
            timestamp_ns: 1,
          }}
          isLoading={false}
          error={null}
        />
      </QueryClientProvider>
    );
    expect(screen.getByText("SIMULATED")).toBeInTheDocument();
    fireEvent.click(screen.getByText("225.05"));
    expect(useAuthStore.getState().ticketPrice).toBe("225.05");
  });

  it("renders PortfolioPanel with segregated INR and USD accounts", () => {
    renderWithQuery(
      <PortfolioPanel
        accounts={[
          {
            id: "a-inr",
            participant_id: "p1",
            market_code: "IN",
            currency: "INR",
            cash_balance: "1000000",
            reserved_cash: "0",
            buying_power: "1000000",
            equity: "1000000",
            total_realized_pnl: "0",
            total_unrealized_pnl: "0",
            total_fees: "0",
            is_margin_enabled: false,
          },
          {
            id: "a-usd",
            participant_id: "p1",
            market_code: "US",
            currency: "USD",
            cash_balance: "25000",
            reserved_cash: "0",
            buying_power: "25000",
            equity: "25000",
            total_realized_pnl: "0",
            total_unrealized_pnl: "0",
            total_fees: "0",
            is_margin_enabled: false,
          },
        ]}
        positions={[]}
        isLoading={false}
        error={null}
      />
    );
    expect(screen.getByText(/IN · INR/)).toBeInTheDocument();
    expect(screen.getByText(/US · USD/)).toBeInTheDocument();
    expect(screen.getByText(/No open positions yet/i)).toBeInTheDocument();
  });
});
