"""Testes unitários e de integração para os módulos da Frente B."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from src.disk_swap import DiskSwapBackend
from src.interfaces import PAGE_SIZE_BYTES
from src.main import export_metrics_csv, run_single_simulation
from src.plots import generate_all_plots, load_metrics_csv
from src.zram_swap import ZramPoolFullError, ZramSwapBackend


class TestDiskSwapBackend(unittest.TestCase):
    def test_hdd_and_nvme_latencies_and_integrity(self) -> None:
        payload = b"A" * PAGE_SIZE_BYTES
        hdd = DiskSwapBackend(mode="hdd", jitter_ratio=0.0)
        nvme = DiskSwapBackend(mode="nvme", jitter_ratio=0.0)

        out_hdd = hdd.swap_out(1, payload)
        out_nvme = nvme.swap_out(1, payload)
        self.assertGreaterEqual(out_hdd, 8.0)
        self.assertAlmostEqual(out_nvme, 0.08, places=4)

        data_hdd, in_hdd = hdd.swap_in(1)
        data_nvme, in_nvme = nvme.swap_in(1)
        self.assertEqual(data_hdd, payload)
        self.assertEqual(data_nvme, payload)
        self.assertGreater(in_hdd, in_nvme)

    def test_invalid_page_size_and_missing_page(self) -> None:
        hdd = DiskSwapBackend(mode="hdd")
        with self.assertRaises(ValueError):
            hdd.swap_out(1, b"curta")
        with self.assertRaises(KeyError):
            hdd.swap_in(999)


class TestZramSwapBackend(unittest.TestCase):
    def test_real_compression_and_decompression(self) -> None:
        zram = ZramSwapBackend(algorithm="zlib", pool_limit_bytes=64 * 1024)
        compressible = (b"IFCE_ZRAM_TEST_" * 300)[:PAGE_SIZE_BYTES]

        t_out = zram.swap_out(10, compressible)
        self.assertGreater(t_out, 0.0)
        self.assertGreater(zram.average_compression_ratio, 3.0)

        restored, t_in = zram.swap_in(10)
        self.assertGreater(t_in, 0.0)
        self.assertEqual(restored, compressible)
        self.assertEqual(zram.current_pool_bytes, 0)

    def test_incompressible_data_ratio_near_one(self) -> None:
        zram = ZramSwapBackend(algorithm="zlib", pool_limit_bytes=64 * 1024)
        random_page = os.urandom(PAGE_SIZE_BYTES)
        zram.swap_out(20, random_page)
        self.assertLessEqual(zram.average_compression_ratio, 1.05)
        self.assertEqual(zram.incompressible_pages, 1)

    def test_pool_limit_enforcement(self) -> None:
        zram = ZramSwapBackend(algorithm="zlib", pool_limit_bytes=5000)
        p1 = os.urandom(PAGE_SIZE_BYTES)
        p2 = os.urandom(PAGE_SIZE_BYTES)
        zram.swap_out(1, p1)
        with self.assertRaises(ZramPoolFullError):
            zram.swap_out(2, p2)
        self.assertEqual(zram.pool_full_rejections, 1)


class TestEndToEndSimulationAndPlots(unittest.TestCase):
    def test_simulation_csv_and_plots(self) -> None:
        results = [
            run_single_simulation(mode="hdd", workload="alta", frames=16, processes=4, total_pages=32, total_accesses=160),
            run_single_simulation(mode="nvme", workload="alta", frames=16, processes=4, total_pages=32, total_accesses=160),
            run_single_simulation(mode="zram", workload="alta", frames=16, processes=4, total_pages=32, total_accesses=160),
        ]
        self.assertEqual(results[2].context_switches_io, 0)
        self.assertGreater(results[0].avg_response_time_ms, results[2].avg_response_time_ms)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            csv_path = export_metrics_csv(results, tmp_dir / "metricas.csv")
            loaded = load_metrics_csv(csv_path)
            self.assertEqual(len(loaded), 3)

            plots = generate_all_plots(loaded, output_dir=tmp_dir)
            self.assertEqual(len(plots), 5)
            for p in plots:
                self.assertTrue(p.exists())
                self.assertGreater(p.stat().st_size, 0)


if __name__ == "__main__":
    unittest.main()
