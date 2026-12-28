// Copyright (c) 2026 Ankan Ghosh
// All rights reserved.

import { FarmerProvider } from './farmer/FarmerContext'
import Hero from './Hero'
import HelpsYou from './sections/HelpsYou'
import InTheField from './sections/InTheField'
import HowItWorks from './sections/HowItWorks'
import Impact from './sections/Impact'
import District from './sections/District'
import FinalCta from './sections/FinalCta'

/** The language chosen here is the one sign-up starts in (both read LANG_KEY). */
export default function Landing() {
  return (
    <FarmerProvider>
      {/* Cream behind every section, so where two cream sections meet on a
          fraction of a pixel no hairline of the bare page shows through. */}
      {/* Tamil and Malayalam words can be wider than a phone's column: one
          breaks inside its box, and never pushes the page wider. */}
      <div className="bg-[#f6f1e6] [overflow-wrap:anywhere]">
        <Hero />
        <HelpsYou />
        <InTheField />
        <HowItWorks />
        <Impact />
        <District />
        <FinalCta />
      </div>
    </FarmerProvider>
  )
}
