import { describe, expect, it } from 'vitest'
import { crc32, crc32OfSlice } from './crc32'

describe('crc32', () => {
  it('entspricht zlib.crc32', () => {
    // python3 -c "import zlib; print(zlib.crc32(b'123456789'))"
    expect(crc32(new TextEncoder().encode('123456789'))).toBe(3421780262)
    expect(crc32(new Uint8Array())).toBe(0)
  })

  it('berechnet Ausschnitte einer Datei', async () => {
    const f = new Blob(['xx123456789yy'])
    expect(await crc32OfSlice(f, 2, 11)).toBe(3421780262)
  })
})
