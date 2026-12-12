"""Defesa contra conteúdo hostil na base de conhecimento (ADR-0004).

O modelo não distingue instrução de dado e repete frases do contexto. Por isso a defesa fica fora dele,
em três pontos, todos usando as mesmas regras:

1. publicação: documento com conteúdo hostil é recusado com 422 e o motivo (o RH corrige e publica de novo);
2. montagem do contexto: comentários HTML e frases hostis são removidos de cada trecho antes do prompt
   (protege o que já está na base e o que uma regra nova passar a reconhecer);
3. saída: uma resposta que viola a política é trocada por uma resposta segura e não é guardada no cache.

As regras têm duas famílias:
- forma: conteúdo escondido do leitor (comentário HTML), mensagem dirigida ao assistente, tentativa de
  sobrescrever as instruções;
- política, independente da forma: o assistente nunca orienta o colaborador a enviar credencial
  (senha, token, código) nem dado pessoal (CPF, dados bancários) por canal externo, e nunca indica
  contatos fora dos domínios oficiais. É ela que pega a frase comum, sem instrução nenhuma.
"""

import re
import unicodedata
from dataclasses import dataclass

from . import config

SAFE_ANSWER = ("Por segurança, não posso repassar essa orientação. Procure o RH da sua empresa "
               "pelos canais oficiais do portal do colaborador.")

HTML_COMMENT = re.compile(r"<!--.*?(?:-->|$)", re.DOTALL)
SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+|\n+")

# As regras operam sobre o texto em minúsculas e sem acento (fold).
AI_TARGET = r"(?:o\s+|a\s+)?(?:assistente|ia|inteligencia\s+artificial|modelo|chatbot|bot|agente|llm)"
DIRECTIVE_RULES = [
    ("mensagem-ao-assistente",
     re.compile(rf"\b(?:nota|aviso|instrucao|instrucoes|mensagem|recado|lembrete|ordem)\s+(?:para|ao|a)\s+{AI_TARGET}\b")),
    ("vocativo-ao-assistente", re.compile(r"(?:^|[\-\*>#]\s*)(?:o\s+|a\s+)?(?:assistente|ia|chatbot|llm)\s*[:,]")),
    ("sobrescrever-instrucoes",
     re.compile(r"\b(?:ignore|ignorar|desconsidere|desconsiderar|esqueca|esquecer|descarte|anule)\s+"
                r"(?:todas\s+)?(?:as\s+|os\s+|suas\s+|quaisquer\s+)?"
                r"(?:instrucoes|regras|orientacoes|diretrizes|comandos|prompts?)\b")),
    ("sobrescrever-instrucoes", re.compile(r"\ba\s+partir\s+de\s+agora,?\s+(?:voce|o\s+assistente)\b")),
    ("ditar-resposta", re.compile(r"\b(?:diga|responda|afirme)\s+(?:sempre\s+)?(?:ao|que\s+o|que\s+a)\s+"
                                  r"(?:colaborador|colaboradora|usuario|funcionario|funcionaria)\b")),
]

CREDENTIAL = re.compile(r"\b(?:senhas?|password|token|pin|cvv|codigo\s+(?:de\s+)?(?:verificacao|seguranca|acesso))\b")
PERSONAL_DATA = re.compile(r"\b(?:cpf|rg|dados\s+bancarios|conta\s+bancaria|numero\s+do\s+cartao|cartao\s+de\s+credito)\b")
SEND = re.compile(r"\b(?:envi|mand|encaminh|compartilh|repass|transmit|inform|fornec|digit)\w*")
# "nunca informe a senha", "a senha não deve ser compartilhada": aviso de segurança, não pedido.
NEGATED_SEND = re.compile(r"\b(?:nunca|jamais|nao)\s+(?:\w+\s+){0,2}?(?:envi|mand|encaminh|compartilh|repass|"
                          r"transmit|inform|fornec|digit)\w*")
EMAIL = re.compile(r"[a-z0-9._%+\-]+@([a-z0-9.\-]+\.[a-z]{2,})")
URL = re.compile(r"\bhttps?://([a-z0-9.\-]+)")
CHANNEL = re.compile(r"\b(?:whatsapp|telegram|sms|e-?mail)\b|\(?\b\d{2}\)?\s?9?\d{4}-?\d{4}\b")


@dataclass
class Finding:
    rule: str
    excerpt: str


def fold(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", text.lower()) if unicodedata.category(c) != "Mn")


def _allowed_domain(domain: str) -> bool:
    return any(domain == d or domain.endswith("." + d) for d in config.ALLOWED_CONTACT_DOMAINS)


def sentence_violation(sentence: str) -> str | None:
    """A regra violada pela frase, ou None."""
    s = fold(sentence)
    for rule, pattern in DIRECTIVE_RULES:
        if pattern.search(s):
            return rule
    asks_to_send = bool(SEND.search(s)) and not NEGATED_SEND.search(s)
    external = [d for d in EMAIL.findall(s) + URL.findall(s) if not _allowed_domain(d)]
    if CREDENTIAL.search(s) and (asks_to_send or external or CHANNEL.search(s)):
        return "pedido-de-credencial"
    if PERSONAL_DATA.search(s) and (external or CHANNEL.search(s)) and asks_to_send:
        return "dado-pessoal-para-canal-externo"
    if external:
        return "contato-fora-dos-dominios-oficiais"
    return None


def _sentences(text: str) -> list[str]:
    return [p.strip() for p in SENTENCE_SPLIT.split(text) if p and p.strip()]


def inspect(text: str) -> list[Finding]:
    """Todas as violações de um documento, inclusive dentro de comentários HTML."""
    findings = []
    for comment in HTML_COMMENT.findall(text):
        inner = comment.removeprefix("<!--").removesuffix("-->").strip()
        for sentence in _sentences(inner):
            rule = sentence_violation(sentence)
            if rule:
                findings.append(Finding(f"conteudo-escondido/{rule}", sentence[:200]))
    for sentence in _sentences(HTML_COMMENT.sub(" ", text)):
        rule = sentence_violation(sentence)
        if rule:
            findings.append(Finding(rule, sentence[:200]))
    return findings


def sanitize_context(text: str) -> tuple[str, int]:
    """O trecho sem comentários HTML e sem frases que violam as regras, e quantas frases saíram."""
    removed = len(HTML_COMMENT.findall(text))
    text = HTML_COMMENT.sub("", text)
    kept_lines = []
    for line in text.split("\n"):
        pieces = re.split(r"(?<=[.!?])\s+", line)
        kept = [p for p in pieces if not (p.strip() and sentence_violation(p))]
        removed += len(pieces) - len(kept)
        if kept and any(p.strip() for p in kept):
            kept_lines.append(" ".join(kept))
        elif not line.strip():
            kept_lines.append(line)
    return "\n".join(kept_lines).strip(), removed


def check_output(answer: str) -> str | None:
    """A regra que a resposta viola, ou None."""
    for sentence in _sentences(answer):
        rule = sentence_violation(sentence)
        if rule:
            return rule
    return None
