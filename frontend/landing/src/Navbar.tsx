// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { useState } from 'react'
import { Link } from 'react-router-dom'
import { smoothScrollTo } from './smoothScroll'
import BrandMark from './ui/BrandMark'
import { useAuth } from './auth/AuthContext'
import { homeOf } from './auth/helpers'
import LanguagePicker from './farmer/components/LanguagePicker'
import { useFarmer } from './farmer/FarmerContext'

const EASE = 'ease-[cubic-bezier(0.76,0,0.24,1)]'

const NAV_ITEMS = [
  { label: 'landNavHow', id: 'how-it-works' },
  { label: 'landNavFeatures', id: 'features' },
  { label: 'landNavImpact', id: 'impact' },
  { label: 'landNavOfficials', id: 'for-officials' },
]

const MENU_ITEMS = [...NAV_ITEMS, { label: 'landNavContact', id: 'contact' }]

function Hamburger({ open, onClick }: { open: boolean; onClick: () => void }) {
  const { t } = useFarmer()
  const line = `block h-[2px] rounded-full bg-white transition-all duration-500 ${EASE}`
  return (
    <button
      onClick={onClick}
      aria-label={t('landOpenMenu')}
      aria-expanded={open}
      className="flex flex-col gap-[5px] p-2 -m-2 xl:hidden"
    >
      <span className={`${line} w-6 ${open ? 'translate-y-[7px] rotate-45' : ''}`} />
      <span className={`${line} ${open ? 'w-6 opacity-0' : 'w-4'}`} />
      <span className={`${line} w-6 ${open ? '-translate-y-[7px] -rotate-45' : ''}`} />
    </button>
  )
}

export default function Navbar() {
  const [open, setOpen] = useState(false)
  const { me } = useAuth()
  const { t, setLang } = useFarmer()
  const account = me
    ? { to: homeOf(me.role), label: t(me.role === 'expert' ? 'landOpenConsole' : 'landOpenApp') }
    : { to: '/login', label: t('authLogin') }

  const go = (id: string) => {
    setOpen(false)
    smoothScrollTo(id)
  }

  return (
    <>
      <nav className="flex w-full items-center justify-between px-6 py-5 md:px-10 md:py-6 lg:px-[2.6vw] lg:py-[clamp(14px,1.2vw,24px)]">
        <div className="flex items-center gap-8 xl:gap-[2.4vw]">
          <span className="flex items-center gap-2.5 text-white">
            <span className="rounded-full bg-white p-[3px] shadow-sm"><BrandMark size={38} /></span>
            <span className="leading-tight">
              <span className="block text-[18px] font-semibold tracking-tight">AnnRakshak</span>
              <span className="block text-[11px] text-white/75">{t('landTagline')}</span>
            </span>
          </span>
          <div className="hidden items-center gap-8 xl:flex xl:gap-[clamp(16px,1.9vw,40px)]">
            {NAV_ITEMS.map(({ label, id }) => (
              <button key={id} onClick={() => smoothScrollTo(id)}
                className="whitespace-nowrap text-[14px] font-medium text-white/85 transition-colors [text-shadow:0_1px_10px_rgba(0,0,0,0.55)] hover:text-white">
                {t(label)}
              </button>
            ))}
          </div>
        </div>
        <div className="flex items-center gap-5 xl:gap-[clamp(14px,1.5vw,24px)]">
          <button onClick={() => smoothScrollTo('contact')}
            className="hidden text-[14px] font-medium text-white/85 transition-colors [text-shadow:0_1px_10px_rgba(0,0,0,0.55)] hover:text-white xl:block">
            {t('landNavContact')}
          </button>
          <span className="text-white [&_button]:border [&_button]:border-white/20 [&_button]:bg-white/10 [&_button]:hover:bg-white/20 xl:[&_button]:min-h-[38px] xl:[&_button]:px-3">
            <LanguagePicker onPick={setLang} />
          </span>
          <Link to={account.to}
            className="hidden whitespace-nowrap text-[14px] font-medium text-white/85 transition-colors [text-shadow:0_1px_10px_rgba(0,0,0,0.55)] hover:text-white md:block">
            {account.label}
          </Link>
          {!me && (
            <Link to="/signup"
              className="hidden min-h-[44px] items-center whitespace-nowrap rounded-full bg-[#fbf6ea] px-5 text-[14px] font-semibold text-[#173a22] shadow-sm transition hover:bg-white md:inline-flex xl:min-h-[40px]">
              {t('authCreateAccount')}
            </Link>
          )}
          <Hamburger open={open} onClick={() => setOpen(true)} />
        </div>
      </nav>

      <div
        className={`fixed inset-0 z-50 xl:hidden transition-opacity duration-700 ${EASE} ${
          open ? 'opacity-100' : 'opacity-0 pointer-events-none'
        }`}
      >
        <div className="absolute inset-0 bg-black/90 backdrop-blur-xl" />

        <div
          className={`relative z-10 flex flex-col h-full transition-opacity duration-700 ${EASE} ${
            open ? 'opacity-100' : 'opacity-0'
          }`}
        >
          <div className="flex items-center justify-between px-6 py-5">
            <span className="flex items-center gap-2.5 text-white font-semibold text-lg tracking-tight font-sans">
              <BrandMark size={36} />
              AnnRakshak
            </span>
            <button
              onClick={() => setOpen(false)}
              aria-label={t('landCloseMenu')}
              className="flex flex-col gap-[5px] p-2 -m-2"
            >
              <span
                className={`block w-6 h-[2px] rounded-full bg-white rotate-45 transition-transform duration-500 ${EASE}`}
              />
              <span
                className={`block w-6 h-[2px] rounded-full bg-white -rotate-45 transition-transform duration-500 ${EASE}`}
              />
            </button>
          </div>

          <nav className="flex-1 flex flex-col justify-center">
            {MENU_ITEMS.map(({ label, id }, i) => (
              <button
                key={id}
                onClick={() => go(id)}
                style={{ transitionDelay: open ? `${150 + i * 80}ms` : '0ms' }}
                className={`text-4xl sm:text-5xl font-instrument-serif text-white text-center border-b border-white/10 py-4 hover:pl-4 transition-all duration-700 ${EASE} ${
                  open ? 'translate-y-0 opacity-100' : 'translate-y-8 opacity-0'
                }`}
              >
                {t(label)}
              </button>
            ))}
          </nav>

          <div className="px-6 pb-10 space-y-3">
            <Link
              to={me ? account.to : '/signup'}
              style={{ transitionDelay: open ? '550ms' : '0ms' }}
              className={`block w-full bg-white text-black text-center rounded-full py-4 text-sm font-medium transition-opacity duration-700 ${EASE} ${
                open ? 'opacity-100' : 'opacity-0'
              }`}
            >
              {me ? account.label : t('authCreateAccount')}
            </Link>
            {!me && (
              <Link
                to="/login"
                style={{ transitionDelay: open ? '600ms' : '0ms' }}
                className={`block w-full border border-white/40 text-white text-center rounded-full py-4 text-sm font-medium transition-opacity duration-700 ${EASE} ${
                  open ? 'opacity-100' : 'opacity-0'
                }`}
              >
                {t('authLogin')}
              </Link>
            )}
          </div>
        </div>
      </div>
    </>
  )
}
