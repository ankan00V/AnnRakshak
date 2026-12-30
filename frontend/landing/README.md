# The browser app

One React 19 + Vite app with three faces: the landing page, the farmer's PWA
and the district office. The project's own README is one level up at
[`../../README.md`](../../README.md); this is the map of the code here.

## Run it

From the repository root, with the API already on port 8010:

```bash
npm install
npm run dev:landing            # http://localhost:5173, /api proxied to the backend
```

From this folder:

```bash
npx tsc -b                     # types
npx vitest run                 # unit and screen tests (happy-dom, no network)
npm run lint                   # oxlint, warnings are errors
npm run build                  # dist/, which the Docker image serves from the API's own origin
```

The camera, and so the live field check, needs HTTPS on anything but
localhost: put a mkcert certificate in `.certs/` and Vite serves it (the
project README says how).

## Where things are

| Path | What is there |
|---|---|
| `/` | `src/Landing.tsx`: `Navbar`, `Hero` and `src/sections/` |
| `/login`, `/signup/*` | `src/auth/`: one-time codes, the farmer's and the officer's forms, the account menu |
| `/app/*` | `src/farmer/`: `FarmerApp` is the frame; `screens/` has one file per route (Home, Scan, Result, Live, Weather, Spray, Alerts, History, Profile); `components/` what they share; `tour/` the spoken tour |
| `/officer/*` | `src/officer/`: `OfficerShell` is the frame; `pages/` has one file per tab; `panels.tsx` the cards; `Darpan.tsx` the assistant |
| `/officer/queue` | `src/expert/ExpertConsole.tsx`: reviewing one case. `/expert` redirects here |
| the corner of every farmer screen | `src/krishi/`: Krishi, typed and spoken |

| Folder | What it holds |
|---|---|
| `src/api/` | `client.ts`, the only place that calls the API, and the types it answers with |
| `src/lib/` | hooks and caching, languages, the offline outbox, frame encoding for the live walk, the figures the landing page quotes (`measured.ts`) |
| `src/locales/` | every language but English, one chunk each, loaded when chosen |
| `src/ui/` | the shared kit: cards, buttons, toasts, the listen button |
| `public/` | icons, the manifest, `sw.js` (offline shell and phone notifications), photographs, the tour's recorded voice |

`src/App.tsx` is the list of routes.

## Things worth knowing before changing something

- **Words.** English lives in `src/lib/i18n.ts`; Hindi and Marathi are written
  by hand in `src/locales/hi.json` and `mr.json`. The rest are machine
  translated from the English by `backend/translate_i18n.py`, which only fills
  in keys a language does not have. Changing an English sentence under the same
  key therefore leaves the others saying the old thing: give it a new key.
  `src/lib/i18n.coverage.test.ts` fails on a missing key, and on a blank such
  as `{crop}` that a translation lost.
- **Fonts and digits.** Every script ships with the app (`src/fonts.css`), and
  numbers are written in Latin digits in every language.
- **No connection.** A photograph or an answer given with no signal waits in
  `src/lib/outbox.ts` and goes when there is one; a screen shows its last
  answer, dated, rather than an error.
- **Two people on one phone.** Everything kept in memory is dropped when a
  session ends (`src/lib/hooks.ts`).
- **The demo is read-only.** A shared field answers `read_only: true`, and the
  screens say so instead of offering a button that would be refused.
