"""Geração automática de gráficos comparativos (matplotlib) para o simulador."""

from __future__ import annotations

import argparse
import csv
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

WORKLOAD_ORDER = ["alta", "mista", "baixa"]
WORKLOAD_LABELS = {
    "alta": "Alta Compressibilidade",
    "mista": "Carga Mista",
    "baixa": "Baixa Compressibilidade",
}

MODE_ORDER = ["hdd", "nvme", "zram"]
MODE_LABELS = {
    "hdd": "HDD (~8,0 ms)",
    "nvme": "SSD NVMe (~0,08 ms)",
    "zram": "ZRAM (RAM Comprimida)",
}
MODE_COLORS = {
    "hdd": "#C0392B",
    "nvme": "#2980B9",
    "zram": "#27AE60",
}


def load_metrics_csv(csv_path: str | Path) -> list[dict[str, Any]]:
    """Carrega registros de métricas de um arquivo CSV exportado pelo simulador."""
    records: list[dict[str, Any]] = []
    numeric_float_cols = {
        "avg_response_time_ms",
        "throughput_ops_s",
        "cpu_useful_time_ms",
        "compression_overhead_ms",
        "io_blocked_time_ms",
        "total_time_ms",
        "compression_ratio",
    }
    numeric_int_cols = {
        "frames",
        "processes",
        "total_pages",
        "total_accesses",
        "page_hits",
        "page_faults",
        "major_page_faults",
        "context_switches_io",
        "total_context_switches",
        "swap_outs",
        "swap_ins",
    }

    with Path(csv_path).open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            parsed: dict[str, Any] = dict(row)
            for col in numeric_float_cols:
                if col in parsed and parsed[col] != "":
                    parsed[col] = float(parsed[col])
            for col in numeric_int_cols:
                if col in parsed and parsed[col] != "":
                    parsed[col] = int(float(parsed[col]))
            records.append(parsed)
    return records


def _extract_matrix(
    records: list[dict[str, Any]], metric: str
) -> tuple[list[str], list[str], dict[tuple[str, str], float]]:
    workloads = [w for w in WORKLOAD_ORDER if any(r["workload"] == w for r in records)]
    modes = [m for m in MODE_ORDER if any(r["mode"] == m for r in records)]
    values: dict[tuple[str, str], float] = {}
    for r in records:
        values[(r["workload"], r["mode"])] = float(r.get(metric, 0.0))
    return workloads, modes, values


def _format_bar_label(val: float, is_int: bool = False) -> str:
    if is_int:
        return f"{int(round(val))}"
    if val == 0:
        return "0"
    if val >= 1000:
        return f"{val:,.0f}".replace(",", ".")
    if val >= 10:
        return f"{val:.1f}"
    if val >= 0.1:
        return f"{val:.2f}"
    return f"{val:.4f}"


def _plot_grouped_metric(
    records: list[dict[str, Any]],
    metric: str,
    title: str,
    ylabel: str,
    output_path: Path,
    log_scale: bool = False,
    is_int: bool = False,
) -> Path:
    workloads, modes, values = _extract_matrix(records, metric)
    x = np.arange(len(workloads))
    width = 0.25 if len(modes) >= 3 else 0.35

    fig, ax = plt.subplots(figsize=(10, 5.8), dpi=150)
    offsets = np.linspace(
        -(len(modes) - 1) * width / 2, (len(modes) - 1) * width / 2, len(modes)
    )

    for idx, mode in enumerate(modes):
        heights = [values.get((w, mode), 0.0) for w in workloads]
        bars = ax.bar(
            x + offsets[idx],
            heights,
            width=width,
            label=MODE_LABELS.get(mode, mode.upper()),
            color=MODE_COLORS.get(mode, "#7F8C8D"),
            edgecolor="#1F2937",
            linewidth=0.6,
        )
        for bar, h in zip(bars, heights):
            if log_scale and h <= 0:
                continue
            ax.annotate(
                _format_bar_label(h, is_int=is_int),
                xy=(bar.get_x() + bar.get_width() / 2, h),
                xytext=(0, 4),
                textcoords="offset points",
                ha="center",
                va="bottom",
                fontsize=8,
                fontweight="bold",
                color="#1F2937",
            )

    if log_scale:
        ax.set_yscale("log")
        positive_vals = [v for v in values.values() if v > 0]
        if positive_vals:
            ax.set_ylim(min(positive_vals) * 0.5, max(positive_vals) * 3.0)
    else:
        max_val = max(values.values(), default=1.0)
        ax.set_ylim(0, max(max_val * 1.18, 1.0))

    ax.set_title(title, fontsize=13, fontweight="bold", pad=14)
    ax.set_ylabel(ylabel, fontsize=11)
    ax.set_xticks(x)
    ax.set_xticklabels([WORKLOAD_LABELS.get(w, w) for w in workloads], fontsize=10)
    ax.grid(axis="y", linestyle="--", alpha=0.45)
    ax.set_axisbelow(True)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.legend(frameon=True, facecolor="white", edgecolor="#D1D5DB")

    fig.tight_layout()
    fig.savefig(output_path)
    plt.close(fig)
    return output_path


def _plot_execution_anatomy(records: list[dict[str, Any]], output_path: Path) -> Path:
    """Gera gráfico empilhado da anatomia percentual do tempo de execução."""
    workloads = [w for w in WORKLOAD_ORDER if any(r["workload"] == w for r in records)]
    modes = [m for m in MODE_ORDER if any(r["mode"] == m for r in records)]

    labels: list[str] = []
    cpu_pcts: list[float] = []
    comp_pcts: list[float] = []
    io_pcts: list[float] = []

    for w in workloads:
        for m in modes:
            match = next(
                (r for r in records if r["workload"] == w and r["mode"] == m), None
            )
            if not match:
                continue
            cpu = float(match.get("cpu_useful_time_ms", 0.0))
            comp = float(match.get("compression_overhead_ms", 0.0))
            io_t = float(match.get("io_blocked_time_ms", 0.0))
            total = cpu + comp + io_t
            if total <= 0:
                total = 1.0
            labels.append(f"{w.capitalize()}\n{m.upper()}")
            cpu_pcts.append(100.0 * cpu / total)
            comp_pcts.append(100.0 * comp / total)
            io_pcts.append(100.0 * io_t / total)

    x = np.arange(len(labels))
    fig, ax = plt.subplots(figsize=(11, 5.8), dpi=150)

    p1 = ax.bar(x, cpu_pcts, width=0.58, label="CPU Útil (Page Hits)", color="#2ECC71")
    p2 = ax.bar(
        x,
        comp_pcts,
        width=0.58,
        bottom=cpu_pcts,
        label="Overhead de Compressão (ZRAM)",
        color="#F39C12",
    )
    bottom_io = np.array(cpu_pcts) + np.array(comp_pcts)
    p3 = ax.bar(
        x,
        io_pcts,
        width=0.58,
        bottom=bottom_io,
        label="Bloqueado Aguardando Disco (I/O)",
        color="#E74C3C",
    )

    for bars in (p1, p2, p3):
        for bar in bars:
            h = bar.get_height()
            if h >= 6.0:
                ax.text(
                    bar.get_x() + bar.get_width() / 2,
                    bar.get_y() + h / 2,
                    f"{h:.1f}%",
                    ha="center",
                    va="center",
                    fontsize=8,
                    fontweight="bold",
                    color="white",
                )

    ax.set_title(
        "Anatomia do Tempo de Execução (% do Tempo Total)",
        fontsize=13,
        fontweight="bold",
        pad=14,
    )
    ax.set_ylabel("Participação no Tempo Total (%)", fontsize=11)
    ax.set_ylim(0, 105)
    ax.set_xticks(x)
    ax.set_xticklabels(labels, fontsize=9)
    ax.grid(axis="y", linestyle="--", alpha=0.4)
    ax.set_axisbelow(True)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.12), ncol=3, frameon=True)

    fig.tight_layout()
    fig.savefig(output_path, bbox_inches="tight")
    plt.close(fig)
    return output_path


def _plot_zram_compression(records: list[dict[str, Any]], output_path: Path) -> Path | None:
    zram_records = [r for r in records if r["mode"] == "zram"]
    if not zram_records:
        return None

    workloads = [w for w in WORKLOAD_ORDER if any(r["workload"] == w for r in zram_records)]
    ratios = [
        float(next(r["compression_ratio"] for r in zram_records if r["workload"] == w))
        for w in workloads
    ]

    fig, ax = plt.subplots(figsize=(8.5, 5.0), dpi=150)
    x = np.arange(len(workloads))
    bars = ax.bar(
        x,
        ratios,
        width=0.48,
        color=["#27AE60", "#2980B9", "#E67E22"][: len(workloads)],
        edgecolor="#1F2937",
        linewidth=0.7,
    )
    ax.axhline(1.0, color="#C0392B", linestyle="--", linewidth=1.2, label="Limite 1:1 (sem ganho)")

    for bar, ratio in zip(bars, ratios):
        ax.annotate(
            f"{ratio:.2f}:1",
            xy=(bar.get_x() + bar.get_width() / 2, ratio),
            xytext=(0, 4),
            textcoords="offset points",
            ha="center",
            va="bottom",
            fontsize=10,
            fontweight="bold",
        )

    ax.set_title("Taxa Média de Compressão ZRAM por Perfil de Carga", fontsize=13, fontweight="bold")
    ax.set_ylabel("Taxa de Compressão (Original / Comprimido)", fontsize=11)
    ax.set_ylim(0, max(max(ratios, default=1.0) * 1.2, 1.5))
    ax.set_xticks(x)
    ax.set_xticklabels([WORKLOAD_LABELS.get(w, w) for w in workloads], fontsize=10)
    ax.grid(axis="y", linestyle="--", alpha=0.45)
    ax.set_axisbelow(True)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.legend()

    fig.tight_layout()
    fig.savefig(output_path)
    plt.close(fig)
    return output_path


def generate_all_plots(
    records: list[dict[str, Any]], output_dir: str | Path = "results"
) -> list[Path]:
    """Gera os gráficos comparativos exigidos na especificação e retorna os caminhos."""
    if not records:
        raise ValueError("Nenhum registro de métricas fornecido para gerar gráficos.")

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    generated: list[Path] = []

    generated.append(
        _plot_grouped_metric(
            records,
            metric="avg_response_time_ms",
            title="Tempo Médio de Resposta por Operação de Memória (escala log)",
            ylabel="Tempo Médio de Resposta (ms)",
            output_path=out / "01_tempo_resposta_medio.png",
            log_scale=True,
        )
    )
    generated.append(
        _plot_grouped_metric(
            records,
            metric="throughput_ops_s",
            title="Vazão (Throughput) em Operações Concluídas por Segundo (escala log)",
            ylabel="Vazão (ops/s)",
            output_path=out / "02_vazao_throughput.png",
            log_scale=True,
        )
    )
    generated.append(
        _plot_grouped_metric(
            records,
            metric="context_switches_io",
            title="Trocas de Contexto Forçadas por Bloqueio de I/O",
            ylabel="Total de Trocas de Contexto (I/O)",
            output_path=out / "03_trocas_contexto_io.png",
            log_scale=False,
            is_int=True,
        )
    )
    generated.append(
        _plot_execution_anatomy(
            records,
            output_path=out / "04_anatomia_tempo_execucao.png",
        )
    )

    zram_chart = _plot_zram_compression(
        records,
        output_path=out / "05_taxa_compressao_zram.png",
    )
    if zram_chart is not None:
        generated.append(zram_chart)

    return generated


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Gera gráficos comparativos a partir de results/metricas.csv."
    )
    parser.add_argument(
        "--csv",
        default="results/metricas.csv",
        help="Caminho do arquivo CSV de métricas (padrão: results/metricas.csv).",
    )
    parser.add_argument(
        "--output-dir",
        default="results",
        help="Diretório de saída para os PNGs (padrão: results).",
    )
    args = parser.parse_args()

    records = load_metrics_csv(args.csv)
    paths = generate_all_plots(records, output_dir=args.output_dir)
    for p in paths:
        print(f"Gráfico gerado: {p}")


if __name__ == "__main__":
    main()
