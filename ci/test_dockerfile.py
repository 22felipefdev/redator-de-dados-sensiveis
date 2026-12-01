r"""Guarda: todo import local de api.py precisa entrar na imagem e no volume de dev."""
import ast
import io
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path

import yaml

RAIZ = Path(__file__).resolve().parent.parent


def _imports_locais(caminho: Path) -> set[str]:
    arvore = ast.parse(caminho.read_text(encoding="utf-8"))
    nomes = set()
    for no in ast.walk(arvore):
        if isinstance(no, ast.Import):
            nomes.update(alias.name.split(".")[0] for alias in no.names)
        elif isinstance(no, ast.ImportFrom) and no.level == 0 and no.module:
            nomes.add(no.module.split(".")[0])
    return nomes


def _modulos_transitivos() -> set[str]:
    encontrados = set()
    fila = [RAIZ / "api.py"]
    while fila:
        atual = fila.pop()
        for nome in _imports_locais(atual):
            caminho = RAIZ / f"{nome}.py"
            if caminho.is_file() and nome not in encontrados:
                encontrados.add(nome)
                fila.append(caminho)
    return encontrados


def _linhas_copy() -> list[str]:
    linhas = (RAIZ / "Dockerfile").read_text(encoding="utf-8").splitlines()
    resultado = []
    atual = ""
    for linha in linhas:
        trecho = linha.strip()
        atual = f"{atual} {trecho}" if atual else trecho
        if not atual.startswith("COPY ") or "--from=" in atual:
            atual = ""
            continue
        if not linha.rstrip().endswith("\\"):
            resultado.append(atual)
            atual = ""
    return resultado


def _arquivos_copiados() -> set[str]:
    arquivos = set()
    for linha in _linhas_copy():
        for parte in linha.split()[1:-1]:
            if parte.endswith((".py", ".json")):
                arquivos.add(Path(parte).name)
    return arquivos


class TesteImagemDaApi(unittest.TestCase):
    def test_imports_locais_estao_no_copy(self):
        faltando = sorted(
            f"{nome}.py"
            for nome in _modulos_transitivos()
            if f"{nome}.py" not in _arquivos_copiados()
        )
        self.assertEqual(faltando, [], "modulos ausentes no COPY do Dockerfile")

    def test_compose_de_desenvolvimento_monta_os_modulos(self):
        conteudo = (RAIZ / "docker-compose.yml").read_text(encoding="utf-8")
        for nome in sorted(_modulos_transitivos()):
            with self.subTest(modulo=nome):
                self.assertIn(f"./{nome}.py:/app/{nome}.py:ro", conteudo)

    def test_configuracao_do_ocr_entra_na_imagem_e_no_volume(self):
        """C2: o arquivo versionado de parâmetros precisa chegar ao container."""
        dockerfile = (RAIZ / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("config/ocr.json", dockerfile)
        compose = (RAIZ / "docker-compose.yml").read_text(encoding="utf-8")
        self.assertIn("./config:/app/config:ro", compose)


class TesteComposeDeProducao(unittest.TestCase):
    def test_api_nao_e_publicada_no_host(self):
        compose = yaml.safe_load(
            (RAIZ / "docker-compose.prod.yml").read_text(encoding="utf-8")
        )
        api = compose["services"]["api"]
        self.assertNotIn("network_mode", api)
        self.assertEqual(
            api.get("ports", []),
            [],
            "API nao pode ser publicada no host; so o proxy deve alcança-la",
        )

    def test_release_nao_publica_a_api_no_host(self):
        conteudo = (RAIZ / "docker-compose.release.yml").read_text(encoding="utf-8")
        inicio = conteudo.index("  api:")
        fim = conteudo.index("  web:", inicio)
        bloco = conteudo[inicio:fim]
        self.assertNotIn("ports:", bloco, "release nao pode reintroduzir porta da API")
        self.assertIn("build: !reset null", bloco)

    def test_web_continua_publica_para_o_navegador(self):
        compose = yaml.safe_load(
            (RAIZ / "docker-compose.prod.yml").read_text(encoding="utf-8")
        )
        portas = compose["services"]["web"].get("ports", [])
        self.assertEqual(len(portas), 2)
        self.assertTrue(portas[0].endswith(":8080"))
        self.assertTrue(portas[1].endswith(":8443"))

    def test_web_monta_certificados_tls_fora_do_repositorio(self):
        compose = yaml.safe_load(
            (RAIZ / "docker-compose.prod.yml").read_text(encoding="utf-8")
        )
        web = compose["services"]["web"]
        api = compose["services"]["api"]
        self.assertIn(
            "${TLS_CERT_DIR:?Defina TLS_CERT_DIR com fullchain.pem e privkey.pem}:/etc/nginx/certs:ro",
            web.get("volumes", []),
        )
        self.assertIn(
            "https://localhost:${WEB_PORT:-5173}",
            api.get("environment", {}).get("CORS_ORIGINS", ""),
        )

    def test_producao_configura_rotacao_dos_logs(self):
        compose = yaml.safe_load(
            (RAIZ / "docker-compose.prod.yml").read_text(encoding="utf-8")
        )
        for servico in ("api", "web"):
            with self.subTest(servico=servico):
                registro = compose["services"][servico]["logging"]
                self.assertEqual(registro["driver"], "json-file")
                opcoes = registro["options"]
                self.assertEqual(opcoes["max-size"], "10m")
                self.assertEqual(opcoes["max-file"], "3")

    def test_producao_configura_ttl_e_unidade_da_trilha(self):
        compose = yaml.safe_load(
            (RAIZ / "docker-compose.prod.yml").read_text(encoding="utf-8")
        )
        ambiente = compose["services"]["api"]["environment"]
        self.assertEqual(ambiente["TEMP_TTL_SEGUNDOS"], "86400")
        self.assertEqual(ambiente["LIMPEZA_INTERVALO_SEGUNDOS"], "3600")
        self.assertEqual(ambiente["AUDIT_TENANT"], "${AUDIT_TENANT:-padrao}")

    def test_producao_fixa_modo_scaneado_primeiro(self):
        compose = yaml.safe_load(
            (RAIZ / "docker-compose.prod.yml").read_text(encoding="utf-8")
        )
        ambiente = compose["services"]["api"]["environment"]
        self.assertEqual(ambiente["PDF_TEXTO_NATIVO"], "0")

    def test_release_nao_sobrescreve_a_retencao(self):
        conteudo = (RAIZ / "docker-compose.release.yml").read_text(encoding="utf-8")
        self.assertNotIn("logging:", conteudo)


    def test_proxies_injetam_a_mesma_credencial_da_api(self):
        arquivos = ("docker-compose.yml", "docker-compose.prod.yml")
        for nome in arquivos:
            compose = yaml.safe_load((RAIZ / nome).read_text(encoding="utf-8"))
            with self.subTest(compose=nome):
                api = compose["services"]["api"]["environment"]
                web = compose["services"]["web"]["environment"]
                self.assertIn("AUTH_TOKEN_ANALISAR", api)
                self.assertEqual(api["AUTH_TOKEN_ANALISAR"], web["API_AUTH_TOKEN"])


class TesteGitignore(unittest.TestCase):
    def test_idea_e_env_estao_ignorados_na_raiz(self):
        linhas = (RAIZ / ".gitignore").read_text(encoding="utf-8").splitlines()
        entradas = {
            linha.strip()
            for linha in linhas
            if linha.strip() and not linha.strip().startswith("#")
        }
        for entrada in (".idea/", ".env", "certs/"):
            with self.subTest(entrada=entrada):
                self.assertIn(entrada, entradas)


class TesteAtributosDeExportacao(unittest.TestCase):
    def test_git_archive_exclui_segredos_e_rascunhos(self):
        """Reproduz um commit com .env/eval/.idea e confere o zip gerado."""
        atributos = (RAIZ / ".gitattributes").read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as temporario:
            raiz = Path(temporario)
            subprocess.run(["git", "init", "-q"], cwd=raiz, check=True)
            (raiz / ".gitattributes").write_text(atributos, encoding="utf-8")
            dados = {
                ".gitattributes": atributos,
                "api.py": "VALOR_FICTICIO\n",
                ".env": "VALOR_FICTICIO\n",
                ".idea/workspace.xml": "VALOR_FICTICIO\n",
                "eval/notas.txt": "VALOR_FICTICIO\n",
            }
            for caminho, conteudo in dados.items():
                destino = raiz / caminho
                destino.parent.mkdir(parents=True, exist_ok=True)
                destino.write_text(conteudo, encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=raiz, check=True)
            subprocess.run(
                [
                    "git",
                    "-c",
                    "user.email=teste@example.com",
                    "-c",
                    "user.name=Teste",
                    "commit",
                    "-qm",
                    "preparacao",
                ],
                cwd=raiz,
                check=True,
            )
            arquivado = subprocess.run(
                ["git", "archive", "--format=zip", "HEAD"],
                cwd=raiz,
                capture_output=True,
                check=True,
            ).stdout
        with zipfile.ZipFile(io.BytesIO(arquivado)) as pacote:
            nomes = set(pacote.namelist())
        self.assertEqual(
            nomes,
            {".gitattributes", "api.py"},
            "git archive nao pode conter .env, .idea/ nem eval/",
        )


if __name__ == "__main__":
    unittest.main()
