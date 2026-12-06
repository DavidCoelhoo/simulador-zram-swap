"""Ponto de entrada (CLI) do Simulador Comparativo ZRAM vs. Swap em Disco."""

from __future__ import annotations

import argparse
import csv
import random
from collections import OrderedDict, deque
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from src.disk_swap import DiskSwapBackend
from src.interfaces import PAGE_SIZE_BYTES, SwapBackend
from src.plots import generate_all_plots
from src.zram_swap import ZramPoolFullError, ZramSwapBackend

RAM_HIT_TIME_MS = 0.0001  # 100 ns


@dataclass
class SimulationMetrics:
    """Métricas consolidadas de uma execução do simulador."""

    mode: str
    workload: str
    frames: int
    processes: int
    total_pages: int
    total_accesses: int
    page_hits: int
    page_faults: int
    major_page_faults: int
    swap_outs: int
    swap_ins: int
    context_switches_io: int
    total_context_switches: int
    cpu_useful_time_ms: float
    compression_overhead_ms: float
    io_blocked_time_ms: float
    total_time_ms: float
    avg_response_time_ms: float
    throughput_ops_s: float
    compression_ratio: float


def _generate_page_bytes(workload: str, page_id: int, rng: random.Random) -> bytes:
    """Gera um bloco real de 4.096 bytes conforme o perfil de compressibilidade."""
    if workload == "alta":
        # Texto estruturado + dados semi-aleatórios + padding esparso: atinge ~3:1 a 4:1 com zlib
        header = f"PID_PAGE={page_id:04d};STRUCT=SESSION_CACHE;".encode("ascii")
        dense_part = rng.randbytes(960)
        sparse_part = (header + b"0000_MEM_BLOCK_DATA_") * 64
        return (dense_part + sparse_part)[:PAGE_SIZE_BYTES]

    if workload == "mista":
        # 50% páginas estruturadas + 50% dados binários densos
        if page_id % 2 == 0:
            return _generate_page_bytes("alta", page_id, rng)
        return rng.randbytes(PAGE_SIZE_BYTES)

    if workload == "baixa":
        # Alta entropia (vídeo/zip/criptografia): taxa próxima de 1:1
        return rng.randbytes(PAGE_SIZE_BYTES)

    raise ValueError(f"Perfil de carga inválido: '{workload}'.")


def _build_backend(
    mode: str,
    algorithm: str,
    pool_limit_bytes: int | None,
    seed: int,
) -> SwapBackend:
    if mode in ("hdd", "nvme"):
        return DiskSwapBackend(mode=mode, seed=seed)
    if mode == "zram":
        return ZramSwapBackend(
            algorithm=algorithm,
            pool_limit_bytes=pool_limit_bytes,
        )
    raise ValueError(f"Modo inválido: '{mode}'.")


def _run_with_frente_a_if_available(
    mode: str,
    workload: str,
    frames: int,
    processes: int,
    total_pages: int,
    total_accesses: int,
    quantum: int,
    backend: SwapBackend,
    seed: int,
) -> SimulationMetrics | None:
    """Tenta delegar ao núcleo da Frente A caso esteja implementado."""
    try:
        from src import scheduler as frente_a_scheduler  # type: ignore[attr-defined]
    except Exception:
        return None

    run_fn = getattr(frente_a_scheduler, "run_simulation", None)
    if callable(run_fn):
        raw = run_fn(
            backend=backend,
            workload_type=workload,
            num_frames=frames,
            num_processes=processes,
            total_pages=total_pages,
            total_accesses=total_accesses,
            quantum=quantum,
            seed=seed,
        )
        if isinstance(raw, SimulationMetrics):
            return raw
        if isinstance(raw, dict):
            return SimulationMetrics(**raw)
    return None


def run_single_simulation(
    mode: str,
    workload: str,
    frames: int = 64,
    processes: int = 8,
    total_pages: int = 160,
    total_accesses: int = 1600,
    quantum: int = 10,
    algorithm: str = "zlib",
    pool_kb: int = 256,
    seed: int = 42,
) -> SimulationMetrics:
    """Executa uma simulação completa para um modo e perfil de carga."""
    pool_limit_bytes = pool_kb * 1024 if pool_kb > 0 else None
    backend = _build_backend(mode, algorithm, pool_limit_bytes, seed)

    frente_a_result = _run_with_frente_a_if_available(
        mode=mode,
        workload=workload,
        frames=frames,
        processes=processes,
        total_pages=total_pages,
        total_accesses=total_accesses,
        quantum=quantum,
        backend=backend,
        seed=seed,
    )
    if frente_a_result is not None:
        return frente_a_result

    rng = random.Random(seed)
    pages_per_proc = max(1, total_pages // processes)
    actual_total_pages = pages_per_proc * processes

    # Gera páginas virtuais reais de 4 KB para cada processo
    page_data: dict[int, bytes] = {
        pid: _generate_page_bytes(workload, pid, rng)
        for pid in range(actual_total_pages)
    }

    # Gera sequência de acessos por processo com localidade temporal e espacial
    accesses_per_proc = max(1, total_accesses // processes)
    proc_queues: dict[int, deque[int]] = {}
    for p in range(processes):
        base = p * pages_per_proc
        hot_count = max(1, pages_per_proc // 3)
        hot_pages = list(range(base, base + hot_count))
        all_proc_pages = list(range(base, base + pages_per_proc))
        seq: deque[int] = deque()
        for idx in range(accesses_per_proc):
            if rng.random() < 0.70:
                seq.append(rng.choice(hot_pages))
            else:
                seq.append(all_proc_pages[(idx // 2) % pages_per_proc])
        proc_queues[p] = seq

    # RAM física gerenciada com política LRU O(1) via OrderedDict
    ram: OrderedDict[int, bytes] = OrderedDict()
    swapped_pages: set[int] = set()
    ready_queue: deque[int] = deque(range(processes))

    page_hits = 0
    page_faults = 0
    major_page_faults = 0
    swap_outs = 0
    swap_ins = 0
    context_switches_io = 0
    total_context_switches = 0
    cpu_useful_time_ms = 0.0
    compression_overhead_ms = 0.0
    io_blocked_time_ms = 0.0

    # Fallback para disco caso o pool ZRAM lote completamente
    overflow_disk: DiskSwapBackend | None = None

    while ready_queue:
        proc_id = ready_queue.popleft()
        ops_queue = proc_queues[proc_id]
        blocked_by_io = False

        for _ in range(quantum):
            if not ops_queue:
                break

            page_id = ops_queue.popleft()
            if page_id in ram:
                ram.move_to_end(page_id)
                page_hits += 1
                cpu_useful_time_ms += RAM_HIT_TIME_MS
                continue

            page_faults += 1
            step_io_ms = 0.0
            step_comp_ms = 0.0

            # Despejo de página vítima (Swap-Out) se a RAM estiver cheia
            if len(ram) >= frames:
                victim_id, victim_bytes = ram.popitem(last=False)
                try:
                    out_ms = backend.swap_out(victim_id, victim_bytes)
                    swapped_pages.add(victim_id)
                    swap_outs += 1
                    if backend.is_blocking_io:
                        step_io_ms += out_ms
                    else:
                        step_comp_ms += out_ms
                except ZramPoolFullError:
                    if overflow_disk is None:
                        overflow_disk = DiskSwapBackend(mode="hdd", seed=seed)
                    out_ms = overflow_disk.swap_out(victim_id, victim_bytes)
                    swapped_pages.add(victim_id)
                    swap_outs += 1
                    step_io_ms += out_ms

            # Recuperação da página (Swap-In) ou alocação inicial
            if page_id in swapped_pages:
                major_page_faults += 1
                swapped_pages.remove(page_id)
                try:
                    restored_bytes, in_ms = backend.swap_in(page_id)
                    if backend.is_blocking_io:
                        step_io_ms += in_ms
                    else:
                        step_comp_ms += in_ms
                except KeyError:
                    assert overflow_disk is not None
                    restored_bytes, in_ms = overflow_disk.swap_in(page_id)
                    step_io_ms += in_ms
                ram[page_id] = restored_bytes
                swap_ins += 1
            else:
                ram[page_id] = page_data[page_id]

            cpu_useful_time_ms += RAM_HIT_TIME_MS
            compression_overhead_ms += step_comp_ms
            io_blocked_time_ms += step_io_ms

            if step_io_ms > 0.0:
                blocked_by_io = True
                context_switches_io += 1
                break

        if ops_queue:
            ready_queue.append(proc_id)
            if ready_queue:
                total_context_switches += 1
        elif blocked_by_io and ready_queue:
            total_context_switches += 1

    total_ops = page_hits + page_faults
    total_time_ms = cpu_useful_time_ms + compression_overhead_ms + io_blocked_time_ms
    avg_response_ms = total_time_ms / total_ops if total_ops > 0 else 0.0
    throughput_ops_s = (total_ops / (total_time_ms / 1000.0)) if total_time_ms > 0 else 0.0

    comp_ratio = 1.0
    if isinstance(backend, ZramSwapBackend):
        comp_ratio = backend.average_compression_ratio

    return SimulationMetrics(
        mode=mode,
        workload=workload,
        frames=frames,
        processes=processes,
        total_pages=actual_total_pages,
        total_accesses=total_ops,
        page_hits=page_hits,
        page_faults=page_faults,
        major_page_faults=major_page_faults,
        swap_outs=swap_outs,
        swap_ins=swap_ins,
        context_switches_io=context_switches_io,
        total_context_switches=total_context_switches,
        cpu_useful_time_ms=round(cpu_useful_time_ms, 6),
        compression_overhead_ms=round(compression_overhead_ms, 6),
        io_blocked_time_ms=round(io_blocked_time_ms, 6),
        total_time_ms=round(total_time_ms, 6),
        avg_response_time_ms=round(avg_response_ms, 6),
        throughput_ops_s=round(throughput_ops_s, 2),
        compression_ratio=round(comp_ratio, 4),
    )


def export_metrics_csv(
    results: list[SimulationMetrics], csv_path: str | Path
) -> Path:
    """Exporta a lista de resultados para arquivo CSV."""
    path = Path(csv_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = [asdict(r) for r in results]
    fieldnames = list(rows[0].keys())
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    return path


def print_summary_table(results: list[SimulationMetrics]) -> None:
    """Exibe tabela comparativa formatada no terminal."""
    header = (
        f"{'Carga':<8} | {'Modo':<5} | {'Resp. Média (ms)':>16} | "
        f"{'Vazão (ops/s)':>14} | {'Trocas I/O':>10} | "
        f"{'Comp. Ratio':>11} | {'Tempo Total (ms)':>16}"
    )
    sep = "-" * len(header)
    print("\n" + sep)
    print(header)
    print(sep)
    for r in results:
        ratio_str = f"{r.compression_ratio:.2f}:1" if r.mode == "zram" else "1.00:1"
        print(
            f"{r.workload:<8} | {r.mode.upper():<5} | "
            f"{r.avg_response_time_ms:>16.4f} | "
            f"{r.throughput_ops_s:>14.1f} | "
            f"{r.context_switches_io:>10d} | "
            f"{ratio_str:>11} | "
            f"{r.total_time_ms:>16.3f}"
        )
    print(sep + "\n")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Simulador Comparativo: ZRAM vs. Swap Tradicional em Disco (HDD / SSD NVMe)."
    )
    parser.add_argument(
        "--modo",
        choices=["hdd", "nvme", "zram", "todos"],
        default="todos",
        help="Backend de swap a executar (padrão: todos).",
    )
    parser.add_argument(
        "--carga",
        choices=["alta", "mista", "baixa", "todas"],
        default="todas",
        help="Perfil de compressibilidade das páginas de 4 KB (padrão: todas).",
    )
    parser.add_argument(
        "--frames",
        type=int,
        default=64,
        help="Quantidade de frames físicos de RAM (padrão: 64 = 256 KB).",
    )
    parser.add_argument(
        "--processos",
        type=int,
        default=8,
        help="Número de processos concorrentes (padrão: 8).",
    )
    parser.add_argument(
        "--paginas",
        type=int,
        default=160,
        help="Demanda total de páginas virtuais de 4 KB (padrão: 160 = 640 KB).",
    )
    parser.add_argument(
        "--acessos",
        type=int,
        default=1600,
        help="Total de acessos à memória na simulação (padrão: 1600).",
    )
    parser.add_argument(
        "--quantum",
        type=int,
        default=10,
        help="Fatia de acessos por turno no escalonador Round-Robin (padrão: 10).",
    )
    parser.add_argument(
        "--algoritmo",
        choices=["zlib", "lz4"],
        default="zlib",
        help="Algoritmo de compressão da ZRAM (padrão: zlib).",
    )
    parser.add_argument(
        "--pool-kb",
        type=int,
        default=256,
        help="Limite do pool comprimido ZRAM em KB; 0 para ilimitado (padrão: 256).",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=42,
        help="Semente pseudoaleatória para reprodutibilidade (padrão: 42).",
    )
    parser.add_argument(
        "--output-dir",
        default="results",
        help="Diretório de saída para CSV e gráficos PNG (padrão: results).",
    )
    parser.add_argument(
        "--no-plots",
        action="store_true",
        help="Executa a simulação e exporta o CSV sem gerar imagens PNG.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    modes = ["hdd", "nvme", "zram"] if args.modo == "todos" else [args.modo]
    workloads = ["alta", "mista", "baixa"] if args.carga == "todas" else [args.carga]

    results: list[SimulationMetrics] = []
    for workload in workloads:
        for mode in modes:
            metrics = run_single_simulation(
                mode=mode,
                workload=workload,
                frames=args.frames,
                processes=args.processos,
                total_pages=args.paginas,
                total_accesses=args.acessos,
                quantum=args.quantum,
                algorithm=args.algoritmo,
                pool_kb=args.pool_kb,
                seed=args.seed,
            )
            results.append(metrics)

    print_summary_table(results)

    out_dir = Path(args.output_dir)
    csv_path = export_metrics_csv(results, out_dir / "metricas.csv")
    print(f"Métricas exportadas para: {csv_path}")

    if not args.no_plots:
        plot_paths = generate_all_plots([asdict(r) for r in results], output_dir=out_dir)
        for p in plot_paths:
            print(f"Gráfico gerado: {p}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
