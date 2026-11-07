# OnePilates — base de ensaios clínicos

Pipeline medalhão da base AACT/ClinicalTrials.gov para o projeto OnePilates (Grupo 8 — InfiniteLoop). A gold reúne ensaios concluídos de pilates, fisioterapia, mobilidade e força e os artigos PubMed ligados a eles. Uma cópia MySQL serve a IA que indica artigos ao professor na hora de montar a aula.

O grão é o ensaio (`nct_id`), não o aluno e não a prescrição da aula.

## Camadas

| Camada | Onde | O que guarda |
|---|---|---|
| Raw | `raw.estudos` | Todos os ensaios do dump (606.957 no snapshot de 15/10/2026), texto como veio |
| Silver | `silver.estudos` | Os mesmos ensaios, tipados, com as 42 colunas úteis. Alertas em `silver.qualidade` |
| Gold | `gold.estudos` | Ensaios concluídos dos quatro grupos, 18 colunas |
| Gold | `gold.referencias` | Artigos PubMed desses ensaios, um por (`nct_id`, `pmid`), com título, resumo, tipos de publicação e DOI |
| Aplicação | MySQL `estudos_aula` | Cópia consultável e a procedure `buscar_estudos_para_aula` |

O DuckDB fica em `data/clinical_trials.duckdb` e os txt de origem em `base_dados/`. Essas pastas não vêm no clone: o comando abaixo baixa o snapshot e gera a gold de novo. As contagens de cada carga saem no fim de `build_gold.py` e no notebook.

Um estudo entra na gold quando está `COMPLETED` e uma intervenção `BEHAVIORAL`, `OTHER`, `PROCEDURE` ou `DEVICE` menciona termo de pilates, fisioterapia, mobilidade ou força. Intervenção de fármaco ou biológico não conta, e termos como "stem cell mobilization" e "low strength" são descartados. Um ensaio pode cair em mais de um grupo.

## Como rodar

```bash
py -m pip install -r requirements.txt
py pipeline/run.py
```

O primeiro download do zip flat file da AACT tem cerca de 2,35 GB. A pipeline extrai só os 11 txt que usa. Se `data/snapshot.txt` já aponta para o zip mais recente e esses txt existem, o download não se repete. Se a rede falhar e os txt locais existirem, a carga segue com o que já está na máquina.

Quando o snapshot muda, ou o DuckDB ainda não existe, `run.py` guarda os artigos PubMed já buscados em `data/pubmed_cache.parquet`, recria raw, silver e gold, e devolve esses artigos pelo PMID. Se o snapshot não mudou, raw, silver e gold ficam como estão e só a PubMed do que faltou é tentada.

Depois de mudar o código da silver ou da gold, rode:

```bash
py pipeline/run.py --rebuild
```

Isso refaz silver e gold com o snapshot atual, sem baixar nem recarregar a raw. Um cache gravado antes da versão com tipos de publicação e DOI é ignorado, e os PMIDs são buscados de novo.

A cópia para o MySQL roda no mesmo comando quando `MYSQL_HOST`, `MYSQL_PORT`, `MYSQL_USER`, `MYSQL_PASSWORD` e `MYSQL_DATABASE` estão definidas. O banco `estudos_aula` precisa existir antes. A carga troca as tabelas de uma vez, sem deixar a aplicação sem dados. Defina `MYSQL_APP_USER` (e `MYSQL_APP_HOST`, padrão `%`) para a carga devolver o `EXECUTE` da procedure à conta da aplicação. Sem as variáveis `MYSQL_*`, a gold no DuckDB fica pronta e o MySQL é pulado.

O notebook `notebooks/analise_gold.ipynb` lê a gold, mostra cortes, compara o filtro atual com o antigo e mostra uma prévia das tabelas.

## O que a IA chama

O professor escreve a condição em português. A aplicação traduz para poucos termos clínicos em inglês e chama:

```sql
CALL buscar_estudos_para_aula('neck pain', NULL, NULL, NULL);
```

A procedure devolve até cinco linhas com `titulo_estudo`, `titulo_artigo`, `tipo_referencia`, `ano`, `resumo` (até 800 caracteres) e `link`. O link é a página PubMed do artigo escolhido: o de resultado do ensaio, depois o derivado e, por último, o de contexto. Sem artigo, é a página do ensaio no ClinicalTrials.gov. A IA não escreve SQL e não prescreve a aula.

## Documentação

- [Especificação da base](docs/Especificacao_Base_Dados.md)
- [Colunas de `gold.estudos` e `gold.referencias`](docs/gold_estudos.md)
- [O que mudou da silver para a gold](docs/comparacao_silver_gold.md)
- [Como a IA usa as referências](docs/referencias_para_a_ia.md)
- [Manual da IA na aplicação](docs/manual_ia_aplicacao.md)
