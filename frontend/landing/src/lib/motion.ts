// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

/** Whether this person has asked their phone for less motion. A conversation
 *  that glides to each new answer, or dots that bounce while it waits, is
 *  movement some people feel as sickness; for them the answer just appears. */
export function prefersLessMotion(): boolean {
  return typeof window !== 'undefined' && typeof window.matchMedia === 'function'
    && window.matchMedia('(prefers-reduced-motion: reduce)').matches
}

/** 'smooth' where motion is welcome, 'auto' (a jump) where it is not. */
export const scrollBehavior = (): ScrollBehavior => (prefersLessMotion() ? 'auto' : 'smooth')
