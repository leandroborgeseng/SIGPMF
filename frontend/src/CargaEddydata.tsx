import { useCallback, useEffect, useState, type FormEvent } from 'react'
import { api, ApiErro } from './api'

type Agenda = { horario: string; ativo: boolean; observacao: string }
type Unidade = { id_origem: string; nome: string | null }
type Estado = {
  habilitado: boolean
  assinatura: string
  almox_na_carga: boolean
  recursos: string[]
  agenda: Agenda | null
  unidades: Unidade[]
  colunas_esperadas: Record<string, string[]>
}

const estadoOk = (r: unknown): r is Estado =>
  !!r && typeof r === 'object' && typeof (r as Estado).habilitado === 'boolean'
  && Array.isArray((r as Estado).recursos)

/** Card da Eddydata na tela Conectores. Não mostra host, token nem subdomínio. */
export default function CargaEddydata({ ehAdmin }: { ehAdmin: boolean }) {
  const [d, setD] = useState<Estado | null>(null)
  const [erro, setErro] = useState(false)
  const [aviso, setAviso] = useState('')
  const [unidade, setUnidade] = useState('')
  const [secretaria, setSecretaria] = useState('')

  const carregar = useCallback(() => {
    api<unknown>('/conectores/eddydata/status').then((r) => {
      if (estadoOk(r)) { setD(r); setErro(false) } else setErro(true)
    }).catch(() => setErro(true))
  }, [])
  useEffect(carregar, [carregar])

  const salvar = async (e: FormEvent) => {
    e.preventDefault()
    setAviso('')
    try {
      await api('/conectores/eddydata/depara', { method: 'PUT', body: JSON.stringify({ unidade_id_origem: unidade, secretaria }) })
      setAviso('Secretaria gravada.')
      setSecretaria('')
    } catch (er) {
      setAviso(er instanceof ApiErro ? er.message : 'Não foi possível gravar.')
    }
  }

  if (erro || !d) {
    return (
      <section className="cartao" aria-labelledby="t-eddy">
        <h2 id="t-eddy">Eddydata (AdministrativoAPI)</h2>
        {erro ? (
          <p className="sutil">Não foi possível carregar o estado da Eddydata.{' '}
            <button className="link-btn" type="button" onClick={carregar}>Tentar de novo</button></p>
        ) : <p className="sutil">Carregando…</p>}
      </section>
    )
  }

  return (
    <section className="cartao" aria-labelledby="t-eddy">
      <h2 id="t-eddy">Eddydata (AdministrativoAPI)</h2>
      <p>Somente leitura. <span className={d.habilitado ? 'selo sucesso' : 'selo neutro'}>
        <i aria-hidden="true" />{d.habilitado ? 'configurada' : 'desligada'}</span></p>
      <p className="sutil">Fica desligada sem EDDYDATA_BASE_URL e EDDYDATA_SUBDOMINIO. Sem troca automática entre as bases.</p>
      {d.agenda && (
        <p>Agenda {d.agenda.horario}, {d.agenda.ativo ? 'ligada' : 'desligada'}. {d.agenda.observacao}</p>
      )}
      <p className="sutil">{d.recursos.length} recursos na carga{d.almox_na_carga ? ', com almoxarifado' : ''}.</p>
      {ehAdmin && d.unidades.length > 0 && (
        <form onSubmit={salvar} aria-label="Secretaria da unidade Eddydata">
          <label htmlFor="eddy-un">Unidade</label>
          <select id="eddy-un" className="campo-select" value={unidade} onChange={(e) => setUnidade(e.target.value)} required>
            <option value="">Escolha</option>
            {d.unidades.map((u) => <option key={u.id_origem} value={u.id_origem}>{u.nome || u.id_origem}</option>)}
          </select>
          <label htmlFor="eddy-sec">Secretaria no SIGPMF</label>
          <input id="eddy-sec" value={secretaria} onChange={(e) => setSecretaria(e.target.value)} required maxLength={200} />
          <button className="btn secundario" type="submit">Gravar secretaria</button>
        </form>
      )}
      <div aria-live="polite">{aviso && <p className="aviso">{aviso}</p>}</div>
    </section>
  )
}
