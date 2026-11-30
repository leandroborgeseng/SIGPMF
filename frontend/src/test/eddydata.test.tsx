import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { salvaSessao } from '../api'
import { AuthProvider } from '../auth'
import CargaEddydata from '../CargaEddydata'
import { PainelEddydata } from '../paineis/Eddydata'

function mock(f: (u: string) => [number, unknown]) {
  vi.stubGlobal('fetch', vi.fn(async (u: string) => {
    const [s, b] = f(String(u))
    return new Response(JSON.stringify(b), { status: s, headers: { 'Content-Type': 'application/json' } })
  }))
}

beforeEach(() => { sessionStorage.clear(); salvaSessao({ token: 't', perfil: 'admin', nome: 'T' }) })
afterEach(() => vi.unstubAllGlobals())

const PAINEL = {
  ano: 2026, periodo: 'jan–nov/2026', periodo_anterior: 'jan–nov/2025', vazio: false,
  procedencia: { sistema: 'EDDYDATA', fonte_atualizado_em: '2026-11-30T08:00:00Z' },
  por_secretaria: [{
    secretaria: 'Saúde', orcado: '100.00', empenhado: '80.00', liquidado: '70.00', pago: '60.00',
    anterior: { orcado: '90.00', empenhado: '50.00', liquidado: '40.00', pago: '30.00' },
  }],
  contratos: [{ numero: '12/2026', objeto: 'Merenda', vigencia_fim: '2026-12-20', dias: 20, faixa: '30', valor: '10.00', favorecido: 'pessoa física' }],
  emendas: [{ numero: '7', autor: 'Bancada', valor: '5.00', ano: 2026 }],
  convenios: [{ numero: '3', objeto: 'Creche', valor: '8.00', vigencia_fim: '2027-01-01', favorecido: 'Instituto' }],
}

describe('Eddydata', () => {
  it('painel compara o período e marca o prazo do contrato', async () => {
    mock(() => [200, PAINEL])
    render(<MemoryRouter><AuthProvider><PainelEddydata /></AuthProvider></MemoryRouter>)
    expect(await screen.findByRole('columnheader', { name: 'Empenhado' })).toBeInTheDocument()
    expect(screen.getByText('▲ 60,0% sobre jan–nov/2025')).toBeInTheDocument()
    const prazo = screen.getByText('até 30 dias')
    expect(prazo.closest('.selo')).toHaveClass('prazo-danger')
    expect(screen.getByText(/pessoa física/)).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Execução Eddydata' })).toBeInTheDocument()
    expect(screen.getByText(/atualizado em 30\/11\/2026/)).toBeInTheDocument()
  })

  it('painel vazio aponta para Conectores', async () => {
    mock(() => [200, { ...PAINEL, vazio: true, por_secretaria: [], contratos: [], emendas: [], convenios: [] }])
    render(<MemoryRouter><AuthProvider><PainelEddydata /></AuthProvider></MemoryRouter>)
    expect(await screen.findByRole('link', { name: 'Conectores → Eddydata' })).toHaveAttribute('href', '/conectores#fonte-eddydata')
  })

  it('card desligado não quebra com resposta fora do formato', async () => {
    mock((u) => u.includes('/conectores/eddydata/status')
      ? [200, { habilitado: false, assinatura: 'auto', almox_na_carga: false, recursos: ['unidades'], agenda: { horario: '06:10', ativo: false, observacao: 'fora da janela' }, unidades: [], colunas_esperadas: {} }]
      : [200, { qualquer: true }])
    render(<MemoryRouter><CargaEddydata ehAdmin={false} /></MemoryRouter>)
    expect(await screen.findByText('desligada')).toBeInTheDocument()
    expect(screen.getByText(/06:10/)).toBeInTheDocument()
    expect(screen.queryByText(/https?:/)).toBeNull()
  })

  it('resposta inesperada vira erro do card, sem derrubar a seção', async () => {
    mock(() => [200, { conectores: [] }])
    render(<MemoryRouter><CargaEddydata ehAdmin /></MemoryRouter>)
    expect(await screen.findByRole('button', { name: 'Tentar de novo' })).toBeInTheDocument()
  })
})
