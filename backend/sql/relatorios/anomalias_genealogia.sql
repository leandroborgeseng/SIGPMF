-- Relatório somente leitura das anomalias da árvore.
-- Saída: id interno e contagem. Sem documento e sem contato.

-- Pessoas com duas ou mais mães distintas
SELECT origem AS cidadao_id,
       count(DISTINCT destino) AS total
FROM gold.genealogia_arestas
WHERE sentido = 'ascendente'
  AND lower(parentesco) = 'mãe'
  AND (ativo IS TRUE OR ativo IS NULL)
GROUP BY origem
HAVING count(DISTINCT destino) >= 2
ORDER BY total DESC, cidadao_id;

-- Pessoas com dois ou mais pais distintos
SELECT origem AS cidadao_id,
       count(DISTINCT destino) AS total
FROM gold.genealogia_arestas
WHERE sentido = 'ascendente'
  AND lower(parentesco) = 'pai'
  AND (ativo IS TRUE OR ativo IS NULL)
GROUP BY origem
HAVING count(DISTINCT destino) >= 2
ORDER BY total DESC, cidadao_id;

-- Nós com 50 ou mais filhos
SELECT genitor AS cidadao_id,
       count(DISTINCT filho) AS total
FROM (
    SELECT destino AS genitor, origem AS filho
    FROM gold.genealogia_arestas
    WHERE sentido = 'ascendente'
      AND (ativo IS TRUE OR ativo IS NULL)
    UNION
    SELECT origem AS genitor, destino AS filho
    FROM gold.genealogia_arestas
    WHERE sentido = 'descendente'
      AND (ativo IS TRUE OR ativo IS NULL)
) pares
GROUP BY genitor
HAVING count(DISTINCT filho) >= 50
ORDER BY total DESC, cidadao_id;
