import { describe, expect, it } from 'vitest'
import { encodeQrMatrix, renderQrSvg } from './qr'
import jsQR from 'jsqr'

describe('QR code generator', () => {
  it('independently decodes the exact synthetic otpauth URI, including a longer enrollment payload', () => {
    const uri = 'otpauth://totp/RecallRelay:synthetic-owner%40combined.test?secret=HXDMVJZXG5XYTF7M&algorithm=SHA1&digits=6&period=30&issuer=RecallRelay'
    const { matrix, size } = encodeQrMatrix(uri)
    const scale = 5
    const side = (size + 8) * scale
    const pixels = new Uint8ClampedArray(side * side * 4).fill(255)
    matrix.forEach((row, y) => row.forEach((dark, x) => {
      if (!dark) return
      for (let dy = 0; dy < scale; dy++) for (let dx = 0; dx < scale; dx++) {
        const offset = (((y + 4) * scale + dy) * side + (x + 4) * scale + dx) * 4
        pixels[offset] = pixels[offset + 1] = pixels[offset + 2] = 0
      }
    }))
    expect(jsQR(pixels, side, side)?.data).toBe(uri)
  })
  it('generates a valid QR matrix for an otpauth URI', () => {
    const uri = 'otpauth://totp/RecallRelay:user@example.test?secret=HXDMVJZXG5XYTF7M&issuer=RecallRelay'
    const { matrix, size } = encodeQrMatrix(uri)

    expect(size).toBeGreaterThanOrEqual(21)
    expect(matrix.length).toBe(size)
    expect(matrix[0].length).toBe(size)

    // Top-left finder pattern corners
    expect(matrix[0][0]).toBe(true)
    expect(matrix[0][6]).toBe(true)
    expect(matrix[6][0]).toBe(true)
    expect(matrix[6][6]).toBe(true)
    expect(matrix[1][1]).toBe(false)
    expect(matrix[3][3]).toBe(true)
  })

  it('renders SVG with proper dimensions and rects', () => {
    const uri = 'otpauth://totp/default?secret=ABCDEF'
    const svg = renderQrSvg(uri, 4, 2)

    expect(svg).toContain('<svg')
    expect(svg).toContain('xmlns="http://www.w3.org/2000/svg"')
    expect(svg).toContain('viewBox="0 0 ')
    expect(svg).toContain('<rect')
    expect(svg).toContain('</svg>')
  })
})
