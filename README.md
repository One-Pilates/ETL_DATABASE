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
| Aplicação | MySQL `onepilates` | Tabelas `etl_estudo`, `etl_estudo_grupo`, `etl_referencia` e `etl_carga`, e a procedure `buscar_estudos_para_aula` |

O DuckDB fica em `data/clinical_trials.duckdb` e os txt de origem em `base_dados/`. Essas pastas não vêm no clone: o comando abaixo baixa o snapshot e gera a gold de novo. As contagens de cada carga saem no fim de `build_gold.py` e no notebook.

Um estudo entra na gold quando está `COMPLETED` e uma intervenção `BEHAVIORAL`, `OTHER`, `PROCEDURE` ou `DEVICE` menciona termo de pilates, fisioterapia, mobilidade ou força. Intervenção de fármaco ou biológico não conta, e termos como "stem cell mobilization" e "low strength" são descartados. Um ensaio pode cair em mais de um grupo.

## Como executar a pipeline

Só a gold vai para o servidor. Raw e silver ficam no DuckDB da sua máquina.

### 1. Pré-requisitos

- Python 3.11 ou mais novo (no Windows, o comando `py`).
- Cerca de 10 GB livres em disco para o zip da AACT, os txt e o DuckDB.
- As credenciais da conta de carga no MySQL do banco `onepilates`. Se o MySQL da VPS não aceita conexão de fora, também o usuário e a senha (ou a chave) do SSH da VPS. A seção [Preparar a VPS Hostinger](#preparar-a-vps-hostinger) mostra como criar a conta.

### 2. Clonar e instalar

```bash
git clone https://github.com/One-Pilates/ETL_DATABASE.git
cd ETL_DATABASE
py -m pip install -r requirements.txt
```

### 3. Criar o `.env`

```bash
cp .env.example .env
```

No Windows sem Git Bash, use `copy .env.example .env`. Abra o `.env` e preencha. O `.env` não vai para o git.

| Variável | O que pôr |
|---|---|
| `MYSQL_HOST`, `MYSQL_PORT` | Com túnel SSH, como a VPS enxerga o MySQL: em geral `127.0.0.1` e `3306`. Sem túnel, o IP da VPS e a porta liberada |
| `MYSQL_USER`, `MYSQL_PASSWORD` | A conta de carga |
| `MYSQL_DATABASE` | `onepilates` |
| `MYSQL_SSL_MODE` | `PREFERRED` usa TLS quando o servidor oferece. `REQUIRED` exige. `VERIFY_CA` e `VERIFY_IDENTITY` conferem o certificado em `MYSQL_SSL_CA` |
| `SSH_HOST`, `SSH_PORT`, `SSH_USER` | IP da VPS, porta do SSH e usuário. Deixe `SSH_HOST` vazio para conexão direta |
| `SSH_PASSWORD` ou `SSH_KEY_PATH` | Senha do SSH ou caminho da chave privada |
| `MYSQL_APP_USER`, `MYSQL_APP_HOST` | Opcional. Conta da aplicação que recebe `EXECUTE` na procedure depois de cada carga |
| `NCBI_EMAIL`, `NCBI_API_KEY` | Opcional. Com a chave da NCBI, a busca na PubMed fica cerca de três vezes mais rápida |
| `AACT_API_KEY` | Chave da API de snapshots da AACT, criada em Settings no site da AACT. Com ela, a pipeline baixa o flat file mais recente sozinha. Sem ela, baixe o zip à mão (veja o passo 5) |

Um exemplo com túnel SSH:

```dotenv
MYSQL_HOST=127.0.0.1
MYSQL_PORT=3306
MYSQL_USER=etl_carga
MYSQL_PASSWORD=senha-da-conta-de-carga
MYSQL_DATABASE=onepilates
MYSQL_SSL_MODE=PREFERRED
SSH_HOST=203.0.113.10
SSH_PORT=22
SSH_USER=root
SSH_KEY_PATH=C:/Users/voce/.ssh/id_ed25519
```

Uma variável definida no terminal vale mais que a do `.env`.

### 4. Testar o acesso

```bash
py pipeline/load_mysql.py --testar
```

O teste conecta, cria, indexa, renomeia e apaga uma tabela `etl_teste` e cria e apaga uma procedure de teste. Se algo falhar, a mensagem diz a causa: túnel SSH recusado, usuário ou senha, conta sem permissão para o host de origem, porta fechada no firewall ou permissão faltando. `run.py` faz o mesmo teste antes do download, mas rodar à parte evita esperar.

### 5. Rodar

> **Download da AACT:** desde outubro de 2026, o link público do snapshot responde `410 Gone`. Com `AACT_API_KEY` no `.env`, a pipeline usa a API de snapshots da AACT. Sem a chave, entre em https://aact.ctti-clinicaltrials.org, baixe o flat file mais recente (`AAAAMMDD_export_ctgov.zip`) e salve em `data/downloads/`. A pipeline usa o zip mais recente dessa pasta quando não consegue baixar.

```bash
py pipeline/run.py
```

Nessa ordem, o comando:

1. testa o acesso ao banco e para se faltar algo no `.env`;
2. baixa o snapshot mais recente da AACT (cerca de 2,35 GB na primeira vez) e extrai os 11 txt usados;
3. monta raw, silver e gold no DuckDB `data/clinical_trials.duckdb`;
4. busca na PubMed os artigos que ainda faltam;
5. carrega a gold no `onepilates`, recria a procedure `buscar_estudos_para_aula` e chama a procedure com um exemplo.

A primeira execução leva cerca de uma hora, a maior parte no download e na PubMed. A carga no MySQL leva poucos segundos.

A carga cria `etl_estudo_novo`, `etl_estudo_grupo_novo` e `etl_referencia_novo`, cria os índices depois dos dados, confere contagens e ligações e só então troca com as tabelas em uso. Se a conferência falhar, as tabelas em uso ficam como estavam. A carga só cria, troca e apaga tabelas com prefixo `etl_`, então as tabelas do agendamento no mesmo banco não são tocadas. Cada carga fica registrada em `etl_carga`.

### Opções

| Comando | Quando usar |
|---|---|
| `py pipeline/run.py` | Execução normal. Se o snapshot e a gold não mudaram, nada é baixado e a carga é pulada |
| `py pipeline/run.py --rebuild` | Depois de mudar o código da silver ou da gold. Refaz as duas sem baixar o snapshot |
| `py pipeline/run.py --forcar-carga` | Recarrega o MySQL mesmo com a gold igual à da última carga |
| `py pipeline/run.py --sem-banco` | Só monta a gold no DuckDB, sem `.env` e sem MySQL |
| `py pipeline/load_mysql.py` | Só a carga, com a gold que já está no DuckDB |

O download não se repete quando `data/snapshot.txt` já aponta para o zip mais recente e os txt existem. Se a rede falhar e os txt locais existirem, a pipeline segue com o que já está na máquina. Quando o snapshot muda, `run.py` guarda os artigos PubMed já buscados em `data/pubmed_cache.parquet` e os devolve pelo PMID depois de refazer a gold.

### Preparar a VPS Hostinger

Uma vez, como administrador do MySQL na VPS, crie a conta de carga com permissão só no `onepilates`:

```sql
CREATE USER 'etl_carga'@'127.0.0.1' IDENTIFIED BY 'troque-esta-senha';
GRANT CREATE, DROP, ALTER, INDEX, INSERT, SELECT, CREATE ROUTINE, ALTER ROUTINE
    ON onepilates.* TO 'etl_carga'@'127.0.0.1';
```

O host da conta depende de como a carga chega ao MySQL:

- **Túnel SSH (recomendado):** o MySQL continua ouvindo só em `127.0.0.1` e a porta 3306 fica fechada para a internet. A conexão chega como `127.0.0.1` ou `localhost`. Se o MySQL roda em Docker na VPS, ela chega pelo IP da rede do Docker, como `172.17.0.1`; use `'etl_carga'@'172.%'`. A mensagem de erro da carga mostra o host que o MySQL viu.
- **Conexão direta:** crie a conta com o IP público de quem roda a carga, ajuste `bind-address` no `mysqld.cnf` e libere a porta 3306 no firewall do painel da Hostinger só para esse IP.

A procedure roda com as permissões de quem a criou, então a conta da aplicação só precisa de `EXECUTE`. Recriar a procedure apaga um `GRANT EXECUTE ON PROCEDURE`. Há duas saídas:

- dar `EXECUTE` no banco, que não se perde: `GRANT EXECUTE ON onepilates.* TO 'app'@'%';`
- ou dar `GRANT OPTION` à conta de carga (`GRANT ... WITH GRANT OPTION`) e preencher `MYSQL_APP_USER` no `.env`. Sem `GRANT OPTION`, a carga avisa e mostra o comando.

Se a conta da aplicação já tem permissão no banco inteiro, nada disso é preciso. Não apague a conta de carga depois: a procedure depende dela.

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
