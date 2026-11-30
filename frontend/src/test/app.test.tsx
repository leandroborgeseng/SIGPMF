import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import axe from 'axe-core'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import { salvaSessao } from '../api'
import { AuthProvider } from '../auth'

type Rota = (url: string, init?: RequestInit) => [number, unknown]
function mockFetch(rota: Rota) {
  const f = vi.fn(async (url: string, init?: RequestInit) => {
    const [status, corpo] = rota(url, init)
    return new Response(JSON.stringify(corpo), { status, headers: { 'Content-Type': 'application/json' } })
  })
  vi.stubGlobal('fetch', f)
  return f
}
function montar(caminho: string, perfil?: string) {
  salvaSessao(perfil ? { token: 't', perfil, nome: `Teste ${perfil}` } : null)
  return render(<MemoryRouter initialEntries={[caminho]}><AuthProvider><App /></AuthProvider></MemoryRouter>)
}
async function semViolacoesSerias(el: HTMLElement) {
  const r = await axe.run(el, { rules: { 'color-contrast': { enabled: false } } }) // jsdom não calcula cores
  expect(r.violations.filter((v) => v.impact === 'serious' || v.impact === 'critical')).toEqual([])
}

const DASH_VAZIO = { sistemas: 0, bronze: { registros: 0 }, silver: { cidadaos: 0, pendentes: 0 }, ultima_execucao: null }
const EXEC2 = { id: 2, tipo: 'carga_demo_amostra', status: 'sem_novidades', iniciado_em: '2026-10-26T00:30:00Z', finalizado_em: '2026-10-26T00:30:01Z', lidos: 200, novos: 0, atualizados: 0, ignorados: 200, lotes: 2 }
const CPF_MASC = '***.456.789-**'

beforeEach(() => sessionStorage.clear())
afterEach(() => vi.unstubAllGlobals())

describe('acesso', () => {
  it('sem login vai para o login (A5/WEB-01)', async () => {
    const f = mockFetch(() => [200, {}])
    montar('/dashboard')
    expect(await screen.findByRole('heading', { name: /Entrar/ })).toBeInTheDocument()
    expect(f).not.toHaveBeenCalled()
  })

  it('navegação com aria-current (UX-S1); admin ganha Explorar dados (EX6)', async () => {
    mockFetch(() => [200, DASH_VAZIO])
    montar('/dashboard', 'admin')
    const nav = await screen.findByRole('navigation', { name: 'Navegação principal' })
    const links = within(nav).getAllByRole('link')
    expect(links.map((l) => l.textContent)).toEqual(['Ações, projetos e entregas', 'Visão geral', 'Saúde', 'Fazenda', 'Finanças', 'Execução Eddydata', 'IEG-M (TCE)', 'Recursos Humanos', 'Cobertura de planos', 'Cruzamentos', 'Folha (modelo · exemplo)', 'Portal do Cidadão', 'Consulta interna de cadastros', 'Dashboard das cargas', 'Monitor de cargas', 'Conectores', 'Andamento das cargas', 'Importar imóveis SIL', 'Explorar dados', 'Explorador de vínculos', 'Políticas de dados', 'Chat de dados', 'Acesso por secretaria'])
    expect(links.find(l => l.textContent === 'Dashboard das cargas')).toHaveAttribute('aria-current', 'page')
    expect(links.find(l => l.textContent === 'Visão geral')).not.toHaveAttribute('aria-current')  // /painel não fica ativo em outras rotas (end)
  })

  it('gaveta abre com ☰ e fecha com Esc devolvendo o foco (UX-S2)', async () => {
    mockFetch(() => [200, DASH_VAZIO])
    montar('/dashboard', 'leitura')
    const btn = await screen.findByRole('button', { name: 'Abrir menu' })
    await userEvent.click(btn)
    expect(btn).toHaveAttribute('aria-expanded', 'true')
    await userEvent.keyboard('{Escape}')
    expect(btn).toHaveAttribute('aria-expanded', 'false')
    expect(btn).toHaveFocus()
  })
})

describe('dashboard', () => {
  it('vazio com CTA só para admin (UX-S3)', async () => {
    mockFetch(() => [200, DASH_VAZIO])
    const { container, unmount } = montar('/dashboard', 'admin')
    expect(await screen.findByText(/Nenhuma fonte de dados cadastrada ainda/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Cadastrar primeiro conector' })).toBeInTheDocument()
    await semViolacoesSerias(container)
    unmount()
    montar('/dashboard', 'operador')
    expect(await screen.findByText('Peça a um administrador para cadastrar o primeiro conector.')).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Cadastrar primeiro conector' })).toBeNull()
  })

  it('4 cartões e última execução dd/mm/aaaa hh:mm (UX-S4)', async () => {
    mockFetch(() => [200, { sistemas: 2, bronze: { registros: 199 }, silver: { cidadaos: 107, pendentes: 2 }, ultima_execucao: EXEC2 }])
    montar('/dashboard', 'leitura')
    expect(await screen.findByText('Cidadãos identificados')).toBeInTheDocument()
    expect(screen.getByText('107')).toBeInTheDocument()
    expect(screen.getByText(/25\/10\/2026 21:30/)).toBeInTheDocument()
  })

  it('erro com Tentar novamente (UX-S5)', async () => {
    mockFetch(() => [500, { detail: 'x' }])
    montar('/dashboard', 'leitura')
    expect(await screen.findByText(/Não foi possível carregar os indicadores/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Tentar novamente' })).toBeInTheDocument()
  })
})

describe('conectores', () => {
  const resp = {
    conectores: [
      { id: 1, codigo: 'DEMO_SAUDE', nome: 'Saúde — Prontuário', status: 'Ativo', ultima_execucao: EXEC2, credencial: 'Configurada via variável de ambiente', amostra_limite: 100, tabelas: [] },
      { id: 2, codigo: 'DEMO_CEMITERIO', nome: 'Cemitério — Sepultamentos', status: 'Nunca executado', ultima_execucao: null, credencial: 'Não configurada', amostra_limite: 100, tabelas: [] },
    ],
    execucoes: [EXEC2],
  }
  it('lista, selo sem novidades e operador sem cadastrar (UX-S6/S8)', async () => {
    mockFetch(() => [200, resp])
    const { container } = montar('/conectores', 'operador')
    expect(await screen.findByText(/Saúde — Prontuário \(DEMO_SAUDE\)/)).toBeInTheDocument()
    expect(screen.getByText(/Cemitério — Sepultamentos \(DEMO_CEMITERIO\)/)).toBeInTheDocument()
    expect(screen.getByText('Sem novidades · 0 novos, 0 atualizados')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Cadastrar conector' })).toBeNull()
    await semViolacoesSerias(container)
  })

  it('falha no teste de conexão mostra mensagem limpa (UX-S7)', async () => {
    const msg = 'Falha ao conectar em DEMO_CEMITERIO: servidor não respondeu. Verifique a configuração do ambiente.'
    mockFetch((url) => (url.includes('/testar') ? [200, { ok: false, erro: msg }] : [200, resp]))
    montar('/conectores', 'operador')
    const botoes = await screen.findAllByRole('button', { name: 'Testar conexão' })
    await userEvent.click(botoes[1])
    expect(await screen.findByText(msg)).toBeInTheDocument()
  })
})

describe('simulador', () => {
  const ficha = {
    cidadao_id: 'c1', nome: 'Bruno Exemplo Souza', cpf: CPF_MASC, sistemas: ['DEMO_CEMITERIO', 'DEMO_SAUDE'], dominios: [],
    dados: [{ dominio: 'endereco', campo: 'endereco', valor: 'Rua Teste 2', fonte: 'DEMO_SAUDE', atualizado_em: '2026-03-05T12:00:00Z' }],
    enderecos: [{ valor: 'Rua Teste 2', fonte: 'DEMO_SAUDE', atualizado_em: '2026-03-05T12:00:00Z', mais_recente: true }, { valor: 'Rua Teste 1', fonte: 'DEMO_CEMITERIO', atualizado_em: '2025-01-10T12:00:00Z', mais_recente: false }],
  }
  const rota: Rota = (url, init) => {
    if (url.includes('/silver/cidadaos')) return [200, [{ cidadao_id: 'c1', nome: 'Bruno Exemplo Souza', cpf: CPF_MASC, sistemas: ['DEMO_SAUDE'] }]]
    if (url.includes('/revelar-cpf')) {
      const m = JSON.parse(String(init?.body ?? '{}')).motivo ?? ''
      return m.length >= 10 && !m.includes('sem-motivo-no-servidor') ? [200, { cpf: '12345678900', remascarar_em_segundos: 60 }] : [400, { detail: 'Informe o motivo para revelar o CPF.' }]
    }
    return [200, ficha]
  }
  async function abrir(perfil: string) {
    mockFetch(rota)
    const r = montar('/simulador', perfil)
    expect(await screen.findByText('Busque um cidadão por nome ou CPF, ou uma empresa pelo CNPJ ou CCM.')).toBeInTheDocument()
    await userEvent.type(screen.getByLabelText('Nome, CPF, CNPJ ou CCM'), 'Bruno')
    await userEvent.click(screen.getByRole('button', { name: 'Buscar' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Bruno Exemplo Souza' }))
    await screen.findByRole('heading', { name: 'Bruno Exemplo Souza' })
    return r
  }

  it('fonte e data dd/mm/aaaa e CPF mascarado (UX-S9/S10)', async () => {
    const { container } = await abrir('leitura')
    // EN5/UXO1: o valor fica sozinho e a procedência vai para o chip <OrigemDado> (aria-label não depende do relógio)
    expect(screen.getByText('Rua Teste 2')).toBeInTheDocument()
    expect(screen.getByRole('note', { name: 'Fonte: Demo_saude, atualizado em 5 de março de 2026' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /^Ver (outro valor|outros \d+ valores)$/ })).toBeInTheDocument()
    expect(screen.getByTestId('cpf')).toHaveTextContent(CPF_MASC)
    expect(screen.queryByRole('button', { name: 'Revelar CPF' })).toBeNull()
    await semViolacoesSerias(container)
  })

  it('admin não vê o botão Revelar (UX-S11)', async () => {
    await abrir('admin')
    expect(screen.queryByRole('button', { name: 'Revelar CPF' })).toBeNull()
  })

  it('CNPJ, raiz ou CCM buscam empresa mascarada; DV errado mostra o motivo (CN4)', async () => {
    const urls: string[] = []
    mockFetch((url) => {
      urls.push(url)
      if (url.includes('/silver/empresas')) {
        return url.includes('01DE-36') ? [400, { detail: 'CNPJ inválido: confira os dígitos verificadores.' }]
          : [200, [{ documento: '**.***.***/01DE-**', tipo_pessoa: 'PJ', nome: 'P****** E******', ccms: [990001], possui_debito: true, imoveis_ativos: 1, fontes: ['SIL', 'IPTU'] }]]
      }
      return [200, []]
    })
    const { container } = montar('/simulador', 'leitura')
    const campo = await screen.findByLabelText('Nome, CPF, CNPJ ou CCM')
    await userEvent.type(campo, '12.abc.345/01de-35')
    await userEvent.click(screen.getByRole('button', { name: 'Buscar' }))
    const lista = await screen.findByRole('list', { name: 'Empresas encontradas' })
    expect(within(lista).getByText(/CNPJ: \*\*\.\*\*\*\.\*\*\*\/01DE-\*\* · CCM: 990001/)).toBeVisible()
    expect(within(lista).getByText(/Com débito na SIL · 1 imóvel ativo · Fontes: SIL, IPTU/)).toBeVisible()
    expect(urls.some((u) => u.includes('/silver/cidadaos'))).toBe(false)
    await semViolacoesSerias(container)
    await userEvent.clear(campo)
    await userEvent.type(campo, '12.ABC.345/01DE-36')
    await userEvent.click(screen.getByRole('button', { name: 'Buscar' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('CNPJ inválido: confira os dígitos verificadores.')
    await userEvent.clear(campo)
    await userEvent.type(campo, '123.456.789-09')  // CPF continua na busca de cidadão
    await userEvent.click(screen.getByRole('button', { name: 'Buscar' }))
    await waitFor(() => expect(urls.at(-1)).toContain('/silver/cidadaos'))
  })

  it('admin_lgpd revela com motivo, aviso e remascara em 60 s (UX-S11/S12/S13)', async () => {
    await abrir('admin_lgpd')
    const btn = screen.getByRole('button', { name: 'Revelar CPF' })
    await userEvent.click(btn)
    const dlg = screen.getByRole('dialog', { name: 'Revelar CPF' })
    expect(dlg).toHaveAttribute('aria-modal', 'true')
    const revelar = within(dlg).getByRole('button', { name: 'Revelar' })
    expect(revelar).toBeDisabled()
    await userEvent.keyboard('{Escape}')
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(btn).toHaveFocus()
    await userEvent.click(btn)
    await userEvent.type(screen.getByLabelText('Motivo'), 'Solicitação formal do titular')
    vi.useFakeTimers({ shouldAdvanceTime: true })
    await userEvent.click(screen.getByRole('button', { name: 'Revelar' }))
    expect(await screen.findByText('Revelação registrada na auditoria.')).toBeInTheDocument()
    expect(screen.getByTestId('cpf')).toHaveTextContent('123.456.789-00')
    vi.advanceTimersByTime(60_000)
    await waitFor(() => expect(screen.getByTestId('cpf')).toHaveTextContent(CPF_MASC))
    vi.useRealTimers()
  })

  it('400 da API vira a mensagem de motivo (UX-S11)', async () => {
    await abrir('admin_lgpd')
    await userEvent.click(screen.getByRole('button', { name: 'Revelar CPF' }))
    await userEvent.type(screen.getByLabelText('Motivo'), 'sem-motivo-no-servidor')
    await userEvent.click(screen.getByRole('button', { name: 'Revelar' }))
    expect(await screen.findByText('Informe o motivo para revelar o CPF.')).toBeInTheDocument()
  })
})
