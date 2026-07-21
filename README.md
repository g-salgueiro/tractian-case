# Tractian Case — GTM Knowledge Base

Transformação de dumps Gong/HubSpot/Slack em uma representação canônica para um vector store, alimentando um agente de Deal Intelligence.

> **Relatório técnico completo:** [`RELATORIO.md`](./RELATORIO.md) — design, decisões, edge cases mapeados e trade-offs. Renderizado automaticamente pelo GitHub ao clicar.

## Como rodar

```bash
python -m venv .venv && source .venv/bin/activate   # ou: uv venv
pip install -r requirements.txt

python -m src.main   # sample_data/ -> output/canonical_interactions.json
pytest               # 6 testes, um por edge case
```

## Layout

```
sample_data/    dumps sintéticos realistas (formatos verificados na doc oficial em 21/07/2026)
src/            models.py + transform_{gong,hubspot,slack}.py + main.py (CLI)
tests/          test_transform.py — um teste por edge case
output/         canonical_interactions.json (gerado, commitado)
```
