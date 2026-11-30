import { prazoBadge } from '../../design/Badge'

export type FiltroPrazo = 'atrasados' | 'vence7' | 'todos'
export type ItemPrazo = {
  id: string
  titulo: string
  unidade: string | null
  prazo: string | null
  concluido: boolean
  n: number | null
  suprimido: boolean
}
export type RespPrazos = {
  estado: 'ok' | 'sem_fonte' | 'vazio'
  k: number
  secretaria: string | null
  secretaria_nome: string | null
  nome_painel: string | null
  escopo_unico: boolean
  secretarias: { codigo: string; nome: string }[]
  itens: ItemPrazo[]
}

export function filtroDaUrl(v: string | null): FiltroPrazo {
  return v === 'atrasados' || v === 'vence7' ? v : 'todos'
}

export function dataPrazoBR(iso: string | null): string {
  if (!iso) return '—'
  const [a, m, d] = iso.slice(0, 10).split('-')
  return a && m && d ? `${d}/${m}/${a}` : iso
}

/** Atrasado, vence em até 7 dias, no prazo, concluído ou sem data. A data manda; a cor vem do badge. */
export function classePrazo(item: ItemPrazo, hoje: Date, limiar = 7): 'atrasado' | 'vence7' | 'noprazo' | 'concluido' | 'sem' {
  if (item.concluido) return 'concluido'
  const b = prazoBadge(item.prazo, hoje, false, limiar)
  if (b.tom === 'danger') return 'atrasado'
  if (b.tom === 'warn') return 'vence7'
  if (b.tom === 'ok') return 'noprazo'
  return 'sem'
}

/** Mais atrasado primeiro (data mais antiga), depois os que vencem já, depois o resto. */
export function ordenaPrazos(itens: ItemPrazo[]): ItemPrazo[] {
  const chave = (i: ItemPrazo) => i.prazo ?? '9999-99-99'
  return [...itens].sort((a, b) => chave(a).localeCompare(chave(b)) || a.titulo.localeCompare(b.titulo, 'pt-BR'))
}

export function filtraPrazos(itens: ItemPrazo[], filtro: FiltroPrazo, hoje: Date): ItemPrazo[] {
  const ord = ordenaPrazos(itens)
  if (filtro === 'atrasados') return ord.filter((i) => classePrazo(i, hoje) === 'atrasado')
  if (filtro === 'vence7') return ord.filter((i) => classePrazo(i, hoje) === 'vence7')
  return ord
}

export function ehRespPrazos(r: unknown): r is RespPrazos {
  if (!r || typeof r !== 'object') return false
  const o = r as RespPrazos
  return (o.estado === 'ok' || o.estado === 'sem_fonte' || o.estado === 'vazio') && Array.isArray(o.itens)
}

export const SEM_FONTE: RespPrazos = {
  estado: 'sem_fonte', k: 5, secretaria: null, secretaria_nome: null, nome_painel: null, escopo_unico: false, secretarias: [], itens: [],
}
