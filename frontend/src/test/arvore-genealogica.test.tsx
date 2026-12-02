import { cleanup, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { salvaSessao } from '../api'
import { AuthProvider } from '../auth'
import Simulador from '../pages/Simulador'

const ficha = {
  cidadao_id: 'ego', nome: 'Ego Caio Ficticio', cpf: '***.000.002-**', cns: null, ve_cadastro: true,
  sistemas: ['SENIOR'], enderecos: [],
  dados: [
    { dominio: 'rh', campo: 'folha_nominal', valor: 'Servidor', fonte: 'SENIOR', atualizado_em: '2026-11-01T15:00:00Z' },
    { dominio: 'identificacao', campo: 'nome', valor: 'Ego Caio Ficticio', fonte: 'SENIOR', atualizado_em: '2026-11-01T15:00:00Z' },
  ],
}
const pessoa = (nome: string, id: string, extra: Record<string, unknown> = {}) => ({
  nome, cpf: '***.000.001-**', cidadao_id: id, nascimento: '1975-04-02',
  indicadores: {
    imovel: { tem: false, fontes: [], ficha: null },
    tumulo: { tem: false, fontes: [], ficha: null },
    empresa: { tem: false, fontes: [], ficha: null },
    ...extra,
  },
})
const arvore = {
  foco: pessoa('Ego Caio Ficticio', 'ego'),
  ascendentes: [
    { nivel: 1, via: null, relacao: 'mãe', pessoa: pessoa('Mae Rosa Ficticia', 'mae', { empresa: { tem: true, fontes: ['ISS'], ficha: '/simulador?cid=mae#area-empresas' } }),
      arestas: [{ base: 'SENIOR', forca: 'forte', parentesco: 'mãe', confianca: 1, criterio: 'r036dep', fonte_atualizado_em: '2026-11-01T15:00:00Z', provavel: false },
        { base: 'EDUCACAO', forca: 'forte', parentesco: 'mãe', confianca: 1, criterio: 'pes_idFiliacaoMae', fonte_atualizado_em: '2026-11-01T15:00:00Z', provavel: false }] },
    { nivel: 2, via: 'Mae Rosa Ficticia', relacao: 'avó materna', pessoa: pessoa('Avo Lina Ficticia', 'avo'),
      arestas: [{ base: 'SAUDE', forca: 'fraco', parentesco: 'mãe', confianca: 0.85, criterio: 'nome normalizado idêntico + diferença de idade compatível', fonte_atualizado_em: '2026-11-01T00:00:00Z', provavel: true }] },
  ],
  descendentes: [
    { nivel: 1, via: null, relacao: 'filho', pessoa: pessoa('Filho Davi Ficticio', 'filho', { imovel: { tem: true, fontes: ['IPTU'], ficha: '/simulador?cid=filho#area-imoveis' }, tumulo: { tem: true, fontes: ['CEMITERIO'], ficha: '/simulador?cid=filho#area-tumulos' } }),
      arestas: [{ base: 'SENIOR', forca: 'forte', parentesco: 'filho(a)', confianca: 1, criterio: 'r036dep', fonte_atualizado_em: '2026-11-01T15:00:00Z', provavel: false }] },
    { nivel: 2, via: 'Filho Davi Ficticio', relacao: 'neto', pessoa: pessoa('Neto Enzo Ficticio', 'neto', { empresa: { tem: true, fontes: ['SIL'], ficha: '/simulador?cid=neto#area-empresas' } }),
      arestas: [{ base: 'EDUCACAO', forca: 'forte', parentesco: 'filho(a)', confianca: 1, criterio: 'pes_idFiliacaoMae', fonte_atualizado_em: null, provavel: false }] },
  ],
  laterais: [],
  provedores: [{ codigo: 'SENIOR', disponivel: true, motivo: null }, { codigo: 'CADUNICO', disponivel: false, motivo: 'sem acesso' }, { codigo: 'BU_EDUCACAO', disponivel: false, motivo: 'sem acesso' }],
  criterio_vinculo_fraco: 'Confiança 0,70 se o nome normalizado é idêntico.',
  isento_k_anonimato: true,
}
const vazio = { cidadao_id: 'ego', totais: { imoveis: 0, em_aberto: 0, parcelas_em_aberto: 0, vencido: 0, parcelas_vencidas: 0, divida_ativa: 0, inscricoes_divida: 0, protestada: false, lancamentos: 0 }, imoveis: [], lancamentos: [], dividas: [], empresas: [] }

beforeEach(() => { sessionStorage.clear(); salvaSessao({ token: 't', perfil: 'leitura', nome: 'T' }) })
afterEach(() => vi.unstubAllGlobals())

function responde(arvoreCorpo: unknown, statusGenealogia = 200) {
  vi.stubGlobal('fetch', vi.fn(async (u: string) => {
    const url = String(u)
    if (url.includes('/genealogia')) {
      return new Response(JSON.stringify(arvoreCorpo), { status: statusGenealogia, headers: { 'Content-Type': 'application/json' } })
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

const urls = () => vi.mocked(fetch).mock.calls.map((c) => String(c[0]))

describe('árvore na ficha', () => {
  it('só busca a árvore ao expandir e mostra dois níveis, vínculo forte e provável', async () => {
    responde(arvore)
    render(<MemoryRouter initialEntries={['/simulador?cid=ego']}><AuthProvider><Simulador /></AuthProvider></MemoryRouter>)
    const arv = await screen.findByTestId('arvore-genealogica')
    expect(within(arv).getByRole('button', { name: 'Mostrar árvore genealógica' })).toBeVisible()
    expect(within(arv).queryByRole('heading', { name: 'Ascendentes' })).toBeNull()
    expect(urls().some((u) => u.includes('/genealogia'))).toBe(false)
    await userEvent.click(within(arv).getByRole('button', { name: 'Mostrar árvore genealógica' }))
    expect(await within(arv).findByRole('heading', { name: 'Ascendentes' })).toBeVisible()
    expect(urls().some((u) => u.includes('/genealogia'))).toBe(true)
    expect(within(arv).getByRole('heading', { name: 'Descendentes' })).toBeVisible()
    expect(within(arv).getByText('Mae Rosa Ficticia')).toBeVisible()
    expect(within(arv).getByText('Avo Lina Ficticia')).toBeVisible()
    expect(within(arv).getByText('Nível 2 · via Mae Rosa Ficticia')).toBeVisible()
    expect(within(arv).getByText('avó materna')).toBeVisible()
    expect(within(arv).getByText('neto')).toBeVisible()
    expect(within(arv).getByText('Filho Davi Ficticio')).toBeVisible()
    expect(within(arv).getByText('Neto Enzo Ficticio')).toBeVisible()
    expect(within(arv).getByText('provável · 85%')).toBeVisible()
    expect(within(arv).getAllByText('forte').length).toBeGreaterThanOrEqual(2)
    expect(within(arv).getAllByText(/Senior · atualizado em/).length).toBeGreaterThan(0)
    expect(within(arv).getAllByText(/Educação · atualizado em/).length).toBeGreaterThan(0)
    expect(within(arv).getByText(/Saúde · atualizado em/)).toBeVisible()
    expect(within(arv).getByRole('link', { name: /Imóvel \(IPTU\)/ })).toHaveAttribute('href', '/simulador?cid=filho#area-imoveis')
    expect(within(arv).getByRole('link', { name: /Túmulo \(CEMITERIO\)/ })).toHaveAttribute('href', '/simulador?cid=filho#area-tumulos')
    expect(within(arv).getByRole('link', { name: /Empresa \(SIL\)/ })).toHaveAttribute('href', '/simulador?cid=neto#area-empresas')
    expect(within(arv).getByRole('link', { name: /Empresa \(ISS\)/ })).toHaveAttribute('href', '/simulador?cid=mae#area-empresas')
    expect(within(arv).getByText(/CadÚnico e BU educação/)).toBeVisible()
    expect(screen.getByText('Folha nominal')).toBeVisible()
    expect(screen.getAllByText(/Senior · atualizado em/).length).toBeGreaterThan(0)
  })

  it('mostra vazio, erro e indisponível sem buscar antes do clique', async () => {
    const vazioArvore = { ...arvore, ascendentes: [], descendentes: [], laterais: [] }
    responde(vazioArvore)
    render(<MemoryRouter initialEntries={['/simulador?cid=ego']}><AuthProvider><Simulador /></AuthProvider></MemoryRouter>)
    const arv = await screen.findByTestId('arvore-genealogica')
    expect(urls().some((u) => u.includes('/genealogia'))).toBe(false)
    await userEvent.click(within(arv).getByRole('button', { name: 'Mostrar árvore genealógica' }))
    expect(await within(arv).findByText('Nenhum parente encontrado nas bases carregadas.')).toBeVisible()

    cleanup()
    responde({ mensagem: 'A consulta da árvore genealógica passou do tempo limite e foi interrompida.' }, 503)
    render(<MemoryRouter initialEntries={['/simulador?cid=ego']}><AuthProvider><Simulador /></AuthProvider></MemoryRouter>)
    const bloco = await screen.findByTestId('arvore-genealogica')
    await userEvent.click(within(bloco).getByRole('button', { name: 'Mostrar árvore genealógica' }))
    expect(await within(bloco).findByText(/passou do tempo limite/)).toBeVisible()

    cleanup()
    responde({ detail: 'falha' }, 500)
    render(<MemoryRouter initialEntries={['/simulador?cid=ego']}><AuthProvider><Simulador /></AuthProvider></MemoryRouter>)
    const erro = await screen.findByTestId('arvore-genealogica')
    await userEvent.click(within(erro).getByRole('button', { name: 'Mostrar árvore genealógica' }))
    expect(await within(erro).findByRole('alert')).toHaveTextContent('Não foi possível carregar a árvore genealógica.')
  })

  it('mostra possível e suspeito de homônimo quando a árvore marca', async () => {
    const marcada = {
      ...arvore,
      suspeito_homonimo: true,
      filhos_ocultos: 5,
      foco: { ...arvore.foco, suspeito_homonimo: true, filhos_ocultos: 5 },
      ascendentes: [
        { ...arvore.ascendentes[1], relacao: 'possível mãe', possivel: true, fraca: true, marca: 'possivel' },
      ],
      descendentes: [
        { ...arvore.descendentes[0], suspeito_homonimo: true, filhos_ocultos: 7 },
      ],
    }
    responde(marcada)
    render(<MemoryRouter initialEntries={['/simulador?cid=ego']}><AuthProvider><Simulador /></AuthProvider></MemoryRouter>)
    const arv = await screen.findByTestId('arvore-genealogica')
    await userEvent.click(within(arv).getByRole('button', { name: 'Mostrar árvore genealógica' }))
    expect(await within(arv).findByText('possível mãe')).toBeVisible()
    expect(within(arv).getByText('possível')).toBeVisible()
    expect(within(arv).getByText(/suspeito de homônimo · 7 filhos fora da árvore/)).toBeVisible()
    expect(within(arv).getByRole('status')).toHaveTextContent(/muitos filhos/)
  })

  it('mostra carregando enquanto a árvore não volta', async () => {
    let soltar: (r: Response) => void = () => {}
    vi.stubGlobal('fetch', vi.fn((u: string) => {
      if (String(u).includes('/genealogia')) {
        return new Promise<Response>((resolve) => { soltar = resolve })
      }
      const corpo = String(u).includes('/tributario') ? vazio
        : String(u).includes('/saude') ? { cidadao_id: 'ego', totais: { atendimentos: 0, vacinas: 0 }, proximos: [], atendimentos: [], vacinas: [] }
        : String(u).includes('/educacao') ? { cidadao_id: 'ego', alunos: [] }
        : String(u).includes('/cemiterio') ? { cidadao_id: 'ego', titular: [], autorizado: [], leilao: [], sepultamento: [] }
        : String(u).includes('/linha-do-tempo') ? { eventos: [] }
        : String(u).includes('/fontes') ? { carregadas: {}, nao_integradas: [] }
        : String(u).includes('/acessos') ? { acessos: [] }
        : ficha
      return Promise.resolve(new Response(JSON.stringify(corpo), { status: 200, headers: { 'Content-Type': 'application/json' } }))
    }))
    render(<MemoryRouter initialEntries={['/simulador?cid=ego']}><AuthProvider><Simulador /></AuthProvider></MemoryRouter>)
    const arv = await screen.findByTestId('arvore-genealogica')
    await userEvent.click(within(arv).getByRole('button', { name: 'Mostrar árvore genealógica' }))
    expect(await within(arv).findByText('Carregando a árvore genealógica…')).toBeVisible()
    soltar(new Response(JSON.stringify(arvore), { status: 200, headers: { 'Content-Type': 'application/json' } }))
    expect(await within(arv).findByText('Mae Rosa Ficticia')).toBeVisible()
  })
})
