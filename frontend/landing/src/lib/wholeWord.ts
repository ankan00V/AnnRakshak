// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

/** `title` in three parts, the middle one the whole word that holds `word`.
 *
 *  Indian languages write the ending onto the word: "for the farmer" is
 *  কৃষকের, one word. Cut after কৃষক, the vowel sign that follows has no letter
 *  to sit on and a browser draws a dotted circle in its place. So the cut only
 *  ever falls where the title itself has a space or a mark.
 *  Null when the title does not hold the word. */
export function aroundWord(title: string, word: string): [string, string, string] | null {
  const at = word ? title.lastIndexOf(word) : -1
  if (at < 0) return null
  const before = /[\p{L}\p{M}\u200c\u200d]*$/u.exec(title.slice(0, at))![0]
  const after = /^[\p{L}\p{M}\u200c\u200d]*/u.exec(title.slice(at + word.length))![0]
  const from = at - before.length, to = at + word.length + after.length
  return [title.slice(0, from), title.slice(from, to), title.slice(to)]
}
