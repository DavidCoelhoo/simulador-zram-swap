"""Simulação de ZRAM: swap comprimido em RAM com medição real de CPU (zlib/lz4)."""

from __future__ import annotations

import time
import zlib
from dataclasses import dataclass

from src.interfaces import PAGE_SIZE_BYTES, SwapBackend

try:
    import lz4.block as _lz4_block  # type: ignore[import-not-found]
except ImportError:
    _lz4_block = None


class ZramPoolFullError(MemoryError):
    """Exceção lançada quando o pool comprimido da ZRAM atinge o limite de bytes."""


@dataclass
class _ZramSlot:
    compressed_data: bytes
    original_size: int
    compressed_size: int


class ZramSwapBackend(SwapBackend):
    """Backend ZRAM com compressão real de páginas de 4.096 bytes em memória."""

    is_blocking_io: bool = False

    def __init__(
        self,
        algorithm: str = "zlib",
        compression_level: int = 1,
        pool_limit_bytes: int | None = 512 * 1024,
    ) -> None:
        normalized_algo = algorithm.lower()
        if normalized_algo not in ("zlib", "lz4"):
            raise ValueError(f"Algoritmo inválido '{algorithm}'. Use 'zlib' ou 'lz4'.")
        if normalized_algo == "lz4" and _lz4_block is None:
            raise ImportError(
                "Biblioteca 'lz4' não instalada. Instale 'lz4' ou utilize algorithm='zlib'."
            )
        if pool_limit_bytes is not None and pool_limit_bytes <= 0:
            raise ValueError("pool_limit_bytes deve ser positivo ou None.")

        self.algorithm = normalized_algo
        self.compression_level = compression_level
        self.pool_limit_bytes = pool_limit_bytes
        self.name = f"ZRAM ({self.algorithm.upper()})"

        self._pool: dict[int, _ZramSlot] = {}
        self.current_pool_bytes: int = 0
        self.peak_pool_bytes: int = 0

        # Métricas acumuladas
        self.swap_out_count: int = 0
        self.swap_in_count: int = 0
        self.total_uncompressed_bytes: int = 0
        self.total_compressed_bytes: int = 0
        self.total_compression_time_ms: float = 0.0
        self.total_decompression_time_ms: float = 0.0
        self.incompressible_pages: int = 0
        self.pool_full_rejections: int = 0

    def _compress_block(self, data: bytes) -> bytes:
        if self.algorithm == "lz4":
            return _lz4_block.compress(data, store_size=True)
        return zlib.compress(data, level=self.compression_level)

    def _decompress_block(self, payload: bytes) -> bytes:
        if self.algorithm == "lz4":
            return _lz4_block.decompress(payload)
        return zlib.decompress(payload)

    def swap_out(self, page_id: int, data: bytes) -> float:
        """Comprime uma página de 4.096 bytes e armazena no pool ZRAM."""
        if len(data) != PAGE_SIZE_BYTES:
            raise ValueError(
                f"Página inválida ({len(data)} bytes); esperado {PAGE_SIZE_BYTES} bytes."
            )

        t0 = time.perf_counter()
        compressed = self._compress_block(data)
        t1 = time.perf_counter()
        elapsed_ms = (t1 - t0) * 1000.0

        compressed_size = len(compressed)
        existing_size = self._pool[page_id].compressed_size if page_id in self._pool else 0
        projected_pool_bytes = self.current_pool_bytes - existing_size + compressed_size

        if self.pool_limit_bytes is not None and projected_pool_bytes > self.pool_limit_bytes:
            self.pool_full_rejections += 1
            raise ZramPoolFullError(
                f"Pool ZRAM cheio ({projected_pool_bytes} B > limite de {self.pool_limit_bytes} B)."
            )

        self._pool[page_id] = _ZramSlot(
            compressed_data=compressed,
            original_size=PAGE_SIZE_BYTES,
            compressed_size=compressed_size,
        )
        self.current_pool_bytes = projected_pool_bytes
        self.peak_pool_bytes = max(self.peak_pool_bytes, self.current_pool_bytes)

        self.swap_out_count += 1
        self.total_uncompressed_bytes += PAGE_SIZE_BYTES
        self.total_compressed_bytes += compressed_size
        self.total_compression_time_ms += elapsed_ms
        if compressed_size >= PAGE_SIZE_BYTES:
            self.incompressible_pages += 1

        return elapsed_ms

    def swap_in(self, page_id: int) -> tuple[bytes, float]:
        """Descomprime a página do pool ZRAM e retorna (dados_4kb, tempo_ms)."""
        if page_id not in self._pool:
            raise KeyError(f"Página {page_id} não encontrada no pool ZRAM.")

        slot = self._pool.pop(page_id)
        self.current_pool_bytes -= slot.compressed_size

        t0 = time.perf_counter()
        decompressed = self._decompress_block(slot.compressed_data)
        t1 = time.perf_counter()
        elapsed_ms = (t1 - t0) * 1000.0

        self.swap_in_count += 1
        self.total_decompression_time_ms += elapsed_ms
        return decompressed, elapsed_ms

    @property
    def average_compression_ratio(self) -> float:
        """Razão média de compressão (ex.: 3.5 significa redução de 3,5:1)."""
        if self.total_compressed_bytes == 0:
            return 1.0
        return self.total_uncompressed_bytes / self.total_compressed_bytes

    @property
    def space_savings_pct(self) -> float:
        """Percentual médio de economia de memória nas páginas comprimidas."""
        if self.total_uncompressed_bytes == 0:
            return 0.0
        return (1.0 - (self.total_compressed_bytes / self.total_uncompressed_bytes)) * 100.0

    def get_stats(self) -> dict[str, float | int | str]:
        """Retorna estatísticas detalhadas do backend ZRAM."""
        total_cpu_ms = self.total_compression_time_ms + self.total_decompression_time_ms
        return {
            "backend": self.name,
            "algorithm": self.algorithm,
            "swap_out_count": self.swap_out_count,
            "swap_in_count": self.swap_in_count,
            "total_uncompressed_bytes": self.total_uncompressed_bytes,
            "total_compressed_bytes": self.total_compressed_bytes,
            "current_pool_bytes": self.current_pool_bytes,
            "peak_pool_bytes": self.peak_pool_bytes,
            "pool_limit_bytes": self.pool_limit_bytes or -1,
            "average_compression_ratio": round(self.average_compression_ratio, 4),
            "space_savings_pct": round(self.space_savings_pct, 2),
            "total_compression_time_ms": round(self.total_compression_time_ms, 6),
            "total_decompression_time_ms": round(self.total_decompression_time_ms, 6),
            "total_cpu_time_ms": round(total_cpu_ms, 6),
            "incompressible_pages": self.incompressible_pages,
            "pool_full_rejections": self.pool_full_rejections,
            "pages_stored": len(self._pool),
        }
