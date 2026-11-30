import { useCallback, useEffect, useState } from 'react'
import { api } from '../../api'
import { Badge, prazoBadge } from '../../design/Badge'
import { EstadoErro, EstadoSemFonte } from './estados'
import { TEXTO_PRIVACIDADE } from './KpiCard'
import { classePrazo, dataPrazoBR, ehRespPrazos, filtraPrazos, SEM_FONTE, type FiltroPrazo, type ItemPrazo, type RespPrazos } from './prazos'

const ALVO = { minHeight: 44, minWidth: 44 } as const
const LIMITE = 10

/** Lê /paineis/prazos. Resposta que não é a deste contrato vira sem fonte (não inventa linha). */
export function usePrazos(secretaria: string | null) {
  const [dados, setDados] = useState<RespPrazos | null>(null)
  const [erro, setErro] = useState(false)
  const [carregando, setCarregando] = useState(true)
  const carregar = useCallback(() => {
    setErro(false)
    setCarregando(true)
    const q = secretaria ? `?secretaria=${encodeURIComponent(secretaria)}` : ''
    api<unknown>(`/paineis/prazos${q}`)
      .then((r) => { setDados(ehRespPrazos(r) ? r : { ...SEM_FONTE, secretaria }); setCarregando(false) })
      .catch(() => { setErro(true); setCarregando(false) })
  }, [secretaria])
  useEffect(carregar, [carregar])
  return { dados, erro, carregando, carregar }
}

export function PrazosChips({ itens, filtro, onFiltro, hoje }: {
  itens: ItemPrazo[]; filtro: FiltroPrazo; onFiltro: (f: FiltroPrazo) => void; hoje: Date
}) {
  const nA = itens.filter((i) => classePrazo(i, hoje) === 'atrasado').length
  const nV = itens.filter((i) => classePrazo(i, hoje) === 'vence7').length
  const btn = (id: FiltroPrazo, nome: string) => (
    <button type="button" className="btn secundario sk-alvo" style={ALVO} aria-pressed={filtro === id} onClick={() => onFiltro(id)}>{nome}</button>
  )
  return (
    <div className="sk-prazos-chips" role="group" aria-label="Filtro de prazos">
      {btn('atrasados', `Atrasados ${nA}`)}
      {btn('vence7', `Vencem em 7 dias ${nV}`)}
      {btn('todos', 'Todos')}
    </div>
  )
}

/** Bloco Prazos: badge §2.4.5, ordenação por data, k-anonimato e sem fonte quando não há prazo datado. */
export function BlocoPrazos({ dados, carregando, erro, onRetry, filtro, onFiltro, mostrarChips, hoje = new Date() }: {
  dados: RespPrazos | null; carregando?: boolean; erro?: boolean; onRetry: () => void
  filtro: FiltroPrazo; onFiltro: (f: FiltroPrazo) => void; mostrarChips: boolean; hoje?: Date
}) {
  const [todos, setTodos] = useState(false)
  const itens = dados?.itens ?? []
  const visiveis = filtraPrazos(itens, filtro, hoje)
  const lista = todos ? visiveis : visiveis.slice(0, LIMITE)
  return (
    <section className="cartao sk-prazos" aria-labelledby="sk-prazos-t">
      <div className="painel-bloco-cab"><h2 id="sk-prazos-t">Prazos</h2></div>
      {carregando && <p className="sutil" aria-busy="true">Carregando prazos…</p>}
      {erro && !carregando && <EstadoErro onRetry={onRetry} />}
      {!carregando && !erro && dados?.estado === 'sem_fonte' && <EstadoSemFonte />}
      {!carregando && !erro && dados && dados.estado !== 'sem_fonte' && (
        <>
          {mostrarChips && <PrazosChips itens={itens} filtro={filtro} onFiltro={onFiltro} hoje={hoje} />}
          {visiveis.length === 0 ? <p className="sutil">Nenhum prazo neste filtro.</p> : (
            <table className="sk-tabela">
              <caption>Prazos da secretaria, do mais atrasado ao mais folgado</caption>
              <thead>
                <tr>
                  <th scope="col">Processo/ação</th>
                  <th scope="col">Unidade</th>
                  <th scope="col">Prazo</th>
                  <th scope="col">Status</th>
                </tr>
              </thead>
              <tbody>
                {lista.map((i) => {
                  const b = prazoBadge(i.prazo, hoje, i.concluido)
                  return (
                    <tr key={i.id}>
                      <td>{i.suprimido ? TEXTO_PRIVACIDADE : i.titulo}</td>
                      <td>{i.suprimido ? TEXTO_PRIVACIDADE : (i.unidade ?? '—')}</td>
                      <td>{dataPrazoBR(i.prazo)}</td>
                      <td>{i.suprimido ? TEXTO_PRIVACIDADE : <Badge tom={b.tom}>{b.texto}</Badge>}</td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          )}
          {visiveis.length > LIMITE && (
            <button type="button" className="btn secundario sk-alvo" style={ALVO} onClick={() => setTodos((v) => !v)}>
              {todos ? 'Mostrar menos' : `Ver todos (${visiveis.length})`}
            </button>
          )}
        </>
      )}
    </section>
  )
}
