"""Generate report-ready PNG charts from load_test.py JSON benchmark outputs."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any

try:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
except ModuleNotFoundError as exc:
    raise ModuleNotFoundError(
        "matplotlib is required to generate benchmark charts. "
        "Install dependencies with: pip install -r benchmarks/requirements.txt"
    ) from exc

DEFAULT_RESULTS_DIR = Path(__file__).resolve().parent / "results"
DEFAULT_CHARTS_DIR = DEFAULT_RESULTS_DIR / "charts"


def _apply_style() -> None:
    plt.rcParams.update(
        {
            "figure.facecolor": "#FFFFFF",
            "axes.facecolor": "#FAFAFA",
            "axes.edgecolor": "#CCCCCC",
            "axes.grid": True,
            "grid.alpha": 0.4,
            "grid.linestyle": "--",
            "font.size": 10,
            "axes.titlesize": 12,
            "axes.titleweight": "bold",
            "axes.labelsize": 10,
            "legend.frameon": True,
            "legend.facecolor": "#FFFFFF",
        }
    )


def find_latest_report(results_dir: Path) -> Path:
    candidates = sorted(
        results_dir.glob("benchmark_*.json"),
        key=lambda path: (path.stat().st_mtime_ns, path.name),
        reverse=True,
    )
    if not candidates:
        raise FileNotFoundError(f"No benchmark_*.json files found in {results_dir}")
    return candidates[0]


def _require_number(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"Expected finite numeric field {name!r}, got {value!r}.")
    return float(value)


def _validate_tier(tier: Any, index: int) -> None:
    if not isinstance(tier, dict):
        raise ValueError(f"Tier at index {index} must be a JSON object.")
    clients = tier.get("clients")
    if isinstance(clients, bool) or not isinstance(clients, int) or clients < 1:
        raise ValueError(f"Tier {index} has invalid 'clients': {clients!r}")
    _require_number(tier.get("achieved_msgs_per_sec"), f"tiers[{index}].achieved_msgs_per_sec")
    _require_number(tier.get("achieved_bytes_per_sec"), f"tiers[{index}].achieved_bytes_per_sec")

    cl = tier.get("client_latencies_ms")
    if not isinstance(cl, dict):
        raise ValueError(f"Tier {index} missing 'client_latencies_ms'.")
    for metric_key, stat_key in (
        ("http_rtt_ms", "avg"),
        ("server_ack_ms", "avg"),
        ("delivery_ack_ms", "avg"),
        ("delivery_ack_ms", "p95"),
    ):
        metric = cl.get(metric_key)
        if not isinstance(metric, dict):
            raise ValueError(f"Tier {index} missing client_latencies_ms.{metric_key}.")
        _require_number(metric.get(stat_key), f"tiers[{index}].client_latencies_ms.{metric_key}.{stat_key}")

    srv = tier.get("server_snapshot")
    srv_lat = srv.get("server_latencies_ms") if isinstance(srv, dict) else None
    if not isinstance(srv_lat, dict):
        raise ValueError(f"Tier {index} missing server_snapshot.server_latencies_ms.")
    for metric_key in ("db_handle_ms", "ws_send_ms"):
        metric = srv_lat.get(metric_key)
        if not isinstance(metric, dict):
            raise ValueError(f"Tier {index} missing server_latencies_ms.{metric_key}.")
        _require_number(metric.get("avg"), f"tiers[{index}].server_latencies_ms.{metric_key}.avg")


def load_report(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("tiers"), list) or not data["tiers"]:
        raise ValueError(f"Invalid or empty benchmark report: {path}")
    for idx, tier in enumerate(data["tiers"]):
        _validate_tier(tier, idx)
    return data


def _safe_upper_ylim(values: list[float], multiplier: float = 1.18) -> float:
    max_val = max(values, default=0.0)
    return max(max_val * multiplier, 1.0)


def _plot_latency_scaling(report: dict[str, Any], out_path: Path, dpi: int) -> Path:
    tiers = sorted(report["tiers"], key=lambda tier: tier["clients"])
    clients = [tier["clients"] for tier in tiers]
    http_avg = [tier["client_latencies_ms"]["http_rtt_ms"]["avg"] for tier in tiers]
    ack_avg = [tier["client_latencies_ms"]["server_ack_ms"]["avg"] for tier in tiers]
    deliv_avg = [tier["client_latencies_ms"]["delivery_ack_ms"]["avg"] for tier in tiers]
    deliv_p95 = [tier["client_latencies_ms"]["delivery_ack_ms"]["p95"] for tier in tiers]

    fig, ax = plt.subplots(figsize=(7.5, 4.4))
    try:
        ax.plot(clients, deliv_p95, marker="^", linewidth=2, color="#D94848", label="WS Delivery p95")
        ax.plot(clients, deliv_avg, marker="o", linewidth=2, color="#7560D8", label="WS Delivery avg")
        ax.plot(clients, ack_avg, marker="s", linewidth=1.8, color="#2C9E72", label="WS Server ACK avg")
        ax.plot(clients, http_avg, marker="d", linewidth=1.8, linestyle="--", color="#2B6CB0", label="HTTP /api/health avg")

        ax.set_title(f"Latency Scaling by Concurrent Clients ({report.get('label', 'wifi')})")
        ax.set_xlabel("Concurrent Connected Clients")
        ax.set_ylabel("Latency (ms)")
        ax.set_xticks(clients)
        if len(clients) == 1:
            ax.set_xlim(clients[0] - 1, clients[0] + 1)
        ax.set_ylim(bottom=0, top=_safe_upper_ylim(deliv_p95 + deliv_avg + ack_avg + http_avg))
        ax.legend()
        fig.tight_layout()
        fig.savefig(out_path, dpi=dpi)
    finally:
        plt.close(fig)
    return out_path


def _plot_throughput_scaling(report: dict[str, Any], out_path: Path, dpi: int) -> Path:
    tiers = sorted(report["tiers"], key=lambda tier: tier["clients"])
    clients = [tier["clients"] for tier in tiers]
    msgs_per_sec = [tier["achieved_msgs_per_sec"] for tier in tiers]
    kb_per_sec = [tier["achieved_bytes_per_sec"] / 1024.0 for tier in tiers]
    payload_bytes = report.get("config", {}).get(
        "payload_bytes", tiers[0].get("payload_bytes", "?")
    )

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10.5, 4.2))
    try:
        positions = list(range(len(clients)))
        labels = [str(c) for c in clients]

        bars1 = ax1.bar(positions, msgs_per_sec, color="#7560D8", width=0.55)
        ax1.set_title("Message Throughput")
        ax1.set_xlabel("Concurrent Clients")
        ax1.set_ylabel("Messages / sec")
        ax1.set_xticks(positions, labels)
        ax1.set_ylim(bottom=0, top=_safe_upper_ylim(msgs_per_sec))
        ax1.bar_label(bars1, fmt="%.1f", padding=3, fontsize=8)

        bars2 = ax2.bar(positions, kb_per_sec, color="#2C9E72", width=0.55)
        ax2.set_title("Wire Bandwidth")
        ax2.set_xlabel("Concurrent Clients")
        ax2.set_ylabel("Kilobytes / sec (KB/s)")
        ax2.set_xticks(positions, labels)
        ax2.set_ylim(bottom=0, top=_safe_upper_ylim(kb_per_sec))
        ax2.bar_label(bars2, fmt="%.1f", padding=3, fontsize=8)

        fig.suptitle(
            f"Throughput Scaling ({report.get('label', 'wifi')} · {payload_bytes}B payload)",
            fontweight="bold",
        )
        fig.tight_layout(rect=(0, 0, 1, 0.93))
        fig.savefig(out_path, dpi=dpi)
    finally:
        plt.close(fig)
    return out_path


def _plot_latency_breakdown(report: dict[str, Any], out_path: Path, dpi: int) -> Path:
    tiers = sorted(report["tiers"], key=lambda tier: tier["clients"])
    clients = [str(tier["clients"]) for tier in tiers]
    db_avg = [
        tier["server_snapshot"]["server_latencies_ms"]["db_handle_ms"]["avg"]
        for tier in tiers
    ]
    ws_send_avg = [
        tier["server_snapshot"]["server_latencies_ms"]["ws_send_ms"]["avg"]
        for tier in tiers
    ]
    ack_avg = [tier["client_latencies_ms"]["server_ack_ms"]["avg"] for tier in tiers]
    deliv_avg = [tier["client_latencies_ms"]["delivery_ack_ms"]["avg"] for tier in tiers]
    http_avg = [tier["client_latencies_ms"]["http_rtt_ms"]["avg"] for tier in tiers]

    x = list(range(len(clients)))
    width = 0.16
    series = [
        ("Server DB", db_avg, "#4C78A8"),
        ("Server WS Send", ws_send_avg, "#72B7B2"),
        ("WS Server ACK", ack_avg, "#54A24B"),
        ("WS Delivery ACK", deliv_avg, "#7560D8"),
        ("HTTP RTT", http_avg, "#E45756"),
    ]

    fig, ax = plt.subplots(figsize=(8.6, 4.5))
    try:
        offset_start = -((len(series) - 1) / 2.0) * width
        for idx, (label, values, color) in enumerate(series):
            xs = [pos + offset_start + idx * width for pos in x]
            ax.bar(xs, values, width=width, label=label, color=color)

        ax.set_title(f"Protocol & Handling Latency Breakdown ({report.get('label', 'wifi')})")
        ax.set_xlabel("Concurrent Clients")
        ax.set_ylabel("Average Latency (ms)")
        ax.set_xticks(x, clients)
        all_values = db_avg + ws_send_avg + ack_avg + deliv_avg + http_avg
        ax.set_ylim(bottom=0, top=_safe_upper_ylim(all_values, multiplier=1.25))
        ax.legend(ncol=3, fontsize=8)
        fig.tight_layout()
        fig.savefig(out_path, dpi=dpi)
    finally:
        plt.close(fig)
    return out_path


def _plot_condition_comparison(
    primary: dict[str, Any],
    compare: dict[str, Any],
    out_path: Path,
    dpi: int,
) -> Path:
    primary_by_c = {t["clients"]: t for t in primary["tiers"]}
    compare_by_c = {t["clients"]: t for t in compare["tiers"]}
    shared_clients = sorted(set(primary_by_c) & set(compare_by_c))
    if not shared_clients:
        raise ValueError("Cannot compare reports: no matching client tiers.")

    p_label = str(primary.get("label", "run-a"))
    c_label = str(compare.get("label", "run-b"))
    if p_label == c_label:
        p_label = f"{p_label} (Run 1)"
        c_label = f"{c_label} (Run 2)"

    x = list(range(len(shared_clients)))
    width = 0.34

    p_deliv = [primary_by_c[c]["client_latencies_ms"]["delivery_ack_ms"]["avg"] for c in shared_clients]
    c_deliv = [compare_by_c[c]["client_latencies_ms"]["delivery_ack_ms"]["avg"] for c in shared_clients]
    p_tp = [primary_by_c[c]["achieved_msgs_per_sec"] for c in shared_clients]
    c_tp = [compare_by_c[c]["achieved_msgs_per_sec"] for c in shared_clients]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10.5, 4.3))
    try:
        labels = [str(c) for c in shared_clients]

        b1a = ax1.bar([i - width / 2 for i in x], p_deliv, width=width, color="#7560D8", label=p_label)
        b1b = ax1.bar([i + width / 2 for i in x], c_deliv, width=width, color="#E45756", label=c_label)
        ax1.set_title("Delivery Latency (avg ms)")
        ax1.set_xlabel("Concurrent Clients")
        ax1.set_ylabel("Latency (ms)")
        ax1.set_xticks(x, labels)
        ax1.set_ylim(bottom=0, top=_safe_upper_ylim(p_deliv + c_deliv, multiplier=1.22))
        ax1.bar_label(b1a, fmt="%.1f", padding=2, fontsize=8)
        ax1.bar_label(b1b, fmt="%.1f", padding=2, fontsize=8)
        ax1.legend()

        b2a = ax2.bar([i - width / 2 for i in x], p_tp, width=width, color="#2C9E72", label=p_label)
        b2b = ax2.bar([i + width / 2 for i in x], c_tp, width=width, color="#F58518", label=c_label)
        ax2.set_title("Throughput (msgs/sec)")
        ax2.set_xlabel("Concurrent Clients")
        ax2.set_ylabel("Messages / sec")
        ax2.set_xticks(x, labels)
        ax2.set_ylim(bottom=0, top=_safe_upper_ylim(p_tp + c_tp, multiplier=1.22))
        ax2.bar_label(b2a, fmt="%.1f", padding=2, fontsize=8)
        ax2.bar_label(b2b, fmt="%.1f", padding=2, fontsize=8)
        ax2.legend()

        fig.suptitle(f"Condition Comparison: {p_label} vs {c_label}", fontweight="bold")
        fig.tight_layout(rect=(0, 0, 1, 0.93))
        fig.savefig(out_path, dpi=dpi)
    finally:
        plt.close(fig)
    return out_path


def generate_all_charts(
    report: dict[str, Any],
    output_dir: Path,
    compare_report: dict[str, Any] | None = None,
    dpi: int = 200,
) -> list[Path]:
    """Generate PNG benchmark figures and return their file paths."""
    if isinstance(dpi, bool) or not isinstance(dpi, int) or not (1 <= dpi <= 1200):
        raise ValueError(f"dpi must be an integer between 1 and 1200 (got {dpi!r}).")

    _apply_style()
    output_dir.mkdir(parents=True, exist_ok=True)

    generated = [
        _plot_latency_scaling(report, output_dir / "latency_scaling.png", dpi),
        _plot_throughput_scaling(report, output_dir / "throughput_scaling.png", dpi),
        _plot_latency_breakdown(report, output_dir / "latency_breakdown.png", dpi),
    ]
    if compare_report is not None:
        generated.append(
            _plot_condition_comparison(
                report,
                compare_report,
                output_dir / "condition_comparison.png",
                dpi,
            )
        )
    return generated


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate PNG charts from benchmarks/load_test.py JSON output."
    )
    parser.add_argument(
        "input_json",
        nargs="?",
        type=Path,
        default=None,
        help="Path to benchmark_*.json (defaults to newest file in benchmarks/results/).",
    )
    parser.add_argument(
        "--compare",
        type=Path,
        default=None,
        help="Optional second benchmark_*.json path for condition_comparison.png.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_CHARTS_DIR,
        help=f"Output directory for PNG charts (default: {DEFAULT_CHARTS_DIR}).",
    )
    parser.add_argument(
        "--dpi",
        type=int,
        default=200,
        help="Output PNG DPI (default: 200).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    input_path = args.input_json or find_latest_report(DEFAULT_RESULTS_DIR)
    report = load_report(input_path)
    compare_report = load_report(args.compare) if args.compare else None
    charts = generate_all_charts(
        report=report,
        output_dir=args.output_dir,
        compare_report=compare_report,
        dpi=args.dpi,
    )
    for chart in charts:
        print(f"Generated chart: {chart}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
