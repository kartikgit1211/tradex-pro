import { render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AdminPanel } from "../components/AdminPanel";
import { AlertsAndMarketsPanel } from "../components/AlertsAndMarketsPanel";
import { SurveillancePanel } from "../components/SurveillancePanel";
import { useAuthStore } from "../store/useAuthStore";

function renderWithQuery(ui: React.ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>);
}

describe("Phase 8 Surveillance, Multi-Market & Admin Components", () => {
  beforeEach(() => {
    useAuthStore.getState().clearAuth();
  });

  it("blocks SurveillancePanel and AdminPanel cleanly for non-ADMIN users", () => {
    useAuthStore.setState({
      user: {
        id: "u1",
        email: "demo@tradex.local",
        username: "demo",
        role: "USER",
        is_active: true,
      },
    });
    renderWithQuery(
      <>
        <SurveillancePanel />
        <AdminPanel instruments={[]} />
      </>
    );
    expect(screen.getByText(/Sign in with ADMIN role/i)).toBeInTheDocument();
    expect(screen.getByText(/Admin privileges required/i)).toBeInTheDocument();
  });

  it("renders Surveillance dashboard search/filters and evaluation action for ADMIN", () => {
    useAuthStore.setState({
      user: {
        id: "u-admin",
        email: "admin@tradex.local",
        username: "admin",
        role: "ADMIN",
        is_active: true,
      },
    });
    renderWithQuery(<SurveillancePanel />);
    expect(screen.getByRole("button", { name: /Run Synthetic Evaluation/i })).toBeInTheDocument();
    expect(screen.getByLabelText("Search Alerts")).toBeInTheDocument();
    expect(screen.getByLabelText("Alert Severity Filter")).toBeInTheDocument();
  });

  it("renders explicit FX converter and Price Alerts UI in AlertsAndMarketsPanel", () => {
    renderWithQuery(<AlertsAndMarketsPanel instruments={[]} selectedSymbol="AAPL" />);
    expect(screen.getByText(/INR and USD ledgers remain strictly isolated/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Create Price Alert/i })).toBeInTheDocument();
  });
});
