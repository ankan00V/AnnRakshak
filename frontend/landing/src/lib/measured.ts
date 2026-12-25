// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

/** The figures the landing page quotes, copied from the records they come
 *  from: ml/measured.json (what the deployed model did on test photos, end to
 *  end through the app) and backend/kb/kcc_signals.json. The browser bundle
 *  cannot reach either file, so backend/tests/test_docs.py compares them, and
 *  a retrained model fails the build until these say what it scored. */
export const MEASURED = {
  /** Test photos posted to the real diagnose endpoint. */
  photos: 2488,
  /** Of those answered without a person or a question, the share that was right. */
  rightPct: 96.5,
  /** One guided live-video walk per class the model knows. */
  walks: 47,
  walksRight: 46,
  /** Maharashtra's plant-protection calls to the Kisan Call Centre, 2010–2025. */
  kccCalls: 262778,
} as const
