"""Unidade de Gerenciamento de Memória (MMU): frames físicos, tabela de páginas e LRU O(1)."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass

from src.disk_swap import DiskSwapBackend
from src.interfaces import SwapBackend
from src.zram_swap import ZramPoolFullError

RAM_HIT_TIME_MS = 0.0001  # 100 ns


@dataclass
class PageAccessResult:
    """Resultado detalhado de um acesso à memória pela MMU."""

    hit: bool
    cpu_time_ms: float
    compression_time_ms: float
    io_time_ms: float
    swapped_out: bool = False
    swapped_in: bool = False


class MMU:
    """Gerencia a RAM física com política de substituição LRU em tempo O(1)."""

    def __init__(
        self,
        num_frames: int,
        backend: SwapBackend,
        seed: int = 42,
    ) -> None:
        if num_frames <= 0:
            raise ValueError("num_frames deve ser maior que zero.")

        self.num_frames = num_frames
        self.backend = backend
        self.seed = seed

        self.ram: OrderedDict[int, bytes] = OrderedDict()
        self.swapped_pages: set[int] = set()
        self.overflow_disk: DiskSwapBackend | None = None

        self.page_hits: int = 0
        self.page_faults: int = 0
        self.major_page_faults: int = 0
        self.swap_outs: int = 0
        self.swap_ins: int = 0

    def access_page(self, page_id: int, initial_data: bytes) -> PageAccessResult:
        """Traduz e executa o acesso a uma página virtual de 4 KB."""
        if page_id in self.ram:
            self.ram.move_to_end(page_id)
            self.page_hits += 1
            return PageAccessResult(
                hit=True,
                cpu_time_ms=RAM_HIT_TIME_MS,
                compression_time_ms=0.0,
                io_time_ms=0.0,
            )

        self.page_faults += 1
        step_io_ms = 0.0
        step_comp_ms = 0.0
        did_swap_out = False
        did_swap_in = False

        if len(self.ram) >= self.num_frames:
            victim_id, victim_bytes = self.ram.popitem(last=False)
            try:
                out_ms = self.backend.swap_out(victim_id, victim_bytes)
                if self.backend.is_blocking_io:
                    step_io_ms += out_ms
                else:
                    step_comp_ms += out_ms
            except ZramPoolFullError:
                if self.overflow_disk is None:
                    self.overflow_disk = DiskSwapBackend(mode="hdd", seed=self.seed)
                out_ms = self.overflow_disk.swap_out(victim_id, victim_bytes)
                step_io_ms += out_ms

            self.swapped_pages.add(victim_id)
            self.swap_outs += 1
            did_swap_out = True

        if page_id in self.swapped_pages:
            self.major_page_faults += 1
            self.swapped_pages.remove(page_id)
            try:
                restored_bytes, in_ms = self.backend.swap_in(page_id)
                if self.backend.is_blocking_io:
                    step_io_ms += in_ms
                else:
                    step_comp_ms += in_ms
            except KeyError:
                assert self.overflow_disk is not None
                restored_bytes, in_ms = self.overflow_disk.swap_in(page_id)
                step_io_ms += in_ms

            self.ram[page_id] = restored_bytes
            self.swap_ins += 1
            did_swap_in = True
        else:
            self.ram[page_id] = initial_data

        return PageAccessResult(
            hit=False,
            cpu_time_ms=RAM_HIT_TIME_MS,
            compression_time_ms=step_comp_ms,
            io_time_ms=step_io_ms,
            swapped_out=did_swap_out,
            swapped_in=did_swap_in,
        )