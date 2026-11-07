-- Base consultada pela IA do professor.
-- CALL buscar_estudos_para_aula('low back pain', NULL, NULL, NULL)
-- O padrão usa pilates, fisioterapia, mobilidade e forca, sem filtro de idade, com 5 estudos.
-- Cada linha devolve o título do ensaio, o título do artigo PubMed, o tipo do artigo,
-- o ano, um resumo de até 800 caracteres e o link.
--
-- As tabelas ficam no banco da aplicação de agendamento, por isso todas começam com etl_.
-- A carga só cria, troca e apaga tabelas etl_.
--
-- load_mysql.py cria etl_estudo, etl_estudo_grupo e etl_referencia com o sufixo _novo,
-- sem os índices secundários, carrega, cria os índices, confere e troca com RENAME TABLE.
-- Por isso as tabelas não têm FOREIGN KEY: a carga confere a ligação por nct_id antes da
-- troca. etl_carga não é trocada: guarda o histórico das cargas.
--
-- Nada aqui pede SUPER: não há função armazenada, que falharia com log binário ligado.

CREATE TABLE IF NOT EXISTS etl_estudo (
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

CREATE TABLE IF NOT EXISTS etl_estudo_grupo (
    nct_id VARCHAR(20) NOT NULL,
    grupo VARCHAR(32) NOT NULL,
    PRIMARY KEY (nct_id, grupo),
    KEY idx_estudo_grupo_grupo (grupo)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS etl_referencia (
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

CREATE TABLE IF NOT EXISTS etl_carga (
    id INT NOT NULL AUTO_INCREMENT,
    snapshot VARCHAR(255),
    gold_at DATETIME,
    impressao_digital CHAR(64) NOT NULL,
    estudos INT NOT NULL,
    grupos INT NOT NULL,
    referencias INT NOT NULL,
    segundos DECIMAL(10, 1),
    carregado_em DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

DROP PROCEDURE IF EXISTS buscar_estudos_para_aula;

DELIMITER $$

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

    SET v_tema = LOWER(TRIM(IFNULL(p_tema, '')));
    IF v_tema = '' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Tema obrigatório';
    END IF;

    SET v_rest = CONCAT(
        REPLACE(
            REPLACE(
                LOWER(IFNULL(NULLIF(TRIM(p_grupos), ''), 'pilates,fisioterapia,mobilidade,forca')),
                'ç',
                'c'
            ),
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
    FROM etl_estudo AS e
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
        FROM etl_referencia
        WHERE busca_status <> 'nao_encontrado'
    ) AS ref
        ON ref.nct_id = e.nct_id
       AND ref.rn = 1
    WHERE MATCH(e.texto_busca) AGAINST (v_tema IN NATURAL LANGUAGE MODE)
      AND EXISTS (
            SELECT 1
            FROM etl_estudo_grupo AS g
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
