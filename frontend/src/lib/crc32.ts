/** CRC-32 (IEEE, wie zlib.crc32) – funktioniert auch ohne sichere Verbindung (kein crypto.subtle nötig). */
let table: Uint32Array | null = null

function crcTable(): Uint32Array {
  if (table) return table
  const t = new Uint32Array(256)
  for (let n = 0; n < 256; n++) {
    let c = n
    for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1
    t[n] = c >>> 0
  }
  table = t
  return t
}

export function crc32(bytes: Uint8Array): number {
  const t = crcTable()
  let c = 0xffffffff
  for (let i = 0; i < bytes.length; i++) c = t[(c ^ bytes[i]) & 0xff] ^ (c >>> 8)
  return (c ^ 0xffffffff) >>> 0
}

async function readBytes(blob: Blob): Promise<Uint8Array> {
  if (typeof blob.arrayBuffer === 'function') return new Uint8Array(await blob.arrayBuffer())
  return new Promise((resolve, reject) => {
    const r = new FileReader()
    r.onload = () => resolve(new Uint8Array(r.result as ArrayBuffer))
    r.onerror = () => reject(r.error ?? new Error('Datei nicht lesbar'))
    r.readAsArrayBuffer(blob)
  })
}

/** CRC-32 eines Dateiausschnitts [start, end). */
export async function crc32OfSlice(file: Blob, start: number, end: number): Promise<number> {
  return crc32(await readBytes(file.slice(start, end)))
}
