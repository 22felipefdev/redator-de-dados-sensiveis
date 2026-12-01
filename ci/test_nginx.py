r"""Testes do proxy público: o que o Nginx expõe e como ele responde.

O token de serviço injetado no `proxy_set_header` é credencial de máquina,
não de administrador: quem consulta a trilha fala com a API pela rede
interna. Aqui a rota `/api/auditoria` precisa sumir do proxy e as demais
precisam continuar chegando ao backend.
"""
import os
import re
import shutil
import socket
import ssl
import stat
import subprocess
import tempfile
import time
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection, HTTPSConnection
from ipaddress import IPv4Address
from pathlib import Path

import yaml

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

RAIZ = Path(__file__).resolve().parent.parent
TEMPLATE = RAIZ / "web" / "nginx.conf.template"


def _renderir(conteudo: str, variaveis: dict[str, str]) -> str:
    """Substitui só `${NOME}` como o envsubst faz com a lista de variáveis."""
    return re.sub(
        r"\$\{(\w+)\}",
        lambda achado: variaveis.get(achado.group(1), achado.group(0)),
        conteudo,
    )


def configuracao_renderida(**variaveis: str) -> str:
    padrao = {"API_AUTH_TOKEN": "token-de-teste", "PORTA_HTTPS": ""}
    padrao.update(variaveis)
    return _renderir(TEMPLATE.read_text(encoding="utf-8"), padrao)


def _blocos_de_auditoria(config: str) -> list[str]:
    """Conteúdo de cada `location = /api/auditoria` do arquivo."""
    return re.findall(
        r"location\s+=\s+/api/auditoria\s*\{(.*?)\}", config, re.S
    )


def _imagem_nginx() -> str:
    """Imagem fixada por digest que a produção usa no proxy."""
    dockerfile = (RAIZ / "web" / "Dockerfile.prod").read_text(encoding="utf-8")
    for linha in dockerfile.splitlines():
        if linha.startswith("FROM ") and "nginx" in linha:
            return linha.split()[1]
    raise AssertionError("imagem do nginx não encontrada em web/Dockerfile.prod")


def _docker(*argumentos: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["docker", *argumentos],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def _docker_utilizavel() -> bool:
    if not shutil.which("docker"):
        return False
    return _docker("info").returncode == 0


def _certificado(diretorio: Path) -> tuple[Path, Path]:
    """Certificado autoassinado válido para 127.0.0.1, fora do repositório."""
    chave = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    agora = datetime.now(timezone.utc)
    nome = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    certificado = (
        x509.CertificateBuilder()
        .subject_name(nome)
        .issuer_name(nome)
        .public_key(chave.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(agora - timedelta(minutes=1))
        .not_valid_after(agora + timedelta(days=1))
        .add_extension(
            x509.SubjectAlternativeName(
                [x509.DNSName("localhost"), x509.IPAddress(IPv4Address("127.0.0.1"))]
            ),
            critical=False,
        )
        .sign(chave, hashes.SHA256())
    )
    cadeia = diretorio / "fullchain.pem"
    chaveiro = diretorio / "privkey.pem"
    cadeia.write_bytes(certificado.public_bytes(serialization.Encoding.PEM))
    chaveiro.write_bytes(
        chave.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        )
    )
    return cadeia, chaveiro


def _diretorio_de_certs() -> Path:
    """Pasta temporária montada em `/etc/nginx/certs` durante o teste.

    O `tempfile.mkdtemp` cria a pasta em `0700` no Linux; o proxy
    unprivileged roda como uid 101 e precisa atravessar a pasta para ler
    os `.pem`, senão o nginx sai com `Permission denied` antes de escutar.
    """
    diretorio = Path(tempfile.mkdtemp(prefix="teste-nginx-"))
    os.chmod(diretorio, 0o755)
    return diretorio


class TesteConfiguracaoDoProxy(unittest.TestCase):
    """A rota de auditoria não pode ser alcançada pelo proxy público."""

    def test_auditoria_esta_bloqueada_em_ambas_as_portas(self):
        blocos = _blocos_de_auditoria(configuracao_renderida())
        self.assertEqual(
            len(blocos), 2, "esperava bloqueio no servidor HTTP e no HTTPS"
        )
        for indice, bloco in enumerate(blocos, start=1):
            with self.subTest(servidor=indice):
                self.assertIn("return 404;", bloco)
                self.assertNotIn("proxy_pass", bloco)
                self.assertNotIn("Authorization", bloco)
                self.assertNotIn("proxy_set_header", bloco)

    def test_bloqueio_independe_do_token_injetado(self):
        """O token de serviço não pode virar credencial de leitura da trilha."""
        config = configuracao_renderida(API_AUTH_TOKEN="segredo-de-maquina")
        for bloco in _blocos_de_auditoria(config):
            self.assertNotIn("segredo-de-maquina", bloco)


class TesteDestinoDoRedirect(unittest.TestCase):
    """O 301 precisa apontar para a porta em que o TLS realmente está publicado."""

    def _compose(self) -> dict:
        return yaml.safe_load(
            (RAIZ / "docker-compose.prod.yml").read_text(encoding="utf-8")
        )

    def test_compose_publica_http_em_80_e_tls_em_443(self):
        web = self._compose()["services"]["web"]
        self.assertIn("${HTTP_PORT:-80}:8080", web.get("ports", []))
        self.assertIn("${WEB_PORT:-443}:8443", web.get("ports", []))

    def test_proxy_recebe_a_porta_publicada_de_tls(self):
        web = self._compose()["services"]["web"]
        self.assertEqual(
            web["environment"]["HTTPS_PORT"], "${WEB_PORT:-443}"
        )

    def test_template_injeta_a_porta_no_redirecionamento(self):
        modelo = (RAIZ / "web" / "nginx.conf.template").read_text(
            encoding="utf-8"
        )
        self.assertIn(
            "return 301 https://$host${PORTA_HTTPS}$request_uri;", modelo
        )
        entrypoint = (RAIZ / "web" / "entrypoint.sh").read_text(encoding="utf-8")
        self.assertIn("${API_AUTH_TOKEN} ${PORTA_HTTPS}", entrypoint)
        self.assertIn("PORTA_HTTPS", entrypoint)

    def test_cors_publica_a_origem_padrao_sem_porta(self):
        """Com TLS em 443 o navegador envia Origin sem a porta."""
        api = self._compose()["services"]["api"]
        self.assertEqual(
            api["environment"]["CORS_ORIGINS"], "${CORS_ORIGINS:-https://localhost}"
        )


class TestePermissaoDaPastaDeCerts(unittest.TestCase):
    """O nginx unprivileged (uid 101) precisa atravessar a pasta de certs.

    No Linux o `tempfile.mkdtemp` cria a pasta em `0700`; montada como
    volume em `/etc/nginx/certs`, o processo do proxy não consegue ler
    `fullchain.pem` e sai com `Permission denied` antes de escutar — foi
    a causa das falhas de requisição real que só apareciam no CI.
    """

    def test_pasta_temporaria_fica_transitavel(self):
        """A pasta precisa permitir que outros usuários atravessem e leiam."""
        if os.name != "posix":
            self.skipTest("no Windows as permissões do disco são sintéticas")
        diretorio = _diretorio_de_certs()
        self.addCleanup(lambda: _remover(diretorio))
        modo = stat.S_IMODE(os.stat(diretorio).st_mode)
        self.assertEqual(
            modo,
            0o755,
            f"a pasta de certs ficou em {oct(modo)} e o uid 101 não atravessa",
        )

    def test_subir_usa_a_pasta_aberta_para_o_container(self):
        """O montador de teste não pode recriar a pasta com mkdtemp direto."""
        fonte = Path(__file__).read_text(encoding="utf-8")
        corpo = re.search(r"def _subir\(self.*?(?=\n    def |\ndef )", fonte, re.S)
        self.assertIsNotNone(corpo, "método _subir não encontrado")
        self.assertIn("_diretorio_de_certs()", corpo.group(0))
        # A agulha é montada para o próprio teste não contar no resultado:
        # só a chamada com parêntese interessa — docstring não é chamada.
        agulha = "tempfile" + ".mkdtemp("
        self.assertEqual(
            fonte.count(agulha),
            1,
            "o mkdtemp deve ser chamado só pelo helper de permissão",
        )


class TesteRequisicaoRealNoProxy(unittest.TestCase):
    """Requisição de verdade contra o Nginx de produção."""

    @classmethod
    def setUpClass(cls):
        if not _docker_utilizavel():
            raise unittest.SkipTest("docker indisponível neste ambiente")
        cls.imagem = _imagem_nginx()
        if _docker("image", "inspect", cls.imagem).returncode != 0:
            if _docker("pull", cls.imagem).returncode != 0:
                raise unittest.SkipTest(
                    f"imagem {cls.imagem} não pôde ser baixada"
                )

    def setUp(self):
        sufixo = uuid.uuid4().hex[:8]
        self.rede = f"rede-proxy-{sufixo}"
        self.proxy = f"proxy-teste-{sufixo}"
        self.backend = f"backend-teste-{sufixo}"
        self._docker_criado = []
        self._rede_criada = False
        self.addCleanup(self._desmontar)

    def _desmontar(self):
        for container in (self.proxy, self.backend):
            if container in self._docker_criado:
                _docker("rm", "-f", container)
        if self._rede_criada:
            _docker("network", "rm", self.rede)

    def _subir(self, porta_https: str = "") -> HTTPSConnection:
        """Sobe backend falso + proxy e devolve a conexão TLS do proxy.

        `porta_https` é o sufixo `${PORTA_HTTPS}` que o entrypoint calcula a
        partir de `HTTPS_PORT`: vazio para 443, `:8443` para outra porta.
        """
        temporario = _diretorio_de_certs()
        self.addCleanup(lambda: _remover(temporario))
        cadeia, _ = _certificado(temporario)

        # O backend devolve 200 em /api/* para provar que a rota comum
        # atravessa o proxy; o nome `api` resolve pelo alias da rede.
        (temporario / "backend.conf").write_text(
            "server {\n"
            "    listen 8000;\n"
            "    location / { return 200 'ok'; }\n"
            "}\n",
            encoding="utf-8",
        )
        (temporario / "proxy.conf").write_text(
            configuracao_renderida(
                API_AUTH_TOKEN="token-de-teste", PORTA_HTTPS=porta_https
            ),
            encoding="utf-8",
        )

        if _docker("network", "create", self.rede).returncode != 0:
            raise unittest.SkipTest("não foi possível criar a rede do teste")
        self._rede_criada = True

        criado = _docker(
            "run",
            "-d",
            "--name",
            self.backend,
            "--network",
            self.rede,
            "--network-alias",
            "api",
            "-v",
            f"{temporario / 'backend.conf'}:/etc/nginx/conf.d/default.conf:ro",
            self.imagem,
        )
        if criado.returncode != 0:
            self.fail(f"backend não subiu: {criado.stderr.strip()}")
        self._docker_criado.append(self.backend)

        criado = _docker(
            "run",
            "-d",
            "--name",
            self.proxy,
            "--network",
            self.rede,
            "-p",
            "127.0.0.1::8080",
            "-p",
            "127.0.0.1::8443",
            "-v",
            f"{temporario / 'proxy.conf'}:/etc/nginx/conf.d/default.conf:ro",
            "-v",
            f"{temporario}:/etc/nginx/certs:ro",
            self.imagem,
        )
        if criado.returncode != 0:
            self.fail(f"proxy não subiu: {criado.stderr.strip()}")
        self._docker_criado.append(self.proxy)

        publicada = _docker("port", self.proxy, "8443/tcp").stdout.strip()
        porta_tls = int(publicada.rsplit(":", 1)[1])
        contexto = ssl.create_default_context(cafile=str(cadeia))
        # A requisição vai para 127.0.0.1; a cadeia continua validada contra
        # o certificado gerado só para o teste.
        contexto.check_hostname = False

        ultimo_erro: Exception | None = None
        for _ in range(60):
            try:
                conexao = HTTPSConnection(
                    "127.0.0.1", porta_tls, context=contexto, timeout=5
                )
                conexao.request("GET", "/")
                resposta = conexao.getresponse()
                resposta.read()
                if resposta.status in (200, 301, 404):
                    self.addCleanup(conexao.close)
                    return conexao
                conexao.close()
            except OSError as erro:
                ultimo_erro = erro
            time.sleep(0.5)
        self.fail(f"proxy não respondeu em 30 s: {ultimo_erro}")

    def _get(self, conexao: HTTPSConnection, caminho: str):
        conexao.request("GET", caminho)
        resposta = conexao.getresponse()
        corpo = resposta.read()
        return resposta.status, dict(resposta.getheaders()), corpo

    def test_auditoria_publica_responde_404(self):
        conexao = self._subir()
        status, _, _ = self._get(conexao, "/api/auditoria")
        self.assertEqual(status, 404)

    def test_rota_comum_continua_chegando_ao_backend(self):
        conexao = self._subir()
        status, _, corpo = self._get(conexao, "/api/saude")
        self.assertEqual(status, 200)
        self.assertEqual(corpo, b"ok")

    def _porta(self, interna: str) -> int:
        publicada = _docker("port", self.proxy, f"{interna}/tcp").stdout.strip()
        return int(publicada.rsplit(":", 1)[1])

    def test_pagina_inicial_continua_publicada(self):
        conexao = self._subir()
        status, _, _ = self._get(conexao, "/")
        self.assertEqual(status, 200)

    def test_http_continua_redirecionando_para_https(self):
        """O bloqueio no servidor HTTP não pode ter quebrado o redirecionamento."""
        self._subir()
        simples = HTTPConnection("127.0.0.1", self._porta("8080"), timeout=5)
        self.addCleanup(simples.close)
        simples.request("GET", "/api/saude")
        resposta = simples.getresponse()
        resposta.read()
        self.assertEqual(resposta.status, 301)
        self.assertTrue(
            resposta.getheader("Location", "").startswith("https://"),
            "o redirecionamento precisa apontar para https://",
        )

    def _redirecionamento(self, porta_https: str) -> str:
        """Faz GET HTTP e devolve o Location do 301."""
        self._subir(porta_https=porta_https)
        simples = HTTPConnection("127.0.0.1", self._porta("8080"), timeout=5)
        self.addCleanup(simples.close)
        simples.request("GET", "/pagina")
        resposta = simples.getresponse()
        resposta.read()
        self.assertEqual(resposta.status, 301)
        return resposta.getheader("Location", "")

    def test_redirect_padrao_aponta_para_443_sem_porta_exposta(self):
        """Com TLS publicado em 443 o Location não carrega sufixo de porta."""
        local = self._redirecionamento(porta_https="")
        self.assertEqual(local, "https://127.0.0.1/pagina")

    def test_redirect_customizado_carrega_a_porta_publicada(self):
        """Publicando TLS em outra porta, o Location precisa incluí-la."""
        local = self._redirecionamento(porta_https=":9443")
        self.assertEqual(local, "https://127.0.0.1:9443/pagina")

    def test_tls_responde_na_porta_publicada(self):
        """A requisição TLS real continua funcionando com a porta injetada."""
        conexao = self._subir(porta_https=":8443")
        status, headers, corpo = self._get(conexao, "/api/saude")
        self.assertEqual(status, 200)
        self.assertEqual(corpo, b"ok")
        self.assertIn("strict-transport-security", {k.lower() for k in headers})


def _remover(diretorio: Path) -> None:
    import shutil

    shutil.rmtree(diretorio, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
