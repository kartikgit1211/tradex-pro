import { create } from "zustand";
import type { AuthTokenResponse, UserProfile } from "../types/api";

interface AuthState {
  accessToken: string | null;
  refreshToken: string | null;
  user: UserProfile | null;
  selectedSymbol: string;
  ticketPrice: string;
  setAuth: (data: AuthTokenResponse) => void;
  clearAuth: () => void;
  setSelectedSymbol: (symbol: string) => void;
  setTicketPrice: (price: string) => void;
}

const STORAGE_KEY = "tradex_pro_auth_v1";

function loadInitial(): Pick<AuthState, "accessToken" | "refreshToken" | "user"> {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return { accessToken: null, refreshToken: null, user: null };
    const parsed = JSON.parse(raw);
    return {
      accessToken: parsed.accessToken ?? null,
      refreshToken: parsed.refreshToken ?? null,
      user: parsed.user ?? null,
    };
  } catch {
    return { accessToken: null, refreshToken: null, user: null };
  }
}

const initial = loadInitial();

export const useAuthStore = create<AuthState>((set) => ({
  accessToken: initial.accessToken,
  refreshToken: initial.refreshToken,
  user: initial.user,
  selectedSymbol: "AAPL",
  ticketPrice: "",
  setAuth: (data) => {
    const next = {
      accessToken: data.access_token,
      refreshToken: data.refresh_token,
      user: data.user,
    };
    try {
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify(next));
    } catch {
      // ignore storage errors
    }
    set(next);
  },
  clearAuth: () => {
    try {
      window.localStorage.removeItem(STORAGE_KEY);
    } catch {
      // ignore storage errors
    }
    set({ accessToken: null, refreshToken: null, user: null });
  },
  setSelectedSymbol: (symbol) => set({ selectedSymbol: symbol, ticketPrice: "" }),
  setTicketPrice: (price) => set({ ticketPrice: price }),
}));
