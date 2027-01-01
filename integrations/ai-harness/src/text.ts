/** Slice at non-negative UTF-16 offsets, dropping any incomplete code point at either edge. */
export function excerpt(text: string, start: number, end = text.length): string {
  const splitsPair = (cut: number) => (text.codePointAt(cut - 1) ?? 0) > 0xffff
  return text.slice(splitsPair(start) ? start + 1 : start, splitsPair(end) ? end - 1 : end)
}
