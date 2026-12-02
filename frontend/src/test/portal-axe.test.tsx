import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import axe from 'axe-core'
import PortalCidadao from '../pages/PortalCidadao'

const aqui = dirname(fileURLToPath(import.meta.url))

function semMedia(css: string) {
  let out = ''
  let i = 0
  while (i < css.length) {
    if (css.startsWith('@media', i)) {
      const open = css.indexOf('{', i)
      let depth = 1
      let j = open + 1
      while (j < css.length && depth) {
        if (css[j] === '{') depth++
        else if (css[j] === '}') depth--
        j++
      }
      i = j
    } else {
      out += css[i]
      i++
    }
  }
  return out
}

/** jsdom devolve var(--token) sem resolver. O axe só mede contraste com cor concreta. */
function cssComTokensResolvidos(portalCss: string, tokensCss: string) {
  const map: Record<string, string> = {}
  for (const m of semMedia(tokensCss).replace(/\/\*[\s\S]*?\*\//g, '').matchAll(/(--[a-z0-9-]+)\s*:\s*([^;]+)/g)) {
    map[m[1]] = m[2].trim()
  }
  const valor = (nome: string, visto = new Set<string>()): string => {
    const v = map[nome]
    if (!v || visto.has(nome)) return `var(${nome})`
    visto.add(nome)
    return v.replace(/var\(\s*(--[a-z0-9-]+)\s*\)/g, (_, n: string) => valor(n, visto))
  }
  const resolvido = portalCss.replace(/var\(\s*(--[a-z0-9-]+)\s*\)/g, (_, n: string) => valor(n))
  return `html, body { background-color: ${valor('--canvas')}; color: ${valor('--ink')}; }\n${resolvido}`
}

/** jsdom não injeta o CSS do Vite. O axe precisa da folha real para medir contraste. */
function injetaCss() {
  if (document.head.querySelector('style[data-portal="portal"]')) return
  const tokensCss = readFileSync(resolve(aqui, '../design/tokens.css'), 'utf8')
  const portalCss = readFileSync(resolve(aqui, '../portal-cidadao.css'), 'utf8')
  const tokens = document.createElement('style')
  tokens.dataset.portal = 'tokens'
  tokens.textContent = tokensCss
  const portal = document.createElement('style')
  portal.dataset.portal = 'portal'
  portal.textContent = cssComTokensResolvidos(portalCss, tokensCss)
  document.head.append(tokens, portal)
}

/** U-SDS-2 no portal. "Visualizar como" ainda não existe nesta base (U-VIS é outra etapa). */
const REGRAS = ['color-contrast', 'label', 'button-name']

const contaZZ = {
  nome: 'Maria ZZTESTE',
  cpf: '***.***.***-**',
  nascimento: '1985-05-12',
  atualizado_em: '2026-11-20',
  csrf: 'csrf-zzteste',
  expira_em: new Date(Date.now() + 15 * 60 * 1000).toISOString(),
  modo_teste: true,
  cadastro: [{ campo: 'endereco', valor: 'Rua ZZTESTE, 100 · Franca/SP', fonte: 'Cadastro ZZTESTE', atualizado_em: '2026-11-20' }],
  imoveis: [{ id: 'zz-imovel', inscricao: 'ZZTESTE-001', descricao: 'Imóvel ZZTESTE' }],
  lancamentos: [
    { id: 'zz-1', tributo: 'IPTU', exercicio: 2026, parcela: 10, imovel: 'zz-imovel', vencimento: '2026-10-15', valor: 182.4, situacao: 'vencido' as const },
    { id: 'zz-2', tributo: 'IPTU', exercicio: 2026, parcela: 11, imovel: 'zz-imovel', vencimento: '2026-12-15', valor: 182.4, situacao: 'a_vencer' as const },
  ],
  totais: { em_aberto: 364.8, vencido: 182.4 },
  aviso_valores: 'Valores fictícios ZZTESTE. Nenhuma cobrança real.',
}

beforeEach(() => {
  vi.stubGlobal('scrollTo', vi.fn())
  HTMLElement.prototype.scrollIntoView = vi.fn()
  if (typeof window.DOMPoint !== 'function') {
    window.DOMPoint = class DOMPoint {
      x: number; y: number; z: number; w: number
      constructor(x = 0, y = 0, z = 0, w = 1) { this.x = x; this.y = y; this.z = z; this.w = w }
    } as unknown as typeof DOMPoint
  }
  const estiloNativo = window.getComputedStyle.bind(window)
  const fundoImagem = (valor: string) => (!valor || valor === 'initial' || valor === 'unset' ? 'none' : valor)
  // jsdom deixa várias propriedades computadas vazias. O axe trata opacity "" como NaN
  // e text-shadow "" como sombra inválida, então o contraste sai #0NaN.
  const padrao = (nome: string, valor: string) => {
    if (nome === 'opacity') return valor === '' ? '1' : valor
    if (nome === 'mix-blend-mode' || nome === 'background-blend-mode') return valor === '' ? 'normal' : valor
    if (nome === 'text-shadow' || nome === 'background-image') return fundoImagem(valor)
    return valor
  }
  window.getComputedStyle = ((elt: Element, pseudo?: string | null) => {
    const estilo = estiloNativo(elt)
    return new Proxy(estilo, {
      get(alvo, prop, recv) {
        if (prop === 'getPropertyValue') {
          return (nome: string) => {
            if (pseudo && (nome === 'content' || nome === 'display')) return 'none'
            return padrao(nome, alvo.getPropertyValue(nome))
          }
        }
        if (prop === 'backgroundImage') return fundoImagem(alvo.backgroundImage)
        if (prop === 'opacity') return alvo.opacity === '' ? '1' : alvo.opacity
        if (pseudo && prop === 'content') return 'none'
        const valor = Reflect.get(alvo, prop, recv)
        return typeof valor === 'function' ? valor.bind(alvo) : valor
      },
    })
  }) as typeof window.getComputedStyle
  // axe mede ligadura de ícone num canvas; jsdom não implementa getContext.
  HTMLCanvasElement.prototype.getContext = function getContext(this: HTMLCanvasElement) {
    const contexto = {
      font: '',
      textAlign: 'left',
      textBaseline: 'top',
      measureText: (texto: string) => ({ width: Math.max(String(texto).length, 1) * 20 }),
      fillText() {},
      clearRect() {},
      getImageData: () => ({ data: new Uint8ClampedArray([0, 0, 0, 255]) }),
    }
    Object.defineProperty(contexto, 'canvas', { get: () => this })
    return contexto as unknown as CanvasRenderingContext2D
  } as unknown as typeof HTMLCanvasElement.prototype.getContext
  // Sem layout, o axe não mede contraste. Cada elemento fica numa célula própria
  // para o fundo não ser marcado como sobreposto.
  const caixas = new WeakMap<Element, DOMRect>()
  let ordem = 0
  const vazio = () => ({ x: 0, y: 0, top: 0, left: 0, right: 0, bottom: 0, width: 0, height: 0, toJSON() { return this } }) as DOMRect
  const oculto = (el: Element) => {
    const estilo = getComputedStyle(el)
    return estilo.display === 'none' || estilo.visibility === 'hidden'
  }
  const caixaDe = (el: Element) => {
    if (oculto(el)) return vazio()
    let caixa = caixas.get(el)
    if (!caixa) {
      const coluna = ordem % 6
      const linha = Math.floor(ordem / 6)
      ordem += 1
      const left = 16 + coluna * 160
      const top = 16 + linha * 48
      caixa = { x: left, y: top, top, left, right: left + 140, bottom: top + 32, width: 140, height: 32, toJSON() { return this } } as DOMRect
      caixas.set(el, caixa)
    }
    return caixa
  }
  Element.prototype.getClientRects = function () {
    return (oculto(this) ? [] : [caixaDe(this)]) as unknown as DOMRectList
  }
  Element.prototype.getBoundingClientRect = function () { return caixaDe(this) }
  const caixaDoRange = (range: Range) => {
    const no = range.startContainer
    const el = no?.nodeType === Node.TEXT_NODE ? no.parentElement : no as Element | null
    return el ? caixaDe(el) : vazio()
  }
  Range.prototype.getClientRects = function () { return [caixaDoRange(this)] as unknown as DOMRectList }
  Range.prototype.getBoundingClientRect = function () { return caixaDoRange(this) }
  document.elementsFromPoint = (x, y) => {
    const hits = [...document.querySelectorAll('body *')].filter((el) => {
      if (oculto(el)) return false
      const c = caixaDe(el)
      return x >= c.left && x <= c.right && y >= c.top && y <= c.bottom
    })
    return [...hits.reverse(), document.body, document.documentElement]
  }
  document.elementFromPoint = (x, y) => document.elementsFromPoint(x, y)[0] ?? null
  injetaCss()
})
afterEach(() => { cleanup(); vi.unstubAllGlobals() })

function mock(logado: boolean) {
  vi.stubGlobal('fetch', vi.fn(async (path: string) => {
    if (String(path).endsWith('/config')) return { ok: true, json: async () => ({ identificacao_disponivel: false, emissao_disponivel: false }) }
    if (logado && String(path).endsWith('/me')) return { ok: true, json: async () => contaZZ }
    return { ok: false, status: 401, json: async () => ({ detail: 'Entre novamente.' }) }
  }))
}

async function semEssasViolacoes(el: HTMLElement) {
  const r = await axe.run(el, { runOnly: { type: 'rule', values: REGRAS } })
  const msgs = r.violations.map((v) => `${v.id}: ${v.help} — ${v.nodes.map((n) => `${n.html} ${JSON.stringify(n.any?.[0]?.data ?? n.none?.[0]?.data)}`).slice(0, 4).join(' | ')}`)
  expect(msgs, msgs.join('\n')).toEqual([])
  const contraste = r.passes.find((p) => p.id === 'color-contrast')
  const incompletos = r.incomplete.filter((i) => i.id === 'color-contrast')
  const detalhe = incompletos.flatMap((i) => i.nodes.slice(0, 2).map((n) => `${n.html} :: ${n.failureSummary}`)).join('\n')
  expect(contraste?.nodes.length ?? 0, `color-contrast não avaliou nenhum nó (${incompletos.reduce((s, i) => s + i.nodes.length, 0)} incompletos).\n${detalhe}`).toBeGreaterThan(0)
}

describe('portal AA — axe (U-SDS-2)', () => {
  it('entrada: 0 violações de color-contrast, label e button-name', async () => {
    mock(false)
    const { container } = render(<MemoryRouter><PortalCidadao /></MemoryRouter>)
    expect(await screen.findByRole('heading', { name: /A cidade mais perto/ })).toBeVisible()
    expect(screen.getByLabelText('CPF')).toBeVisible()
    await semEssasViolacoes(container)
  })

  it('home logada (ZZTESTE): 0 violações e status vencido tem texto além da cor', async () => {
    mock(true)
    const { container } = render(<MemoryRouter><PortalCidadao /></MemoryRouter>)
    expect(await screen.findByRole('heading', { name: 'Olá, Maria.' })).toBeVisible()
    expect(screen.getByText('Vencido')).toBeVisible()
    expect(screen.getByText('A vencer')).toBeVisible()
    expect(screen.getAllByText(/ZZTESTE/).length).toBeGreaterThan(0)
    const nota = container.querySelector('.pc-nota') as HTMLElement
    const cor = getComputedStyle(nota).color.replace(/\s/g, '')
    expect(cor === 'rgb(54,70,91)' || cor.toLowerCase() === '#36465b', cor).toBe(true)
    await waitFor(() => expect(screen.getByText(/Modo de teste/)).toBeVisible())
    await semEssasViolacoes(container)
  })
})
