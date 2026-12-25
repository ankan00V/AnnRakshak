// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { Component, type ErrorInfo, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { RefreshCw } from 'lucide-react'
import BrandMark from './BrandMark'
import { reportCrash } from '../lib/crashReport'
import { homeFor } from '../lib/home'
import { markStale } from '../lib/hooks'
import { makeT, savedLang } from '../lib/i18n'

type Props = {
  children: ReactNode
  /** Inside a screen's frame (the farmer app, the officer console) rather than
   *  around the whole app: the frame, its menu and its tabs stay, and only the
   *  screen that broke is replaced. */
  inline?: boolean
  /** Starts over when this changes — the route, for a screen boundary, so
   *  moving to another tab from a crashed screen shows that tab. */
  resetKey?: string
  /** Where "Home" goes. Given by the frame that knows which part of the app
   *  it is; around the whole app it is worked out from the address. */
  home?: string
}

type State = { failed: boolean; tries: number; key?: string }

/** The last thing between a bug and a white screen.
 *
 *  A render error anywhere in the tree unmounts everything under the nearest
 *  boundary. Around the whole app that left the farmer holding a blank phone
 *  in a field, with no way to tell whether it was the app, the signal or their
 *  own doing; so each screen has its own boundary too (`inline`), and a crash
 *  in one screen leaves the menu and every other screen working. This says
 *  what happened in plain words and offers the two things that help: try
 *  again, or go back to the start of the part of the app they were in. The
 *  Kisan Call Centre number is there because a farmer who cannot get past
 *  this screen still has a question about their crop. And the crash is
 *  reported (lib/crashReport), so it is found without anybody ringing.
 *
 *  Trying again is a re-render first, with whatever was loaded asked for
 *  afresh; only a screen that breaks again after that is reloaded, and only
 *  when the farmer asks. Nothing here reloads on its own, so a crash that
 *  happens on every load cannot become a loop.
 */
export default class ErrorBoundary extends Component<Props, State> {
  state: State = { failed: false, tries: 0, key: this.props.resetKey }

  static getDerivedStateFromError(): Partial<State> {
    return { failed: true }
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    // The console is where a developer looks; the user gets the card below.
    console.error('AnnRakshak crashed:', error, info.componentStack)
    reportCrash(error, info.componentStack)
  }

  /** A new route is a new screen: it gets drawn, not the last one's crash. */
  static getDerivedStateFromProps(props: Props, state: State): Partial<State> | null {
    return props.resetKey === state.key ? null : { failed: false, tries: 0, key: props.resetKey }
  }

  private retry = () => {
    if (!this.props.inline || this.state.tries >= 1) {
      window.location.reload()
      return
    }
    markStale()
    this.setState((s) => ({ failed: false, tries: s.tries + 1 }))
  }

  private leave = () => this.setState({ failed: false, tries: 0 })

  render() {
    if (!this.state.failed) return this.props.children
    // Outside every provider, so the language comes from where the app keeps it.
    // A language whose strings had loaded shows in it; otherwise English.
    const t = makeT(savedLang())
    const inline = this.props.inline
    const home = this.props.home ?? homeFor(window.location.pathname)
    const homeClass = 'inline-flex items-center justify-center min-h-[48px] px-6 rounded-full border border-soil-dark/20 text-sm font-medium'
    return (
      <div role="alert" className={`${inline ? 'min-h-[50vh] rounded-[28px] bg-white/70 py-10' : 'min-h-screen bg-cream'} text-soil-dark flex flex-col items-center justify-center px-6 text-center`}>
        <BrandMark size={44} />
        <h1 className="font-instrument-serif text-3xl mt-4">{t('crashTitle')}</h1>
        <p className="mt-2 text-sm text-soil-dark/70 max-w-sm">
          {t('crashBody')}
        </p>
        <div className="mt-6 flex flex-col sm:flex-row gap-3">
          <button
            onClick={this.retry}
            className="inline-flex items-center justify-center gap-2 min-h-[48px] px-6 rounded-full bg-leaf-deep text-cream text-sm font-semibold"
          >
            <RefreshCw className="w-4 h-4" />
            {t('crashRetry')}
          </button>
          {/* Inside the app, a link that keeps the app: the boundary starts
              over on the way, so Home works even from Home itself. */}
          {inline
            ? <Link to={home} onClick={this.leave} className={homeClass}>{t('crashHome')}</Link>
            : <a href={home} className={homeClass}>{t('crashHome')}</a>}
        </div>
        <a href="tel:18001801551" className="mt-8 text-xs text-soil-dark/60 underline underline-offset-2">
          {t('crashKcc')}
        </a>
      </div>
    )
  }
}
