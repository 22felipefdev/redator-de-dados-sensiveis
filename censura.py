import io
import re
import zlib

import pdfplumber
import pikepdf
import pytesseract
from PIL import Image, ImageDraw, ImageOps

from detector import identificar_dados_sensiveis
from presidio_detector import analisar_texto
from regex_parser import QUEBRA_LINHA, extrair_evidencias


RESOLUCAO_DPI = 300
# Margem do retângulo preto (~2 pt), equivalente à anterior de 4 px a 144 DPI.
MARGEM_PX = round(2 * RESOLUCAO_DPI / 72)


class CensuraNaoVerificadaError(ValueError):
    """Um item selecionado não pôde ser localizado nem verificado na saída."""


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


def _variantes(candidatos: set[str]) -> set[str]:
    """Formas escritas do valor com que ele pode aparecer no documento."""
    return {
        formato
        for candidato in candidatos
        for formato in _formatos(candidato)
        if _normalizar(formato)
    }


def _alvos_confirmados(texto: str) -> list[set[str]]:
    evidencias = extrair_evidencias(texto)
    resultados = analisar_texto(texto)
    relatorio = identificar_dados_sensiveis(texto, evidencias, resultados)
    return [
        _variantes({item.dado, item.original} if item.original else {item.dado})
        for item in relatorio.itens
    ]


def _alvos_selecionados(
    texto: str, itens: list[dict]
) -> tuple[list[set[str]], set[str]]:
    """Converte a escolha do cliente em alvos de censura.

    Item confirmado por regex/Presidio entra com todos os formatos do valor.
    Sugestão da IA (não confirmada) só entra se o literal existir no texto:
    quem revisou e marcou foi o cliente. Se não se encaixa em nenhum dos
    dois casos, a censura falha fechada antes de alterar o arquivo.
    """
    relatorio = identificar_dados_sensiveis(
        texto, extrair_evidencias(texto), analisar_texto(texto)
    )
    confirmados = {(item.dado, item.tipo): item for item in relatorio.itens}

    alvos: list[set[str]] = []
    literais: set[str] = set()
    for selecao in itens:
        item = confirmados.get((selecao["dado"], selecao.get("tipo", "")))
        if item is not None:
            candidatos = {item.dado}
            if item.original:
                candidatos.add(item.original)
            alvos.append(_variantes(candidatos))
            continue
        literal = selecao["dado"]
        if literal not in texto:
            raise CensuraNaoVerificadaError(
                "Um item selecionado não pôde ser localizado no arquivo."
            )
        alvos.append(_variantes({literal}))
        literais.add(_normalizar(literal))
    return alvos, literais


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


def _palavras_nativas(
    pagina, resolucao: int = RESOLUCAO_DPI
) -> list[dict]:
    """Palavras do texto nativo do PDF, já na escala do raster.

    O OCR troca '@' por letras e pode inserir caracteres (ex.:
    ``mariana.almeidaQiexamepl``). Quando o PDF traz texto nativo, as caixas
    exatas vêm dele. A chave de linha tem outro formato das usadas pelo OCR
    para que as duas origens nunca sejam concatenadas na mesma linha.
    """
    fator = resolucao / 72
    palavras = []
    for item in pagina.extract_words():
        texto = (item.get("text") or "").strip()
        if not texto:
            continue
        esquerda = float(item["x0"]) * fator
        topo = float(item["top"]) * fator
        direita = float(item["x1"]) * fator
        baixo = float(item["bottom"]) * fator
        palavras.append({
            "texto": texto,
            "x": round(esquerda),
            "y": round(topo),
            "largura": round(direita - esquerda),
            "altura": round(baixo - topo),
            "linha": ("nativo", round(float(item["top"]), 1)),
        })
    return palavras


def _sobrou(texto_final: str, alvos: list[set[str]], literais: set[str]) -> bool:
    """A escolha do cliente ainda aparece no texto final?

    Literais da IA valem por presença normalizada. Confirmados são
    re-detectados e comparados por igualdade: presença pura casaria os
    dígitos de uma agência dentro de qualquer número maior.
    """
    normalizado = _normalizar(texto_final)
    if any(literal and literal in normalizado for literal in literais):
        return True
    selecionados = {
        _normalizar(alvo) for alternativas in alvos for alvo in alternativas
    }
    return any(
        _normalizar(alvo) in selecionados
        for alternativas in _alvos_confirmados(texto_final)
        for alvo in alternativas
    )


def _verificar_raster(
    imagem: Image.Image, alvos: list[set[str]], literais: set[str]
) -> None:
    texto = pytesseract.image_to_string(
        imagem,
        lang="por",
        config="--oem 3 --psm 11",
    )
    if _sobrou(texto, alvos, literais):
        raise CensuraNaoVerificadaError(
            "A verificação final ainda encontrou dados sensíveis."
        )


def _caixas_de_linha(
    palavras: list[dict], trecho: str
) -> list[tuple[int, int, int, int]]:
    """Caixas de um trecho que cabe em uma única linha do OCR."""
    normalizado = _normalizar(trecho)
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


def _caixas_correspondentes(
    palavras: list[dict], alvo: str
) -> list[tuple[int, int, int, int]]:
    """Localiza um alvo, inclusive quando a quebra o partiu em duas linhas.

    Cada segmento precisa ser encontrado. Se faltar algum, o alvo inteiro é
    considerado não localizado e a censura falha fechada, em vez de deixar
    metade do dado visível no arquivo.
    """
    segmentos = [
        parte for parte in re.split(QUEBRA_LINHA, alvo) if parte.strip()
    ]
    if len(segmentos) <= 1:
        return _caixas_de_linha(palavras, alvo)

    caixas = []
    for segmento in segmentos:
        encontradas = _caixas_de_linha(palavras, segmento)
        if not encontradas:
            return []
        caixas.extend(encontradas)
    return caixas


def censurar_imagem(conteudo: bytes, texto: str, itens: list[dict]) -> bytes:
    """Censura a imagem só onde havia item selecionado pelo cliente."""
    alvos, literais = _alvos_selecionados(texto, itens)
    if not alvos:
        raise CensuraNaoVerificadaError(
            "Nenhum dado selecionado para censurar."
        )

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
        _verificar_raster(imagem, alvos, literais)

        saida = io.BytesIO()
        imagem.save(saida, format="PNG")
        return saida.getvalue()


def _inserir_raster(saida: pikepdf.Pdf, imagem: Image.Image) -> None:
    """Cria a página em branco no tamanho renderizado e embute a imagem.

    As amostras entram cruas com FlateDecode: PNG não é formato suportado
    dentro de PDF. A página nasce aqui, sem metadados, anexos ou objetos
    reaproveitados do arquivo original.
    """
    largura = imagem.width * 72 / RESOLUCAO_DPI
    altura = imagem.height * 72 / RESOLUCAO_DPI
    stream = saida.make_stream(zlib.compress(imagem.tobytes()))
    stream.Filter = pikepdf.Name.FlateDecode
    stream.Type = pikepdf.Name.XObject
    stream.Subtype = pikepdf.Name.Image
    stream.Width, stream.Height = imagem.size
    stream.ColorSpace = pikepdf.Name.DeviceRGB
    stream.BitsPerComponent = 8
    pagina = saida.add_blank_page(page_size=(largura, altura))
    pagina.obj.Resources = pikepdf.Dictionary(
        XObject=pikepdf.Dictionary(Im0=stream)
    )
    pagina.obj.Contents = saida.make_stream(
        f"q {largura} 0 0 {altura} 0 0 cm /Im0 Do Q".encode("ascii")
    )


def censurar_pdf(conteudo: bytes, texto: str, itens: list[dict]) -> bytes:
    """Censura o PDF rasterizando só as páginas com item selecionado.

    Página sem item selecionado é copiada preservando o texto. A saída é
    montada do zero com pikepdf e a verificação final cobre também o texto
    nativo das páginas copiadas, que o OCR não enxerga.
    """
    alvos, literais = _alvos_selecionados(texto, itens)
    if not alvos:
        raise CensuraNaoVerificadaError(
            "Nenhum dado selecionado para censurar."
        )

    with (
        pdfplumber.open(io.BytesIO(conteudo)) as origem_pdf,
        pikepdf.open(io.BytesIO(conteudo)) as origem,
        pikepdf.new() as saida,
    ):
        encontrados = [False] * len(alvos)
        textos_verificacao = []

        for indice, pagina in enumerate(origem_pdf.pages):
            imagem = (
                pagina.to_image(resolution=RESOLUCAO_DPI).original.convert("RGB")
            )
            # Texto nativo primeiro: o OCR pode corromper '@' e letras, mas as
            # caixas do PDF são exatas. Páginas digitalizadas não têm nativo.
            palavras = _palavras_nativas(pagina) + _palavras_ocr(imagem)
            caixas_alvos = []
            pagina_marcada = False
            for numero, alternativas in enumerate(alvos):
                caixas = [
                    caixa
                    for alvo in alternativas
                    for caixa in _caixas_correspondentes(palavras, alvo)
                ]
                caixas_alvos.append(caixas)
                if caixas:
                    encontrados[numero] = True
                    pagina_marcada = True

            if not pagina_marcada:
                # Página sem alvo: cópia direta, com o texto original intacto.
                saida.pages.append(origem.pages[indice])
                textos_verificacao.append(pagina.extract_text() or "")
                continue

            desenho = ImageDraw.Draw(imagem)
            for caixas in caixas_alvos:
                for esquerda, topo, direita, baixo in caixas:
                    desenho.rectangle(
                        (
                            esquerda - MARGEM_PX,
                            topo - MARGEM_PX,
                            direita + MARGEM_PX,
                            baixo + MARGEM_PX,
                        ),
                        fill="black",
                    )
            textos_verificacao.append(
                pytesseract.image_to_string(
                    imagem,
                    lang="por",
                    config="--oem 3 --psm 11",
                )
            )
            _inserir_raster(saida, imagem)

        if not all(encontrados):
            raise CensuraNaoVerificadaError(
                "Um item selecionado não pôde ser localizado no PDF."
            )
        # O texto nativo das páginas copiadas entra na prova: se um item da
        # seleção sobreviver lá, a verificação falha e nada é devolvido.
        if _sobrou("\n".join(textos_verificacao), alvos, literais):
            raise CensuraNaoVerificadaError(
                "A verificação final ainda encontrou dados sensíveis."
            )

        buffer = io.BytesIO()
        saida.save(buffer, compress_streams=True)
        return buffer.getvalue()
