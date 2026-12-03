"""Leitura única do OCR para imagens: texto e posições das palavras."""
import os

import pytesseract
from PIL import Image, ImageOps

from layout import linhas_de, mesclar_palavras, texto_de_linhas
from ocr import (
    BORDA,
    ESCALA_MAXIMA,
    IDIOMA,
    LADO_MINIMO,
    PSM_CANDIDATOS,
    TIMEOUT_PAGINA,
    _preparar_imagem,
    configuracao_tesseract,
)
from prazo import chamar_tesseract, verificar as verificar_prazo

MAX_PIXELS = 25_000_000
TIMEOUT = float(os.getenv("OCR_TIMEOUT", str(TIMEOUT_PAGINA)))


def _palavras_de(dados, escala):
    """Converte ``image_to_data`` em palavras já no espaço da imagem original."""
    palavras = []
    for indice, texto in enumerate(dados["text"]):
        texto = (texto or "").strip()
        if not texto or str(dados["conf"][indice]) in {"-1", "-1.0"}:
            continue
        palavras.append(
            {
                "texto": texto,
                "x": round((dados["left"][indice] - BORDA) / escala),
                "y": round((dados["top"][indice] - BORDA) / escala),
                "largura": round(dados["width"][indice] / escala),
                "altura": round(dados["height"][indice] / escala),
            }
        )
    return palavras


def analisar_imagem(caminho):
    """Devolve ``{"texto": str, "posicoes": dict}`` da imagem original."""
    executavel = os.getenv("TESSERACT_CMD")
    if executavel:
        pytesseract.pytesseract.tesseract_cmd = executavel

    with Image.open(caminho) as imagem:
        orientada = ImageOps.exif_transpose(imagem)
        largura, altura = orientada.size
        if largura * altura > MAX_PIXELS:
            raise ValueError("imagem grande demais para processamento")
        preparada = _preparar_imagem(imagem)

    escala = 1.0
    if max(largura, altura) < LADO_MINIMO:
        escala = min(ESCALA_MAXIMA, LADO_MINIMO / max(largura, altura))

    candidatos = []
    for psm in PSM_CANDIDATOS:
        verificar_prazo()
        dados = chamar_tesseract(
            pytesseract.image_to_data,
            preparada,
            lang=IDIOMA,
            config=configuracao_tesseract(psm),
            output_type=pytesseract.Output.DICT,
            limite=TIMEOUT,
        )
        confiancas = [
            float(valor)
            for texto, valor in zip(dados["text"], dados["conf"])
            if (texto or "").strip() and str(valor) not in {"-1", "-1.0"}
        ]
        media = sum(confiancas) / len(confiancas) if confiancas else 0.0
        candidatos.append((media, _palavras_de(dados, escala)))

    candidatos.sort(key=lambda item: item[0], reverse=True)
    palavras = mesclar_palavras(candidatos[0][1], candidatos[1][1])
    linhas = linhas_de(palavras)

    palavras_ordenadas = [
        palavra for linha in linhas for palavra in sorted(linha, key=lambda p: p["x"])
    ]
    texto = texto_de_linhas(linhas)

    return {
        "texto": texto,
        "posicoes": {
            "largura": largura,
            "altura": altura,
            "palavras": palavras_ordenadas,
        },
    }
