import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Pause, Play, RotateCcw, SkipForward } from "lucide-react";
import { apiClient, ApiClientError } from "../lib/apiClient";
import type { SimulationStatus } from "../types/api";

interface SimulationToolbarProps {
  status: SimulationStatus | undefined;
  scenarios: { code: string; name: string }[];
}

export function SimulationToolbar({ status, scenarios }: SimulationToolbarProps) {
  const queryClient = useQueryClient();
  const [seedInput, setSeedInput] = useState(String(status?.seed ?? 42));
  const [scenarioInput, setScenarioInput] = useState(status?.scenario ?? "NORMAL");
  const [errMsg, setErrMsg] = useState<string | null>(null);

  const ctrlMut = useMutation({
    mutationFn: apiClient.controlSimulation,
    onSuccess: () => {
      setErrMsg(null);
      void queryClient.invalidateQueries({ queryKey: ["sim-status"] });
      void queryClient.invalidateQueries({ queryKey: ["book"] });
      void queryClient.invalidateQueries({ queryKey: ["trades"] });
      void queryClient.invalidateQueries({ queryKey: ["accounts"] });
      void queryClient.invalidateQueries({ queryKey: ["positions"] });
      void queryClient.invalidateQueries({ queryKey: ["orders"] });
    },
    onError: (err) => {
      if (err instanceof ApiClientError) {
        setErrMsg(`${err.code}: ${err.message}`);
      } else {
        setErrMsg("Simulation command failed");
      }
    },
  });

  const running = status?.running ?? false;

  return (
    <div className="flex flex-wrap items-center gap-2 rounded-md border border-slate-800 bg-slate-900 px-3 py-2 text-xs">
      <div className="flex items-center gap-1.5">
        <span
          className={`h-2 w-2 rounded-full ${running ? "bg-emerald-400 animate-pulse" : "bg-amber-400"}`}
        />
        <span className="font-semibold text-slate-200">{running ? "RUNNING" : "PAUSED"}</span>
        <span className="font-mono-num text-slate-400">
          Step {status?.step_count ?? 0} · {status?.regime ?? "NORMAL"}
        </span>
      </div>

      <div className="h-4 w-px bg-slate-800" />

      <div className="flex items-center gap-1">
        <button
          type="button"
          disabled={ctrlMut.isPending}
          onClick={() => ctrlMut.mutate({ action: running ? "pause" : "play" })}
          className="inline-flex items-center gap-1 rounded bg-cyan-600 px-2.5 py-1 font-semibold text-white hover:bg-cyan-500 disabled:opacity-50"
        >
          {running ? <Pause className="h-3.5 w-3.5" /> : <Play className="h-3.5 w-3.5" />}
          {running ? "Pause" : "Play"}
        </button>

        <button
          type="button"
          disabled={ctrlMut.isPending}
          onClick={() => ctrlMut.mutate({ action: "step", steps: 1 })}
          className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-800 px-2.5 py-1 font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50"
        >
          <SkipForward className="h-3.5 w-3.5" />
          Step
        </button>
      </div>

      <div className="flex items-center gap-1">
        <span className="text-slate-400">Speed</span>
        {[0.5, 1, 2, 5].map((spd) => (
          <button
            key={spd}
            type="button"
            disabled={ctrlMut.isPending}
            onClick={() => ctrlMut.mutate({ action: "set_speed", speed_multiplier: spd })}
            className={`rounded px-2 py-0.5 font-mono-num ${
              status?.speed_multiplier === spd
                ? "bg-cyan-900 text-cyan-200 border border-cyan-700"
                : "bg-slate-950 text-slate-400 border border-slate-800 hover:text-slate-200"
            }`}
          >
            {spd}x
          </button>
        ))}
      </div>

      <div className="flex items-center gap-1.5">
        <label className="text-slate-400">Seed</label>
        <input
          type="number"
          min={1}
          value={seedInput}
          onChange={(e) => setSeedInput(e.target.value)}
          className="font-mono-num w-16 rounded border border-slate-700 bg-slate-950 px-2 py-0.5 text-slate-100"
        />
        <select
          value={scenarioInput}
          onChange={(e) => setScenarioInput(e.target.value)}
          className="rounded border border-slate-700 bg-slate-950 px-2 py-0.5 text-slate-100"
        >
          {(scenarios.length > 0
            ? scenarios
            : [{ code: "NORMAL", name: "Normal" }]
          ).map((sc) => (
            <option key={sc.code} value={sc.code}>
              {sc.name}
            </option>
          ))}
        </select>
        <button
          type="button"
          disabled={ctrlMut.isPending}
          onClick={() =>
            ctrlMut.mutate({
              action: "reset",
              seed: Math.max(1, Number(seedInput) || 42),
              scenario: scenarioInput,
            })
          }
          className="inline-flex items-center gap-1 rounded border border-amber-800/70 bg-amber-950/40 px-2.5 py-1 font-medium text-amber-300 hover:bg-amber-900/50 disabled:opacity-50"
        >
          <RotateCcw className="h-3.5 w-3.5" />
          Reset
        </button>
      </div>

      {errMsg ? <span className="text-red-400">{errMsg}</span> : null}
    </div>
  );
}
