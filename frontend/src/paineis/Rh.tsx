import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api, dataHoraBR } from '../api'
import { useAuth } from '../auth'
import { DrillCubo, doPeriodo, useDetalhe } from './Drill'
import { BarrasH, ColunasMes, FontesPainel, Painel, mesCurto, num, pct, reais, type Ponto } from './graficos'
import { FiltrosPainel, SecretariaTravada, useFiltrosPainel } from './shell/filtros'
import { KpiCard } from './shell/KpiCard'
import { PainelShell, type EstadoQuadro } from './shell/PainelShell'
import { BlocoPrazos, PrazosChips, usePrazos } from './shell/Prazos'
import { filtroDaUrl } from './shell/prazos'

type Totais = { servidores: number; suprimido: boolean; bruto?: number; descontos?: number; liquido?: number; media?: number; mediana?: number
  afastados?: number; admissoes?: number; desligamentos?: number }
type Filtro = { ano: number; mes: number; secretaria: string | null; grupo: string | null }
type Resp = {
  disponivel: { meses: { ano: number; mes: number }[]; secretarias: string[]; carregado_em: string | null; anos_sem_13?: number[] }
  filtro: Filtro | null; atual: Totais | null; anterior?: Totais | null
  mensal?: { bruto: Ponto[]; servidores: Ponto[] }
  anual?: { bruto: Ponto[]; servidores: Ponto[]; admissoes: Ponto[]; desligamentos: Ponto[] }
  por_secretaria_bruto?: Ponto[]; por_secretaria_servidores?: Ponto[]; por_cargo_servidores?: Ponto[]; por_cargo_media?: Ponto[]
  por_situacao?: Ponto[]; por_faixa?: Ponto[]; por_tempo?: Ponto[]
}
type Escolha = { ano?: number; mes?: number; secretaria?: string | null; grupo?: string | null }

const MESES = ['janeiro', 'fevereiro', 'março', 'abril', 'maio', 'junho', 'julho', 'agosto', 'setembro', 'outubro', 'novembro', 'dezembro', '13º salário']
const GRUPOS: [string, string][] = [['', 'Todos'], ['ativa', 'Em atividade (secretarias)'], ['inativos', 'Aposentados e pensionistas'], ['outros', 'Cedidos e indenizados']]
const CAMINHO_RH = ['secretaria', 'cargo', 'faixa_salario', 'grupo']
const MEDIDAS_RH = ['pessoas', 'bruto', 'media']
const valida = (r: unknown): r is Resp => !!r && typeof r === 'object' && Array.isArray((r as Resp).disponivel?.meses)

/** "▲ 5,2% sobre set/2025" (ou nada, se o mesmo mês do ano anterior não existe ou foi suprimido). */
function variacao(atual: number | undefined, anterior: number | undefined, f: Filtro): string | undefined {
  if (atual == null || !anterior) return undefined
  const v = ((atual - anterior) / anterior) * 100
  const per = f.mes === 13 ? `13º/${f.ano - 1}` : `${MESES[f.mes - 1].slice(0, 3)}/${f.ano - 1}`
  return `${v >= 0 ? '▲' : '▼'} ${pct(Math.abs(v))} sobre ${per}`
}

/** Painel de RH (Portal da Transparência): quadro, custo da folha e evolução, por secretaria. Só números agregados. */
export function PainelRh() {
  const { sessao } = useAuth()
  const fUrl = useFiltrosPainel()
  const { abrir, gaveta } = useDetalhe()
  const pz = usePrazos(null)
  const [d, setD] = useState<Resp | null>(null)
  const [falhou, setFalhou] = useState(false)
  const busca = (() => { const q = new URLSearchParams(fUrl.sp); q.delete('prazos'); q.delete('competencia'); q.delete('kpi'); return q.toString() })()
  const carregar = useCallback(() => {
    setFalhou(false)
    api<unknown>(`/rh/painel${busca ? `?${busca}` : ''}`).then((r) => (valida(r) ? setD(r) : setFalhou(true))).catch(() => setFalhou(true))
  }, [busca])
  useEffect(carregar, [carregar])
  const muda = (e: Escolha) => fUrl.muda(e)
  const nomeEscopo = pz.dados?.escopo_unico ? pz.dados.nome_painel : null
  useEffect(() => {
    if (!nomeEscopo || fUrl.sp.get('secretaria') === nomeEscopo) return
    fUrl.setSp((prev) => { const n = new URLSearchParams(prev); n.set('secretaria', nomeEscopo); return n }, { replace: true })
  }, [nomeEscopo, fUrl])
  const f = d?.filtro
  const a = d?.atual
  const anos = d ? [...new Set(d.disponivel.meses.map((m) => m.ano))].sort((x, y) => y - x) : []
  const mesesAno = d && f ? d.disponivel.meses.filter((m) => m.ano === f.ano).map((m) => m.mes) : []
  const recorte = { ...(f?.secretaria ? { secretaria: f.secretaria } : {}), ...(f?.grupo ? { grupo: f.grupo } : {}) }
  const abreCargo = (cargo: string) => {
    if (f) abrir({ titulo: cargo, sub: 'Cargo, no mês escolhido', cubo: 'rh', fixos: { ano: f.ano, mes: f.mes, ...recorte, cargo }, caminho: ['secretaria', 'faixa_salario', 'grupo'], medidas: MEDIDAS_RH })
  }
  const escolheSec = (dim: string) => { if (pz.dados?.escopo_unico) return; muda({ secretaria: f?.secretaria === dim ? null : dim }) }
  const validas = d ? d.disponivel.meses.map((m) => `${m.ano}-${String(m.mes).padStart(2, '0')}`) : []
  const pedida = fUrl.sp.get('competencia')
  const invalida = !!pedida && validas.length > 0 && !validas.includes(pedida)
  const ultima = validas[validas.length - 1]
  const estado: EstadoQuadro = falhou ? 'erro' : !d ? 'carregando' : !f || !a ? 'sem_fonte' : invalida ? 'vazio' : 'ok'
  const hoje = new Date()
  const rasc = fUrl.estreito && fUrl.aberto
  const travada = pz.dados?.escopo_unico ? (pz.dados.nome_painel || pz.dados.secretaria_nome) : null
  return (
    <PainelShell className="painel-financas" kicker="Secretarias › RH" titulo="Recursos Humanos" estado={estado} onRetry={carregar}
      sub="Quadro de servidores e custo da folha, do Portal da Transparência. Só números somados; grupos com menos de 5 pessoas ficam ocultos."
      fonteTexto={d?.disponivel.carregado_em ? `Fonte: Portal da Transparência · ${dataHoraBR(d.disponivel.carregado_em)}` : null}
      competenciaRotulo={pedida} ultimaRotulo={ultima}
      onVerUltima={ultima ? () => fUrl.muda({ competencia: ultima }, { imediato: true }) : undefined}
      verCargas={sessao?.perfil === 'admin' ? <Link className="btn secundario" to="/conectores#fonte-rh">Ver cargas</Link> : undefined}
      filtros={f && d ? (
        <FiltrosPainel nAtivos={fUrl.nAtivos} estreito={fUrl.estreito} aberto={fUrl.aberto} onAbrir={fUrl.abrir} onAplicar={fUrl.aplicar} rotulo="Filtros do painel de RH">
            <form className="filtros-fin" aria-label="Filtros do painel de RH" onSubmit={(e) => e.preventDefault()}>
              <label>Ano
                <select className="sk-alvo" value={rasc ? (fUrl.ler('ano') ?? String(f.ano)) : f.ano} onChange={(e) => {
                  const ano = Number(e.target.value)
                  const meses = d.disponivel.meses.filter((m) => m.ano === ano && m.mes !== 13).map((m) => m.mes)
                  muda({ ano, mes: meses.includes(f.mes) ? f.mes : meses[meses.length - 1] })
                }}>{anos.map((x) => <option key={x} value={x}>{x}</option>)}</select>
              </label>
              <label>Mês
                <select className="sk-alvo" value={rasc ? (fUrl.ler('mes') ?? String(f.mes)) : f.mes} onChange={(e) => muda({ ano: f.ano, mes: Number(e.target.value) })}>
                  {mesesAno.map((m) => <option key={m} value={m}>{MESES[m - 1]}</option>)}
                </select>
              </label>
              {travada ? <SecretariaTravada nome={travada} /> : (
                <label>Secretaria
                  <select className="sk-alvo" value={rasc ? (fUrl.ler('secretaria') ?? f.secretaria ?? '') : (f.secretaria ?? '')} onChange={(e) => muda({ secretaria: e.target.value || null })}>
                    <option value="">Todas</option>
                    {d.disponivel.secretarias.map((s) => <option key={s} value={s}>{s}</option>)}
                  </select>
                </label>
              )}
              <label>Vínculo
                <select className="sk-alvo" value={rasc ? (fUrl.ler('grupo') ?? f.grupo ?? '') : (f.grupo ?? '')} onChange={(e) => muda({ grupo: e.target.value || null })}>
                  {GRUPOS.map(([v, t]) => <option key={v} value={v}>{t}</option>)}
                </select>
              </label>
              {(f.secretaria || f.grupo) && !travada && <button type="button" className="btn secundario limpar sk-alvo" onClick={() => muda({ secretaria: null, grupo: null })}>Limpar filtros</button>}
            </form>
            {fUrl.estreito && <PrazosChips itens={pz.dados?.itens ?? []} filtro={filtroDaUrl(fUrl.ler('prazos'))} onFiltro={(v) => fUrl.muda({ prazos: v === 'todos' ? null : v })} hoje={hoje} />}
        </FiltrosPainel>
      ) : undefined}>
      {f && a && d ? (<>
            <FontesPainel fonte="PORTAL_RH" atualizadoEm={d.disponivel.carregado_em}>
            {a.suprimido ? <p className="aviso-ambar">Este recorte tem menos de 5 pessoas e não é mostrado, para não identificar ninguém.</p> : (
              <div className="sk-kpis" id="t-rh-kpis">
                <KpiCard rotulo="Pessoas pagas no mês" valor={num(a.servidores)} nota={variacao(a.servidores, d.anterior?.servidores, f)} />
                <KpiCard rotulo="Folha bruta" valor={reais(a.bruto ?? null)} nota={variacao(a.bruto, d.anterior?.bruto, f)} />
                <KpiCard rotulo="Folha líquida" valor={reais(a.liquido ?? null)} nota={`descontos de ${reais(a.descontos ?? null)}`} />
                <KpiCard rotulo="Remuneração bruta média" valor={reais(a.media ?? null)} nota={variacao(a.media, d.anterior?.media, f)} />
                <KpiCard rotulo="Remuneração bruta mediana" valor={reais(a.mediana ?? null)} nota="metade recebe até este valor" />
                {f.mes !== 13 && <KpiCard rotulo="Admissões no mês" valor={num(a.admissoes ?? 0)} />}
                {f.mes !== 13 && <KpiCard rotulo="Desligamentos no mês" valor={num(a.desligamentos ?? 0)} />}
                <KpiCard rotulo="Afastados" valor={num(a.afastados ?? 0)} nota="o portal só informa a situação nos anos mais recentes" />
              </div>
            )}
            <BlocoPrazos dados={pz.dados} carregando={pz.carregando} erro={pz.erro} onRetry={pz.carregar} filtro={filtroDaUrl(fUrl.sp.get('prazos'))}
              onFiltro={(v) => fUrl.muda({ prazos: v === 'todos' ? null : v })} mostrarChips={!fUrl.estreito} hoje={hoje} />
            <div className="painel-grade">
              <Painel titulo="Folha bruta por mês" nota={`últimos 13 meses${f.secretaria ? ` · ${f.secretaria}` : ''} · sem 13º · clique num mês para detalhar`} largo>
                <ColunasMes a={d.mensal?.bruto ?? []} rotuloA="Folha bruta" formato={reais} meses={13}
                  aoAbrir={(p) => abrir({ titulo: `Folha de ${mesCurto(p)}`, cubo: 'rh', fixos: { ...doPeriodo(p), ...recorte }, caminho: CAMINHO_RH, medidas: MEDIDAS_RH })} />
              </Painel>
              <Painel titulo="Pessoas pagas por mês" nota="últimos 13 meses" largo>
                <ColunasMes a={d.mensal?.servidores ?? []} rotuloA="Pessoas pagas" meses={13} />
              </Painel>
              <Painel titulo="Evolução anual: folha bruta" nota={d.disponivel.anos_sem_13?.length ? `com 13º, exceto ${d.disponivel.anos_sem_13.join(', ')} (o portal não publicou)` : 'com 13º'} largo>
                <ColunasMes a={d.anual?.bruto ?? []} rotuloA="Folha bruta no ano" formato={reais} meses={20} />
              </Painel>
              <Painel titulo="Evolução anual: pessoas pagas" nota="média por mês no ano" largo>
                <ColunasMes a={d.anual?.servidores ?? []} rotuloA="Pessoas pagas (média mensal)" meses={20} />
              </Painel>
              <Painel titulo="Evolução anual: admissões × desligamentos" nota="o portal quase não informa demissões antes de 2016" largo>
                <ColunasMes a={d.anual?.admissoes ?? []} b={d.anual?.desligamentos ?? []} rotuloA="Admissões" rotuloB="Desligamentos" meses={20} />
              </Painel>
              <Painel titulo="Folha bruta por secretaria" nota="no mês · clique para filtrar">
                <BarrasH pontos={d.por_secretaria_bruto ?? []} formato={reais} rotulo="Folha bruta por secretaria" max={20} aoEscolher={escolheSec} ativo={f.secretaria} />
              </Painel>
              <Painel titulo="Pessoas por secretaria" nota="no mês · clique para filtrar">
                <BarrasH pontos={d.por_secretaria_servidores ?? []} rotulo="Pessoas por secretaria" max={20} aoEscolher={escolheSec} ativo={f.secretaria} />
              </Painel>
              <Painel titulo="Cargos com mais pessoas" nota="no mês">
                <BarrasH pontos={d.por_cargo_servidores ?? []} rotulo="Cargos com mais pessoas" max={15} aoAbrir={abreCargo} />
              </Painel>
              <Painel titulo="Remuneração bruta média por cargo" nota="entre os cargos de maior custo">
                <BarrasH pontos={d.por_cargo_media ?? []} formato={reais} rotulo="Remuneração média por cargo" max={15} aoAbrir={abreCargo} />
              </Painel>
              <Painel titulo="Pessoas por faixa de remuneração" nota="bruta, no mês">
                <BarrasH naOrdem max={30} pontos={d.por_faixa ?? []} rotulo="Pessoas por faixa de remuneração" />
              </Painel>
              <Painel titulo="Tempo de casa" nota="pela data de admissão">
                <BarrasH naOrdem max={30} pontos={d.por_tempo ?? []} rotulo="Pessoas por tempo de casa" />
              </Painel>
              <Painel titulo="Explorar a folha do mês" nota="clique numa linha para descer de nível" largo>
                <DrillCubo key={JSON.stringify([f.ano, f.mes, recorte])} cubo="rh" fixos={{ ano: f.ano, mes: f.mes, ...recorte }} caminho={CAMINHO_RH} medidas={MEDIDAS_RH} nomeArquivo={`folha-${f.ano}-${f.mes}`} />
              </Painel>
            </div>
            </FontesPainel>
            <p className="sutil">Fonte: Portal da Transparência · atualizado em {dataHoraBR(d.disponivel.carregado_em)}. Servidores — remuneração. Secretarias com nomes padronizados ao longo dos anos.</p>
            {gaveta}
      </>) : null}
    </PainelShell>
  )
}
