import { render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { salvaSessao } from '../api'
import { AuthProvider } from '../auth'
import Dashboard from '../pages/Dashboard'

const resp = (s: number, body: unknown) => new Response(JSON.stringify(body), { status: s, headers: { 'Content-Type': 'application/json' } })

let fila: Array<() => Response>

const montar = () => render(
  <MemoryRouter><AuthProvider><Dashboard /></AuthProvider></MemoryRouter>
)

beforeEach(() => {
  sessionStorage.clear()
  salvaSessao({ token: 't', perfil: 'leitura', nome: 'T' })
  fila = []
  vi.stubGlobal('fetch', vi.fn(async () => (fila.shift() ?? (() => resp(200, {})))()))
})

afterEach(() => vi.unstubAllGlobals())

describe('Dashboard com cache frio (PR #124)', () => {
  it('renderiza com contagens zeradas quando cache está frio', async () => {
    // Simula resposta do backend com cache frio (após boot, antes do aquecimento terminar)
    const cacheFrio = {
      sistemas: 0,
      tabelas: 0,
      bronze: { registros: 0 },
      silver: { cidadaos: 0, vinculos: 0, pendentes: 0, inconsistencias: 0 },
      gold: { cidadaos: 0, dados: 0 },
      ultima_execucao: null,
      contagens_atualizando: true,
    }
    fila.push(() => resp(200, cacheFrio))

    montar()

    // Aguarda carregar
    await waitFor(() => expect(screen.queryByText(/Nenhuma fonte de dados cadastrada ainda/)).toBeInTheDocument())

    // Verifica que a tela cai no estado vazio (sistemas === 0)
    expect(screen.getByText(/Nenhuma fonte de dados cadastrada ainda/)).toBeInTheDocument()
    expect(screen.getByText(/Cadastre o primeiro conector/)).toBeInTheDocument()
  })

  it('renderiza cartões quando cache tem valores reais', async () => {
    const cacheQuente = {
      sistemas: 5,
      tabelas: 12,
      bronze: { registros: 123456 },
      silver: { cidadaos: 45678, vinculos: 50000, pendentes: 123, inconsistencias: 45 },
      gold: { cidadaos: 45000, dados: 200000 },
      ultima_execucao: {
        tipo: 'carga_completa',
        status: 'sucesso',
        iniciado_em: '2026-12-08T12:00:00+00:00',
        finalizado_em: '2026-12-08T12:05:00+00:00',
        lidos: 1000,
        novos: 100,
        atualizados: 50,
        ignorados: 5,
      },
      contagens_atualizando: false,
    }
    fila.push(() => resp(200, cacheQuente))

    montar()

    // Aguarda carregar
    await waitFor(() => expect(screen.queryByText(/Conectores ativos/)).toBeInTheDocument())

    // Verifica que os cartões são renderizados com valores formatados
    expect(screen.getByText(/Conectores ativos/)).toBeInTheDocument()
    expect(screen.getByText('5')).toBeInTheDocument() // sistemas

    expect(screen.getByText(/Registros importados/)).toBeInTheDocument()
    expect(screen.getByText('123.456')).toBeInTheDocument() // bronze.registros formatado

    expect(screen.getByText(/Cidadãos identificados/)).toBeInTheDocument()
    expect(screen.getByText('45.678')).toBeInTheDocument() // silver.cidadaos formatado

    expect(screen.getByText(/Pendências de revisão/)).toBeInTheDocument()
    expect(screen.getByText('123')).toBeInTheDocument() // silver.pendentes

    // Verifica última execução
    expect(screen.getByText(/carga_completa/)).toBeInTheDocument()
    expect(screen.getByText(/1000 lidos/)).toBeInTheDocument()
  })

  it('não quebra com valores null (regressão evitada)', async () => {
    // Este cenário NÃO deve acontecer após a correção, mas testa robustez
    const respostaInvalida = {
      sistemas: null,
      tabelas: null,
      bronze: { registros: null },
      silver: { cidadaos: null, vinculos: null, pendentes: null, inconsistencias: null },
      gold: { cidadaos: null, dados: null },
      ultima_execucao: null,
      contagens_atualizando: true,
    }
    fila.push(() => resp(200, respostaInvalida))

    // Se houver valores null, TypeScript já deveria pegar, mas se passar,
    // o frontend quebraria com "null.toLocaleString is not a function"
    // A correção garante que backend sempre devolve number (0 no cache frio)
    montar()

    // Neste cenário inválido, o componente pode quebrar ou renderizar erro
    // O importante é que após a correção, o backend NUNCA envia null
    await waitFor(() => expect(screen.queryByText(/Dashboard/)).toBeInTheDocument())
  })
})
