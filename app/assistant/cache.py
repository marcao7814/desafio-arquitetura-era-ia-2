"""Cache de respostas: exato (chave pela pergunta) e semântico (pgvector).

A chave contém tudo de que a resposta depende:
- a empresa (ADR-0001): uma resposta gerada para uma empresa nunca é procurada nem servida para outra;
- a versão da base de conhecimento da empresa (ADR-0002): publicar ou remover um documento incrementa a
  versão, e as respostas derivadas da base anterior ficam inalcançáveis (e são apagadas).
"""

import hashlib
import re

from psycopg.types.json import Jsonb

from . import config, db


def normalize(question: str) -> str:
    return re.sub(r"\s+", " ", question).strip().lower()


def exact_key(question: str) -> str:
    return hashlib.sha256(normalize(question).encode()).hexdigest()


def kb_version(tenant_id: str) -> int:
    with db.connect() as conn:
        row = conn.execute("SELECT version FROM kb_state WHERE tenant_id = %s", (tenant_id,)).fetchone()
    return int(row[0]) if row else 0


def bump_kb_version(conn, tenant_id: str) -> int:
    """Nova versão da base da empresa. Chamado na mesma transação que altera documentos e índice."""
    version = conn.execute(
        "INSERT INTO kb_state (tenant_id, version) VALUES (%s, 1) "
        "ON CONFLICT (tenant_id) DO UPDATE SET version = kb_state.version + 1, updated_at = NOW() "
        "RETURNING version", (tenant_id,)).fetchone()[0]
    # As respostas da versão anterior já não são alcançáveis pela chave; apagá-las mantém as tabelas enxutas.
    conn.execute("DELETE FROM answer_cache WHERE tenant_id = %s AND kb_version < %s", (tenant_id, version))
    conn.execute("DELETE FROM semantic_cache WHERE tenant_id = %s AND kb_version < %s", (tenant_id, version))
    return int(version)


def get_exact(tenant_id: str, version: int, question: str) -> dict | None:
    with db.connect() as conn:
        row = conn.execute(
            "SELECT response FROM answer_cache WHERE tenant_id = %s AND kb_version = %s AND cache_key = %s",
            (tenant_id, version, exact_key(question))).fetchone()
    return row[0] if row else None


def put_exact(tenant_id: str, version: int, question: str, response: dict) -> None:
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO answer_cache (tenant_id, kb_version, cache_key, question, response) "
            "VALUES (%s, %s, %s, %s, %s) "
            "ON CONFLICT (tenant_id, kb_version, cache_key) DO UPDATE SET response = EXCLUDED.response, "
            "created_at = NOW()",
            (tenant_id, version, exact_key(question), question, Jsonb(response)),
        )


def get_semantic(tenant_id: str, version: int, embedding: list[float]) -> tuple[dict, float] | None:
    with db.connect() as conn:
        row = conn.execute(
            "SELECT response, 1 - (embedding <=> %s::vector) AS similarity FROM semantic_cache "
            "WHERE tenant_id = %s AND kb_version = %s ORDER BY embedding <=> %s::vector LIMIT 1",
            (db.vector_literal(embedding), tenant_id, version, db.vector_literal(embedding)),
        ).fetchone()
    if row and row[1] >= config.SEMANTIC_CACHE_THRESHOLD:
        return row[0], float(row[1])
    return None


def put_semantic(tenant_id: str, version: int, question: str, embedding: list[float], response: dict) -> None:
    with db.connect() as conn:
        conn.execute("INSERT INTO semantic_cache (tenant_id, kb_version, question, embedding, response) "
                     "VALUES (%s, %s, %s, %s::vector, %s)",
                     (tenant_id, version, question, db.vector_literal(embedding), Jsonb(response)))
