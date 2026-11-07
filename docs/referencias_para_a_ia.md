# Como a IA indica os estudos na aula

O professor escreve no prompt a enfermidade ou a particularidade da aula, por exemplo dor lombar ou equilíbrio do idoso. A IA não escreve SQL. O backend traduz o tema para termos clínicos em inglês, chama a procedure e devolve até cinco estudos, cada um com o artigo PubMed que o representa.

```sql
CALL buscar_estudos_para_aula('low back pain', NULL, NULL, NULL);
```

Os três `NULL` usam o padrão: pilates, fisioterapia, mobilidade e força, sem filtro de idade, cinco estudos. A procedure está em [sql/schema_mysql.sql](../sql/schema_mysql.sql).

## O que volta em cada estudo

| Campo | Conteúdo |
|---|---|
| `titulo_estudo` | Título curto do ensaio no ClinicalTrials.gov. |
| `titulo_artigo` | Título do artigo PubMed escolhido. Nulo quando o ensaio não tem artigo ou quando o artigo ainda não foi buscado. |
| `tipo_referencia` | `resultado do ensaio`, `artigo derivado do ensaio`, `artigo de contexto citado pelo ensaio` ou `registro do ensaio no ClinicalTrials.gov` quando não há artigo. |
| `ano` | Ano de publicação do artigo. |
| `resumo` | Até 800 caracteres. É o abstract do artigo escolhido. Sem abstract, é o resumo do próprio registro. |
| `link` | `https://pubmed.ncbi.nlm.nih.gov/{pmid}/` do artigo escolhido. Sem artigo, a página do ensaio no ClinicalTrials.gov. |

`titulo_artigo`, `ano`, `resumo` e `link` vêm do mesmo artigo. Quando o resumo vem do registro, `tipo_referencia` diz isso.

## Qual artigo representa o estudo

Entre os artigos do ensaio, exceto os que a PubMed não encontrou, a procedure escolhe nesta ordem:

1. Papel no registro: `RESULT` antes de `DERIVED`, e os dois antes de `BACKGROUND`.
2. Artigo com abstract antes de artigo sem abstract.
3. Artigo já confirmado na PubMed antes de artigo pendente.
4. Ano mais recente.

O link PubMed aparece mesmo quando o artigo não tem abstract. Um `BACKGROUND` só aparece quando o ensaio não tem artigo de resultado nem derivado, e chega marcado como artigo de contexto. Ele não descreve o resultado do ensaio.

## Ordem dos estudos

A ordem soma o quanto o tema aparece no título do ensaio, nas condições, no MeSH, no nome da intervenção e no título dos artigos PubMed. Depois vêm os estudos com artigo e, por fim, a data de conclusão, da mais recente para a mais antiga.

## O que o resumo faz na aula

O professor lê o título, o parágrafo e abre o link da fonte. Isso baliza o foco da aula. O resumo não prescreve o treino, não substitui a avaliação do aluno e não autoriza copiar o protocolo do estudo para a turma. A gold só tem ensaios concluídos de pilates, fisioterapia, mobilidade ou força registrados no ClinicalTrials.gov.
