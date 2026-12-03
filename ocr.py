"""Extração de texto de documentos e OCR para PDFs digitalizados/imagens."""
import json
import os
import threading
from functools import lru_cache
from pathlib import Path
from prazo import (
    TESSERACT_TIMEOUT,
    chamar_tesseract,
    verificar as verificar_prazo,
)
from layout import (
    linhas_de,
    mesclar_palavras,
    palavras_de_dados,
    palavras_de_valores,
    palavras_sem_rotulos,
    texto_de_linhas,
)
# C2: arquivo versionado com os parâmetros do OCR. É o único lugar onde
# idioma, DPI alvo, timeout por página e pré-processamento são definidos;
# mudar um deles é mudar este arquivo, com diff revisável no git.
CAMINHO_CONFIGURACAO = Path(__file__).with_name("config") / "ocr.json"


@lru_cache(maxsize=1)
def carregar_configuracao() -> dict:
    """Lê os parâmetros versionados uma vez por processo."""
    if not CAMINHO_CONFIGURACAO.is_file():
        raise RuntimeError(
            "Não encontrei config/ocr.json com os parâmetros do OCR."
        )
    return json.loads(CAMINHO_CONFIGURACAO.read_text(encoding="utf-8"))


_CONFIGURACAO = carregar_configuracao()
# Idioma do Tesseract, DPI de rasterização e prazo por página.
IDIOMA = _CONFIGURACAO["idioma"]
RESOLUCAO_DPI = int(_CONFIGURACAO["dpi_alvo"])
TIMEOUT_PAGINA = float(_CONFIGURACAO["timeout_pagina_s"])
# Passe de segmentação usado para caixas e verificação; os candidatos são
# as tentativas do modo de extração, escolhidas por confiança média.
OEM = int(_CONFIGURACAO["oem"])
PSM_DETECCAO = int(_CONFIGURACAO["psm_deteccao"])
PSM_CANDIDATOS = tuple(int(psm) for psm in _CONFIGURACAO["psm_candidatos"])
PREPROCESSAMENTO = dict(_CONFIGURACAO["preprocessamento"])
# Derivados para quem só precisa do valor (ocr_posicoes, censura).
BORDA = int(PREPROCESSAMENTO["borda_px"])
LADO_MINIMO = int(PREPROCESSAMENTO["lado_minimo_px"])
ESCALA_MAXIMA = float(PREPROCESSAMENTO["escala_maxima"])

# Teto de páginas rasterizadas por PDF (evita OCR em documentos gigantes).
MAX_PAGINAS_OCR = max(1, int(os.getenv("MAX_PAGINAS_OCR", "50")))

# Teto de pixels RASTERIZADOS por página, não de pontos: uma página de
# 3464x3464 pt passaria no teto antigo e viraria ~208 Mpx a 300 DPI.
MAX_PIXELS_PAGINA = max(
    1, int(os.getenv("MAX_PIXELS_PAGINA", str(3000 * 4000)))
)
# Orçamento AGREGADO de rasterização do documento inteiro: a soma dos pixels
# de todas as páginas. Cada página pode passar no teto individual e o PDF
# ainda assim pedir centenas de Mpx no total; o orçamento barre o arquivo
# com só geometria, antes do primeiro `to_image` e do primeiro OCR.
# Dimensionado pelo benchmark de RAM/tempo (STUDY_NOTES): raster+OCR rende
# ~9 Mpx/s, então 400 Mpx gastam ~45 s do prazo de 60 s e sobra margem para
# a detecção. O pior caso antes deste teto (50 páginas × 12 Mpx = 600 Mpx)
# é rejeitado de imediato, sem ocupar slot nem CPU.
MAX_PIXELS_DOCUMENTO = max(
    1, int(os.getenv("MAX_PIXELS_DOCUMENTO", str(400 * 1_000_000)))
)
# spaCy falha acima de 1 M de caracteres (E088). Ficamos abaixo disso para
# que texto/PDF OCR nunca vire 500 no Presidio nem chegue inteiro à IA.
MAX_CARACTERES_TEXTO = max(
    1, int(os.getenv("MAX_CARACTERES_TEXTO", "900000"))
)


def configuracao_tesseract(psm: int) -> str:
    """Flags do Tesseract montadas a partir do arquivo versionado."""
    return f"--oem {OEM} --psm {psm}"


class TextoGrandeDemaisError(ValueError):
    """Texto acima do teto processável pelo Presidio/spaCy."""


class OrcamentoRasterExcedidoError(ValueError):
    """Documento acima do orçamento agregado de rasterização."""


def verificar_tamanho_texto(texto: str) -> None:
    """Barra texto grande antes do NLP; a mensagem não inclui conteúdo."""
    tamanho = len(texto)
    if tamanho > MAX_CARACTERES_TEXTO:
        raise TextoGrandeDemaisError(
            f"Texto com {tamanho} caracteres excede o limite de "
            f"{MAX_CARACTERES_TEXTO}."
        )


def pixels_rasterizados(pagina) -> int:
    """Pixels que `to_image(resolution=RESOLUCAO_DPI)` vai produzir."""
    largura = float(pagina.width or 0)
    altura = float(pagina.height or 0)
    fator = RESOLUCAO_DPI / 72
    return int(largura * altura * fator * fator)


def verificar_tamanho_pagina(pagina, numero: int) -> None:
    """Rejeita a página antes de rasterizar, quando ela estoura o teto."""
    pixels = pixels_rasterizados(pagina)
    if pixels > MAX_PIXELS_PAGINA:
        raise ValueError(
            f"Página {numero} tem {pixels} pixels rasterizados; "
            f"o máximo é {MAX_PIXELS_PAGINA}."
        )


def conferir_orcamento_rasterizacao(paginas) -> None:
    """Soma os pixels de todas as páginas e barra antes do primeiro raster.

    Só lê geometria (largura/altura): nenhum `to_image` roda aqui. O teto
    individual de cada página vem primeiro para nomear a página culpada;
    depois a soma é comparada ao orçamento do documento inteiro.
    """
    total = 0
    for numero, pagina in enumerate(paginas, start=1):
        verificar_tamanho_pagina(pagina, numero)
        total += pixels_rasterizados(pagina)
    if total > MAX_PIXELS_DOCUMENTO:
        raise OrcamentoRasterExcedidoError(
            f"PDF soma {total} pixels rasterizados; "
            f"o orçamento é {MAX_PIXELS_DOCUMENTO}."
        )


# O pdfium (pypdfium2) não é thread-safe: com OCR_CONCORRENCIA=2 duas
# requisições podem abrir/renderizar páginas ao mesmo tempo e corromper a
# memória do processo (double free/segfault reproduzido no benchmark do
# item 4). A trava cobre só a chamada ao pdfium; o OCR roda no subprocesso
# do Tesseract e a detecção em Python seguem em paralelo.
_trava_rasterizacao = threading.Lock()


def rasterizar_pagina(pagina):
    """Rasteriza a página sob a trava do pdfium e devolve a PIL Image."""
    with _trava_rasterizacao:
        return pagina.to_image(resolution=RESOLUCAO_DPI).original


def palavras_nativas(pagina, resolucao=RESOLUCAO_DPI):
    """Converte as palavras da camada de texto para a escala do raster."""
    fator = resolucao / 72
    palavras = []
    for item in pagina.extract_words():
        texto = (item.get("text") or "").strip()
        if texto:
            palavras.append({
                "texto": texto,
                "x": round(float(item["x0"]) * fator),
                "y": round(float(item["top"]) * fator),
                "largura": round((float(item["x1"]) - float(item["x0"])) * fator),
                "altura": round((float(item["bottom"]) - float(item["top"])) * fator),
                "linha": ("nativo", round(float(item["top"]), 1)),
            })
    return palavras


def _preparar_imagem(imagem):
    """Corrige orientação EXIF e melhora tamanho/contraste.

    Todos os valores vêm de `PREPROCESSAMENTO`, que é lido do arquivo
    versionado: a mesma imagem prepara do mesmo jeito em qualquer execução.
    """
    from PIL import Image, ImageEnhance, ImageOps

    config = PREPROCESSAMENTO
    imagem = ImageOps.exif_transpose(imagem)
    imagem = ImageOps.grayscale(imagem)

    # Fotos pequenas costumam perder detalhes de caracteres como 1 e 4.
    largura, altura = imagem.size
    lado_minimo = int(config["lado_minimo_px"])
    if max(largura, altura) < lado_minimo:
        escala = min(
            float(config["escala_maxima"]), lado_minimo / max(largura, altura)
        )
        imagem = imagem.resize(
            (round(largura * escala), round(altura * escala)), Image.Resampling.LANCZOS
        )

    imagem = ImageOps.autocontrast(imagem, cutoff=config["corte_autocontrast"])
    imagem = ImageEnhance.Sharpness(imagem).enhance(config["nitidez"])
    # Uma borda clara ajuda quando o documento foi fotografado ou recortado rente.
    return ImageOps.expand(imagem, border=int(config["borda_px"]), fill="white")


EXTENSOES_TEXTO = {".txt", ".csv", ".json", ".log", ".py"}
EXTENSOES_IMAGEM = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}

def decodificar_texto(conteudo: bytes) -> str | None:
    """Tenta UTF-8 (com BOM) e depois cp1252, sem descartar caracteres."""
    for codificacao in ("utf-8-sig", "cp1252"):
        try:
            return conteudo.decode(codificacao)
        except UnicodeDecodeError:
            continue
    return None


def texto_nativo_permitido() -> bool:
    """C1: o texto nativo do PDF só entra quando a regra explícita habilita.

    O padrão é desligado: todo PDF é lido como imagem de página. A configuração
    é lida a cada chamada para que um opt-in do operador valha na requisição
    seguinte, sem reinício do processo.
    """
    return os.getenv("PDF_TEXTO_NATIVO", "0") == "1"


def _ocr_imagem(imagem, idioma=None, palavras_ocr=None):
    """Executa Tesseract. TESSERACT_CMD pode apontar para tesseract.exe no Windows.

    O texto é derivado do próprio `image_to_data` (metade das chamadas do
    Tesseract: 2 por imagem em vez de 4). Cada chamada tem `timeout=` para
    evitar que um documento travado prenda o worker para sempre. Idioma,
    OEM e PSM vêm de config/ocr.json.
    """
    idioma = IDIOMA if idioma is None else idioma
    try:
        import pytesseract
    except ImportError as erro:
        raise RuntimeError(
            "O OCR precisa da biblioteca pytesseract. Instale com: "
            "python -m pip install pytesseract"
        ) from erro

    executavel = os.getenv("TESSERACT_CMD")
    if executavel:
        pytesseract.pytesseract.tesseract_cmd = executavel

    # Cada chamada tem timeout e respeita o prazo total da requisição
    # (TEMPO_TOTAL_OCR), compartilhado por prazo.chamar_tesseract.
    try:
        candidatos = []
        for psm in PSM_CANDIDATOS:
            verificar_prazo()
            dados = chamar_tesseract(
                pytesseract.image_to_data,
                imagem,
                lang=idioma,
                config=configuracao_tesseract(psm),
                output_type=pytesseract.Output.DICT,
            )
            confiancas = [
                float(valor)
                for texto, valor in zip(dados["text"], dados["conf"])
                if (texto or "").strip() and str(valor) not in {"-1", "-1.0"}
            ]
            palavras = palavras_de_dados(dados)
            if palavras:
                score = sum(confiancas) / len(confiancas) if confiancas else 0
                candidatos.append((score, palavras))
        if not candidatos:
            return ""
        candidatos.sort(key=lambda item: item[0], reverse=True)
        extra = candidatos[1][1] if len(candidatos) > 1 else []
        palavras = mesclar_palavras(candidatos[0][1], extra)
        if palavras_ocr is not None:
            palavras_ocr.extend(palavras)
        return texto_de_linhas(linhas_de(palavras)).strip()
    except pytesseract.TesseractNotFoundError as erro:
        raise RuntimeError(
            "Não encontrei o Tesseract OCR. Instale o Tesseract para Windows e "
            "o idioma português (por). Se necessário, defina a variável "
            "TESSERACT_CMD apontando para tesseract.exe."
        ) from erro
    except pytesseract.TesseractError as erro:
        mensagem = str(erro)
        if "timed out" in mensagem.lower():
            raise RuntimeError(
                f"OCR excedeu o prazo de {TESSERACT_TIMEOUT} s por chamada. "
                "Reduza a resolução da imagem ou aumente TESSERACT_TIMEOUT."
            ) from erro
        raise RuntimeError(
            f"Falha no OCR. Confirme se o idioma '{idioma}' está instalado no Tesseract."
        ) from erro


def extrair_texto(caminho, idioma=None, *, posicoes_paginas=None):
    """Lê PDFs como imagens; o texto nativo entra só com regra explícita (C1)."""
    idioma = IDIOMA if idioma is None else idioma
    arquivo = Path(caminho)
    extensao = arquivo.suffix.lower()

    if extensao in EXTENSOES_TEXTO:
        texto = decodificar_texto(arquivo.read_bytes())
        if texto is None:
            raise ValueError("Não foi possível decodificar o arquivo de texto.")
        verificar_tamanho_texto(texto)
        return texto

    if extensao == ".pdf":
        try:
            import pdfplumber
        except ImportError as erro:
            raise RuntimeError(
                "Para ler PDFs, instale pdfplumber: python -m pip install pdfplumber"
            ) from erro

        nativo_permitido = texto_nativo_permitido()
        textos = []
        with pdfplumber.open(arquivo) as pdf:
            total_paginas = len(pdf.pages)
            if total_paginas > MAX_PAGINAS_OCR:
                raise ValueError(
                    f"PDF tem {total_paginas} páginas; o máximo é {MAX_PAGINAS_OCR}."
                )
            # Orçamento agregado: rejeita com geometria só, antes de
            # rasterizar/OCR qualquer página.
            conferir_orcamento_rasterizacao(pdf.pages)
            for numero, pagina in enumerate(pdf.pages, start=1):
                verificar_prazo()
                verificar_tamanho_pagina(pagina, numero)
                raster = rasterizar_pagina(pagina)
                imagem = _preparar_imagem(raster)
                if posicoes_paginas is None:
                    ocr = _ocr_imagem(imagem, idioma).strip()
                else:
                    palavras = []
                    ocr = _ocr_imagem(imagem, idioma, palavras).strip()
                    escala_x = raster.width / (imagem.width - 2 * BORDA)
                    escala_y = raster.height / (imagem.height - 2 * BORDA)
                    for palavra in palavras:
                        palavra.update(
                            x=round((palavra["x"] - BORDA) * escala_x),
                            y=round((palavra["y"] - BORDA) * escala_y),
                            largura=round(palavra["largura"] * escala_x),
                            altura=round(palavra["altura"] * escala_y),
                        )
                    posicoes_paginas[numero - 1] = {
                        "largura": raster.width, "altura": raster.height,
                        "palavras": palavras_de_valores(palavras),
                    }
                partes = [ocr]
                if nativo_permitido:
                    nativo = (pagina.extract_text() or "").strip()
                    if nativo and nativo not in ocr:
                        partes.insert(0, nativo)
                    if posicoes_paginas is not None:
                        posicoes_paginas[numero - 1]["palavras"].extend(
                            palavras_sem_rotulos(palavras_nativas(pagina))
                        )
                texto = "\n".join(parte for parte in partes if parte).strip()
                if texto:
                    textos.append(f"[Página {numero}]\n{texto}")
        resultado = "\n\n".join(textos)
        verificar_tamanho_texto(resultado)
        return resultado

    if extensao in EXTENSOES_IMAGEM:
        try:
            from PIL import Image
        except ImportError as erro:
            raise RuntimeError(
                "Para OCR de imagens, instale Pillow: python -m pip install Pillow"
            ) from erro

        with Image.open(arquivo) as imagem:
            imagem = _preparar_imagem(imagem)
            resultado = _ocr_imagem(imagem, idioma).strip()
        verificar_tamanho_texto(resultado)
        return resultado

    raise ValueError(f"Formato não suportado para extração de texto: {extensao}")
