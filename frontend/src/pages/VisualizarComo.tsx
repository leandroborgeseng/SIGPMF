import { useMemo, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { useAuth } from '../auth'
import { MotivoAcesso } from '../MotivoAcesso'
import { podeVisualizarComo } from '../permissoes'
import { encerrarVisualizacao, gravarMotivoVisualizacao, lerMotivoVisualizacao } from '../visualizarComo'
import PortalCidadao from './PortalCidadao'

/** Portal somente leitura na sessão do servidor. A rota não usa o cookie do cidadão. */
export default function VisualizarComo() {
  const { cid = '' } = useParams()
  const { sessao } = useAuth()
  const navegar = useNavigate()
  const [motivo, setMotivo] = useState<string | null>(() => lerMotivoVisualizacao(cid))
  const modo = useMemo(() => (motivo ? {
    cidadaoId: cid,
    motivo,
    aoEncerrar: () => encerrarVisualizacao(cid, navegar),
  } : undefined), [cid, motivo, navegar])
  if (!podeVisualizarComo(sessao?.permissoes)) {
    return <p role="alert">Você não tem permissão para ver o portal como o cidadão.</p>
  }
  if (!modo) {
    return (
      <div className="veu-dialogo">
        <div role="dialog" aria-modal="true" className="dialogo">
          <MotivoAcesso
            area="portal do cidadão"
            titulo="Por que você vai ver o portal desta pessoa?"
            descricao="O motivo é obrigatório e fica na auditoria, com o seu usuário, o cidadão e o horário. Nenhuma sessão do cidadão é aberta."
            rotulo="Ver no portal"
            aoConfirmar={(m) => { gravarMotivoVisualizacao(cid, m); setMotivo(m) }}
          />
        </div>
      </div>
    )
  }
  return <PortalCidadao modoServidor={modo} />
}
