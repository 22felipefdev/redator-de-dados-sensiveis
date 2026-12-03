"""Separa achados clínicos e conclusões administrativas em documentos médicos."""
import os
import re

from campos import separar_rotulo


MAX_TAMANHO_DADO = max(1, int(os.getenv("MAX_TAMANHO_DADO", "200")))

_DOCUMENTO = re.compile(
    r"^[ \t]*(?:atestado\b|declara[çc][ãa]o[ \t]+m[ée]dica\b|"
    r"avalia[çc][ãa]o[ \t]+(?:m[ée]dica|ocupacional|de sa[úu]de)\b|"
    r"laudo[ \t]+(?:m[ée]dico|ocupacional)\b|aso\b)",
    re.IGNORECASE | re.MULTILINE,
)
_ATESTO = re.compile(r"^[ \t]*(?:atesto|certifico)(?:[ \t]*,[^,\r\n]{1,60},)?[ \t]+que\b", re.I | re.M)

_CARDINAL = (
    r"um|uma|dois|duas|tr[êe]s|quatro|cinco|seis|sete|oito|nove|dez|onze|doze|treze|"
    r"catorze|quatorze|quinze|dezesseis|dezessete|dezoito|dezenove|vinte|trinta|"
    r"quarenta|cinquenta|sessenta|setenta|oitenta|noventa|cem|cento"
)
_EXTENSO = rf"(?:{_CARDINAL})(?:\s+e\s+(?:{_CARDINAL}))*"
_QUANTIDADE = rf"(?:[0-9]+(?:\s*\({_EXTENSO}\))?|{_EXTENSO}(?:\s*\([0-9]+\))?)"
_DIAS = rf"{_QUANTIDADE}\s+dia(?:s|\(s\))?(?!\w)"
_ATIVIDADES = (
    r"(?:\s+(?:das?|do|de)\s+(?:suas?\s+|seu\s+)?"
    r"(?:trabalho|atividades(?:\s+labor(?:ais|ativas))?|servi[çc]o))?"
)
_PERIODO = r"(?:(?:por|durante)(?:\s+(?:um|o)\s+per[íi]odo\s+de)?|pelo\s+per[íi]odo\s+de)"
_AFASTAMENTO = re.compile(
    rf"\b(?:(?:(?:prazo|per[íi]odo)\s+de\s+)?afastamento{_ATIVIDADES}"
    rf"\s*[:=–—-]?\s*(?:(?:de|{_PERIODO})\s+)?{_DIAS}|"
    rf"(?:afastad[oa]|(?:se\s+)?afastar(?:-se)?|dispensad[oa]){_ATIVIDADES}\s+{_PERIODO}\s+{_DIAS}|"
    rf"(?:(?:e\s+)?(?:necessita|precisa)\s+de\s+)?{_DIAS}\s+de\s+afastamento{_ATIVIDADES}|"
    rf"(?:dias\s+de\s+afastamento|afastamento\s*\(dias\))\s*[:=\t]\s*{_QUANTIDADE}\b)",
    re.IGNORECASE,
)
_ESTADO = r"(?:(?:n[ãa]o\s+(?:est[áa]\s+)?)?(?:in)?apt[oa])"
_TRABALHO = r"\s+(?:a[oa]?s?|para(?:\s+[ao]s?)?)\s+(?:trabalho|fun[çc][ãa]o|atividades(?:\s+laborais)?|servi[çc]o)"
_APTIDAO = re.compile(
    rf"\b(?:(?:aptid[ãa]o(?:\s+laboral)?|conclus[ãa]o|resultado(?:\s+ocupacional)?)\s*[:=–—\t]\s*"
    rf"{_ESTADO}\b(?:\([ao]\))?(?:{_TRABALHO})?|{_ESTADO}\b(?:\([ao]\))?{_TRABALHO})"
    rf"|^[ \t]*{_ESTADO}\b(?:\([ao]\))?[ \t]*\.?$",
    re.IGNORECASE | re.MULTILINE,
)

_CAMPO_CLINICO = re.compile(
    r"^[ \t]*(?:diagn[óo]stico(?:[ \t]+cl[íi]nico)?|hip[óo]tese[ \t]+diagn[óo]stica|"
    r"doen[çc]a|sintomas?|queixa(?:[ \t]+principal)?|anamnese|hist[óo]rico[ \t]+cl[íi]nico|"
    r"avalia[çc][ãa]o[ \t]+cl[íi]nica|tratamento|conduta(?:[ \t]+m[ée]dica)?|"
    r"medica[çc][ãa]o|medicamentos?|prescri[çc][ãa]o|posologia|"
    r"exames?|resultados?[ \t]+de[ \t]+exames?|restri[çc][õo]es(?:[ \t]+cl[íi]nicas)?)"
    r"[ \t]*(?:[:=–—-][ \t]*(?:\r?\n[ \t]*)?|\t[ \t]*|[ \t]+)(?=\S)",
    re.IGNORECASE | re.MULTILINE,
)
_RELATO_CLINICO = re.compile(
    r"\b(?:(?P<afec>(?:(?:sendo\s+)?diagnosticad[oa]\s+como\s+)?"
    r"portador(?:a)?\s+d[aeo]\s+(?:af[eé]?[cç]{1,2}[ãa]o|doen[çc]a|patologia|condi[çc][ãa]o))|"
    r"diagnosticad[oa]\s+(?:com|de|como\s+portador(?:a)?\s+de)|(?:com\s+)?diagn[óo]stico\s+de|"
    r"(?:portador(?:a)?|acometid[oa])\s+(?:de|por)"
    r"(?!\s+(?:(?:CPF|CNS|RG|CNPJ|CNH|documento|carteira)\b|\d))|"
    r"(?:apresentar?|relata)(?:\s+quadro\s+de)?|"
    r"(?:paciente|examinand[oa])\s+(?:encontra-se\s+)?com|"
    r"(?:por (?:motivo|quadro) de|em raz[ãa]o de|devido\s+a))\b\s*",
    re.IGNORECASE,
)
# Atrás do rótulo CID, aceita um glifo ilegível no lugar da letra inicial.
# A saída conserva a leitura literal para localizar os pixels correspondentes.
_CODIGO = (
    r"(?=[A-Z0-9|().]*[0-9])(?:[A-Z0-9|()][0-9OIL]{2}(?:[0-9OIL]|\.[A-Z0-9]{1,4})?"
    r"|[A-Z0-9][A-Z][0-9][A-Z0-9](?:\.[A-Z0-9]{1,4})?)"
)
_CID = re.compile(
    rf"\bCID(?:[ \t]*[-–]?[ \t]*(?:10|11)\b)?[ \t]*[:=–—-]?[ \t]*"
    rf"(?P<codigo>{_CODIGO}(?:[ \t]*[,/+][ \t]*{_CODIGO})*)(?!\w|\.\w)",
    re.IGNORECASE,
)
_CID_APOS_RELATO = re.compile(r"[ \t,;]*" + _CID.pattern, re.IGNORECASE)
_OUTRA_CLAUSULA = (
    r"(?:[,;]|\be\b)?[ \t]+"
    r"(?=(?:CID|necessita|precisa|recomendo|dever[áa]|deve|ficar[áa]|encontra-se|est[áa])\b)"
)
_FIM_RELATO = re.compile(r"\r?\n|;|\.(?=\s|$)|" + _OUTRA_CLAUSULA, re.IGNORECASE)
_FIM_CAMPO = re.compile(
    r"\r?\n|[;.][ \t]*(?=[^\r\n;:.]{2,38}[:=\t])|" + _OUTRA_CLAUSULA, re.IGNORECASE,
)


def codigos_cid(texto: str):
    """Devolve a leitura literal de cada código precedido pelo rótulo CID."""
    return (m.group("codigo") for m in _CID.finditer(texto))


def intervalos_administrativos(texto: str) -> list[tuple[int, int]]:
    """Localiza duração do afastamento e aptidão vinculadas ao trabalho."""
    titulo = _DOCUMENTO.search(texto)
    if not titulo and not _ATESTO.search(texto):
        return []
    intervalos = sorted(m.span() for padrao in (_AFASTAMENTO, _APTIDAO) for m in padrao.finditer(texto))
    if titulo or intervalos or _CID.search(texto):
        return intervalos
    return []


def restantes(inicio: int, fim: int, excluir: list[tuple[int, int]]):
    """Subtrai intervalos ordenados mantendo as posições no texto original."""
    for a, b in excluir:
        if b <= inicio:
            continue
        if a >= fim:
            break
        if inicio < a:
            yield inicio, a
        inicio = max(inicio, b)
    if inicio < fim:
        yield inicio, fim


def extrair_dados_clinicos(texto: str, administrativos: list[tuple[int, int]]):
    """Extrai valores clínicos por rótulo e contexto, com seus índices originais."""
    if not (_DOCUMENTO.search(texto) or (_ATESTO.search(texto) and (administrativos or _CID.search(texto)))):
        return

    codigos = {m.span("codigo") for m in _CID.finditer(texto)}
    spans = set(codigos)
    for padrao, fim_clinico in ((_CAMPO_CLINICO, _FIM_CAMPO), (_RELATO_CLINICO, _FIM_RELATO)):
        for marcador in padrao.finditer(texto):
            inicio = marcador.end()
            limite = fim_clinico.search(texto, inicio)
            fim = limite.start() if limite else len(texto)
            if marcador.groupdict().get("afec"):
                # O CID imediatamente após a descrição também pertence à cláusula.
                codigo = _CID_APOS_RELATO.match(texto, fim)
                if codigo:
                    fim = codigo.end()
                inicio = marcador.start()
            if "\n" in marcador.group() and separar_rotulo(texto[inicio:fim]):
                continue
            spans.add((inicio, fim))

    fim_anterior = 0
    for inicio, fim in sorted(spans, key=lambda span: (span[0], -span[1])):
        for a, b in restantes(max(inicio, fim_anterior), fim, administrativos):
            valor = texto[a:b].strip(" \t,;:.–—-")
            if (a, b) not in codigos and (
                not re.search(r"[^\W\d_]", valor) or valor.casefold() in {"e", "ou", "de", "por"}
            ):
                continue
            a = texto.index(valor, a, b)
            while len(valor) > MAX_TAMANHO_DADO:
                corte = valor.rfind(" ", 0, MAX_TAMANHO_DADO + 1)
                if corte <= 0:
                    break
                yield a, a + corte
                restante = valor[corte:].lstrip()
                a += len(valor) - len(restante)
                valor = restante
            if len(valor) <= MAX_TAMANHO_DADO:
                yield a, a + len(valor)
        fim_anterior = max(fim_anterior, fim)
