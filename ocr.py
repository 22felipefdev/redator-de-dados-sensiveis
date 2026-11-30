"""Extração de texto de documentos e OCR para PDFs digitalizados/imagens."""
import os
from pathlib import Path

from prazo import (
    TESSERACT_TIMEOUT,
    chamar_tesseract,
    verificar as verificar_prazo,
)

# Resolução usada para rasterizar PDFs e medir o teto de pixels.
RESOLUCAO_DPI = 300
# Teto de páginas rasterizadas por PDF (evita OCR em documentos gigantes).
MAX_PAGINAS_OCR = max(1, int(os.getenv("MAX_PAGINAS_OCR", "50")))
# Teto de pixels RASTERIZADOS por página, não de pontos: uma página de
# 3464x3464 pt passaria no teto antigo e viraria ~208 Mpx a 300 DPI.
MAX_PIXELS_PAGINA = max(
    1, int(os.getenv("MAX_PIXELS_PAGINA", str(3000 * 4000)))
)
# spaCy falha acima de 1 M de caracteres (E088). Ficamos abaixo disso para
# que texto/PDF OCR nunca vire 500 no Presidio nem chegue inteiro à IA.
MAX_CARACTERES_TEXTO = max(
    1, int(os.getenv("MAX_CARACTERES_TEXTO", "900000"))
)


class TextoGrandeDemaisError(ValueError):
    """Texto acima do teto processável pelo Presidio/spaCy."""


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


def _preparar_imagem(imagem):
    """Corrige orientação EXIF e melhora tamanho/contraste sem dependências extras."""
    from PIL import Image, ImageEnhance, ImageOps

    imagem = ImageOps.exif_transpose(imagem)
    imagem = ImageOps.grayscale(imagem)

    # Fotos pequenas costumam perder detalhes de caracteres como 1 e 4.
    largura, altura = imagem.size
    if max(largura, altura) < 1800:
        escala = min(2.0, 1800 / max(largura, altura))
        imagem = imagem.resize(
            (round(largura * escala), round(altura * escala)), Image.Resampling.LANCZOS
        )

    imagem = ImageOps.autocontrast(imagem, cutoff=1)
    imagem = ImageEnhance.Sharpness(imagem).enhance(1.3)
    # Uma borda clara ajuda quando o documento foi fotografado ou recortado rente.
    return ImageOps.expand(imagem, border=12, fill="white")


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


# Um scan pode carregar um rodapé/carimbo nativo e ainda assim ser imagem na
# maior parte da página; nesse caso o OCR também precisa rodar.
COBERTURA_IMAGEM_MINIMA = 0.4


def _imagens_cobrem_pagina(pagina) -> bool:
    area = float(pagina.width) * float(pagina.height)
    coberta = sum(
        max(0.0, float(i["x1"]) - float(i["x0"]))
        * max(0.0, float(i["bottom"]) - float(i["top"]))
        for i in pagina.images
    )
    return area > 0 and coberta / area >= COBERTURA_IMAGEM_MINIMA


def _ocr_imagem(imagem, idioma="por"):
    """Executa Tesseract. TESSERACT_CMD pode apontar para tesseract.exe no Windows.

    O texto é derivado do próprio `image_to_data` (metade das chamadas do
    Tesseract: 2 por imagem em vez de 4). Cada chamada tem `timeout=` para
    evitar que um documento travado prenda o worker para sempre.
    """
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
        for psm in (3, 11):
            verificar_prazo()
            dados = chamar_tesseract(
                pytesseract.image_to_data,
                imagem,
                lang=idioma,
                config=f"--oem 3 --psm {psm}",
                output_type=pytesseract.Output.DICT,
            )
            palavras = [
                (texto or "").strip()
                for texto in dados["text"]
                if (texto or "").strip()
            ]
            confiancas = [
                float(valor)
                for texto, valor in zip(dados["text"], dados["conf"])
                if (texto or "").strip() and str(valor) not in {"-1", "-1.0"}
            ]
            if palavras:
                score = sum(confiancas) / len(confiancas) if confiancas else 0
                # Reconstruí o texto da linha a partir das caixas de dados,
                # preservando a ordem de leitura do Tesseract.
                linhas: dict[int, list[str]] = {}
                for texto, bloco, par, linha in zip(
                    dados["text"],
                    dados["block_num"],
                    dados["par_num"],
                    dados["line_num"],
                ):
                    texto = (texto or "").strip()
                    if not texto:
                        continue
                    chave = (bloco, par, linha)
                    linhas.setdefault(chave, []).append(texto)
                texto_reconstruido = "\n".join(
                    " ".join(palavras_linha) for palavras_linha in linhas.values()
                ).strip()
                candidatos.append((score, texto_reconstruido))
        if candidatos:
            return max(candidatos, key=lambda item: item[0])[1]
        return ""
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


def extrair_texto(caminho, idioma="por"):
    """Extrai texto nativo e usa OCR como fallback em PDFs sem camada textual."""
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

        textos = []
        with pdfplumber.open(arquivo) as pdf:
            total_paginas = len(pdf.pages)
            if total_paginas > MAX_PAGINAS_OCR:
                raise ValueError(
                    f"PDF tem {total_paginas} páginas; o máximo é {MAX_PAGINAS_OCR}."
                )
            for numero, pagina in enumerate(pdf.pages, start=1):
                verificar_prazo()
                verificar_tamanho_pagina(pagina, numero)
                texto = (pagina.extract_text() or "").strip()
                # Algumas páginas podem ter texto e outras ser digitalizadas.
                # Texto nativo curto não dispensa o OCR quando há imagem cobrindo
                # a página (scan com carimbo/rodapé).
                if not texto or _imagens_cobrem_pagina(pagina):
                    imagem = _preparar_imagem(
                        pagina.to_image(resolution=RESOLUCAO_DPI).original
                    )
                    ocr = _ocr_imagem(imagem, idioma).strip()
                    if ocr and ocr not in texto:
                        texto = f"{texto}\n{ocr}".strip()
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
