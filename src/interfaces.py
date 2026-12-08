"""Contrato de integração entre o núcleo do SO (Frente A) e os motores de swap (Frente B)."""

from __future__ import annotations

from abc import ABC, abstractmethod

PAGE_SIZE_BYTES = 4096


class SwapBackend(ABC):
    """Interface padrão para backends de área de troca (HDD, SSD NVMe e ZRAM)."""

    name: str = "base"
    is_blocking_io: bool = True

    @abstractmethod
    def swap_out(self, page_id: int, data: bytes) -> float:
        """Recebe uma página de 4.096 bytes e retorna o tempo gasto (em ms)."""
        raise NotImplementedError

    @abstractmethod
    def swap_in(self, page_id: int) -> tuple[bytes, float]:
        """Recupera a página original e retorna (dados_4kb, tempo_gasto_em_ms)."""
        raise NotImplementedError

    def get_stats(self) -> dict[str, float | int | str]:
        """Retorna métricas acumuladas do backend para relatório e gráficos."""
        return {"backend": self.name}
