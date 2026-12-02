import { KpiCartao } from './KpiCartao'
import type { KpiDado } from './tipos'

/** Texto único de k-anonimato nos prazos e no cartão simples (U-SEC-6). */
export const TEXTO_PRIVACIDADE = 'Oculto por privacidade'

type Simples = { rotulo: string; valor: string; nota?: string; ajuda?: string; suprimido?: boolean }
type Cheio = { k: KpiDado; ativo?: boolean; aoClicar?: () => void }

/** Cartão de KPI do design system (§2.4.1). Com `k`, é o cartão do shell; senão, valor já formatado da secretaria. */
export function KpiCard(props: Simples | Cheio) {
  if ('k' in props) return <KpiCartao k={props.k} ativo={props.ativo} aoClicar={props.aoClicar} />
  return (
    <article className="cartao sk-kpi ds-kpi" aria-label={props.rotulo}>
      <div className="sk-kpi-cab">
        <span className="cartao-rotulo">{props.rotulo}</span>
        {props.ajuda && <span className="sk-ajuda" tabIndex={0} role="note" aria-label={`Como é calculado: ${props.ajuda}`} title={props.ajuda}>?</span>}
      </div>
      {props.suprimido ? <p className="sk-privacidade">{TEXTO_PRIVACIDADE}</p> : <p className="sk-valor">{props.valor}</p>}
      {props.nota && !props.suprimido && <p className="kpi-nota">{props.nota}</p>}
    </article>
  )
}
