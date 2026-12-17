"""Self-contained HTML and Matplotlib vector PDF backtest report generator."""

from __future__ import annotations

import base64
import html
import io
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.figure import Figure

from backtest.engine import BacktestResult


def _render_chart_figure(result: BacktestResult) -> Figure:
    times = [pt.timestamp for pt in result.equity_curve]
    equities = [float(pt.equity) for pt in result.equity_curve]
    dds = [-pt.drawdown_pct for pt in result.equity_curve]

    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(10, 5.5), sharex=True, height_ratios=[2, 1])
    fig.patch.set_facecolor("#0f172a")
    for ax in (ax1, ax2):
        ax.set_facecolor("#020617")
        ax.tick_params(colors="#cbd5e1")
        ax.grid(color="#1e293b", linestyle="--", linewidth=0.6)
        for spine in ax.spines.values():
            spine.set_color("#334155")

    ax1.plot(times, equities, color="#06b6d4", linewidth=1.8, label="Equity")
    ax1.set_title(
        f"TRADEX PRO Backtest: {result.strategy_name} ({result.data_source})",
        color="#f8fafc",
        fontsize=11,
    )
    ax1.set_ylabel("Equity", color="#94a3b8")
    ax1.legend(loc="upper left")

    ax2.fill_between(times, dds, 0, color="#ef4444", alpha=0.4)
    ax2.plot(times, dds, color="#f87171", linewidth=1.0)
    ax2.set_ylabel("Drawdown %", color="#94a3b8")
    fig.tight_layout()
    return fig


def generate_html_report(
    result: BacktestResult,
    *,
    warnings: tuple[str, ...] = (),
    out_path: Path | None = None,
) -> str:
    """Render a self-contained HTML backtest tear sheet with embedded equity/drawdown charts."""
    fig = _render_chart_figure(result)
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=130)
    plt.close(fig)
    chart_b64 = base64.b64encode(buf.getvalue()).decode("ascii")

    m = result.metrics.to_dict()
    metric_cards = "".join(
        f'<div class="card"><div class="lbl">{html.escape(k)}</div>'
        f'<div class="val">{html.escape(str(v))}</div></div>'
        for k, v in m.items()
    )
    assump_rows = "".join(
        f"<tr><td>{html.escape(k)}</td><td>{html.escape(v)}</td></tr>"
        for k, v in result.assumptions.items()
    )
    warn_html = (
        "<div class='warn'><strong>Overfitting / Sample Warnings:</strong><ul>"
        + "".join(f"<li>{html.escape(w)}</li>" for w in warnings)
        + "</ul></div>"
        if warnings
        else ""
    )
    blotter_rows = "".join(
        f"<tr><td>{html.escape(t.timestamp.isoformat())}</td>"
        f"<td>{html.escape(t.symbol)}</td><td>{html.escape(t.side)}</td>"
        f"<td>{t.qty}</td><td>{t.price}</td><td>{t.slippage}</td>"
        f"<td>{t.fee}</td><td>{t.realized_pnl}</td></tr>"
        for t in result.trades[:200]
    )

    doc = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<title>TRADEX PRO Backtest Report — {html.escape(result.strategy_name)}</title>
<style>
  body {{ font-family: system-ui, sans-serif; background:#020617; color:#e2e8f0; margin:24px; }}
  h1, h2 {{ color:#f8fafc; }}
  .badge {{ background:#083344; color:#67e8f9; padding:3px 8px;
           border-radius:4px; font-size:12px; }}
  .grid {{ display:grid; grid-template-columns:repeat(auto-fill, minmax(180px,1fr));
           gap:10px; margin:16px 0; }}
  .card {{ background:#0f172a; border:1px solid #1e293b; border-radius:6px; padding:10px; }}
  .lbl {{ font-size:11px; color:#94a3b8; text-transform:uppercase; }}
  .val {{ font-size:16px; font-weight:700; margin-top:4px; }}
  .warn {{ background:#451a03; border:1px solid #b45309; padding:12px;
           border-radius:6px; margin:14px 0; }}
  table {{ width:100%; border-collapse:collapse; margin-top:10px; font-size:12px; }}
  th, td {{ border-bottom:1px solid #1e293b; padding:6px 8px; text-align:left; }}
  th {{ color:#94a3b8; text-transform:uppercase; font-size:11px; }}
  img {{ max-width:100%; border:1px solid #1e293b; border-radius:6px; }}
</style>
</head>
<body>
  <h1>TRADEX PRO Backtest Report · {html.escape(result.strategy_name)}
    <span class="badge">{html.escape(result.data_source)}</span>
  </h1>
  <p>Symbols: {html.escape(", ".join(result.symbols))} |
     Period: {html.escape(result.start_ts.isoformat())} → {html.escape(result.end_ts.isoformat())} |
     Params: <code>{html.escape(json.dumps(result.params))}</code></p>
  {warn_html}
  <h2>Equity &amp; Drawdown</h2>
  <img src="data:image/png;base64,{chart_b64}" alt="Equity and Drawdown Chart"/>
  <h2>Performance &amp; Execution Metrics</h2>
  <div class="grid">{metric_cards}</div>
  <h2>Fill &amp; Latency Assumptions</h2>
  <table><tbody>{assump_rows}</tbody></table>
  <h2>Trade Blotter ({len(result.trades)} trades)</h2>
  <table>
    <thead>
      <tr>
        <th>Time</th><th>Symbol</th><th>Side</th><th>Qty</th>
        <th>Price</th><th>Slippage</th><th>Fee</th><th>Realized P&amp;L</th>
      </tr>
    </thead>
    <tbody>{blotter_rows}</tbody>
  </table>
</body>
</html>"""

    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(doc, encoding="utf-8")
    return doc


def generate_pdf_report(result: BacktestResult, out_path: Path) -> Path:
    """Write a multi-page vector PDF report using Matplotlib PdfPages."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with PdfPages(out_path) as pdf:  # type: ignore[no-untyped-call]
        fig = _render_chart_figure(result)
        pdf.savefig(fig)
        plt.close(fig)

        # Page 2: Summary metrics & assumptions table
        fig_txt = plt.figure(figsize=(10, 6))
        fig_txt.patch.set_facecolor("white")
        lines = [
            f"TRADEX PRO Backtest Summary: {result.strategy_name} ({result.data_source})",
            f"Symbols: {', '.join(result.symbols)}",
            f"Period: {result.start_ts.isoformat()} -> {result.end_ts.isoformat()}",
            "",
            "Metrics:",
        ]
        for k, v in result.metrics.to_dict().items():
            lines.append(f"  {k}: {v}")
        lines.append("")
        lines.append("Assumptions:")
        for k, v in result.assumptions.items():
            lines.append(f"  {k}: {v}")
        fig_txt.text(0.05, 0.95, "\n".join(lines), va="top", family="monospace", fontsize=9)
        pdf.savefig(fig_txt)
        plt.close(fig_txt)
    return out_path
