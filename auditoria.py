r"""Trilha de auditoria estruturada, sem conteúdo sensível.

O evento registrado contém metadados operacionais (tempo, correlação,
unidade, tipo/tamanho do arquivo, páginas, contagens por tipo, decisão e
duração). Nunca recebe nome de arquivo, texto, valores detectados nem trecho
devolvido por IA. A coleta durável é feita pelo pipeline de logs; a consulta
em memória usa cadeia de hash apenas para detectar alteração acidental.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
import threading
from collections import Counter
from datetime import datetime, timezone
from uuid import uuid4

logger = logging.getLogger("privacydocs.auditoria")

_TENANT_PADRAO = "padrao"
# Só caracteres de rótulos conhecidos passam. Qualquer valor com espaço,
# pontuação de dado (CPF, e-mail) ou formato inesperado vira "OUTRO".
_SEGURO = re.compile(r"^[A-Za-zÀ-ÿ0-9_./-]{1,64}$")
_MARCADOR_PAGINA = re.compile(r"\[Página (\d+)\]")

# B6: segmento recente em memória, com cadeia SHA-256. Não é storage imutável:
# quem executar código no processo consegue recalcular a cadeia. A durabilidade
# e a imutabilidade reais continuam no coletor externo de logs.
MAX_EVENTOS = max(1, int(os.getenv("AUDIT_MAX_EVENTOS", "1000")))
_memoria: list[dict] = []
_trava = threading.Lock()
_sequencia = 0
_ultimo_hash = "0" * 64
_CAMPOS_CADEIA = frozenset({"seq", "hash", "hash_anterior"})


def _seguro(valor, padrao: str = "OUTRO") -> str:
    """Devolve um rótulo curto e previsível; nunca repassa PII ao log."""
    texto = str(valor or "").strip()
    return texto if _SEGURO.fullmatch(texto) else padrao


def tenant() -> str:
    """Unidade responsável pela requisição, configurada fora do repositório."""
    return _seguro(os.getenv("AUDIT_TENANT", ""), _TENANT_PADRAO)


def novo_id() -> str:
    """Identificador de correlação opaco, sem dado do documento."""
    return uuid4().hex


def _corpo_para_hash(evento: dict) -> bytes:
    """Serialização estável do evento, sem os campos da própria cadeia."""
    corpo = {
        chave: valor
        for chave, valor in evento.items()
        if chave not in _CAMPOS_CADEIA
    }
    return json.dumps(
        corpo, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


def _hash_do_evento(evento: dict, anterior: str) -> str:
    return hashlib.sha256(
        anterior.encode("ascii") + _corpo_para_hash(evento)
    ).hexdigest()


def _encadear(evento: dict) -> None:
    """Anexa sequência e hash encadeado ao evento antes de guardá-lo."""
    global _sequencia, _ultimo_hash
    _sequencia += 1
    evento["seq"] = _sequencia
    evento["hash_anterior"] = _ultimo_hash
    evento["hash"] = _hash_do_evento(evento, _ultimo_hash)
    _ultimo_hash = evento["hash"]


def contar_paginas(texto: str, extensao: str) -> int:
    """Conta páginas pelos marcadores que o OCR insere; imagem/texto são 1."""
    if extensao != ".pdf":
        return 1
    numeros = {int(numero) for numero in _MARCADOR_PAGINA.findall(texto or "")}
    return max(1, len(numeros))


def contar_paginas_pdf(conteudo: bytes) -> int:
    """Conta páginas sem ler o conteúdo: usado quando não há OCR na requisição."""
    try:
        import io

        import pdfplumber

        with pdfplumber.open(io.BytesIO(conteudo)) as pdf:
            return max(1, len(pdf.pages))
    except Exception:
        return 1


def contar_tipos(itens) -> dict[str, int]:
    """Conta tipos sem guardar valores; tipo fora do vocabulário vira OUTRO."""
    contagem: Counter[str] = Counter()
    for item in itens or ():
        if isinstance(item, dict):
            tipo = item.get("tipo")
        else:
            tipo = getattr(item, "tipo", None)
        contagem[_seguro(tipo)] += 1
    return dict(sorted(contagem.items()))


def contar_modos(itens) -> dict[str, int]:
    """Conta os modos aplicados (remover/mascarar), nunca os valores censurados."""
    contagem: Counter[str] = Counter()
    for item in itens or ():
        if isinstance(item, dict):
            modo = item.get("modo")
        else:
            modo = getattr(item, "modo", None)
        contagem[_seguro(modo)] += 1
    return dict(sorted(contagem.items()))


def _sanitizar_contagens(mapa) -> dict[str, int]:
    """Aceita contagens já feitas e reaplica o filtro de rótulos."""
    contagem: Counter[str] = Counter()
    for chave, valor in (mapa or {}).items():
        contagem[_seguro(chave)] += max(0, int(valor or 0))
    return dict(sorted(contagem.items()))


def registrar_evento(
    *,
    operacao: str,
    id_correlacao: str,
    extensao: str = "",
    tamanho: int = 0,
    paginas: int = 0,
    tipos_confirmados=None,
    tipos_revisar=None,
    perfil: str = "",
    itens_solicitados: int = 0,
    itens_censurados: int = 0,
    modos=None,
    decisao: str = "concluido",
    duracao_ms: float = 0.0,
    status: int = 200,
) -> dict:
    """Emite uma linha JSON com metadados operacionais e devolve o evento."""
    evento = {
        "versao": 1,
        "timestamp": datetime.now(timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z"),
        "id_correlacao": _seguro(id_correlacao, "sem-id"),
        "tenant": tenant(),
        "operacao": _seguro(operacao),
        "extensao": _seguro(extensao, "desconhecida"),
        "tamanho_bytes": max(0, int(tamanho or 0)),
        "paginas": max(0, int(paginas or 0)),
        "tipos_confirmados": _sanitizar_contagens(tipos_confirmados),
        "tipos_revisar": _sanitizar_contagens(tipos_revisar),
        "perfil": _seguro(perfil, "sem-perfil"),
        "itens_solicitados": max(0, int(itens_solicitados or 0)),
        "itens_censurados": max(0, int(itens_censurados or 0)),
        "modos": _sanitizar_contagens(modos),
        "decisao": _seguro(decisao),
        "duracao_ms": round(max(0.0, float(duracao_ms or 0)), 1),
        "status": int(status),
    }
    with _trava:
        _encadear(evento)
        registrado = dict(evento)
        _memoria.append(registrado)
        if len(_memoria) > MAX_EVENTOS:
            del _memoria[: len(_memoria) - MAX_EVENTOS]
    logger.info(json.dumps(registrado, ensure_ascii=False, sort_keys=True))
    return registrado


def consultar(limite: int = 100) -> dict:
    """Devolve o segmento retido da trilha e se a cadeia está íntegra."""
    with _trava:
        quantidade = max(1, min(int(limite or 100), len(_memoria)))
        eventos = [dict(item) for item in _memoria[-quantidade:]]
        anterior = eventos[0]["hash_anterior"] if eventos else _ultimo_hash
        integro = True
        for item in eventos:
            if item.get("hash_anterior") != anterior:
                integro = False
                break
            calculado = _hash_do_evento(item, anterior)
            if not hmac.compare_digest(str(item.get("hash", "")), calculado):
                integro = False
                break
            anterior = calculado
        return {
            "eventos": eventos,
            "integro": integro,
            "total": len(_memoria),
            "primeiro_seq": eventos[0].get("seq", 0) if eventos else 0,
        }
