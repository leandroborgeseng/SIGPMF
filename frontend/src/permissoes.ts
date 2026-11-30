/** Permissões de produto espelhadas do backend (app/core/permissoes.py). */
export const PERMISSAO_VISUALIZAR_COMO = 'portal.visualizar_como'

export function podeVisualizarComo(permissoes: string[] | undefined): boolean {
  return !!permissoes?.includes(PERMISSAO_VISUALIZAR_COMO)
}
