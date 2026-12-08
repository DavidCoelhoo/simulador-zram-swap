# Simulador Comparativo: ZRAM vs. Swap Tradicional em Disco (HDD / SSD NVMe)

**Instituição:** IFCE Campus Maracanaú  
**Disciplina:** Sistemas Operacionais (Prof. Daniel Ferreira — 2026.1)  
**Tema:** Análise Comparativa de Desempenho entre ZRAM e Swap Tradicional em Disco sob Contenção de Memória  

---

## 1. Visão Geral

Este projeto implementa um simulador computacional em Python para comparar o comportamento de três estratégias de *swap* sob contenção de memória RAM:

- **HDD (~8,0 ms):** disco rígido mecânico modelado com fila de I/O e latência de milissegundos.
- **SSD NVMe (~0,08 ms):** armazenamento em estado sólido com baixa latência e múltiplas filas.
- **ZRAM:** dispositivo de bloco virtual comprimido em RAM, realizando compressão e descompressão reais de páginas de **4.096 bytes** via `zlib` (ou `lz4` opcional) com medição real de tempo de CPU (`time.perf_counter()`).

O tema articula diretamente dois pilares da ementa:
1. **Gerenciamento de Memória:** paginação sob demanda, *page faults*, política de substituição **LRU** ($O(1)$), compressão em RAM e controle de limite de *pool*.
2. **Gerenciamento de Processos:** escalonamento **Round-Robin**, transição de estados (*Executando → Bloqueado por I/O → Pronto*) e trocas de contexto forçadas.

---

## 2. Estrutura do Repositório

```text
simulador-zram-swap/
├── src/
│   ├── interfaces.py   # Contrato padrão SwapBackend (swap_out / swap_in)
│   ├── workload.py     # [Frente A] Geração de processos e páginas de 4 KB
│   ├── mmu.py          # [Frente A] Tabela de páginas, RAM física e LRU
│   ├── scheduler.py    # [Frente A] Escalonador Round-Robin e estados
│   ├── disk_swap.py    # [Frente B] Simulação de Swap em HDD e SSD NVMe
│   ├── zram_swap.py    # [Frente B] Compressão real em RAM e pool ZRAM
│   ├── main.py         # [Frente B] CLI e orquestração experimental
│   └── plots.py        # [Frente B] Geração automática dos gráficos PNG
├── tests/
│   ├── test_mmu.py     # [Frente A] Testes unitários da MMU/LRU
│   └── test_frente_b.py# [Frente B] Testes dos motores de swap, CLI e gráficos
├── results/            # Gráficos PNG e metricas.csv gerados automaticamente
├── requirements.txt    # Dependências Python
└── README.md           # Instruções de uso e exemplos
```

---

## 3. Instalação

Requer **Python 3.10+**. Instale as dependências com:

```bash
pip install -r requirements.txt
```

---

## 4. Como Executar

### Executar a matriz experimental completa (3 modos × 3 perfis de carga)

Gera a tabela comparativa no terminal, exporta `results/metricas.csv` e cria os gráficos em `results/`:

```bash
python3 -m src.main
```

### Executar um cenário específico via CLI

```bash
python3 -m src.main --modo zram --carga alta --frames 64 --processos 8 --paginas 160 --acessos 1600
```

Principais opções da CLI:
- `--modo`: `hdd`, `nvme`, `zram` ou `todos` (padrão: `todos`)
- `--carga`: `alta`, `mista`, `baixa` ou `todas` (padrão: `todas`)
- `--frames`: quantidade de molduras físicas de RAM de 4 KB (padrão: `64`)
- `--processos`: número de processos concorrentes (padrão: `8`)
- `--paginas`: demanda total de páginas virtuais (padrão: `160`)
- `--acessos`: total de operações de memória simuladas (padrão: `1600`)
- `--quantum`: fatia de acessos por turno no Round-Robin (padrão: `10`)
- `--algoritmo`: `zlib` (padrão) ou `lz4` (se instalado)
- `--pool-kb`: limite do *pool* comprimido da ZRAM em KB (`0` = ilimitado; padrão: `256`)
- `--no-plots`: exporta apenas o CSV sem gerar imagens PNG

### Gerar gráficos separadamente a partir do CSV

```bash
python3 -m src.plots --csv results/metricas.csv --output-dir results
```

---

## 5. Exemplo de Entrada e Saída

**Entrada:**
```bash
python3 -m src.main
```

**Saída no terminal:**
```text
--------------------------------------------------------------------------------------------------
Carga    | Modo  | Resp. Média (ms) |  Vazão (ops/s) | Trocas I/O | Comp. Ratio | Tempo Total (ms)
--------------------------------------------------------------------------------------------------
alta     | HDD   |           3.4894 |          286.6 |        395 |      1.00:1 |         5583.036
alta     | NVME  |           0.0350 |        28574.3 |        395 |      1.00:1 |           55.994
alta     | ZRAM  |           0.0098 |       101688.6 |          0 |      3.70:1 |           15.734
mista    | HDD   |           3.6945 |          270.7 |        417 |      1.00:1 |         5911.200
mista    | NVME  |           0.0370 |        26992.7 |        417 |      1.00:1 |           59.275
mista    | ZRAM  |           0.0118 |        84599.9 |          0 |      1.59:1 |           18.913
baixa    | HDD   |           3.5345 |          282.9 |        400 |      1.00:1 |         5655.270
baixa    | NVME  |           0.0354 |        28211.0 |        400 |      1.00:1 |           56.716
baixa    | ZRAM  |           0.8271 |         1209.1 |        143 |      1.00:1 |         1323.294
--------------------------------------------------------------------------------------------------

Métricas exportadas para: results/metricas.csv
Gráfico gerado: results/01_tempo_resposta_medio.png
Gráfico gerado: results/02_vazao_throughput.png
Gráfico gerado: results/03_trocas_contexto_io.png
Gráfico gerado: results/04_anatomia_tempo_execucao.png
Gráfico gerado: results/05_taxa_compressao_zram.png
```

---

## 6. Testes Automatizados

Execute os testes unitários e de integração da Frente B com:

```bash
python3 -m unittest discover -s tests -v
```
