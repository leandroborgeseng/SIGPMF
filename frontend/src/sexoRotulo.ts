/** Exibe o rótulo que a API já calculou. Sem rótulo, o texto é "Não informado". */
export function textoSexo(rotulo: string | null | undefined): string {
  const texto = (rotulo ?? '').trim()
  return texto || 'Não informado'
}
