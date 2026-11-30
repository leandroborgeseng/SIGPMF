import { useCallback, useEffect, useState, type ReactNode } from 'react'
import { api, ApiErro, dataHoraBR } from '../../api'
import { ErrorBoundary } from '../../componentes'
import { ColunasMes, Painel } from '../graficos'
import { EstadoCompetencia, EstadoErro, EstadoSemFonte } from './estados'
import { FiltrosPainel, SecretariaTravada, useFiltrosPainel } from './filtros'
import { KpiCard } from './KpiCard'
import { calcula, valorFmt } from './formato'
import type { KpiDado, RespPainel } from './tipos'
import './shell.css'

type Estado = { d: RespPainel | null; erro: string | null; carregando: boolean }

/** Lê o painel com os filtros da URL; erro vira estado (nunca lança, P04). */
export function usePainel(chave: string, qs: string) {
  const [e, setE] = useState<Estado>({ d: null, erro: null, carregando: true })
  const carregar = useCallback(() => {
    setE((x) => ({ ...x, erro: null, carregando: true }))
    api<RespPainel>(`/paineis/${chave}${qs ? `?${qs}` : ''}`)
      .then((d) => setE({ d, erro: null, carregando: false }))
      .catch((err) => setE({ d: null, erro: err instanceof ApiErro && err.status === 403 ? 'acesso' : 'carregar', carregando: false }))
  }, [chave, qs])
  useEffect(carregar, [carregar])
  return { ...e, carregar }
}

function CartaoSeguro({ k, ativo, aoClicar }: { k: KpiDado; ativo: boolean; aoClicar: () => void }) {
  return (
    <ErrorBoundary titulo="Não foi possível carregar este indicador." chave={k}>
      <KpiCard k={k} ativo={ativo} aoClicar={aoClicar} />
    </ErrorBoundary>
  )
}

export function EsqueletoKpis() {
  return (
    <div className="sk-kpis" aria-busy="true" aria-live="polite">
      <span className="sr-only">Carregando indicadores…</span>
      {Array.from({ length: 5 }, (_, i) => <div key={i} className="cartao sk-kpi sk-esq"><div /><div /><div /></div>)}
    </div>
  )
}

function PainelApi({ chave, kicker, sub }: { chave: string; kicker: string; sub: string }) {
  const f = useFiltrosPainel()
  const qs = (() => { const c = new URLSearchParams(f.sp); c.delete('kpi'); c.delete('prazos'); return c.toString() })()
  const { d, erro, carregando, carregar } = usePainel(chave, qs)
  const kpiSel = f.sp.get('kpi')
  const emRascunho = f.estreito && f.aberto
  const compValor = emRascunho ? (f.ler('competencia') ?? '') : (d?.filtros.competencia ?? f.sp.get('competencia') ?? '')
  const secValor = emRascunho ? (f.ler('secretaria') ?? '') : (d?.filtros.secretaria ?? f.sp.get('secretaria') ?? '')
  const travado = !!d && !!d.filtros.secretaria && (d.escopo_unico || d.secretarias.length <= 1)
  const nomeTravado = d?.secretaria_nome || d?.filtros.secretaria || ''
  const titulo = d?.titulo ?? 'Painel'
  return (
    <section className="painel sk-painel" aria-labelledby="sk-titulo" lang="pt-BR">
      <header className="sk-cab">
        <div className="sk-cab-txt">
          <p className="kicker">{kicker}</p>
          <h1 id="sk-titulo">{titulo}</h1>
          <p className="sutil">{sub}</p>
        </div>
        {d?.exemplo && <p className="sk-exemplo" role="note"><strong>EXEMPLO</strong> · números sintéticos, sem carga real</p>}
        <FiltrosPainel nAtivos={f.nAtivos} estreito={f.estreito} aberto={f.aberto} onAbrir={f.abrir} onAplicar={f.aplicar}>
          <label>Competência
            <select className="sk-alvo" value={compValor} onChange={(e) => f.muda({ competencia: e.target.value || null })} disabled={!d?.competencias.length}>
              {!d?.competencias.length && <option value="">—</option>}
              {[...(d?.competencias ?? [])].reverse().map((c) => <option key={c.valor} value={c.valor}>{c.rotulo}</option>)}
            </select>
          </label>
          {travado ? <SecretariaTravada nome={nomeTravado} /> : (
            <label>Secretaria
              <select className="sk-alvo" value={secValor} onChange={(e) => f.muda({ secretaria: e.target.value || null, caminho: [] })} disabled={!d}>
                {(!d || d.secretarias.length > 1) && <option value="">Todas</option>}
                {(d?.secretarias ?? []).map((s) => <option key={s} value={s}>{s}</option>)}
              </select>
            </label>
          )}
          <span className="selo neutro sk-fonte" data-testid="selo-fonte">
            <i aria-hidden="true" />
            {d?.fonte ? `Fonte: ${d.fonte.rotulo} · carga de ${d.fonte.carga_em ? dataHoraBR(d.fonte.carga_em) : '—'}` : 'Fonte: sem carga'}
          </span>
        </FiltrosPainel>
      </header>

      {carregando && !d && <EsqueletoKpis />}
      {erro === 'carregar' && <EstadoErro onRetry={carregar} />}
      {erro === 'acesso' && (
        <div role="alert" className="aviso erro"><p>Sem acesso a dados desta secretaria.</p><button className="btn sk-alvo" onClick={carregar}>Tentar de novo</button></div>
      )}
      {d?.estado === 'sem_fonte' && <EstadoSemFonte />}
      {d?.estado === 'vazio' && (
        <EstadoCompetencia rotulo={d.filtros.competencia ?? 'esta competência'} ultima={d.ultima_competencia?.rotulo}
          onVer={d.ultima_competencia ? () => f.muda({ competencia: d.ultima_competencia!.valor }, { imediato: true }) : undefined} />
      )}
      {d?.estado === 'ok' && (
        <>
          <h2 className="sr-only">Indicadores</h2>
          <div className="sk-kpis">
            {d.kpis.map((k) => <CartaoSeguro key={k.chave} k={k} ativo={(kpiSel ?? d.drill?.medida.chave) === k.chave} aoClicar={() => f.muda({ kpi: k.chave }, { imediato: true })} />)}
          </div>
          {d.kpis.length > 0 && (() => {
            const k = d.kpis.find((x) => x.chave === (kpiSel ?? d.drill?.medida.chave)) ?? d.kpis[0]
            const pontos = k.serie.filter((p) => p.valor != null).map((p) => ({ periodo: p.competencia, dim: '', valor: p.valor as number }))
            return (
              <Painel titulo={`${k.rotulo} nos últimos 12 meses`} fonte={d.fonte?.sistema} atualizadoEm={d.fonte?.carga_em}>
                <ColunasMes a={pontos} rotuloA={k.rotulo} formato={(v) => valorFmt(v, k.formato)} meses={12} />
              </Painel>
            )
          })()}
          {d.drill && d.kpis.length > 0 && (
            <DrillMigalhas d={d} kpi={d.kpis.find((k) => k.chave === kpiSel) ?? d.kpis.find((k) => k.chave === d.drill!.medida.chave) ?? d.kpis[0]}
              muda={(alt) => f.muda(alt, { imediato: true })} />
          )}
        </>
      )}
    </section>
  )
}

export type EstadoQuadro = 'carregando' | 'erro' | 'sem_fonte' | 'vazio' | 'ok'

/** Moldura dos painéis de secretaria: cabeçalho, filtros, estados §2.4.6 e o miolo (KPIs, prazos, gráficos). */
export function PainelQuadro({ kicker, titulo, sub, estado, onRetry, children, exemplo, fonteTexto, secretariaTravada, filtros, verCargas, competenciaRotulo, ultimaRotulo, onVerUltima, className }: {
  kicker: string; titulo: string; sub: string; estado: EstadoQuadro; onRetry: () => void; children?: ReactNode
  exemplo?: boolean; fonteTexto?: string | null; secretariaTravada?: string | null; filtros?: ReactNode
  verCargas?: ReactNode; competenciaRotulo?: string | null; ultimaRotulo?: string | null; onVerUltima?: () => void; className?: string
}) {
  return (
    <section className={`painel sk-painel${className ? ` ${className}` : ''}`} aria-labelledby="sk-titulo" lang="pt-BR">
      <header className="sk-cab">
        <div className="sk-cab-txt">
          <p className="kicker">{kicker}</p>
          <h1 id="sk-titulo">{titulo}</h1>
          <p className="sutil">{sub}</p>
        </div>
        {exemplo && <p className="sk-exemplo" role="note"><strong>EXEMPLO</strong> · números sintéticos, sem carga real</p>}
        {secretariaTravada && <SecretariaTravada nome={secretariaTravada} />}
        {filtros}
        {fonteTexto && <span className="selo neutro sk-fonte" data-testid="selo-fonte"><i aria-hidden="true" />{fonteTexto}</span>}
      </header>
      {estado === 'carregando' && <EsqueletoKpis />}
      {estado === 'erro' && <EstadoErro onRetry={onRetry} />}
      {estado === 'sem_fonte' && <EstadoSemFonte acao={verCargas} />}
      {estado === 'vazio' && <EstadoCompetencia rotulo={competenciaRotulo || 'esta competência'} ultima={ultimaRotulo} onVer={onVerUltima} />}
      {estado === 'ok' && children}
    </section>
  )
}

type PropsApi = { chave: string; kicker: string; sub: string }
type PropsQuadro = { kicker: string; titulo: string; sub: string; estado: EstadoQuadro; onRetry: () => void; children?: ReactNode
  exemplo?: boolean; fonteTexto?: string | null; secretariaTravada?: string | null; filtros?: ReactNode; verCargas?: ReactNode
  competenciaRotulo?: string | null; ultimaRotulo?: string | null; onVerUltima?: () => void; className?: string }

/** Shell dos painéis. Com `chave`, lê /paineis/{chave}. Sem chave, a secretaria entrega o miolo (U-SEC-1). */
export function PainelShell(props: PropsApi | PropsQuadro) {
  if ('chave' in props) return <PainelApi chave={props.chave} kicker={props.kicker} sub={props.sub} />
  return <PainelQuadro {...props} />
}

function DrillMigalhas({ d, kpi, muda }: { d: RespPainel; kpi: KpiDado; muda: (a: Record<string, string | string[] | null>) => void }) {
  const dr = d.drill!
  const v = (m1: number, m2: number, n: number) => valorFmt(calcula(kpi.calculo, m1, m2, n), kpi.formato)
  const abrir = (chaveItem: string) => {
    if (dr.indice === 0) muda({ secretaria: chaveItem, caminho: [] })
    else muda({ caminho: [...d.filtros.caminho, chaveItem] })
  }
  return (
    <section className="cartao sk-drill" aria-labelledby="sk-drill-t">
      <nav aria-label="Migalhas do detalhamento" className="sk-migalhas">
        <ol>
          {dr.migalhas.map((m, i) => (
            <li key={i}>
              {i === dr.migalhas.length - 1
                ? <span aria-current="page">{m.rotulo}</span>
                : <button type="button" className="link-btn" onClick={() => muda({ secretaria: m.secretaria, caminho: m.caminho })}>{m.rotulo}</button>}
            </li>
          ))}
        </ol>
      </nav>
      <h2 id="sk-drill-t">{kpi.rotulo} por {dr.nivel.toLowerCase()}</h2>
      {dr.suprimido ? <p className="sk-privacidade">Grupo pequeno, oculto por privacidade</p> : (
        <>
          <ul className="sk-lista">
            {dr.itens.map((i) => (
              <li key={i.chave} className={i.outros ? 'outros' : ''}>
                {i.abre
                  ? <button type="button" className="sk-item" onClick={() => abrir(i.chave)}><span>{i.rotulo}</span><span className="num">{v(i.m1, i.m2, i.n)}</span></button>
                  : <div className="sk-item"><span>{i.rotulo}{i.outros && <small> · {i.n} servidores em grupos com menos de {d.k}</small>}</span><span className="num">{v(i.m1, i.m2, i.n)}</span></div>}
              </li>
            ))}
          </ul>
          {dr.total && (
            <p className="sk-total" data-testid="soma-total">
              <span>Soma = total de {dr.migalhas[dr.migalhas.length - 1].rotulo}</span>
              <span className="num">{v(dr.total.m1, dr.total.m2, dr.total.n)}</span>
            </p>
          )}
        </>
      )}
    </section>
  )
}
