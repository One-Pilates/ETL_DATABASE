# Tabela `gold.estudos`

Uma linha por ensaio clínico concluído cuja intervenção testada é pilates, fisioterapia, mobilidade ou força. A tabela está no DuckDB `data/clinical_trials.duckdb`, schema `gold`. As contagens de cada carga saem no fim de `build_gold.py` e no notebook `notebooks/analise_gold.ipynb`.

## Quem entra

O estudo entra quando as três condições valem:

- `overall_status` é `COMPLETED`;
- alguma intervenção é do tipo `BEHAVIORAL`, `OTHER`, `PROCEDURE` ou `DEVICE`;
- o nome ou a descrição dessa intervenção contém um termo de pelo menos um grupo, sem o termo de exclusão do grupo.

Intervenções `DRUG`, `BIOLOGICAL`, `DIETARY_SUPPLEMENT`, `RADIATION` e outras não decidem a entrada. Título, resumo, MeSH e critérios de elegibilidade também não. A comparação é feita em minúsculas e sem acento dos dois lados. Um estudo pode cair em mais de um grupo.

| Grupo | O que a intervenção precisa mencionar | O que anula a menção |
|---|---|---|
| pilates | pilates | |
| fisioterapia | physiotherap, physical therapy, fisioterapia | |
| mobilidade | mobility, mobilidade, joint/spinal/soft tissue/early mobiliz(ation) e mobilis(ation), mobilização articular, mobilização precoce, range of motion, amplitude de movimento, stretching, alongamento, flexibility, flexibilidade, exercise therapy, therapeutic exercise, exercício terapêutico | stem cell |
| forca | strength, resistance training, weight training, weightlifting, fortalecimento, treino de força | dosage strength, low/half/full/double/extra strength |

`physiotherap` pega physiotherapy e physiotherapist. A lista está em `GROUPS` e `EXCLUDED` de [pipeline/build_gold.py](../pipeline/build_gold.py).

As colunas vêm de `silver.estudos`, exceto `randomizado`, `mesh_terms`, `grupos`, `qtd_artigos_pubmed`, `url` e `_gold_at`, que nascem na gold. Listas vazias ficam `[]`, não nulas.

## Colunas

| Coluna | Tipo | Significado |
|---|---|---|
| `nct_id` | VARCHAR | Identificador do ensaio no ClinicalTrials.gov, por exemplo `NCT00000399`. Chave da linha. |
| `brief_title` | VARCHAR | Título curto do registro. |
| `brief_summary` | VARCHAR | Resumo escrito por quem registrou o estudo. A IA só usa este texto quando o ensaio não tem artigo PubMed. |
| `study_type` | VARCHAR | `INTERVENTIONAL` ou `OBSERVATIONAL`. |
| `completion_date` | DATE | Conclusão do estudo. Desempata a ordem da busca, do mais recente para o mais antigo. |
| `enrollment` | BIGINT | Participantes. |
| `enrollment_type` | VARCHAR | `ACTUAL` quando `enrollment` é o número real de inscritos, `ESTIMATED` quando é o planejado. |
| `randomizado` | BOOLEAN | `true` quando a alocação do registro é `RANDOMIZED`. Nulo quando o registro não informa a alocação. |
| `minimum_age_years` | DOUBLE | Idade mínima de inclusão em anos. 6 meses vira `0,5`. |
| `maximum_age_years` | DOUBLE | Idade máxima em anos. Nulo é comum e quer dizer sem teto declarado. |
| `gender` | VARCHAR | `ALL`, `FEMALE` ou `MALE`. |
| `conditions` | lista de struct | `name` como registrado e `name_normalized` em minúsculas, sem ponto final e com espaços reduzidos. |
| `interventions` | lista de struct | `intervention_type`, `name` e `description`. Traz todos os braços do ensaio, inclusive fármaco quando um braço é exercício e outro é medicamento. |
| `mesh_terms` | VARCHAR[] | Termos MeSH da condição, sem repetição, por exemplo `['Back Pain', 'Neck Pain']`. |
| `grupos` | VARCHAR[] | Grupos que fizeram o estudo entrar: `mobilidade`, `forca`, `fisioterapia`, `pilates`, nessa ordem. Tem ao menos um. |
| `qtd_artigos_pubmed` | BIGINT | Quantos artigos com PMID o ensaio tem em `gold.referencias`. |
| `url` | VARCHAR | `https://clinicaltrials.gov/study/` seguido do `nct_id`. |
| `_gold_at` | TIMESTAMP WITH TIME ZONE | Hora em que esta versão da tabela foi gravada. |

## `gold.referencias`

Uma linha por artigo PubMed de um estudo de `gold.estudos`. A chave é (`nct_id`, `pmid`). Citações sem PMID, ou com PMID que não é número, ficam fora. Quando o registro cita o mesmo PMID mais de uma vez, fica o papel de maior prioridade.

| Coluna | Tipo | Significado |
|---|---|---|
| `nct_id` | VARCHAR | Estudo ao qual o artigo pertence. |
| `pmid` | VARCHAR | Identificador PubMed. Nunca nulo. |
| `reference_type` | VARCHAR | Papel no registro: `RESULT` (artigo de resultado do ensaio), `DERIVED` (outro artigo do mesmo ensaio) ou `BACKGROUND` (artigo de contexto citado pelo ensaio). |
| `prioridade` | INTEGER | 1 para `RESULT`, 2 para `DERIVED`, 3 para `BACKGROUND`, 4 para outro valor. A procedure escolhe o menor. |
| `titulo` | VARCHAR | Título do artigo na PubMed. |
| `periodico` | VARCHAR | Periódico. |
| `ano` | INTEGER | Ano de publicação. |
| `resumo` | VARCHAR | Abstract. Não inclui o texto completo. |
| `tipos_publicacao` | VARCHAR[] | Tipos da PubMed, por exemplo `['Journal Article', 'Randomized Controlled Trial']` ou `['Systematic Review']`. |
| `doi` | VARCHAR | DOI do artigo, quando a PubMed informa. |
| `link_pubmed` | VARCHAR | `https://pubmed.ncbi.nlm.nih.gov/{pmid}/`. |
| `busca_status` | VARCHAR | `pendente` (ainda não buscado), `ok` (com abstract), `sem_resumo` (achado sem abstract), `nao_encontrado` (a PubMed não devolveu o PMID) ou `erro` (a busca falhou e será tentada de novo). |
