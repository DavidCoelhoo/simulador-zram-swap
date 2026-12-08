"""Testes unitários da Frente A: Workload, MMU (LRU O(1)) e Escalonador Round-Robin."""

from __future__ import annotations

import unittest

from src.interfaces import PAGE_SIZE_BYTES, SwapBackend
from src.mmu import MMU
from src.scheduler import run_simulation
from src.workload import generate_workload


class MockSwapBackend(SwapBackend):
    """Backend simulado em memória para testar MMU e Scheduler de forma isolada."""

    def __init__(self, latency_ms: float = 1.0, is_blocking_io: bool = True) -> None:
        self.name = "mock"
        self.mode = "mock"
        self.latency_ms = latency_ms
        self.is_blocking_io = is_blocking_io
        self.storage: dict[int, bytes] = {}

    def swap_out(self, page_id: int, data: bytes) -> float:
        self.storage[page_id] = data
        return self.latency_ms

    def swap_in(self, page_id: int) -> tuple[bytes, float]:
        return self.storage.pop(page_id), self.latency_ms


class TestFrenteA(unittest.TestCase):
    def test_lru_evicts_least_recently_used(self) -> None:
        backend = MockSwapBackend()
        mmu = MMU(num_frames=2, backend=backend)

        p1 = b"A" * PAGE_SIZE_BYTES
        p2 = b"B" * PAGE_SIZE_BYTES
        p3 = b"C" * PAGE_SIZE_BYTES

        mmu.access_page(1, p1)
        mmu.access_page(2, p2)
        mmu.access_page(1, p1)
        mmu.access_page(3, p3)

        self.assertIn(2, backend.storage)
        self.assertIn(1, mmu.ram)
        self.assertIn(3, mmu.ram)
        self.assertEqual(mmu.page_hits, 1)
        self.assertEqual(mmu.swap_outs, 1)

    def test_swap_in_preserves_4kb_integrity(self) -> None:
        backend = MockSwapBackend()
        mmu = MMU(num_frames=1, backend=backend)

        original_data = bytes(range(256)) * 16
        other_data = b"\xff" * PAGE_SIZE_BYTES

        mmu.access_page(10, original_data)
        mmu.access_page(20, other_data)
        res = mmu.access_page(10, b"")

        self.assertTrue(res.swapped_in)
        self.assertEqual(mmu.ram[10], original_data)
        self.assertEqual(len(mmu.ram[10]), PAGE_SIZE_BYTES)
        self.assertEqual(mmu.major_page_faults, 1)

    def test_workload_generates_exact_4kb_pages(self) -> None:
        for profile in ("alta", "mista", "baixa"):
            processes, total_pages = generate_workload(
                workload_type=profile,
                num_processes=4,
                total_pages=40,
                total_accesses=80,
                seed=42,
            )
            self.assertEqual(len(processes), 4)
            self.assertEqual(total_pages, 40)
            for proc in processes:
                for page_bytes in proc.pages.values():
                    self.assertEqual(len(page_bytes), PAGE_SIZE_BYTES)

    def test_run_simulation_integration_hook(self) -> None:
        backend = MockSwapBackend(latency_ms=2.0, is_blocking_io=True)
        metrics = run_simulation(
            backend=backend,
            workload_type="mista",
            num_frames=16,
            num_processes=4,
            total_pages=40,
            total_accesses=120,
            quantum=5,
            seed=42,
        )
        self.assertEqual(metrics["total_accesses"], 120)
        self.assertGreater(metrics["context_switches_io"], 0)
        self.assertGreater(metrics["throughput_ops_s"], 0.0)


if __name__ == "__main__":
    unittest.main()