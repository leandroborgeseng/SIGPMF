import { sessaoAtual } from './api'
import { MOTIVO_MIN } from './motivo'

export const HEADER_VIS = 'X-SIGPMF-Visualizar-Como'
export const CHAVE_VISUALIZAR = 'sigpmf_visualizar_como'
export const DICA_VIS = 'Indisponível na visualização do servidor'

export function textoFaixa(nome: string): string {
  return `Visualização do servidor: você está vendo o portal como ${nome}. Nenhuma ação é possível.`
}

export function cabecalhoVisualizacao(cid: string, motivo: string): Record<string, string> {
  const s = sessaoAtual()
  const h: Record<string, string> = {
    [HEADER_VIS]: cid,
    'X-SIGPMF-Motivo': encodeURIComponent(motivo),
  }
  if (s?.token) h.Authorization = `Bearer ${s.token}`
  return h
}

/** Caminho do portal público ou, com cidadão, o equivalente somente leitura. */
export function caminhoPortal(path: string, cid?: string): string {
  if (!cid) return path
  if (path.startsWith('/visualizar/')) return path
  const id = encodeURIComponent(cid)
  if (path === '/me') return `/visualizar/${id}`
  if (path.startsWith('/me/')) return `/visualizar/${id}/${path.slice(4)}`
  if (path === '/acordos') return `/visualizar/${id}/acordos`
  if (path === '/telas') return `/visualizar/${id}/telas`
  return path
}

export function gravarMotivoVisualizacao(cid: string, motivo: string) {
  sessionStorage.setItem(CHAVE_VISUALIZAR, JSON.stringify({ cid, motivo: motivo.trim() }))
}

export function lerMotivoVisualizacao(cid: string): string | null {
  try {
    const j = JSON.parse(sessionStorage.getItem(CHAVE_VISUALIZAR) || 'null') as { cid?: string; motivo?: string } | null
    if (!j || j.cid !== cid || typeof j.motivo !== 'string') return null
    const m = j.motivo.trim()
    return m.length >= MOTIVO_MIN ? m : null
  } catch {
    return null
  }
}

export function limparMotivoVisualizacao() {
  sessionStorage.removeItem(CHAVE_VISUALIZAR)
}

/** Fecha a aba aberta pela consulta ou volta à ficha. Não grava sessão de cidadão. */
export function encerrarVisualizacao(cid: string, navegar: (path: string) => void) {
  limparMotivoVisualizacao()
  const volta = `/simulador?cid=${encodeURIComponent(cid)}`
  if (window.opener && !window.opener.closed) {
    window.close()
    if (window.closed) return
  }
  navegar(volta)
}
