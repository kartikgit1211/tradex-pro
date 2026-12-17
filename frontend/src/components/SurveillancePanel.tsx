import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Activity, Search } from "lucide-react";
import { apiClient, ApiClientError } from "../lib/apiClient";
import { useAuthStore } from "../store/useAuthStore";
import type { SurveillanceEvaluationReport } from "../types/api";
import { Panel } from "./ui/Panel";

const SEVERITY_COLORS: Record<string, string> = {
  CRITICAL: "border-red-700 bg-red-950/70 text-red-300",
  HIGH: "border-amber-700 bg-amber-950/70 text-amber-300",
  MEDIUM: "border-cyan-700 bg-cyan-950/60 text-cyan-300",
  LOW: "border-slate-700 bg-slate-800 text-slate-300",
};

export function SurveillancePanel() {
  const queryClient = useQueryClient();
  const user = useAuthStore((s) => s.user);
  const isAdmin = user?.role === "ADMIN";

  const [q, setQ] = useState("");
  const [alertType, setAlertType] = useState("");
  const [severity, setSeverity] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [selectedAlertId, setSelectedAlertId] = useState<string | null>(null);
  const [noteInput, setNoteInput] = useState("");
  const [nextStatus, setNextStatus] = useState("INVESTIGATING");
  const [evalReport, setEvalReport] = useState<SurveillanceEvaluationReport | null>(null);

  const alertsQ = useQuery({
    queryKey: ["surveillance-alerts", q, alertType, severity, statusFilter],
    enabled: isAdmin,
    queryFn: () =>
      apiClient.getSurveillanceAlerts({
        q: q || undefined,
        alert_type: alertType || undefined,
        severity: severity || undefined,
        status: statusFilter || undefined,
      }),
    refetchInterval: 6000,
  });

  const scanMut = useMutation({
    mutationFn: apiClient.scanSurveillance,
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ["surveillance-alerts"] }),
  });

  const evalMut = useMutation({
    mutationFn: () => apiClient.evaluateSurveillance(42),
    onSuccess: (rep) => {
      setEvalReport(rep);
      void queryClient.invalidateQueries({ queryKey: ["surveillance-alerts"] });
    },
  });

  const investigateMut = useMutation({
    mutationFn: (vars: { id: string; status: string; note: string }) =>
      apiClient.investigateAlert(vars.id, vars.status, vars.note),
    onSuccess: () => {
      setNoteInput("");
      void queryClient.invalidateQueries({ queryKey: ["surveillance-alerts"] });
    },
  });

  if (!isAdmin) {
    return (
      <Panel
        title="Market Surveillance"
        badge="ADMIN ONLY"
        isEmpty={true}
        emptyText="Sign in with ADMIN role (e.g. admin / AdminPass123!) to inspect surveillance alerts, run scans, and evaluate manipulative agent benchmarks."
      >
        <div />
      </Panel>
    );
  }

  const alerts = alertsQ.data ?? [];
  const selectedAlert = alerts.find((a) => a.id === selectedAlertId) ?? alerts[0] ?? null;

  const mutErr =
    scanMut.error || evalMut.error || investigateMut.error
      ? ((scanMut.error || evalMut.error || investigateMut.error) as ApiClientError).message
      : null;

  return (
    <div className="space-y-3">
      <Panel
        title="Surveillance Controls & Synthetic Evaluation"
        badge="SYNTHETIC BENCHMARK"
        rightSlot={
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              disabled={scanMut.isPending}
              onClick={() => scanMut.mutate()}
              className="rounded border border-slate-700 bg-slate-800 px-2.5 py-1 text-xs font-semibold text-slate-200 hover:bg-slate-700"
            >
              Scan Live Engine
            </button>
            <button
              type="button"
              disabled={evalMut.isPending}
              onClick={() => evalMut.mutate()}
              className="inline-flex items-center gap-1 rounded bg-cyan-600 px-2.5 py-1 text-xs font-semibold text-white hover:bg-cyan-500"
            >
              <Activity className="h-3.5 w-3.5" />
              Run Synthetic Evaluation
            </button>
          </div>
        }
        error={mutErr}
        isEmpty={false}
      >
        {evalReport ? (
          <div className="space-y-2 text-xs">
            <div className="rounded border border-amber-800/70 bg-amber-950/40 px-2.5 py-1.5 text-[11px] text-amber-200">
              {evalReport.disclaimer}
            </div>
            <div className="grid grid-cols-2 gap-2 font-mono-num sm:grid-cols-4">
              <div className="rounded border border-slate-800 bg-slate-950 p-2">
                <div className="text-[10px] text-slate-400">Overall Precision</div>
                <div className="text-sm font-bold text-emerald-400">
                  {(evalReport.overall_precision * 100).toFixed(1)}%
                </div>
              </div>
              <div className="rounded border border-slate-800 bg-slate-950 p-2">
                <div className="text-[10px] text-slate-400">Overall Recall</div>
                <div className="text-sm font-bold text-cyan-300">
                  {(evalReport.overall_recall * 100).toFixed(1)}%
                </div>
              </div>
              <div className="rounded border border-slate-800 bg-slate-950 p-2">
                <div className="text-[10px] text-slate-400">Overall F1</div>
                <div className="text-sm font-bold text-slate-100">
                  {(evalReport.overall_f1 * 100).toFixed(1)}%
                </div>
              </div>
              <div className="rounded border border-slate-800 bg-slate-950 p-2">
                <div className="text-[10px] text-slate-400">False Positive Rate</div>
                <div className="text-sm font-bold text-slate-200">
                  {(evalReport.overall_false_positive_rate * 100).toFixed(2)}%
                </div>
              </div>
            </div>
            <table className="w-full text-left text-[11px] font-mono-num">
              <thead>
                <tr className="border-b border-slate-800 text-[10px] uppercase text-slate-400">
                  <th className="py-1">Rule</th>
                  <th className="py-1 text-right">TP</th>
                  <th className="py-1 text-right">FP</th>
                  <th className="py-1 text-right">FN</th>
                  <th className="py-1 text-right">Precision</th>
                  <th className="py-1 text-right">Recall</th>
                  <th className="py-1 text-right">F1</th>
                  <th className="py-1 text-right">FPR</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60">
                {evalReport.per_rule.map((r) => (
                  <tr key={r.alert_type}>
                    <td className="py-1 text-slate-200">{r.alert_type}</td>
                    <td className="py-1 text-right">{r.true_positives}</td>
                    <td className="py-1 text-right">{r.false_positives}</td>
                    <td className="py-1 text-right">{r.false_negatives}</td>
                    <td className="py-1 text-right text-emerald-300">
                      {(r.precision * 100).toFixed(1)}%
                    </td>
                    <td className="py-1 text-right text-cyan-300">{(r.recall * 100).toFixed(1)}%</td>
                    <td className="py-1 text-right">{(r.f1_score * 100).toFixed(1)}%</td>
                    <td className="py-1 text-right">{(r.false_positive_rate * 100).toFixed(2)}%</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="text-xs text-slate-400">
            Click <strong>Run Synthetic Evaluation</strong> to inject simulated spoofing, layering,
            wash trading, quote stuffing, and momentum ignition patterns alongside honest agents and
            compute Precision / Recall / F1 / FPR.
          </div>
        )}
      </Panel>

      <div className="grid gap-3 lg:grid-cols-12">
        <div className="lg:col-span-7">
          <Panel
            title="Surveillance Alerts Dashboard"
            badge={`${alerts.length} ALERTS`}
            rightSlot={
              <div className="flex flex-wrap items-center gap-1.5 text-xs">
                <div className="relative">
                  <Search className="absolute left-2 top-1.5 h-3.5 w-3.5 text-slate-500" />
                  <input
                    aria-label="Search Alerts"
                    value={q}
                    onChange={(e) => setQ(e.target.value)}
                    placeholder="Search symbol/pid/event"
                    className="rounded border border-slate-700 bg-slate-950 py-1 pl-7 pr-2 text-[11px] text-slate-100"
                  />
                </div>
                <select
                  aria-label="Alert Type Filter"
                  value={alertType}
                  onChange={(e) => setAlertType(e.target.value)}
                  className="rounded border border-slate-700 bg-slate-950 px-1.5 py-1 text-[11px]"
                >
                  <option value="">All Types</option>
                  <option value="SPOOFING">SPOOFING</option>
                  <option value="LAYERING">LAYERING</option>
                  <option value="WASH_TRADING">WASH_TRADING</option>
                  <option value="QUOTE_STUFFING">QUOTE_STUFFING</option>
                  <option value="MOMENTUM_IGNITION">MOMENTUM_IGNITION</option>
                </select>
                <select
                  aria-label="Alert Severity Filter"
                  value={severity}
                  onChange={(e) => setSeverity(e.target.value)}
                  className="rounded border border-slate-700 bg-slate-950 px-1.5 py-1 text-[11px]"
                >
                  <option value="">All Sev</option>
                  <option value="CRITICAL">CRITICAL</option>
                  <option value="HIGH">HIGH</option>
                  <option value="MEDIUM">MEDIUM</option>
                  <option value="LOW">LOW</option>
                </select>
                <select
                  aria-label="Alert Status Filter"
                  value={statusFilter}
                  onChange={(e) => setStatusFilter(e.target.value)}
                  className="rounded border border-slate-700 bg-slate-950 px-1.5 py-1 text-[11px]"
                >
                  <option value="">All Status</option>
                  <option value="OPEN">OPEN</option>
                  <option value="INVESTIGATING">INVESTIGATING</option>
                  <option value="ESCALATED">ESCALATED</option>
                  <option value="DISMISSED">DISMISSED</option>
                </select>
              </div>
            }
            isLoading={alertsQ.isLoading}
            error={alertsQ.error ? (alertsQ.error as Error).message : null}
            isEmpty={alerts.length === 0}
            emptyText="No surveillance alerts matching filters."
          >
            <div className="max-h-80 overflow-y-auto">
              <table className="w-full text-left text-[11px] font-mono-num">
                <thead>
                  <tr className="border-b border-slate-800 text-[10px] uppercase text-slate-400">
                    <th className="py-1 pr-2">Severity</th>
                    <th className="py-1 pr-2">Type</th>
                    <th className="py-1 pr-2">Symbol</th>
                    <th className="py-1 pr-2">Participant</th>
                    <th className="py-1 pr-2">Event ID</th>
                    <th className="py-1">Status</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/60">
                  {alerts.map((a) => (
                    <tr
                      key={a.id}
                      onClick={() => setSelectedAlertId(a.id)}
                      className={`cursor-pointer hover:bg-slate-800/50 ${
                        selectedAlert?.id === a.id ? "bg-slate-800/70" : ""
                      }`}
                    >
                      <td className="py-1 pr-2">
                        <span
                          className={`rounded border px-1.5 py-0.5 text-[9px] font-semibold ${
                            SEVERITY_COLORS[a.severity] ?? SEVERITY_COLORS.LOW
                          }`}
                        >
                          {a.severity}
                        </span>
                      </td>
                      <td className="py-1 pr-2 text-slate-200">{a.alert_type}</td>
                      <td className="py-1 pr-2 font-semibold text-cyan-300">{a.symbol}</td>
                      <td className="py-1 pr-2 text-slate-300">{a.participant_id}</td>
                      <td className="py-1 pr-2 text-slate-400">{a.event_id}</td>
                      <td className="py-1 text-slate-200">{a.status}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Panel>
        </div>

        <div className="lg:col-span-5">
          <Panel
            title="Alert Evidence & Investigation History"
            badge={selectedAlert?.status ?? "NONE"}
            isEmpty={!selectedAlert}
            emptyText="Select an alert to inspect evidence and record investigation notes."
          >
            {selectedAlert ? (
              <div className="space-y-2.5 text-xs">
                <div className="rounded border border-slate-800 bg-slate-950 p-2 font-mono-num text-[11px]">
                  <div>Rule: {selectedAlert.rule_name}</div>
                  <div>Event: {selectedAlert.event_id}</div>
                  <div>Participant: {selectedAlert.participant_id}</div>
                  <pre className="mt-1 overflow-x-auto text-[10px] text-slate-400">
                    {JSON.stringify(selectedAlert.evidence, null, 2)}
                  </pre>
                </div>

                <div className="space-y-1">
                  <div className="text-[10px] uppercase text-slate-400">Investigation History</div>
                  {selectedAlert.investigation_history.length === 0 ? (
                    <div className="text-[11px] text-slate-500">No investigation entries yet.</div>
                  ) : (
                    <div className="max-h-28 space-y-1 overflow-y-auto">
                      {selectedAlert.investigation_history.map((h, i) => (
                        <div
                          key={`${h.timestamp}-${i}`}
                          className="rounded border border-slate-800 bg-slate-900 p-1.5 text-[11px]"
                        >
                          <div className="font-mono-num text-[10px] text-cyan-300">
                            {h.actor} {"->"} {h.status} ({new Date(h.timestamp).toLocaleString()})
                          </div>
                          <div className="text-slate-300">{h.note}</div>
                        </div>
                      ))}
                    </div>
                  )}
                </div>

                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    if (!noteInput.trim()) return;
                    investigateMut.mutate({
                      id: selectedAlert.id,
                      status: nextStatus,
                      note: noteInput,
                    });
                  }}
                  className="space-y-2 border-t border-slate-800 pt-2"
                >
                  <div className="flex gap-2">
                    <select
                      aria-label="Investigation Status"
                      value={nextStatus}
                      onChange={(e) => setNextStatus(e.target.value)}
                      className="rounded border border-slate-700 bg-slate-950 px-2 py-1 text-xs"
                    >
                      <option value="OPEN">OPEN</option>
                      <option value="INVESTIGATING">INVESTIGATING</option>
                      <option value="ESCALATED">ESCALATED</option>
                      <option value="DISMISSED">DISMISSED</option>
                    </select>
                    <input
                      aria-label="Investigation Note"
                      value={noteInput}
                      onChange={(e) => setNoteInput(e.target.value)}
                      placeholder="Add compliance/investigation note..."
                      className="flex-1 rounded border border-slate-700 bg-slate-950 px-2 py-1 text-xs"
                    />
                  </div>
                  <button
                    type="submit"
                    disabled={investigateMut.isPending}
                    className="w-full rounded bg-cyan-600 py-1 text-xs font-semibold text-white hover:bg-cyan-500"
                  >
                    Record Investigation Update
                  </button>
                </form>
              </div>
            ) : null}
          </Panel>
        </div>
      </div>
    </div>
  );
}
