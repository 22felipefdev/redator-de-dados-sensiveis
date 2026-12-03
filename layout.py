import re
from statistics import median

from campos import e_rotulo_conhecido, inicio_do_valor


MARCADOR_PAGINA = re.compile(r"^\[Página (\d+)\][ \t]*\r?\n", re.MULTILINE)
_CONTADOR_DE_PAGINA = re.compile(r"(?<!\w)p[áa]gina\s+\d+(?:\s*(?:de|/)\s*\d+)?$", re.I)


def estrutura_do_pdf(texto: str) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
    """Localiza paginação e títulos iniciais sem alterar o texto ou seus índices."""
    marcadores = list(MARCADOR_PAGINA.finditer(texto))
    paginacao = [marcador.span() for marcador in marcadores]
    titulos = []
    for indice, marcador in enumerate(marcadores):
        limite = marcadores[indice + 1].start() if indice + 1 < len(marcadores) else len(texto)
        corpo = texto[marcador.end():limite].rstrip()
        titulo = corpo.split("\n", 1)[0].rstrip()
        if titulo.isupper() and len(titulo.split()) >= 3 and not re.search(r"[\d\t:=]", titulo):
            titulos.append((marcador.end(), marcador.end() + len(titulo)))

        rodape = corpo.rsplit("\n", 1)[-1]
        inicio_rodape = marcador.end() + len(corpo) - len(rodape)
        contador = _CONTADOR_DE_PAGINA.search(rodape)
        if contador and inicio_do_valor(texto, inicio_rodape) == inicio_rodape:
            paginacao.append((inicio_rodape + contador.start(), inicio_rodape + contador.end()))
    return paginacao, titulos


def sugestao_estrutural(texto, inicio, fim, tipo, estrutura) -> bool:
    """Descarta paginação e fragmentos de título confundidos com lugares."""
    paginacao, titulos = estrutura
    if any(a <= inicio < fim <= b for a, b in paginacao):
        return True
    return (
        tipo in {"LOCALIZACAO", "ENDERECO"}
        and len(texto[inicio:fim].split()) == 1
        and any(a <= inicio < fim <= b for a, b in titulos)
    )


def palavras_de_dados(dados, escala=1.0, borda=0):
    palavras = []
    for indice, texto in enumerate(dados["text"]):
        texto = (texto or "").strip()
        if not texto or str(dados["conf"][indice]) in {"-1", "-1.0"}:
            continue
        palavras.append(
            {
                "texto": texto,
                "x": round((dados["left"][indice] - borda) / escala),
                "y": round((dados["top"][indice] - borda) / escala),
                "largura": round(dados["width"][indice] / escala),
                "altura": round(dados["height"][indice] / escala),
            }
        )
    return palavras

def sobreposicao_area(a, b):
    largura = max(
        0, min(a['x'] + a['largura'], b['x'] + b['largura']) - max(a['x'], b['x']),
    )
    altura = max(
        0, min(a['y'] + a['altura'], b['y'] + b['altura']) - max(a['y'], b['y']),
    )
    return largura * altura

def mesclar_palavras(base, extra):
    mescladas = list(base)
    for palavra in extra:
        area = max(1, palavra["largura"] * palavra["altura"])
        repetida = any(
            sobreposicao_area(palavra, existente)
            > 0.5 * min(area, existente["largura"] * existente["altura"])
            for existente in mescladas
        )
        if not repetida:
            mescladas.append(palavra)
    return mescladas

def linhas_de(palavras):
    """Agrupa palavras pela sobreposição vertical."""
    linhas = []
    for palavra in sorted(palavras, key=lambda p: (p["y"] + p["altura"] / 2, p["x"])):
        topo = palavra["y"]
        base = topo + palavra["altura"]
        melhor = None
        melhor_area = 0
        for indice, (linha_topo, linha_base, _) in enumerate(linhas):
            area = max(0, min(base, linha_base) - max(topo, linha_topo))
            if area > melhor_area:
                melhor_area = area
                melhor = indice
        if melhor is None or melhor_area < palavra["altura"] * 0.5:
            linhas.append((topo, base, [palavra]))
        else:
            linha_topo, linha_base, linha = linhas[melhor]
            linha.append(palavra)
            linhas[melhor] = (min(topo, linha_topo), max(base, linha_base), linha)
    linhas.sort(key=lambda linha: linha[0])
    return [palavras_da_linha for _, _, palavras_da_linha in linhas]


def separar_colunas(linhas):
    """Identifica o vão entre rótulo e valor quando as duas colunas se repetem."""
    ordenadas = [sorted(linha, key=lambda p: p["x"]) for linha in linhas]
    candidatos = {}
    for indice, linha in enumerate(ordenadas):
        if len(linha) < 2:
            continue
        altura = median(p["altura"] for p in linha)
        vaos = [b["x"] - (a["x"] + a["largura"]) for a, b in zip(linha, linha[1:])]
        corte = max(range(len(vaos)), key=vaos.__getitem__) + 1
        if vaos[corte - 1] >= 2 * altura and corte <= 6:
            rotulo = " ".join(p["texto"] for p in linha[:corte])
            ancora = rotulo.endswith((":", "=")) or e_rotulo_conhecido(rotulo)
            candidatos[indice] = (corte, linha[0]["x"], linha[corte]["x"], altura, ancora)

    for indice, linha in enumerate(ordenadas):
        candidato = candidatos.get(indice)
        if candidato is None:
            yield linha, []
            continue
        corte, esquerda, direita, altura, ancora = candidato
        vizinhos = (
            candidatos[v] for v in range(indice - 2, indice + 3)
            if v != indice and v in candidatos
        )
        alinhado = any(
            abs(esquerda - x_esquerda) <= altura / 2
            and abs(direita - x_direita) <= altura / 2
            and (ancora or ancora_vizinha)
            for _, x_esquerda, x_direita, _, ancora_vizinha in vizinhos
        )
        yield (linha[:corte], linha[corte:]) if alinhado else (linha, [])


def texto_de_linhas(linhas):
    return "\n".join(
        "\t".join(
            " ".join(p["texto"] for p in coluna)
            for coluna in (esquerda, direita) if coluna
        )
        for esquerda, direita in separar_colunas(linhas)
    )


def palavras_sem_rotulos(palavras):
    """Preserva as caixas da leitura, removendo a coluna de rótulos de formulários."""
    rotulos = {
        id(palavra) for esquerda, direita in separar_colunas(linhas_de(palavras))
        if direita for palavra in esquerda
    }
    return [palavra for palavra in palavras if id(palavra) not in rotulos]


def palavras_de_valores(palavras):
    """Agrupa caixas da mesma linha, usando só a coluna de valores em formulários."""
    return [
        {**palavra, "linha": ("layout", indice)}
        for indice, (rotulo, valor) in enumerate(separar_colunas(linhas_de(palavras)))
        for palavra in (valor or rotulo)
    ]
