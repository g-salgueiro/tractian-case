# GTM Knowledge Base - Ingestion & Transformation Engine

**Relatório técnico, Case GTM Data Engineer (Tractian)**
Autor: Gabriel Salgueiro

---

## 1. Descrição da abordagem

### 1.1 O problema em uma frase

O time de GTM tem conversas com clientes espalhadas em três sistemas (Gong, HubSpot, Slack) e precisa de uma base unificada, indexada por vetores, que alimente um agente de Deal Intelligence sem alucinar.

### 1.2 A abordagem em três decisões centrais

**1. Um documento canônico por interação:** cada contato com o cliente (uma call, uma nota, uma thread de Slack) vira um JSON com schema fixo, independente da fonte. O campo `content_text` contém o conteúdo limpo em texto estilo Markdown (`[Ana Souza]: ...` por linha), pronto tanto para embedding quanto para leitura humana.

**2. Vinculação a conta por regras:** cada interação é ligada a um Account HubSpot por regras explícitas e auditáveis, nunca por inferência probabilística:

| Fonte | Mecanismo de vínculo |
|---|---|
| Gong | `company_id` / `deal_id` já presentes no payload da call |
| HubSpot notes | Associação note → deal (Associations API; no dump, `deal_id` resolvido) |
| Slack | Tabela `channel_id → Account` curada (`account_map.json`; em produção, tabela no banco mantida por RevOps) |

Edge case mapeado: caso exista um canal Slack fora do mapa, a interação sai com `account: null` e é listada em `unmapped`, com a razão. Um documento órfão é um sinal de curadoria pendente, e não um erro em si.

**3. Idempotência por construção:** o `interaction_id` é determinístico (`gong:gong_call_9001`, `slack:C0AB111:1783947600.000100`) e o `content_hash` é o `sha256` do `content_text`. A transformação não depende de LLM: re-rodar sobre o mesmo dump produz exatamente a mesma saída (o teste `test_idempotent_rerun` evidencia isso).

### 1.3 Escopo consciente

O case pede para "projetar e implementar parcialmente". O entregável é o script de transformação (dump bruto → JSON canônico), rodando local via CLI sobre dumps sintéticos realistas. 

O pipeline de ingestão existiria no mundo real com muita semelhança com o que foi feito. Por exemplo, o Slack exige duas chamadas por thread (`conversations.history` + `conversations.replies`) e o Gong separa nomes dos speakers num segundo endpoint, e nossos mocks reproduzem essas duas realidades. Mas como o case não pede essa camada, mantivemos o escopo no transformador e descrevemos aqui o design completo.

Os dumps de entrada são sintéticos, porém realistas: seguem o `GONG_CALL_SCHEMA` do enunciado com o `transcript_json` internamente no formato real da Gong API v2 (speakerId opaco + `sentences[]` em ms + `parties[]` para join, verificado na documentação/implementações atualizada), o formato real da HubSpot CRM API v3 (`properties.hs_note_body` com HTML) e o formato real do Slack `conversations.history`/`conversations.replies` (replies nunca vêm inline; a thread é a unidade natural).

### 1.4 Escolha de ferramenta para o script

Python 3.12 + **pydantic v2** (validação dos modelos canônicos) + **pytest**. Duas dependências, nenhum framework: o domínio do problema é transformação de dados, não infraestrutura.

---

## 2. Arquitetura do sistema

### 2.1 Flowchart

```mermaid
flowchart LR
    subgraph sources["Fontes (APIs)"]
        G["Gong API<br/>/v2/calls/transcript<br/>+ /v2/calls/extensive"]
        H["HubSpot API v3<br/>associations +<br/>objects batch/read"]
        S["Slack API<br/>conversations.history<br/>+ conversations.replies"]
    end

    subgraph ingestion["Ingestão (horária, por watermark)"]
        W["Sync incremental<br/>last_synced_at por fonte"]
        Q[("Fila (tabela Postgres)<br/>FOR UPDATE SKIP LOCKED<br/>retry + backoff → DLQ")]
    end

    subgraph transform["Transformação (este case, implementado)"]
        T["Normalizadores por fonte<br/>+ join de speakers<br/>+ limpeza HTML/mrkdwn"]
        M["Contextual Mapping<br/>account_map / payload / associations"]
        C["CanonicalRepresentation<br/>interaction_id determinístico<br/>+ content_hash"]
    end

    subgraph store["Armazenamento (Postgres)"]
        I[("interactions<br/>JSON canônico + metadados")]
        V[("interaction_chunks<br/>pgvector HNSW<br/>+ tsvector (híbrido)")]
    end

    subgraph agent["Deal Intelligence Agent"]
        R["Retrieval: filtro por metadados<br/>do Account → busca híbrida"]
        A["LLM (temp ≈ 0)<br/>resposta SÓ com citações<br/>[fonte: interaction_id]"]
        UI["Slack bot: Q&A sob demanda<br/>briefing pré-call proativo<br/>digest semanal p/ liderança"]
    end

    G --> W
    H --> W
    S --> W
    W -->|só o que mudou| Q
    Q --> T
    T --> M
    M --> C
    C -->|hash mudou? embedda| V
    C -->|sempre| I
    I --> R
    V --> R
    R --> A --> UI
```

### 2.2 Por que essas escolhas (e o que foi descartado)

#### a) Postgres + pgvector como vector store, e não um vector DB dedicado

Vetores ficam em `interaction_chunks` no Postgres com índice HNSW do pgvector, enquanto metadados e JSON canônico ficam em `interactions`, no mesmo banco.

Com 1.000 calls/dia ≈ 365k interações/ano, e ~10 chunks por interação, são ~4M vetores/ano — escala confortável para HNSW. Os dados de origem já estão num Postgres (o `GONG_CALL_SCHEMA` do enunciado), então a extensão entra na infraestrutura existente.

Comparação (latência / custo / acurácia):

| Critério | pgvector | Vector DB dedicado (Pinecone/Qdrant) | OpenSearch |
|---|---|---|---|
| Latência nessa escala | ms com HNSW (`ef_search` tunável) | equivalente, mesmo algoritmo | equivalente |
| Custo | extensão no banco que já existe | serviço/cluster novo | cluster próprio (alto) |
| Acurácia (recall) | HNSW é HNSW, não depende da marca | idem | idem |
| Filtro por metadados | **SQL puro** (`WHERE company_id=...`) + `hnsw.iterative_scan` (0.8.0) para filtros eficientes | suportado, mas menos natural que SQL | bom, mas operação pesada |
| Operação | Facilitada, porque quem opera Postgres já opera isso | mais uma peça de infra para monitorar | emprego integral |

Um vector DB dedicado ou OpenSearch compra performance antecipadamene, que só aparece em dezenas de milhões de vetores, volume que não existe no horizonte do case.

#### b) Busca híbrida desde o início: pgvector + tsvector

Todo retrieval combina busca semântica (pgvector) com busca por palavra-chave (`tsvector`/`plainto_tsquery` do próprio Postgres), fundidas por Reciprocal Rank Fusion, padrão documentado no README oficial do pgvector.

A busca híbrida desde já é muito justificável. Tomemos duas perguntas perfeitamente plausíveis do GTM, e note como ela vêm em duas espécias:
- *"Contrato R$ 50 mil"* é keyword pura, e a busca semântica pode diluir um valor exato. 
- *"Cliente insatisfeito com o onboarding"* é conceito, e a keyword não pega. 

Híbrido cobre os dois sem nenhuma infra adicional: as duas buscas saem do mesmo banco, na mesma query se desejado.

#### c) Embedding comercial barato, e não self-hosted

O modelo da OpenAi `text-embedding-3-small` (1.536 dims, $0.02/1M tokens, preço oficial verificado em jul/2026).

365k interações/ano × ~10k tokens ≈ 3,65B tokens ≈ **$73/ano**. O custo de embedding é desprezível, de forma que o custo real do sistema é a inferência do LLM do agente.

Uma alternativa seria ter self-hosted (um sentence-transformers etc.). Porém, isso economizaria centavos e adicionaria um serviço com GPU/CPU para operar, versionar e monitorar. Por praticidade, ele foi descartado.

#### d) Chunking na indexação, e não na transformação

A representação canônica é por interação. A fatia para embedding (ex.: ~500 tokens com overlap) acontece na hora de indexar, gravando em `interaction_chunks` com FK para `interactions`. Se a estratégia de chunking mudar amanhã (tamanho, overlap, por tópico do Gong), a camada de transformação não é tocada, porque a transformação é a fonte da verdade e a indexação é uma camada derivada.

#### e) Atualização incremental: watermark + content hash

O case afirma que os dados mudam de hora em hora. A cadência de sync é **1h**, com duas travas de custo:

1. Watermark por fonte (`last_synced_at`): o sync só puxa o que mudou desde a última execução, sem full refresh.
2. Content hash: antes de embeddar, compara-se o `sha256` do `content_text` com o gravado. Assim, se o timestamp mudou, mas conteúdo não, pula-se o embedding e, por consequencia, reduz-se muito o custo.

Deletes: o incremental não enxerga uma nota apagada na fonte, a solução é "soft-delete" (`deleted_at`) + reconciliação diária comparando IDs do banco com os da fonte.

#### f) Confiabilidade: fila no Postgres, retry, DLQ, idempotência


Para 1.000+ calls/dia com APIs que dão rate-limit (o Gong retorna `429` com `Retry-After`; limite de 3 req/s):

- Fila como tabela Postgres (`SELECT ... FOR UPDATE SKIP LOCKED`): o banco já existe, aguenta ordens de magnitude acima de 0,7 msg/min, e o ACID dá de graça a transação "processou + gravou". 
- Retry com backoff exponencial (1min, 2min, 4min...) até N tentativas. Esgotou, vai para DLQ com alerta.
- Watermark atômico: com `last_synced_at`, só avança depois do lote enfileirado com sucesso, permitindo retomada exatamente de onde parou.

Se um dia virar 100k calls/dia, pode-se migrar para um Kafka/streaming, porque a interface do worker não muda.

#### g) Anti-alucinação: arquitetura, não modelo maior

1. Grounding estrito com citação obrigatória: toda afirmação do agente inclui `[fonte: interaction_id]`, que vira link clicável para a call/nota/thread original. Assim, uma resposta sem fonte seria uma resposta quebrada por construção.
2. Filtro por metadados antes da busca: pergunta sobre a Metalúrgica AB → `WHERE company_id='hs_company_101'` antes da busca híbrida. Menos contexto errado no prompt = menos matéria-prima para alucinar.
3. Permissão para dizer "não há registro": o system prompt instrui o agente a declarar ausência de informação e sugerir onde registrá-la, em vez de completar com invenção. Essa autorização expressa é método consagrado para evitar alucinações.
4. Temperatura baixa (0-0.2) para tarefa factual.

Fine-tuning desatualiza a cada hora de dado novo, o que contradiz o ritmo do negócio. Um modelo maior só trata o sintoma: sem o contexto correto, qualquer modelo pode alucinar do mesmo jeito.

#### h) Interface do agente: Slack-first

O time de GTM já trabalha no Slack (ele é uma das fontes de dados). O bot opera em três modos:

1. Q&A sob demanda: pergunta livre, resposta em segundos com citações clicáveis.
2. Briefing pré-call proativo: o agente detecta a reunião no calendário e manda o resumo da conta antes da call. O agente vai até o vendedor, não espera ser consultado.
3. Digest semanal para a liderança: panorama por deal sem precisar perguntar.

Um web app custom seria mais uma ferramenta para o vendedor lembrar de abrir. Evolução futura: card no HubSpot na página do deal.

---

## 3. O script de transformação (entregável 3)

Código em `src/`, ~390 linhas, um normalizador por fonte + CLI:

| Arquivo | Responsabilidade |
|---|---|
| `src/models.py` | `CanonicalInteraction`, `Account`, `UnmappedInteraction`, `TransformResult` (pydantic v2) |
| `src/transform_gong.py` | Linha do `GONG_CALL_SCHEMA` → canônico; join `speakerId → parties`; tolera `transcript_json`/`spotlight_*` nulos |
| `src/transform_hubspot.py` | Nota API v3 → canônico; strip de HTML (`<p>`, `<li>`, `&mdash;`, `&nbsp;`); âncora em `hs_timestamp` |
| `src/transform_slack.py` | Thread (history+replies) → canônico; limpeza de mrkdwn (`<@U>` → `@Nome`, `<url\|label>` → `label (url)`); mapeamento canal → Account via `account_map.json`; não mapeado → `unmapped` |
| `src/main.py` | CLI: `python -m src.main` lê `sample_data/`, grava `output/canonical_interactions.json` |

Como rodar:

```bash
pip install -r requirements.txt
python -m src.main     # gera output/canonical_interactions.json
pytest                 # 6 testes, um por edge case
```

---

## 4. JSON limpo (entregável 4)

Output completo em `output/canonical_interactions.json`: 10 interações (4 calls Gong, 3 notas HubSpot, 3 threads Slack) + 1 unmapped. Exemplo de um documento canônico (call de discovery da Metalúrgica AB):

```json
{
  "interaction_id": "gong:gong_call_9001",
  "source": "gong",
  "type": "call",
  "account": {
    "company_id": "hs_company_101",
    "company_name": "Metalúrgica AB",
    "deal_id": "hs_deal_5001",
    "deal_name": "Metalúrgica AB - Sensores TRACTIAN"
  },
  "occurred_at": "2026-07-12T14:00:00Z",
  "title": "Discovery Call - Metalúrgica AB",
  "participants": ["ana.souza@tractian.com", "carlos.menezes@metalurgicaab.com.br"],
  "content_text": "[Ana Souza]: Oi Carlos, tudo bem? ...\n[Carlos Menezes]: ... eu preciso entender como isso conversa com o nosso SAP ...",
  "content_hash": "9d650abe388cc80a29e07f90520a0cf0995aea8bbfbb6a717cee0609ab9874bd",
  "metadata": {
    "spotlight_brief": "Discovery call com Carlos Menezes ...",
    "spotlight_next_steps": "Enviar documentação da integração SAP; Agendar call técnica com TI da Metalúrgica AB",
    "has_recording": true
  },
  "source_url": "https://app.gong.io/call?id=9001",
  "ingested_at": "2026-07-21T13:09:48Z"
}
```

---

## 5. Edge cases preparados

Cada edge case está no `sample_data/`, tem tratamento explícito no código e teste que prova o comportamento:

| Edge case | Onde está no sample_data | Tratamento | Teste |
|---|---|---|---|
| Call sem gravação (`transcript_json: null`) | `gong_calls.json` → `gong_call_9003` | Documento sai com `content_text: ""` e metadados; não quebra | `test_empty_transcript_call_does_not_break` |
| Spotlight AI não processado (`spotlight_*: null`) | `gong_calls.json` → `gong_call_9004` | `metadata` só com `has_recording`; campos nulos omitidos | coberto por `test_idempotent_rerun` (output estável) |
| HTML de editor rich-text na nota | `hubspot_notes.json` → `hs_note_301` (`<p>`, `<b>`, `&mdash;`, `&nbsp;`) e `hs_note_303` (`<ul><li>`, `<i>`) | Strip de tags preservando quebras de linha e listas (`- item`) | `test_hubspot_note_html_is_stripped` |
| Mrkdwn do Slack (`<@U>`, `<url\|label>`, entities) | `slack_history.json` / `slack_replies.json` → canal `C0AB111` | `<@U0456BETO>` → `@Beto Oliveira`; link → `label (url)`; `&gt;` decodificado | `test_slack_mrkdwn_is_cleaned` |
| Canal Slack sem mapeamento | canal `C0XX999` (ausente de `account_map.json`) | `account: null` + entrada em `unmapped` com razão; nunca inferido | `test_unmapped_channel_goes_to_unmapped` |
| Mesma empresa em 3 fontes | Metalúrgica AB: call `gong_call_9001` + thread `C0AB111` + notas `hs_note_301/303` | Mesmo `company_id` (`hs_company_101`) em todos | `test_same_account_across_sources` |
| Reprocessamento do mesmo dump | todo o `sample_data/` | `interaction_id` determinístico + `content_hash` → saída idêntica | `test_idempotent_rerun` |

---
