import clsx, { type ClassValue } from 'clsx'

/** Klassen zusammenführen (ohne zusätzliche Abhängigkeit für Tailwind-Merge). */
export function cn(...values: ClassValue[]): string {
  return clsx(values)
}
