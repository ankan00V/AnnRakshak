// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

/** Where "Home" goes from a screen that could not open or crashed: the
 *  console's own front page for an officer, the farmer's for a farmer, else
 *  the front page. Sending an officer to the marketing page from a crash in
 *  the console, as a plain "/" did, lost them their place for nothing. */
export function homeFor(path: string): string {
  if (path === '/officer' || path.startsWith('/officer/')) return '/officer'
  if (path === '/app' || path.startsWith('/app/')) return '/app'
  return '/'
}
