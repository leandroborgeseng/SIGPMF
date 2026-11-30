import './tokens.css'

export type Tom = 'ok' | 'warn' | 'danger' | 'neutro' | 'info' | 'contorno'
const ICONE: Record<Tom, string> = { ok: '●', warn: '◐', danger: '▲', neutro: '✓', info: 'i', contorno: '○' }

/** Badge de status: cor + ícone + texto, nunca só cor (U-SDS-5). */
export function Badge({ tom, children }: { tom: Tom; children: string }) {
  return <span className="ds-badge" data-tom={tom}><span aria-hidden="true">{ICONE[tom]}</span>{children}</span>
}

/** Badge de prazo (§2.4.5): no prazo (> limiar), vence em breve (≤ limiar), atrasado, concluído, sem prazo. */
export function prazoBadge(prazo: string | null, hoje: Date, concluido = false, limiarDias = 7): { tom: Tom; texto: string } {
  if (concluido) return { tom: 'neutro', texto: 'Concluído' }
  if (!prazo) return { tom: 'contorno', texto: 'Sem prazo definido' }
  const dia = (d: Date) => Date.UTC(d.getFullYear(), d.getMonth(), d.getDate())
  const [a, m, d] = prazo.slice(0, 10).split('-').map(Number)
  const dias = Math.round((Date.UTC(a, m - 1, d) - dia(hoje)) / 86400000)
  const pl = (n: number) => (n === 1 ? 'dia' : 'dias')
  if (dias < 0) return { tom: 'danger', texto: `Atrasado ${-dias} ${pl(-dias)}` }
  if (dias === 0) return { tom: 'warn', texto: 'Vence hoje' }
  if (dias <= limiarDias) return { tom: 'warn', texto: `Vence em ${dias} ${pl(dias)}` }
  return { tom: 'ok', texto: 'No prazo' }
}
