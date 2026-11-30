import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { salvaSessao, type Sessao } from '../api'
import { AuthProvider } from '../auth'
import Simulador from '../pages/Simulador'
import VisualizarComo from '../pages/VisualizarComo'
import { DICA_VIS, textoFaixa } from '../visualizarComo'

const ficha = {
  cidadao_id: 'zz-cid', nome: 'ZZTESTE MARIA', cpf: '***.982.247-**', cns: null, ve_cadastro: true, sistemas: ['ZZTESTE'], enderecos: [],
  dados: [{ dominio: 'identificacao', campo: 'data_nascimento', valor: '1985-05-12', fonte: 'ZZTESTE', atualizado_em: null }],
}
const tribVazio = { cidadao_id: 'zz-cid', totais: { imoveis: 0, em_aberto: 0, parcelas_em_aberto: 0, vencido: 0, parcelas_vencidas: 0, divida_ativa: 0, inscricoes_divida: 0, protestada: false, lancamentos: 0 }, imoveis: [], lancamentos: [], dividas: [], empresas: [] }
const fontes = { carregadas: { vacinas: true, consultas: true, agendamentos: true, imoveis: true, lancamentos: true, dividas: true, empresas: true, educacao: true, cemiterio: true }, nao_integradas: [] }

function mockFicha() {
  vi.stubGlobal('fetch', vi.fn(async (u: string) => {
    const mapa: Record<string, unknown> = {
      '/fontes': fontes, '/tributario': tribVazio, '/saude': { totais: { atendimentos: 0, vacinas: 0 }, proximos: [], atendimentos: [], vacinas: [] },
      '/educacao': { alunos: [] }, '/cemiterio': { titular: [], autorizado: [], leilao: [], sepultamento: [] },
      '/linha-do-tempo': { eventos: [] }, '/genealogia': { estado: 'vazio', pessoas: [] },
    }
    const k = Object.keys(mapa).find((x) => u.includes(x))
    return new Response(JSON.stringify(k ? mapa[k] : ficha), { status: 200, headers: { 'Content-Type': 'application/json' } })
  }))
}

function sessao(parcial: Partial<Sessao> & Pick<Sessao, 'perfil'>): Sessao {
  return { token: 'tok-servidor', nome: 'Servidor ZZTESTE', permissoes: [], ...parcial }
}

function abreSimulador() {
  return render(<MemoryRouter initialEntries={['/simulador?cid=zz-cid']}><AuthProvider><Simulador /></AuthProvider></MemoryRouter>)
}

beforeEach(() => { sessionStorage.clear(); vi.stubGlobal('scrollTo', vi.fn()); HTMLElement.prototype.scrollIntoView = vi.fn() })
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks() })

describe('botão Ver no portal do cidadão', () => {
  it('só aparece com a permissão portal.visualizar_como', async () => {
    mockFicha()
    salvaSessao(sessao({ perfil: 'admin' }))
    const sem = abreSimulador()
    expect(await screen.findByRole('button', { name: 'Voltar à busca' })).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Ver no portal do cidadão' })).not.toBeInTheDocument()
    sem.unmount()
    salvaSessao(sessao({ perfil: 'leitura' }))
    const leitura = abreSimulador()
    expect(await screen.findByRole('button', { name: 'Voltar à busca' })).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Ver no portal do cidadão' })).not.toBeInTheDocument()
    leitura.unmount()
    salvaSessao(sessao({ perfil: 'leitura', permissoes: ['portal.visualizar_como'] }))
    abreSimulador()
    expect(await screen.findByRole('button', { name: 'Ver no portal do cidadão' })).toBeVisible()
  })

  it('exige motivo e abre a visualização sem chamar o login do cidadão', async () => {
    mockFicha()
    const open = vi.spyOn(window, 'open').mockImplementation(() => null)
    salvaSessao(sessao({ perfil: 'admin', permissoes: ['portal.visualizar_como'] }))
    abreSimulador()
    await userEvent.click(await screen.findByRole('button', { name: 'Ver no portal do cidadão' }))
    const dialogo = await screen.findByRole('dialog', { name: 'Por que você vai ver o portal desta pessoa?' })
    expect(within(dialogo).getByRole('heading', { name: 'Por que você vai ver o portal desta pessoa?' })).toBeVisible()
    await userEvent.type(within(dialogo).getByLabelText(/Motivo/), 'curto')
    await userEvent.click(within(dialogo).getByRole('button', { name: 'Ver no portal' }))
    expect(within(dialogo).getByRole('alert')).toHaveTextContent('pelo menos 10 caracteres')
    expect(open).not.toHaveBeenCalled()
    await userEvent.clear(within(dialogo).getByLabelText(/Motivo/))
    await userEvent.type(within(dialogo).getByLabelText(/Motivo/), 'ZZTESTE atendimento no balcao')
    await userEvent.click(within(dialogo).getByRole('button', { name: 'Ver no portal' }))
    expect(open).toHaveBeenCalledWith('/cidadao/visualizar/zz-cid', '_blank')
    expect(JSON.parse(sessionStorage.getItem('sigpmf_visualizar_como') || '{}')).toMatchObject({ cid: 'zz-cid', motivo: 'ZZTESTE atendimento no balcao' })
    const urls = (fetch as ReturnType<typeof vi.fn>).mock.calls.map((c) => String(c[0]))
    expect(urls.some((u) => /identificar|confirmar|acesso-teste/.test(u))).toBe(false)
  })
})

const CONTA = {
  nome: 'ZZTESTE MARIA', cpf: '***.982.247-**', nascimento: '1985-05-12', atualizado_em: null, cadastro: [],
  imoveis: [{ id: 'zz-imovel', inscricao: 'ZZ-001', descricao: 'Imóvel ZZTESTE' }],
  lancamentos: [{ id: 'zz-1', tributo: 'IPTU', exercicio: 2026, parcela: 1, imovel: 'zz-imovel', vencimento: '2026-01-10', valor: 10, situacao: 'vencido' as const }],
  totais: { em_aberto: 10, vencido: 10 }, aviso_valores: 'ZZTESTE', csrf: '', expira_em: null, modo_visualizacao: true,
}

function Destino() {
  const loc = useLocation()
  return <p>Ficha {loc.pathname}{loc.search}</p>
}

describe('faixa e ações da visualização', () => {
  it('mostra a faixa, desabilita as ações e não emite cookie nem sessão do cidadão', async () => {
    const pedidos: { path: string; options?: RequestInit }[] = []
    vi.stubGlobal('fetch', vi.fn(async (path: string, options?: RequestInit) => {
      pedidos.push({ path, options })
      if (String(path).includes('/telas')) return new Response(JSON.stringify({ ok: true }), { status: 200, headers: { 'Content-Type': 'application/json' } })
      if (String(path).includes('/visualizar/') && options?.method === 'POST') {
        return new Response(JSON.stringify(CONTA), { status: 200, headers: { 'Content-Type': 'application/json' } })
      }
      return new Response(JSON.stringify({}), { status: 200, headers: { 'Content-Type': 'application/json' } })
    }))
    sessionStorage.setItem('sigpmf_visualizar_como', JSON.stringify({ cid: 'zz-cid', motivo: 'ZZTESTE atendimento no balcao' }))
    salvaSessao(sessao({ perfil: 'admin', permissoes: ['portal.visualizar_como'] }))
    render(<MemoryRouter initialEntries={['/cidadao/visualizar/zz-cid']}><AuthProvider><Routes>
      <Route path="/cidadao/visualizar/:cid" element={<VisualizarComo />} />
      <Route path="/simulador" element={<Destino />} />
    </Routes></AuthProvider></MemoryRouter>)
    const faixa = textoFaixa('ZZTESTE MARIA')
    const aviso = await screen.findByText(faixa)
    expect(aviso).toBeVisible()
    expect(aviso).toHaveAttribute('role', 'status')
    expect(screen.queryByRole('button', { name: 'Fechar' })).not.toBeInTheDocument()
    for (const nome of ['Consultar guia atualizada', 'Sair com segurança', 'Pedir serviço', 'Atualizar cadastro', 'Abrir fluxo SEI']) {
      const botao = screen.getByRole('button', { name: nome })
      expect(botao).toBeDisabled()
      expect(botao).toHaveAttribute('title', DICA_VIS)
    }
    await userEvent.click(screen.getByRole('button', { name: 'Consultar guia atualizada' }))
    await userEvent.click(screen.getByRole('button', { name: 'IPTU e parcelas' }))
    expect(screen.getByText(faixa)).toBeVisible()
    await waitFor(() => expect(pedidos.some((p) => String(p.options?.body || '').includes('"tela":"tributos"'))).toBe(true))
    expect(pedidos.every((p) => p.options?.credentials === 'omit')).toBe(true)
    expect(pedidos.every((p) => JSON.stringify(p.options?.headers || {}).includes('Bearer tok-servidor'))).toBe(true)
    expect(pedidos.every((p) => JSON.stringify(p.options?.headers || {}).includes('zz-cid'))).toBe(true)
    expect(pedidos.some((p) => /identificar|confirmar|acesso-teste|\/guias/.test(p.path))).toBe(false)
    expect(document.cookie).not.toContain('franca_cidadao')
    await userEvent.click(screen.getByRole('button', { name: 'Encerrar visualização' }))
    expect(await screen.findByText('Ficha /simulador?cid=zz-cid')).toBeVisible()
  })

  it('sem a permissão não chama o portal', async () => {
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)
    salvaSessao(sessao({ perfil: 'leitura' }))
    render(<MemoryRouter initialEntries={['/cidadao/visualizar/zz-cid']}><AuthProvider><VisualizarComo /></AuthProvider></MemoryRouter>)
    expect(await screen.findByRole('alert')).toHaveTextContent('não tem permissão')
    expect(fetchMock).not.toHaveBeenCalled()
  })
})
