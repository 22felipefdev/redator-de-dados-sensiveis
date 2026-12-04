import calendar
import re
from datetime import date

PADRAO_EMAIL = re.compile(
    r"(?<![\w.+-])[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}(?![\w-]|\.[\w-])",
    re.IGNORECASE,
)
PADRAO_EMAIL_ROTULADO = re.compile(
    r"\b(?:e-?mail|correio\s+eletr[oô]nico)\b[ \t]*:?[ \t]*([^\r\n]{5,80})",
    re.IGNORECASE,
)
# O OCR troca '@' por '(D', '(dD', 'D', 'Q', '©', entre outros. O escopo
# (?-i:...) impede que IGNORECASE transforme qualquer letra em artefato, e o
# lookbehind evita que a última letra do local seja engolida (xnovaisQD...).
ARTEFATO_ARROBA = (
    r"[ \t]*(?:\([ \t]*(?:D|a){1,2}[ \t]*\)?"
    r"|(?-i:QD|DQ|[DQd]{1,2})|[©®])[ \t]*"
)
PADRAO_EMAIL_RUIDOSO = re.compile(
    r"(?<![\w.+-])([A-Z0-9._%+-]+)(?<![DQd])"
    + ARTEFATO_ARROBA
    + r"([A-Z0-9-]+(?:\.[A-Z0-9-]+)*\.[A-Z]{2,})(?![\w.-])",
    re.IGNORECASE,
)
# Quebra física no meio do domínio: o pdfplumber devolve "\n" e, quando o
# glifo não tem mapeamento, "(cid:10)". Aceita mais de um marcador seguido
# (linha em branco entre os pedaços). Só reúne quando o resultado é um e-mail
# completo e a metade esquerda AINDA NÃO era um e-mail válido — isso evita
# colar um endereço já completo ao ".com" da linha seguinte.
QUEBRA_LINHA = r"(?:\r?\n|\(cid:10\))(?:[ \t]|\r?\n|\(cid:10\))*"
# Aqui o '@' legítimo também entra: a quebra pode vir depois dele ou depois de
# um artefato de OCR, como no e-mail ruidoso já tratado acima.
SEPARADOR_LOCAL_DOMINIO = (
    r"[ \t]*(?:@|\([ \t]*(?:D|d|a){1,2}[ \t]*\)?"
    r"|(?-i:QD|DQ|[DQd]{1,2})|[©®])[ \t]*"
)
PADRAO_EMAIL_QUEBRADO = re.compile(
    r"(?<![\w.+-])(?P<local>[A-Z0-9._%+-]+)(?<![DQd])"
    + SEPARADOR_LOCAL_DOMINIO
    + r"(?P<dominio>[A-Z0-9-]+(?:\.[A-Z0-9-]+)*)"
    # Em PDFs com colunas, outro campo ("Idade 34") pode ficar entre o
    # fragmento do domínio e a quebra. O ruído é curto e nunca contém '@'.
    + r"(?:[ \t]+(?P<ruido>[^\n@]{1,40}))?"
    + r"(?P<quebra>" + QUEBRA_LINHA + r")"
    + r"(?P<continuacao>[A-Z0-9-]+(?:\.[A-Z0-9-]+)*\.[A-Z]{2,})(?![\w.-])",
    re.IGNORECASE,
)
# Aceita o formato canônico (123.456.789-09), os 11 dígitos colados (OCR que
# perdeu a pontuação) e grupos separados por espaço, hífen ou ponto em
# qualquer combinação ("123 456 789 09", "123-456-789-09"). Um separador só
# por grupo: espaço duplo viraria coluna de tabela. O filtro real de falso
# positivo é validar_cpf (11 dígitos + dígitos verificadores).
PADRAO_CPF = re.compile(
    r"(?<![0-9])(?:[0-9]{11}|"
    r"[0-9]{3}[.\- \t][0-9]{3}[.\- \t][0-9]{3}[.\- \t][0-9]{2})"
    r"(?![0-9])"
)
# CPF com rótulo cujos dígitos verificadores falharam: serve só como pista de
# revisão. Sem rótulo, qualquer protocolo de 11 dígitos viraria "CPF inválido".
PADRAO_CPF_INVALIDO = re.compile(
    r"\b(?:cpf|cadastro[ \t]+de[ \t]+pessoa[ \t]+f[íi]sica|contribuinte)\b"
    r"[ \t]*[:#=\-]?[ \t]*(?:\r?\n[ \t]*)?"
    r"(?P<valor>(?<![0-9])(?:[0-9]{11}|"
    r"[0-9]{3}[.\- \t][0-9]{3}[.\- \t][0-9]{3}[.\- \t][0-9]{2})(?![0-9]))",
    re.IGNORECASE,
)
PADRAO_CNPJ = re.compile(
    r"(?<![A-Z0-9])(?:"
    r"[A-Z0-9]{12}[0-9]{2}|"
    r"[A-Z0-9]{2}\.[A-Z0-9]{3}\.[A-Z0-9]{3}/[A-Z0-9]{4}-[0-9]{2}"
    r")(?![A-Z0-9])",
    re.IGNORECASE,
)
PADRAO_RG = re.compile(
    r"(?im)\b(?:rg|registro[ \t]+geral|identidade|n[º°o.]?[ \t]*registro)\b"
    r"[ \t]*(?:n[º°o.]?[ \t]*)?[:#\-]?[ \t]*(?:\r?\n[ \t]*)?"
    # O valor aceita espaço entre grupos ("91 214 125 4"). Sem o lookahead que
    # exige um dígito em até 20 caracteres, o rótulo capturaria nomes inteiros
    # ("identidade: Maria da Silva"), que antes paravam no primeiro espaço.
    r"((?=[A-Z0-9./\- ]{0,19}\d)[A-Z0-9][A-Z0-9./\- ]{4,19})(?![A-Z0-9])"
)
# --- P2: telefone com DDD --------------------------------------------------
# Duas entradas para o mesmo literal. Com rótulo ("Telefone: 11912345678") o
# número pode vir colado; sem rótulo o formato precisa estar visível (DDD
# entre parênteses, ou separado e com o número partido no meio), senão 11
# dígitos casariam com um CPF. O +55 fica dentro do valor para a regex e o
# Presidio enxergarem o mesmo literal. DDD sem zero: não existe DDD 10, 20...
PADRAO_TELEFONE = re.compile(
    r"(?<![0-9])(?:"
    r"\b(?:telefone|celular|f[oô]ne|whatsapp|tel)\b[ \t.]*[:#=\-]?[ \t]*"
    r"(?P<com_rotulo>(?:\+?55[ \t.-]*)?"
    r"(?:\([ \t]*[1-9][1-9][ \t]*\)|[1-9][1-9])[ \t.-]*"
    r"[0-9]{3,5}[ \t.-]*[0-9]{4,6})"
    r"|"
    r"(?P<sem_rotulo>(?:\+?55[ \t.-]*)?"
    r"(?:\([ \t]*[1-9][1-9][ \t]*\)[ \t.-]*[9]?[0-9]{4}[ \t.-]?[0-9]{4}"
    r"|[1-9][1-9][ \t.-]+[9]?[0-9]{4}[ \t.-]+[0-9]{4}))"
    r")(?![0-9])",
    re.IGNORECASE,
)
# Só com rótulo: data solta é a data de um documento/cadastro e viraria
# fábrica de falso positivo. Ano com 4 dígitos — "12/03/85" é ambíguo.
PADRAO_NASCIMENTO = re.compile(
    r"\b(?:dt[.\t ]*)?(?:data[ \t]+)?(?:de[ \t]+)?"
    r"(?:nasc(?:imento)?|dn)\b[ \t.]*[:#=\-]?[ \t]*(?:\r?\n[ \t]*)?"
    r"(?P<data>[0-9]{1,2}[/-][0-9]{1,2}[/-][0-9]{4})",
    re.IGNORECASE,
)
# --- P2: dados bancários (sempre com rótulo) -------------------------------
# Agência e conta sozinhas têm formato fraco; o rótulo separa de protocolo
# e versão. PIX cobre chave aleatória (UUID/EVP) e numérica — chave que é
# CPF ou e-mail já é detectada pelos tipos existentes.
PADRAO_AGENCIA = re.compile(
    r"\bag[êe]ncia\b[ \t]*[:#=\-]?[ \t]*(?P<valor>[0-9]{3,5}(?:-[0-9])?)",
    re.IGNORECASE,
)
PADRAO_CONTA = re.compile(
    r"\b(?:conta(?:[ \t]+corrente)?|c[ /]?c)\b[ \t]*[:#=\-]?[ \t]*"
    r"(?P<valor>[0-9]{4,12}(?:-[0-9])?)",
    re.IGNORECASE,
)
PADRAO_PIX = re.compile(
    r"\b(?:chave[ \t]+pix|pix)\b[ \t]*[:#=\-]?[ \t]*"
    r"(?P<valor>"
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
    r"|[A-Za-z0-9]{32}|[0-9]{10,13})",
    re.IGNORECASE,
)
# Documentos adicionais. Todos exigem rótulo explícito, exceto o CEP já
# hifenizado (00000-000), cuja forma é inequívoca. Sem isso, números de
# protocolo e tabelas virariam documento só por terem 8 ou 11 dígitos.
PADRAO_CEP = re.compile(
    r"(?<![0-9])(?:"
    r"\b(?:cep|c[óo]digo[ \t]+de[ \t]+endere[çc]amento[ \t]+postal)\b"
    r"[ \t]*[:#=\-]?[ \t]*(?P<rotulo>[0-9]{5}-?[0-9]{3})"
    r"|(?P<sem_rotulo>[0-9]{5}-[0-9]{3})"
    r")(?![0-9])",
    re.IGNORECASE,
)
PADRAO_CNH = re.compile(
    r"\b(?:cnh|carteira[ \t]+de[ \t]+(?:motorista|habilita[çc][aã]o)"
    r"|habilita[çc][aã]o)\b[ \t]*[:#=\-]?[ \t]*(?:\r?\n[ \t]*)?"
    r"(?P<valor>(?<![0-9])(?:[0-9]{11}|"
    r"[0-9]{3}[ \t.\-][0-9]{3}[ \t.\-][0-9]{3}[ \t.\-][0-9]{2})(?![0-9]))",
    re.IGNORECASE,
)
PADRAO_TITULO = re.compile(
    r"\b(?:t[íi]tulo(?:[ \t]+de[ \t]+eleitor|[ \t]+eleitoral)?|eleitoral)\b"
    r"[ \t]*[:#=\-]?[ \t]*(?:\r?\n[ \t]*)?"
    r"(?P<valor>(?<![0-9])(?:[0-9]{4}[ \t.\-][0-9]{4}[ \t.\-][0-9]{3,4}"
    r"|[0-9]{11,12})(?![0-9]))",
    re.IGNORECASE,
)
PADRAO_PIS_NIS = re.compile(
    r"\b(?:pis(?:[ \t]*/[ \t]*pasep)?|nis|nit"
    r"|programa[ \t]+de[ \t]+integra[çc][aã]o[ \t]+social)\b"
    r"[ \t]*[:#=\-]?[ \t]*(?:\r?\n[ \t]*)?"
    r"(?P<valor>(?<![0-9])(?:[0-9]{11}|"
    r"[0-9]{3}[ \t.\-][0-9]{5}[ \t.\-][0-9]{2}[ \t.\-][0-9]{1})(?![0-9]))",
    re.IGNORECASE,
)
PADRAO_CARTAO = re.compile(
    r"(?<![0-9])(?<![0-9][ \t.\-/])"
    r"(?:[0-9][ \t.-]?){11,18}[0-9]"
    r"(?![0-9])(?![ \t.\-/][0-9])"
)
CONTEXTO_CARTAO = re.compile(
    r"\b(?:cart(?:[aã]o|[õo]es)|visa|master\s*card|elo|amex|american\s+express)\b",
    re.IGNORECASE,
)
PADRAO_OFICIO = re.compile(
    r"\bof[ií]cio\b[ \t]*"
    r"(?:n[º°o.]?[ \t]*)?"
    r"(?:n[uú]mero[ \t]*)?"
    r"[:#\-]?[ \t]*(?:\r?\n[ \t]*)?"
    r"([A-Z0-9][A-Z0-9./\-]{1,30})",
    re.IGNORECASE,
)
_SEP = r"[ \t.\-/]{0,3}"
PADRAO_CNPJ_RUIDOSO = re.compile(
    rf"(?<![0-9A-Z])(?<![0-9][ \t.\-/])(?:[0-9]{_SEP}){{13}}[0-9](?![0-9A-Z])(?!{_SEP}[0-9])",
    re.IGNORECASE,
)

def normalizar_digitos(valor: str) -> str:
    return re.sub(r"[^0-9]", "", valor)


def normalizar_codigo(valor: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", valor.upper())


_MAPA_OCR_CNPJ = str.maketrans({
    "O": "0", "Q": "0", "D": "0",
    "I": "1", "L": "1",
    "Z": "2", "A": "4", "S": "5", "G": "6", "B": "8",
})

def normalizar_cnpj(valor: str) -> str:
    """Mantém o CNPJ alfanumérico; só converte letras quando há ruído de OCR."""
    bruto = re.sub(r"[^A-Z0-9]", "", valor.upper())
    return bruto if _cnpj_estruturalmente_valido(bruto) else bruto.translate(_MAPA_OCR_CNPJ)


def calcular_digito_cnpj(base: str, pesos: tuple[int, ...]) -> str:
    soma = sum(
        (ord(caractere) - 48) * peso
        for caractere, peso in zip(base, pesos)
    )
    resto = soma % 11
    return "0" if resto < 2 else str(11 - resto)

def _cnpj_estruturalmente_valido(cnpj: str) -> bool:
    """Valida CNPJ numérico ou alfanumérico, inclusive os dígitos finais."""
    if not re.fullmatch(r"[A-Z0-9]{12}[0-9]{2}", cnpj) or len(set(cnpj)) == 1:
        return False
    primeiro = calcular_digito_cnpj(
        cnpj[:12], (5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2)
    )
    segundo = calcular_digito_cnpj(
        cnpj[:12] + primeiro, (6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2)
    )
    return cnpj[-2:] == primeiro + segundo


def validar_cnpj(valor: str) -> bool:
    return _cnpj_estruturalmente_valido(normalizar_cnpj(valor))


def validar_cpf(valor: str) -> bool:
    cpf = normalizar_digitos(valor)

    # caso seja diferente de 11 digitos ou sequencias repetidas
    if len(cpf) != 11 or cpf == cpf[0] * 11:
        return False
    for tamanho in (9, 10):
        soma = sum(
            int(cpf[posicao]) * (tamanho + 1 - posicao)
            for posicao in range(tamanho)
        )
        resto = soma % 11
        digito_calculado = 0 if resto < 2 else 11 - resto

        if digito_calculado != int(cpf[tamanho]):
            return False
    return True


def validar_luhn(numeros: str) -> bool:
    digitos = normalizar_digitos(numeros)

    # O corpus tem cartões de 12 dígitos, então não dá para subir o mínimo.
    # Telefones com DDD (ex.: '+55 67 1607-3375') também passam no Luhn: quem
    # resolve esse caso é o filtro de rótulo no presidio_detector.py.
    if not 12 <= len(digitos) <= 19 or len(set(digitos)) == 1:
        return False
    soma = 0
    for posicao, caractere in enumerate(reversed(digitos)):
        digito = int(caractere)

        if posicao % 2 == 1:
            digito *= 2
            if digito > 9:
                digito -= 9
        soma += digito
    return soma % 10 == 0


def validar_telefone(valor: str) -> bool:
    """DDD válido, 10-11 dígitos (12-13 com +55) e sem sequência repetida.

    Com 11 dígitos o 3º é sempre 9 (celular). Nos de 10 o padrão real varia
    (fixo 2-5, móvel antigo 6-9 e amostras sintéticas fora disso), então não
    é cobrado aqui: a estrutura DDD + tamanho já carrega a precisão.
    """
    digitos = normalizar_digitos(valor)
    if len(digitos) in (12, 13) and digitos.startswith("55"):
        digitos = digitos[2:]
    if len(digitos) not in (10, 11) or len(set(digitos)) == 1:
        return False
    return len(digitos) != 11 or digitos[2] == "9"


def validar_data_nascimento(valor: str) -> bool:
    """dd/mm/aaaa (ou com hífen) dentro do calendário, entre 1900 e hoje."""
    encontrado = re.fullmatch(
        r"([0-9]{1,2})[/-]([0-9]{1,2})[/-]([0-9]{4})", valor.strip()
    )
    if not encontrado:
        return False
    dia, mes, ano = (int(grupo) for grupo in encontrado.groups())
    if not 1900 <= ano <= date.today().year or not 1 <= mes <= 12:
        return False
    return 1 <= dia <= calendar.monthrange(ano, mes)[1]


def validar_agencia(valor: str) -> bool:
    digitos = normalizar_digitos(valor)
    return 3 <= len(digitos) <= 5 and len(set(digitos)) > 1


def validar_conta(valor: str) -> bool:
    digitos = normalizar_digitos(valor)
    return 4 <= len(digitos) <= 12 and len(set(digitos)) > 1


def validar_chave_pix(valor: str) -> bool:
    chave = valor.strip()
    if re.fullmatch(r"[0-9]{10,13}", chave):
        return len(set(chave)) > 1
    return bool(re.fullmatch(
        r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
        r"|[A-Za-z0-9]{32}",
        chave,
        re.IGNORECASE,
    ))


def validar_cep(valor: str) -> bool:
    digitos = normalizar_digitos(valor)
    return len(digitos) == 8 and len(set(digitos)) > 1


def validar_cnh(valor: str) -> bool:
    digitos = normalizar_digitos(valor)
    return len(digitos) == 11 and len(set(digitos)) > 1


def validar_titulo(valor: str) -> bool:
    digitos = normalizar_digitos(valor)
    return 11 <= len(digitos) <= 12 and len(set(digitos)) > 1


def validar_pis_nis(valor: str) -> bool:
    # A checagem estrutural basta: o rótulo já evita confundir com protocolo,
    # e um dígito verificador corrompido pelo OCR não pode virar falso negativo.
    digitos = normalizar_digitos(valor)
    return len(digitos) == 11 and len(set(digitos)) > 1


def extrair_emails_provaveis(texto: str) -> list[dict]:
    """E-mails sem '@' legível. 'valor_ocr' é EXATAMENTE o que o OCR leu."""
    achados = []
    for m in PADRAO_EMAIL_ROTULADO.finditer(texto):
        bruto = m.group(1)
        valor = bruto.strip()
        if "@" in valor or not re.search(r"\.[A-Za-z]{2,}$", valor):
            continue
        achados.append({
            "tipo": "EMAIL",
            "valor_ocr": valor,
            "inicio": m.start(1),
            "fim": m.start(1) + len(bruto.rstrip()),
            "confianca": "baixa",
            "revisar": True,
        })
    return achados

def extrair_rgs_rotulados(texto: str) -> list[str]:
    """RG com rótulo e no mínimo 4 dígitos.

    O espaço no valor do padrão aceita "91 214 125 4", mas também pegaria
    rótulos seguidos de texto ("identidade: 2 via"). RG real tem no mínimo
    4 dígitos; "2 via" tem 1 e cai aqui.
    """
    candidatos = (
        rg for rg in PADRAO_RG.findall(texto)
        if sum(c.isdigit() for c in rg) >= 4
    )
    return list(dict.fromkeys(candidatos))


def extrair_cpfs_validos(texto: str) -> list[str]:
    candidatos = PADRAO_CPF.findall(texto)

    return list(dict.fromkeys(
        cpf for cpf in candidatos if validar_cpf(cpf)
    ))


def extrair_cpfs_invalidos(texto: str) -> list[str]:
    """CPFs rotulados reprovados no dígito verificador, para revisão humana."""
    candidatos = (
        m.group("valor") for m in PADRAO_CPF_INVALIDO.finditer(texto)
    )
    return list(dict.fromkeys(
        valor for valor in candidatos if not validar_cpf(valor)
    ))


def extrair_cnpjs_validos(texto: str) -> list[str]:
    candidatos = [
        m.group(0)
        for padrao in (PADRAO_CNPJ, PADRAO_CNPJ_RUIDOSO)
        for m in padrao.finditer(texto)
    ]
    return list(dict.fromkeys(
        normalizar_cnpj(c) for c in candidatos if validar_cnpj(c)
    ))


def extrair_emails(texto: str) -> list[str]:
    return list(dict.fromkeys(PADRAO_EMAIL.findall(texto)))

def extrair_emails_reparados(texto: str) -> list[dict]:
    achados = []
    for m in PADRAO_EMAIL_RUIDOSO.finditer(texto):
        dominio = m.group(2)
        achados.append({
            "original": m.group(0),
            "valor": f"{m.group(1)}@{dominio}",
            "revisar": True,
        })
    return achados


def extrair_emails_quebrados(texto: str) -> list[dict]:
    """Reúne e-mails partidos em duas linhas, preservando os pedaços brutos.

    'valor' é o endereço completo (usado na confirmação e na escolha).
    'original' são só as partes do e-mail, com a quebra original: o ruído de
    outra coluna entre elas fica de fora para não censurar campo alheio.
    """
    achados = []
    for m in PADRAO_EMAIL_QUEBRADO.finditer(texto):
        local = m.group("local")
        dominio = m.group("dominio")
        continuacao = m.group("continuacao")
        valor = f"{local}@{dominio}{continuacao}"
        if PADRAO_EMAIL.fullmatch(valor) is None:
            continue
        if PADRAO_EMAIL.fullmatch(f"{local}@{dominio}") is not None:
            continue
        separador = texto[m.end("local"):m.start("dominio")]
        achados.append({
            "valor": valor,
            "original": (
                local + separador + dominio
                + m.group("quebra") + continuacao
            ),
            "inicio": m.start(),
            "fim": m.end(),
        })
    return list({achado["valor"]: achado for achado in achados}.values())


def extrair_numeros_oficio(texto: str) -> list[str]:
    numeros = PADRAO_OFICIO.findall(texto)
    return list(dict.fromkeys(numero.strip() for numero in numeros))


def extrair_cartoes_validos(texto: str) -> list[str]:
    cartoes = []

    for ocorrencia in PADRAO_CARTAO.finditer(texto):
        candidato = ocorrencia.group(0)

        inicio = max(0, ocorrencia.start() - 60)
        fim = min(len(texto), ocorrencia.end() + 60)
        contexto = texto[inicio:fim]

        if CONTEXTO_CARTAO.search(contexto) and validar_luhn(candidato):
            cartoes.append(candidato)

    return list(dict.fromkeys(cartoes))


def extrair_telefones(texto: str) -> list[str]:
    achados = (
        m.group("com_rotulo") or m.group("sem_rotulo")
        for m in PADRAO_TELEFONE.finditer(texto)
    )
    return list(dict.fromkeys(v for v in achados if validar_telefone(v)))


def extrair_datas_nascimento(texto: str) -> list[str]:
    achados = (m.group("data") for m in PADRAO_NASCIMENTO.finditer(texto))
    return list(dict.fromkeys(
        v for v in achados if validar_data_nascimento(v)
    ))


def extrair_agencias(texto: str) -> list[str]:
    achados = (m.group("valor") for m in PADRAO_AGENCIA.finditer(texto))
    return list(dict.fromkeys(v for v in achados if validar_agencia(v)))


def extrair_contas(texto: str) -> list[str]:
    achados = (m.group("valor") for m in PADRAO_CONTA.finditer(texto))
    return list(dict.fromkeys(v for v in achados if validar_conta(v)))


def extrair_chaves_pix(texto: str) -> list[str]:
    achados = (m.group("valor") for m in PADRAO_PIX.finditer(texto))
    return list(dict.fromkeys(v for v in achados if validar_chave_pix(v)))


def extrair_ceps(texto: str) -> list[str]:
    achados = (
        m.group("rotulo") or m.group("sem_rotulo")
        for m in PADRAO_CEP.finditer(texto)
    )
    return list(dict.fromkeys(v for v in achados if validar_cep(v)))


def extrair_cnhs(texto: str) -> list[str]:
    achados = (m.group("valor") for m in PADRAO_CNH.finditer(texto))
    return list(dict.fromkeys(v for v in achados if validar_cnh(v)))


def extrair_titulos(texto: str) -> list[str]:
    achados = (m.group("valor") for m in PADRAO_TITULO.finditer(texto))
    return list(dict.fromkeys(v for v in achados if validar_titulo(v)))


def extrair_pis_nis(texto: str) -> list[str]:
    achados = (m.group("valor") for m in PADRAO_PIS_NIS.finditer(texto))
    return list(dict.fromkeys(v for v in achados if validar_pis_nis(v)))


def remover_colisoes(confirmados: set[tuple[str, str]]) -> set[tuple[str, str]]:
    """Um mesmo número não pode ser CNPJ e cartão ao mesmo tempo."""
    cnpjs = {valor for tipo, valor in confirmados if tipo == "CNPJ"}
    return {
        item for item in confirmados
        if not (item[0] == "CARTAO" and item[1] in cnpjs)
    }


def extrair_evidencias(texto: str):
    return {
        "emails": extrair_emails(texto),
        "emails_reparados": extrair_emails_reparados(texto),
        "emails_quebrados": extrair_emails_quebrados(texto),
        "cartoes_credito_validados": extrair_cartoes_validos(texto),
        "numeros_de_oficio": extrair_numeros_oficio(texto),
        "cpfs_validos": extrair_cpfs_validos(texto),
        "cnpjs_validos": extrair_cnpjs_validos(texto),
        "rgs_rotulados": extrair_rgs_rotulados(texto),
        "telefones": extrair_telefones(texto),
        "datas_nascimento": extrair_datas_nascimento(texto),
        "agencias_bancarias": extrair_agencias(texto),
        "contas_bancarias": extrair_contas(texto),
        "chaves_pix": extrair_chaves_pix(texto),
        "ceps": extrair_ceps(texto),
        "cnhs": extrair_cnhs(texto),
        "titulos": extrair_titulos(texto),
        "pis_nis": extrair_pis_nis(texto),
    }

def normalizar_digitos(valor: str) -> str:
    """Remove caracteres não numéricos de uma string."""
    if not valor:
        return ""
    return re.sub(r"\D+", "", str(valor))