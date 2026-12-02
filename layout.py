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
    linhas = []
    for palavra in sorted(palavras, key=lambda p: (p["y"] + p["altura"] / 2, p["x"])):
        topo = palavra["y"]
        base = topo + palavra["altura"]
        melhor = None
        melhor_area = 0
        for linha in linhas:
            linha_topo = min(p["y"] for p in linha)
            linha_base = max(p["y"] + p["altura"] for p in linha)
            area = max(0, min(base, linha_base) - max(topo, linha_topo))
            if area > melhor_area:
                melhor_area = area
                melhor = linha
        if melhor is None or melhor_area < palavra["altura"] * 0.5:
            linhas.append([palavra])
        else:
            melhor.append(palavra)
    linhas.sort(key=lambda linha: min(p["y"] for p in linha))
    return linhas


def texto_de_linhas(linhas):
    return "\n".join(
        " ".join(palavra["texto"] for palavra in sorted(linha, key=lambda p: p["x"]))
        for linha in linhas
    )

