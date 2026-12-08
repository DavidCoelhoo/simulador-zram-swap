"""Escalonador Round-Robin, transição de estados de processos e ponto de integração com main.py."""

from __future__ import annotations

from collections import deque
from typing import Any

from src.interfaces import SwapBackend
from src.mmu import MMU
from src.workload import Process, ProcessState, generate_workload
from src.zram_swap import ZramSwapBackend


class RoundRobinScheduler:
    """Controla a execução concorrente em Round-Robin e trocas de contexto por I/O."""

    def __init__(self, mmu: MMU, processes: list[Process], quantum: int = 10) -> None:
        if quantum <= 0:
            raise ValueError("quantum deve ser maior que zero.")
        self.mmu = mmu
        self.ready_queue: deque[Process] = deque(processes)
        self.quantum = quantum

        self.context_switches_io: int = 0
        self.total_context_switches: int = 0
        self.cpu_useful_time_ms: float = 0.0
        self.compression_overhead_ms: float = 0.0
        self.io_blocked_time_ms: float = 0.0

    def run(self) -> None:
        """Executa todos os processos até concluírem seus acessos à memória."""
        while self.ready_queue:
            process = self.ready_queue.popleft()
            process.state = ProcessState.EXECUTANDO
            blocked_by_io = False

            for _ in range(self.quantum):
                if not process.has_pending_accesses():
                    break

                page_id = process.next_page_id()
                result = self.mmu.access_page(page_id, process.pages[page_id])

                self.cpu_useful_time_ms += result.cpu_time_ms
                self.compression_overhead_ms += result.compression_time_ms
                self.io_blocked_time_ms += result.io_time_ms

                if result.io_time_ms > 0.0:
                    process.state = ProcessState.BLOQUEADO
                    blocked_by_io = True
                    self.context_switches_io += 1
                    break

            if process.has_pending_accesses():
                process.state = ProcessState.PRONTO
                self.ready_queue.append(process)
                if self.ready_queue:
                    self.total_context_switches += 1
            else:
                process.state = ProcessState.FINALIZADO
                if blocked_by_io and self.ready_queue:
                    self.total_context_switches += 1


def run_simulation(
    backend: SwapBackend,
    workload_type: str,
    num_frames: int,
    num_processes: int,
    total_pages: int,
    total_accesses: int,
    quantum: int = 10,
    seed: int = 42,
) -> dict[str, Any]:
    """
    Gancho oficial chamado por src/main.py para executar a simulação usando o núcleo da Frente A.
    Retorna um dicionário com exatamente os campos de SimulationMetrics.
    """
    processes, actual_total_pages = generate_workload(
        workload_type=workload_type,
        num_processes=num_processes,
        total_pages=total_pages,
        total_accesses=total_accesses,
        seed=seed,
    )

    mmu = MMU(num_frames=num_frames, backend=backend, seed=seed)
    scheduler = RoundRobinScheduler(mmu=mmu, processes=processes, quantum=quantum)
    scheduler.run()

    total_ops = mmu.page_hits + mmu.page_faults
    total_time_ms = (
        scheduler.cpu_useful_time_ms
        + scheduler.compression_overhead_ms
        + scheduler.io_blocked_time_ms
    )
    avg_response_ms = total_time_ms / total_ops if total_ops > 0 else 0.0
    throughput_ops_s = (
        (total_ops / (total_time_ms / 1000.0)) if total_time_ms > 0 else 0.0
    )

    if isinstance(backend, ZramSwapBackend):
        mode = "zram"
        comp_ratio = backend.average_compression_ratio
    else:
        mode = getattr(backend, "mode", backend.name.lower())
        comp_ratio = 1.0

    return {
        "mode": mode,
        "workload": workload_type,
        "frames": num_frames,
        "processes": num_processes,
        "total_pages": actual_total_pages,
        "total_accesses": total_ops,
        "page_hits": mmu.page_hits,
        "page_faults": mmu.page_faults,
        "major_page_faults": mmu.major_page_faults,
        "swap_outs": mmu.swap_outs,
        "swap_ins": mmu.swap_ins,
        "context_switches_io": scheduler.context_switches_io,
        "total_context_switches": scheduler.total_context_switches,
        "cpu_useful_time_ms": round(scheduler.cpu_useful_time_ms, 6),
        "compression_overhead_ms": round(scheduler.compression_overhead_ms, 6),
        "io_blocked_time_ms": round(scheduler.io_blocked_time_ms, 6),
        "total_time_ms": round(total_time_ms, 6),
        "avg_response_time_ms": round(avg_response_ms, 6),
        "throughput_ops_s": round(throughput_ops_s, 2),
        "compression_ratio": round(comp_ratio, 4),
    }