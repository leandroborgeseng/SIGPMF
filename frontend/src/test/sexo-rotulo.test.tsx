import { cleanup, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { salvaSessao, type Sessao } from '../api'
import { AuthProvider } from '../auth'
import Simulador from '../pages/Simulador'
import VisualizarComo from '../pages/VisualizarComo'
import { textoSexo } from '../sexoRotulo'

const ficha = {
  cidadao_id: 'zz-cid', nome: 'ZZTESTE Pessoa', cpf: '***.***.***-**', cns: null, ve_cadastro: true, sistemas: ['ZZTESTE'], enderecos: [],
  dados: [
    { dominio: 'identificacao', campo: 'sexo', valor: '1', rotulo: 'Masculino', fonte: 'ZZTESTE', atualizado_em: null },
    { dominio: 'identificacao', campo: 'nome', valor: 'ZZTESTE Pessoa', fonte: 'ZZTESTE', atualizado_em: null },
  ],
}
const vazio = {
  '/fontes': { carregadas: { vacinas: true, consultas: true, agendamentos: true, imoveis: true, lancamentos: true, dividas: true, empresas: true, educacao: true, cemiterio: true }, nao_integradas: [] },
  '/tributario': { totais: { imoveis: 0, em_aberto: 0, parcelas_em_aberto: 0, vencido: 0, parcelas_vencidas: 0, divida_ativa: 0, inscricoes_divida: 0, protestada: false, lancamentos: 0 }, imoveis: [], lancamentos: [], dividas: [], empresas: [] },
  '/saude': { totais: { atendimentos: 0, vacinas: 0 }, proximos: [], atendimentos: [], vacinas: [] },
  '/educacao': { alunos: [] },
  '/cemiterio': { titular: [], autorizado: [], leilao: [], sepultamento: [] },
  '/linha-do-tempo': { eventos: [] },
  '/genealogia': { estado: 'vazio', pessoas: [] },
}

function mockFicha(corpo: unknown = ficha) {
  vi.stubGlobal('fetch', vi.fn(async (u: string) => {
    const k = Object.keys(vazio).find((x) => u.includes(x))
    return new Response(JSON.stringify(k ? vazio[k as keyof typeof vazio] : corpo), { status: 200, headers: { 'Content-Type': 'application/json' } })
  }))
}

beforeEach(() => { sessionStorage.clear(); vi.stubGlobal('scrollTo', vi.fn()); HTMLElement.prototype.scrollIntoView = vi.fn() })
afterEach(() => { cleanup(); vi.unstubAllGlobals() })

describe('textoSexo', () => {
  it('mostra o rótulo recebido e, sem ele, Não informado', () => {
    expect(textoSexo('Masculino')).toBe('Masculino')
    expect(textoSexo('  Feminino  ')).toBe('Feminino')
    expect(textoSexo('')).toBe('Não informado')
    expect(textoSexo(null)).toBe('Não informado')
    expect(textoSexo(undefined)).toBe('Não informado')
  })
})

describe('ficha da consulta interna', () => {
  it('mostra o rótulo e não o código', async () => {
    mockFicha()
    salvaSessao({ token: 't', perfil: 'leitura', nome: 'ZZTESTE' })
    render(<MemoryRouter initialEntries={['/simulador?cid=zz-cid']}><AuthProvider><Simulador /></AuthProvider></MemoryRouter>)
    const sexo = (await screen.findByText('Sexo')).closest('div')
    expect(sexo).toHaveTextContent('Masculino')
    expect(sexo).not.toHaveTextContent('1')
  })

  it('código desconhecido sem rótulo vira Não informado', async () => {
    mockFicha({ ...ficha, dados: [{ dominio: 'identificacao', campo: 'sexo', valor: 'M', fonte: 'ZZTESTE', atualizado_em: null }] })
    salvaSessao({ token: 't', perfil: 'leitura', nome: 'ZZTESTE' })
    render(<MemoryRouter initialEntries={['/simulador?cid=zz-cid']}><AuthProvider><Simulador /></AuthProvider></MemoryRouter>)
    const sexo = (await screen.findByText('Sexo')).closest('div')
    expect(sexo).toHaveTextContent('Não informado')
    expect(sexo).not.toHaveTextContent('M')
  })
})

describe('visualizar como', () => {
  it('mostra o rótulo na ficha do portal', async () => {
    const conta = {
      nome: 'ZZTESTE MARIA', cpf: '***.***.***-**', nascimento: '1985-05-12', atualizado_em: null, cadastro: [],
      imoveis: [], lancamentos: [], totais: { em_aberto: 0, vencido: 0 }, aviso_valores: 'ZZTESTE', csrf: '', expira_em: null, modo_visualizacao: true,
    }
    const cadastro = {
      nome_mae: { valor: 'Mae ZZTESTE', fonte: 'ZZTESTE', atualizado_em: null },
      nome_pai: { valor: null, fonte: null, atualizado_em: null },
      sexo: { valor: '2', fonte: 'ZZTESTE', atualizado_em: null },
      sexo_rotulo: 'Feminino',
      cns: null,
      enderecos: [],
    }
    vi.stubGlobal('fetch', vi.fn(async (path: string, options?: RequestInit) => {
      const url = String(path)
      if (url.includes('/telas')) return new Response(JSON.stringify({ ok: true }), { status: 200, headers: { 'Content-Type': 'application/json' } })
      if (options?.method === 'POST') return new Response(JSON.stringify(conta), { status: 200, headers: { 'Content-Type': 'application/json' } })
      const areas: Record<string, unknown> = {
        '/cadastro': cadastro,
        '/tributario': { totais: { imoveis: 0, em_aberto: 0, divida_ativa: 0, inscricoes_divida: 0, lancamentos: 0 }, imoveis: [], lancamentos: [], dividas: [], empresas: [] },
        '/saude': { vacinas: [], atendimentos: [], proximos: [] },
        '/educacao': { matriculas: [] },
        '/cemiterio': { titular: [], autorizado: [], leilao: [], sepultamento: [] },
        '/genealogia': { estado: 'vazio', parentes: [] },
        '/linha-do-tempo': { eventos: [] },
        '/fontes': { carregadas: {} },
      }
      const k = Object.keys(areas).find((x) => url.includes(x))
      return new Response(JSON.stringify(k ? areas[k] : {}), { status: 200, headers: { 'Content-Type': 'application/json' } })
    }))
    const sessao: Sessao = { token: 'tok-servidor', perfil: 'admin', nome: 'Servidor ZZTESTE', permissoes: ['portal.visualizar_como'] }
    salvaSessao(sessao)
    sessionStorage.setItem('sigpmf_visualizar_como', JSON.stringify({ cid: 'zz-cid', motivo: 'ZZTESTE atendimento no balcao' }))
    render(<MemoryRouter initialEntries={['/cidadao/visualizar/zz-cid']}><AuthProvider><Routes>
      <Route path="/cidadao/visualizar/:cid" element={<VisualizarComo />} />
    </Routes></AuthProvider></MemoryRouter>)
    await userEvent.click((await screen.findAllByRole('button', { name: /Minha ficha/ }))[0])
    const sexo = (await screen.findByText('Sexo')).closest('div')
    expect(sexo).toHaveTextContent('Feminino')
    expect(sexo).not.toHaveTextContent('2')
  })
})
