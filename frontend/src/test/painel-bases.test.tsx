import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import axe from 'axe-core'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import { salvaSessao } from '../api'
import { AuthProvider } from '../auth'
import { perda } from '../pages/PainelBases'

const Z = { bronze: 0, prata: 0, ouro: 0, pendentes: 0 }
const base = (o: object) => ({ descricao: null, grupo: 'painel_cidadao', triagem: 'schema', prioridade: null, tem_conector: false, pode_carregar: false, motivo_bloqueio: 'Conector ainda não implementado', tem_amostra: false, com_erro: false, contagens: Z, ultima_carga: null, ...o })
const ULT = { id: 9, tipo: 'carga_demo_amostra', status: 'sucesso', iniciado_em: '2026-10-26T00:30:00Z', finalizado_em: '2026-10-26T00:30:05Z', lidos: 1200, mensagem: null }
const BASES = [
  base({ id: 1, nome: 'Saude', status: 'implementado', prioridade: 1, conector_id: 'saude', tem_conector: true, pode_carregar: true, motivo_bloqueio: null, tem_amostra: false, contagens: { bronze: 1200, prata: 1080, ouro: 1080, pendentes: 7 }, ultima_carga: ULT }),
  base({ id: 2, nome: 'Cemiterio', status: 'implementado', prioridade: 2, tem_conector: true, pode_carregar: true, motivo_bloqueio: null, tem_amostra: true, com_erro: true, contagens: { bronze: 300, prata: 300, ouro: 250, pendentes: 0 }, ultima_carga: { ...ULT, status: 'falha' } }),
  base({ id: 3, nome: 'CadastroUnico', status: 'mapeado', prioridade: 3, motivo_bloqueio: 'Sem lista de colunas aprovada' }),
  base({ id: 4, nome: 'Bibliotecario', status: 'triado', triagem: 'nome' }),
  base({ id: 5, nome: 'Senhas', status: 'excluido', grupo: 'descartavel', motivo_bloqueio: 'Base descartada na triagem' }),
]
const RESP = { conectores: [], execucoes: [], bases: BASES, totais: {}, carga_habilitada: true }

// painel de progresso (PP1–PP11) também está na tela de conectores: resposta vazia, fora do foco destes testes
const PROGRESSO = '/api/fontes/progresso'
const PROGRESSO_VAZIO = { agora: '2026-10-29T18:00:00Z', rodando: false, atualizar_a_cada_s: 30, fontes: [] }
function mock(rota: (url: string, init?: RequestInit) => [number, unknown]) {
  const f = vi.fn(async (url: string, init?: RequestInit) => {
    const [s, c] = url === PROGRESSO ? [200, PROGRESSO_VAZIO] : rota(url, init)
    return new Response(JSON.stringify(c), { status: s, headers: { 'Content-Type': 'application/json' } })
  })
  vi.stubGlobal('fetch', f)
  return f
}
const montar = (perfil: string) => {
  salvaSessao({ token: 't', perfil, nome: 'T' })
  return render(<MemoryRouter initialEntries={['/conectores']}><AuthProvider><App /></AuthProvider></MemoryRouter>)
}
const cartao = async (nome: string) => (await screen.findByRole('heading', { name: new RegExp(`^${nome}`) })).closest('li') as HTMLElement

beforeEach(() => sessionStorage.clear())
afterEach(() => vi.unstubAllGlobals())

describe('painel de bases', () => {
  it('status com texto, contagens com milhar, "—" sem conector, totais das visíveis, sem botões p/ leitura (UX-C1..C4, C9, C10)', async () => {
    mock(() => [200, RESP])
    const { container } = montar('leitura')
    const saude = await cartao('Saude')
    expect(within(saude).getByText('Pronto')).toBeInTheDocument()
    expect(within(saude).getByText('1.200')).toBeInTheDocument()
    expect(within(saude).getByText(/7 sem correspondência/)).toBeInTheDocument()
    const iss = await cartao('CadastroUnico')
    expect(within(iss).getByText('Mapeado')).toBeInTheDocument()
    expect(within(iss).getAllByText('—').length).toBe(3)
    expect(within(iss).getByText(/Pendências: —/)).toBeInTheDocument()
    expect(within(await cartao('Bibliotecario')).getByText('Só triado')).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: /^Senhas/ })).toBeNull() // descartadas ocultas por padrão
    const totais = screen.getByRole('list', { name: /Totais por camada/ })
    expect(within(totais).getByText('1.500')).toBeInTheDocument()
    expect(within(totais).getByText('1.330')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Puxar amostra/ })).toBeNull()
    expect(screen.getByText(/5 bases cadastradas · 2 prontas · 1 mapeada · 1 triada · 1 descartada/)).toBeInTheDocument()
    const r = await axe.run(container, { rules: { 'color-contrast': { enabled: false } } })
    expect(r.violations.filter((v) => v.impact === 'serious' || v.impact === 'critical')).toEqual([])
  })

  it('filtros: descartadas e com erro (UX-C1, PB8)', async () => {
    mock(() => [200, RESP])
    montar('leitura')
    await cartao('Saude')
    await userEvent.click(screen.getByRole('button', { name: 'Descartadas' }))
    const s = await cartao('Senhas')
    expect(within(s).getByText('Descartado')).toBeInTheDocument()
    expect(within(s).getByText('Base descartada na triagem')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Com erro' }))
    expect(within(await cartao('Cemiterio')).getByText('Última carga falhou')).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: /^Saude/ })).toBeNull()
  })

  it('perda só bronze→prata; ouro rotulado cidadãos únicos (UX-C5, PB10, PB5 v2)', async () => {
    expect(perda(1200, 1080)).toBe(10)
    expect(perda(100, 100)).toBeNull()
    mock(() => [200, RESP])
    montar('leitura')
    expect(within(await cartao('Saude')).getByText(/−10% na prata/)).toBeInTheDocument()
    const cem = await cartao('Cemiterio') // prata 300 → ouro 250: não é perda (ouro = cidadãos únicos)
    expect(within(cem).queryByText(/%/)).toBeNull()
    expect(within(cem).queryByText(/no ouro/)).toBeNull()
    expect(within(cem).getByText('(cidadãos únicos)')).toBeInTheDocument()
    expect(screen.getByText('Ouro (cidadãos únicos)')).toBeInTheDocument()
  })

  it('admin: amostra dispara, completa travada sem amostra, reprocessar pede confirmação (UX-C6..C8)', async () => {
    const f = mock((url, init) => (init?.method === 'POST' ? [200, { status: 'sucesso', lidos: 10, mensagem: null }] : [200, RESP]))
    montar('admin')
    const saude = await cartao('Saude')
    expect(within(saude).getByRole('button', { name: 'Puxar carga completa de Saude' })).toBeDisabled()
    expect(within(saude).getByText(/Libera depois da conferência da amostra/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Puxar amostra de CadastroUnico' })).toBeNull()
    await userEvent.click(within(saude).getByRole('button', { name: 'Puxar amostra de Saude' }))
    expect(await screen.findByText(/Puxar amostra de Saude concluída/)).toBeInTheDocument()
    const post = f.mock.calls.find(([, i]) => i?.method === 'POST')!
    expect(post[0]).toBe('/api/conectores/saude/amostra')  // carga real por conector (#8)
    expect(post[1]!.body).toBeUndefined()
    const cem = await cartao('Cemiterio')
    await userEvent.click(within(cem).getByRole('button', { name: 'Reprocessar Cemiterio' }))
    const dlg = screen.getByRole('dialog')
    expect(dlg).toHaveTextContent(/Reprocessar prata e ouro de Cemiterio/)
    await userEvent.click(within(dlg).getByRole('button', { name: 'Cancelar' }))
    expect(f.mock.calls.filter(([, i]) => i?.method === 'POST').length).toBe(1)
  })

  it('amostra 202 em background: mostra a etapa e acompanha até concluir (TL 27/10)', async () => {
    const f = mock((url, init) => {
      if (init?.method === 'POST') return [202, { id: 41, status: 'em_andamento', em_andamento: true, lidos: 0, mensagem: null, etapa: 'ouro', processadas_etapa: 5000, total_etapa: 477109 }]
      if (url === '/api/conectores/saude/amostra/41') return [200, { id: 41, status: 'sucesso', em_andamento: false, lidos: 100, mensagem: null, etapa: 'concluida' }]
      return [200, RESP]
    })
    montar('admin')
    await userEvent.click(within(await cartao('Saude')).getByRole('button', { name: 'Puxar amostra de Saude' }))
    expect(await screen.findByText(/Amostra de Saude em andamento: unificando cidadãos \(ouro\) \(5\.000 de 477\.109\)/)).toBeInTheDocument()
    expect(await screen.findByText(/Puxar amostra de Saude concluída \(sucesso\)/, {}, { timeout: 4000 })).toBeInTheDocument()
    expect(f.mock.calls.some(([u]) => u === '/api/conectores/saude/amostra/41')).toBe(true)
  })

  it('erro na execução vira alerta; erro de API e vazio (UX-C8, estados)', async () => {
    mock((_u, init) => (init?.method === 'POST' ? [409, { detail: 'Saude: Sem lista de colunas aprovada.' }] : [200, RESP]))
    montar('admin')
    await userEvent.click(within(await cartao('Saude')).getByRole('button', { name: 'Puxar amostra de Saude' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Falha na carga de Saude: Saude: Sem lista de colunas aprovada.')
  })

  it('erro de API mostra tentar de novo', async () => {
    mock(() => [500, {}])
    montar('leitura')
    expect(await screen.findByText('Não foi possível carregar os conectores.')).toBeInTheDocument()
  })

  it('vazio', async () => {
    mock(() => [200, { ...RESP, bases: [] }])
    montar('leitura')
    expect(await screen.findByText('Nenhuma base cadastrada.')).toBeInTheDocument()
  })

  it('produção: "Puxar amostra" (real) liberado para base Pronta; completa e reprocessar (sintéticos) travados', async () => {
    for (const flag of [false, undefined]) {
      const f = mock((_u, init) => (init?.method === 'POST' ? [200, { status: 'sucesso', lidos: 3, mensagem: null }] : [200, { ...RESP, carga_habilitada: flag }]))
      const { unmount } = montar('admin')
      const saude = await cartao('Saude')
      for (const nome of ['Puxar carga completa de Saude', 'Reprocessar Saude'])
        expect(within(saude).getByRole('button', { name: nome })).toBeDisabled()
      expect(within(saude).getByText(/Carga real em preparação/)).toBeInTheDocument()
      const amostra = within(saude).getByRole('button', { name: 'Puxar amostra de Saude' })
      expect(amostra).toBeEnabled()
      await userEvent.click(amostra)
      expect(await screen.findByText(/Puxar amostra de Saude concluída/)).toBeInTheDocument()
      const posts = f.mock.calls.filter(([, i]) => i?.method === 'POST').map(([u]) => u)
      expect(posts).toEqual(['/api/conectores/saude/amostra'])
      unmount()
    }
  })

  it('base sem política aprovada: "Puxar amostra" desabilitado com o motivo', async () => {
    mock(() => [200, { ...RESP, carga_habilitada: false, bases: [base({ id: 7, nome: 'IPTU', status: 'implementado', tem_conector: true, pode_carregar: false, motivo_bloqueio: 'Sem lista de colunas aprovada' })] }])
    montar('admin')
    const c = await cartao('IPTU')
    expect(within(c).getByRole('button', { name: 'Puxar amostra de IPTU' })).toBeDisabled()
    expect(within(c).getByText(/Sem lista de colunas aprovada/)).toBeInTheDocument()
  })

  it('#56: contagens_atualizando mostra "Atualizando contagens…" em vez de zeros', async () => {
    mock(() => [200, { ...RESP, contagens_atualizando: true }])
    montar('operador')
    await cartao('Saude')
    const totais = screen.getByRole('list', { name: 'Totais por camada das bases visíveis' })
    expect(within(totais).getAllByText('Atualizando contagens…')).toHaveLength(3)
    expect(within(totais).queryByText('0')).toBeNull()
  })

  it('produção: botão de carga demo também desabilitado', async () => {
    mock(() => [200, { ...RESP, carga_habilitada: false }])
    montar('operador')
    await cartao('Saude')
    expect(screen.getByRole('button', { name: 'Executar carga (demo)' })).toBeDisabled()
  })

  it('falha mostra o motivo e "Ver detalhes"; origem vazia em âmbar', async () => {
    const erro = { classe: 'ProgrammingError', numero: 207, tabela: 'Titulares', objeto: 'Endereco', local: 'connector.py:120 in ler_amostra', motivo: 'Coluna inexistente na origem: Endereco (tabela Titulares). Ajustar a lista de colunas da política.' }
    mock(() => [200, { ...RESP, bases: [
      base({ id: 2, nome: 'Cemiterio', status: 'implementado', tem_conector: true, pode_carregar: true, motivo_bloqueio: null, com_erro: true, ultima_carga: { ...ULT, tipo: 'amostra_conector', status: 'falha', erro } }),
      base({ id: 3, nome: 'ISS', status: 'implementado', tem_conector: true, pode_carregar: true, motivo_bloqueio: null, origem_vazia: true, ultima_carga: { ...ULT, tipo: 'carga_municipe_amostra', status: 'origem_vazia', lidos: 0 } }),
    ] }])
    montar('admin')
    const cem = await cartao('Cemiterio')
    expect(within(cem).getByText(/Motivo: Coluna inexistente na origem: Endereco/)).toBeInTheDocument()
    await userEvent.click(within(cem).getByText('Ver detalhes'))
    expect(within(cem).getByText(/SQL Server 207/)).toBeInTheDocument()
    expect(within(cem).getByText('connector.py:120 in ler_amostra')).toBeInTheDocument()
    const iss = await cartao('ISS')
    expect(within(iss).getByRole('status')).toHaveTextContent('Nenhuma linha lida da origem. Verifique a conexão ou o banco configurado.')
    expect(within(iss).queryByText(/sem_novidades/)).toBeNull()
  })

  it('falha do Postgres mostra SQLSTATE, não SQL Server', async () => {
    const erro = { classe: 'ProgrammingError', numero: 21000, tabela: null, objeto: null, local: 'cursor.py:117 in execute', origem: 'postgres' as const, motivo: 'Erro no banco do SIGPMF (etapa ouro).' }
    mock(() => [200, { ...RESP, bases: [
      base({ id: 1, nome: 'Saude', status: 'implementado', tem_conector: true, pode_carregar: true, motivo_bloqueio: null, com_erro: true, ultima_carga: { ...ULT, tipo: 'carga_completa', status: 'falha', erro } }),
    ] }])
    montar('admin')
    const saude = await cartao('Saude')
    expect(within(saude).getByText(/Motivo: Erro no banco do SIGPMF \(etapa ouro\)/)).toBeInTheDocument()
    await userEvent.click(within(saude).getByText('Ver detalhes'))
    expect(within(saude).getByText(/SQLSTATE 21000/)).toBeInTheDocument()
    expect(within(saude).queryByText(/SQL Server/)).toBeNull()
  })
  describe('acompanhamento da amostra com falha de status (Designer UX, TL 27/10)', () => {
    const EM = { id: 41, status: 'em_andamento', em_andamento: true, lidos: 0, mensagem: null, etapa: 'ouro', processadas_etapa: 5000, total_etapa: 477109 }
    const roteiro = (respostas: Array<[number, unknown] | 'rede'>) => {
      let i = 0
      const f = vi.fn(async (url: string, init?: RequestInit) => {
        let rs: [number, unknown] | 'rede' = [200, RESP]
        if (url === PROGRESSO) rs = [200, PROGRESSO_VAZIO]
        else if (init?.method === 'POST') rs = [202, EM]
        else if (url === '/api/conectores/saude/amostra/41') rs = respostas[Math.min(i++, respostas.length - 1)]
        if (rs === 'rede') throw new TypeError('Failed to fetch')
        return new Response(JSON.stringify(rs[1]), { status: rs[0], headers: { 'Content-Type': 'application/json' } })
      })
      vi.stubGlobal('fetch', f)
      return f
    }
    const disparar = async () => {
      montar('admin')
      await userEvent.click(within(await cartao('Saude')).getByRole('button', { name: 'Puxar amostra de Saude' }))
    }

    it('1 a 2 falhas seguidas mantêm o andamento e a carga conclui', async () => {
      roteiro(['rede', [502, {}], [200, { ...EM, status: 'sucesso', em_andamento: false, etapa: 'concluida' }]])
      await disparar()
      const andamento = await screen.findByText(/Amostra de Saude em andamento/)
      expect(andamento).toHaveAttribute('aria-live', 'polite')
      expect(andamento.textContent).not.toMatch(/Pode sair desta tela/)
      expect(await screen.findByText(/Puxar amostra de Saude concluída \(sucesso\)/, {}, { timeout: 9000 })).toBeInTheDocument()
      expect(screen.queryByText(/Falha na carga/)).not.toBeInTheDocument()
    }, 15000)

    it('contador zera no sucesso: falha, andamento, 2 falhas e conclui', async () => {
      roteiro([[503, {}], [200, EM], 'rede', [500, {}], [200, { ...EM, status: 'sucesso', em_andamento: false }]])
      await disparar()
      expect(await screen.findByText(/Puxar amostra de Saude concluída \(sucesso\)/, {}, { timeout: 14000 })).toBeInTheDocument()
      expect(screen.queryByText(/Não foi possível acompanhar/)).not.toBeInTheDocument()
    }, 20000)

    it('3 falhas seguidas mostram aviso de acompanhamento, não falha da carga', async () => {
      roteiro(['rede', [502, {}], [500, {}]])
      await disparar()
      expect(await screen.findByText('Não foi possível acompanhar a amostra agora. Ela continua no servidor; atualize a página em instantes.', {}, { timeout: 9000 })).toBeInTheDocument()
      expect(screen.queryByText(/Falha na carga/)).not.toBeInTheDocument()
      expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    }, 15000)

    it('status falha vindo da API continua mostrando falha da carga', async () => {
      roteiro([[200, { ...EM, status: 'falha', em_andamento: false, mensagem: 'ouro abortada' }]])
      await disparar()
      expect(await screen.findByText(/Falha na carga de Saude: ouro abortada\./, {}, { timeout: 5000 })).toBeInTheDocument()
    }, 10000)
  })
})
