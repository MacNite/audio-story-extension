/** Wie der Server: 2–80 Zeichen aus Buchstaben (auch Umlaute), Ziffern, Punkt, Bindestrich, Unterstrich, @. */
export const USERNAME_RE = /^[\p{L}\p{N}_.@-]{2,80}$/u

/** Ohne leicht verwechselbare Zeichen (0/O, 1/l/I), damit sich das Passwort gut weitergeben lässt. */
const ALPHABET = 'abcdefghijkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789'

export function generatePassword(length = 16): string {
  const bytes = new Uint32Array(length)
  crypto.getRandomValues(bytes)
  let out = ''
  for (const b of bytes) out += ALPHABET[b % ALPHABET.length]
  // In Vierergruppen lesbar: abcd-efgh-…
  return out.match(/.{1,4}/g)?.join('-') ?? out
}

export function roleLabel(isAdmin: boolean): string {
  return isAdmin ? 'Administration' : 'Bearbeitung'
}
