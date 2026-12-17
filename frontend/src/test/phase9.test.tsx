import { render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StretchLabPanel } from "../components/StretchLabPanel";

function renderWithQuery(ui: React.ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>);
}

describe("Phase 9 StretchLabPanel", () => {
  it("renders external data attribution, news unavailable fallback, and time-aware ML controls", () => {
    renderWithQuery(<StretchLabPanel selectedSymbol="AAPL" />);
    expect(screen.getByText(/Time-Aware ML Analytics \(AAPL\)/i)).toBeInTheDocument();
    expect(screen.getByLabelText("ML Model Select")).toBeInTheDocument();
    expect(screen.getByLabelText("ML Data Source Select")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /Train & Evaluate \(Time-Aware\)/i })
    ).toBeInTheDocument();
    expect(screen.getByText("Market News Feed")).toBeInTheDocument();
    expect(screen.getByText("UNAVAILABLE")).toBeInTheDocument();
  });
});
