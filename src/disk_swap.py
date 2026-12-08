"""Simulação de Swap tradicional em disco (HDD mecânico e SSD NVMe)."""

from __future__ import annotations

import random
from collections import deque
from dataclasses import dataclass

from src.interfaces import PAGE_SIZE_BYTES, SwapBackend

DEFAULT_HDD_LATENCY_MS = 8.0
DEFAULT_NVME_LATENCY_MS = 0.08


@dataclass(frozen=True)
class DiskProfile:
    """Parâmetros físicos simulados para um dispositivo de bloco."""

    name: str
    base_latency_ms: float
    queue_penalty_ms: float
    max_parallel_queues: int
    jitter_ratio: float


DISK_PROFILES: dict[str, DiskProfile] = {
    "hdd": DiskProfile(
        name="HDD",
        base_latency_ms=DEFAULT_HDD_LATENCY_MS,
        queue_penalty_ms=0.65,
        max_parallel_queues=1,
        jitter_ratio=0.10,
    ),
    "nvme": DiskProfile(
        name="SSD NVMe",
        base_latency_ms=DEFAULT_NVME_LATENCY_MS,
        queue_penalty_ms=0.005,
        max_parallel_queues=8,
        jitter_ratio=0.05,
    ),
}


class DiskSwapBackend(SwapBackend):
    """Backend de swap em disco com fila de I/O e latência configurável."""

    is_blocking_io: bool = True

    def __init__(
        self,
        mode: str = "hdd",
        latency_ms: float | None = None,
        jitter_ratio: float | None = None,
        seed: int = 42,
    ) -> None:
        normalized_mode = mode.lower()
        if normalized_mode not in DISK_PROFILES:
            valid = ", ".join(DISK_PROFILES.keys())
            raise ValueError(f"Modo de disco inválido '{mode}'. Use: {valid}.")

        profile = DISK_PROFILES[normalized_mode]
        self.mode = normalized_mode
        self.name = profile.name
        self.base_latency_ms = (
            float(latency_ms) if latency_ms is not None else profile.base_latency_ms
        )
        self.queue_penalty_ms = profile.queue_penalty_ms
        self.max_parallel_queues = profile.max_parallel_queues
        self.jitter_ratio = (
            float(jitter_ratio) if jitter_ratio is not None else profile.jitter_ratio
        )
        self._rng = random.Random(seed)

        self._storage: dict[int, bytes] = {}
        self._io_queue: deque[tuple[str, int]] = deque()
        self._burst_depth: int = 0

        # Métricas acumuladas
        self.swap_out_count: int = 0
        self.swap_in_count: int = 0
        self.total_io_time_ms: float = 0.0
        self.total_queue_wait_ms: float = 0.0
        self.bytes_written: int = 0
        self.bytes_read: int = 0
        self.max_queue_depth: int = 0

    def _compute_io_latency_ms(self, op: str, page_id: int) -> float:
        """Simula o enfileiramento na fila do dispositivo e calcula a latência."""
        self._io_queue.append((op, page_id))
        self._burst_depth = min(self._burst_depth + 1, 16)
        self.max_queue_depth = max(self.max_queue_depth, self._burst_depth)

        effective_wait_slots = max(0, self._burst_depth - self.max_parallel_queues)
        queue_wait = effective_wait_slots * self.queue_penalty_ms

        jitter = 1.0
        if self.jitter_ratio > 0.0:
            jitter = self._rng.uniform(1.0 - self.jitter_ratio, 1.0 + self.jitter_ratio)

        # Despacha a requisição concluída da fila e reduz suavemente a pressão de rajada
        self._io_queue.popleft()
        self._burst_depth = max(0, self._burst_depth - 1)

        service_time = self.base_latency_ms * jitter
        self.total_queue_wait_ms += queue_wait
        return service_time + queue_wait

    def swap_out(self, page_id: int, data: bytes) -> float:
        """Grava uma página de 4.096 bytes no dispositivo de swap simulado."""
        if len(data) != PAGE_SIZE_BYTES:
            raise ValueError(
                f"Página inválida ({len(data)} bytes); esperado {PAGE_SIZE_BYTES} bytes."
            )

        self._storage[page_id] = bytes(data)
        elapsed_ms = self._compute_io_latency_ms("write", page_id)

        self.swap_out_count += 1
        self.bytes_written += PAGE_SIZE_BYTES
        self.total_io_time_ms += elapsed_ms
        return elapsed_ms

    def swap_in(self, page_id: int) -> tuple[bytes, float]:
        """Lê uma página de 4.096 bytes do dispositivo de swap simulado."""
        if page_id not in self._storage:
            raise KeyError(f"Página {page_id} não encontrada no swap ({self.name}).")

        data = self._storage.pop(page_id)
        elapsed_ms = self._compute_io_latency_ms("read", page_id)

        self.swap_in_count += 1
        self.bytes_read += PAGE_SIZE_BYTES
        self.total_io_time_ms += elapsed_ms
        return data, elapsed_ms

    def notify_burst_pressure(self, pending_ops: int) -> None:
        """Permite ao escalonador informar contenção simultânea na fila de I/O."""
        self._burst_depth = max(self._burst_depth, max(0, pending_ops))

    def get_stats(self) -> dict[str, float | int | str]:
        """Retorna estatísticas detalhadas do backend de disco."""
        total_ops = self.swap_out_count + self.swap_in_count
        avg_latency = self.total_io_time_ms / total_ops if total_ops > 0 else 0.0
        return {
            "backend": self.name,
            "mode": self.mode,
            "swap_out_count": self.swap_out_count,
            "swap_in_count": self.swap_in_count,
            "total_io_time_ms": round(self.total_io_time_ms, 6),
            "total_queue_wait_ms": round(self.total_queue_wait_ms, 6),
            "avg_latency_ms": round(avg_latency, 6),
            "bytes_written": self.bytes_written,
            "bytes_read": self.bytes_read,
            "pages_stored": len(self._storage),
            "max_queue_depth": self.max_queue_depth,
        }
