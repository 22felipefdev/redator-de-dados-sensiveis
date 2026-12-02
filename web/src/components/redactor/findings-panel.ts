import { createElement as h } from 'react';
import { Crosshair, Loader2, SquareDashedMousePointer, X } from 'lucide-react';
import { Botao } from './button';
import type { Dado, Dominio, ModoDeteccao, Nivel, PerfilApi, TipoArquivo } from '../../lib/redactor/types';
import { cn } from '../../lib/utils';

const DOMINIOS: { id: Dominio; titulo: string }[] = [
    { id: 'pessoal', titulo: 'Pessoais comuns' },
    { id: 'sensivel', titulo: 'Sensíveis' },
    { id: 'financeiro', titulo: 'Financeiros' },
    { id: 'comportamental', titulo: 'Comportamentais' },
];

const ROTULOS_NIVEL: Record<Nivel, string> = {
    manter: 'visível',
    mascarar: 'mascarado',
    remover: 'removido',
};

function paginasDe(dado: Dado) {
    const paginas = [...new Set(dado.caixas.map((caixa) => caixa.pagina + 1))];
    return paginas.length ? `p. ${paginas.join(', ')}` : null;
}

interface FindingsPanelProps {
    nomeArquivo: string;
    tipo: TipoArquivo;
    modo: ModoDeteccao;
    iaContextoDisponivel: boolean;
    perfis: PerfilApi[];
    perfil: string;
    niveis: Record<Dominio, Nivel>;
    dados: Dado[];
    selecionados: Set<string>;
    modoDesenho: boolean;
    gerando: boolean;
    erro: string | null;
    onAlternar: (id: string) => void;
    onPerfil: (id: string) => void;
    onNiveis: (dominio: Dominio, nivel: Nivel) => void;
    onTodos: (marcar: boolean) => void;
    onLocalizar: (id: string) => void;
    onRemover: (id: string) => void;
    onModoDesenho: (ativo: boolean) => void;
    onGerar: () => void;
    onCancelar: () => void;
}

export function FindingsPanel({
    nomeArquivo,
    tipo,
    modo,
    iaContextoDisponivel,
    perfis,
    perfil,
    niveis,
    dados,
    selecionados,
    modoDesenho,
    gerando,
    erro,
    onAlternar,
    onPerfil,
    onNiveis,
    onTodos,
    onLocalizar,
    onRemover,
    onModoDesenho,
    onGerar,
    onCancelar,
}: FindingsPanelProps) {
    const grupos = new Map<Dominio, Dado[]>();
    for (const dado of dados) {
        grupos.set(dado.dominio, [...(grupos.get(dado.dominio) ?? []), dado]);
    }

    // Com censura no servidor, cada item marcado é um dado a reconfirmar lá —
    // não uma área de tarja desenhada no navegador.
    const areas = dados.filter((dado) => selecionados.has(dado.id)).length;
    const todosMarcados = dados.length > 0 && dados.every((dado) => selecionados.has(dado.id));
    const sugestoesIa = dados.filter((dado) => dado.origem === 'contexto').length;

    const aviso =
        tipo === 'texto'
            ? 'Arquivo de texto: o original volta sem alterações. As referências LGPD ajudam na revisão manual.'
            : modo !== 'api'
              ? 'API indisponível: a censura no servidor não pode ser executada. Nenhum arquivo alterado será gerado.'
              : !iaContextoDisponivel
                ? 'API: regex/Presidio decidem e censuram no servidor. Sugestões contextuais indisponíveis nesta instalação.'
                : 'API: regex/Presidio decidem e censuram no servidor; a IA só sugere trechos desmarcados.';

    const rotuloGerar =
        tipo === 'texto'
            ? 'Baixar arquivo original'
            : `Censurar ${tipo === 'pdf' ? 'PDF' : 'imagem'} no servidor${areas ? ` · ${areas} ${areas === 1 ? 'item' : 'itens'}` : ''}`;

    return h(
        'aside',
        { className: 'flex flex-col border-t border-border bg-card lg:min-h-0 lg:border-t-0 lg:border-l' },
        h(
            'div',
            { className: 'flex flex-col gap-3 border-b border-border px-5 py-4' },
            h(
                'div',
                { className: 'flex items-start justify-between gap-3' },
                h(
                    'div',
                    { className: 'flex min-w-0 flex-col gap-0.5' },
                    h('h2', { className: 'text-lg font-semibold tracking-tight' }, 'Dados encontrados'),
                    h(
                        'p',
                        { className: 'truncate font-mono text-xs text-muted-foreground', title: nomeArquivo },
                        nomeArquivo,
                    ),
                ),
                h(
                    Botao,
                    {
                        variant: 'ghost',
                        size: 'icon-sm',
                        onClick: onCancelar,
                        ariaLabel: 'Descartar e enviar outro arquivo',
                    },
                    h(X, { 'aria-hidden': 'true' }),
                ),
            ),
            h(
                'p',
                {
                    className: cn(
                        'rounded px-2.5 py-1.5 text-xs leading-relaxed',
                        modo === 'api'
                            ? 'bg-muted text-muted-foreground'
                            : 'bg-accent/10 text-foreground ring-1 ring-accent/40',
                    ),
                },
                aviso,
            ),
            tipo !== 'texto'
                ? h(
                      'div',
                      { className: 'flex flex-col gap-2' },
                      h(
                          'label',
                          {
                              className:
                                  'font-mono text-[11px] uppercase tracking-wider text-muted-foreground',
                          },
                          'Destinatário',
                      ),
                      h(
                          'select',
                          {
                              value: perfil,
                              onChange: (evento) =>
                                  onPerfil((evento.target as HTMLSelectElement).value),
                              className:
                                  'h-9 w-full rounded-md border border-input bg-background px-2 text-sm',
                              'aria-label': 'Perfil do destinatário',
                          },
                          perfis.length
                              ? perfis.map((item) =>
                                    h('option', { key: item.id, value: item.id }, item.nome),
                                )
                              : h('option', { value: 'externo' }, 'Público externo'),
                      ),
                      h(
                          'div',
                          { className: 'grid grid-cols-2 gap-2' },
                          DOMINIOS.map(({ id, titulo }) =>
                              h(
                                  'label',
                                  { key: id, className: 'flex flex-col gap-1' },
                                  h(
                                      'span',
                                      { className: 'text-xs text-muted-foreground' },
                                      titulo,
                                  ),
                                  h(
                                      'select',
                                      {
                                          value: niveis[id] ?? 'remover',
                                          onChange: (evento) =>
                                              onNiveis(
                                                  id,
                                                  (evento.target as HTMLSelectElement).value as Nivel,
                                              ),
                                          className:
                                              'h-8 w-full rounded-md border border-input bg-background px-2 text-xs',
                                          'aria-label': `Nível de ${titulo}`,
                                      },
                                      h('option', { value: 'manter' }, 'Manter visível'),
                                      h('option', { value: 'mascarar' }, 'Mascarar'),
                                      h('option', { value: 'remover' }, 'Remover'),
                                  ),
                              ),
                          ),
                      ),
                      h(
                          'p',
                          {
                              className:
                                  'text-[11px] leading-relaxed text-muted-foreground',
                          },
                          'Manter deixa o dado visível; mascarar deixa só o fim do valor; remover cobre tudo.',
                      ),
                  )
                : null,
        ),
        h(
            'div',
            { className: 'flex items-center justify-between gap-2 px-5 py-3 text-sm' },
            h(
                'span',
                { className: 'text-muted-foreground' },
                h('span', { className: 'font-medium text-foreground' }, String(selecionados.size)),
                ' de ',
                dados.length,
                ' marcados',
            ),
            dados.length > 0
                ? h(
                      Botao,
                      { variant: 'link', size: 'sm', className: 'px-0', onClick: () => onTodos(!todosMarcados) },
                      todosMarcados ? 'Desmarcar todos' : 'Marcar todos',
                  )
                : null,
        ),
        h(
            'div',
            { className: 'flex flex-col gap-5 px-5 pb-5 lg:min-h-0 lg:flex-1 lg:overflow-y-auto' },
            sugestoesIa > 0
                ? h(
                      'p',
                      { className: 'rounded-md bg-accent/10 px-3 py-2 text-xs leading-relaxed text-foreground' },
                      `${sugestoesIa} sugestão(ões) da IA aguardando sua revisão. Elas entram desmarcadas: marque só o que deve ser censurado.`,
                  )
                : null,
            dados.length === 0
                ? h(
                      'p',
                      {
                          className:
                              'rounded-md border border-dashed border-border px-4 py-6 text-center text-sm leading-relaxed text-muted-foreground',
                      },
                      'Nenhum dado sensível foi encontrado automaticamente. Use ',
                      h('span', { className: 'font-medium text-foreground' }, 'Desenhar área'),
                      ' para cobrir trechos manualmente.',
                  )
                : null,
            DOMINIOS.map(({ id: dominio, titulo }) => {
                const itens = grupos.get(dominio) ?? [];
                return h(
                    'section',
                    {
                        key: dominio,
                        className: 'flex flex-col gap-1.5',
                        'aria-labelledby': `grupo-${dominio}`,
                    },
                    h(
                        'h3',
                        {
                            id: `grupo-${dominio}`,
                            className:
                                'flex items-center justify-between font-mono text-[11px] font-medium uppercase tracking-wider text-muted-foreground',
                        },
                        titulo,
                        h('span', null, String(itens.length)),
                    ),
                    itens.length === 0
                        ? h(
                              'p',
                              {
                                  className:
                                      'px-2 py-1 text-xs text-muted-foreground',
                              },
                              'Nenhum dado detectado neste domínio.',
                          )
                        : h(
                              'ul',
                              { className: 'flex flex-col' },
                              itens.map((dado) => {
                            const marcado = selecionados.has(dado.id);
                            const paginas = paginasDe(dado);
                            return h(
                                'li',
                                {
                                    key: dado.id,
                                    className:
                                        'group flex items-center gap-1 rounded-md border-b border-border/60 last:border-b-0 hover:bg-muted/60',
                                },
                                h(
                                    'label',
                                    { className: 'flex min-w-0 flex-1 cursor-pointer items-start gap-3 px-2 py-2.5' },
                                    h('input', {
                                        type: 'checkbox',
                                        checked: marcado,
                                        onChange: () => onAlternar(dado.id),
                                        className: 'mt-0.5 size-4 shrink-0 cursor-pointer accent-[var(--primary)]',
                                    }),
                                    h(
                                        'span',
                                        { className: 'flex min-w-0 flex-col gap-1' },
                                        h(
                                            'span',
                                            {
                                                className: cn(
                                                    'break-all font-mono text-sm leading-snug',
                                                    marcado &&
                                                        'bg-redaction text-foreground [box-decoration-break:clone] px-1 -mx-1',
                                                ),
                                            },
                                            dado.valor,
                                        ),
                                        h(
                                            'span',
                                            { className: 'flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground' },
                                            paginas ??
                                            (tipo === 'texto'
                                                ? h('span', null, 'sinalizado (sem tarja em texto)')
                                                : h(
                                                      'span',
                                                      { className: 'text-destructive' },
                                                      'sem posição no documento',
                                                  )),
                                            h(
                                                'span',
                                                {
                                                    className:
                                                        'rounded bg-muted px-1.5 py-px',
                                                },
                                                dado.categoria,
                                            ),
                                            h(
                                                'span',
                                                {
                                                    className:
                                                        'rounded border border-border px-1.5 py-px',
                                                },
                                                ROTULOS_NIVEL[niveis[dado.dominio] ?? 'remover'],
                                            ),
                                            dado.origem === 'contexto'
                                                ? h(
                                                      'span',
                                                      {
                                                          className:
                                                              'rounded bg-accent px-1.5 py-px font-medium text-accent-foreground',
                                                      },
                                                      'IA',
                                                  )
                                                : null,
                                            dado.referenciasLgpd.length > 0
                                                ? h(
                                                      'span',
                                                      { className: 'rounded bg-muted px-1.5 py-px' },
                                                      `${dado.referenciasLgpd.length} artigo(s) LGPD`,
                                                  )
                                                : null,
                                            dado.revisar && dado.caixas.length > 0
                                                ? h(
                                                      'span',
                                                      {
                                                          className:
                                                              'rounded bg-accent px-1.5 py-px font-medium text-accent-foreground',
                                                      },
                                                      'revisar',
                                                  )
                                                : null,
                                        ),
                                    ),
                                ),
                                dado.caixas.length > 0
                                    ? h(
                                          Botao,
                                          {
                                              variant: 'ghost',
                                              size: 'icon-sm',
                                              onClick: () => onLocalizar(dado.id),
                                              ariaLabel: `Localizar ${dado.valor} no documento`,
                                          },
                                          h(Crosshair, { 'aria-hidden': 'true' }),
                                      )
                                    : null,
                                dado.origem === 'manual'
                                    ? h(
                                          Botao,
                                          {
                                              variant: 'ghost',
                                              size: 'icon-sm',
                                              onClick: () => onRemover(dado.id),
                                              ariaLabel: `Remover ${dado.valor}`,
                                          },
                                          h(X, { 'aria-hidden': 'true' }),
                                      )
                                    : null,
                            );
                        })),
                );
            }),
        ),
        h(
            'div',
            { className: 'sticky bottom-0 flex flex-col gap-2 border-t border-border bg-card px-5 py-4 backdrop-blur-xl' },
            erro ? h('p', { role: 'alert', className: 'text-sm text-destructive' }, erro) : null,
            tipo === 'texto'
                ? null
                : h(
                      Botao,
                      {
                          variant: modoDesenho ? 'secondary' : 'outline',
                          size: 'lg',
                          className: cn('h-10 w-full', modoDesenho && 'ring-2 ring-accent'),
                          onClick: () => onModoDesenho(!modoDesenho),
                          ariaPressed: modoDesenho,
                      },
                      h(SquareDashedMousePointer, { 'aria-hidden': 'true' }),
                      modoDesenho ? 'Concluir desenho' : 'Desenhar área',
                  ),
            h(
                Botao,
                {
                    size: 'lg',
                    className: 'h-11 w-full text-base',
                    disabled: (tipo === 'texto' ? false : areas === 0 || modo !== 'api') || gerando,
                    onClick: onGerar,
                },
                gerando ? h(Loader2, { className: 'animate-spin', 'aria-hidden': 'true' }) : null,
                gerando ? 'Censurando no servidor…' : rotuloGerar,
            ),
        ),
    );
}
