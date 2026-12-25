// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import type { Role } from '../api/types'

/** That someone chose to trust this browser, noted in the browser itself.
 *
 *  A farmer's browser is not read until they choose one tap. Once they have,
 *  opening the sign-in page may recognise it and say whose account it opens;
 *  without this note the page could not tell the two farmers apart. It holds
 *  no secret and opens nothing: the server decides (backend/app/browsers.py). */
const KEY = 'ar.trusted'

export const wasTrusted = (role: Role): boolean => {
  try { return localStorage.getItem(KEY) === role } catch { return false }
}

export function noteTrusted(role: Role | null) {
  try {
    if (role) localStorage.setItem(KEY, role)
    else localStorage.removeItem(KEY)
  } catch { /* storage switched off: the button still works, by a press */ }
}
