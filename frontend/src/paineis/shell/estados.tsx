import type { ReactNode } from 'react'
import { EstadoVazio } from '../../design/EstadoVazio'

const ALVO = { minHeight: 44, minWidth: 44 } as const

/** §2.4.6 — gestão sem carga. Admin pode receber a ação "Ver cargas". */
export function EstadoSemFonte({ acao }: { acao?: ReactNode }) {
  return (
    <EstadoVazio
      titulo="Ainda não há dados desta área."
      texto="Assim que a base da Secretaria for carregada, os indicadores aparecem aqui."
      acao={acao}
    />
  )
}

/** §2.4.6 — competência vazia, com a última que tem carga. */
export function EstadoCompetencia({ rotulo, ultima, onVer }: { rotulo: string; ultima?: string | null; onVer?: () => void }) {
  return (
    <EstadoVazio
      titulo={`Sem dados para ${rotulo}.`}
      texto="A competência escolhida não tem carga."
      acao={onVer && ultima ? <button type="button" className="btn sk-alvo" style={ALVO} onClick={onVer}>Ver última ({ultima})</button> : undefined}
    />
  )
}

/** §2.4.6 — falha ao carregar. */
export function EstadoErro({ onRetry }: { onRetry: () => void }) {
  return (
    <div role="alert">
      <EstadoVazio
        titulo="Não conseguimos carregar agora."
        texto="Seus dados estão seguros. Tente de novo em instantes."
        acao={<button type="button" className="btn sk-alvo" style={ALVO} onClick={onRetry}>Tentar de novo</button>}
      />
    </div>
  )
}
