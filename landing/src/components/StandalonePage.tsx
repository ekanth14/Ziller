import React from 'react';
import { MotionConfig } from 'framer-motion';
import { ArrowLeft } from 'lucide-react';
import { SetupGuide } from './SetupGuide';
import { Collaborate } from './Collaborate';
import { Footer } from './Footer';
import zillersEmblem from '../assets/emblem.png';

interface StandalonePageProps {
  page: 'setup' | 'collaborate';
  onHome: (event: React.MouseEvent) => void;
}

/** The /setup and /collaborate pages: one section with a bar that leads back to the overview. */
const StandalonePage: React.FC<StandalonePageProps> = ({ page, onHome }) => (
  <MotionConfig reducedMotion="user">
    <div className="min-h-screen bg-[#050505] text-[#F4F4F5] selection:bg-[#38383C] selection:text-white relative overflow-x-hidden font-sans">
      <header className="fixed top-5 inset-x-0 z-50 flex justify-center px-4 pointer-events-none">
        <nav
          aria-label="Main"
          className="pointer-events-auto flex items-center justify-between gap-6 px-4 py-2.5 rounded-full border bg-[#151515]/90 border-[#4D4D51] shadow-2xl backdrop-blur-xl max-w-fit w-full"
        >
          <a
            href="/"
            onClick={onHome}
            className="flex items-center gap-2 text-xs font-mono text-[#A2A2A8] hover:text-[#F4F4F5] transition-colors"
          >
            <ArrowLeft className="w-3.5 h-3.5" />
            <span>Back to overview</span>
          </a>
          <a href="/" onClick={onHome} className="flex items-center gap-2 px-2">
            <img src={zillersEmblem} alt="" className="w-5 h-5 object-contain rounded-md opacity-90" />
            <span className="font-mono text-xs font-semibold tracking-widest text-[#F4F4F5] uppercase">ZILLERS</span>
          </a>
        </nav>
      </header>
      <main>{page === 'setup' ? <SetupGuide isStandalone /> : <Collaborate isStandalone />}</main>
      <Footer />
    </div>
  </MotionConfig>
);

export default StandalonePage;
