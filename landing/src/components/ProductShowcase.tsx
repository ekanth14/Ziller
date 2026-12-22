import React, { useState } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import {
  LineChart,
  Sliders,
  ShieldCheck,
  Database,
  Layers,
  ArrowUpRight,
  Bot,
  X,
  ExternalLink,
  Activity,
  CheckCircle2,
  TrendingDown,
  TrendingUp,
  Cpu,
} from 'lucide-react';
import zillersEmblem from '../assets/emblem.png';
import { GATES } from '../lib/gates';
import { useDialog } from '../lib/useDialog';

interface ShowcasePanel {
  id: string;
  modNum: string;
  title: string;
  icon: React.ElementType;
  desc: string;
  metric: string;
  submetric: string;
  telemetry: {
    label: string;
    value: string;
  }[];
  workingWindowNotes: string;
  targetAnchor?: string;
}

export const ProductShowcase: React.FC = () => {
  const [selectedPanel, setSelectedPanel] = useState<ShowcasePanel | null>(null);
  const dialog = useDialog(selectedPanel !== null, () => setSelectedPanel(null));

  const panels: ShowcasePanel[] = [
    {
      id: 'strat-research',
      modNum: 'MOD 01',
      title: 'Quantitative Strategy Research',
      icon: LineChart,
      desc: 'Systematic statistical validation utilizing the Deflated Sharpe Ratio (DSR) to control for data-snooping bias across multiple trial iterations.',
      metric: 'DSR ≥ 0.95',
      submetric: 'NEEDED TO PASS',
      telemetry: [
        { label: 'Pass mark', value: 'Deflated Sharpe Ratio of 0.95 or more' },
        { label: 'Trials', value: 'Every variant tested counts against the score' },
        { label: 'Costs', value: 'Fees, slippage and Indian crypto tax' },
        { label: 'Out of sample', value: 'Walk-forward windows' },
      ],
      workingWindowNotes: 'The more variants you try, the more likely one looks good by luck. The Deflated Sharpe Ratio discounts the result for that before a strategy can pass.',
      targetAnchor: '#technology',
    },
    {
      id: 'market-overview',
      modNum: 'MOD 02',
      title: 'Crypto Market Overview',
      icon: Database,
      desc: 'Live prices for 100+ crypto pairs, compared across Binance, Coinbase and Kraken.',
      metric: '100+ PAIRS',
      submetric: '3 EXCHANGES COMPARED',
      telemetry: [
        { label: 'WebSocket Feeds', value: 'Binance, Coinbase, Kraken' },
        { label: 'Stale after', value: '5 seconds without an update' },
        { label: 'Price check', value: 'Marked unverified when exchanges differ by 1%' },
        { label: 'Tracked Assets', value: 'BTC, ETH, SOL, XRP, DOGE and more' },
      ],
      workingWindowNotes: 'A price that only one exchange shows is not trusted. Feeds that go quiet or disagree are flagged and stop new trades.',
      targetAnchor: '#platform',
    },
    {
      id: 'algo-systems',
      modNum: 'MOD 03',
      title: 'Algorithmic Trading Systems',
      icon: Sliders,
      desc: 'Fixed rules that run on every closed candle: Smart Money Concepts (SMC), Fair Value Gaps (FVG), liquidity sweeps and VWAP mean reversion.',
      metric: '< 1 ms',
      submetric: 'RULE CHECK TIME',
      telemetry: [
        { label: 'Rule check, median', value: '0.089 ms' },
        { label: 'Rule check, 99th percentile', value: '0.304 ms' },
        { label: 'Not included', value: 'Network time to the exchange' },
        { label: 'Output', value: 'A score and an action, with the reasons' },
      ],
      workingWindowNotes: 'The same candles always give the same answer. The timings cover the rule check on your computer; an order still has to travel to the exchange.',
      targetAnchor: '#technology',
    },
    {
      id: 'laya-reasoning',
      modNum: 'MOD 04',
      title: 'Laya AI Deliberative Reasoning',
      icon: Bot,
      desc: 'Proposed multi-agent local LLM committee that debates candidate proposals with strict JSON schema compliance before risk submission.',
      metric: 'LOCAL LLM',
      submetric: 'EXPLAINABLE AUDIT',
      telemetry: [
        { label: 'Deliberation Agents', value: 'Technical, Liquidity, Macro, Auditor' },
        { label: 'Runs on', value: 'Ollama, on your own computer' },
        { label: 'If it is slow or offline', value: 'Stands aside' },
        { label: 'Answer format', value: 'Checked against a fixed JSON schema' },
      ],
      workingWindowNotes: 'The model can argue against a trade or agree with it, but it cannot place one. Every proposal still goes through the risk governor.',
      targetAnchor: '#laya',
    },
    {
      id: 'risk-governor',
      modNum: 'MOD 05',
      title: '5-Gate Risk Governor',
      icon: ShieldCheck,
      desc: 'Five checks that must all pass before live trading can be switched on. If one is missing, the terminal stays on paper.',
      metric: '5 GATES',
      submetric: 'FAIL-CLOSED',
      telemetry: [
        ...GATES.map((gate, i) => ({ label: `Gate ${i + 1}: ${gate.name}`, value: gate.rule })),
      ],
      workingWindowNotes: 'The kill switch cancels open orders, closes positions and locks the engine until the admin signs in again.',
      targetAnchor: '#risk',
    },
    {
      id: 'trade-automation',
      modNum: 'MOD 06',
      title: 'Trading Automation Overview',
      icon: Layers,
      desc: 'Paper-first forward execution engine with persistent restart-safe state, protective stop synchronization, and loss cooldown limiters.',
      metric: 'PAPER',
      submetric: 'BY DEFAULT',
      telemetry: [
        { label: 'Largest position', value: '5% of the account' },
        { label: 'Leverage', value: 'None: spot only' },
        { label: 'Open orders', value: '10 at most' },
        { label: 'Daily loss halt', value: '3% of the account' },
      ],
      workingWindowNotes: 'Paper trades use live prices with simulated money. Positions and stops are saved, so a restart picks up where it left off.',
      targetAnchor: '#platform',
    },
  ];

  return (
    <section id="platform" className="relative py-24 px-4 md:px-8 max-w-7xl mx-auto">
      {/* Section Header */}
      <div className="flex flex-col items-center text-center max-w-3xl mx-auto mb-16">
        <span className="font-mono text-[10px] md:text-xs tracking-[0.25em] text-[#A2A2A8] uppercase mb-3">
          Platform Architecture · Interactive Modules
        </span>
        <h2 className="text-3xl md:text-5xl font-semibold tracking-tight text-metallic">
          Institutional research software. Designed for discipline.
        </h2>
        <p className="mt-4 text-sm md:text-base text-[#A2A2A8] leading-relaxed">
          An integrated environment uniting microsecond algorithmic execution with deep deliberative artificial intelligence and sovereign risk controls.
          Select a card to see how each part works.
        </p>
      </div>

      {/* Grid of Institutional Showcase Cards */}
      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-5">
        {panels.map((panel, idx) => {
          const Icon = panel.icon;
          return (
            <motion.div
              key={panel.id}
              initial={{ opacity: 0, y: 30 }}
              whileInView={{ opacity: 1, y: 0 }}
              viewport={{ once: true, margin: '-60px' }}
              transition={{ duration: 0.5, delay: idx * 0.08 }}
              onClick={() => setSelectedPanel(panel)}
              className="p-6 rounded-2xl border border-[#38383C] bg-[#151515] flex flex-col justify-between glow-card relative overflow-hidden group cursor-pointer hover:border-[#D8D8DC] hover:shadow-2xl hover:shadow-black/90 transition-all duration-300"
            >
              {/* Subtle top light reflection */}
              <div className="absolute top-0 inset-x-0 h-[1px] bg-gradient-to-r from-transparent via-[#4D4D51] to-transparent opacity-50 group-hover:opacity-100 transition-opacity" />

              <div>
                <div className="flex items-center justify-between mb-4">
                  <div className="w-10 h-10 rounded-xl bg-[#222224] border border-[#4D4D51] flex items-center justify-center text-[#D8D8DC] group-hover:text-white group-hover:border-white transition-colors">
                    <Icon className="w-5 h-5" />
                  </div>
                  <span className="font-mono text-[10px] text-[#A2A2A8] tracking-widest uppercase">
                    {panel.modNum}
                  </span>
                </div>

                <h3 className="text-lg font-medium text-[#F4F4F5] group-hover:text-white tracking-tight mb-2 transition-colors">
                  {panel.title}
                </h3>
                <p className="text-xs md:text-sm text-[#A2A2A8] leading-relaxed mb-6">
                  {panel.desc}
                </p>
              </div>

              {/* Card Footer with Functional Interactive Arrow */}
              <div className="pt-4 border-t border-[#38383C] flex items-center justify-between font-mono">
                <div>
                  <div className="text-xs font-semibold text-[#F4F4F5]">{panel.metric}</div>
                  <div className="text-[9px] text-[#A2A2A8] tracking-wider">{panel.submetric}</div>
                </div>

                {/* Arrow Trigger Button */}
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    setSelectedPanel(panel);
                  }}
                  title={`More about ${panel.title}`}
                  className="w-8 h-8 rounded-full bg-[#222224] border border-[#4D4D51] flex items-center justify-center text-[#D8D8DC] hover:bg-white hover:text-[#050505] hover:border-white hover:scale-110 active:scale-95 transition-all shadow-md group-hover:border-[#D8D8DC]"
                  aria-label={`More about ${panel.title}`}
                  aria-haspopup="dialog"
                >
                  <ArrowUpRight className="w-4 h-4 transition-transform group-hover:translate-x-0.5 group-hover:-translate-y-0.5" />
                </button>
              </div>
            </motion.div>
          );
        })}
      </div>

      {/* Illustrative Disclaimer */}
      <div className="mt-8 text-center">
        <span className="font-mono text-[10px] text-[#A2A2A8]/60 tracking-wider uppercase">
          Select a card for details
        </span>
      </div>

      {/* Interactive Working Window Modal */}
      <AnimatePresence>
        {selectedPanel && (
          <div
            className="fixed inset-0 z-50 flex items-center justify-center p-4 sm:p-6 bg-black/85 backdrop-blur-xl"
            onMouseDown={(e) => {
              if (e.target === e.currentTarget) setSelectedPanel(null);
            }}
          >
            <motion.div
              ref={dialog}
              role="dialog"
              aria-modal="true"
              aria-labelledby="module-title"
              tabIndex={-1}
              initial={{ opacity: 0, scale: 0.95, y: 20 }}
              animate={{ opacity: 1, scale: 1, y: 0 }}
              exit={{ opacity: 0, scale: 0.95, y: 20 }}
              transition={{ duration: 0.25 }}
              className="relative w-full max-w-3xl max-h-[90vh] overflow-y-auto rounded-3xl border border-[#4D4D51] bg-[#090909] shadow-2xl shadow-black focus:outline-none"
            >
              {/* Window Header */}
              <div className="flex items-center justify-between px-5 py-3.5 border-b border-[#38383C] bg-[#151515]">
                <div className="flex items-center gap-3">
                  <div className="flex items-center gap-1.5">
                    <div className="w-3 h-3 rounded-full bg-[#38383C]" />
                    <div className="w-3 h-3 rounded-full bg-[#38383C]" />
                    <div className="w-3 h-3 rounded-full bg-[#38383C]" />
                  </div>
                  <div className="h-4 w-[1px] bg-[#38383C] mx-1" />
                  <img src={zillersEmblem} alt="ZILLERS" className="w-4 h-4 object-contain rounded" />
                  <span className="font-mono text-xs font-bold tracking-wider text-white uppercase">
                    {selectedPanel.modNum} // {selectedPanel.title}
                  </span>
                </div>

                <button
                  type="button"
                  onClick={() => setSelectedPanel(null)}
                  className="p-1.5 rounded-lg text-[#A2A2A8] hover:text-white hover:bg-[#222224] transition-colors"
                  aria-label="Close"
                >
                  <X className="w-4 h-4" />
                </button>
              </div>

              {/* Modal Body */}
              <div className="p-6 space-y-6 max-h-[80vh] overflow-y-auto">
                <div className="space-y-2">
                  <span className="text-[10px] font-mono tracking-widest text-[#A2A2A8] uppercase">
                    HOW IT WORKS
                  </span>
                  <h3 id="module-title" className="text-xl sm:text-2xl font-semibold text-white tracking-tight">
                    {selectedPanel.title}
                  </h3>
                  <p className="text-xs sm:text-sm text-[#A2A2A8] leading-relaxed">
                    {selectedPanel.desc}
                  </p>
                </div>

                {/* Telemetry Matrix */}
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 font-mono">
                  {selectedPanel.telemetry.map((t, i) => (
                    <div key={i} className="p-3.5 rounded-xl border border-[#38383C] bg-[#151515] flex flex-col justify-between">
                      <span className="text-[10px] text-[#A2A2A8]">{t.label}</span>
                      <span className="text-xs font-bold text-white mt-1">{t.value}</span>
                    </div>
                  ))}
                </div>

                {/* Working Window Notes Dossier */}
                <div className="rounded-2xl border border-[#222224] bg-[#050505] p-4 text-xs font-mono text-[#D8D8DC] space-y-2 leading-relaxed">
                  <div className="flex items-center gap-2 text-white font-bold text-[11px]">
                    <CheckCircle2 className="w-4 h-4 text-emerald-400" />
                    <span>WHY IT MATTERS</span>
                  </div>
                  <p className="text-[#A2A2A8] text-[11px]">
                    {selectedPanel.workingWindowNotes}
                  </p>
                </div>

                {/* Action Controls */}
                <div className="pt-4 border-t border-[#222224] flex flex-col sm:flex-row justify-between items-center gap-3">
                  <a
                    href="/setup"
                    className="w-full sm:w-auto inline-flex items-center justify-center gap-2 px-5 py-2.5 rounded-full bg-[#F4F4F5] text-[#050505] text-xs font-semibold uppercase tracking-wider hover:bg-white transition-all shadow hover:scale-[1.02]"
                  >
                    <span>Run it on your computer</span>
                    <ExternalLink className="w-3.5 h-3.5" />
                  </a>

                  <button
                    type="button"
                    onClick={() => setSelectedPanel(null)}
                    className="w-full sm:w-auto px-5 py-2.5 rounded-full border border-[#4D4D51] bg-[#151515] text-[#A2A2A8] hover:text-white hover:border-white text-xs font-mono uppercase tracking-wider transition-all"
                  >
                    Close
                  </button>
                </div>
              </div>
            </motion.div>
          </div>
        )}
      </AnimatePresence>
    </section>
  );
};
