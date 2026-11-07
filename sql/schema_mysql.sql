-- Base consultada pela IA do professor.
-- CALL buscar_estudos_para_aula('low back pain', NULL, NULL, NULL)
-- O padrão usa pilates, fisioterapia, mobilidade e forca, sem filtro de idade, com 5 estudos.
-- Cada linha devolve o título do ensaio, o título do artigo PubMed, o tipo do artigo,
-- o ano, um resumo de até 800 caracteres e o link.
--
-- load_mysql.py cria cada tabela abaixo com o sufixo _novo, carrega, confere e troca
-- com RENAME TABLE. Por isso as tabelas não têm FOREIGN KEY: a carga confere a ligação
-- por nct_id antes da troca.

DROP TABLE IF EXISTS estudo_condicao;
DROP TABLE IF EXISTS estudo_intervencao;
DROP TABLE IF EXISTS estudo_mesh;

CREATE TABLE IF NOT EXISTS estudo (
    nct_id VARCHAR(20) NOT NULL,
    brief_title TEXT,
    brief_summary MEDIUMTEXT,
    study_type VARCHAR(64),
    completion_date DATE,
    enrollment BIGINT,
    enrollment_type VARCHAR(32),
    randomizado TINYINT(1),
    minimum_age_years DECIMAL(8, 2),
    maximum_age_years DECIMAL(8, 2),
    gender VARCHAR(32),
    qtd_artigos_pubmed INT NOT NULL DEFAULT 0,
    url VARCHAR(255),
    texto_busca MEDIUMTEXT,
    gold_at DATETIME,
    PRIMARY KEY (nct_id),
    FULLTEXT KEY ft_estudo_texto (texto_busca)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS estudo_grupo (
    nct_id VARCHAR(20) NOT NULL,
    grupo VARCHAR(32) NOT NULL,
    PRIMARY KEY (nct_id, grupo),
    KEY idx_estudo_grupo_grupo (grupo)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS referencia (
    nct_id VARCHAR(20) NOT NULL,
    pmid VARCHAR(16) NOT NULL,
    reference_type VARCHAR(32),
    prioridade TINYINT NOT NULL,
    titulo TEXT,
    periodico VARCHAR(512),
    ano INT,
    resumo MEDIUMTEXT,
    tipos_publicacao VARCHAR(1024),
    doi VARCHAR(255),
    link_pubmed VARCHAR(64) NOT NULL,
    busca_status VARCHAR(16) NOT NULL,
    PRIMARY KEY (nct_id, pmid),
    KEY idx_referencia_escolha (nct_id, prioridade, busca_status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

DROP PROCEDURE IF EXISTS buscar_estudos_para_aula;
DROP FUNCTION IF EXISTS sem_acento;

DELIMITER $$

CREATE FUNCTION sem_acento(p_texto VARCHAR(200))
RETURNS VARCHAR(200)
NO SQL
DETERMINISTIC
BEGIN
    DECLARE v VARCHAR(200);
    SET v = LOWER(IFNULL(p_texto, ''));
    SET v = REPLACE(v, 'á', 'a');
    SET v = REPLACE(v, 'à', 'a');
    SET v = REPLACE(v, 'â', 'a');
    SET v = REPLACE(v, 'ã', 'a');
    SET v = REPLACE(v, 'ä', 'a');
    SET v = REPLACE(v, 'é', 'e');
    SET v = REPLACE(v, 'è', 'e');
    SET v = REPLACE(v, 'ê', 'e');
    SET v = REPLACE(v, 'ë', 'e');
    SET v = REPLACE(v, 'í', 'i');
    SET v = REPLACE(v, 'ì', 'i');
    SET v = REPLACE(v, 'î', 'i');
    SET v = REPLACE(v, 'ï', 'i');
    SET v = REPLACE(v, 'ó', 'o');
    SET v = REPLACE(v, 'ò', 'o');
    SET v = REPLACE(v, 'ô', 'o');
    SET v = REPLACE(v, 'õ', 'o');
    SET v = REPLACE(v, 'ö', 'o');
    SET v = REPLACE(v, 'ú', 'u');
    SET v = REPLACE(v, 'ù', 'u');
    SET v = REPLACE(v, 'û', 'u');
    SET v = REPLACE(v, 'ü', 'u');
    SET v = REPLACE(v, 'ç', 'c');
    SET v = REPLACE(v, 'ñ', 'n');
    RETURN TRIM(v);
END$$

CREATE PROCEDURE buscar_estudos_para_aula(
    IN p_tema VARCHAR(200),
    IN p_grupos VARCHAR(200),
    IN p_idade INT,
    IN p_limite INT
)
READS SQL DATA
BEGIN
    DECLARE v_tema VARCHAR(200) CHARSET utf8mb4 COLLATE utf8mb4_unicode_ci;
    DECLARE v_grupos VARCHAR(200) CHARSET utf8mb4 COLLATE utf8mb4_unicode_ci DEFAULT '';
    DECLARE v_rest VARCHAR(220) CHARSET utf8mb4 COLLATE utf8mb4_unicode_ci;
    DECLARE v_token VARCHAR(32) CHARSET utf8mb4 COLLATE utf8mb4_unicode_ci;
    DECLARE v_limite INT;
    DECLARE v_guard INT DEFAULT 0;

    SET v_tema = TRIM(sem_acento(p_tema));
    IF v_tema = '' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Tema obrigatório';
    END IF;

    SET v_rest = CONCAT(
        REPLACE(
            sem_acento(IFNULL(NULLIF(TRIM(p_grupos), ''), 'pilates,fisioterapia,mobilidade,forca')),
            ' ',
            ''
        ),
        ','
    );
    WHILE CHAR_LENGTH(v_rest) > 0 AND v_guard < 20 DO
        SET v_token = SUBSTRING_INDEX(v_rest, ',', 1);
        SET v_rest = SUBSTRING(v_rest, CHAR_LENGTH(v_token) + 2);
        IF v_token IN ('pilates', 'fisioterapia', 'mobilidade', 'forca')
           AND FIND_IN_SET(v_token, v_grupos) = 0 THEN
            SET v_grupos = IF(v_grupos = '', v_token, CONCAT(v_grupos, ',', v_token));
        END IF;
        SET v_guard = v_guard + 1;
    END WHILE;
    IF v_grupos = '' THEN
        SET v_grupos = 'pilates,fisioterapia,mobilidade,forca';
    END IF;

    SET v_limite = IFNULL(p_limite, 5);
    IF v_limite < 1 THEN
        SET v_limite = 5;
    END IF;
    IF v_limite > 10 THEN
        SET v_limite = 10;
    END IF;

    SELECT
        e.brief_title AS titulo_estudo,
        ref.titulo AS titulo_artigo,
        CASE
            WHEN ref.pmid IS NULL THEN 'registro do ensaio no ClinicalTrials.gov'
            WHEN ref.reference_type = 'RESULT' THEN 'resultado do ensaio'
            WHEN ref.reference_type = 'DERIVED' THEN 'artigo derivado do ensaio'
            WHEN ref.reference_type = 'BACKGROUND' THEN 'artigo de contexto citado pelo ensaio'
            ELSE 'artigo citado pelo ensaio'
        END AS tipo_referencia,
        ref.ano,
        CASE
            WHEN COALESCE(ref.resumo, e.brief_summary) IS NULL THEN NULL
            WHEN CHAR_LENGTH(COALESCE(ref.resumo, e.brief_summary)) <= 800
                THEN COALESCE(ref.resumo, e.brief_summary)
            ELSE CONCAT(LEFT(COALESCE(ref.resumo, e.brief_summary), 800), '...')
        END AS resumo,
        COALESCE(ref.link_pubmed, e.url) AS link
    FROM estudo AS e
    LEFT JOIN (
        SELECT
            nct_id,
            pmid,
            reference_type,
            titulo,
            ano,
            NULLIF(resumo, '') AS resumo,
            link_pubmed,
            ROW_NUMBER() OVER (
                PARTITION BY nct_id
                ORDER BY
                    prioridade,
                    (resumo IS NOT NULL AND resumo <> '') DESC,
                    (busca_status IN ('ok', 'sem_resumo')) DESC,
                    ano IS NULL,
                    ano DESC,
                    pmid
            ) AS rn
        FROM referencia
        WHERE busca_status <> 'nao_encontrado'
    ) AS ref
        ON ref.nct_id = e.nct_id
       AND ref.rn = 1
    WHERE MATCH(e.texto_busca) AGAINST (v_tema IN NATURAL LANGUAGE MODE)
      AND EXISTS (
            SELECT 1
            FROM estudo_grupo AS g
            WHERE g.nct_id = e.nct_id
              AND FIND_IN_SET(g.grupo, v_grupos)
      )
      AND (
            p_idade IS NULL
            OR (
                (e.minimum_age_years IS NULL OR e.minimum_age_years <= p_idade)
                AND (e.maximum_age_years IS NULL OR e.maximum_age_years >= p_idade)
            )
      )
    ORDER BY
        MATCH(e.texto_busca) AGAINST (v_tema IN NATURAL LANGUAGE MODE) DESC,
        (ref.pmid IS NOT NULL) DESC,
        e.completion_date DESC
    LIMIT v_limite;
END$$

DELIMITER ;
