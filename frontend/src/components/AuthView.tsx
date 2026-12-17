import { useState, type FormEvent } from "react";
import { Lock, ShieldCheck, UserPlus } from "lucide-react";
import { apiClient, ApiClientError } from "../lib/apiClient";
import { useAuthStore } from "../store/useAuthStore";

export function AuthView() {
  const setAuth = useAuthStore((s) => s.setAuth);
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [username, setUsername] = useState("demo");
  const [password, setPassword] = useState("DemoPass123!");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setLoading(true);
    setError(null);
    try {
      const res =
        mode === "login"
          ? await apiClient.login(username.trim(), password)
          : await apiClient.register(email.trim(), username.trim(), password);
      setAuth(res);
    } catch (err) {
      if (err instanceof ApiClientError) {
        setError(`${err.code}: ${err.message}`);
      } else {
        setError("Unable to reach authentication server");
      }
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="flex min-h-screen items-center justify-center bg-slate-950 px-4">
      <div className="w-full max-w-md rounded-lg border border-slate-800 bg-slate-900 p-6 shadow-2xl">
        <div className="mb-6 flex items-center justify-between">
          <div>
            <h1 className="text-xl font-bold tracking-tight text-slate-100">TRADEX PRO</h1>
            <p className="text-xs text-slate-400">
              Research-Grade Electronic Trading Simulator · Virtual Money Only
            </p>
          </div>
          <ShieldCheck className="h-7 w-7 text-cyan-400" />
        </div>

        <div className="mb-4 grid grid-cols-2 gap-2 rounded bg-slate-950 p-1">
          <button
            type="button"
            onClick={() => {
              setMode("login");
              setError(null);
            }}
            className={`rounded py-1.5 text-xs font-semibold transition ${
              mode === "login" ? "bg-cyan-600 text-white" : "text-slate-400 hover:text-slate-200"
            }`}
          >
            Sign In
          </button>
          <button
            type="button"
            onClick={() => {
              setMode("register");
              setUsername("");
              setPassword("");
              setError(null);
            }}
            className={`rounded py-1.5 text-xs font-semibold transition ${
              mode === "register"
                ? "bg-cyan-600 text-white"
                : "text-slate-400 hover:text-slate-200"
            }`}
          >
            Register
          </button>
        </div>

        <form onSubmit={handleSubmit} className="space-y-3">
          {mode === "register" ? (
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-300">Email</label>
              <input
                type="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="trader@university.edu"
                className="w-full rounded border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 focus:border-cyan-500 focus:outline-none"
              />
            </div>
          ) : null}

          <div>
            <label className="mb-1 block text-xs font-medium text-slate-300">
              {mode === "login" ? "Username or Email" : "Username"}
            </label>
            <input
              type="text"
              required
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              className="w-full rounded border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 focus:border-cyan-500 focus:outline-none"
            />
          </div>

          <div>
            <label className="mb-1 block text-xs font-medium text-slate-300">Password</label>
            <input
              type="password"
              required
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className="w-full rounded border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 focus:border-cyan-500 focus:outline-none"
            />
          </div>

          {error ? (
            <div className="rounded border border-red-900 bg-red-950/60 p-2.5 text-xs text-red-300">
              {error}
            </div>
          ) : null}

          <button
            type="submit"
            disabled={loading}
            className="flex w-full items-center justify-center gap-2 rounded bg-cyan-600 px-4 py-2 text-sm font-semibold text-white transition hover:bg-cyan-500 disabled:opacity-50"
          >
            {mode === "login" ? <Lock className="h-4 w-4" /> : <UserPlus className="h-4 w-4" />}
            {loading ? "Authenticating..." : mode === "login" ? "Login to Terminal" : "Create Demo Account"}
          </button>
        </form>

        {mode === "login" ? (
          <div className="mt-4 flex items-center justify-between rounded border border-slate-800 bg-slate-950 px-3 py-2 text-[11px] text-slate-400">
            <span>Seeded Demo User: demo / DemoPass123!</span>
            <button
              type="button"
              onClick={() => {
                setUsername("demo");
                setPassword("DemoPass123!");
              }}
              className="font-semibold text-cyan-400 hover:underline"
            >
              Fill Demo
            </button>
          </div>
        ) : null}
      </div>
    </div>
  );
}
