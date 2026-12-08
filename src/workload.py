"""Geração de carga de trabalho: processos concorrentes, localidade e páginas reais de 4 KB."""

from __future__ import annotations

import random
from collections import deque
from dataclasses import dataclass
from enum import Enum

from src.interfaces import PAGE_SIZE_BYTES


class ProcessState(Enum):
    PRONTO = "PRONTO"
    EXECUTANDO = "EXECUTANDO"
    BLOQUEADO = "BLOQUEADO"
    FINALIZADO = "FINALIZADO"


@dataclass
class Process:
    """Representa um processo concorrente com suas páginas virtuais e sequência de acessos."""

    pid: int
    pages: dict[int, bytes]
    access_queue: deque[int]
    state: ProcessState = ProcessState.PRONTO

    def has_pending_accesses(self) -> bool:
        return bool(self.access_queue)

    def next_page_id(self) -> int:
        return self.access_queue.popleft()


def generate_page_bytes(workload_type: str, page_id: int, rng: random.Random) -> bytes:
    """Gera um bloco real de 4.096 bytes conforme o perfil de compressibilidade."""
    if workload_type == "alta":
        header = f"PID_PAGE={page_id:04d};STRUCT=SESSION_CACHE;".encode("ascii")
        dense_part = rng.randbytes(960)
        sparse_part = (header + b"0000_MEM_BLOCK_DATA_") * 64
        return (dense_part + sparse_part)[:PAGE_SIZE_BYTES]

    if workload_type == "mista":
        if page_id % 2 == 0:
            return generate_page_bytes("alta", page_id, rng)
        return rng.randbytes(PAGE_SIZE_BYTES)

    if workload_type == "baixa":
        return rng.randbytes(PAGE_SIZE_BYTES)

    raise ValueError(
        f"Perfil de carga inválido: '{workload_type}'. Use 'alta', 'mista' ou 'baixa'."
    )


def generate_workload(
    workload_type: str = "mista",
    num_processes: int = 8,
    total_pages: int = 160,
    total_accesses: int = 1600,
    seed: int = 42,
) -> tuple[list[Process], int]:
    """
    Instancia N processos concorrentes com localidade temporal e espacial.
    Retorna (lista_de_processos, total_real_de_paginas).
    """
    if num_processes <= 0:
        raise ValueError("num_processes deve ser maior que zero.")

    rng = random.Random(seed)
    pages_per_proc = max(1, total_pages // num_processes)
    actual_total_pages = pages_per_proc * num_processes
    accesses_per_proc = max(1, total_accesses // num_processes)

    processes: list[Process] = []

    for pid in range(num_processes):
        base = pid * pages_per_proc
        proc_page_ids = list(range(base, base + pages_per_proc))

        pages: dict[int, bytes] = {
            page_id: generate_page_bytes(workload_type, page_id, rng)
            for page_id in proc_page_ids
        }

        hot_count = max(1, pages_per_proc // 3)
        hot_pages = proc_page_ids[:hot_count]

        access_queue: deque[int] = deque()
        for idx in range(accesses_per_proc):
            if rng.random() < 0.70:
                access_queue.append(rng.choice(hot_pages))
            else:
                access_queue.append(proc_page_ids[(idx // 2) % pages_per_proc])

        processes.append(
            Process(
                pid=pid,
                pages=pages,
                access_queue=access_queue,
            )
        )

    return processes, actual_total_pages