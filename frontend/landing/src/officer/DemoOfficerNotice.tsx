// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { Link } from 'react-router-dom'
import { useOT } from './lang'

/** What stands where a button would change something, for the demo officer.
 *
 *  The shared demo officer is every visitor at once: a verdict one of them
 *  gave, in their own words, was the expert's answer on the next visitor's
 *  field. So it sees every form an officer fills in and sends none of them;
 *  the server refuses each one either way (backend auth.refuse_demo). `say` is
 *  the sentence for this place, and the button is the way to an account that
 *  can. */
export default function DemoOfficerNotice({ say = 'offDemoOfficerCaseReadOnly', className = '' }: {
  say?: string; className?: string
}) {
  const { t } = useOT()
  return (
    <div className={`rounded-xl bg-white p-3 ring-1 ring-soil-dark/10 ${className}`}>
      <p className="text-[13px] text-soil-dark/80">{t(say)}</p>
      <Link to="/signup/expert"
        className="mt-3 flex min-h-[48px] w-full items-center justify-center rounded-[24px] bg-[#1d4a2c] px-4 py-2 text-center text-[15px] leading-snug font-semibold text-white hover:bg-[#245a35]">
        {t('offRegisterOfficer')}
      </Link>
    </div>
  )
}
