// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { defineConfig, mergeConfig } from 'vitest/config'
import base from './vite.config.ts'

// The app's own Vite config plus a DOM to render into, kept separate so the
// production build never carries test settings.
//
// happy-dom rather than jsdom: under jsdom 29 the environment hands back a
// bare {} for localStorage, so anything asserting what this browser remembers
// would have passed without remembering anything.
export default mergeConfig(base, defineConfig({
  test: {
    environment: 'happy-dom',
    globals: true,
    setupFiles: ['./src/test/setup.ts'],
    include: ['src/**/*.test.{ts,tsx}'],
    restoreMocks: true,
    // Stylesheets come through empty by default, ?raw included. The font
    // rules are read as text by src/fonts.test.ts, so that one is let through.
    css: { include: [/fonts\.css/] },
  },
}))
