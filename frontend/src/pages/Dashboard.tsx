import { useCallback, useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { api, dataHoraBR } from '../api'
import { useAuth } from '../auth'
import Recursos from '../Recursos'
import { Erro, Esqueleto, SeloStatus } from '../componentes'

type Exec = { tipo: string; status: string; iniciado_em: string; finalizado_em: string | null; lidos: number; novos: number; atualizados: number; ignorados: number }
type Dash = {
  sistemas: number; bronze: { registros: number }; silver: { cidadaos: number; pendentes: number }
  ultima_execucao: Exec | null
  contagens_atualizando?: boolean
}

const INTERVALO_POLLING_MS = 3000  // 3 segundos
const MAX_TENTATIVAS = 10  // máximo 30 segundos de polling

export default function Dashboard() {
  const { sessao } = useAuth()
  const [d, setD] = useState<Dash | null>(null)
  const [erro, setErro] = useState(false)
  const tentativasRef = useRef(0)
  const timeoutRef = useRef<NodeJS.Timeout>()

  const carregar = useCallback(() => {
    setErro(false)
    api<Dash>('/dashboard').then((resposta) => {
      setD(resposta)
      // Se contagens_atualizando é true e ainda não há valores reais (cache frio),
      // busca novamente após alguns segundos, com limite de tentativas
      if (resposta.contagens_atualizando && resposta.sistemas === 0 && tentativasRef.current < MAX_TENTATIVAS) {
        tentativasRef.current += 1
        timeoutRef.current = setTimeout(carregar, INTERVALO_POLLING_MS)
      } else {
        tentativasRef.current = 0
      }
    }).catch(() => setErro(true))
  }, [])

  useEffect(() => {
    carregar()
    return () => {
      if (timeoutRef.current) clearTimeout(timeoutRef.current)
    }
  }, [carregar])

  // Cache frio (contagens_atualizando=true e sistemas=0): mostra carregamento, não estado vazio
  const cacheFrio = d?.contagens_atualizando && d.sistemas === 0

  return (
    <section aria-labelledby="t-dash">
      <header className="page-head">
        <p className="kicker">Visão</p>
        <h1 id="t-dash">Dashboard</h1>
        <p className="sutil">Indicadores gerais das cargas e do cadastro do cidadão.</p>
      </header>
      {sessao?.perfil === 'admin' && <Recursos />}
      {erro ? <Erro texto="Não foi possível carregar os indicadores. Tente novamente em instantes." onRetry={carregar} />
        : !d || cacheFrio ? <Esqueleto linhas={4} />
        : d.sistemas === 0 ? (
          <div className="vazio">
            <p>Nenhuma fonte de dados cadastrada ainda. Cadastre o primeiro conector para começar a importar dados.</p>
            {sessao?.perfil === 'admin'
              ? <Link className="btn" to="/conectores?novo=1">Cadastrar primeiro conector</Link>
              : <p>Peça a um administrador para cadastrar o primeiro conector.</p>}
          </div>
        ) : (
          <>
            <div className="cartoes">
              <Cartao rotulo="Conectores ativos" valor={d.sistemas} />
              <Cartao rotulo="Registros importados" valor={d.bronze.registros} />
              <Cartao rotulo="Cidadãos identificados" valor={d.silver.cidadaos} />
              <Cartao rotulo="Pendências de revisão" valor={d.silver.pendentes} />
            </div>
            <h2>Última execução</h2>
            {d.ultima_execucao ? (
              <p className="ultima">
                {d.ultima_execucao.tipo} · <SeloStatus {...d.ultima_execucao} /> · {dataHoraBR(d.ultima_execucao.iniciado_em)} ·{' '}
                {d.ultima_execucao.lidos} lidos, {d.ultima_execucao.novos} novos, {d.ultima_execucao.atualizados} atualizados
              </p>
            ) : <p>Nenhuma execução ainda.</p>}
          </>
        )}
    </section>
  )
}

function Cartao({ rotulo, valor }: { rotulo: string; valor: number }) {
  return (
    <div className="cartao metrica">
      <span className="metrica-icone" aria-hidden="true" />
      <div className="cartao-rotulo">{rotulo}</div>
      <div className="cartao-valor num">{valor.toLocaleString('pt-BR')}</div>
    </div>
  )
}
