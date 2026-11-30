# Plano de adequação para uso empresarial — entregável ao DPO

> **Destinatário:** DPO / time de governança de dados.
> **Objetivo:** permitir avaliação de risco e decisão de uso do PrivacyDocs em ambiente empresarial.
> **Escopo pretendido:** documentos profissionais escaneados em impressora (PDFs com imagem de página), com análise local e isolada.
> **Premissa de negócio:** o uso inicial é controlado, em ambiente da própria organização. Não é um SaaS aberto a público nem multi-tenant irrestrito nesta fase.

---

## 1. Importante: situação atual x situação desejada

### 1.1 Situação atual (comprovada no repositório)
- A API detecta dados por **regex + Presidio locais**; Tesseract faz OCR local; nenhum texto bruto volta na resposta da análise.
- A redação é aplicada no navegador para imagem/PDF; `/api/censurar` também existe para redação no servidor.
- Não há **autenticação, autorização, tenant, auditoria persistente, retenção/apagamento formal** implementados no código da API.
- `IA_CONTEXTO` é **opt-in**, desligado por padrão e fora do gate determinístico. Quando ligado, o texto mascarado dos confirmados pode sair para provedor externo.
- O corpus sintético local serve para o gate de recall/FP, mas **não é corpus representativo de documentos profissionais reais**.
- Existe verificação por página e falha fechada para página escaneada sem palavras reconhecidas, além de limites de OCR e tamanho de corpo.

### 1.2 Situação desejada (para aprovação do DPO)
1. **Isolamento forte:**TLS no acesso, API em rede privada, sem egress de IA por padrão, sem cache de conteúdo sensível, arquivos temporários efêmeros e apagados.
2. **Consistência para PDF escaneado:** pipeline fixo de OCR/pré-processamento, decisão explícita entre “texto nativo” e “OCR”, verificação por página e falha fechada em caso ambíguo.
3. **Conformidade operacional:** trilha de auditoria sem PII, retenção e apagamento definidos, responsáveis e evidências.
4. **Qualidade mensurável:** corpus versionado de documentos escaneados anonimizados, métricas por classe de dado e por página, execução periódica.
5. **Fluxo de saída completo:** redação confiável para PDF/image e regra explícita para arquivos de texto (redação real ou recusa).

---

## 2. Passo a passo (plano de trabalho)

Cada passo abaixo tem **critério de aceite** que pode ser verificado por teste, configuração ou evidência documental. A ordem é deliberada: primeiro isolamento, depois consistência de análise, depois evidências para o DPO.

### Fase A — Isolamento e fronteira de dados

| # | Ação | Critério de aceite | Evidência entregue |
| --- | --- | --- | --- |
| A1 | Fixar implantação com **TLS obrigatório no edge** (Nginx ou proxy corporativo) | HTTP sem TLS redireciona ou falha; HSTS configurado; nenhum serviço interno publicado diretamente | `docker-compose.prod.yml`, `web/nginx.conf`, captura de configuração aprovada pelo time de infra |
| A2 | Manter API em **rede privada**, apenas o proxy acessa a porta 8000 | Não existe regra de firewall/compose expondo `0.0.0.0:8000` em produção | Revisão de compose + inventário de portas |
| A3 | Definir **modo padrão sem egress de IA** (`IA_CONTEXTO=0`) | Variáveis de provedor/chave ausentes em produção; resposta expõe só `ia_contexto_disponivel=false` | Configuração de ambiente + teste de resposta |
| A4 | Se houver IA externa, exigir **autorização formal por caso de uso** | DPO aprova fornecedor, região, DPA e categoria de dados permitida antes de ligar a flag | Registro de avaliação de fornecedor (fora do repo, se confidencial) |
| A5 | Proibir **cache de conteúdo sensível** em memória | Nenhum objeto em processo guarda texto do documento entre requisições; cache existente é invalidado ao final da requisição | Revisão de código + teste de requisições repetidas com payloads distintos |
| A6 | Definir **diretório temporário efêmero** e apagar após resposta/falha | Upload temporário removido em sucesso e exceção; sem arquivos órfãos após 24 h | Teste automatizado + rotina de limpeza documentada |
| A7 | Separar ambientes e segredos (dev, homologação, produção) | Chaves e configurações nunca versionadas; `.env` fora do Git; segredos gerenciados pelo cofre corporativo | Política de segredos + varredura (Gitleaks) verde |

**Status atual:** A3, A7 parcialmente atendidos; A1/A2 parcialmente (loopback + Nginx/headers/rate limit); A5/A6 pendentes de formalização e teste; A4 depende de decisão do DPO.

---

### Fase B — Identidade, autorização e trilha de decisão

| # | Ação | Critério de aceite | Evidência entregue |
| --- | --- | --- | --- |
| B1 | Autenticar usuários/serviços no edge ou na API | Toda chamada a `/api/analisar` e `/api/censurar` exige credencial válida | Configuração de SSO/OIDC ou token interno aprovado |
| B2 | Autorizar por perfil (`analisar`, `censurar`, `auditar`) | Perfil sem permissão não consegue censurar nem consultar trilha | Matriz de papéis aprovada + testes de acesso |
| B3 | Registrar evento de auditoria **sem conteúdo sensível** | Cada evento contém: timestamp, id de correlação, tenant/unidade, tipo de arquivo, tamanho, páginas, contagens por tipo, decisão e duração; nunca valores detectados nem texto | Evento estruturado em log/JSON + exemplo anonimizado |
| B4 | Definir retenção e apagamento | TTL de arquivos temporários, TTL de logs e prazo de apagamento aprovados; rotina automática existe | Política assinada + job/teste de limpeza |
| B5 | Tornar a saída rastreável | Cada resposta de censura recebe `id` de correlação; a trilha permite reconstruir a decisão sem expor o dado | Exemplo de resposta + evento de auditoria associado |

**Status atual:** B1/B2 não implementados; B3/B4/B5 pendentes. Esta fase é **bloqueadora** para “uso empresarial irrestrito”; para piloto controlado, pode ser substituída por controle de acesso na rede + registro manual, desde que o DPO aceite.

> Nota de privacidade: o sistema já evita devolver o texto bruto na resposta e evita expor fornecedor/modelo/chave. A auditoria proposta preserva essa propriedade.

---

### Fase C — Consistência para PDFs escaneados em impressora

| # | Ação | Critério de aceite | Evidência entregue |
| --- | --- | --- | --- |
| C1 | Formalizar **modo “scaneado primeiro”** | Todo PDF de entrada é tratado como imagem de página por padrão; texto nativo só entra se regra explícita permitir | Configuração/documentação + teste de PDF com texto nativo |
| C2 | Fixar parâmetros de OCR (idioma `por`, DPI alvo, pré-processamento, timeout por página) | Mesmo PDF escaneado gera mesma saída em execuções repetidas no mesmo ambiente | Teste de repetibilidade + arquivo de configuração versionado |
| C3 | Manter **verificação por página** | Toda ocorrência detectada em uma página precisa de caixa/OCR correspondente ou é sinalizada/falha fechada | Testes `TesteOcorrenciasPorPagina` e `TesteVerificacaoDePaginaEscaneada` |
| C4 | Política de ambiguidade | Tipo crítico sem caixa confiável não é aprovado automaticamente; vai para revisão ou bloqueia a saída | Matriz de decisão aprovada + teste de falha fechada |
| C5 | Pós-processamento controlado | Correções de OCR documentadas, versionadas e limitadas a padrões conhecidos; nada “adivinha” dado ausente | Lista de regras + testes de regressão |
| C6 | Cobertura de classes relevantes para documento profissional | CPF/CNPJ/RG/CNH/título/PIS-NIS/CEP/e-mail/telefone/conta/agência/PIX confirmados por regra; nome/local e CPF inválido rotulado apenas em `revisar` | Testes e contrato da API atualizados |
| C7 | Saída de PDF sem resíduo | Arquivo censurado não contém o dado original em camada de texto extraível; página escaneada sem OCR confiável não é copiada sem tarja | Testes de censura + amostra de validação |
| C8 | Arquivos de texto | Regra explícita: censura real no `.txt` **ou** recusa com mensagem clara; nunca “original com aviso” silencioso | Teste de ponta a ponta para `.txt` |

**Status atual:** C3/C6/C7 parcialmente atendidos; C1/C2/C4/C5/C8 pendentes. Item 21 já entrega base importante para C3/C7.

---

### Fase D — Qualidade, corpus e evidência para o DPO

| # | Ação | Critério de aceite | Evidência entregue |
| --- | --- | --- | --- |
| D1 | Criar **corpus versionado anonimizado** de PDFs escaneados de impressora | Amostras por tipo de documento (contrato, formulário, laudo, carta), com ground truth revisionado | Repositório de corpus com controle de acesso (pode ser separado do código) |
| D2 | Separar métricas por classe e por página | Relatório mostra recall/FP por tipo de dado e por layout/tipo de documento | Relatório de avaliação versionado |
| D3 | Manter gate determinístico | `python ci/verificar.py --web web` verde com recall ≥99% e FP ≤2 no corpus sintético atual | Saída do gate no CI |
| D4 | Executar avaliação realista periodicamente | Job semanal/noturno sobre corpus representativo, com limites de variação aceitos pelo DPO | Histórico de execuções e comparativo |
| D5 | Registrar incidentes e falsos negativos | Cada falha real vira caso de teste ou ajuste de regra, sem alterar ground truth sem aprovação | Log de incidentes + commits de teste |

**Status atual:** D3 atendido; D1/D2/D4/D5 pendentes. O corpus local `eval/corpus/` existe para diagnóstico, mas **não é versionado** e é sintético — não substitui D1.

---

### Fase E — Operação, escala e observabilidade

| # | Ação | Critério de aceite | Evidência entregue |
| --- | --- | --- | --- |
| E1 | Limites distribuídos por unidade/usuário | Rate limit não depende só de IP; há cota por identidade autenticada | Configuração de gateway/limites + teste |
| E2 | Fila persistente para OCR pesado | Picos não derrubam a API; retries e backpressure configurados | Diagrama + teste de carga |
| E3 | Métricas e alertas | Latência por página, erros de OCR, taxa de revisão, tamanho de fila e tempo de limpeza são observáveis | Dashboard + politica de alerta |
| E4 | Runbook de incidentes | Passos para conter vazamento, revogar acesso, apagar artefatos e comunicar | Documento aprovado |

**Status atual:** não implementado; recomendado após Fase A–D, ou antes se o volume de página/hora for alto.

---

## 3. Sequência recomendada de execução (checklist)

1. **A1–A7:** fechar isolamento e egress; obter decisão formal sobre IA externa.
2. **B1–B5:** autenticação/autorização + auditoria/retensão/apagamento (mesmo que implementados no edge no início).
3. **C1–C8:** homologar pipeline “somente escaneado” com corpus de impressora; fixar OCR e regras de ambiguidade.
4. **D1–D5:** medir recall/FP por classe e por layout; registrar evidências para o DPO.
5. **E1–E4:** escalar e operar com filas, limites e observabilidade.

**Marco mínimo para piloto controlado:** A1–A7 + C1–C8 + B3/B4 com aprovação do DPO.  
**Marco para uso empresarial irrestrito:** Fases A–E completas e evidências aprovadas.

---

## 4. O que já pode ser entregue agora ao DPO

- Código e testes do backend determinístico: regex + Presidio + OCR local.
- Contrato da API sem texto bruto e sem fornecedor/modelo/chave.
- Campo `revisar` separado de `itens`, com NER local e CPF inválido rotulado, nunca pré-marcado.
- Verificação por página e limpeza de arquivo com tarja por ocorrência em PDF/image.
- Gate determinístico com recall ≥99% e FP ≤2 sobre o corpus sintético atual.
- Documentação de limites de OCR, tamanho de corpo e mask antes de IA (quando `IA_CONTEXTO=1`).

**Não entregar como se fosse conformidade concluída:** autenticação, autorização, auditoria persistente, retenção/apagamento automáticos, corpus real versionado, pipeline “somente escaneado” homologado, ou modo SaaS multi-tenant.

---

## 5. Matriz de risco resumida (para discussão com o DPO)

| Risco | Impacto | Mitigação / fase |
| --- | --- | --- |
| Exposição de documento por API sem auth | Alto | B1/B2 + A1/A2 |
| Envio de texto a provedor externo | Alto | A3/A4 + mascaramento existente |
| PII em cache/log/temporário | Alto | A5/A6 + B3 |
| Falso negativo em PDF escaneado de baixa qualidade | Alto | C1–C5 + D1/D2 |
| Redação incompleta em PDF complexo | Alto | C7 + teste pós-censura |
| Texto devolvido sem redação | Médio/Alto | C8 |
| Falsos positivos gerando revisão excessiva | Médio | D2/D4 + campo `revisar` separado |
| Indisponibilidade em pico de OCR | Médio | E1/E2/E3 |

---

## 6. Controle de alterações do planejamento

| Data | Versão | Mudança |
| --- | --- | --- |
| 2026-11-30 | 1.0 | Primeira entrega ao DPO: plano em fases A–E, escopo de PDF escaneado, isolamento e marcos de aprovação. |

> Este documento é um **plano**, não um relatório de conformidade. A aprovação final depende de evidências das fases acima e da avaliação do DPO.
