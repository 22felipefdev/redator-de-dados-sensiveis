import re
import unicodedata
from itertools import islice
# rotulos de valor
def sem_acento(texto: str) -> str:
    return "".join(
        caractere
        for caractere in unicodedata.normalize("NFD", texto)
        if unicodedata.category(caractere) != "Mn"
    )


def normalizar_rotulo(texto: str) -> str:
    """'Nome da Mãe :' -> 'nome da mae'."""
    texto = sem_acento(texto or "").casefold()
    texto = re.sub(r"[\s.:\-–=]+$", "", texto.strip())
    texto = re.sub(r"^(?:o|a|os|as)\s+", "", texto)
    return re.sub(r"\s+", " ", texto)


def _limpar_valor(valor: str) -> str:
    """Corta o valor no fim da coluna (2+ espaços) e em separadores de tabela."""
    valor = (valor or "").strip()
    valor = re.split(r"\t|\s{2,}|\s+\|\s+", valor)[0]
    return valor.strip(" .;,")

# tipo
SIGNOS = {
    "aries", "touro", "gemeos", "cancer", "leao", "virgem", "libra",
    "escorpiao", "sagitario", "capricornio", "aquario", "peixes",
}

UFS = {
    "AC", "AL", "AP", "AM", "BA", "CE", "DF", "ES", "GO", "MA", "MT", "MS",
    "MG", "PA", "PB", "PR", "PE", "PI", "RJ", "RN", "RS", "RO", "RR", "SC",
    "SP", "SE", "TO",
}

NOMES_ESTADOS = {
    "acre": "AC", "alagoas": "AL", "amapa": "AP", "amazonas": "AM",
    "bahia": "BA", "ceara": "CE", "distrito federal": "DF",
    "espirito santo": "ES", "goias": "GO", "maranhao": "MA",
    "mato grosso": "MT", "mato grosso do sul": "MS", "minas gerais": "MG",
    "para": "PA", "paraiba": "PB", "parana": "PR", "pernambuco": "PE",
    "piaui": "PI", "rio de janeiro": "RJ", "rio grande do norte": "RN",
    "rio grande do sul": "RS", "rondonia": "RO", "roraima": "RR",
    "santa catarina": "SC", "sao paulo": "SP", "sergipe": "SE",
    "tocantins": "TO",
}

_PALAVRAS_QUE_NAO_SAO_NOME = {
    "nome", "idade", "endereco", "cidade", "estado", "pais", "bairro",
    "telefone", "celular", "email", "senha", "signo", "altura", "peso",
    "masculino", "feminino", "solteiro", "solteira", "casado", "casada",
    "viuvo", "viuva", "divorciado", "divorciada", "nao", "sim", "n/a",
}
def validar_nome(valor: str) -> bool:
    if not re.fullmatch(r"[A-Za-zÀ-ÿ' .\-]{3,70}", valor):
        return False
    partes = [p for p in re.split(r"\s+", valor) if p]
    if len(partes) < 2:
        return False
    return not any(p.casefold() in _PALAVRAS_QUE_NAO_SAO_NOME for p in partes)


def validar_nome_rotulado(valor: str) -> bool:
    """Nome depois de rótulo explícito ("Nome: Ana"), inclusive uma palavra.

    O separador já indica onde começa o valor; exigir nome completo aqui
    deixaria nomes de uma palavra sem confirmação. Ainda recusa o próprio
    rótulo, categorias soltas e valores curtos demais.
    """
    if not re.fullmatch(r"[A-Za-zÀ-ÿ' .\-]{2,70}", valor):
        return False
    partes = [p for p in re.split(r"\s+", valor) if p]
    if not partes or e_rotulo_conhecido(valor):
        return False
    if len(partes) == 1:
        if len(partes[0]) < 3:
            return False
        if partes[0].casefold() in _PALAVRAS_QUE_NAO_SAO_NOME:
            return False
    return True


def validar_idade(valor: str) -> bool:
    encontrado = re.search(r"\b(\d{1,3})\b", valor)
    return bool(encontrado and 0 <= int(encontrado.group(1)) <= 130)


def validar_signo(valor: str) -> bool:
    return sem_acento(valor).strip().casefold() in SIGNOS


def validar_senha(valor: str) -> bool:
    return 4 <= len(valor) <= 64 and " " not in valor


def validar_altura(valor: str) -> bool:
    numero = re.search(r"\d+(?:[.,]\d+)?", valor)
    if not numero:
        return False
    medida = float(numero.group(0).replace(",", "."))
    return 0.3 <= medida <= 2.5 or 30 <= medida <= 250


def validar_peso(valor: str) -> bool:
    numero = re.search(r"\d+(?:[.,]\d+)?", valor)
    if not numero:
        return False
    medida = float(numero.group(0).replace(",", "."))
    return 1 <= medida <= 400


def validar_tipo_sanguineo(valor: str) -> bool:
    texto = sem_acento(valor).upper().replace(" ", "")
    texto = texto.replace("POSITIVO", "+").replace("NEGATIVO", "-")
    return bool(re.fullmatch(r"(?:A|B|AB|O)[+-]", texto))


def validar_sexo(valor: str) -> bool:
    """Só o valor civil; "F"/"M" soltos casariam com qualquer letra no PDF."""
    return normalizar_rotulo(valor) in {"masculino", "feminino"}


def validar_cor(valor: str) -> bool:
    """Categorias usadas em formulário (IBGE); cor de olho/pele não entra."""
    return normalizar_rotulo(valor) in {
        "branca", "preta", "parda", "amarela", "indigena", "indígena",
        "negro", "negra", "pardo", "branco",
    }


def validar_uf(valor: str) -> bool:
    if valor.strip().upper() in UFS:
        return True
    return normalizar_rotulo(valor) in NOMES_ESTADOS


def validar_texto_curto(valor: str) -> bool:
    return 2 <= len(valor) <= 60


def validar_logradouro(valor: str) -> bool:
    return bool(re.match(r"(?i)(rua|r\.|avenida|av\.|travessa|alameda|praça|praca|rodovia|estrada)\b", valor))
CAMPOS = (
    ("NOME_PESSOA", "alto", validar_nome, False,
     ("nome completo", "nome do paciente", "nome do titular", "nome do cliente",
      "nome", "paciente", "titular", "cliente")),
    # Nome do familiar: só o nome, nunca o rótulo "Mãe"/"Pai".
    ("Nome da mãe", "alto", validar_nome, False,
     ("nome da mae", "mae", "nome materno")),
    ("Nome do pai", "alto", validar_nome, False,
     ("nome do pai", "pai", "nome paterno")),
    ("Idade", "medio", validar_idade, False, ("idade", "anos de idade")),
    ("Signo", "baixo", validar_signo, False, ("signo", "signo do zodiaco", "zodiaco")),
    ("Senha", "alto", validar_senha, False,
     ("senha", "password", "passwd", "senha de acesso", "senha do sistema")),
    ("Altura", "medio", validar_altura, False, ("altura", "estatura")),
    ("Peso", "medio", validar_peso, False, ("peso", "peso corporal")),
    ("Tipo sanguíneo", "alto", validar_tipo_sanguineo, False,
     ("tipo sanguineo", "grupo sanguineo", "sangue", "abo", "rh")),
    ("Estado (UF)", "baixo", validar_uf, False,
     ("estado", "uf", "unidade federativa", "estado de residencia")),
    ("Logradouro", "medio", validar_logradouro, False,
     ("logradouro", "rua", "nome da rua", "endereco residencial")),
    ("Número do endereço", "medio", lambda v: bool(re.fullmatch(r"\d{1,6}[A-Za-z]?", v)), False,
     ("numero", "n", "no", "nº", "numero do endereco")),
    ("Bairro", "medio", validar_texto_curto, False, ("bairro",)),
    ("Cidade", "medio", validar_texto_curto, False, ("cidade", "municipio")),
    ("Endereço", "medio", validar_texto_curto, False,
     ("endereco", "endereco completo", "domicilio")),
    ("Estado civil", "medio", validar_texto_curto, False, ("estado civil",)),
    ("Sexo", "medio", validar_sexo, False, ("sexo", "genero")),
    ("Cor", "alto", validar_cor, False, ("cor", "cor da pele", "raca", "etnia")),
    ("Profissão", "medio", validar_texto_curto, False, ("profissao", "ocupacao", "cargo")),
)

# Rótulo normalizado -> (tipo, risco, validador, revisar)
_INDICE: dict[str, tuple] = {}
for _tipo, _risco, _validador, _revisar, _sinonimos in CAMPOS:
    for _sinonimo in _sinonimos:
        _INDICE[normalizar_rotulo(_sinonimo)] = (_tipo, _risco, _validador, _revisar)

# Ordem decrescente de tamanho evita que "nome" capture "nome da mae".
_ROTULOS_ORDENADOS = sorted(_INDICE, key=len, reverse=True)
_TIPOS_DE_NOME = {"NOME_PESSOA", "Nome da mãe", "Nome do pai"}

# Rótulos que só valem com separador explícito (":", "="). Sem ele, a palavra
# seguinte pode ser o começo de uma frase ("Paciente compareceu...") e não um
# valor de formulário; nesses casos a detecção fica com regex/Presidio.
_SO_COM_SEPARADOR = frozenset({
    "nome completo", "nome do paciente", "nome do titular", "nome do cliente",
    "nome", "paciente", "titular", "cliente",
    "nome da mae", "mae", "nome materno",
    "nome do pai", "pai", "nome paterno",
    "endereco", "endereco completo", "domicilio",
    "profissao", "ocupacao", "cargo",
    "estado civil",
})

_PADRAO_ROTULO_VALOR = re.compile(
    r"^\s*(?P<rotulo>[^:=\t]{2,45}?)[ ]*[:=\t]\s*(?P<valor>.*?)\s*$"
)

def _tipo_do_rotulo(rotulo: str):
    chave = normalizar_rotulo(rotulo)
    if chave in _INDICE:
        return _INDICE[chave]
    for candidato in _ROTULOS_ORDENADOS:
        if chave.startswith(candidato + " "):
            return _INDICE[candidato]
    return None
def _prefixo_rotulado(linha: str):
    """Maior prefixo da linha que é rótulo conhecido.

    Devolve ``(definição, valor, offset, rótulo, delimitado)``. Tenta de 6 palavras para 1,
    então "Tipo sanguíneo O+" vira o rótulo "tipo sanguineo" e o valor "O+",
    não o rótulo "tipo" e o valor "sanguíneo O+". O separador solto
    ("Bairro - Centro") não faz parte do valor: o deslocamento já aponta para
    a primeira letra do dado.
    """
    palavras = list(re.finditer(r"\S+", linha))
    for corte in range(min(6, len(palavras) - 1), 0, -1):
        prefixo = linha[: palavras[corte - 1].end()]
        # Aqui o rótulo precisa casar inteiro: o corte é no espaço, então um
        # prefixo mais longo que o rótulo absorveria parte do valor
        # ("Nome do Pai - Joao" não é o rótulo "nome do pai").
        chave = normalizar_rotulo(prefixo)
        resto = linha[palavras[corte - 1].end():]
        explicito = bool(re.match(r"\s*[-–—:=]", resto))
        definicao = _INDICE.get(chave)
        if definicao is None:
            continue
        inicio_valor = palavras[corte].start()
        while inicio_valor < len(linha) and linha[inicio_valor] in " \t-–—:=":
            inicio_valor += 1
        valor = linha[inicio_valor:]
        if chave in _SO_COM_SEPARADOR and not explicito:
            # Em "Nome Nome Felipe", a repetição delimita o campo mesmo sem ':'.
            _, repeticao = _retirar_rotulo_repetido(prefixo, valor)
            if not repeticao:
                continue
            explicito = True
        return definicao, valor, inicio_valor, prefixo.strip(), explicito
    return None


# --- Forma genérica do campo: rótulo + separador + valor -----------------
# Não é uma lista de rótulos: a forma é que separa "Peso: 20kg" de uma frase.
# NER e IA usam esta regra para devolver o valor, nunca o rótulo que o nomeia.
_SEPARADOR_DE_ROTULO = r"(?:[:=–—\t]|\s[-–—]\s)"
_PADRAO_ROTULO_GENERICO = re.compile(
    rf"^\s*(?P<rotulo>[^\n:=\t\u2013\u2014]{{1,40}}?)[ ]*"
    rf"(?P<separador>{_SEPARADOR_DE_ROTULO})\s*"
    r"(?P<valor>\S(?:.*?\S)?)\s*$",
    re.DOTALL,
)
_PREFIXO_ROTULO_REPETIDO = re.compile(
    rf"(?P<rotulo>[^\n:=–—]{{1,40}}?)\s*{_SEPARADOR_DE_ROTULO}\s*(?=\S)"
)
_ESPACO_HORIZONTAL = re.compile(r"[ \t]+")

# Esquemas de URL têm ":" mas não são campos de formulário.
_PALAVRAS_DE_ESQUEMA = frozenset({"http", "https", "ftp", "mailto", "www"})


def _rotulo_generico_valido(rotulo: str) -> bool:
    """Aceita 1 a 5 palavras sem dígitos: a forma de um rótulo, não um texto."""
    rotulo = rotulo.strip()
    palavras = rotulo.split()
    if not 1 <= len(palavras) <= 5:
        return False
    if any(re.search(r"\d", palavra) for palavra in palavras):
        return False
    if not all(
        re.search(r"[^\W\d_]", palavra, re.UNICODE)
        for palavra in palavras
    ):
        return False
    return rotulo.casefold() not in _PALAVRAS_DE_ESQUEMA


def _separar_rotulo_explicito(trecho: str):
    """Devolve ``(rótulo, valor, deslocamento)`` quando há campo no trecho.

    O deslocamento aponta para a primeira letra do valor dentro do trecho.
    A regra é de forma, não de vocabulário: qualquer rótulo curto seguido de
    separador explícito serve. É isso que impede o rótulo de virar o dado.
    """
    encontrado = _PADRAO_ROTULO_GENERICO.match(trecho or "")
    if not encontrado:
        return None
    rotulo = encontrado.group("rotulo").strip()
    if not _rotulo_generico_valido(rotulo):
        return None
    valor = encontrado.group("valor").strip()
    if not valor or valor.startswith("//"):
        return None
    return rotulo, valor, encontrado.start("valor")


def _retirar_rotulo_repetido(rotulo: str, valor: str) -> tuple[str, int]:
    """Retira um rótulo repetido e mantém o deslocamento no texto original."""
    chave = normalizar_rotulo(rotulo)
    definicao = _INDICE.get(chave)
    nome = definicao is not None and definicao[0] in _TIPOS_DE_NOME
    rotulos = {chave, "nome"} if nome and chave.startswith("nome ") else {chave}
    limite = len(chave.split())
    deslocamento = 0
    while deslocamento < len(valor):
        repeticao = _PREFIXO_ROTULO_REPETIDO.match(valor, deslocamento)
        if repeticao and normalizar_rotulo(repeticao.group("rotulo")) in rotulos:
            deslocamento = repeticao.end()
            continue

        # Sem separador, nomes têm prefixos inequívocos. Nos demais
        # campos, a validação distingue "Sexo Feminino" de "Cidade de Deus".
        espacos = _ESPACO_HORIZONTAL.finditer(valor, deslocamento)
        corte = max(
            (espaco.end() for espaco in islice(espacos, limite)
             if normalizar_rotulo(valor[deslocamento:espaco.start()]) in rotulos),
            default=0,
        )
        if not corte or not (
            nome or (definicao is not None and not definicao[2](valor[deslocamento:])
                     and definicao[2](valor[corte:]))
        ):
            break
        deslocamento = corte
    return valor[deslocamento:], deslocamento


def separar_rotulo(trecho: str):
    separado = _separar_rotulo_explicito(trecho)
    if separado is None:
        return None
    rotulo, valor, inicio = separado
    valor, corte = _retirar_rotulo_repetido(rotulo, valor)
    return rotulo, valor, inicio + corte


def inicio_do_valor(texto: str, inicio: int) -> int:
    """Limita um achado ao valor quando a linha delimita um campo."""
    inicio_linha = texto.rfind("\n", 0, inicio) + 1
    fim_linha = texto.find("\n", inicio)
    linha = texto[inicio_linha:] if fim_linha < 0 else texto[inicio_linha:fim_linha]
    separado = _separar_rotulo_explicito(linha)
    if separado is not None:
        rotulo, valor, inicio_valor = separado
    elif prefixo := _prefixo_rotulado(linha):
        definicao, valor, inicio_valor, rotulo, delimitado = prefixo
        if not delimitado and not definicao[2](_limpar_valor(valor)):
            return inicio
    elif inicio_linha:
        inicio_anterior = texto.rfind("\n", 0, inicio_linha - 1) + 1
        anterior = _PADRAO_ROTULO_VALOR.match(texto[inicio_anterior:inicio_linha - 1])
        if not anterior or anterior.group("valor"):
            return inicio
        rotulo = anterior.group("rotulo")
        valor = linha.lstrip()
        inicio_valor = len(linha) - len(valor)
    else:
        return inicio
    _, corte = _retirar_rotulo_repetido(rotulo, valor)
    return max(inicio, inicio_linha + inicio_valor + corte)


def e_rotulo_conhecido(trecho: str) -> bool:
    """Diz se o texto é um dos rótulos tratados pelo extrator de campos."""
    return normalizar_rotulo(trecho or "") in _INDICE


def e_rotulo_sozinho(
    trecho: str,
    texto: str | None = None,
    inicio: int | None = None,
    fim: int | None = None,
) -> bool:
    """Diz se o trecho é só o nome do campo, sem valor para censurar."""
    limpo = (trecho or "").strip()
    if not limpo:
        return True
    if separar_rotulo(limpo) is not None:
        return False
    if e_rotulo_conhecido(limpo):
        return True
    if texto is not None and fim is not None:
        # Rótulo desconhecido: o separador logo depois prova que ele classifica
        # um campo; o valor está fora do trecho e será tratado separadamente.
        if re.match(r"^\s*(?::|=|–|—|\s[-–—]\s)", texto[fim:fim + 8]):
            return True
    return bool(re.fullmatch(r"[^\n:=–—]{1,40}\s*[:=–—]\s*", limpo))


_PADRAO_ENDERECO = re.compile(
    r"^(?P<logradouro>.+?)\s*,\s*(?P<numero>\d{1,6}[A-Za-z]?)"
    r"(?:\s*[-,/]\s*(?P<bairro>[^,/]+))?\s*$"
)

def dividir_endereco(valor: str):
    encontrado = _PADRAO_ENDERECO.match(valor.strip())
    if not encontrado:
        return None
    return {
        "logradouro": encontrado.group("logradouro").strip(),
        "numero": encontrado.group("numero").strip(),
        "bairro": (encontrado.group("bairro") or "").strip(),
    }

def extrair_campos(texto: str) -> list[dict]:
    """Devolve os campos rotulados com valor, tipo, risco e intervalo.

    A mesma linha é considerada; se o valor estiver vazio, a linha seguinte é
    usada (formulário empilhado). Coordenadas do OCR não entram aqui: o texto
    que chega à detecção é a fonte da verdade, inclusive para o gate.
    """
    achados: list[dict] = []
    vistas: set[tuple[str, str]] = set()

    linhas = list(re.finditer(r"[^\n]+", texto))
    for indice, linha in enumerate(linhas):
        texto_linha = linha.group(0)
        encontrado = _PADRAO_ROTULO_VALOR.match(texto_linha)
        definicao = (
            _tipo_do_rotulo(encontrado.group("rotulo")) if encontrado else None
        )
        delimitado = True
        if definicao is None:
            prefixo = _prefixo_rotulado(texto_linha)
            if prefixo is None:
                continue
            definicao, valor_bruto, deslocamento, rotulo, delimitado = prefixo
        else:
            valor_bruto = encontrado.group("valor")
            deslocamento = encontrado.start("valor")
            rotulo = encontrado.group("rotulo").strip()
        tipo, risco, validador, revisar_padrao = definicao

        # Com separador explícito o valor já está delimitado: "Nome: Ana"
        # confirma um nome de uma palavra. Sem separador, a validação estrita
        # continua valendo para não transformar texto corrido em campo.
        if delimitado and tipo in _TIPOS_DE_NOME:
            validador = validar_nome_rotulado

        valor = _limpar_valor(valor_bruto)
        inicio = linha.start() + deslocamento
        revisar = revisar_padrao

        # Rótulo sem valor: tenta a linha seguinte (formulário empilhado).
        if delimitado and not valor and indice + 1 < len(linhas):
            seguinte = linhas[indice + 1]
            candidato = seguinte.group(0)
            texto_seguinte = _limpar_valor(candidato)
            if texto_seguinte and ":" not in texto_seguinte and len(texto_seguinte) <= 60:
                valor_bruto, valor = candidato, texto_seguinte
                inicio = seguinte.start()

        if not valor:
            continue

        bruto = valor_bruto.lstrip()
        inicio += len(valor_bruto) - len(bruto)
        bruto, corte = _retirar_rotulo_repetido(rotulo, bruto)
        valor = _limpar_valor(bruto)
        if not valor or not validador(valor):
            continue
        inicio += corte + bruto.index(valor)
        fim = inicio + len(valor)

        # Altura, peso e idade são o número; a unidade ("kg", "m", "anos")
        # fica fora da tarja, que deve cobrir só o dado.
        if tipo in {"Altura", "Peso", "Idade"}:
            numero = re.search(r"\d+(?:[.,]\d+)?", valor)
            if numero:
                inicio += numero.start()
                valor = numero.group(0)
                fim = inicio + len(valor)

        chave = (tipo, valor.casefold())
        if chave in vistas:
            continue
        vistas.add(chave)

        # Endereço completo que se decompõe NÃO entra inteiro: a tarja dele
        # cobriria (e esconderia) as tarjas de rua/número/bairro, uma em cima
        # da outra. As partes são mais precisas e não se sobrepõem.
        partes = dividir_endereco(valor) if tipo == "Endereço" else None
        if not partes:
            achados.append(
                {
                    "tipo": tipo,
                    "dado": valor,
                    "rotulo": rotulo,
                    "risco": risco,
                    "revisar": revisar,
                    "inicio": inicio,
                    "fim": fim,
                    "origem": "campo",
                }
            )

        if partes:
            for chave_parte, tipo_parte in (
                ("logradouro", "Logradouro"),
                ("numero", "Número do endereço"),
                ("bairro", "Bairro"),
            ):
                trecho = partes.get(chave_parte) or ""
                if not trecho:
                    continue
                posicao = texto.find(trecho, inicio, fim)
                if posicao < 0:
                    continue
                chave_parte_unica = (tipo_parte, trecho.casefold())
                if chave_parte_unica in vistas:
                    continue
                vistas.add(chave_parte_unica)
                achados.append(
                    {
                        "tipo": tipo_parte,
                        "dado": trecho,
                        "rotulo": tipo_parte,
                        "risco": "medio",
                        "revisar": False,
                        "inicio": posicao,
                        "fim": posicao + len(trecho),
                        "origem": "campo",
                    }
                )

    return achados
