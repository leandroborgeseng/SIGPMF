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
  vi.useFakeTimers()
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

describe('Dashboard com cache frio (PR #124 - correção final)', () => {
  it('mostra carregamento (não estado vazio) quando cache está frio, depois busca de novo e mostra valores', async () => {
    // Primeira resposta: cache frio (sistemas=0, contagens_atualizando=true)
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

    // Segunda resposta: cache pronto (valores reais)
    const cacheQuente = {
      sistemas: 5,
      tabelas: 12,
      bronze: { registros: 123456 },
      silver: { cidadaos: 45678, vinculos: 50000, pendentes: 123, inconsistencias: 45 },
      gold: { cidadaos: 45000, dados: 200000 },
      ultima_execucao: null,
      contagens_atualizando: false,
    }
    fila.push(() => resp(200, cacheQuente))

    montar()

    // Primeira renderização: deve mostrar esqueleto (carregamento), NÃO estado vazio
    await waitFor(() => expect(screen.queryByText(/Dashboard/)).toBeInTheDocument())

    // Verifica que NÃO aparece o estado vazio
    expect(screen.queryByText(/Nenhuma fonte de dados cadastrada ainda/)).not.toBeInTheDocument()
    expect(screen.queryByText(/Cadastre o primeiro conector/)).not.toBeInTheDocument()

    // Avança o tempo para disparar o polling (3 segundos)
    await vi.advanceTimersByTimeAsync(3000)

    // Segunda renderização: deve mostrar os cartões com valores reais
    await waitFor(() => expect(screen.queryByText(/Conectores ativos/)).toBeInTheDocument())

    expect(screen.getByText('5')).toBeInTheDocument() // sistemas
    expect(screen.getByText('123.456')).toBeInTheDocument() // bronze.registros
    expect(screen.getByText('45.678')).toBeInTheDocument() // silver.cidadaos
  })

  it('mostra estado vazio quando sistemas === 0 de verdade (não cache frio)', async () => {
    // Sistema realmente vazio (sem contagens_atualizando ou false)
    const sistemaVazio = {
      sistemas: 0,
      tabelas: 0,
      bronze: { registros: 0 },
      silver: { cidadaos: 0, vinculos: 0, pendentes: 0, inconsistencias: 0 },
      gold: { cidadaos: 0, dados: 0 },
      ultima_execucao: null,
      contagens_atualizando: false,
    }
    fila.push(() => resp(200, sistemaVazio))

    montar()

    // Aguarda carregar
    await waitFor(() => expect(screen.queryByText(/Nenhuma fonte de dados cadastrada ainda/)).toBeInTheDocument())

    // Verifica que a tela mostra o estado vazio de verdade
    expect(screen.getByText(/Nenhuma fonte de dados cadastrada ainda/)).toBeInTheDocument()
    expect(screen.getByText(/Cadastre o primeiro conector/)).toBeInTheDocument()

    // Verifica que NÃO mostra cartões
    expect(screen.queryByText(/Conectores ativos/)).not.toBeInTheDocument()
  })

  it('renderiza cartões quando cache tem valores reais desde o início', async () => {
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
    expect(screen.getByText('5')).toBeInTheDocument()
    expect(screen.getByText('123.456')).toBeInTheDocument()
    expect(screen.getByText('45.678')).toBeInTheDocument()
    expect(screen.getByText('123')).toBeInTheDocument()

    // Verifica última execução
    expect(screen.getByText(/carga_completa/)).toBeInTheDocument()
    expect(screen.getByText(/1000 lidos/)).toBeInTheDocument()

    // Verifica que NÃO mostra estado vazio
    expect(screen.queryByText(/Nenhuma fonte de dados cadastrada ainda/)).not.toBeInTheDocument()
  })

  it('para de buscar depois de MAX_TENTATIVAS', async () => {
    // Sempre devolve cache frio
    for (let i = 0; i < 15; i++) {
      fila.push(() => resp(200, {
        sistemas: 0, tabelas: 0, bronze: { registros: 0 },
        silver: { cidadaos: 0, vinculos: 0, pendentes: 0, inconsistencias: 0 },
        gold: { cidadaos: 0, dados: 0 }, ultima_execucao: null,
        contagens_atualizando: true,
      }))
    }

    montar()

    // Aguarda primeira renderização
    await waitFor(() => expect(screen.queryByText(/Dashboard/)).toBeInTheDocument())

    // Avança o tempo 10 vezes (MAX_TENTATIVAS)
    for (let i = 0; i < 10; i++) {
      await vi.advanceTimersByTimeAsync(3000)
    }

    // Avança mais tempo, não deve buscar mais
    await vi.advanceTimersByTimeAsync(10000)

    // Deve ter feito no máximo 11 requisições (1 inicial + 10 tentativas)
    expect(fila.length).toBeGreaterThanOrEqual(4) // Pelo menos algumas requisições não foram feitas
  })
})
