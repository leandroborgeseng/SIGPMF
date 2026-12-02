import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../api'
import { Erro, Esqueleto } from '../componentes'
import OrigemDado from '../OrigemDado'

type Fase = { orcado: string; empenhado: string; liquidado: string; pago: string }
type Linha = { secretaria: string } & Fase & { anterior: Fase }
type Contrato = { numero: string | null; objeto: string | null; vigencia_fim: string; dias: number; faixa: string; valor: string; favorecido: string | null }
type Item = { numero: string | null; objeto: string | null; valor: string; autor?: string | null; ano?: number | null; vigencia_fim?: string | null; favorecido?: string | null }
type Resp = {
  ano: number
  periodo: string
  periodo_anterior: string
  por_secretaria: Linha[]
  contratos: Contrato[]
  emendas: Item[]
  convenios: Item[]
  vazio: boolean
  procedencia: { sistema: string; fonte_atualizado_em: string | null }
}

const FAIXA: Record<string, { classe: string; texto: string }> = {
  atrasado: { classe: 'prazo-danger', texto: 'vencido' },
  '30': { classe: 'prazo-danger', texto: 'até 30 dias' },
  '60': { classe: 'prazo-warn', texto: 'até 60 dias' },
  '90': { classe: 'prazo-ok', texto: 'até 90 dias' },
}

const reais = (v: string) => Number(v).toLocaleString('pt-BR', { style: 'currency', currency: 'BRL' })

function variacao(atual: string, anterior: string, rotulo: string): string | null {
  const a = Number(atual)
  const b = Number(anterior)
  if (!b) return null
  const v = ((a - b) / Math.abs(b)) * 100
  const n = Math.abs(v).toLocaleString('pt-BR', { minimumFractionDigits: 1, maximumFractionDigits: 1 })
  return `${v >= 0 ? '▲' : '▼'} ${n}% sobre ${rotulo}`
}

const estadoOk = (r: unknown): r is Resp =>
  !!r && typeof r === 'object' && Array.isArray((r as Resp).por_secretaria) && Array.isArray((r as Resp).contratos)

/** Execução orçamentária da Eddydata, no mesmo período do ano anterior. */
export function PainelEddydata() {
  const [d, setD] = useState<Resp | null>(null)
  const [erro, setErro] = useState(false)
  const carregar = useCallback(() => {
    setErro(false)
    api<unknown>('/painel/eddydata').then((r) => {
      if (estadoOk(r)) setD(r)
      else setErro(true)
    }).catch(() => setErro(true))
  }, [])
  useEffect(carregar, [carregar])

  if (erro) return <Erro texto="Não foi possível carregar a execução da Eddydata." onRetry={carregar} />
  if (!d) return <Esqueleto />
  if (d.vazio) {
    return (
      <section className="vazio" aria-label="Execução Eddydata">
        <h1>Execução Eddydata</h1>
        <p>Ainda não há execução carregada.</p>
        <Link to="/conectores#fonte-eddydata">Conectores → Eddydata</Link>
      </section>
    )
  }

  return (
    <section aria-label="Execução Eddydata" className="painel">
      <header className="page-head">
        <p className="kicker">Gestão</p>
        <h1>Execução Eddydata</h1>
        <p className="sutil">Orçado, empenhado, liquidado e pago em {d.periodo}, contra {d.periodo_anterior}.</p>
        <OrigemDado fonte={d.procedencia.sistema} atualizadoEm={d.procedencia.fonte_atualizado_em} />
      </header>
      <table className="tabela">
        <caption className="sr-only">Execução por secretaria</caption>
        <thead>
          <tr>
            <th scope="col">Secretaria</th><th scope="col">Orçado</th><th scope="col">Empenhado</th>
            <th scope="col">Liquidado</th><th scope="col">Pago</th>
          </tr>
        </thead>
        <tbody>
          {d.por_secretaria.map((s) => (
            <tr key={s.secretaria}>
              <th scope="row">{s.secretaria}</th>
              <td>{reais(s.orcado)}</td>
              <td>{reais(s.empenhado)}{variacao(s.empenhado, s.anterior.empenhado, d.periodo_anterior) &&
                <div className="sutil">{variacao(s.empenhado, s.anterior.empenhado, d.periodo_anterior)}</div>}</td>
              <td>{reais(s.liquidado)}</td>
              <td>{reais(s.pago)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <h2>Contratos</h2>
      <ul className="lista-cartoes" aria-label="Contratos no prazo de 90 dias">
        {d.contratos.map((c) => {
          const f = FAIXA[c.faixa] ?? FAIXA['90']
          return (
            <li key={`${c.numero}-${c.vigencia_fim}`} className="cartao">
              <p>{c.numero || 'Sem número'} · {reais(c.valor)}</p>
              <p>{c.objeto}</p>
              <p><span className={`selo ${f.classe}`}><i aria-hidden="true" />{f.texto}</span>
                {c.favorecido ? ` · ${c.favorecido}` : ''}</p>
            </li>
          )
        })}
      </ul>
      <h2>Emendas</h2>
      <ul aria-label="Emendas parlamentares">
        {d.emendas.map((e) => <li key={`${e.numero}-${e.ano}`}>{e.numero} · {e.autor} · {reais(e.valor)}</li>)}
      </ul>
      <h2>Convênios</h2>
      <ul aria-label="Convênios">
        {d.convenios.map((e) => <li key={`${e.numero}-${e.vigencia_fim}`}>{e.numero} · {e.favorecido || 'sem favorecido'} · {reais(e.valor)}</li>)}
      </ul>
    </section>
  )
}
