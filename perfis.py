"""Níveis de exposição por domínio e por tipo de destinatário.

Os perfis são fixos no servidor; o cliente pode ajustar os níveis de cada
domínio antes de gerar o arquivo. Nada aqui decide o que é sensível: isso
continua sendo regex/Presidio (ou escolha explícita da pessoa).
"""

from dominios import DOMINIOS

NIVEIS = ("manter", "mascarar", "remover")

PERFIS = {
    "interno": {
        "nome": "Equipe interna",
        "niveis": {
            "pessoal": "manter",
            "sensivel": "remover",
            "financeiro": "mascarar",
            "comportamental": "mascarar",
        },
    },
    "auditoria": {
        "nome": "Auditoria",
        "niveis": {
            "pessoal": "mascarar",
            "sensivel": "remover",
            "financeiro": "manter",
            "comportamental": "remover",
        },
    },
    "externo": {
        "nome": "Público externo",
        "niveis": {dominio: "remover" for dominio in DOMINIOS},
    },
}


def publicos() -> list[dict]:
    """Cópia dos perfis para a API; o cliente nunca altera o original."""
    return [
        {"id": chave, "nome": valor["nome"], "niveis": dict(valor["niveis"])}
        for chave, valor in PERFIS.items()
    ]


def nivel_padrao(perfil: str, dominio: str) -> str:
    """Nível de um perfil; perfil desconhecido cai no mais restritivo."""
    return PERFIS.get(perfil, PERFIS["externo"])["niveis"].get(
        dominio, "remover"
    )


def validar_niveis(bruto: object, perfil: str) -> dict[str, str]:
    """Junta os ajustes do cliente com os padrões do perfil.

    Domínio ou nível desconhecido é recusado: aceitar um valor assim poderia
    deixar um dado visível por engano. O cliente só pode escolher entre os
    três níveis publicados.
    """
    if bruto is None:
        return dict(PERFIS.get(perfil, PERFIS["externo"])["niveis"])

    if not isinstance(bruto, dict):
        raise ValueError("Os níveis precisam ser um objeto JSON.")

    niveis = dict(PERFIS.get(perfil, PERFIS["externo"])["niveis"])
    for dominio, nivel in bruto.items():
        if dominio not in DOMINIOS or nivel not in NIVEIS:
            raise ValueError("Domínio ou nível desconhecido.")
        niveis[dominio] = nivel
    return niveis
