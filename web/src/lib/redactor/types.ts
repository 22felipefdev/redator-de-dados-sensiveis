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
    // A IA só sugere: o cliente escolhe o que será censurado.
    selecionarPorPadrao: boolean;
    confianca?: number;
    referenciasLgpd: ReferenciaLgpd[];
}

export interface ItemApi {
    dado: string;
    tipo: string;
    risco: string;
    // Rótulo do campo (ex.: "Peso"), separado do valor que será censurado.
    rotulo?: string | null;
    dominio?: Dominio;
    revisar: boolean;
    original: string | null;
    origem?: string;
    selecionar_por_padrao?: boolean;
    // Coordenadas relativas às dimensões da página, calculadas pelo servidor.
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
    // NER local e CPF inválido: sugestões fora de `itens`, nunca pré-marcadas.
    revisar?: ItemApi[];
    perfis?: PerfilApi[];
    // Booleano apenas: provedor, modelo e chave nunca saem da API.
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
