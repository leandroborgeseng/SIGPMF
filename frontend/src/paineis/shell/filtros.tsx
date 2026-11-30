import { useEffect, useState, type ReactNode } from 'react'
import { useSearchParams } from 'react-router-dom'

const ALVO = { minHeight: 44, minWidth: 44 } as const

/** 375 px cabe em sm (600). Sem matchMedia (teste sem viewport) o painel fica no modo desktop. */
export function useEstreito(): boolean {
  const [v, setV] = useState(() => combina())
  useEffect(() => {
    const mq = window.matchMedia?.('(max-width: 599px)')
    if (!mq) return
    const fn = () => setV(mq.matches)
    fn()
    mq.addEventListener?.('change', fn)
    return () => mq.removeEventListener?.('change', fn)
  }, [])
  return v
}

function combina(): boolean {
  try {
    return !!window.matchMedia?.('(max-width: 599px)').matches
  } catch {
    return false
  }
}

export type AltFiltro = Record<string, string | number | string[] | null | undefined>

/** Filtros na URL. No celular o rascunho só grava ao Aplicar (U-SEC-5, U-SEC-7). */
export function useFiltrosPainel() {
  const [sp, setSp] = useSearchParams()
  const estreito = useEstreito()
  const [aberto, setAberto] = useState(false)
  const [rascunho, setRascunho] = useState<URLSearchParams | null>(null)
  const emRascunho = estreito && aberto && rascunho != null
  const vigente = emRascunho && rascunho ? rascunho : sp
  const aplica = (base: URLSearchParams, alt: AltFiltro) => {
    const n = new URLSearchParams(base)
    for (const [k, v] of Object.entries(alt)) {
      n.delete(k)
      if (Array.isArray(v)) v.forEach((x) => n.append(k, x))
      else if (v != null && v !== '') n.set(k, String(v))
    }
    return n
  }
  const muda = (alt: AltFiltro, opts?: { imediato?: boolean }) => {
    if (estreito && aberto && !opts?.imediato) setRascunho((r) => aplica(r ?? sp, alt))
    else setSp((prev) => aplica(prev, alt))
  }
  const abrir = () => { setRascunho(new URLSearchParams(sp)); setAberto(true) }
  const aplicar = () => {
    if (rascunho) setSp(new URLSearchParams(rascunho))
    setAberto(false)
    setRascunho(null)
  }
  const ler = (k: string) => vigente.get(k)
  const nAtivos = [...sp.keys()].filter((k) => k !== 'kpi').length
  return { sp, setSp, estreito, aberto, abrir, aplicar, muda, ler, nAtivos }
}

/** No 375 os filtros vão para a folha inferior; no desktop ficam na barra. */
export function FiltrosPainel({ children, nAtivos, estreito, aberto, onAbrir, onAplicar, rotulo = 'Filtros do painel' }: {
  children: ReactNode; nAtivos: number; estreito: boolean; aberto: boolean; onAbrir: () => void; onAplicar: () => void; rotulo?: string
}) {
  if (!estreito) return <div className="sk-filtros" role="group" aria-label={rotulo}>{children}</div>
  return (
    <div className="sk-filtros-mobile">
      <button type="button" className="btn sk-alvo" style={ALVO} onClick={onAbrir} aria-expanded={aberto}>Filtros ({nAtivos})</button>
      {aberto && (
        <div className="sk-folha" role="dialog" aria-modal="true" aria-label={rotulo}>
          <div className="sk-folha-corpo">{children}</div>
          <button type="button" className="btn sk-alvo" style={ALVO} onClick={onAplicar}>Aplicar</button>
        </div>
      )}
    </div>
  )
}

/** Nome da secretaria, sem select: o escopo tem uma só (U-SEC-2). */
export function SecretariaTravada({ nome }: { nome: string }) {
  return (
    <p className="sk-sec-travada" data-testid="secretaria-travada">
      <span id="rot-sec-travada">Secretaria</span>
      <strong aria-labelledby="rot-sec-travada">{nome}</strong>
      <span className="sr-only">Filtro travado no seu escopo</span>
    </p>
  )
}
