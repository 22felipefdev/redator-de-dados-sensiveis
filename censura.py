import io
import re
import zlib
from itertools import groupby

import pdfplumber
import pikepdf
import pytesseract
from PIL import Image, ImageDraw, ImageFont, ImageOps

from campos import inicio_do_valor, separar_rotulo
from detector import ItemSensivel, chave_do_achado, identificar_dados_sensiveis
from layout import MARCADOR_PAGINA, estrutura_do_pdf, palavras_sem_rotulos, sugestao_estrutural
from ocr import (
    IDIOMA,
    PSM_DETECCAO,
    RESOLUCAO_DPI,
    conferir_orcamento_rasterizacao,
    configuracao_tesseract,
    palavras_nativas as _palavras_nativas,
    rasterizar_pagina,
    texto_nativo_permitido,
    verificar_tamanho_pagina,
)
from prazo import chamar_tesseract, verificar as verificar_prazo
from presidio_detector import analisar_texto
from regex_parser import QUEBRA_LINHA, extrair_evidencias
from saude import codigos_cid, intervalos_administrativos


# Margem do retângulo preto (~2 pt), equivalente à anterior de 4 px a 144 DPI.
MARGEM_PX = round(2 * RESOLUCAO_DPI / 72)
# "mascarar" mantém visível só o fim da última palavra do dado.
FRACAO_VISIVEL = 0.25
# Rótulo escrito dentro da tarja quando o dado foi removido por completo.
# Tamanho fixo: garante que o OCR consiga ler o rótulo em qualquer documento.
ESPACO_ROTULO = 2
TAMANHO_ROTULO = 18


class CensuraNaoVerificadaError(ValueError):
    """Um item selecionado não pôde ser localizado nem verificado na saída."""


def _normalizar(texto: str) -> str:
    return re.sub(r"\W", "", texto, flags=re.UNICODE).casefold()


def _formatos(valor: str) -> set[str]:
    if any(caractere.isalpha() for caractere in valor):
        return {valor}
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


def _confirmar_selecao_com_rotulo(
    texto: str, dado: str, tipo: str, itens: list[ItemSensivel]
) -> ItemSensivel | None:
    """Reconfirma uma seleção antiga que ainda inclui o rótulo do campo."""
    candidatos = []
    for item in itens:
        if tipo and item.tipo != tipo:
            continue
        if not item.rotulo or item.inicio is None or item.fim is None:
            continue
        inicio = item.fim - len(dado)
        if (
            0 <= inicio < item.inicio
            and texto[inicio:item.fim].split() == dado.split()
            and inicio_do_valor(texto, inicio) == item.inicio
        ):
            candidatos.append(item)
    if len(candidatos) > 1:
        raise CensuraNaoVerificadaError("Seleção ambígua após remover o rótulo repetido.")
    return candidatos[0] if candidatos else None


def _alvos_selecionados(
    texto: str, itens: list[dict]
) -> tuple[list[set[str]], set[str], list[str], list[str]]:
    """Converte a escolha do cliente em alvos de censura.

    Item confirmado por regex/Presidio entra com todos os formatos do valor.
    Sugestão da IA (não confirmada) só entra se o literal existir no texto:
    quem revisou e marcou foi o cliente. Se não se encaixa em nenhum dos
    dois casos, a censura falha fechada antes de alterar o arquivo.
    """
    relatorio = identificar_dados_sensiveis(
        texto, extrair_evidencias(texto), analisar_texto(texto)
    )
    confirmados = {chave_do_achado(item.tipo, item.dado): item for item in relatorio.itens}

    alvos: list[set[str]] = []
    literais: set[str] = set()
    modos: list[str] = []
    tipos: list[str] = []
    estrutura = estrutura_do_pdf(texto)
    administrativos = intervalos_administrativos(texto)
    for selecao in itens:
        modo = selecao.get("modo", "remover")
        tipo = selecao.get("tipo", "")
        literal = selecao["dado"]
        if administrativos and any(
            m.start() < fim and inicio < m.end()
            for m in re.finditer(r"(?<!\w)" + re.escape(literal) + r"(?!\w)", texto, re.IGNORECASE)
            for inicio, fim in administrativos
        ):
            raise CensuraNaoVerificadaError("A seleção inclui prazo de afastamento ou aptidão para o trabalho.")
        item = confirmados.get(chave_do_achado(tipo, literal))
        if item is None:
            item = _confirmar_selecao_com_rotulo(texto, literal, tipo, relatorio.itens)
        if item is not None:
            candidatos = {item.dado}
            if item.original:
                candidatos.add(item.original)
            if item.tipo == "SAUDE":
                literais.add(_normalizar(item.dado))
                literais.update(_normalizar(codigo) for codigo in codigos_cid(item.dado))
        elif any(
            not sugestao_estrutural(texto, m.start(), m.end(), tipo, estrutura)
            for m in re.finditer(re.escape(literal), texto)
        ):
            candidatos = {literal}
            literais.add(_normalizar(literal))
        else:
            raise CensuraNaoVerificadaError(
                "Um item selecionado não pôde ser localizado no arquivo."
            )
        alternativas = _variantes(candidatos)
        if any(_ocorrencias(texto[a:b], alternativas) for a, b in administrativos):
            raise CensuraNaoVerificadaError("A seleção coincide com prazo de afastamento ou aptidão.")
        alvos.append(alternativas)
        modos.append(modo)
        tipos.append(tipo)
    return alvos, literais, modos, tipos


def _palavras_ocr(imagem: Image.Image) -> list[dict]:
    dados = chamar_tesseract(
        pytesseract.image_to_data,
        imagem,
        lang=IDIOMA,
        config=configuracao_tesseract(PSM_DETECCAO),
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
    texto = chamar_tesseract(
        pytesseract.image_to_string,
        imagem,
        lang=IDIOMA,
        config=configuracao_tesseract(PSM_DETECCAO),
    )
    if _sobrou(texto, alvos, literais):
        raise CensuraNaoVerificadaError(
            "A verificação final ainda encontrou dados sensíveis."
        )


def _pagina_em_branco(imagem: Image.Image) -> bool:
    """Página sem tinta não pode esconder dado algum, mesmo sem OCR."""
    return ImageOps.grayscale(imagem).getextrema()[0] >= 250


def _textos_por_pagina(texto: str) -> dict[int, str]:
    """Separa o texto extraído pelos marcadores `[Página N]` do OCR."""
    marcadores = list(MARCADOR_PAGINA.finditer(texto))
    paginas = {}
    for indice, marcador in enumerate(marcadores):
        fim = (
            marcadores[indice + 1].start()
            if indice + 1 < len(marcadores)
            else len(texto)
        )
        paginas[int(marcador.group(1))] = texto[marcador.end():fim]
    return paginas


def _linhas_das_palavras(palavras: list[dict]) -> str:
    """Reconstrói as linhas lidas, para contar como o OCR as enxergou."""
    linhas: dict[tuple, list[str]] = {}
    for palavra in palavras:
        linhas.setdefault(palavra["linha"], []).append(palavra["texto"])
    return "\n".join(" ".join(textos) for textos in linhas.values())


def _ocorrencias(texto: str, alternativas) -> int:
    """Maior número de ocorrências completas de uma variante do alvo.

    Linhas são contadas separadamente: um trecho partido só conta quando todos
    os segmentos aparecem. Variantes do mesmo valor nunca são somadas, para
    que a forma crua e a formatada não infligem a exigência de caixas.
    """
    linhas = []
    for linha in re.split(QUEBRA_LINHA, texto):
        separado = separar_rotulo(linha)
        linhas.append((separado[1] if separado else linha).split())
    melhor = 0
    for alternativa in alternativas:
        segmentos = [
            parte for parte in re.split(QUEBRA_LINHA, alternativa) if parte.strip()
        ]
        if not segmentos:
            continue
        contagens = [
            sum(1 for linha in linhas for _ in _intervalos_de_linha(linha, segmento))
            for segmento in segmentos
        ]
        melhor = max(melhor, min(contagens))
    return melhor


def _segmentos_por_ocorrencia(alternativas) -> int:
    """Quantas caixas uma ocorrência ocupa quando a quebra divide linhas."""
    return max(
        1,
        max(
            (
                len([p for p in re.split(QUEBRA_LINHA, a) if p.strip()])
                for a in alternativas
            ),
            default=1,
        ),
    )


def _exigir_ocorrencias_com_caixa(
    numero_pagina: int,
    fontes: list[str],
    alvos: list[set[str]],
    caixas_alvos: list[list[tuple[int, int, int, int]]],
) -> None:
    """Falha fechado quando a página mostra mais ocorrências do que caixas."""
    for numero, alternativas in enumerate(alvos):
        por_ocorrencia = _segmentos_por_ocorrencia(alternativas)
        vistas = max(
            (_ocorrencias(fonte, alternativas) for fonte in fontes), default=0
        )
        if vistas * por_ocorrencia > len(caixas_alvos[numero]):
            raise CensuraNaoVerificadaError(
                f"Página {numero_pagina}: há ocorrências do item selecionado "
                "sem caixa correspondente."
            )


def _intervalos_de_linha(palavras: list[str], trecho: str):
    """Localiza palavras completas, com a mesma regra na contagem e na tarja."""
    normalizado = _normalizar(trecho)
    if not normalizado:
        return

    # Um sinal final pode fazer parte do valor, como em A+ ou O-.
    sinal = trecho[-1] if trecho[-1] in "+-" else ""
    normalizadas = [_normalizar(palavra) for palavra in palavras]
    for inicio, primeira in enumerate(normalizadas):
        if not primeira:
            continue
        acumulado = ""
        for fim in range(inicio, len(palavras)):
            acumulado += normalizadas[fim]
            if acumulado == normalizado:
                if not sinal or palavras[fim].endswith(sinal):
                    yield inicio, fim + 1
                elif fim + 1 < len(palavras) and palavras[fim + 1] == sinal:
                    yield inicio, fim + 2
                break
            if not normalizado.startswith(acumulado):
                break


def _caixas_de_linha(
    palavras: list[dict], trecho: str
) -> list[tuple[int, int, int, int]]:
    """Caixas de um trecho que cabe em uma única linha do OCR."""
    caixas = []
    for _, grupo in groupby(palavras, key=lambda p: p["linha"]):
        linha = list(grupo)
        for inicio, fim in _intervalos_de_linha([p["texto"] for p in linha], trecho):
            selecionadas = linha[inicio:fim]
            caixas.append((
                min(p["x"] for p in selecionadas),
                min(p["y"] for p in selecionadas),
                max(p["x"] + p["largura"] for p in selecionadas),
                max(p["y"] + p["altura"] for p in selecionadas),
            ))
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


def _caixas_de_variantes(palavras, alternativas):
    """Uma caixa por região física, mesmo quando várias leituras a encontram."""
    caixas = []
    for alternativa in sorted(alternativas):
        for x, y, direita, baixo in _caixas_correspondentes(palavras, alternativa):
            area = (direita - x) * (baixo - y)
            if area <= 0:
                continue
            for i, (a, b, c, d) in enumerate(caixas):
                largura = max(0, min(direita, c) - max(x, a))
                altura = max(0, min(baixo, d) - max(y, b))
                if largura * altura >= 0.8 * min(area, (c - a) * (d - b)):
                    caixas[i] = min(a, x), min(b, y), max(c, direita), max(d, baixo)
                    break
            else:
                caixas.append((x, y, direita, baixo))
    return caixas


def localizar_achado(item: dict, posicoes_paginas: dict) -> list[dict]:
    """Expõe somente retângulos, em frações das dimensões da página original."""
    alternativas = _variantes({item["dado"], item.get("original") or ""})
    caixas = []
    for pagina, posicoes in posicoes_paginas.items():
        verificar_prazo()
        largura, altura = posicoes["largura"], posicoes["altura"]
        for x, y, direita, baixo in _caixas_de_variantes(posicoes["palavras"], alternativas):
            x, y = max(0, x), max(0, y)
            direita, baixo = min(largura, direita), min(altura, baixo)
            if x < direita and y < baixo:
                caixas.append({
                    "pagina": pagina, "x": x / largura, "y": y / altura,
                    "largura": (direita - x) / largura, "altura": (baixo - y) / altura,
                })
    return sorted(caixas, key=lambda caixa: (caixa["pagina"], caixa["y"], caixa["x"]))


# Rótulos genéricos: nunca nomeiam a condição ou o produto encontrados.
_ROTULOS_TIPO = {
    "CPF": "aqui havia um CPF",
    "CNPJ": "aqui havia um CNPJ",
    "RG": "aqui havia um RG",
    "E-mail": "aqui havia um e-mail",
    "Telefone": "aqui havia um telefone",
    "TELEFONE": "aqui havia um telefone",
    "Data de nascimento": "aqui havia uma data de nascimento",
    "DATA_NASCIMENTO": "aqui havia uma data de nascimento",
    "Número de ofício": "aqui havia um número de ofício",
    "Cartão de crédito": "aqui havia um cartão de crédito",
    "Agência bancária": "aqui havia uma agência bancária",
    "Conta bancária": "aqui havia uma conta bancária",
    "Chave PIX": "aqui havia uma chave PIX",
    "NOME_PESSOA": "aqui havia um nome",
    "ENDERECO": "aqui havia um endereço",
    "SAUDE": "aqui havia um dado de saúde",
    "RELIGIAO": "aqui havia uma religião",
    "POLITICA": "aqui havia uma opinião política",
    "SINDICATO": "aqui havia uma filiação sindical",
    "SEXUALIDADE": "aqui havia um dado sobre vida sexual",
    "ORIENTACAO_SEXUAL": "aqui havia uma orientação sexual",
    "PLANEJAMENTO_FAMILIAR": "aqui havia um dado de planejamento familiar",
    "GENETICO_BIOMETRICO": "aqui havia um dado genético ou biométrico",
    "ETNIA_RACA": "aqui havia uma origem étnica ou racial",
    "FILIACAO": "aqui havia uma filiação",
    "MENOR_IDADE": "aqui havia uma menoridade",
    "SEXO": "aqui havia o sexo",
    "REGISTRO_PROFISSIONAL": "aqui havia um registro profissional",
    "PLANO_SAUDE": "aqui havia um plano de saúde",
    "ESTADO_CIVIL": "aqui havia o estado civil",
}
_ROTULOS = {chave.casefold(): valor for chave, valor in _ROTULOS_TIPO.items()}
_FONTES_ROTULO = (
    "DejaVuSans.ttf",
    "arial.ttf",
    r"C:\Windows\Fonts\arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
)


def _rotulo_de(tipo: str) -> str:
    """Texto curto que diz o tipo removido, sem revelar o valor."""
    return _ROTULOS.get((tipo or "").strip().casefold(), "aqui havia um dado sensível")


def _fonte_rotulo(tamanho: int):
    for nome in _FONTES_ROTULO:
        try:
            return ImageFont.truetype(nome, tamanho)
        except OSError:
            continue
    return ImageFont.load_default()


def _caixa_texto(desenho, texto: str, fonte) -> tuple[int, int, tuple[int, ...]]:
    try:
        bbox = desenho.textbbox((0, 0), texto, font=fonte)
    except AttributeError:  # Pillow antigo
        largura, altura = desenho.textsize(texto, font=fonte)
        bbox = (0, 0, largura, altura)
    return bbox[2] - bbox[0], bbox[3] - bbox[1], bbox


def _quebrar_rotulo(desenho, texto: str, fonte, largura: int) -> list[str]:
    """Distribui as palavras do rótulo em linhas que caibam na tarja."""
    linhas: list[str] = []
    atual = ""
    for palavra in texto.split():
        candidata = f"{atual} {palavra}".strip()
        if atual and _caixa_texto(desenho, candidata, fonte)[0] > largura:
            linhas.append(atual)
            atual = palavra
        else:
            atual = candidata
    if atual:
        linhas.append(atual)
    return linhas


def _escrever_rotulo(
    desenho: ImageDraw.ImageDraw,
    caixa: tuple[int, int, int, int],
    tipo: str,
    margem: int,
) -> None:
    """Escreve o rótulo dentro da tarja, com altura mínima legível."""
    esquerda, topo, direita, baixo = caixa
    largura = direita - esquerda - 2 * ESPACO_ROTULO
    if largura <= 0:
        return

    texto = _rotulo_de(tipo)
    fonte = _fonte_rotulo(TAMANHO_ROTULO)
    linhas = _quebrar_rotulo(desenho, texto, fonte, largura)
    if any(_caixa_texto(desenho, linha, fonte)[0] > largura for linha in linhas):
        return

    # O espaçamento entre linhas evita que ascendentes e descendentes se toquem.
    altura_linha = round(_caixa_texto(desenho, "Ag", fonte)[1] * 1.3)
    altura_texto = altura_linha * len(linhas)
    # A tarja cresce só o necessário para todas as linhas ficarem legíveis.
    extra = max(0, (altura_texto + 2 * ESPACO_ROTULO - (baixo - topo)) // 2)
    desenho.rectangle(
        (
            esquerda - margem,
            topo - margem - extra,
            direita + margem,
            baixo + margem + extra,
        ),
        fill="black",
    )
    y = topo - extra + ESPACO_ROTULO
    for linha in linhas:
        largura_linha, _, bbox = _caixa_texto(desenho, linha, fonte)
        x = esquerda + (largura - largura_linha) // 2 - bbox[0]
        desenho.text((x, y - bbox[1]), linha, font=fonte, fill="white")
        y += altura_linha


def _cobrir_caixa(
    desenho: ImageDraw.ImageDraw,
    caixa: tuple[int, int, int, int],
    modo: str,
    margem: int,
) -> None:
    """Cobre a caixa; em 'mascarar', deixa o fim da última palavra visível."""
    esquerda, topo, direita, baixo = caixa
    if modo == "mascarar":
        largura = direita - esquerda
        visivel = round(largura * FRACAO_VISIVEL)
        if 0 < visivel < largura:
            desenho.rectangle(
                (
                    esquerda - margem,
                    topo - margem,
                    direita - visivel,
                    baixo + margem,
                ),
                fill="black",
            )
            return
    # Nível desconhecido também cai na remoção completa (fail-safe).
    desenho.rectangle(
        (
            esquerda - margem,
            topo - margem,
            direita + margem,
            baixo + margem,
        ),
        fill="black",
    )


def _cobrir_grupo(
    desenho: ImageDraw.ImageDraw,
    caixas: list[tuple[int, int, int, int]],
    modo: str,
    margem: int,
    tipo: str = "",
) -> None:
    """Em 'mascarar', só a última caixa guarda a direita visível.

    Na remoção completa, a maior caixa recebe o rótulo do tipo de dado.
    """
    if not caixas:
        return
    if modo == "mascarar":
        final = max(caixas, key=lambda caixa: (caixa[1], caixa[0]))
        for caixa in caixas:
            _cobrir_caixa(
                desenho,
                caixa,
                "mascarar" if caixa == final else "remover",
                margem,
            )
        return
    for caixa in caixas:
        _cobrir_caixa(desenho, caixa, modo, margem)
    maior = max(
        caixas,
        key=lambda caixa: (caixa[2] - caixa[0]) * (caixa[3] - caixa[1]),
    )
    _escrever_rotulo(desenho, maior, tipo, margem)


def censurar_imagem(conteudo: bytes, texto: str, itens: list[dict], *, palavras_analise=()) -> bytes:
    """Censura a imagem só onde havia item selecionado pelo cliente."""
    alvos, literais, modos, tipos = _alvos_selecionados(texto, itens)
    if not alvos:
        raise CensuraNaoVerificadaError(
            "Nenhum dado selecionado para censurar."
        )

    with Image.open(io.BytesIO(conteudo)) as aberta:
        imagem = ImageOps.exif_transpose(aberta).convert("RGB")
        palavras_ocr = palavras_sem_rotulos(_palavras_ocr(imagem))
        palavras = palavras_ocr + list(palavras_analise)
        caixas_alvos = [_caixas_de_variantes(palavras, alternativas) for alternativas in alvos]
        _exigir_ocorrencias_com_caixa(
            1, [texto, _linhas_das_palavras(palavras_ocr)], alvos, caixas_alvos,
        )
        desenho = ImageDraw.Draw(imagem)
        for numero, caixas in enumerate(caixas_alvos):
            if not caixas:
                raise CensuraNaoVerificadaError(
                    "Um dado confirmado não pôde ser localizado na imagem."
                )
            _cobrir_grupo(desenho, caixas, modos[numero], 3, tipos[numero])
        _verificar_raster(imagem, alvos, literais)

        saida = io.BytesIO()
        imagem.save(saida, format="PNG")
        return saida.getvalue()


def _remover_chaves(dicionario, chaves: tuple[str, ...]) -> None:
    for chave in chaves:
        if chave in dicionario:
            del dicionario[chave]


# Chaves que só existem para carregar arquivo associado ao documento.
_CHAVES_ANEXO = ("/AF", "/Names", "/EmbeddedFiles")
_TIPOS_ANEXO = (pikepdf.Name("/Filespec"), pikepdf.Name("/EmbeddedFile"))


def _e_arquivo_associado(objeto) -> bool:
    """Objeto que é (ou guarda) arquivo embutido: filespec ou fluxo `EF`."""
    if not isinstance(objeto, (pikepdf.Dictionary, pikepdf.Stream)):
        return False
    return objeto.get("/Type") in _TIPOS_ANEXO or "/EF" in objeto


def _remover_anexos(objeto, visitados: set[tuple[int, int]]) -> None:
    """Varre o grafo de objetos removendo anexo e toda referência a ele.

    Catálogo, páginas e qualquer objeto alcançável passam por aqui; ciclo
    é cortado por `visitados`. O que ficar sem referência não é gravado
    pelo pikepdf na saída.
    """
    if isinstance(objeto, pikepdf.Array):
        for indice in range(len(objeto) - 1, -1, -1):
            item = objeto[indice]
            if _e_arquivo_associado(item):
                del objeto[indice]
            else:
                _remover_anexos(item, visitados)
        return
    if not isinstance(objeto, (pikepdf.Dictionary, pikepdf.Stream)):
        return
    gen = tuple(objeto.objgen)
    if gen != (0, 0):
        if gen in visitados:
            return
        visitados.add(gen)
    for chave in list(objeto.keys()):
        if chave in _CHAVES_ANEXO:
            del objeto[chave]
            continue
        valor = objeto[chave]
        if _e_arquivo_associado(valor):
            del objeto[chave]
            continue
        _remover_anexos(valor, visitados)


def _exigir_sem_anexo(conteudo: bytes) -> None:
    """Pós-verificação: saída com arquivo associado não é devolvida.

    Reabre o arquivo gravado e anda pelo grafo a partir do catálogo;qualquer `/AF`, árvore de nomes de anexos, filespec ou fluxo `EF`
    alcançável barra a entrega com falha fechada.
    """
    with pikepdf.open(io.BytesIO(conteudo)) as pdf:
        achados: list[str] = []
        visitados: set[tuple[int, int]] = set()

        def andar(objeto, caminho: str) -> None:
            if isinstance(objeto, pikepdf.Array):
                for indice, item in enumerate(objeto):
                    andar(item, f"{caminho}[{indice}]")
                return
            if not isinstance(objeto, (pikepdf.Dictionary, pikepdf.Stream)):
                return
            gen = tuple(objeto.objgen)
            if gen != (0, 0):
                if gen in visitados:
                    return
                visitados.add(gen)
            tipo = objeto.get("/Type")
            if tipo in _TIPOS_ANEXO:
                achados.append(f"{caminho} {tipo}")
            if "/EF" in objeto:
                achados.append(f"{caminho}/EF")
            for chave in objeto.keys():
                if chave in _CHAVES_ANEXO:
                    achados.append(f"{caminho}/{chave}")
                andar(objeto[chave], f"{caminho}/{chave}")

        andar(pdf.Root, "")
    if achados:
        raise CensuraNaoVerificadaError(
            "A verificação final encontrou arquivo associado na saída."
        )


def _limpar_pdf(saida: pikepdf.Pdf) -> None:
    """Remove objetos que podem guardar dados fora do conteúdo visível.

    Vale para o documento inteiro e para cada página copiada sem alvo:
    metadata, XMP, anexos/nomes, anotações, formulários e ações automáticas.
    Anexos associados (`/AF`, filespecs, fluxos embutidos) são varridos
    recursivamente no grafo inteiro. Páginas rasterizadas já nascem vazias
    em `_inserir_raster`.
    """
    for chave in list(saida.docinfo.keys()):
        del saida.docinfo[chave]
    _remover_chaves(
        saida.Root,
        (
            "/Names",         # anexos e JavaScript embutido
            "/AcroForm",      # campos de formulário, inclusive ocultos
            "/OpenAction",
            "/AA",
            "/Outlines",      # títulos de marcadores podem conter dados
            "/Metadata",      # XMP
            "/Dests",
            "/JavaScript",
        ),
    )
    for pagina in saida.pages:
        _remover_chaves(
            pagina.obj,
            ("/Annots", "/AA", "/Metadata"),
        )
    _remover_anexos(saida.Root, set())


def limpar_pdf(conteudo: bytes) -> bytes:
    """Cópia higienizada para quando nenhum item precisa ser censurado."""
    with (
        pikepdf.open(io.BytesIO(conteudo)) as origem,
        pikepdf.new() as saida,
    ):
        for pagina in origem.pages:
            saida.pages.append(pagina)
        _limpar_pdf(saida)
        buffer = io.BytesIO()
        saida.save(buffer, compress_streams=True)
        saida_bytes = buffer.getvalue()
    _exigir_sem_anexo(saida_bytes)
    return saida_bytes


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


def censurar_pdf(conteudo: bytes, texto: str, itens: list[dict], *, posicoes_paginas=None) -> bytes:
    """Censura o PDF rasterizando só as páginas com item selecionado.

    Página sem item selecionado é copiada preservando o texto. A saída é
    montada do zero com pikepdf. O texto nativo entra como caixa e evidência
    apenas com `PDF_TEXTO_NATIVO=1`; por padrão a página é provada pelo OCR.
    """
    nativo_permitido = texto_nativo_permitido()
    alvos, literais, modos, tipos = _alvos_selecionados(texto, itens)
    if not alvos:
        raise CensuraNaoVerificadaError(
            "Nenhum dado selecionado para censurar."
        )
    textos_por_pagina = _textos_por_pagina(texto)

    with (
        pdfplumber.open(io.BytesIO(conteudo)) as origem_pdf,
        pikepdf.open(io.BytesIO(conteudo)) as origem,
        pikepdf.new() as saida,
    ):
        encontrados = [False] * len(alvos)
        textos_verificacao = []
        # Mesmo orçamento de extrair_texto: rejeita com geometria só, antes
        # de rasterizar/OCR qualquer página desta via também.
        conferir_orcamento_rasterizacao(origem_pdf.pages)

        for indice, pagina in enumerate(origem_pdf.pages):
            verificar_prazo()
            verificar_tamanho_pagina(pagina, indice + 1)
            imagem = rasterizar_pagina(pagina).convert("RGB")
            # C1: sem opt-in, a página é tratada como imagem e o nativo não
            # entra nem como caixa, nem como fonte de verificação.
            texto_nativo = (pagina.extract_text() or "") if nativo_permitido else ""
            palavras_nativas = _palavras_nativas(pagina) if nativo_permitido else []
            palavras_ocr = _palavras_ocr(imagem)
            valores_ocr = palavras_sem_rotulos(palavras_ocr)
            palavras = palavras_sem_rotulos(palavras_nativas) + valores_ocr
            if posicoes_paginas and indice in posicoes_paginas:
                palavras += posicoes_paginas[indice]["palavras"]
            caixas_alvos = []
            pagina_marcada = False
            for numero, alternativas in enumerate(alvos):
                caixas = _caixas_de_variantes(palavras, alternativas)
                caixas_alvos.append(caixas)
                if caixas:
                    encontrados[numero] = True
                    pagina_marcada = True

            # O texto extraído, o nativo e as palavras do OCR são fontes
            # independentes: se alguma vir mais ocorrências do que caixas,
            # a página copiada estaria deixando dado intacto na saída.
            _exigir_ocorrencias_com_caixa(
                indice + 1,
                [
                    textos_por_pagina.get(indice + 1, ""),
                    texto_nativo,
                    _linhas_das_palavras(valores_ocr),
                ],
                alvos,
                caixas_alvos,
            )

            if not pagina_marcada:
                # Página sem alvo: cópia direta, com o texto original intacto.
                # O texto nativo é exato, mas páginas escaneadas só são provadas
                # pelo OCR. Sem nenhuma palavra lida numa página com tinta, não há
                # como afirmar que ela está limpa: falha fechada, sem devolver
                # o arquivo.
                if (
                    pagina.images
                    and not palavras_ocr
                    and not _pagina_em_branco(imagem)
                ):
                    raise CensuraNaoVerificadaError(
                        "Uma página escaneada não pôde ser verificada."
                    )
                texto_pagina = "\n".join(
                    [texto_nativo, _linhas_das_palavras(palavras_ocr)]
                )
                if pagina.images:
                    texto_pagina += "\n" + chamar_tesseract(
                        pytesseract.image_to_string,
                        imagem,
                        lang=IDIOMA,
                        config=configuracao_tesseract(PSM_DETECCAO),
                    )
                textos_verificacao.append(texto_pagina)
                saida.pages.append(origem.pages[indice])
                continue

            desenho = ImageDraw.Draw(imagem)
            for numero, caixas in enumerate(caixas_alvos):
                _cobrir_grupo(
                    desenho, caixas, modos[numero], MARGEM_PX, tipos[numero]
                )
            textos_verificacao.append(
                chamar_tesseract(
                    pytesseract.image_to_string,
                    imagem,
                    lang=IDIOMA,
                    config=configuracao_tesseract(PSM_DETECCAO),
                )
            )
            _inserir_raster(saida, imagem)

        if not all(encontrados):
            raise CensuraNaoVerificadaError(
                "Um item selecionado não pôde ser localizado no PDF."
            )
        # Cada página de saída é verificada isoladamente. Um alvo que sobrou
        # em qualquer página barra o arquivo inteiro e nomeia a página.
        for numero, texto_verificado in enumerate(textos_verificacao, start=1):
            if _sobrou(texto_verificado, alvos, literais):
                raise CensuraNaoVerificadaError(
                    f"Página {numero}: a verificação final ainda encontrou "
                    "dados sensíveis."
                )

        _limpar_pdf(saida)
        buffer = io.BytesIO()
        saida.save(buffer, compress_streams=True)
        saida_bytes = buffer.getvalue()
    _exigir_sem_anexo(saida_bytes)
    return saida_bytes
