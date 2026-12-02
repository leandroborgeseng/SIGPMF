/** Catálogo da Carta de Serviços no portal (U-CAR). O estado exibido é DERIVADO do catálogo, nunca escrito na tela. */
export type CanalPossivel = 'online' | 'presencial'
export type EstadoServico = 'disponivel' | 'em_breve' | 'presencial'
export type ServicoCarta = {
  id: string; nome: string; secretaria: string; categoria: string
  canal_possivel: CanalPossivel; liberado_online: boolean; fluxo: string | null
  como_pedir_hoje: { local: string | null; horario?: string | null; documentos: string | null; prazo: string | null; canal: string | null }
  a_confirmar?: boolean
}

/** U-CAR-3/U-CAR-4: presencial por natureza nunca vira "Em breve" nem "Disponível online". */
export function estadoServico(s: Pick<ServicoCarta, 'canal_possivel' | 'liberado_online' | 'fluxo'>): EstadoServico {
  if (s.canal_possivel === 'presencial') return 'presencial'
  return s.liberado_online && !!s.fluxo ? 'disponivel' : 'em_breve'
}

export const ROTULO_ESTADO: Record<EstadoServico, string> = { disponivel: 'Disponível online', em_breve: 'Em breve', presencial: 'Presencial' }

const semAcento = (t: string) => t.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase()

/** U-CAR-2: busca sem acento e sem caixa + filtros por secretaria, categoria e estado. */
export function filtraCarta(lista: ServicoCarta[], f: { busca?: string; secretaria?: string; categoria?: string; estado?: EstadoServico }) {
  const q = semAcento(f.busca?.trim() ?? '')
  return lista.filter((s) => (!q || semAcento(s.nome).includes(q))
    && (!f.secretaria || s.secretaria === f.secretaria)
    && (!f.categoria || s.categoria === f.categoria)
    && (!f.estado || estadoServico(s) === f.estado))
}
