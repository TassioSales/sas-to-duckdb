/* Pipeline legado de carteira de credito em SAS */
%LET ano_ref = 2026;

DATA work.carteira_filtrada;
    SET raw.carteira_contratos;
    WHERE saldo_devedor > 0 AND status = 'ATIVO';
    IF dias_atraso > 90 THEN faixa_risco = 'ALTO';
    ELSE faixa_risco = 'NORMAL';
    KEEP contrato_id cliente_id uf saldo_devedor dias_atraso;
RUN;

PROC SORT DATA=work.carteira_filtrada OUT=work.carteira_dedup NODUPKEY;
    BY contrato_id;
RUN;

PROC MEANS DATA=work.carteira_dedup;
    CLASS uf faixa_risco;
    VAR saldo_devedor;
RUN;

PROC FREQ DATA=work.carteira_dedup;
    TABLES uf*faixa_risco;
RUN;

PROC SQL;
    CREATE TABLE mart.resumo_uf AS
    SELECT uf, COUNT(*) AS qtd_contratos, SUM(saldo_devedor) AS total_saldo
    FROM carteira_dedup
    GROUP BY uf;
QUIT;
