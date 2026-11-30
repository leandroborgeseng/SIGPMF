import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { salvaSessao } from '../api'
import { AuthProvider } from '../auth'
import { PainelFinancas } from '../paineis/Financas'
import { BarrasH, ColunasMes } from '../paineis/graficos'
import { PainelFazenda, PainelSaude } from '../paineis/Paineis'
import { PainelRh } from '../paineis/Rh'
import PainelFolhaModelo from '../paineis/shell/FolhaModelo'
import { BlocoPrazos } from '../paineis/shell/Prazos'
import { useFiltrosPainel } from '../paineis/shell/filtros'
import { filtroDaUrl, type RespPrazos } from '../paineis/shell/prazos'
import type { RespPainel } from '../paineis/shell/tipos'

const HOJE = new Date(2026, 10, 30)
const src = (p: string) => readFileSync(join(process.cwd(), 'src', p), 'utf8')
const TEXTO = src('paineis/Paineis.tsx')
const FINANCAS = src('paineis/Financas.tsx')
const RH = src('paineis/Rh.tsx')
const GRAFICOS = src('paineis/graficos.tsx')
const CSS = src('paineis/shell/shell.css')

function entre(src: string, ini: string, fim: string) {
  const i = src.indexOf(ini)
  const j = src.indexOf(fim, i + ini.length)
  return src.slice(i, j)
}
const antigo = (src: string) => /<Kpi[\s/>]/.test(src)

const SERIES = {
  kpi: [{ periodo: '', dim: 'atendimentos_12m', valor: 96450 }, { periodo: '', dim: 'espera_media_dias', valor: 47 }, { periodo: '', dim: 'vacinas_24m', valor: 61200 }],
  saude_atend_mes: [{ periodo: '2026-09', dim: '', valor: 9000 }, { periodo: '2026-10', dim: '', valor: 9645 }],
  saude_atend_unidade: [{ periodo: '', dim: 'UBS ZZTESTE', valor: 6100 }],
  saude_espera_especialidade: [], saude_agend_especialidade: [], saude_vacina_mes: [], saude_vacina_tipo: [], saude_especialidade_sem_nome: [],
}
const prazosBase = (extra: Partial<RespPrazos> = {}): RespPrazos => ({
  estado: 'sem_fonte', k: 5, secretaria: 'SAUDE', secretaria_nome: 'Secretaria de Saúde', nome_painel: 'Saúde',
  escopo_unico: true, secretarias: [{ codigo: 'SAUDE', nome: 'Secretaria de Saúde' }], itens: [], ...extra,
})
const ITENS: RespPrazos = prazosBase({
  estado: 'ok',
  itens: [
    { id: 'a', titulo: 'ZZTESTE atraso', unidade: 'UBS ZZTESTE', prazo: '2026-11-01', concluido: false, n: 20, suprimido: false },
    { id: 'c', titulo: 'ZZTESTE folgado', unidade: null, prazo: '2026-12-20', concluido: false, n: 20, suprimido: false },
    { id: 'b', titulo: 'ZZTESTE breve', unidade: null, prazo: '2026-12-03', concluido: false, n: 20, suprimido: false },
    { id: 'd', titulo: 'ZZTESTE segredo', unidade: 'UBS ZZTESTE sigilosa', prazo: '2026-11-10', concluido: false, n: 2, suprimido: true },
  ],
})

const DISP = { anos: [2026, 2025], ultimo_mes: { '2026': 8, '2025': 12 }, publicado_tce: { '2026': null, '2025': null },
  orgaos: ['PREFEITURA ZZTESTE'], funcoes: ['SAÚDE'], fontes: ['TESOURO'], carregado_em: '2026-11-03T21:00:00Z' }
const TOT = { empenhado: 1296.1e6, liquidado: 940.8e6, pago: 875.6e6, receita: 1091.6e6, resultado: 150.8e6, sem_licitacao_pct: 13.9, pessoas_fisicas: 19.2e6, restos_pagos: 121.8e6 }
function respFin(q: URLSearchParams) {
  return {
    disponivel: DISP,
    filtro: { ano: Number(q.get('ano') ?? 2026), mes_ate: Number(q.get('mes_ate') ?? 8), orgao: q.get('orgao'), funcao: q.get('funcao'), fonte: q.get('fonte') },
    atual: TOT, anterior: { ...TOT, receita: 1000e6 },
    mensal: { receita: [], liquidado: [{ periodo: '2026-01', dim: '', valor: 1 }, { periodo: '2026-02', dim: '', valor: 2 }], empenhado: [], pago: [] },
    por_funcao: [{ periodo: '', dim: 'SAÚDE', valor: 10 }], por_natureza: [], por_fonte: [], por_modalidade: [], por_orgao: [],
    credores_pj: [], receita_origem: [], impostos: [], transferencias: [],
  }
}
const RH_DISP = { meses: [{ ano: 2026, mes: 9 }], secretarias: ['Educação', 'Saúde'], carregado_em: '2026-11-03T22:00:00Z' }
function respRh(q: URLSearchParams) {
  return {
    disponivel: RH_DISP,
    filtro: { ano: Number(q.get('ano') ?? 2026), mes: Number(q.get('mes') ?? 9), secretaria: q.get('secretaria'), grupo: q.get('grupo') },
    atual: { servidores: 2000, suprimido: false, bruto: 12e6, descontos: 1e6, liquido: 11e6, media: 5000, mediana: 4000, afastados: 10, admissoes: 1, desligamentos: 1 },
    anterior: { servidores: 1800, bruto: 10e6, media: 4800 },
    mensal: { bruto: [{ periodo: '2026-09', dim: '', valor: 12e6 }], servidores: [{ periodo: '2026-09', dim: '', valor: 2000 }] },
    por_secretaria_bruto: [], por_secretaria_servidores: [{ periodo: '', dim: 'Saúde', valor: 2000 }],
    por_cargo_servidores: [], por_cargo_media: [], por_situacao: [], por_faixa: [], por_tempo: [],
  }
}

const FOLHA: RespPainel = {
  painel: 'folha-modelo', titulo: 'Folha ZZTESTE', exemplo: true, k: 5, niveis: ['Secretaria'], estado: 'ok',
  fonte: { sistema: 'EXEMPLO_FOLHA', rotulo: 'ZZTESTE', execucao_id: 1, carga_em: '2026-11-04T12:00:00Z' },
  filtros: { competencia: '2026-10', secretaria: 'SAUDE', caminho: [] }, secretarias: ['SAUDE'],
  secretaria_nome: 'Secretaria de Saúde ZZTESTE', escopo_unico: true,
  competencias: [{ valor: '2026-10', rotulo: 'out/2026' }], kpis: [], drill: null,
}

function json(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}
function Local() { const l = useLocation(); return <output data-testid="url">{l.search}</output> }
function QuadroPrazos() {
  const f = useFiltrosPainel()
  return (
    <BlocoPrazos dados={ITENS} carregando={false} erro={false} onRetry={() => {}} filtro={filtroDaUrl(f.sp.get('prazos'))}
      onFiltro={(v) => f.muda({ prazos: v === 'todos' ? null : v })} mostrarChips hoje={HOJE} />
  )
}
const urls: string[] = []
beforeEach(() => { sessionStorage.clear(); salvaSessao({ token: 't', perfil: 'leitura', nome: 'ZZTESTE' }); urls.length = 0 })
afterEach(() => vi.unstubAllGlobals())

describe('U-SEC-1 PainelShell e KpiCard', () => {
  it('Saúde, Fazenda, Finanças e RH não usam o Kpi antigo', () => {
    const saude = entre(TEXTO, 'export function PainelSaude', 'export function PainelFazenda')
    const fazenda = entre(TEXTO, 'export function PainelFazenda', 'export function MonitorCargas')
    for (const src of [saude, fazenda, FINANCAS, RH]) {
      expect(antigo(src)).toBe(false)
      expect(src).toContain('<PainelShell')
      expect(src).toContain('<KpiCard')
    }
    expect(antigo(entre(TEXTO, 'export function PainelGeral', 'export function PainelSaude'))).toBe(true)
  })

  it('renderiza os cartões novos da Saúde', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => json(200, { atualizado_em: '2026-11-01T00:00:00Z', series: SERIES })))
    render(<MemoryRouter><AuthProvider><PainelSaude /></AuthProvider></MemoryRouter>)
    expect(await screen.findByRole('article', { name: 'Atendimentos (12 meses)' })).toBeVisible()
    expect(screen.getByRole('article', { name: 'Espera média por especialista' })).toBeVisible()
    expect(screen.getByRole('heading', { name: 'Saúde' })).toBeVisible()
  })
})

describe('U-SEC-2 filtro de secretaria travado', () => {
  it('RH de uma secretaria mostra o nome e pede só a dela', async () => {
    vi.stubGlobal('fetch', vi.fn(async (u: string) => {
      urls.push(u)
      if (u.includes('/paineis/prazos')) return json(200, prazosBase())
      return json(200, respRh(new URL(u, 'http://x').searchParams))
    }))
    render(<MemoryRouter><AuthProvider><PainelRh /></AuthProvider></MemoryRouter>)
    expect(await screen.findByTestId('secretaria-travada')).toHaveTextContent('Saúde')
    expect(screen.queryByRole('combobox', { name: 'Secretaria' })).toBeNull()
    await waitFor(() => expect(urls.filter((u) => u.includes('/rh/painel')).at(-1)).toContain('secretaria=Sa%C3%BAde'))
  })

  it('o shell trava quando o escopo tem uma secretaria e mostra o nome', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => json(200, FOLHA)))
    render(<MemoryRouter><AuthProvider><PainelFolhaModelo /></AuthProvider></MemoryRouter>)
    expect(await screen.findByTestId('secretaria-travada')).toHaveTextContent('Secretaria de Saúde ZZTESTE')
    expect(screen.queryByRole('combobox', { name: 'Secretaria' })).toBeNull()
  })
})

describe('U-SEC-3 prazos na URL, com badge e ordem', () => {
  it('filtra Atrasados, ordena pela data e reabre o mesmo filtro', async () => {
    const { unmount } = render(<MemoryRouter><AuthProvider><QuadroPrazos /><Local /></AuthProvider></MemoryRouter>)
    const tabela = await screen.findByRole('table', { name: /Prazos da secretaria/ })
    const linhas = within(tabela).getAllByRole('row').slice(1)
    expect(linhas.map((tr) => tr.textContent)).toEqual([
      expect.stringContaining('01/11/2026'),
      expect.stringContaining('10/11/2026'),
      expect.stringContaining('03/12/2026'),
      expect.stringContaining('20/12/2026'),
    ])
    expect(screen.getByText('Atrasado 29 dias')).toBeVisible()
    expect(screen.getByText('Vence em 3 dias')).toBeVisible()
    await userEvent.click(screen.getByRole('button', { name: 'Atrasados 2' }))
    expect(screen.getByTestId('url')).toHaveTextContent('prazos=atrasados')
    expect(screen.getByRole('button', { name: 'Atrasados 2' })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.queryByText('ZZTESTE folgado')).toBeNull()
    unmount()
    render(<MemoryRouter initialEntries={['/?prazos=atrasados']}><AuthProvider><QuadroPrazos /></AuthProvider></MemoryRouter>)
    expect(await screen.findByRole('button', { name: 'Atrasados 2' })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.queryByText('ZZTESTE breve')).toBeNull()
    expect(screen.getByText('ZZTESTE atraso')).toBeVisible()
  })

  it('sem fonte de prazo não inventa linha', () => {
    render(<BlocoPrazos dados={prazosBase()} carregando={false} erro={false} onRetry={() => {}} filtro="todos" onFiltro={() => {}} mostrarChips={false} />)
    expect(screen.getByText('Ainda não há dados desta área.')).toBeVisible()
    expect(screen.queryByRole('table', { name: /Prazos da secretaria/ })).toBeNull()
  })
})

describe('U-SEC-4 gráfico com conclusão, legenda e tabela', () => {
  it('coluna e barra têm título-conclusão, legenda em texto e Ver tabela; sem pizza', () => {
    const { unmount } = render(<ColunasMes a={[{ periodo: '2026-01', dim: '', valor: 10 }, { periodo: '2026-02', dim: '', valor: 12 }]} rotuloA="ZZTESTE doses" />)
    expect(screen.getByText('ZZTESTE doses 20% acima de jan/26')).toBeVisible()
    expect(screen.getByText('ZZTESTE doses')).toBeVisible()
    expect(screen.getByRole('button', { name: 'Ver tabela' })).toHaveAttribute('aria-expanded', 'false')
    expect(screen.getByRole('table', { name: 'ZZTESTE doses por mês' })).toBeInTheDocument()
    unmount()
    render(<BarrasH pontos={[{ periodo: '', dim: 'ZZTESTE Norte', valor: 10 }, { periodo: '', dim: 'ZZTESTE Sul', valor: 4 }]} rotulo="ZZTESTE atendimentos" />)
    expect(screen.getByText('ZZTESTE atendimentos: ZZTESTE Norte é o maior')).toBeVisible()
    expect(screen.getByRole('list', { name: 'ZZTESTE atendimentos' })).toBeVisible()
    expect(screen.getByRole('button', { name: 'Ver tabela' })).toBeVisible()
    expect(screen.getByRole('table', { name: 'ZZTESTE atendimentos' })).toBeInTheDocument()
    expect(GRAFICOS).not.toMatch(/\bpizza\b|\bpie\b|PieChart/i)
  })
})

describe('U-SEC-5 filtros na URL', () => {
  it('o link copiado reabre ano, mês e função', async () => {
    vi.stubGlobal('fetch', vi.fn(async (u: string) => {
      urls.push(u)
      return json(200, u.includes('/paineis/prazos') ? prazosBase({ secretaria: 'FAZENDA', escopo_unico: false, nome_painel: 'Finanças' }) : respFin(new URL(u, 'http://x').searchParams))
    }))
    render(<MemoryRouter initialEntries={['/?ano=2025&mes_ate=3&funcao=SAÚDE']}><AuthProvider><PainelFinancas /><Local /></AuthProvider></MemoryRouter>)
    await screen.findByText('R$ 1,09 bi')
    const pedida = urls.find((u) => u.includes('/financas/painel'))
    expect(pedida).toContain('ano=2025')
    expect(pedida).toContain('mes_ate=3')
    expect(pedida).toContain('funcao=SA%C3%9ADE')
    expect(screen.getByLabelText('Ano')).toHaveValue('2025')
    expect(screen.getByLabelText('Até o mês')).toHaveValue('3')
    expect(screen.getByTestId('url').textContent).toContain('funcao=')
  })
})

describe('U-SEC-6 k-anonimato nos prazos', () => {
  it('grupo abaixo de k não mostra título nem unidade', () => {
    render(<BlocoPrazos dados={ITENS} carregando={false} erro={false} onRetry={() => {}} filtro="todos" onFiltro={() => {}} mostrarChips hoje={HOJE} />)
    expect(screen.getAllByText('Oculto por privacidade').length).toBeGreaterThan(0)
    expect(screen.queryByText('ZZTESTE segredo')).toBeNull()
    expect(screen.queryByText('UBS ZZTESTE sigilosa')).toBeNull()
  })
})

describe('U-SEC-7 filtros no 375', () => {
  it('a folha inferior só aplica ao clicar, com alvo de 44 px', async () => {
    vi.stubGlobal('matchMedia', (q: string) => ({
      matches: q.includes('599'), media: q, onchange: null,
      addEventListener: () => {}, removeEventListener: () => {}, addListener: () => {}, removeListener: () => {}, dispatchEvent: () => false,
    }))
    vi.stubGlobal('fetch', vi.fn(async (u: string) => {
      urls.push(u)
      return json(200, u.includes('/paineis/prazos') ? prazosBase({ escopo_unico: false }) : respFin(new URL(u, 'http://x').searchParams))
    }))
    render(<MemoryRouter><AuthProvider><PainelFinancas /><Local /></AuthProvider></MemoryRouter>)
    await screen.findByText('R$ 1,09 bi')
    expect(screen.queryByLabelText('Ano')).toBeNull()
    const abrir = screen.getByRole('button', { name: /Filtros/ })
    expect(abrir).toHaveStyle({ minHeight: '44px', minWidth: '44px' })
    const antes = urls.length
    await userEvent.click(abrir)
    await userEvent.selectOptions(screen.getByLabelText('Ano'), '2025')
    expect(urls.length).toBe(antes)
    expect(screen.getByTestId('url').textContent).not.toContain('ano=2025')
    const aplicar = screen.getByRole('button', { name: 'Aplicar' })
    expect(aplicar).toHaveStyle({ minHeight: '44px', minWidth: '44px' })
    await userEvent.click(aplicar)
    await waitFor(() => expect(urls.filter((u) => u.includes('/financas/painel')).at(-1)).toContain('ano=2025'))
    expect(screen.getByTestId('url').textContent).toContain('ano=2025')
    expect(CSS).toMatch(/min-height:\s*44px/)
  })
})

describe('U-SEC-8 estados do painel', () => {
  it('carregando, sem fonte, competência vazia e erro com o microcopy', async () => {
    const pendentes: Array<(v: Response) => void> = []
    vi.stubGlobal('fetch', vi.fn(() => new Promise<Response>((r) => { pendentes.push(r) })))
    const { unmount } = render(<MemoryRouter><AuthProvider><PainelSaude /></AuthProvider></MemoryRouter>)
    expect(screen.getByText('Carregando indicadores…')).toBeInTheDocument()
    pendentes.forEach((r) => r(json(200, { atualizado_em: null, series: {} })))
    expect(await screen.findByText('Ainda não há dados desta área.')).toBeVisible()
    expect(screen.getByText('Assim que a base da Secretaria for carregada, os indicadores aparecem aqui.')).toBeVisible()
    expect(screen.queryByRole('link', { name: 'Ver cargas' })).toBeNull()
    unmount()

    salvaSessao({ token: 't', perfil: 'admin', nome: 'ZZTESTE' })
    vi.stubGlobal('fetch', vi.fn(async () => json(200, { atualizado_em: null, series: {} })))
    const { unmount: u2 } = render(<MemoryRouter><AuthProvider><PainelSaude /></AuthProvider></MemoryRouter>)
    expect(await screen.findByRole('link', { name: 'Ver cargas' })).toHaveAttribute('href', '/conectores')
    u2()

    salvaSessao({ token: 't', perfil: 'leitura', nome: 'ZZTESTE' })
    vi.stubGlobal('fetch', vi.fn(async () => json(200, { atualizado_em: '2026-11-01T00:00:00Z', series: SERIES })))
    const { unmount: u3 } = render(<MemoryRouter initialEntries={['/?competencia=1999-01']}><AuthProvider><PainelSaude /><Local /></AuthProvider></MemoryRouter>)
    const ver = await screen.findByRole('button', { name: 'Ver última (out/26)' })
    expect(screen.getByText('Sem dados para 1999-01.')).toBeVisible()
    expect(ver).toHaveStyle({ minHeight: '44px' })
    await userEvent.click(ver)
    expect(screen.getByTestId('url').textContent).toContain('competencia=2026-10')
    expect(await screen.findByRole('article', { name: 'Atendimentos (12 meses)' })).toBeVisible()
    u3()

    vi.stubGlobal('fetch', vi.fn(async () => json(500, { detail: 'x' })))
    render(<MemoryRouter><AuthProvider><PainelFazenda /></AuthProvider></MemoryRouter>)
    expect(await screen.findByText('Não conseguimos carregar agora.')).toBeVisible()
    expect(screen.getByText('Seus dados estão seguros. Tente de novo em instantes.')).toBeVisible()
    const tentar = screen.getByRole('button', { name: 'Tentar de novo' })
    expect(tentar).toHaveStyle({ minHeight: '44px', minWidth: '44px' })
  })
})
