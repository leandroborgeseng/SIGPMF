import { describe, expect, it } from 'vitest'
import { prazoBadge } from '../design/Badge'
import { estadoServico, filtraCarta, type ServicoCarta } from '../design/carta'

const base = (x: Partial<ServicoCarta>): ServicoCarta => ({ id: 'x', nome: 'Serviço', secretaria: 'Saúde', categoria: 'Saúde', canal_possivel: 'online', liberado_online: false, fluxo: null,
  como_pedir_hoje: { local: null, documentos: null, prazo: null, canal: null }, ...x })

describe('Carta de Serviços (U-CAR)', () => {
  it('U-CAR-4: presencial nunca mostra Em breve nem Disponível, mesmo liberado por engano', () => {
    expect(estadoServico(base({ canal_possivel: 'presencial' }))).toBe('presencial')
    expect(estadoServico(base({ canal_possivel: 'presencial', liberado_online: true, fluxo: '/x' }))).toBe('presencial')
  })
  it('U-CAR-3: online só fica disponível com flag e fluxo', () => {
    expect(estadoServico(base({}))).toBe('em_breve')
    expect(estadoServico(base({ liberado_online: true }))).toBe('em_breve')
    expect(estadoServico(base({ liberado_online: true, fluxo: '/portal/iptu' }))).toBe('disponivel')
  })
  it('U-CAR-2: busca sem acento e filtro por estado', () => {
    const l = [base({ id: 'a', nome: 'Dispensação de Medicamentos', canal_possivel: 'presencial' }), base({ id: 'b', nome: 'Emissão do DAM do IPTU', secretaria: 'Finanças' })]
    expect(filtraCarta(l, { busca: 'dispensacao' }).map((s) => s.id)).toEqual(['a'])
    expect(filtraCarta(l, { estado: 'presencial' }).map((s) => s.id)).toEqual(['a'])
    expect(filtraCarta(l, { secretaria: 'Finanças' }).map((s) => s.id)).toEqual(['b'])
  })
})

describe('badge de prazo (§2.4.5)', () => {
  const hoje = new Date(2026, 10, 30)
  it('atrasado, vence, no prazo, concluído, sem prazo', () => {
    expect(prazoBadge('2026-11-18', hoje)).toEqual({ tom: 'danger', texto: 'Atrasado 12 dias' })
    expect(prazoBadge('2026-11-30', hoje)).toEqual({ tom: 'warn', texto: 'Vence hoje' })
    expect(prazoBadge('2026-12-01', hoje)).toEqual({ tom: 'warn', texto: 'Vence em 1 dia' })
    expect(prazoBadge('2026-12-20', hoje)).toEqual({ tom: 'ok', texto: 'No prazo' })
    expect(prazoBadge('2026-12-01', hoje, true).texto).toBe('Concluído')
    expect(prazoBadge(null, hoje).texto).toBe('Sem prazo definido')
  })
})
