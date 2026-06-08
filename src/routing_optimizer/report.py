from pathlib import Path
import argparse

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import pandas as pd

from routing_optimizer.live_metrics import RESULT_COLUMNS, load_or_create_strategy_frame


def load_or_create_results_frame(csv_path: Path) -> pd.DataFrame:
    return load_or_create_strategy_frame(csv_path)


def create_summary_table(csv_path: Path) -> str:
    frame = load_or_create_results_frame(csv_path)
    selected = frame[RESULT_COLUMNS]
    header = "| " + " | ".join(RESULT_COLUMNS) + " |"
    divider = "| " + " | ".join(["---"] * len(RESULT_COLUMNS)) + " |"
    rows = ["| " + " | ".join(str(value) for value in row) + " |" for row in selected.to_numpy()]
    return "\n".join([header, divider, *rows])


def create_metric_plots(csv_path: Path, output_dir: Path) -> list[Path]:
    frame = load_or_create_results_frame(csv_path)
    output_dir.mkdir(parents=True, exist_ok=True)

    metrics_path = output_dir / "latency_loss_throughput.png"
    fig, axes = plt.subplots(1, 3, figsize=(15, 4))
    for axis, metric, title in zip(
        axes,
        ["avg_rtt_ms", "loss_rate", "throughput_mbps"],
        ["Average RTT", "Loss Rate", "Throughput"],
    ):
        pivot = frame.pivot(index="scenario_name", columns="strategy", values=metric)
        pivot.plot(kind="bar", ax=axis)
        axis.set_title(title)
        axis.set_xlabel("")
        axis.tick_params(axis="x", labelrotation=30)
    fig.tight_layout()
    fig.savefig(metrics_path)
    plt.close(fig)

    flaps_path = output_dir / "route_flaps.png"
    fig, axis = plt.subplots(figsize=(8, 4))
    pivot = frame.pivot(index="scenario_name", columns="strategy", values="route_flaps")
    pivot.plot(kind="bar", ax=axis)
    axis.set_title("Route Flap Count")
    axis.set_xlabel("")
    axis.tick_params(axis="x", labelrotation=30)
    fig.tight_layout()
    fig.savefig(flaps_path)
    plt.close(fig)

    return [metrics_path, flaps_path]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--csv", default="data/experiments/strategy_comparison.csv")
    parser.add_argument("--out-dir", default="reports/figures")
    parser.add_argument("--summary", default="reports/run_summary.md")
    args = parser.parse_args()

    csv_path = Path(args.csv)
    summary = create_summary_table(csv_path)
    summary_path = Path(args.summary)
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.write_text(summary)
    outputs = create_metric_plots(csv_path, Path(args.out_dir))
    print(f"Saved summary to {summary_path}")
    for output in outputs:
        print(f"Saved figure to {output}")


if __name__ == "__main__":
    main()
