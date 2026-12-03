export type TipoArquivo = 'pdf' | 'imagem' | 'texto';
export type ModoDeteccao = 'api' | 'local';
type OrigemDado = 'api' | 'contexto' | 'local' | 'manual';
export type Dominio = 'pessoal' | 'sensivel' | 'financeiro' | 'comportamental';
export type Nivel = 'manter' | 'mascarar' | 'remover';

export interface Caixa {
    pagina: number;
    x: number;
    y: number;
    largura: number;
    altura: number;
}

export interface Trecho {
    texto: string;
    x: number;
    y: number;
    largura: number;
    altura: number;
}

export interface Pagina {
    canvas: HTMLCanvasElement;
    url: string;
    largura: number;
    altura: number;
    escala: number;
}

export interface PaginaVisivel {
    url: string;
    largura: number;
    altura: number;
}

interface ReferenciaLgpd {
    id: string;
    titulo: string;
    texto: string;
    tipo: string;
    url: string;
}

export interface Dado {
    id: string;
    categoria: string;
    dominio: Dominio;
    valor: string;
    caixas: Caixa[];
    pagina: number;
    revisar: boolean;
    origem: OrigemDado;
    selecionarPorPadrao: boolean;
    confianca?: number;
    referenciasLgpd: ReferenciaLgpd[];
}

export interface ItemApi {
    dado: string;
    tipo: string;
    risco: string;
    rotulo?: string | null;
    dominio?: Dominio;
    revisar: boolean;
    original: string | null;
    origem?: string;
    selecionar_por_padrao?: boolean;
    caixas?: Caixa[] | null;
    confianca?: number | null;
    referencias_lgpd?: ReferenciaLgpd[];
}

interface Posicoes {
    largura: number;
    altura: number;
    palavras: Trecho[];
}

export interface PerfilApi {
    id: string;
    nome: string;
    niveis: Record<Dominio, Nivel>;
}

export interface RespostaApi {
    arquivo: string;
    posicoes: Posicoes | null;
    itens: ItemApi[];
    revisar?: ItemApi[];
    perfis?: PerfilApi[];
    ia_contexto_disponivel?: boolean;
}

export interface Resultado {
    url: string;
    nome: string;
    tamanho: number;
    quantidadeDados: number;
    paginas: PaginaVisivel[];
    referencias: string[];
    texto: boolean;
}
