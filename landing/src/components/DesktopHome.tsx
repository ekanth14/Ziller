import React from 'react';
import { MotionConfig } from 'framer-motion';
import { Navigation } from './Navigation';
import { Hero } from './Hero';
import { ProductShowcase } from './ProductShowcase';
import { TerminalGallery } from './TerminalGallery';
import { Introduction } from './Introduction';
import { CoreCapabilities } from './CoreCapabilities';
import { ArchitecturePipeline } from './ArchitecturePipeline';
import { LayaAISection } from './LayaAISection';
import { RiskPhilosophy } from './RiskPhilosophy';
import { FreePhilosophy } from './FreePhilosophy';
import { SetupGuide } from './SetupGuide';
import { FAQ } from './FAQ';
import { ZienOrganisation } from './ZienOrganisation';
import { Collaborate } from './Collaborate';
import { Footer } from './Footer';
import { useHashScroll } from '../lib/useHashScroll';

const DesktopHome: React.FC = () => {
  useHashScroll();
  return (
    <MotionConfig reducedMotion="user">
      <div className="min-h-screen bg-[#050505] text-[#F4F4F5] selection:bg-[#38383C] selection:text-white relative overflow-x-hidden font-sans">
        <Navigation />
        <main>
          <Hero />
          <ProductShowcase />
          <TerminalGallery />
          <Introduction />
          <CoreCapabilities />
          <ArchitecturePipeline />
          <LayaAISection />
          <RiskPhilosophy />
          <FreePhilosophy />
          <SetupGuide isStandalone={false} />
          <FAQ />
          <ZienOrganisation />
          <Collaborate isStandalone={false} />
        </main>
        <Footer />
      </div>
    </MotionConfig>
  );
};

export default DesktopHome;
