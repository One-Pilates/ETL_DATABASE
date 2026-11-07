# OnePilates – Especificação de Base de Dados

**Grupo 8 - InfiniteLoop**  
**Versão 1.9 – 07/11/2026**

## Especificação de Base de Dados

**Projeto de Pesquisa e Inovação**

| Campo | Valor |
|---|---|
| **Grupo** | 8 - InfiniteLoop |
| **Integrantes** | Andrei Scafi de Vasconcelos, Guilherme Queiroz de Lima, Gustavo Castro Andrade, Harison Rios de Miranda, Isabella de Sousa Viana, Pedro da Costa Ferreira Gandin |
| **Projeto** | OnePilates |
| **Base especificada** | AACT / ClinicalTrials.gov, camada gold de pilates, fisioterapia, mobilidade e força, com artigos PubMed |
| **Versão do documento** | 1.9 |
| **Data** | 07/11/2026 |
| **Onde está gravada** | DuckDB `data/clinical_trials.duckdb` (schemas `raw`, `silver`, `gold`) e cópia MySQL no banco oficial `onepilates`, tabelas `etl_*` |

A versão 1.5 descrevia outro ouro: CSV `trials_pilates`, n = 652, promovido por `primary_outcomes`. Essa tabela não é a base atual. O dicionário vigente é `gold.estudos` e `gold.referencias`, detalhado também em [gold_estudos.md](gold_estudos.md) e [comparacao_silver_gold.md](comparacao_silver_gold.md).

---

## Seção 0 — Identificação e justificativa da base

### 0.1 Origem da base

| Item | Especificação |
|---|---|
| **Nome da base** | AACT Database (ClinicalTrials.gov) |
| **Origem** | Externa |
| **Sistema ou instituição de origem** | Clinical Trials Transformation Initiative (CTTI) / U.S. National Library of Medicine (NLM) |
| **Link** | https://aact.ctti-clinicaltrials.org/downloads e https://clinicaltrials.gov |
| **Formato recebido** | Arquivos texto delimitados por pipe em `base_dados/` |
| **Recorte da gold** | Ensaio com `overall_status = COMPLETED` cuja intervenção `BEHAVIORAL`, `OTHER`, `PROCEDURE` ou `DEVICE` menciona termo de pilates, fisioterapia, mobilidade ou força, sem o termo de exclusão do grupo. Título, resumo, MeSH e critérios de elegibilidade não decidem a entrada. |

Raw e silver têm todos os ensaios do dump: 606.957 no snapshot `20261015_export_ctgov.zip`. As contagens da gold saem no fim de `build_gold.py` e no notebook `notebooks/analise_gold.ipynb`. Na versão 1.7, o filtro antigo dava 12.405 estudos. O filtro atual descarta os falsos positivos de fármaco, biológico, mobilização de células-tronco e dosagem "strength", então a contagem é menor.

### 0.2 Por que esta base

A gold responde quais ensaios concluídos testaram pilates, fisioterapia, mobilidade ou força, e qual artigo PubMed representa esse ensaio. O professor descreve a condição da aula e a aplicação devolve até cinco estudos, cada um com o título do artigo, o tipo do artigo, o ano, um parágrafo e o link PubMed. O uso na aplicação está em [manual_ia_aplicacao.md](manual_ia_aplicacao.md) e [referencias_para_a_ia.md](referencias_para_a_ia.md).

O grão é o ensaio registrado, não o aluno e não a aula. A base não prescreve treino.

### 0.3 Limitações conhecidas

- Não traz o texto completo do artigo nem dados individuais de pacientes. O enriquecimento é o abstract, os tipos de publicação e o DOI obtidos pelo PMID.
- Só entram estudos registrados no ClinicalTrials.gov. PEDro, SciELO e LILACS sem NCT ficam de fora.
- Citações sem PMID não entram na gold. O ensaio continua, com o link do ClinicalTrials.gov.
- O índice de busca usado pela IA está em inglês (título, condição, MeSH, nome da intervenção e título do artigo). O prompt em português precisa ser reduzido a termos clínicos em inglês antes da procedure.
- Um artigo `BACKGROUND` é contexto citado pelo ensaio, não o resultado dele. A procedure só o escolhe quando não há `RESULT` nem `DERIVED`, e o marca como artigo de contexto.
- Não substitui revisão sistemática nem avaliação do aluno.

---

## Seção 1 — Contrato de Interface

| Item | Especificação | D / V |
|---|---|---|
| **Arquivos de origem** | `base_dados/*.txt`, um arquivo por tabela AACT | V |
| **Encoding** | UTF-8 | V |
| **Delimitador** | Pipe (`\|`) | V |
| **Qualificador de texto** | Aspas duplas | V |
| **Cabeçalho** | Primeira linha | V |
| **Datas na origem** | Texto; na silver e na gold, `DATE` quando o parse ISO funciona | V |
| **Decimal** | Ponto | V |
| **Volumetria** | Raw e silver: todos os ensaios do dump. Gold e MySQL: o recorte. Contagens impressas a cada carga | V |
| **Banco analítico** | DuckDB local | D |
| **Banco da aplicação** | MySQL 8, schema aplicado por `sql/schema_mysql.sql`, charset `utf8mb4`, collation `utf8mb4_unicode_ci` | D |
| **Atualização** | Carga cheia pelos scripts em `pipeline/`. O site AACT atualiza com mais frequência do que o snapshot local. | D |

### 1.1 Inconsistências encontradas no arquivo

- Datas de origem às vezes vêm como "Month Year". O que não vira `DATE` fica nulo na silver e gera alerta `conversao_invalida`.
- `phase = NA` é valor do registro (fase não se aplica), frequente em exercício. Não é o mesmo que `phase` nulo. A fase fica na silver.
- A AACT tem dezenas de tabelas. Esta carga usa studies e as tabelas 1:1 e 1:N ligadas por `nct_id` que alimentam `raw.estudos` (condições, intervenções, patrocinadores, países, MeSH, resumo, desenho e elegibilidade). `study_references.txt` entra só na gold.
- O mesmo PMID pode aparecer mais de uma vez no mesmo ensaio, com papéis diferentes. A gold fica com uma linha, a de maior prioridade.

---

## Seção 2 — Dicionário de Dados

### 2.0 Granularidade (grão)

Uma linha de `gold.estudos` é um ensaio (`nct_id`). Listas repetidas ficam na mesma linha. Uma linha de `gold.referencias` é um artigo PubMed desse ensaio.

| Tabela | Onde | Grão | Chave |
|---|---|---|---|
| `raw.estudos` | DuckDB | Um ensaio do dump, texto como veio | `nct_id` |
| `silver.estudos` | DuckDB | O mesmo ensaio, tipado. 42 colunas. Não descarta linha | `nct_id` |
| `silver.qualidade` | DuckDB | Um alerta de uma regra, um ensaio pode ter vários | `nct_id` + regra |
| `gold.estudos` | DuckDB | Um ensaio concluído dos quatro grupos. 18 colunas | `nct_id` |
| `gold.referencias` | DuckDB | Um artigo PubMed de um ensaio da gold | `nct_id` + `pmid` |
| `etl_estudo`, `etl_estudo_grupo` | MySQL | O mesmo grão da gold, grupos em tabela filha | `nct_id` |
| `etl_referencia` | MySQL | O mesmo artigo | `nct_id` + `pmid` |
| `etl_carga` | MySQL | Uma carga: snapshot, contagens, impressão digital da gold e duração | `id` |

No MySQL a lista `grupos` vira `etl_estudo_grupo`. Condições, MeSH, intervenções e título dos artigos viram o texto do índice `texto_busca`. País e patrocinador não vão para o MySQL.

### 2.1 Oito papéis da Aula 4 (âncora)

| Papel | Campo na gold | Tipo | Obrigatório | Regra | Exemplo |
|---|---|---|---|---|---|
| 1. Chave primária | `nct_id` | VARCHAR | Sim | Único. Formato `NCT` + 8 dígitos | NCT00000399 |
| 2. Data | `completion_date` | DATE | Não | Conclusão do ensaio | 2024-11-26 |
| 3. Categórico fechado | `enrollment_type` | VARCHAR | Não | `ACTUAL` ou `ESTIMATED` | ACTUAL |
| 4. Numérico | `enrollment` | BIGINT | Não | Participantes inscritos | 54 |
| 5. Texto a comparar | `conditions.name_normalized` | texto dentro da lista | Não | Minúsculas, sem ponto final, espaços repetidos reduzidos | parkinson disease |
| 6. Cruzamento | `nct_id` e `pmid` | VARCHAR | Sim nas duas tabelas | Liga o ensaio ao artigo PubMed | 33612123 |
| 7. Grupo do ensaio | `grupos` | VARCHAR[] | Sim | `pilates`, `fisioterapia`, `mobilidade`, `forca`. Pelo menos um | ['fisioterapia'] |
| 8. Papel do artigo | `gold.referencias.reference_type` | VARCHAR | Não | `RESULT`, `DERIVED` ou `BACKGROUND`, com `prioridade` 1, 2 e 3 | RESULT |

### 2.2 Decisão de discretização

`enrollment` permanece inteiro na gold. A faixa abaixo é regra de leitura, não coluna gravada.

| Faixa | Rótulo |
|---|---|
| 1–20 | Piloto / muito pequeno |
| 21–50 | Pequeno |
| 51–150 | Médio |
| 151–500 | Grande |
| > 500 | Muito grande |
| 0 ou nulo | Indeterminado |

### 2.3 Decisão de cruzamento

| Item | Especificação |
|---|---|
| **Base cruzada** | PubMed, pelo PMID que já vem em `study_references.txt` |
| **Tipo** | Exato: `nct_id` do ensaio com a citação, e `pmid` com o artigo |
| **O que é gravado** | `gold.referencias`: `pmid`, `reference_type`, `prioridade`, `titulo`, `periodico`, `ano`, `resumo`, `tipos_publicacao`, `doi`, `link_pubmed`, `busca_status` |
| **Status da busca** | `pendente`, `ok` (com abstract), `sem_resumo`, `nao_encontrado`, `erro` |
| **Cache** | `data/pubmed_cache.parquet`, por PMID, guardado antes de recriar a gold e devolvido depois |
| **Fora desta fase** | PEDro, fuzzy por título, texto completo do artigo |

### 2.4 Canonicalização

Feito na silver e copiado para a gold:

1. Texto vazio vira nulo. Os tokens `NA` e `NONE` não são apagados.
2. `conditions.name_normalized`: minúsculas, sem ponto final, espaços colapsados.
3. `mesh_terms`: na gold, só o termo, sem repetição.
4. Idade em anos (`minimum_age_years`, `maximum_age_years`) a partir do número e da unidade.
5. `grupos` marca o grupo pelo texto da intervenção, em minúsculas e sem acento dos dois lados da comparação.
6. `randomizado` é `allocation = 'RANDOMIZED'`.

Não há mapa DeCS gravado nesta carga. O nome original continua em `conditions.name`.

### 2.5 Dicionário — `gold.estudos`

As quantidades de nulos são recontadas a cada carga no notebook. A coluna "Aceita nulo" é a regra.

| Nome | Tipo | Regra | Aceita nulo |
|---|---|---|---|
| nct_id | VARCHAR | PK | Não |
| brief_title | VARCHAR | Título curto | Não |
| brief_summary | VARCHAR | Resumo do registro, reserva quando não há abstract | Sim |
| study_type | VARCHAR | INTERVENTIONAL ou OBSERVATIONAL | Sim |
| completion_date | DATE | Conclusão | Sim |
| enrollment | BIGINT | Participantes | Sim |
| enrollment_type | VARCHAR | ACTUAL ou ESTIMATED | Sim |
| randomizado | BOOLEAN | Alocação randomizada | Sim, quando a alocação não foi informada |
| minimum_age_years | DOUBLE | Idade mínima em anos | Sim |
| maximum_age_years | DOUBLE | Idade máxima em anos. Nulo costuma ser ausência de teto | Sim |
| gender | VARCHAR | ALL, FEMALE ou MALE | Sim |
| conditions | lista de struct | `name`, `name_normalized` | Lista pode ser vazia |
| interventions | lista de struct | `intervention_type`, `name`, `description` | Não é vazia |
| mesh_terms | VARCHAR[] | Termos MeSH sem repetição | Lista pode ser vazia |
| grupos | VARCHAR[] | Um ou mais dos quatro grupos | Não |
| qtd_artigos_pubmed | BIGINT | Artigos com PMID do ensaio | Não. Zero quando não há |
| url | VARCHAR | `https://clinicaltrials.gov/study/` + `nct_id` | Não |
| _gold_at | TIMESTAMP WITH TIME ZONE | Hora da gravação da gold | Não |

#### 2.5.1 `gold.referencias`

Um artigo por linha, chave (`nct_id`, `pmid`).

| Nome | Tipo | Regra |
|---|---|---|
| nct_id | VARCHAR | Ensaio que está em `gold.estudos` |
| pmid | VARCHAR | Só dígitos. Nunca nulo |
| reference_type | VARCHAR | RESULT, DERIVED ou BACKGROUND |
| prioridade | INTEGER | 1 RESULT, 2 DERIVED, 3 BACKGROUND, 4 outro |
| titulo | VARCHAR | Título do artigo, quando a busca PubMed deu certo |
| periodico | VARCHAR | Periódico |
| ano | INTEGER | Ano de publicação |
| resumo | VARCHAR | Abstract. Nulo com `busca_status = sem_resumo` |
| tipos_publicacao | VARCHAR[] | Tipos de publicação da PubMed |
| doi | VARCHAR | DOI, quando informado |
| link_pubmed | VARCHAR | `https://pubmed.ncbi.nlm.nih.gov/{pmid}/` |
| busca_status | VARCHAR | `pendente`, `ok`, `sem_resumo`, `nao_encontrado` ou `erro` |

#### 2.5.2 O que a silver tem e a gold não copia

`official_title`, `criteria`, situação (`last_known_status`, `status_efetivo`, `why_stopped`), fase, datas de início e de conclusão primária, desenho (`allocation`, `intervention_model`, `primary_purpose`, `masking`, `number_of_arms`), marcadores de público (`healthy_volunteers`, `adult`, `child`, `older_adult`), `lead_sponsors`, `countries_current` e `were_results_reported`. A lista e o motivo estão em [comparacao_silver_gold.md](comparacao_silver_gold.md).

### 2.6 Nulos disfarçados e sentinelas

| Valor | Campo | Tratamento nesta carga |
|---|---|---|
| texto vazio | campos de texto na silver | Vira nulo |
| `NA` e `NONE` como token | vários códigos | Permanecem. Não são apagados |
| `phase = NA` | `silver.estudos.phase` | Valor real: fase não se aplica. Não segue para a gold |
| `maximum_age_years` nulo | idade | Em geral o registro não declarou teto |
| `randomizado` nulo | desenho | O registro não informou a alocação. Não é o mesmo que `false` |
| `busca_status = sem_resumo` | artigo | Artigo existe na PubMed, sem abstract. O link continua válido |
| `busca_status = nao_encontrado` | artigo | PMID consultado e não retornado. A procedure não o escolhe |

### 2.7 Decisões de tratamento

| Tema | Decisão |
|---|---|
| Estudos que não são pilates, fisioterapia, mobilidade ou força | Ficam na silver. Não entram na gold |
| Termo só em intervenção de fármaco, biológico ou suplemento | Não conta para o grupo |
| "stem cell" em mobilidade e dosagem "strength" em força | Anulam a menção na intervenção |
| Status diferente de COMPLETED | Fica na silver. Não entra na gold |
| `enrollment` extremo | Mantido. A silver registra alerta; a gold não descarta a linha por isso |
| Citação sem PMID | Fora da gold |
| PMID repetido no mesmo ensaio | Uma linha, com o papel de maior prioridade |
| Artigo sem abstract | Mantido. A procedure ainda devolve o link PubMed, com o resumo do registro |
| PEDro e mapa DeCS | Fora desta carga |
| Busca da IA | Termos em inglês. O prompt em português é traduzido antes da procedure |

---

## Seção 3 — Especificação do Pipeline

| Item | Especificação |
|---|---|
| **Origem** | Arquivos em `base_dados/` extraídos do snapshot AACT |
| **Destino analítico** | `data/clinical_trials.duckdb` |
| **Destino da aplicação** | MySQL `onepilates` (VPS Hostinger), tabelas `etl_*` e procedure `buscar_estudos_para_aula` |
| **Tipo de carga** | Cheia, por script local |
| **Idempotência** | `build_gold.py` recria `gold.estudos` e `gold.referencias` e devolve os artigos PubMed do cache. `load_mysql.py` grava tabelas `etl_*_novo`, cria os índices, confere e troca com `RENAME TABLE`. Pula a carga quando a impressão digital da gold é a mesma da última linha de `etl_carga` |
| **Orquestrador** | `py pipeline/run.py` baixa o snapshot mais recente, refaz raw, silver e gold quando ele muda e carrega o MySQL com as credenciais do `.env`, direto ou por túnel SSH. Testa conexão e permissões antes do download. `--rebuild` refaz silver e gold sem novo download, `--sem-banco` só monta a gold e `--forcar-carga` recarrega mesmo sem mudança |
| **Rejeição** | A silver não descarta ensaio. O alerta vai para `silver.qualidade`. A gold exclui pelo filtro de status, tipo de intervenção e grupo, sem tabela de rejeição |

### 3.1 Regras de validação

| Camada | Regra | Severidade |
|---|---|---|
| Estrutural | `build_gold.py` exige o DuckDB e `base_dados/study_references.txt` | Bloqueante |
| Domínio | Toda linha da gold está `COMPLETED` na silver | Bloqueante |
| Integridade | Todo `nct_id` da gold existe na silver. `grupos` tem ao menos um dos quatro grupos. Todo artigo pertence a um estudo da gold. Não há (`nct_id`, `pmid`) repetido | Bloqueante |
| Negócio | O grupo sai do nome ou da descrição de intervenção não farmacológica, não do título nem do MeSH | Filtro da gold |
| Carga MySQL | `load_mysql.py` confere nas tabelas `_novo` as contagens, os grupos e a ligação por `nct_id`. Se divergir, as tabelas em uso ficam intactas | Bloqueante |
| Aplicação | A IA só lê o retorno da procedure. Não escreve SQL. A conta da aplicação só tem `EXECUTE` | Guardrail da aplicação |

---

## Seção 4 — Pendências e riscos

| Pendência ou risco | Impacto | Como tratar |
|---|---|---|
| Índice de busca em inglês | Prompt em português não acha "pescoço" nem "idosa" | Traduzir o tema para poucos termos clínicos em inglês antes da procedure. Manual em [manual_ia_aplicacao.md](manual_ia_aplicacao.md) |
| Artigo `BACKGROUND` não descreve o ensaio | O professor pode ler contexto como resultado | A procedure marca `tipo_referencia` como artigo de contexto, e a resposta mostra esse tipo |
| Termos do filtro ainda pegam texto genérico | "mobility" ou "strength" podem aparecer em intervenção que não é exercício | Conferir a amostra de removidos e incluídos no notebook a cada mudança de termo |
| GRANT da procedure | O MySQL apaga o `EXECUTE` quando a procedure é recriada | `MYSQL_APP_USER` faz a carga conceder de novo, se a conta de carga tiver `GRANT OPTION`. Ou `GRANT EXECUTE ON onepilates.*` uma vez |
| Sem DeCS e sem PEDro | Condição em português e escore metodológico não estão na gold | Fora desta versão |
| Snapshot AACT envelhece | Ensaios novos não aparecem até uma carga cheia | `py pipeline/run.py` baixa o zip mais recente e refaz a carga |
| Mudança de schema AACT | Quebra a ingestão | Conferir o cabeçalho dos `.txt` antes de rerodar `ingest_raw.py` |

---

## Controle de versões

| Versão | Data | Autor | O que mudou |
|---|---|---|---|
| 1.9 | 07/11/2026 | Grupo 8 – InfiniteLoop | Carga pelo `.env` no banco oficial `onepilates`, direta ou por túnel SSH. Tabelas com prefixo `etl_` e controle em `etl_carga`. Teste de acesso antes do download, índices criados depois dos dados, carga pulada quando a gold não muda. Sem a função `sem_acento`, a conta de carga não precisa de SUPER |
| 1.8 | 07/11/2026 | Grupo 8 – InfiniteLoop | Silver enxuta (42 colunas) e gold enxuta (18 colunas, com `randomizado`, `enrollment_type`, `qtd_artigos_pubmed`). Filtro só em intervenções não farmacológicas, com exclusões. `gold.referencias` só com PMID, sem repetição, com prioridade, tipos de publicação, DOI e link. Procedure devolve título e link do mesmo artigo. Carga MySQL com troca de tabelas e GRANT da conta da aplicação. `run.py --rebuild` |
| 1.7 | 15/10/2026 | Grupo 8 – InfiniteLoop | Contagens do snapshot `20261015`: 606.957 ensaios na raw e na silver, 12.405 na gold, 34.257 referências. A carga MySQL confere a gold desta execução |
| 1.6 | 15/10/2026 | Grupo 8 – InfiniteLoop | Especificação alinhada à gold implementada: 12.158 estudos concluídos de pilates, fisioterapia, mobilidade e força; `gold.referencias` com resumo PubMed; cópia MySQL e procedure da IA. Substitui o ouro `trials_pilates` n = 652 |
| 1.5 | 06/10/2026 | Grupo 8 – InfiniteLoop | Dicionário finalizado: nulos com qtd/%, fórmulas dos derivados, nulos disfarçados (`NA_EXTRA`) e decisões de tratamento da EDA |
| 1.4 | 06/10/2026 | Grupo 8 – InfiniteLoop | Nulos e notas da EDA no ouro n=652; cinco dimensões por campo |
| 1.3 | 21/09/2026 | Grupo 8 – InfiniteLoop | Cruzamento exato PubMed/PEDro no ouro (`pubmed_id`, `pedro_id`, `pedro_score`, `status_cruzamento`) |
| 1.2 | 21/09/2026 | Grupo 8 – InfiniteLoop | Ouro exige `primary_outcomes`; `secondary_outcomes` pode ser nulo ou vazio |
| 1.1 | 15/09/2026 | Grupo 8 – InfiniteLoop | Dicionário da Aula 5: grão, oito papéis âncora e colunas completas do ouro |
| 1.0 | 25/08/2026 | Grupo 8 – InfiniteLoop | Versão inicial – especificação da base AACT com recorte Pilates para o OnePilates |
