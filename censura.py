import io
import re

import fitz
import pytesseract
from PIL import Image, ImageDraw, ImageOps

from detector import identificar_dados_sensiveis
from presidio_detector import analisar_texto
from regex_parser import extrair_evidencias


class CensuraNaoVerificadaError(ValueError):
    """Um achado confirmado não pôde ser localizado no arquivo de saída."""


def _normalizar(texto: str) -> str:
    return re.sub(r"\W", "", texto, flags=re.UNICODE).casefold()


def _formatos(valor: str) -> set[str]:
    digitos = re.sub(r"\D", "", valor)
    candidatos = {valor, digitos}
    if len(digitos) == 11:
        candidatos.add(f"{digitos[:3]}.{digitos[3:6]}.{digitos[6:9]}-{digitos[9:]}")
    if len(digitos) == 14:
        candidatos.add(
            f"{digitos[:2]}.{digitos[2:5]}.{digitos[5:8]}/"
            f"{digitos[8:12]}-{digitos[12:]}"
        )
    if 12 <= len(digitos) <= 19:
        candidatos.add(" ".join(digitos[i:i + 4] for i in range(0, len(digitos), 4)))
    return candidatos


def _alvos_confirmados(texto: str) -> list[set[str]]:
    evidencias = extrair_evidencias(texto)
    resultados = analisar_texto(texto)
    relatorio = identificar_dados_sensiveis(texto, evidencias, resultados)
    alvos = []
    for item in relatorio.itens:
        candidatos = {item.dado}
        if item.original:
            candidatos.add(item.original)
        alvos.append(
            {
                formato
                for candidato in candidatos
                for formato in _formatos(candidato)
                if _normalizar(formato)
            }
        )
    return alvos


def _palavras_ocr(imagem: Image.Image) -> list[dict]:
    dados = pytesseract.image_to_data(
        imagem,
        lang="por",
        config="--oem 3 --psm 11",
        output_type=pytesseract.Output.DICT,
    )
    palavras = []
    for indice, texto in enumerate(dados["text"]):
        texto = (texto or "").strip()
        if not texto:
            continue
        palavras.append(
            {
                "texto": texto,
                "x": int(dados["left"][indice]),
                "y": int(dados["top"][indice]),
                "largura": int(dados["width"][indice]),
                "altura": int(dados["height"][indice]),
                "linha": (
                    dados["block_num"][indice],
                    dados["par_num"][indice],
                    dados["line_num"][indice],
                ),
            }
        )
    return palavras


def _verificar_raster(imagem: Image.Image) -> None:
    texto = pytesseract.image_to_string(
        imagem,
        lang="por",
        config="--oem 3 --psm 11",
    )
    if _alvos_confirmados(texto):
        raise CensuraNaoVerificadaError(
            "A verificação final ainda encontrou dados sensíveis."
        )


def _caixas_correspondentes(palavras: list[dict], alvo: str) -> list[tuple[int, int, int, int]]:
    normalizado = _normalizar(alvo)
    if not normalizado:
        return []

    caixas = []
    for inicio, primeira in enumerate(palavras):
        acumulado = ""
        selecionadas = []
        for palavra in palavras[inicio:]:
            if palavra["linha"] != primeira["linha"]:
                break
            selecionadas.append(palavra)
            acumulado += _normalizar(palavra["texto"])
            if acumulado == normalizado:
                caixas.append(
                    (
                        min(p["x"] for p in selecionadas),
                        min(p["y"] for p in selecionadas),
                        max(p["x"] + p["largura"] for p in selecionadas),
                        max(p["y"] + p["altura"] for p in selecionadas),
                    )
                )
                break
            if not normalizado.startswith(acumulado):
                break
    return caixas


def censurar_imagem(conteudo: bytes, texto: str) -> bytes:
    alvos = _alvos_confirmados(texto)
    if not alvos:
        raise CensuraNaoVerificadaError("Nenhum dado confirmado para censurar.")

    with Image.open(io.BytesIO(conteudo)) as aberta:
        imagem = ImageOps.exif_transpose(aberta).convert("RGB")
        palavras = _palavras_ocr(imagem)
        desenho = ImageDraw.Draw(imagem)
        for alternativas in alvos:
            caixas = [
                caixa
                for alvo in alternativas
                for caixa in _caixas_correspondentes(palavras, alvo)
            ]
            if not caixas:
                raise CensuraNaoVerificadaError(
                    "Um dado confirmado não pôde ser localizado na imagem."
                )
            for esquerda, topo, direita, baixo in caixas:
                desenho.rectangle(
                    (esquerda - 3, topo - 3, direita + 3, baixo + 3),
                    fill="black",
                )
        _verificar_raster(imagem)

        saida = io.BytesIO()
        imagem.save(saida, format="PNG")
        return saida.getvalue()


def censurar_pdf(conteudo: bytes, texto: str) -> bytes:
    alvos = _alvos_confirmados(texto)
    if not alvos:
        raise CensuraNaoVerificadaError("Nenhum dado confirmado para censurar.")

    documento = fitz.open(stream=conteudo, filetype="pdf")
    try:
        saida = fitz.open()
        try:
            encontrados = [False] * len(alvos)
            textos_verificacao = []
            for pagina in documento:
                pixmap = pagina.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)
                imagem = Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)
                palavras = _palavras_ocr(imagem)
                desenho = ImageDraw.Draw(imagem)

                for indice, alternativas in enumerate(alvos):
                    caixas = [
                        caixa
                        for alvo in alternativas
                        for caixa in _caixas_correspondentes(palavras, alvo)
                    ]
                    if caixas:
                        encontrados[indice] = True
                    for esquerda, topo, direita, baixo in caixas:
                        desenho.rectangle(
                            (esquerda - 4, topo - 4, direita + 4, baixo + 4),
                            fill="black",
                        )

                textos_verificacao.append(
                    pytesseract.image_to_string(
                        imagem,
                        lang="por",
                        config="--oem 3 --psm 11",
                    )
                )
                buffer = io.BytesIO()
                imagem.save(buffer, format="PNG")
                nova = saida.new_page(width=pagina.rect.width, height=pagina.rect.height)
                nova.insert_image(nova.rect, stream=buffer.getvalue())

            if not all(encontrados):
                raise CensuraNaoVerificadaError(
                    "Um dado confirmado não pôde ser localizado no PDF."
                )
            if _alvos_confirmados("\n".join(textos_verificacao)):
                raise CensuraNaoVerificadaError(
                    "A verificação final ainda encontrou dados sensíveis."
                )

            # A saída contém somente páginas rasterizadas já censuradas: nenhum
            # texto oculto, imagem original, anexo ou metadado é reaproveitado.
            return saida.tobytes(garbage=4, deflate=True, clean=True)
        finally:
            saida.close()
    finally:
        documento.close()
