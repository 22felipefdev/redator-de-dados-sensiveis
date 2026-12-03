import re
from dataclasses import dataclass, field

from campos import extrair_campos
from regex_parser import *
from saude import extrair_dados_clinicos, intervalos_administrativos


# Tipos fixos: a classificação não depende mais de modelo externo. A ordem
# também define a ordem de apresentação no relatório (agrupada por risco).
TIPOS_E_RISCOS = (
    ("cpfs_validos", "CPF", "alto"),
    ("cnpjs_validos", "CNPJ", "alto"),
    ("cartoes_credito_validados", "Cartão de crédito", "alto"),
    ("rgs_rotulados", "RG", "alto"),
    ("cnhs", "CNH", "alto"),
    ("titulos", "Título", "alto"),
    ("pis_nis", "PIS/NIS", "alto"),
    ("ceps", "CEP", "medio"),
    ("agencias_bancarias", "Agência bancária", "alto"),
    ("contas_bancarias", "Conta bancária", "alto"),
    ("chaves_pix", "Chave PIX", "alto"),
    ("emails", "E-mail", "medio"),
    ("telefones", "Telefone", "medio"),
    ("datas_nascimento", "Data de nascimento", "medio"),
    ("numeros_de_oficio", "Número de ofício", "baixo"),
)


def _email_confirmada_presidio(valor: str) -> bool:
    """Confirma o endereço reunido com o mesmo reconhecedor do fluxo normal."""
    from presidio_detector import analisar_texto

    return any(
        resultado.entity_type == "EMAIL_ADDRESS"
        and valor[resultado.start:resultado.end] == valor
        for resultado in analisar_texto(valor)
    )


@dataclass
class ItemSensivel:
    dado: str
    tipo: str
    risco: str
    # Nome do campo quando o valor veio de "rótulo: valor". O rótulo fica
    # separado do dado: só `dado` pode ser censurado.
    rotulo: str | None = None
    revisar: bool = False
    # Texto exatamente como o OCR leu. A interface usa para localizar o trecho
    # no PDF e cobri-lo, já que o valor reparado pode não existir no documento.
    original: str | None = None
    inicio: int | None = None
    fim: int | None = None


@dataclass
class Relatorio:
    itens: list[ItemSensivel] = field(default_factory=list)
    # Sugestões locais (NER) ficam fora de `itens`: não são confirmação, não
    # entram no baseline e nunca chegam pré-marcadas ao cliente.
    revisar: list[ItemSensivel] = field(default_factory=list)


def cruzar_evidencias(texto, evidencias_regex, resultados_presidio):
    configuracao = {
        "EMAIL_ADDRESS": ("emails", lambda v: v.strip().casefold()),
        "BR_CPF": ("cpfs_validos", normalizar_digitos),
        "BR_CNPJ": ("cnpjs_validos", normalizar_cnpj),
        "BR_RG": ("rgs_rotulados", normalizar_codigo),
        "BR_CARTAO": ("cartoes_credito_validados", normalizar_digitos),
        "BR_NUMERO_OFICIO": (
            "numeros_de_oficio",
            lambda v: v.strip().casefold(),
        ),
        "BR_TELEFONE": ("telefones", normalizar_digitos),
        "BR_NASCIMENTO": ("datas_nascimento", normalizar_digitos),
        "BR_AGENCIA": ("agencias_bancarias", normalizar_digitos),
        "BR_CONTA": ("contas_bancarias", normalizar_digitos),
        "BR_PIX": ("chaves_pix", normalizar_digitos),
        "BR_CEP": ("ceps", normalizar_digitos),
        "BR_CNH": ("cnhs", normalizar_digitos),
        "BR_TITULO": ("titulos", normalizar_digitos),
        "BR_PIS_NIS": ("pis_nis", normalizar_digitos),
    }
    encontrados_presidio = {}
    for resultado in resultados_presidio:
        if resultado.entity_type not in configuracao:
            continue

        trecho = texto[resultado.start:resultado.end]

        if resultado.entity_type == "BR_RG":
            correspondencia = PADRAO_RG.search(trecho)
            if correspondencia:
                trecho = correspondencia.group(1)

        elif resultado.entity_type == "BR_NUMERO_OFICIO":
            correspondencia = PADRAO_OFICIO.search(trecho)
            if correspondencia:
                trecho = correspondencia.group(1)

        _, normalizar = configuracao[resultado.entity_type]
        encontrados_presidio.setdefault(
            resultado.entity_type, set()
        ).add(normalizar(trecho)
              )
    confirmadas = {}

    for entidade, (chave_regex, normalizar) in configuracao.items():
        valores_presidio = encontrados_presidio.get(entidade, set())

        confirmadas[chave_regex] = [
            valor
            for valor in evidencias_regex.get(chave_regex, [])
            if normalizar(valor) in valores_presidio
        ]

    # O CPF passa por validação de dígitos verificadores; o RG depende só do
    # rótulo. Se o OCR associar o rótulo RG ao mesmo CPF, manter os dois
    # contaria o dado duas vezes. O CPF prevalece.
    cpfs = {normalizar_digitos(v) for v in confirmadas.get("cpfs_validos", [])}
    confirmadas["rgs_rotulados"] = [
        valor
        for valor in confirmadas.get("rgs_rotulados", [])
        if normalizar_digitos(valor) not in cpfs
    ]

    cnpjs = {normalizar_cnpj(v) for v in confirmadas.get("cnpjs_validos", [])}
    confirmadas["cartoes_credito_validados"] = [
        valor for valor in confirmadas.get("cartoes_credito_validados", [])
        if normalizar_digitos(valor) not in cnpjs
    ]
    # Telefone colado e chave PIX numérica podem ser o mesmo CPF; o CPF
    # prevalece, como no RG — o dado continua censurado, só muda o rótulo.
    confirmadas["telefones"] = [
        valor for valor in confirmadas.get("telefones", [])
        if normalizar_digitos(valor) not in cpfs
    ]
    confirmadas["chaves_pix"] = [
        valor for valor in confirmadas.get("chaves_pix", [])
        if normalizar_digitos(valor) not in cpfs
    ]
    # CNH, título e PIS/NIS têm o mesmo tamanho do CPF. Se o OCR associar o
    # rótulo errado, o CPF prevalece: o dado continua censurado uma só vez.
    for chave in ("cnhs", "titulos", "pis_nis"):
        confirmadas[chave] = [
            valor for valor in confirmadas.get(chave, [])
            if normalizar_digitos(valor) not in cpfs
        ]
    # E-mails reparados não têm '@' no OCR: não dependem do Presidio.
    confirmadas["emails_reparados"] = [
        email["valor"]
        for email in evidencias_regex.get("emails_reparados", [])
        if email.get("revisar", True)
    ]

    # E-mails partidos em duas linhas só entram se o endereço reunido passar
    # pelo Presidio. A regex sozinha não decide: as duas camadas concordam.
    confirmadas["emails_quebrados"] = [
        email["valor"]
        for email in evidencias_regex.get("emails_quebrados", [])
        if _email_confirmada_presidio(email["valor"])
    ]

    return confirmadas


def _chave_revisao(valor: str) -> str:
    """Comparação tolerante à pontuação, sem alterar o valor devolvido."""
    return re.sub(r"\W", "", valor, flags=re.UNICODE).casefold()


def chave_do_achado(tipo: str, dado: str) -> tuple[str, str]:
    if tipo == "CPF" and PADRAO_CPF.fullmatch(dado):
        return tipo, normalizar_digitos(dado)
    return tipo, dado.casefold()


def identificar_dados_sensiveis(
        texto: str,
        evidencias_regex=None,
        resultados_presidio=None,
        com_revisar: bool = False,
) -> Relatorio:
    """Monta o relatório só com o que a regex e o Presidio confirmaram.

    Nenhum valor é inferido: quando o OCR não leu o '@', o e-mail reparado
    entra com revisar=True para ser conferido por uma pessoa.
    """
    if evidencias_regex is None:
        evidencias_regex = extrair_evidencias(texto)

    if resultados_presidio is None:
        resultados_presidio = []

    confirmadas = cruzar_evidencias(
        texto,
        evidencias_regex,
        resultados_presidio,
    )

    grupos = TIPOS_E_RISCOS + (
        ("emails_reparados", "E-mail", "medio"),
        ("emails_quebrados", "E-mail", "medio"),
    )
    relatorio = Relatorio()
    vistos = set()
    originais = {
        email["valor"]: email.get("original")
        for chave in ("emails_reparados", "emails_quebrados")
        for email in evidencias_regex.get(chave, [])
    }

    for chave, tipo, risco in grupos:
        revisar = chave in ("emails_reparados", "emails_quebrados")
        for valor in confirmadas.get(chave, []):
            dado = str(valor).strip()
            identificador = chave_do_achado(tipo, dado)
            if not dado or identificador in vistos:
                continue
            vistos.add(identificador)
            relatorio.itens.append(
                ItemSensivel(
                    dado=dado,
                    tipo=tipo,
                    risco=risco,
                    revisar=revisar,
                    original=originais.get(dado) if revisar else None,
                )
            )
    ja_confirmados = {_chave_revisao(item.dado) for item in relatorio.itens}
    for campo in extrair_campos(texto):
        chave = _chave_revisao(campo["dado"])
        if not chave or chave in ja_confirmados:
            continue
        ja_confirmados.add(chave)
        relatorio.itens.append(
            ItemSensivel(
                dado=campo["dado"],
                tipo=campo["tipo"],
                risco=campo["risco"],
                rotulo=campo.get("rotulo"),
                revisar=campo["revisar"],
                inicio=campo["inicio"],
                fim=campo["fim"],
            )
        )

    administrativos = intervalos_administrativos(texto)
    for inicio, fim in extrair_dados_clinicos(texto, administrativos):
        dado = texto[inicio:fim]
        chave = _chave_revisao(dado)
        if chave not in ja_confirmados:
            ja_confirmados.add(chave)
            relatorio.itens.append(ItemSensivel(
                dado=dado, tipo="SAUDE", risco="alto", inicio=inicio, fim=fim,
            ))

    if com_revisar:
        # Importe tardio: o baseline e a censura não pagam pelo NER.
        from presidio_detector import analisar_entidades_locais

        ja_vistos = {
            _chave_revisao(valor) for item in relatorio.itens
            for valor in (item.dado, item.original) if valor
        }
        spans_confirmados = administrativos + [
            (item.inicio, item.fim) for item in relatorio.itens
            if item.inicio is not None and item.fim is not None
        ]
        for email in extrair_emails_provaveis(texto):
            dado = email["valor_ocr"]
            chave = _chave_revisao(dado)
            if chave in ja_vistos or any(
                email["inicio"] < fim and inicio < email["fim"] for inicio, fim in spans_confirmados
            ):
                continue
            ja_vistos.add(chave)
            relatorio.revisar.append(ItemSensivel(
                dado=dado, tipo="E-mail", risco="medio", revisar=True,
                inicio=email["inicio"], fim=email["fim"],
            ))
        for valor in extrair_cpfs_invalidos(texto):
            chave = _chave_revisao(valor)
            if chave in ja_vistos:
                continue
            ja_vistos.add(chave)
            relatorio.revisar.append(
                ItemSensivel(
                    dado=valor,
                    tipo="CPF",
                    risco="alto",
                    revisar=True,
                )
            )
        for entidade in analisar_entidades_locais(texto):
            chave = _chave_revisao(entidade["dado"])
            if not chave or chave in ja_vistos:
                continue
            if any(entidade["inicio"] < fim and inicio < entidade["fim"]
                   for inicio, fim in spans_confirmados):
                continue
            ja_vistos.add(chave)
            relatorio.revisar.append(
                ItemSensivel(
                    dado=entidade["dado"],
                    tipo=entidade["tipo"],
                    risco="medio",
                    revisar=True,
                    inicio=entidade["inicio"],
                    fim=entidade["fim"],
                )
            )

    return relatorio
