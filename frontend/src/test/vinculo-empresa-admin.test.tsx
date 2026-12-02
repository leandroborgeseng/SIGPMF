import { cleanup, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { salvaSessao } from '../api'
import { AuthProvider } from '../auth'
import Simulador from '../pages/Simulador'

const ficha = {
  cidadao_id: 'ego', nome: 'Ego ZZTESTE', cpf: '***.000.002-**', cns: null, ve_cadastro: true,
  sistemas: [], enderecos: [], dados: [],
}
const vazio = { cidadao_id: 'ego', totais: { imoveis: 0, em_aberto: 0, parcelas_em_aberto: 0, vencido: 0, parcelas_vencidas: 0, divida_ativa: 0, inscricoes_divida: 0, protestada: false, lancamentos: 0 }, imoveis: [], lancamentos: [], dividas: [], empresas: [] }

function stub() {
  vi.stubGlobal('fetch', vi.fn(async (u: string) => {
    const url = String(u)
    if (url.includes('/empresa')) {
      return new Response(JSON.stringify({ cidadao_id: 'ego', ativo: true, documento: '**.***.***/****-**' }),
        { status: 200, headers: { 'Content-Type': 'application/json' } })
    }
    const corpo = url.includes('/tributario') ? vazio
      : url.includes('/saude') ? { cidadao_id: 'ego', totais: { atendimentos: 0, vacinas: 0 }, proximos: [], atendimentos: [], vacinas: [] }
      : url.includes('/educacao') ? { cidadao_id: 'ego', alunos: [] }
      : url.includes('/cemiterio') ? { cidadao_id: 'ego', titular: [], autorizado: [], leilao: [], sepultamento: [] }
      : url.includes('/linha-do-tempo') ? { eventos: [] }
      : url.includes('/fontes') ? { carregadas: {}, nao_integradas: [] }
      : url.includes('/acessos') ? { acessos: [] }
      : ficha
    return new Response(JSON.stringify(corpo), { status: 200, headers: { 'Content-Type': 'application/json' } })
  }))
}

afterEach(() => { cleanup(); vi.unstubAllGlobals(); sessionStorage.clear() })

describe('vínculo empresa na ficha', () => {
  it('só o admin vê confirmar e desfazer', async () => {
    stub()
    salvaSessao({ token: 't', perfil: 'leitura', nome: 'T' })
    render(<MemoryRouter initialEntries={['/simulador?cid=ego']}><AuthProvider><Simulador /></AuthProvider></MemoryRouter>)
    expect(await screen.findByRole('heading', { name: 'Ego ZZTESTE' })).toBeVisible()
    expect(screen.queryByTestId('vinculo-empresa-admin')).toBeNull()

    cleanup()
    salvaSessao({ token: 't', perfil: 'admin', nome: 'Admin ZZTESTE' })
    render(<MemoryRouter initialEntries={['/simulador?cid=ego']}><AuthProvider><Simulador /></AuthProvider></MemoryRouter>)
    const bloco = await screen.findByTestId('vinculo-empresa-admin')
    expect(within(bloco).getByRole('button', { name: 'Confirmar' })).toBeVisible()
    expect(within(bloco).getByRole('button', { name: 'Desfazer' })).toBeVisible()

    await userEvent.type(within(bloco).getByLabelText('CNPJ'), '99000000000100')
    await userEvent.type(within(bloco).getByLabelText('Motivo'), 'ZZTESTE motivo da ligacao')
    await userEvent.click(within(bloco).getByRole('button', { name: 'Confirmar' }))
    expect(await within(bloco).findByText('Vínculo confirmado.')).toBeVisible()
    const post = vi.mocked(fetch).mock.calls.map((c) => [String(c[0]), c[1]] as const).filter(([url]) => url.includes('/empresa'))
    expect(post.some(([url, op]) => url.endsWith('/gold/cidadaos/ego/empresa') && op?.method === 'POST' && String(op.body).includes('99000000000100'))).toBe(true)

    await userEvent.click(within(bloco).getByRole('button', { name: 'Desfazer' }))
    expect(await within(bloco).findByText('Vínculo desfeito.')).toBeVisible()
    const del = vi.mocked(fetch).mock.calls.map((c) => c[1]).filter((op) => op?.method === 'DELETE')
    expect(del.length).toBe(1)
  })
})