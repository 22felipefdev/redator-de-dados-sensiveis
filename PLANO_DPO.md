# Plano de adequação para uso empresarial — entregável ao DPO

> **Destinatário:** DPO / time de governança de dados.
> **Objetivo:** permitir avaliação de risco e decisão de uso do PrivacyDocs em ambiente empresarial.
> **Escopo pretendido:** documentos profissionais escaneados em impressora (PDFs com imagem de página), com análise local e isolada.
> **Premissa de negócio:** o uso inicial é controlado, em ambiente da própria organização. Não é um SaaS aberto a público nem multi-tenant irrestrito nesta fase.

---

## 1. Importante: situação atual x situação desejada

### 1.1 Situação atual (comprovada no repositório)
- A API detecta dados por **regex + Presidio locais**; Tesseract faz OCR local; nenhum texto bruto volta na resposta da análise.
- A redação de imagem/PDF é aplicada pela API (`/api/censurar`); o front só renderiza a prévia e mostra o arquivo devolvido.
- Não há **autenticação, autorização, tenant, auditoria persistente, retenção/apagamento formal** implementados no código da API.
- `IA_CONTEXTO` é **opt-in**, desligado por padrão e fora do gate determinístico. Quando ligado, o texto **com os trechos confirmados mascarados por `█`** pode sair para provedor externo; sugestões sobrepostas a confirmados são descartadas. A auditoria do Copilot afirma “texto integral”, mas isso está desatualizado em relação ao código atual.
- A escolha e a contratação de eventual IA licenciada ficam com a **DPO**, fora do escopo técnico deste plano. O time mantém apenas o adaptador isolado e o contrato estável: a API expõe só `ia_contexto_disponivel`; fornecedor, modelo e chave não aparecem na resposta nem na UI; o mascaramento, o timeout, o campo `origem: "contexto"` e a regra de nunca pré-marcar sugestões permanecem como estão.
- O corpus sintético local serve para o gate de recall/FP, mas **não é corpus representativo de documentos profissionais reais**.
- CEP, CNH, título, PIS/NIS, NER local (`PERSON`/`LOCATION`) e CPF inválido rotulado já estão implementados. A auditoria do Copilot está desatualizada onde afirma que telefone, CEP, CNH ou dados bancários não existem. Ainda faltam, por exemplo, endereço completo, passaporte e validação/calibração mais ampla.
- Existe verificação por página e falha fechada para página escaneada sem palavras reconhecidas, além de limites de OCR e tamanho de corpo.

### 1.2 Situação desejada (para aprovação do DPO)
1. **Isolamento forte:** TLS no acesso, API em rede privada, sem egress de IA por padrão, sem cache de conteúdo sensível, arquivos temporários efêmeros e apagados.
2. **Consistência para PDF escaneado:** pipeline fixo de OCR/pré-processamento, decisão explícita entre “texto nativo” e “OCR”, verificação por página e falha fechada em caso ambíguo.
3. **Conformidade operacional:** trilha de auditoria sem PII, retenção e apagamento definidos, responsáveis e evidências.
4. **Qualidade mensurável:** corpus versionado de documentos escaneados anonimizados, métricas por classe de dado e por página, execução periódica, testes de segurança/fuzzing/performance.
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
| A8 | Proteger temporários por requisição com permissões restritas | Diretório `0700`, namespace por requisição, limpeza em sucesso/falha/crash, sem exposição entre tenants | Teste de permissões + revisão de código |
| A9 | Exigir **consentimento/autorização por documento** se IA externa for usada | Sem aprovação explícita, a requisição com `IA_CONTEXTO=1` é rejeitada; política registra finalidade e categoria permitida | Teste de rota + registro de aprovação |

**Status atual:** A1 concluído (`1cd5971`: TLS, HSTS e certificados fora do repo); A2 concluído (API sem publicação no host, somente rede interna do Compose); A5 concluído (OCR e IA sem cache entre requisições, resposta tardia descartada); A6/A8 concluídos (temporários `0700`, namespace por upload, limpeza em sucesso/falha e resíduos antigos removidos no startup); A3/A7 parcialmente atendidos; A9 pendente de formalização e teste. A4 depende da decisão da DPO; a escolha/contratação de IA licenciada é conduzida por ela e não é item técnico deste plano.

---

### Fase B — Identidade, autorização e trilha de decisão

| # | Ação | Critério de aceite | Evidência entregue |
| --- | --- | --- | --- |
| B1 | Autenticar usuários/serviços no edge ou na API | Toda chamada a `/api/analisar` e `/api/censurar` exige credencial válida | Configuração de SSO/OIDC ou token interno aprovado |
| B2 | Autorizar por perfil (`analisar`, `censurar`, `auditar`) | Perfil sem permissão não consegue censurar nem consultar trilha | Matriz de papéis aprovada + testes de acesso |
| B3 | Registrar evento de auditoria **sem conteúdo sensível** | Cada evento contém: timestamp, id de correlação, tenant/unidade, tipo de arquivo, tamanho, páginas, contagens por tipo, decisão e duração; nunca valores detectados nem texto | `auditoria.py` emite JSON no logger `privacydocs.auditoria`; unidade vem de `AUDIT_TENANT`, id de correlação é opaco por requisição; testes provam que dado e nome de arquivo não entram no evento |
| B4 | Definir retenção e apagamento | TTL de arquivos temporários, TTL de logs e prazo de apagamento aprovados; rotina automática existe | `api.py` limpa `req-*` a cada `LIMPEZA_INTERVALO_SEGUNDOS` e no encerramento; compose de produção rotaciona logs em 10 MiB × 3 arquivos; minuta de política abaixo, aguardando assinatura do DPO |
| B5 | Tornar a saída rastreável | Cada resposta de censura recebe `id` de correlação; a trilha permite reconstruir a decisão sem expor o dado | `X-Correlation-Id` em `/api/censurar` (sucesso e erro) com o mesmo id do evento; evento registra perfil, contagens e modos; exemplo no `README.md` |
| B6 | Proteger a trilha contra alteração | Eventos append-only, hash encadeado ou storage imutável, controle de acesso separado para `auditar` | Cadeia SHA-256 em memória com `seq`/`hash`/`hash_anterior` e verificação `integro`; `GET /api/auditoria?limite=100` exige perfil `auditar` e não gera evento; histórico durável segue no coletor de logs. Storage WORM/SIEM ainda depende de decisão de infraestrutura |

**Status atual:** B1 implementado com credencial interna injetada pelos proxies e falha fechada; B2 implementado com perfis `analisar`/`censurar`/`auditar` e `403` para token sem permissão; B3 implementado com evento JSON sem PII em `/api/analisar` e `/api/censurar`, incluindo negativas de autenticação; B4 implementado na parte técnica (limpeza periódica de temporários, rotação de logs e prazos configuráveis), restando a assinatura da política; B5 implementado com `X-Correlation-Id` apenas em `/api/censurar` e campos de decisão no evento; B6 implementado na parte técnica (cadeia de hash em memória e consulta restrita), restando storage imutável externo. A trilha durável ainda é o log local coletado externamente: imutabilidade real depende de decisão da infraestrutura. Esta fase é **bloqueadora** para “uso empresarial irrestrito”; para piloto controlado, pode ser substituída por controle de acesso na rede + registro manual, desde que o DPO aceite.

> Nota de privacidade: o sistema já evita devolver o texto bruto na resposta e evita expor fornecedor/modelo/chave. A auditoria proposta preserva essa propriedade.

#### Minuta de retenção — B4 (aguarda aprovação do DPO)

| Item | Valor proposto | Onde é aplicado |
| --- | --- | --- |
| Temporários por requisição | remoção imediata ao fim de sucesso ou falha | `_temporario_da_requisicao` |
| Resíduos de execução anterior | `TEMP_TTL_SEGUNDOS`, padrão `86400` (24 h) | limpeza no startup, no encerramento e a cada `LIMPEZA_INTERVALO_SEGUNDOS` (padrão `3600`) |
| Logs da API e do proxy | no máximo `10m` por arquivo, até `3` arquivos por serviço | `logging` do compose de produção |
| Evento de auditoria | somente metadados sem PII; prazo final definido pelo coletor externo | `privacydocs.auditoria` |

Esta tabela é proposta técnica, não política aprovada. O prazo de apagamento dos logs e a retenção da trilha precisam de decisão formal do DPO e do time de infraestrutura antes de qualquer uso empresarial.

---

### Fase C — Consistência para PDFs escaneados em impressora

| # | Ação | Critério de aceite | Evidência entregue |
| --- | --- | --- | --- |
| C1 | Formalizar **modo “scaneado primeiro”** | Todo PDF de entrada é tratado como imagem de página por padrão; texto nativo só entra se regra explícita permitir | `PDF_TEXTO_NATIVO=0` fixo no compose (com guarda no CI); `ocr.extrair_texto` rasteriza e roda OCR em toda página; `censura.censurar_pdf` ignora nativo sem opt-in; testes de PDF nativo com e sem a regra |
| C2 | Fixar parâmetros de OCR (idioma `por`, DPI alvo, pré-processamento, timeout por página) | Mesmo PDF escaneado gera mesma saída em execuções repetidas no mesmo ambiente | Arquivo versionado `config/ocr.json` como fonte única em `ocr.py` (com `ocr_posicoes.py` e `censura.py` importando dele), teste de repetibilidade (mesmo PDF, duas extrações idênticas) e guarda do COPY/mount no CI |
| C3 | Manter **verificação por página** | Toda ocorrência detectada em uma página precisa de caixa/OCR correspondente ou é sinalizada/falha fechada | Testes `TesteOcorrenciasPorPagina` e `TesteVerificacaoDePaginaEscaneada` |
| C4 | Política de ambiguidade | Tipo crítico sem caixa confiável não é aprovado automaticamente; vai para revisão ou bloqueia a saída | Matriz de decisão aprovada + teste de falha fechada |
| C5 | Pós-processamento controlado | Correções de OCR documentadas, versionadas e limitadas a padrões conhecidos; nada “adivinha” dado ausente | Lista de regras + testes de regressão |
| C6 | Cobertura de classes relevantes para documento profissional | CPF/CNPJ/RG/CNH/título/PIS-NIS/CEP/e-mail/telefone/conta/agência/PIX confirmados por regra; nome/local e CPF inválido rotulado apenas em `revisar` | Testes e contrato da API atualizados |
| C7 | Saída de PDF sem resíduo | Arquivo censurado não contém o dado original em camada de texto extraível; página escaneada sem OCR confiável não é copiada sem tarja | Testes de censura + amostra de validação |
| C8 | Arquivos de texto | Regra explícita: censura real no `.txt` **ou** recusa com mensagem clara; nunca “original com aviso” silencioso | Decisão: **recusa explícita** — `/api/censurar` devolve `415` com mensagem clara para `.txt`/`.csv`/`.json`/`.log`/`.py`, sem ecoar o dado; `/api/analisar` continua aceitando texto; testes `test_censurar_texto_recusa_com_mensagem_clara` e `test_analisar_texto_continua_permitido` |
| C9 | Sanitização real de PDF (bloqueante) | Não confiar apenas em overlay/renderização: remover metadados, anexos, JavaScript, links, anotações, camadas ocultas e objetos fora das páginas; regenerar PDF limpo | Teste pós-sanitização com PDFs complexos + revisão de segurança |
| C10 | Validação pós-redação obrigatória | Após gerar o arquivo, reextrair texto/camadas e confirmar ausência dos valores censurados; falhar fechado se não der para provar | Relatório de validação por job + teste automatizado |
| C11 | Normalização controlada antes da detecção | NFKC, remoção de invisíveis, quebras e separadores padronizados com tabela de offsets; preservar confiança OCR vs. texto nativo | Testes Unicode/OCR + revisão de offsets |
| C12 | Limites duros contra PDF malicioso | Limite de páginas, DPI, megapixels, tempo por página, memória, expansão/decompression bombs e processamento em sandbox | Testes de bomb/fuzz + configuração versionada |

> A auditoria do Copilot classificou a sanitização de PDF como **CRÍTICO**: a redação visual/renderização por página não prova que metadados, anexos ou objetos ocultos foram removidos. C9/C10 passam a ser tratadas como bloqueantes antes de qualquer uso empresarial.

**Status atual:** C1 e C2 implementados — OCR obrigatório por página com texto nativo apenas por `PDF_TEXTO_NATIVO=1`, inclusive na censura, e parâmetros de OCR fixados em `config/ocr.json`; C3 concluído — a verificação por página falha fechada está mantida pelas classes `TesteOcorrenciasPorPagina` e `TesteVerificacaoDePaginaEscaneada`, verdes no gate; C4 concluído — matriz de decisão de ambiguidade na seção 6, com os testes de confirmação, revisão e bloqueio sem caixa verdes; C5 concluído — lista de regras de pós-processamento na seção 8, travada por `TestePosProcessamentoControlado`; C6/C7 parcialmente atendidos; C8 concluído — arquivos de texto são recusados na censura com `415` e mensagem clara, sem devolver o original, e a análise de texto segue suportada; C9/C10/C11/C12 pendentes. O item 21 entrega a base de C3 e parte de C7. CEP/CNH/título/PIS-NIS e NER já entregues em C6. A saída de páginas sem alvo ainda preserva texto nativo — a rasterização integral da saída fica para C9/C10.

---

### Fase D — Qualidade, corpus e evidência para o DPO

| # | Ação | Critério de aceite | Evidência entregue |
| --- | --- | --- | --- |
| D1 | Criar **corpus versionado anonimizado** de PDFs escaneados de impressora | Amostras por tipo de documento (contrato, formulário, laudo, carta), com ground truth revisionado | Repositório de corpus com controle de acesso (pode ser separado do código) |
| D2 | Separar métricas por classe e por página | Relatório mostra recall/FP por tipo de dado e por layout/tipo de documento | Relatório de avaliação versionado |
| D3 | Manter gate determinístico | `python ci/verificar.py --web web` verde com recall ≥99% e FP ≤2 no corpus sintético atual | Saída do gate no CI |
| D4 | Executar avaliação realista periodicamente | Job semanal/noturno sobre corpus representativo, com limites de variação aceitos pelo DPO | Histórico de execuções e comparativo |
| D5 | Registrar incidentes e falsos negativos | Cada falha real vira caso de teste ou ajuste de regra, sem alterar ground truth sem aprovação | Log de incidentes + commits de teste |
| D6 | Testes de segurança e robustez | Fuzzing de PDF/imagem, polyglot/MIME, path traversal, decompression bomb, anexos/metadados, concorrência e benchmark do limite de 20 MiB | Suíte `security`/`performance` + relatórios |
| D7 | Tornar baseline obrigatório no CI | Gate falha quando corpus versionado estiver ausente ou divergente do contrato aprovado | Configuração do CI + execução verde |

**Status atual:** D3 atendido; D1/D2/D4/D5/D6/D7 pendentes. O corpus local `eval/corpus/` existe para diagnóstico, mas **não é versionado** e é sintético — não substitui D1.

---

### Fase E — Operação, escala e observabilidade

| # | Ação | Critério de aceite | Evidência entregue |
| --- | --- | --- | --- |
| E1 | Limites distribuídos por unidade/usuário | Rate limit não depende só de IP; há cota por identidade autenticada | Configuração de gateway/limites + teste |
| E2 | Fila persistente para OCR pesado | Picos não derrubam a API; retries e backpressure configurados | Diagrama + teste de carga |
| E3 | Métricas e alertas | Latência por página, erros de OCR, taxa de revisão, tamanho de fila e tempo de limpeza são observáveis | Dashboard + politica de alerta |
| E4 | Runbook de incidentes | Passos para conter vazamento, revogar acesso, apagar artefatos e comunicar | Documento aprovado |
| E5 | Separação de camadas e interfaces | `domain`, `application`, `adapters`, `infra`; OCR, detector e sanitizador substituíveis por configuração | Diagrama + testes de contrato |
| E6 | Configuração validada no startup | Variáveis obrigatórias com ranges e fail-fast; CORS sem fallback permissivo em produção | Testes de startup + config versionada |

**Status atual:** não implementado; recomendado após Fase A–D, ou antes se o volume de página/hora for alto.

---

## 3. Sequência recomendada de execução (checklist)

1. **A1–A9:** fechar isolamento e egress; registrar a decisão da DPO sobre IA externa e o consentimento por documento.
2. **B1–B6:** autenticação/autorização + auditoria/retensão/apagamento (mesmo que implementados no edge no início).
3. **C1–C12, com C9/C10 primeiro:** homologar sanitização real e validação pós-redação; depois pipeline “somente escaneado”, OCR fixo e regras de ambiguidade.
4. **D1–D7:** medir recall/FP por classe e por layout; registrar evidências, fuzzing/segurança e baseline obrigatório.
5. **E1–E6:** escalar e operar com filas, limites, observabilidade e camadas separadas.

**Marco mínimo para piloto controlado:** A1–A9 + C1–C12 + B3/B4 com aprovação do DPO.
**Marco para uso empresarial irrestrito:** Fases A–E completas e evidências aprovadas. **C9/C10 são bloqueantes mesmo para piloto se o arquivo for chamado de “censurado”.**

### Checklist de prontidão de release

| Gate | Critério |
| --- | --- |
| Funcional | Suíte da API verde, gate determinístico verde, corpus representativo avaliado |
| Segurança | A1–A9 e B1–B6 fechados; fuzzing/DoS aprovados |
| Sanitização | C9/C10 aprovados com PDFs complexos escaneados |
| Operação | E1–E6 implementados ou exceções aceitas pelo DPO |
| Artefatos | Imagens assinadas com versão nova, SBOM/atestado, release notes, runbook, changelog e instruções de rollback |
| Versionamento | Não mover `v1.0.0`; criar tag nova somente após os gates acima |

**Hoje:** há automação de release com imagens assinadas, SBOM e `docker-compose.release.yml` por digest; o que falta é fechar os gates de segurança, sanitização e evidências antes de criar a próxima tag.

### Itens de endurecimento pedidos fora do ciclo

| # | Item | Prioridade | Status |
| --- | --- | --- | --- |
| 1 | Fechar `GET /api/auditoria` no proxy público (bloqueio no Nginx ou rota administrativa com autenticação própria, sem confiar no token de serviço injetado) | Confidencialidade | **Concluído** — `location = /api/auditoria` com `404` nos dois blocos do Nginx; teste de requisição real em `ci/test_nginx.py` |
| 2 | Corrigir o destino do redirect HTTPS (publicar TLS em `443:8443` e HTTP em `80:8080`, ou injetar a porta no template) | Bloqueador de deploy | **Concluído** — compose publica `80:8080`/`443:8443`, `HTTPS_PORT` chega ao entrypoint e o `Location` do `301` leva a porta; teste real default e customizado em `ci/test_nginx.py` |
| 3 | Eliminar anexos associados de PDF: remover `/AF` e referências a arquivos embutidos de forma recursiva, rejeitando a saída se a pós-verificação achar anexo | Confidencialidade | **Concluído** — `_remover_anexos` varre a partir de `saida.Root` e apaga `/AF` e objetos de arquivo embutido; `_exigir_sem_anexo` reabre os bytes gravados e levanta `CensuraNaoVerificadaError` se sobrar anexo; sem rasterização (texto preservado); testes com PDFs sintéticos em `/Names`/`/AF` em páginas alteradas e preservadas (`d29bf58`) |
| 4 | Orçamento agregado de rasterização: somar os pixels estimados de todas as páginas e rejeitar antes do OCR ao ultrapassar o teto, com teto e concorrência dimensionados por benchmark de RAM | Proteção operacional | Concluído |
| 5 | Censurar só o valor de campo de formulário, nunca o rótulo: nome, idade, CPF, RG, data de nascimento, sexo, signo, nome da mãe, nome do pai, e-mail, senha, CEP, endereço, número, bairro, cidade, estado, telefone fixo, celular, altura, peso, tipo sanguíneo e cor | Precisão da censura | **Concluído** — `campos.py` reconhece o rótulo só com separador explícito (`:`, `-`, `=`, `–`/`—`), valida o valor por tipo e devolve o intervalo exato e o rótulo separado (`rotulo` no JSON); o NER local corta o rótulo, a quebra de linha e siglas curtas; o cliente exige borda de palavra e aceita unidade após número; `TesteCamposDeFormulario`, `TesteRotuloDeSugestaoIa` e `TesteCampoDeRevisao` verdes, gate mantido em recall ≥99%/FP ≤2 (`e721a77`) |

---

## 4. O que já pode ser entregue agora ao DPO

- Código e testes do backend determinístico: regex + Presidio + OCR local.
- Contrato da API sem texto bruto e sem fornecedor/modelo/chave.
- Campo `revisar` separado de `itens`, com NER local e CPF inválido rotulado, nunca pré-marcado.
- Verificação por página e limpeza de arquivo com tarja por ocorrência em PDF/image.
- Gate determinístico com recall ≥99% e FP ≤2 sobre o corpus sintético atual.
- Novos tipos já implementados após a auditoria: CEP, CNH, título, PIS/NIS, NER local e CPF inválido rotulado em `revisar`.
- Documentação de limites de OCR, tamanho de corpo e mask antes de IA (quando `IA_CONTEXTO=1`).

**Não entregar como se fosse conformidade concluída:** autenticação, autorização, auditoria persistente, retenção/apagamento automáticos, corpus real versionado, pipeline “somente escaneado” homologado, sanitização real de PDF com validação pós-redação, ou modo SaaS multi-tenant.

---

## 5. Matriz de risco resumida (para discussão com o DPO)

| Risco | Impacto | Mitigação / fase |
| --- | --- | --- |
| Exposição de documento por API sem auth | Alto | B1/B2 + A1/A2 |
| Envio de texto a provedor externo | Alto | A3/A4/A9 + mascaramento existente |
| Decisão de IA externa sem registro da DPO | Alto | A4/A9 + registro fora do repositório |
| PII em cache/log/temporário | Alto | A5/A6 + B3 |
| Falso negativo em PDF escaneado de baixa qualidade | Alto | C1–C5 + D1/D2 |
| Redação incompleta em PDF complexo | Alto | C7/C9/C10 + teste pós-censura |
| Metadados/anexos/objetos ocultos sobrevivem à censura | Alto | C9/C10 + D6 |
| PDF malicioso ou imagem gigante causa DoS | Alto | C12 + D6 + fila/sandbox em E2 |
| Texto devolvido sem redação | Médio/Alto | C8 |
| Falsos positivos gerando revisão excessiva | Médio | D2/D4 + campo `revisar` separado |
| Indisponibilidade em pico de OCR | Médio | E1/E2/E3 |

---

## 6. Matriz de decisão de ambiguidade (evidência de C4)

Proposta técnica para aprovação do DPO, na mesma linha da matriz de risco. Nada é aprovado por inferência: regex e Presidio decidem, o cliente escolhe, confirmados vêm pré-marcados e a IA nunca vem marcada. Para cada situação ambígua, o que o sistema faz hoje:

| Situação ambígua | O que o sistema faz | Mecanismo | Evidência (teste) |
| --- | --- | --- | --- |
| Regex e Presidio concordam | Aprovado: entra em `itens` e vem pré-marcado para censura | `detector.cruzar_evidencias` exige as duas camadas | `TesteCpfInvalidoParaRevisao.test_cpf_valido_continua_confirmado_e_nao_vai_para_revisar` |
| Só uma das camadas achou | Não vira item confirmado: sem a segunda opinião não há aprovação | cruzamento por interseção das camadas | `TestEmailQuebrado.test_sem_quebra_valida_nao_gera_item` |
| CPF com dígito verificador inválido | Vai para `revisar`, sempre com `selecionar_por_padrao: false` | `extrair_cpfs_invalidos` no detector | `TesteCpfInvalidoParaRevisao.test_cpf_invalido_com_rotulo_vai_para_revisar` |
| NER local (nome, local) | Só sugestão em `revisar`, fora de `itens`, desmarcada | `com_revisar=True` no detector | `TesteCampoDeRevisao.test_revisar_fica_fora_de_itens_e_nao_vem_pre_marcado` |
| E-mail com `@` perdido ou partido | Entra em `itens` com `revisar: true` para conferência humana | `emails_reparados` / `_email_confirmada_presidio` | `TestEmailQuebrado.test_quebra_por_newline` |
| Sugestão da IA (`IA_CONTEXTO`) | `origem: "contexto"`, `revisar: true` e nunca pré-marcada | `_itens_contexto` na API | `TesteAnalise.test_sugestao_da_ia_nao_vem_marcada` |
| Rótulo de campo de formulário (`Bairro - Centro`, `Nome da Mãe: ...`) | O rótulo fica visível; só o valor recebe a tarja | `campos._prefixo_rotulado` e `_sem_rotulo` na sugestão da IA | `TesteCamposDeFormulario.test_bairro_com_hifen_nao_censura_rotulo` e `TesteRotuloDeSugestaoIa.test_nome_da_mae_fica_sem_rotulo` |
| NER local devolve rótulo, atravessa quebra de linha ou sigla de 2 letras (`Peso`, `Maria...\nCPF`, `PE`) | O trecho é cortado na primeira linha, perde o rótulo e é descartado se sobrar menos de 3 letras | `presidio_detector._limpar_entidade_local` | `TesteCampoDeRevisao.test_revisar_nao_devolve_rotulo_de_campo`, `test_revisar_nao_atravessa_quebra_de_linha` e `test_entidade_de_duas_letras_nao_vira_sugestao` |
| Valor curto como substring de palavra maior (`PE` em `peso`, `20` em `2024`) | A tarja só cai em borda de palavra; número aceita unidade colada (`20kg`) | `detection.ts` (`bordaDeValor`) | build/lint do front no gate |
| Item detectado sem caixa na página | Sinalizado como `revisar` no cliente, para conferência | `detection.ts` (`caixas.length === 0`) | — |
| Arquivo de texto enviado para censura | Recusa explícita (`415`) com mensagem clara; o original nunca volta como se fosse censurado | `censurar` na API (guarda de `EXTENSOES_TEXTO`) | `TesteCensura.test_censurar_texto_recusa_com_mensagem_clara` |
| Ocorrência no texto sem caixa correspondente | **Bloqueia a saída** (`422`) em vez de copiar com o dado intacto | `_exigir_ocorrencias_com_caixa` | `TesteVerificacaoDePaginaEscaneada` |
| Mais ocorrências do que caixas | Bloqueia nomeando a página culpada | `_exigir_ocorrencias_com_caixa` | `TesteOcorrenciasPorPagina.test_verificacao_e_por_pagina_e_nomeia_a_pagina` |
| Página escaneada sem nenhuma caixa (scan cego) | Bloqueia: não copia página sem prova de OCR | `_verificar_paginas_escaneadas` | `TesteVerificacaoDePaginaEscaneada.test_pagina_copiada_sem_palavras_do_ocr_falha_fechada` |
| Página sem alvo confirmado | Copiada sem redação — não há o que redigir e a seleção é do cliente | fluxo de censura por página | `TesteCensura.test_pdf_sem_achados_nao_retorna_original_como_censurado` |

---

## 7. Controle de alterações do planejamento

| Data | Versão | Mudança |
| --- | --- | --- |
| 2026-11-30 | 1.0 | Primeira entrega ao DPO: plano em fases A–E, escopo de PDF escaneado, isolamento e marcos de aprovação. |
| 2026-11-30 | 1.1 | Consolidação da auditoria do Copilot: sanitização real e validação pós-redação como bloqueantes, hardening PDF/OCR, consentimento por documento, testes de segurança/fuzzing/performance, camadas e config fail-fast; correção de achados desatualizados. |
| 2026-11-30 | 1.2 | Premissa da IA futura licenciada: substituição do adaptador sem alterar contrato, mascaramento/timeout/`origem` preservados, licença/DPA como gate e checklist de prontidão de release sem mover `v1.0.0`. |
| 2026-11-30 | 1.3 | IA licenciada retirada do escopo técnico: escolha e contratação ficam com a DPO; o time mantém só o adaptador isolado, o padrão sem egress e o contrato estável. A1 marcado como concluído. |
| 2026-12-01 | 1.4 | Matriz de decisão de ambiguidade (seção 6) como evidência de C4: confirmação por duas camadas para item confirmado, revisão sempre desmarcada, IA nunca marcada e bloqueio `422` sem caixa confiável. |
| 2026-12-01 | 1.5 | Campos de formulário passam a censurar só o valor: extrator rotulado (`campos.py`) com validação por tipo e intervalo exato para a tarja, e corte de rótulo também nas sugestões de contexto. |
| 2026-12-01 | 1.6 | Regras de pós-processamento de OCR (seção 8) como evidência de C5: cada correção é limitada a um padrão conhecido, não completa dado ausente e está travada por teste de regressão. |
| 2026-12-01 | 1.7 | C8 fechado por recusa explícita: arquivos de texto recebem `415` com mensagem clara na censura, nunca o original “com aviso”; a análise de texto continua aceita. |
| 2026-12-02 | 1.8 | Separação genérica entre rótulo e valor: NER não devolve rótulo nem atravessa linha, siglas de 2 letras não viram sugestão e o cliente só tarja valor em borda de palavra (com unidade após número). |
| 2026-12-02 | 1.9 | Censura do front removida: `gerarPdfCensurado`, `gerarImagemCensurada`, `aplicarTarjas` e a dependência `pdf-lib` saíram; o navegador só renderiza a prévia e a redação continua exclusiva de `/api/censurar`. |

> Este documento é um **plano**, não um relatório de conformidade. A aprovação final depende de evidências das fases acima e da avaliação do DPO.

---

## 8. Regras de pós-processamento de OCR (evidência de C5)

As correções abaixo são as únicas que mudam o texto lido pelo OCR antes da detecção. Todas são limitadas a padrões conhecidos, estão versionadas no código e têm teste de regressão em `TestePosProcessamentoControlado` (nada é inferido: quando falta um pedaço do dado, a ocorrência não é completada).

| Regra | O que pode alterar | O que nunca faz | Onde | Teste |
| --- | --- | --- | --- | --- |
| Arroba perdida | Troca apenas o artefato de OCR (`(D`, `QD`, `©`, `®`…) por `@` | Não mexe nas letras do local/domínio e marca o item com `revisar: true` | `extrair_emails_reparados` | `test_reparo_de_arroba_troca_so_o_artefato` |
| Quebra física do e-mail | Reúne pedaços separados por `\n` ou `(cid:10)` | Não completa pedaço ausente; só aceita se o resultado for e-mail completo e não cola endereço já válido à linha seguinte | `extrair_emails_quebrados` | `test_quebra_fisica_apenas_reune_as_partes` |
| E-mail sem `@` legível | Não repara: entrega a pista bruta em `revisar` | Não insere `@` adivinhado nem completa local/domínio | `extrair_emails_provaveis` | `test_reparo_nao_completa_endereco_truncado` |
| Separadores de documento | `normalizar_digitos` remove tudo que não é dígito | Não troca dígitos nem completa o tamanho do documento | `normalizar_digitos` | `test_normalizacao_de_digitos_so_remove_separadores` |
| Ruído de CNPJ | Mapa fixo `O/Q/D→0`, `I/L→1`, `Z→2`, `A→4`, `S→5`, `G→6`, `B→8` | Só tenta após falha estrutural, exige dígitos verificadores válidos e não converte letra fora do mapa | `_MAPA_OCR_CNPJ` / `normalizar_cnpj` | `test_mapa_de_cnpj_e_limitado_ao_documentado` |
| CPF reprovado no dígito | Nada: o valor original vai para `revisar` | Não recalcula nem substitui dígito para "fazer fechar" | `extrair_cpfs_invalidos` | `test_cpf_invalido_nao_e_corrigido` |
| Múltiplas leituras do OCR (PSM) | Escolhe a leitura de maior confiança e acrescenta palavras de outra leitura só quando não se sobrepõem | Não inventa palavra que não existe em nenhuma leitura | `layout.mesclar_palavras` | `test_mesclagem_de_candidatos_nao_inventa_palavra` |
| Coluna ou tabela | Corta o valor no separador de coluna (2+ espaços, tab ou `\|`) | Não junta a coluna vizinha ao valor | `campos._limpar_valor` | `TesteCamposDeFormulario` |
