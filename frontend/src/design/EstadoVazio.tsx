import type { ReactNode } from 'react'
import './tokens.css'

/** Estado vazio (§2.4.6): título (o que não há) + frase (por quê, sem jargão) + no máximo 1 ação. */
export function EstadoVazio({ titulo, texto, acao }: { titulo: string; texto: string; acao?: ReactNode }) {
  return (
    <div className="ds-vazio" role="status">
      <h3>{titulo}</h3>
      <p>{texto}</p>
      {acao}
    </div>
  )
}
