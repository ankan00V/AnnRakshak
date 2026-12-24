// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

export function smoothScrollTo(id: string) {
  document.getElementById(id)?.scrollIntoView({ behavior: 'smooth', block: 'start' })
}
