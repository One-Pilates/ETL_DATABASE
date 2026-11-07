# Da silver para a gold

`silver.estudos` guarda todos os ensaios do snapshot AACT (606.957 no snapshot de 15/10/2026), uma linha por `nct_id`, com 42 colunas já tipadas. `gold.estudos` fica com os ensaios concluídos de pilates, fisioterapia, mobilidade e força, com 18 colunas. O recorte está em [pipeline/build_gold.py](../pipeline/build_gold.py) e o significado de cada coluna da gold está em [gold_estudos.md](gold_estudos.md).

## Colunas da silver

A silver guarda só o que a gold usa e o que pode virar filtro útil ao professor. O restante do dump continua em `raw.estudos`, como veio do arquivo.

| Grupo | Colunas |
|---|---|
| Identificação e texto | `nct_id`, `brief_title`, `official_title`, `brief_summary`, `criteria` |
| Situação | `study_type`, `overall_status`, `last_known_status`, `status_efetivo`, `why_stopped`, `phase`, `phases` |
| Datas | `start_date`, `start_date_type`, `completion_date`, `completion_date_type`, `primary_completion_date`, `primary_completion_date_type`, `ano_conclusao_primaria` |
| Tamanho e desenho | `enrollment`, `enrollment_type`, `number_of_arms`, `allocation`, `intervention_model`, `primary_purpose`, `masking` |
| Público | `minimum_age_years`, `maximum_age_years`, `gender`, `healthy_volunteers`, `adult`, `child`, `older_adult` |
| Listas | `conditions`, `interventions`, `mesh_terms`, `lead_sponsors`, `countries_current` |
| Controle | `were_results_reported`, `nct_id_valido`, `_ingested_at`, `_silver_at` |

Os `*_date_type` ficam para as regras `data_actual_no_futuro`, `data_sem_tipo` e `tipo_sem_data` de `silver.qualidade`.

### O que saiu da silver

Estas colunas da raw não passam mais para a silver. Nenhuma ajudava a indicar estudo ao professor.

- Datas administrativas de submissão, QC, postagem, disposição, verificação e download da NLM, com seus `*_type` e `*_month_year`.
- Acesso expandido, marcadores FDA, compartilhamento de dados individuais (IPD) e biobanco.
- `baseline_population`, `baseline_type_units_analyzed`, `limitations_and_caveats`, `population`.
- Contagens de eventos adversos, de desfechos, de grupos e de centros, `actual_duration`, `months_to_report_results`, `registered_in_calendar_year`, `target_duration`.
- `has_us_facility`, `has_single_facility`, `has_dmc`, `patient_registry`, os campos `*_masked`, `gender_based`, `gender_description`.
- `observational_model`, `time_perspective`, `sampling_method`, `masking_description`, `intervention_model_description`.
- `acronym`, `source`, `source_class`, `created_at`, `updated_at`.
- Idade em texto e em número com unidade. Fica só a idade convertida em anos.
- Listas completas `sponsors` e `countries`. Ficam `lead_sponsors` e `countries_current`.
- Indicadores `tem_resumo`, `tem_condicao`, `tem_intervencao`, `tem_patrocinador_lead` e `ano_inicio`.

As regras de `silver.qualidade` que liam essas colunas saíram junto: acesso expandido, centros nos EUA, centro único, postagem de resultado, postagem antes da submissão, duração, mês e ano de início, mascaramento e número de grupos.

## Quem passa para a gold

- `overall_status` é `COMPLETED`.
- Alguma intervenção `BEHAVIORAL`, `OTHER`, `PROCEDURE` ou `DEVICE` menciona um termo de pilates, fisioterapia, mobilidade ou força, sem o termo de exclusão do grupo.

Até a versão 1.7 o filtro lia qualquer tipo de intervenção e aceitava "mobilization" sozinho. Entravam, por exemplo, mobilização de células-tronco com G-CSF e comprimidos de "low strength". O notebook compara as contagens do filtro antigo com as do atual e mostra uma amostra dos estudos que saíram.

## Colunas da gold

| Coluna da gold | Origem |
|---|---|
| `nct_id`, `brief_title`, `brief_summary`, `study_type`, `completion_date`, `enrollment`, `enrollment_type`, `minimum_age_years`, `maximum_age_years`, `gender`, `conditions`, `interventions` | Copiadas da silver sem conversão. |
| `randomizado` | `allocation = 'RANDOMIZED'`. |
| `mesh_terms` | Só o termo de `silver.estudos.mesh_terms`, sem repetição. |
| `grupos` | Grupos que bateram na intervenção. |
| `qtd_artigos_pubmed` | Artigos com PMID em `gold.referencias`. |
| `url` | `https://clinicaltrials.gov/study/` mais o `nct_id`. |
| `_gold_at` | Hora em que a gold foi gravada. |

### O que a silver tem e a gold não copia

| Coluna | Por que fica fora |
|---|---|
| `official_title` | Repete o título curto com mais jargão. |
| `phase`, `phases` | A maior parte dos ensaios de exercício é `NA`. |
| `overall_status` | Na gold é sempre `COMPLETED`. |
| `start_date`, `primary_completion_date` | A busca só usa a conclusão. |
| `countries_current`, `lead_sponsors` | Não mudam o planejamento da aula. |
| `were_results_reported` | Fala do resultado postado no registro e se confundia com a existência de artigo. A gold usa `qtd_artigos_pubmed`. |
| `criteria`, `allocation`, `intervention_model`, `primary_purpose`, `masking`, `healthy_volunteers`, `adult`, `child`, `older_adult`, `number_of_arms`, `why_stopped`, `last_known_status`, `status_efetivo` | Ficam na silver para filtros futuros. |

## Tabela nova

`gold.referencias` não existe na silver. Ela junta as citações de `study_references.txt` que têm PMID aos `nct_id` da gold, com uma linha por (`nct_id`, `pmid`), e recebe da PubMed título, periódico, ano, resumo, tipos de publicação e DOI.
