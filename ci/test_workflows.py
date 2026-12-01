r"""Testes dos workflows: YAML válido e ações fixadas por SHA."""
import re
import unittest
from pathlib import Path

import yaml

RAIZ = Path(__file__).resolve().parent.parent
WORKFLOWS = sorted((RAIZ / ".github" / "workflows").glob("*.yml"))
ACAO_FIXA = re.compile(r"^[^@\s]+@[0-9a-f]{40}$")


class TesteWorkflows(unittest.TestCase):
    def test_workflows_existem(self):
        self.assertTrue(WORKFLOWS, "nenhum workflow encontrado")

    def test_yaml_valido(self):
        for caminho in WORKFLOWS:
            with self.subTest(arquivo=caminho.name):
                dados = yaml.safe_load(caminho.read_text(encoding="utf-8"))
                self.assertIsInstance(dados, dict)
                self.assertIn("jobs", dados)

    def test_acoes_fixadas_por_sha(self):
        for caminho in WORKFLOWS:
            dados = yaml.safe_load(caminho.read_text(encoding="utf-8"))
            for nome, trabalho in dados["jobs"].items():
                for passo in trabalho.get("steps", []):
                    uso = passo.get("uses")
                    if uso:
                        self.assertRegex(
                            uso,
                            ACAO_FIXA,
                            f"{caminho.name}/{nome}: ação móvel {uso}",
                        )

    def test_release_usa_front_do_monorepo(self):
        caminho = RAIZ / ".github" / "workflows" / "release.yml"
        conteudo = caminho.read_text(encoding="utf-8")
        self.assertNotIn("WEB_REPO", conteudo)
        self.assertNotIn("web_repo", conteudo)

        dados = yaml.safe_load(conteudo)
        web = dados["jobs"]["web"]
        self.assertNotIn("if", web)

        checkouts = [
            passo for passo in web["steps"]
            if str(passo.get("uses", "")).startswith("actions/checkout")
        ]
        self.assertEqual(len(checkouts), 1)
        self.assertNotIn("repository", checkouts[0].get("with", {}))

        builds = [
            passo for passo in web["steps"]
            if str(passo.get("uses", "")).startswith("docker/build-push-action")
        ]
        self.assertEqual(builds[0]["with"]["context"], "./web")
        self.assertEqual(builds[0]["with"]["file"], "./web/Dockerfile.prod")

    def test_release_publica_assets(self):
        conteudo = (RAIZ / ".github" / "workflows" / "release.yml").read_text(
            encoding="utf-8"
        )
        dados = yaml.safe_load(conteudo)
        self.assertEqual(dados["jobs"]["publicar"]["needs"], ["api", "web"])
        for asset in (
            "sbom-api.spdx.json",
            "image-digests.env",
            "sbom-web.spdx.json",
            "image-web.env",
        ):
            self.assertIn(asset, conteudo)

    def test_ci_inclui_front_local(self):
        caminho = RAIZ / ".github" / "workflows" / "ci.yml"
        dados = yaml.safe_load(caminho.read_text(encoding="utf-8"))
        passos = dados["jobs"]["verificar"]["steps"]
        comandos = [str(passo.get("run", "")) for passo in passos]
        self.assertTrue(any("npm ci --prefix web" in comando for comando in comandos))
        self.assertTrue(
            any(passo.get("env", {}).get("WEB_DIR") for passo in passos)
        )

    def test_ci_correcao_e_ignorados_do_trivy(self):
        dockerfile = (RAIZ / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("apt-get dist-upgrade -y --no-install-recommends", dockerfile)

        dados = yaml.safe_load(
            (RAIZ / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        )
        passos = dados["jobs"]["verificar"]["steps"]
        trivy = [
            passo
            for passo in passos
            if "trivy-action" in str(passo.get("uses", ""))
        ]
        self.assertEqual(len(trivy), 1)
        ignorados = trivy[0]["with"]["skip-files"].split(",")
        self.assertEqual(
            ignorados,
            [
                "/usr/local/lib/python3.13/site-packages/pip/_vendor/vendor.txt",
                "/usr/local/lib/python3.13/site-packages/pip/_vendor/bom.cdx.json",
            ],
        )


class TesteConfiguracaoDoProxy(unittest.TestCase):
    def test_nginx_api_limita_corpo_e_timeout_do_ocr(self):
        conteudo = (RAIZ / "web" / "nginx.conf.template").read_text(encoding="utf-8")
        inicio = conteudo.index("location /api/ {")
        fim = conteudo.index("\n    }", inicio)
        bloco = conteudo[inicio:fim]
        for diretiva in (
            "client_max_body_size 21m;",
            "client_body_timeout 120s;",
            "proxy_read_timeout 120s;",
        ):
            with self.subTest(diretiva=diretiva):
                self.assertIn(diretiva, bloco)

    def test_nginx_config_estruturalmente_valida(self):
        # O daemon nginx não roda no CI de testes unitários; ao menos garante
        # chaves balanceadas e toda diretiva terminada por ponto e vírgula.
        conteudo = (RAIZ / "web" / "nginx.conf.template").read_text(encoding="utf-8")
        profundidade = 0
        for linha in conteudo.splitlines():
            linha = linha.strip()
            if not linha or linha.startswith("#"):
                continue
            if linha.endswith("{"):
                profundidade += 1
            elif linha == "}":
                profundidade -= 1
                self.assertGreaterEqual(profundidade, 0)
            else:
                self.assertTrue(linha.endswith(";"), linha)
        self.assertEqual(profundidade, 0)

    def test_nginx_exige_tls_e_hsts(self):
        conteudo = (RAIZ / "web" / "nginx.conf.template").read_text(encoding="utf-8")
        for trecho in (
            "listen 8080;",
            "return 301 https://$host${PORTA_HTTPS}$request_uri;",
            "listen 8443 ssl;",
            "ssl_certificate /etc/nginx/certs/fullchain.pem;",
            "ssl_certificate_key /etc/nginx/certs/privkey.pem;",
            "ssl_protocols TLSv1.2 TLSv1.3;",
            'add_header Strict-Transport-Security "max-age=31536000; includeSubDomains" always;',
        ):
            with self.subTest(trecho=trecho):
                self.assertIn(trecho, conteudo)

    def test_nginx_oculta_versao_e_adiciona_headers_de_seguranca(self):
        conteudo = (RAIZ / "web" / "nginx.conf.template").read_text(encoding="utf-8")
        self.assertIn("server_tokens off;", conteudo)
        for trecho in (
            'add_header X-Content-Type-Options "nosniff" always;',
            'add_header X-Frame-Options "DENY" always;',
            'add_header Referrer-Policy "no-referrer" always;',
            'add_header Permissions-Policy "camera=(), microphone=(), geolocation=()" always;',
            "add_header Content-Security-Policy",
            "default-src 'self'",
            "frame-ancestors 'none'",
        ):
            with self.subTest(trecho=trecho):
                self.assertIn(trecho, conteudo)

    def test_nginx_limita_requisicoes_por_ip(self):
        conteudo = (RAIZ / "web" / "nginx.conf.template").read_text(encoding="utf-8")
        for zona in (
            "limit_req_zone $binary_remote_addr zone=api:10m rate=10r/s;",
            "limit_req_zone $binary_remote_addr zone=geral:10m rate=30r/s;",
            "limit_req zone=api burst=20 nodelay;",
            "limit_req zone=geral burst=60 nodelay;",
        ):
            with self.subTest(zona=zona):
                self.assertIn(zona, conteudo)
        # `location /` aparece duas vezes: o redirecionamento do servidor
        # HTTP e o dos estáticos no servidor TLS. O que tem rate limit é o
        # último; o primeiro só devolve 301.
        blocos = {
            "location /api/ {": conteudo.index("location /api/ {"),
            "location / {": conteudo.rindex("location / {"),
        }
        for trecho, inicio in blocos.items():
            fim = conteudo.index("\n    }", inicio)
            with self.subTest(trecho=trecho):
                self.assertIn("limit_req_status 429;", conteudo[inicio:fim])

    def test_front_trata_413_do_proxy_com_mensagem(self):
        conteudo = (RAIZ / "web" / "src" / "lib" / "redactor" / "api.ts").read_text(
            encoding="utf-8"
        )
        self.assertIn("resposta.status === 413", conteudo)
        self.assertIn("limite de 20 MB", conteudo)


    def test_vite_injeta_credencial_sem_vazar_ao_navegador(self):
        conteudo = (RAIZ / "web" / "vite.config.ts").read_text(encoding="utf-8")
        self.assertIn("process.env.API_AUTH_TOKEN", conteudo)
        self.assertIn("setHeader('Authorization'", conteudo)
        self.assertNotIn("VITE_API_AUTH_TOKEN", conteudo)

    def test_nginx_template_injeta_credencial_do_proxy(self):
        modelo = (RAIZ / "web" / "nginx.conf.template").read_text(encoding="utf-8")
        self.assertIn(
            'proxy_set_header Authorization "Bearer ${API_AUTH_TOKEN}";', modelo
        )
        entrypoint = (RAIZ / "web" / "entrypoint.sh").read_text(encoding="utf-8")
        self.assertIn("envsubst", entrypoint)
        dockerfile = (RAIZ / "web" / "Dockerfile.prod").read_text(encoding="utf-8")
        self.assertIn("/usr/local/bin/entrypoint.sh", dockerfile)


if __name__ == "__main__":
    unittest.main()
