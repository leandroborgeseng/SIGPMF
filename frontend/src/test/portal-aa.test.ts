import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'

const aqui = dirname(fileURLToPath(import.meta.url))
const portal = readFileSync(resolve(aqui, '../portal-cidadao.css'), 'utf8')
const tokens = readFileSync(resolve(aqui, '../design/tokens.css'), 'utf8')

/** Tira comentários e a exceção documentada de SVG inline (U-SDS-1). */
function cssParaVarredura(css: string) {
  return css
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/url\(\s*(['"])data:image\/svg\+xml[\s\S]*?\1\s*\)/g, 'url()')
    .replace(/url\(\s*data:image\/svg\+xml[^)]*\)/g, 'url()')
}

function hexNoPortal() {
  return cssParaVarredura(portal).match(/#[0-9a-fA-F]{3,8}\b/g) ?? []
}

function tamanhosMinimos(css: string) {
  const mins: Record<string, number> = {}
  const sem = css.replace(/\/\*[\s\S]*?\*\//g, '')
  for (const m of sem.matchAll(/(--fs-[a-z0-9-]+)\s*:\s*(\d+(?:\.\d+)?)px/gi)) {
    const n = Number(m[2])
    mins[m[1]] = Math.min(mins[m[1]] ?? n, n)
  }
  return mins
}

function blocosMedia(css: string) {
  const out: { query: string; body: string }[] = []
  const re = /@media\b([^{]+)\{/g
  let m: RegExpExecArray | null
  while ((m = re.exec(css))) {
    let i = re.lastIndex
    let depth = 1
    while (i < css.length && depth) {
      if (css[i] === '{') depth++
      else if (css[i] === '}') depth--
      i++
    }
    out.push({ query: m[1], body: css.slice(re.lastIndex, i - 1) })
  }
  return out
}

function regra(seletor: string) {
  const re = new RegExp(seletor.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + '\\s*\\{([^}]*)\\}')
  const m = portal.match(re)
  expect(m, `seletor ausente: ${seletor}`).toBeTruthy()
  return m![1]
}

function luminancia(hex: string) {
  const n = hex.replace('#', '')
  const canal = (i: number) => {
    const c = parseInt(n.slice(i, i + 2), 16) / 255
    return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4
  }
  return 0.2126 * canal(0) + 0.7152 * canal(2) + 0.0722 * canal(4)
}

function contraste(a: string, b: string) {
  const [l1, l2] = [luminancia(a), luminancia(b)].sort((x, y) => y - x)
  return (l1 + 0.05) / (l2 + 0.05)
}

function mapaTokens() {
  const map: Record<string, string> = {}
  for (const m of tokens.replace(/\/\*[\s\S]*?\*\//g, '').matchAll(/(--[a-z0-9-]+)\s*:\s*([^;]+)/gi)) {
    map[m[1]] = m[2].trim()
  }
  return map
}

function hexDe(nome: string, map: Record<string, string>) {
  let v = map[nome]
  const visto = new Set<string>()
  while (v?.startsWith('var(') && !visto.has(v)) {
    visto.add(v)
    const ref = v.match(/var\(\s*(--[a-z0-9-]+)\s*\)/i)?.[1]
    if (!ref) break
    v = map[ref]
  }
  const hex = v?.match(/#[0-9a-fA-F]{6}/)?.[0]
  expect(hex, nome).toBeTruthy()
  return hex!
}

describe('portal AA — contrato do CSS (A-01, A-02, A-20, U-SDS)', () => {
  it('U-SDS-1 / A-02: nenhum hex em portal-cidadao.css (SVG inline seria a exceção)', () => {
    expect(hexNoPortal()).toEqual([])
  })

  it('U-SDS-4 / A-01: nenhuma fonte abaixo de 12px; corpo do portal é --fs-body ≥ 14', () => {
    const mins = tamanhosMinimos(tokens)
    expect(mins['--fs-micro']).toBeGreaterThanOrEqual(12)
    expect(mins['--fs-body']).toBeGreaterThanOrEqual(14)
    const sem = cssParaVarredura(portal)
    for (const m of sem.matchAll(/(?:^|[\s;{}])font-size\s*:\s*([^;]+)/g)) {
      const valor = m[1]
      const px = valor.match(/(\d+(?:\.\d+)?)px/)
      if (px) expect(Number(px[1]), valor).toBeGreaterThanOrEqual(12)
      for (const ref of valor.matchAll(/var\(\s*(--fs-[a-z0-9-]+)\s*\)/g)) {
        expect(mins[ref[1]], ref[1]).toBeGreaterThanOrEqual(12)
      }
    }
    for (const m of sem.matchAll(/(?:^|[\s;{}])font\s*:\s*([^;]+)/g)) {
      for (const px of m[1].matchAll(/(\d+(?:\.\d+)?)px/g)) {
        expect(Number(px[1]), m[1]).toBeGreaterThanOrEqual(12)
      }
    }
    expect(regra('.pc-portal')).toContain('font-size: var(--fs-body)')
    const mobile = blocosMedia(portal).find((b) => /max-width:\s*600px/.test(b.query))
    expect(mobile).toBeTruthy()
    expect(mobile!.body).not.toMatch(/font-size:\s*var\(--fs-micro\)/)
    expect(mobile!.body).not.toMatch(/font-size:\s*var\(--fs-small\)/)
    expect(mobile!.body).not.toMatch(/--fs-body:\s*(?:[0-9]|1[0-3])px/)
  })

  it('A-01: texto secundário usa --ink-2 ou --muted, nunca --ink-3/--ink-4', () => {
    expect(portal).toContain('color: var(--ink-2)')
    expect(portal).toContain('color: var(--muted)')
    expect(portal).not.toMatch(/color:\s*var\(--ink-[34]\)/)
    expect(regra('.pc-boasvindas > p,\n.pc-titulo p,\n.pc-login > p')).toContain('color: var(--ink-2)')
  })

  it('A-20: --ok-ink e --warn-ink são os do GestOP e o portal os usa', () => {
    expect(tokens).toMatch(/--ok-ink:\s*#11703B/i)
    expect(tokens).toMatch(/--warn-ink:\s*#8F5207/i)
    expect(regra('.pc-status.pago')).toContain('color: var(--ok-ink)')
    expect(regra('.pc-status.a_vencer')).toContain('color: var(--warn-ink)')
  })

  it('U-SDS-3: foco visível de 2px na marca, com contraste ≥ 3:1 sobre canvas e superfície', () => {
    const foco = regra('.pc-portal :focus-visible')
    expect(foco).toMatch(/outline:\s*2px\s+solid\s+var\(--brand\)/)
    expect(foco).toMatch(/outline-offset:\s*2px/)
    expect(portal).not.toMatch(/outline:\s*none/)
    const map = mapaTokens()
    const brand = hexDe('--brand', map)
    expect(contraste(brand, hexDe('--surface', map))).toBeGreaterThanOrEqual(3)
    expect(contraste(brand, hexDe('--canvas', map))).toBeGreaterThanOrEqual(3)
  })

  it('U-SDS-5: cada status tem texto no DOM e uma forma além da cor', () => {
    expect(regra('.pc-status.vencido')).toContain('var(--danger-ink)')
    expect(regra('.pc-status.vencido::before')).toContain('border-bottom')
    expect(regra('.pc-status.a_vencer::before')).toContain('linear-gradient')
    expect(regra('.pc-status.pago')).toContain('var(--ok-ink)')
    expect(regra('.pc-status::before')).toContain('border-radius')
  })

  it('U-SDS-6: marca e IBM Plex vêm dos tokens e o portal referencia os dois', () => {
    expect(tokens).toMatch(/--brand:\s*#0066CC/i)
    expect(tokens).toContain('IBM Plex Sans')
    expect(tokens).toContain('IBM Plex Mono')
    expect(regra('.pc-portal')).toContain('font-family: var(--font-sans)')
    expect(regra('.pc-portal :focus-visible')).toContain('var(--brand)')
    expect(regra('.pc-resumo strong,\n.pc-valor strong')).toContain('var(--font-mono)')
  })

  it('U-SDS-7: só os breakpoints 600, 900 e 1200', () => {
    const blocos = blocosMedia(portal)
    expect(blocos.length).toBeGreaterThan(0)
    for (const b of blocos) {
      const larguras = [...b.query.matchAll(/(\d+(?:\.\d+)?)px/g)].map((m) => Number(m[1]))
      if (/prefers-/.test(b.query) && larguras.length === 0) continue
      expect(larguras, b.query).not.toEqual([])
      for (const w of larguras) expect([600, 900, 1200]).toContain(w)
    }
  })

  it('pares de cor do portal passam AA (4,5:1) e o foco passa 3:1', () => {
    const map = mapaTokens()
    const pares: [string, string, number][] = [
      ['--ink', '--canvas', 4.5],
      ['--ink-2', '--canvas', 4.5],
      ['--muted', '--canvas', 4.5],
      ['--ok-ink', '--ok-bg', 4.5],
      ['--warn-ink', '--warn-bg', 4.5],
      ['--danger-ink', '--danger-bg', 4.5],
      ['--brand', '--surface', 4.5],
      ['--surface', '--brand', 4.5],
      ['--brand-hover', '--brand-soft', 4.5],
      ['--info-ink', '--info-bg', 4.5],
    ]
    for (const [fg, bg, min] of pares) {
      expect(contraste(hexDe(fg, map), hexDe(bg, map)), `${fg} sobre ${bg}`).toBeGreaterThanOrEqual(min)
    }
  })
})
