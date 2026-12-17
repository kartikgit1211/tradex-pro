import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AuthView } from "./components/AuthView";
import { TradingDashboard } from "./components/TradingDashboard";
import { useAuthStore } from "./store/useAuthStore";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: 1,
      staleTime: 1000,
    },
  },
});

export function App() {
  const accessToken = useAuthStore((s) => s.accessToken);
  return (
    <QueryClientProvider client={queryClient}>
      {accessToken ? <TradingDashboard /> : <AuthView />}
    </QueryClientProvider>
  );
}

export default App;
