"""API HTTP do scanner. O OCR/Presidio continuam exatamente os mesmos."""
import atexit
import functools
import hmac
import json
import logging
import os
import re
import shutil
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import quote, unquote

from fastapi import (
    Depends,
    FastAPI,
    File,
    Form,
    Header,
    HTTPException,
    Query,
    Request,
    UploadFile,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

import auditoria
from conhecimento_lgpd import referencias
from censura import (
    CensuraNaoVerificadaError,
    censurar_imagem,
    censurar_pdf,
    limpar_pdf,
    localizar_achado,
)
from detector import identificar_dados_sensiveis
from dominios import DOMINIOS, dominio_de
from layout import palavras_de_valores
from ocr import (
    EXTENSOES_IMAGEM,
    EXTENSOES_TEXTO,
    OrcamentoRasterExcedidoError,
    TextoGrandeDemaisError,
    decodificar_texto,
    extrair_texto,
    verificar_tamanho_texto,
)
from perfis import PERFIS, publicos, validar_niveis
from ocr_posicoes import analisar_imagem
import prazo
from presidio_detector import analisar_texto
from regex_parser import (
    PADRAO_CNPJ,
    PADRAO_CNPJ_RUIDOSO,
    extrair_evidencias,
    normalizar_cnpj,
)

logger = logging.getLogger("privacydocs")
logger.setLevel(os.getenv("LOG_LEVEL", "INFO").upper())
if not logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")
    )
    logger.addHandler(_handler)
logger.propagate = False

# Em produção não expomos documentação/OpenAPI: superfície de ataque menor.
producao = os.getenv("AMBIENTE", "").strip().lower() == "producao"
app = FastAPI(
    title="PrivacyDocs Scanner",
    version="1.0.0",
    docs_url=None if producao else "/docs",
    redoc_url=None if producao else "/redoc",
    openapi_url=None if producao else "/openapi.json",
)

class CorpoAcimaDoLimite(BaseException):
    """Sinal usado para devolver 413 sem passar pelo handler da API."""


class LimiteCorpoMiddleware:
    """Rejeita uploads acima do limite antes de qualquer parsing.

    O ``content-length`` é conferido primeiro. Quando ele falta (chunked) ou
    é inválido, o corpo é contado enquanto chega; se passar do teto, a leitura
    é interrompida e a resposta 413 sai antes do endpoint ser chamado.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        cabecalhos = dict(scope.get("headers", ()))
        anunciado = cabecalhos.get(b"content-length")
        # Mesma margem do proxy: 20 MiB + 1 MiB de overhead do multipart.
        limite = TAMANHO_MAXIMO + 1024 * 1024
        if anunciado:
            try:
                tamanho = int(anunciado)
            except ValueError:
                tamanho = 0
            if tamanho > limite:
                resposta = JSONResponse(
                    status_code=413,
                    content={"detail": "Arquivo maior que o limite de 20 MB."},
                )
                await resposta(scope, receive, send)
                return

        total = 0

        async def receber_limitado():
            nonlocal total
            mensagem = await receive()
            if mensagem.get("type") == "http.request":
                total += len(mensagem.get("body", b""))
                if total > limite:
                    # BaseException escapa dos handlers do FastAPI e chega até
                    # este middleware, que responde antes de qualquer parsing.
                    raise CorpoAcimaDoLimite
            return mensagem

        try:
            await self.app(scope, receber_limitado, send)
        except CorpoAcimaDoLimite:
            resposta = JSONResponse(
                status_code=413,
                content={"detail": "Arquivo maior que o limite de 20 MB."},
            )
            await resposta(scope, receive, send)


# O middleware de limite fica dentro do CORS: o 413 também leva os headers da web.
app.add_middleware(LimiteCorpoMiddleware)

# Origens configuráveis: em produção, defina CORS_ORIGINS com o domínio real.
origens = [
    origem.strip()
    for origem in os.getenv(
        "CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173"
    ).split(",")
    if origem.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origens,
    allow_methods=["POST", "GET"],
    allow_headers=["*"],
)

# B3: o middleware é o último adicionado e, portanto, o mais externo. Ele vê
# também as respostas de erro geradas antes do endpoint (auth, limite, validação).
ROTAS_AUDITADAS = {"/api/analisar": "analisar", "/api/censurar": "censurar"}
# B5: só a resposta de censura carrega o id; a análise continua sem cabeçalho novo.
ROTA_COM_ID_RESPOSTA = "/api/censurar"
CABECALHO_ID = "X-Correlation-Id"


def _dados_auditoria(request: Request) -> dict | None:
    return getattr(request.state, "auditoria", None)


@app.middleware("http")
async def auditoria_da_requisicao(request: Request, call_next):
    operacao = ROTAS_AUDITADAS.get(request.url.path)
    if operacao is None:
        return await call_next(request)

    inicio = time.perf_counter()
    id_correlacao = auditoria.novo_id()
    dados = {
        "operacao": operacao,
        "id_correlacao": id_correlacao,
        "extensao": "",
        "tamanho": 0,
        "paginas": 0,
        "tipos_confirmados": {},
        "tipos_revisar": {},
        "perfil": "",
        "itens_solicitados": 0,
        "itens_censurados": 0,
        "modos": {},
        "decisao": "concluido",
    }
    request.state.auditoria = dados
    anunciado = request.headers.get("content-length")
    if anunciado and anunciado.isdigit():
        dados["tamanho"] = int(anunciado)

    def registrar(status: int, decisao: str | None = None) -> None:
        auditoria.registrar_evento(
            operacao=operacao,
            id_correlacao=id_correlacao,
            extensao=dados["extensao"],
            tamanho=dados["tamanho"],
            paginas=dados["paginas"],
            tipos_confirmados=dados["tipos_confirmados"],
            tipos_revisar=dados["tipos_revisar"],
            perfil=dados["perfil"],
            itens_solicitados=dados["itens_solicitados"],
            itens_censurados=dados["itens_censurados"],
            modos=dados["modos"],
            decisao=decisao or dados["decisao"],
            duracao_ms=(time.perf_counter() - inicio) * 1000,
            status=status,
        )

    try:
        resposta = await call_next(request)
    except Exception:
        registrar(500, "erro")
        raise
    if request.url.path == ROTA_COM_ID_RESPOSTA:
        # Cabeçalho chega também nas respostas de erro, que o cliente não vê como arquivo.
        resposta.headers[CABECALHO_ID] = id_correlacao
    registrar(resposta.status_code, "negado" if resposta.status_code >= 400 else None)
    return resposta


EXTENSOES_ACEITAS = EXTENSOES_TEXTO | EXTENSOES_IMAGEM | {".pdf"}
TAMANHO_MAXIMO = 20 * 1024 * 1024  # 20 MiB
MAX_ITENS_CENSURA = max(1, int(os.getenv("MAX_ITENS_CENSURA", "500")))
MAX_TAMANHO_DADO = max(1, int(os.getenv("MAX_TAMANHO_DADO", "200")))
TEMP_TTL_SEGUNDOS = max(3600, int(os.getenv("TEMP_TTL_SEGUNDOS", "86400")))
LIMPEZA_INTERVALO_SEGUNDOS = max(
    60, int(os.getenv("LIMPEZA_INTERVALO_SEGUNDOS", "3600"))
)
BASE_TEMPORARIA = Path(os.getenv("DIRETORIO_TEMPORARIO", tempfile.gettempdir())) / "privacydocs"


def _limpar_temporarios_antigos() -> None:
    """Remove resíduos de execuções anteriores; nunca toca em diretórios recentes."""
    try:
        BASE_TEMPORARIA.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(BASE_TEMPORARIA, 0o700)
    except OSError:
        return
    agora = time.time()
    for filho in BASE_TEMPORARIA.iterdir():
        try:
            if agora - filho.stat().st_mtime <= TEMP_TTL_SEGUNDOS:
                continue
            if filho.is_dir():
                shutil.rmtree(filho)
            else:
                filho.unlink()
        except OSError:
            # Outra requisição pode estar usando o diretório; tentar na próxima.
            continue


@contextmanager
def _temporario_da_requisicao():
    """Namespace por requisição, criado com 0700 e removido em qualquer saída."""
    with tempfile.TemporaryDirectory(prefix="req-", dir=BASE_TEMPORARIA) as caminho:
        yield Path(caminho)


_limpar_temporarios_antigos()
atexit.register(_limpar_temporarios_antigos)

_parar_limpeza = threading.Event()


def _limpeza_periodica(parar: threading.Event, intervalo: float) -> None:
    """B4: reaplica o TTL em background, sem reinício nem novo upload."""
    while not parar.wait(intervalo):
        _limpar_temporarios_antigos()


threading.Thread(
    target=_limpeza_periodica,
    args=(_parar_limpeza, LIMPEZA_INTERVALO_SEGUNDOS),
    name="limpeza-temporarios",
    daemon=True,
).start()
# LIFO: o evento é sinalizado antes da limpeza final registrada acima.
atexit.register(_parar_limpeza.set)

# O tipo da resposta nunca vem do cabeçalho enviado pelo cliente.
TIPOS_MIME = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
}

# OCR/PDF são CPU-bound: sem limite, várias requisições competem e ficam todas lentas.
OCR_CONCORRENCIA = max(1, int(os.getenv("OCR_CONCORRENCIA", "2")))
FILA_ESPERA = max(0.0, float(os.getenv("FILA_ESPERA", "5")))
_limite_ocr = threading.BoundedSemaphore(OCR_CONCORRENCIA)


def _texto_dentro_do_limite(texto: str) -> None:
    """Traduz o teto de caracteres em 413, sem expor conteúdo do arquivo."""
    try:
        verificar_tamanho_texto(texto)
    except TextoGrandeDemaisError as erro:
        raise HTTPException(413, str(erro)) from None


def _com_prazo(funcao):
    """Inicia o prazo total e devolve 408 antes do abort do navegador (90 s)."""
    @functools.wraps(funcao)
    def embrulho(*args, **kwargs):
        prazo.iniciar()
        try:
            return funcao(*args, **kwargs)
        except prazo.LimiteDeTempoError as erro:
            raise HTTPException(408, str(erro)) from None
        finally:
            prazo.finalizar()

    return embrulho


# A IA é opt-in: sem isso o gate e os testes dependeriam de rede e de modelo.
IA_CONTEXTO = os.getenv("IA_CONTEXTO", "0").strip().lower() in {
    "1", "true", "sim", "on", "yes",
}


MENSAGEM_INVALIDO = "Arquivo inválido ou formato não suportado."


# B1: a credencial é injetada pelo proxy no cabeçalho; o navegador nunca a vê.
def _tokens_autorizados() -> dict[str, set[str]]:
    """Agrupa perfis por token; um mesmo valor pode servir a vários perfis."""
    agrupados: dict[str, set[str]] = {}
    for perfil in ("analisar", "censurar", "auditar"):
        valor = os.getenv(f"AUTH_TOKEN_{perfil.upper()}", "").strip()
        if valor:
            agrupados.setdefault(valor, set()).add(perfil)
    return agrupados


def autenticar(authorization: str | None = Header(default=None)) -> set[str]:
    """Exige Bearer válido e devolve os perfis daquela credencial."""
    tokens = _tokens_autorizados()
    if not tokens:
        raise HTTPException(503, "Autenticação da API não configurada.")

    esquema, separador, credencial = (authorization or "").partition(" ")
    apresentada = credencial.strip() if separador and esquema.lower() == "bearer" else ""
    if not apresentada:
        raise HTTPException(
            401,
            "Credencial necessária.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    # Compara todos os tokens para não revelar por timing qual deles bateu.
    correspondente = None
    for esperada in tokens:
        if hmac.compare_digest(apresentada, esperada):
            correspondente = esperada
    if correspondente is None:
        raise HTTPException(
            401,
            "Credencial inválida.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return tokens[correspondente]


def exigir_perfil(perfil: str):
    """B2: fabrica a dependência que autoriza uma operação específica."""

    def dependencia(perfis: set[str] = Depends(autenticar)) -> set[str]:
        if perfil not in perfis:
            raise HTTPException(403, "Perfil sem permissão para esta operação.")
        return perfis

    return dependencia


analisar_perfil = exigir_perfil("analisar")
censurar_perfil = exigir_perfil("censurar")
auditar_perfil = exigir_perfil("auditar")


def contar_evidencias(evidencias):
    """Conta grupos com achado e total de candidatos antes da interseção.

    ``len(evidencias)`` devolve sempre 7: é o número de chaves do dicionário,
    não o que o regex encontrou.
    """
    return (
        sum(1 for valores in evidencias.values() if valores),
        sum(len(valores) for valores in evidencias.values()),
    )


# Contrato explícito: nenhum campo novo criado por acidente sai da API.
class PalavraResponse(BaseModel):
    texto: str
    x: int
    y: int
    largura: int
    altura: int


class PosicoesResponse(BaseModel):
    largura: int
    altura: int
    palavras: list[PalavraResponse]


class ReferenciaResponse(BaseModel):
    id: str
    titulo: str
    texto: str
    tipo: str
    url: str


class CaixaResponse(BaseModel):
    pagina: int
    x: float
    y: float
    largura: float
    altura: float


class ItemResponse(BaseModel):
    dado: str
    tipo: str
    risco: str
    # Rótulo do campo, separado do valor: só `dado` pode ser censurado.
    rotulo: str | None = None
    # Domínio da DPO: pessoal, sensivel, financeiro ou comportamental.
    dominio: str = "sensivel"
    revisar: bool = False
    original: str | None = None
    # Campos opcionais preservam o contrato antigo; só itens de contexto os usam.
    origem: str = "deteccao"
    selecionar_por_padrao: bool = True
    inicio: int | None = None
    fim: int | None = None
    caixas: list[CaixaResponse] | None = None
    confianca: float | None = None
    referencias_lgpd: list[ReferenciaResponse] = Field(default_factory=list)


class PerfilResponse(BaseModel):
    id: str
    nome: str
    niveis: dict[str, str]


class AnaliseResponse(BaseModel):
    arquivo: str
    posicoes: PosicoesResponse | None = None
    itens: list[ItemResponse]
    # Sugestões locais de revisão ficam fora de `itens` e fora do baseline.
    revisar: list[ItemResponse] = Field(default_factory=list)
    # Perfis e níveis vêm do servidor: o painel não inventa regra de exposição.
    perfis: list[PerfilResponse] = Field(default_factory=list)
    # P3: o front avisa "sugestões indisponíveis" sem perguntar nada de IA.
    ia_contexto_disponivel: bool = False


def _compara_trecho(valor: str) -> str:
    """Só para comparar sugestão com dado já confirmado; nunca altera a saída."""
    return re.sub(r"\W+", "", valor, flags=re.UNICODE).casefold()


def spans_confirmados(texto: str, itens: list) -> list[tuple[int, int]]:
    """Todas as posições dos dados confirmados, incluindo repetidos e CNPJs.

    `re.finditer` cobre dados repetidos; para CNPJ normalizado, varre os
    padrões escritos e compara a normalizacao com o dado confirmado.
    """
    spans: list[tuple[int, int]] = []
    for item in itens:
        for valor in {item.dado, item.original or ""} - {""}:
            spans += [
                (m.start(), m.end())
                for m in re.finditer(re.escape(valor), texto)
            ]
        if item.tipo == "CNPJ":
            for padrao in (PADRAO_CNPJ, PADRAO_CNPJ_RUIDOSO):
                spans += [
                    (m.start(), m.end())
                    for m in padrao.finditer(texto)
                    if normalizar_cnpj(m.group(0)) == item.dado
                ]
    return spans


def _itens_contexto(texto: str, confirmados: list) -> list[dict]:
    """Sugestões da IA: apenas pistas, nunca marcadas por padrão.

    Um trecho que já foi confirmado por regex/Presidio não vira sugestão:
    evitar duplicata também evite que o cliente marque duas vezes o mesmo dado.
    """
    # Importe tardio: com a flag desligada, a API não carrega a biblioteca da IA.
    from ia_contexto import sugerir_dados_sensiveis

    # Todos os spans dos dados confirmados: repeticoes e formas escritas
    # (CNPJ normalizado). O _localizar so achava a primeira ocorrencia e
    # deixava repeticoes vazando para o provedor de IA.
    spans = spans_confirmados(texto, confirmados)

    ja_confirmados = [
        comparavel
        for item in confirmados
        for valor in (item.dado, item.original or "")
        if (comparavel := _compara_trecho(valor))
    ]

    itens = []
    for sugestao in sugerir_dados_sensiveis(
        texto, spans_confirmados=spans
    ):
        trecho = _compara_trecho(sugestao["trecho"])
        # Só o mesmo valor (ou o valor com rótulo, ex.: "Telefone (11) ...").
        # Um nome que aparece dentro do e-mail confirmado NÃO é duplicata.
        if any(
            trecho and (trecho == confirmado or confirmado in trecho)
            for confirmado in ja_confirmados
        ):
            continue
        itens.append(
            {
                "dado": sugestao["trecho"],
                "tipo": sugestao["categoria"],
                "risco": "contexto",
                "dominio": dominio_de(sugestao["categoria"]),
                "revisar": True,
                "original": None,
                "origem": "contexto",
                "selecionar_por_padrao": False,
                "inicio": sugestao["inicio"],
                "fim": sugestao["fim"],
                "confianca": sugestao["confianca"],
                # LGPD vem da lei, não do modelo: nada é inventado pela IA.
                "referencias_lgpd": referencias(sugestao["categoria"]),
            }
        )
    return itens


def _ia_disponivel() -> bool:
    """Sugestões de IA ligadas e com chave: só isso o cliente fica sabendo.

    Nunca sai provedor, modelo nem chave — apenas se há sugestões a esperar.
    """
    if not IA_CONTEXTO:
        return False
    from ia_contexto import chave_api  # import tardio, como em _itens_contexto

    return bool(chave_api())


def _nome_base_seguro(nome: str, sufixo: str, extensao: str) -> str:
    """Nome higienizado, sem caminho, controle ou delimitadores de cabeçalho.

    O cliente pode enviar o nome em qualquer plataforma; por isso tanto ``/``
    quanto ``\\`` são tratados como separador. Sequências percentuais são
    decodificadas antes da limpeza para que ``%0D%0A`` e ``%22`` não virem
    quebra de linha ou aspas dentro do cabeçalho.
    """
    base = unquote(nome or "")
    base = re.split(r"[\\/]", base)[-1]
    base = re.sub(r"[\x00-\x1f\x7f\"';\\]", "", base).strip()
    base = base[:80].strip() or "documento"
    base = Path(base).stem or "documento"
    sufixo_seguro = re.sub(r"[^A-Za-z0-9_-]", "", sufixo or "")[:32]
    sufixo_seguro = sufixo_seguro or "censurado"
    return f"{base}_{sufixo_seguro}{extensao}"


def _cabecalho_download(nome: str, sufixo: str, extensao: str) -> str:
    """Content-Disposition com fallback ASCII e nome UTF-8 (RFC 5987)."""
    nome_seguro = _nome_base_seguro(nome, sufixo, extensao)
    ascii_nome = re.sub(r"[^\x20-\x7e]", "_", nome_seguro)
    return (
        f'attachment; filename="{ascii_nome}"; '
        f"filename*=UTF-8''{quote(nome_seguro, safe='')}"
    )


def assinatura_valida(conteudo: bytes, extensao: str) -> bool:
    """Confere o tipo real pelo cabeçalho, não apenas pela extensão."""
    if extensao in EXTENSOES_TEXTO:
        return decodificar_texto(conteudo) is not None
    if extensao == ".pdf":
        return conteudo.startswith(b"%PDF-")
    if extensao == ".png":
        return conteudo.startswith(b"\x89PNG\r\n\x1a\n")
    if extensao in {".jpg", ".jpeg"}:
        return conteudo.startswith(b"\xff\xd8\xff")
    if extensao == ".webp":
        return conteudo.startswith(b"RIFF") and conteudo[8:12] == b"WEBP"
    if extensao == ".bmp":
        return conteudo.startswith(b"BM")
    if extensao in {".tif", ".tiff"}:
        return conteudo.startswith((b"II*\x00", b"MM\x00*"))
    return False


@app.get("/api/saude")
def saude():
    return {"status": "ok"}


@app.get("/api/auditoria")
def consultar_auditoria(
    limite: int = Query(100, ge=1, le=1000),
    _perfis: set[str] = Depends(auditar_perfil),
):
    """B6: consulta da trilha, somente com o perfil auditar.

    A leitura não gera evento próprio: a trilha registra operações sobre
    documentos, não consultas à própria trilha.
    """
    return auditoria.consultar(limite)


@app.post("/api/analisar", response_model=AnaliseResponse)
@_com_prazo
def analisar(
    request: Request,
    arquivo: UploadFile = File(...),
    _perfis: set[str] = Depends(analisar_perfil),
):
    """Recebe o arquivo e devolve os itens confirmados por regex + Presidio."""
    # nome é só o basename: nunca usamos o caminho enviado pelo cliente.
    nome = Path(arquivo.filename or "").name
    extensao = Path(nome).suffix.lower()
    dados_auditoria = _dados_auditoria(request)
    if dados_auditoria is not None:
        dados_auditoria["extensao"] = extensao

    if extensao not in EXTENSOES_ACEITAS:
        raise HTTPException(400, MENSAGEM_INVALIDO)

    tamanho = arquivo.headers.get("content-length")
    if tamanho and tamanho.isdigit() and int(tamanho) > TAMANHO_MAXIMO:
        raise HTTPException(413, "Arquivo maior que o limite de 20 MB.")

    # Lê no máximo o limite + 1 byte: nunca carrega um arquivo gigante na memória.
    conteudo = arquivo.file.read(TAMANHO_MAXIMO + 1)
    if dados_auditoria is not None:
        dados_auditoria["tamanho"] = len(conteudo)
    if len(conteudo) > TAMANHO_MAXIMO:
        raise HTTPException(413, "Arquivo maior que o limite de 20 MB.")
    if not conteudo or not assinatura_valida(conteudo, extensao):
        raise HTTPException(400, MENSAGEM_INVALIDO)

    # Rotas síncronas rodam em thread pool: limitamos quantas fazem OCR/PDF ao mesmo tempo.
    # O resultado do OCR contém dado sensível e não pode sobreviver à requisição:
    # cada upload é lido de novo, sem cache em memória.
    inicio = time.perf_counter()
    if not _limite_ocr.acquire(timeout=FILA_ESPERA):
        raise HTTPException(
            503,
            "Servidor ocupado. Tente novamente em instantes.",
            headers={"Retry-After": str(max(1, int(FILA_ESPERA)))},
        )
    posicoes_paginas = {}
    try:
        with _temporario_da_requisicao() as temporario:
            caminho = Path(temporario) / f"entrada{extensao}"
            caminho.write_bytes(conteudo)
            if extensao in EXTENSOES_IMAGEM:
                leitura = analisar_imagem(caminho)
                posicoes = leitura["posicoes"]
                posicoes_paginas[0] = {
                    **posicoes, "palavras": palavras_de_valores(posicoes["palavras"]),
                }
            else:
                leitura = {
                    "texto": extrair_texto(caminho, posicoes_paginas=posicoes_paginas),
                    "posicoes": None,
                }
    except prazo.LimiteDeTempoError:
        raise
    except (TextoGrandeDemaisError, OrcamentoRasterExcedidoError) as erro:
        raise HTTPException(413, str(erro)) from None
    except Exception:
        # Detalhes ficam no servidor; o cliente não recebe caminhos nem versões.
        logger.exception("Falha ao extrair texto de extensão %s", extensao)
        raise HTTPException(500, "Não foi possível ler o arquivo.") from None
    finally:
        _limite_ocr.release()

    prazo.verificar()
    texto = leitura["texto"]
    _texto_dentro_do_limite(texto)
    posicoes = leitura["posicoes"]
    logger.info(
        "extracao concluida em %.0f ms (%d palavras)",
        (time.perf_counter() - inicio) * 1000,
        len(posicoes["palavras"]) if posicoes else 0,
    )

    inicio_deteccao = time.perf_counter()
    evidencias = extrair_evidencias(texto)
    resultados = analisar_texto(texto)
    relatorio = identificar_dados_sensiveis(
        texto, evidencias, resultados, com_revisar=True
    )
    # Quantos tipos o regex encontrou e quantos candidatos entraram no pipeline.
    grupos_regex, candidatos_regex = contar_evidencias(evidencias)
    logger.info(
        "deteccao concluida em %.0f ms: "
        "grupos_regex=%d candidatos_regex=%d presidio=%d itens=%d",
        (time.perf_counter() - inicio_deteccao) * 1000,
        grupos_regex,
        candidatos_regex,
        len(resultados),
        len(relatorio.itens),
    )

    itens = [
        {
            "dado": item.dado,
            "tipo": item.tipo,
            "risco": item.risco,
            "rotulo": item.rotulo,
            "dominio": dominio_de(item.tipo),
            "revisar": item.revisar,
            "original": item.original,
        }
        for item in relatorio.itens
    ]

    itens_revisar = [
        {
            "dado": item.dado,
            "tipo": item.tipo,
            "risco": item.risco,
            "rotulo": item.rotulo,
            "dominio": dominio_de(item.tipo),
            "revisar": True,
            "original": item.original,
            # NER e CPF inválido só sugerem: nunca vêm marcados por padrão.
            "selecionar_por_padrao": False,
        }
        for item in relatorio.revisar
    ]

    if IA_CONTEXTO:
        logger.info("solicitando sugestoes contextuais...")
        inicio_ia = time.perf_counter()
        sugestoes = _itens_contexto(texto, relatorio.itens)
        itens.extend(sugestoes)
        logger.info(
            "sugestoes contextuais=%d em %.0f ms",
            len(sugestoes),
            (time.perf_counter() - inicio_ia) * 1000,
        )

    if extensao not in EXTENSOES_TEXTO:
        for item in itens + itens_revisar:
            item["caixas"] = localizar_achado(item, posicoes_paginas)

    if dados_auditoria is not None:
        dados_auditoria["paginas"] = auditoria.contar_paginas(texto, extensao)
        dados_auditoria["tipos_confirmados"] = auditoria.contar_tipos(itens)
        dados_auditoria["tipos_revisar"] = auditoria.contar_tipos(itens_revisar)

    return {
        "arquivo": nome,
        "posicoes": posicoes,
        "itens": itens,
        "revisar": itens_revisar,
        "perfis": publicos(),
        "ia_contexto_disponivel": _ia_disponivel(),
    }


def _itens_selecionados(campo: str | None) -> list[dict]:
    """Lê e valida a escolha do cliente: o que ele marcou para censurar.

    O servidor não aceita nada além de (dado, tipo); a confirmação de que
    aquele valor é sensível é refeita aqui, no próprio arquivo enviado.
    """
    if campo is None:
        raise HTTPException(
            400, "Envie os itens selecionados no campo 'itens'."
        )
    try:
        bruto = json.loads(campo)
    except ValueError:
        raise HTTPException(
            400, "O campo 'itens' precisa ser uma lista JSON."
        ) from None
    if not isinstance(bruto, list) or not bruto:
        raise HTTPException(400, "Selecione ao menos um dado para censurar.")
    if len(bruto) > MAX_ITENS_CENSURA:
        raise HTTPException(
            400, f"Envie no máximo {MAX_ITENS_CENSURA} itens para censurar."
        )

    selecionados = []
    for item in bruto:
        dado = item.get("dado") if isinstance(item, dict) else None
        tipo = item.get("tipo", "") if isinstance(item, dict) else None
        if not isinstance(dado, str) or not dado.strip():
            raise HTTPException(
                400, "Cada item de 'itens' precisa ter um 'dado' não vazio."
            )
        if len(dado) > MAX_TAMANHO_DADO:
            raise HTTPException(
                400,
                f"Cada 'dado' pode ter no máximo {MAX_TAMANHO_DADO} caracteres.",
            )
        if not isinstance(tipo, str):
            raise HTTPException(
                400, "O 'tipo' de cada item precisa ser texto."
            )
        dominio = item.get("dominio")
        if dominio is not None and not isinstance(dominio, str):
            raise HTTPException(
                400, "O 'dominio' de cada item precisa ser texto."
            )
        selecionados.append({"dado": dado, "tipo": tipo, "dominio": dominio})
    return selecionados


def _itens_para_perfil(
    selecionados: list[dict], niveis: dict[str, str]
) -> list[dict]:
    """Aplica o nível de cada domínio; 'manter' sai da lista de censura.

    O domínio vem do cliente quando ele conhece o tipo; se não vier ou for
    desconhecido, o servidor classifica pelo tipo. Nível não reconhecido não
    chega aqui: `validar_niveis` barrou antes.
    """
    itens = []
    for item in selecionados:
        dominio = item.get("dominio")
        if dominio not in DOMINIOS:
            dominio = dominio_de(item["tipo"])
        if niveis.get(dominio, "remover") == "manter":
            continue
        copia = dict(item)
        copia["modo"] = niveis.get(dominio, "remover")
        itens.append(copia)
    return itens


@app.post("/api/censurar")
@_com_prazo
def censurar(
    request: Request,
    arquivo: UploadFile = File(...),
    itens: str | None = Form(None),
    perfil: str | None = Form(None),
    niveis: str | None = Form(None),
    _perfis: set[str] = Depends(censurar_perfil),
):
    """Censura PDF e imagem só nos itens que o cliente selecionou.

    A escolha vem no campo `itens` (lista JSON de {dado, tipo, dominio});
    `perfil` e `niveis` definem o que vira visível, mascarado ou removido.
    Cada item censurado é reconfirmado contra o arquivo antes da alteração.
    """
    nome = Path(arquivo.filename or "").name
    extensao = Path(nome).suffix.lower()
    dados_auditoria = _dados_auditoria(request)
    if dados_auditoria is not None:
        dados_auditoria["extensao"] = extensao
    if extensao in EXTENSOES_TEXTO:
        # C8: não existe censura real de texto neste fluxo. Recusar com
        # mensagem clara é melhor que devolver o original "com aviso".
        raise HTTPException(
            415,
            "Arquivos de texto não são censurados: a censura real só é "
            "gerada para PDF e imagem. Analise o texto e remova o dado na "
            "origem.",
        )
    if extensao not in EXTENSOES_IMAGEM | {".pdf"}:
        raise HTTPException(400, MENSAGEM_INVALIDO)

    if perfil is not None and perfil not in PERFIS:
        raise HTTPException(400, "Perfil de destinatário desconhecido.")
    if niveis is not None and perfil is None:
        raise HTTPException(400, "Informe o perfil para ajustar os níveis.")
    try:
        bruto = json.loads(niveis) if niveis else None
        niveis_validados = validar_niveis(bruto, perfil or "")
    except (ValueError, TypeError):
        raise HTTPException(400, "Os níveis enviados são inválidos.") from None

    solicitados = _itens_selecionados(itens)
    selecionados = _itens_para_perfil(solicitados, niveis_validados)
    if dados_auditoria is not None:
        # B5: metadados da decisão, sem nenhum valor selecionado pelo cliente.
        dados_auditoria["perfil"] = perfil or ""
        dados_auditoria["itens_solicitados"] = len(solicitados)
        dados_auditoria["itens_censurados"] = len(selecionados)
        dados_auditoria["modos"] = auditoria.contar_modos(selecionados)

    tamanho = arquivo.headers.get("content-length")
    if tamanho and tamanho.isdigit() and int(tamanho) > TAMANHO_MAXIMO:
        raise HTTPException(413, "Arquivo maior que o limite de 20 MB.")

    conteudo = arquivo.file.read(TAMANHO_MAXIMO + 1)
    if dados_auditoria is not None:
        dados_auditoria["tamanho"] = len(conteudo)
    if len(conteudo) > TAMANHO_MAXIMO:
        raise HTTPException(413, "Arquivo maior que o limite de 20 MB.")
    if not conteudo or not assinatura_valida(conteudo, extensao):
        raise HTTPException(400, MENSAGEM_INVALIDO)

    if not selecionados:
        # Perfil manteve todos os itens visíveis. Mesmo assim o PDF sai limpo:
        # metadados e anexos não são "conteúdo visível" e podem vazar dados.
        sufixo = perfil or "original"
        saida = conteudo
        tipo_mime = TIPOS_MIME.get(extensao, "application/octet-stream")
        if extensao == ".pdf":
            try:
                saida = limpar_pdf(conteudo)
            except Exception:
                raise HTTPException(400, MENSAGEM_INVALIDO) from None
            tipo_mime = "application/pdf"
        if dados_auditoria is not None:
            if extensao == ".pdf":
                dados_auditoria["paginas"] = auditoria.contar_paginas_pdf(conteudo)
            dados_auditoria["decisao"] = "mantido"
        return StreamingResponse(
            iter([saida]),
            media_type=tipo_mime,
            headers={
                "Content-Disposition": _cabecalho_download(nome, sufixo, extensao)
            },
        )

    if not _limite_ocr.acquire(timeout=FILA_ESPERA):
        raise HTTPException(
            503,
            "Servidor ocupado. Tente novamente em instantes.",
            headers={"Retry-After": str(max(1, int(FILA_ESPERA)))},
        )
    try:
        with _temporario_da_requisicao() as temporario:
            caminho = Path(temporario) / f"entrada{extensao}"
            caminho.write_bytes(conteudo)
            if extensao in EXTENSOES_IMAGEM:
                leitura = analisar_imagem(caminho)
                texto = leitura["texto"]
                censurado = censurar_imagem(
                    conteudo, texto, selecionados,
                    palavras_analise=palavras_de_valores(leitura["posicoes"]["palavras"]),
                )
                tipo_mime = "image/png"
                sufixo = perfil or "censurado"
                extensao_saida = ".png"
            else:
                posicoes_paginas = {}
                texto = extrair_texto(caminho, posicoes_paginas=posicoes_paginas)
                prazo.verificar()
                censurado = censurar_pdf(conteudo, texto, selecionados, posicoes_paginas=posicoes_paginas)
                tipo_mime = "application/pdf"
                sufixo = perfil or "censurado"
                extensao_saida = ".pdf"
    except prazo.LimiteDeTempoError:
        raise
    except (TextoGrandeDemaisError, OrcamentoRasterExcedidoError) as erro:
        raise HTTPException(413, str(erro)) from None
    except CensuraNaoVerificadaError:
        raise HTTPException(
            422,
            "Não foi possível localizar com segurança todos os dados identificados; "
            "o arquivo não foi alterado.",
        ) from None
    except Exception:
        logger.exception("Falha ao censurar extensão %s", extensao)
        raise HTTPException(500, "Não foi possível censurar o arquivo.") from None
    finally:
        _limite_ocr.release()

    if dados_auditoria is not None:
        dados_auditoria["paginas"] = auditoria.contar_paginas(texto, extensao)
        dados_auditoria["tipos_confirmados"] = auditoria.contar_tipos(selecionados)
        dados_auditoria["decisao"] = "censurado"

    return StreamingResponse(
        iter([censurado]),
        media_type=tipo_mime,
        headers={
            "Content-Disposition": _cabecalho_download(
                nome, sufixo, extensao_saida
            )
        },
    )
