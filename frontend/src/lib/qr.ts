import QRCode from 'qrcode'

// Encoding and rendering stay local. Do not send otpauth URIs to remote image services.
export function encodeQrMatrix(text: string): { matrix: boolean[][]; size: number } {
  const { modules } = QRCode.create(text, { errorCorrectionLevel: 'M' })
  return {
    size: modules.size,
    matrix: Array.from({ length: modules.size }, (_, row) =>
      Array.from({ length: modules.size }, (_, column) => modules.get(row, column) === 1),
    ),
  }
}

export function renderQrSvg(text: string, moduleSize = 5, margin = 4): string {
  const { matrix, size } = encodeQrMatrix(text)
  const quietZone = Math.max(4, margin)
  const fullSize = (size + quietZone * 2) * moduleSize
  const rects = matrix.flatMap((row, r) => row.flatMap((dark, c) => dark
    ? [`<rect x="${(c + quietZone) * moduleSize}" y="${(r + quietZone) * moduleSize}" width="${moduleSize}" height="${moduleSize}" fill="black" />`]
    : [])).join('')
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${fullSize} ${fullSize}" width="${fullSize}" height="${fullSize}" role="img" aria-label="QR Code"><rect width="100%" height="100%" fill="white" />${rects}</svg>`
}
