r"""Trilha de auditoria estruturada, sem conteúdo sensível.

O evento registrado contém metadados operacionais (tempo, correlação,
unidade, tipo/tamanho do arquivo, páginas, contagens por tipo, decisão e
duração). Nunca recebe nome de arquivo, texto, valores detectados nem trecho
devolvido por IA. A coleta é feita pelo pipeline de logs; retenção e
imutabilidade ficam nas fases B4/B6.
"""
from __future__ import annotations

import json
import logging
import os
import re
from collections import Counter
from datetime import datetime, timezone
from uuid import uuid4

logger = logging.getLogger("privacydocs.auditoria")

_TENANT_PADRAO = "padrao"
# Só caracteres de rótulos conhecidos passam. Qualquer valor com espaço,
# pontuação de dado (CPF, e-mail) ou formato inesperado vira "OUTRO".
_SEGURO = re.compile(r"^[A-Za-zÀ-ÿ0-9_./-]{1,64}$")
_MARCADOR_PAGINA = re.compile(r"\[Página (\d+)\]")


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
    logger.info(json.dumps(evento, ensure_ascii=False, sort_keys=True))
    return evento
