import re

from presidio_analyzer import AnalyzerEngine, Pattern, PatternRecognizer
from presidio_analyzer.nlp_engine import NlpEngineProvider

from campos import (
    e_rotulo_conhecido,
    e_rotulo_sozinho,
    inicio_do_valor,
    separar_rotulo,
)
from ocr import verificar_tamanho_texto
from layout import estrutura_do_pdf, sugestao_estrutural
from regex_parser import *

config = {
    "nlp_engine_name": "spacy",
    "models": [
        {"lang_code": "pt", "model_name": "pt_core_news_sm"},
    ]
}
provedor_nlp = NlpEngineProvider(nlp_configuration=config)
motor_nlp = provedor_nlp.create_engine()

analisador = AnalyzerEngine(
    nlp_engine=motor_nlp,
    supported_languages=["pt", "en"],
)

reconhecedor_email = PatternRecognizer(
    supported_entity="EMAIL_ADDRESS",
    supported_language="pt",
    patterns=[
        Pattern(
            name="email",
            regex=PADRAO_EMAIL.pattern,
            score=0.85,
        )
    ],
    context=["email", "e-mail", "correio", "contato"],
)
analisador.registry.add_recognizer(reconhecedor_email)

reconhecedor_cpf = PatternRecognizer(
    supported_entity="BR_CPF",
    supported_language="pt",
    patterns=[
        Pattern(
            name="cpf",
            regex=PADRAO_CPF.pattern,
            score=0.5,
        )
    ],
    context=["cpf", "pessoa", "fisica", "física", "contribuinte"],
)
analisador.registry.add_recognizer(reconhecedor_cpf)
reconhecedor_cnpj = PatternRecognizer(
    supported_entity="BR_CNPJ",
    supported_language="pt",
    patterns=[
        Pattern(
            name="cnpj",
            regex=PADRAO_CNPJ.pattern,
            score=0.5,
        ),
        Pattern(
            name="cnpj_ruidoso",
            regex=PADRAO_CNPJ_RUIDOSO.pattern,
            score=0.5,
        ),
    ],
    context=["cnpj", "empresa", "empresarial", "juridica", "jurídica", "inscricao", "inscrição"],
)
analisador.registry.add_recognizer(reconhecedor_cnpj)
reconhecedor_rg = PatternRecognizer(
    supported_entity="BR_RG",
    supported_language="pt",
    patterns=[
        Pattern(
            name="rg",
            regex=PADRAO_RG.pattern,
            score=0.5,
        )
    ],
    context=["rg", "identidade", "geral", "registro", "documento", "emissor"],
)
analisador.registry.add_recognizer(reconhecedor_rg)

reconhecedor_cartao = PatternRecognizer(
    supported_entity="BR_CARTAO",
    supported_language="pt",
    patterns=[
        Pattern(
            name="cartao",
            regex=PADRAO_CARTAO.pattern,
            score=0.3,
        )
    ],
    context=[
        "cartao", "cartão", "credito", "crédito",
        "visa", "mastercard", "master", "elo", "amex",
        "validade", "cvv", "titular",
    ],
)
analisador.registry.add_recognizer(reconhecedor_cartao)

reconhecedor_oficio = PatternRecognizer(
    supported_entity="BR_NUMERO_OFICIO",
    supported_language="pt",
    patterns=[
        Pattern(
            name="numero_oficio",
            regex=PADRAO_OFICIO.pattern,
            score=0.5,
        )
    ],
    context=["oficio", "ofício", "expediente", "correspondencia", "correspondência"],
)
analisador.registry.add_recognizer(reconhecedor_oficio)

# --- P2: os mesmos padrões do regex_parser, para a detecção exigir os dois
# lados. Cada entidade reutiliza o PADRAO_* literal para regex e Presidio
# nunca divergirem.
reconhecedor_telefone = PatternRecognizer(
    supported_entity="BR_TELEFONE",
    supported_language="pt",
    patterns=[
        Pattern(name="telefone", regex=PADRAO_TELEFONE.pattern, score=0.5),
    ],
    context=["telefone", "celular", "fone", "whatsapp", "tel"],
)
analisador.registry.add_recognizer(reconhecedor_telefone)

reconhecedor_nascimento = PatternRecognizer(
    supported_entity="BR_NASCIMENTO",
    supported_language="pt",
    patterns=[
        Pattern(name="nascimento", regex=PADRAO_NASCIMENTO.pattern, score=0.5),
    ],
    context=["nascimento", "nasc", "dn", "data"],
)
analisador.registry.add_recognizer(reconhecedor_nascimento)

reconhecedor_agencia = PatternRecognizer(
    supported_entity="BR_AGENCIA",
    supported_language="pt",
    patterns=[
        Pattern(name="agencia", regex=PADRAO_AGENCIA.pattern, score=0.5),
    ],
    context=["agencia", "agência", "banco", "correntista"],
)
analisador.registry.add_recognizer(reconhecedor_agencia)

reconhecedor_conta = PatternRecognizer(
    supported_entity="BR_CONTA",
    supported_language="pt",
    patterns=[
        Pattern(name="conta", regex=PADRAO_CONTA.pattern, score=0.5),
    ],
    context=["conta", "corrente", "c/c", "banco"],
)
analisador.registry.add_recognizer(reconhecedor_conta)

reconhecedor_pix = PatternRecognizer(
    supported_entity="BR_PIX",
    supported_language="pt",
    patterns=[
        Pattern(name="pix", regex=PADRAO_PIX.pattern, score=0.5),
    ],
    context=["pix", "chave", "pagamento", "transferencia", "transferência"],
)
analisador.registry.add_recognizer(reconhecedor_pix)

# Os quatro documentos adicionais usam exatamente os mesmos padrões do
# regex_parser: a detecção só confirma quando as duas camadas concordam.
for nome_entidade, padrao, contexto in (
    ("BR_CEP", PADRAO_CEP, ["cep", "endereco", "endereço", "postal", "logradouro"]),
    ("BR_CNH", PADRAO_CNH, ["cnh", "habilitacao", "habilitação", "motorista"]),
    ("BR_TITULO", PADRAO_TITULO, ["titulo", "título", "eleitor", "eleitoral"]),
    ("BR_PIS_NIS", PADRAO_PIS_NIS, ["pis", "pasep", "nis", "nit", "social"]),
):
    analisador.registry.add_recognizer(
        PatternRecognizer(
            supported_entity=nome_entidade,
            supported_language="pt",
            patterns=[Pattern(name=nome_entidade.lower(), regex=padrao.pattern, score=0.5)],
            context=contexto,
        )
    )


# Rótulos de telefone na mesma linha: um número com DDD também pode passar no
# Luhn quando tem 13 dígitos, então a validação matemática sozinha não basta.
ROTULO_TELEFONE = re.compile(
    r"telefone|telefonia|celular|fone|phone|whatsapp|\btel\b",
    re.IGNORECASE,
)


def analisar_texto(texto: str):
    verificar_tamanho_texto(texto)
    resultados = analisador.analyze(
        text=texto,
        language="pt",
        entities=[
            "EMAIL_ADDRESS",
            "BR_CPF",
            "BR_CNPJ",
            "BR_RG",
            "BR_CARTAO",
            "BR_NUMERO_OFICIO",
            "BR_TELEFONE",
            "BR_NASCIMENTO",
            "BR_AGENCIA",
            "BR_CONTA",
            "BR_PIX",
            "BR_CEP",
            "BR_CNH",
            "BR_TITULO",
            "BR_PIS_NIS",
        ],
    )
    resultados_validos = []

    for resultado in resultados:
        trecho = texto[resultado.start:resultado.end]

        if resultado.entity_type == "BR_CPF" and not validar_cpf(trecho):
            continue

        if resultado.entity_type == "BR_CNPJ" and not validar_cnpj(trecho):
            continue

        if resultado.entity_type == "BR_CARTAO":
            inicio_linha = texto.rfind("\n", 0, resultado.start) + 1
            if ROTULO_TELEFONE.search(texto[inicio_linha:resultado.start]):
                continue
            if not validar_luhn(trecho):
                continue

        if resultado.entity_type == "BR_TELEFONE":
            if not validar_telefone(trecho):
                continue

        if resultado.entity_type == "BR_NASCIMENTO":
            correspondencia = PADRAO_NASCIMENTO.search(trecho)
            if not (
                correspondencia
                and validar_data_nascimento(correspondencia.group("data"))
            ):
                continue

        if resultado.entity_type in ("BR_AGENCIA", "BR_CONTA", "BR_PIX"):
            padrao, validar = {
                "BR_AGENCIA": (PADRAO_AGENCIA, validar_agencia),
                "BR_CONTA": (PADRAO_CONTA, validar_conta),
                "BR_PIX": (PADRAO_PIX, validar_chave_pix),
            }[resultado.entity_type]
            correspondencia = padrao.search(trecho)
            if not (
                correspondencia and validar(correspondencia.group("valor"))
            ):
                continue

        if resultado.entity_type in (
            "BR_CEP", "BR_CNH", "BR_TITULO", "BR_PIS_NIS",
        ):
            padrao, validar = {
                "BR_CEP": (PADRAO_CEP, validar_cep),
                "BR_CNH": (PADRAO_CNH, validar_cnh),
                "BR_TITULO": (PADRAO_TITULO, validar_titulo),
                "BR_PIS_NIS": (PADRAO_PIS_NIS, validar_pis_nis),
            }[resultado.entity_type]
            correspondencia = padrao.search(trecho)
            if not correspondencia:
                continue
            if resultado.entity_type == "BR_CEP":
                valor = (
                    correspondencia.group("rotulo")
                    or correspondencia.group("sem_rotulo")
                )
            else:
                valor = correspondencia.group("valor")
            if not validar(valor):
                continue

        resultados_validos.append(resultado)

    return resultados_validos


# O NER é o modelo local de idioma já instalado: nada sai do servidor e nenhum
# nome de provedor/modelo é devolvido na resposta da API.
TIPOS_NER = {"PERSON": "NOME_PESSOA", "LOCATION": "LOCALIZACAO"}


def _limpar_entidade_local(
    trecho: str,
    texto: str,
    inicio: int,
    fim: int,
) -> tuple[str, int] | None:
    """Extrai só o valor de uma entidade do NER, nunca o rótulo.

    O NER às vezes devolve o nome do campo ("Peso", "Altura"), junta a linha
    seguinte ("Maria...\\nCPF") ou uma sigla de duas letras. Nada disso é dado
    suficiente para censurar: o valor é o que sobra depois do rótulo.
    """
    primeira = (trecho or "").split("\n", 1)[0]
    linha = primeira.strip()
    if not linha:
        return None

    # Um trecho multi-linha é cortado na primeira linha: a linha seguinte pode
    # ser o rótulo de outro campo, não continuação do nome.
    deslocamento = len(primeira) - len(primeira.lstrip())
    inicio_linha = inicio + deslocamento
    fim_linha = inicio_linha + len(linha)

    separado = separar_rotulo(linha)
    if separado is not None:
        rotulo, linha, corte = separado
        # Campo conhecido já é tratado pelo extrator de campos; repetir aqui
        # criaria uma sugestão com o tipo errado.
        if e_rotulo_conhecido(rotulo):
            return None
        inicio_linha += corte

    inicio_valor = inicio_do_valor(texto, inicio_linha)
    linha = linha[inicio_valor - inicio_linha:]
    if e_rotulo_sozinho(linha, texto, inicio_valor, fim_linha):
        return None

    sem_prefixo = linha.lstrip(" \t.,;:")
    inicio_valor += len(linha) - len(sem_prefixo)
    linha = sem_prefixo.rstrip(" \t.,;:")
    if not re.search(r"[^\W\d_]", linha, re.UNICODE):
        return None
    # Siglas de duas letras são ambíguas demais para virar sugestão; o campo
    # rotulado (ex.: "Estado: PE") continua sendo confirmado pelo extrator.
    if len(re.sub(r"[^\w]", "", linha, flags=re.UNICODE)) < 3:
        return None
    if e_rotulo_conhecido(linha):
        return None
    return linha, inicio_valor


def analisar_entidades_locais(texto: str) -> list[dict]:
    """Pessoas e lugares vistos localmente, apenas para revisão humana."""
    verificar_tamanho_texto(texto)
    estrutura = estrutura_do_pdf(texto)
    resultados = analisador.analyze(
        text=texto,
        language="pt",
        entities=list(TIPOS_NER),
    )
    limpas = []
    for resultado in resultados:
        if resultado.entity_type not in TIPOS_NER:
            continue
        valor = _limpar_entidade_local(
            texto[resultado.start:resultado.end],
            texto,
            resultado.start,
            resultado.end,
        )
        if valor is None:
            continue
        dado, inicio = valor
        fim = inicio + len(dado)
        tipo = TIPOS_NER[resultado.entity_type]
        if sugestao_estrutural(texto, inicio, fim, tipo, estrutura):
            continue
        limpas.append(
            {
                "tipo": tipo,
                "dado": dado,
                "inicio": inicio,
                "fim": fim,
            }
        )
    return limpas
