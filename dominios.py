"""Classificação dos dados encontrados nos quatro domínios pedidos pela DPO."""

DOMINIOS = ("pessoal", "sensivel", "financeiro", "comportamental")

# Tipos que o detector e as sugestões contextuais podem devolver. Um tipo
# ainda não mapeado cai em "sensivel": é melhor classificar como mais
# restritivo do que deixar o dado fora do grupo correto no painel.
_PESSOAIS = frozenset({
    "CPF",
    "CNPJ",
    "RG",
    "CNH",
    "Título",
    "PIS/NIS",
    "CEP",
    "E-mail",
    "Telefone",
    "Data de nascimento",
    "Número de ofício",
    "NOME_PESSOA",
    "ENDERECO",
    "TELEFONE",
    "SEXO",
    "DATA_NASCIMENTO",
    "REGISTRO_PROFISSIONAL",
    "ESTADO_CIVIL",
    # Campos de formulário que o extrator rotulado devolve.
    "Idade",
    "Signo",
    "Nome da mãe",
    "Nome do pai",
    "Bairro",
    "Cidade",
    "Estado (UF)",
    "Logradouro",
    "Número do endereço",
    "Profissão",
})

_FINANCEIROS = frozenset({
    "Cartão de crédito",
    "Agência bancária",
    "Conta bancária",
    "Chave PIX",
})

_SENSIVEIS = frozenset({
    "SAUDE",
    "RELIGIAO",
    "POLITICA",
    "SINDICATO",
    "SEXUALIDADE",
    "ORIENTACAO_SEXUAL",
    "PLANEJAMENTO_FAMILIAR",
    "GENETICO_BIOMETRICO",
    "ETNIA_RACA",
    "FILIACAO",
    "MENOR_IDADE",
    "PLANO_SAUDE",
})

# Reservado para a futura coleta de dados comportamentais; hoje nada emite
# esses tipos, mas o painel já sabe onde agrupá-los.
_COMPORTAMENTAIS = frozenset({
    "COMPORTAMENTAL",
    "LOCALIZACAO",
    "NAVEGACAO",
    "HISTORICO_NAVEGACAO",
    "COOKIES",
    "IDENTIFICADOR_ONLINE",
})

_MAPA = {
    tipo.casefold(): dominio
    for dominio, tipos in (
        ("pessoal", _PESSOAIS),
        ("sensivel", _SENSIVEIS),
        ("financeiro", _FINANCEIROS),
        ("comportamental", _COMPORTAMENTAIS),
    )
    for tipo in tipos
}


def dominio_de(tipo: str | None) -> str:
    """Devolve o domínio de um tipo; tipo desconhecido vai para sensível."""
    if not tipo:
        return "sensivel"
    return _MAPA.get(tipo.strip().casefold(), "sensivel")
