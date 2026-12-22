/** The inline script that starts a farmer's language table downloading with
 *  the app, not after it.
 *
 *  Every language but English is its own chunk (lib/i18n.ts), and main.tsx
 *  waits up to 1.5 s for it before the first render so a Marathi Home is not
 *  drawn in English first. But the browser only learns the chunk exists once
 *  the 128 KB entry has downloaded and run, so on 2G the two came one after
 *  the other and the splash stayed up for the sum. This runs in <head> before
 *  the entry is even requested: it reads the language this phone chose and
 *  adds a modulepreload for that one table, which then arrives alongside.
 *
 *  Written into dist/index.html by the build (vite.config.ts), with the
 *  build's own file names. Plain ES5 and wrapped in try: it runs before
 *  anything else and must never stop the page. Kept free of DOM types so the
 *  Node-side build can import it. */
export function localePreloadScript(files: Record<string, string>, storageKey: string): string {
  const map = JSON.stringify(files)
  const key = JSON.stringify(storageKey)
  return '(function(){try{'
    + `var m=${map},v=JSON.parse(localStorage.getItem(${key})||'null'),f=typeof v==='string'&&m.hasOwnProperty(v)?m[v]:null;`
    + "if(f){var l=document.createElement('link');l.rel='modulepreload';l.href=f;document.head.appendChild(l)}"
    + '}catch(e){}})()'
}
