import React, { useState } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import {
  Activity,
  Shield,
  Bot,
  Layers,
  ArrowUpRight,
  Minus,
  CheckCircle2,
  Lock,
  Cpu,
  BarChart2,
  Sliders,
  ExternalLink,
} from 'lucide-react';
import zillersEmblem from '../assets/emblem.png';
import { GATES } from '../lib/gates';

interface TerminalTab {
  id: string;
  name: string;
  badge: string;
  desc: string;
}

const TABS: TerminalTab[] = [
  {
    id: 'tactical',
    name: 'Tactical Workspace & Candles',
    badge: 'CHART',
    desc: 'Real-time multi-exchange candlestick charting, order book depth and the Laya AI review.',
  },
  {
    id: 'strategy',
    name: 'Alpha Strategy Fleet',
    badge: '4 RULE SETS',
    desc: 'Autonomous quantitative strategies using Smart Money Concepts (SMC), FVG, VWAP reversion and volatility breakouts.',
  },
  {
    id: 'orderbook',
    name: 'Market Depth & Timing',
    badge: '3 EXCHANGES',
    desc: 'Best bid and ask compared across Binance, Coinbase and Kraken, and how long a decision takes.',
  },
  {
    id: 'laya',
    name: 'Laya AI Deliberation Room',
    badge: 'LOCAL LLM',
    desc: 'Multi-agent consensus debate chamber evaluating macro risk, liquidity stress, and trade validity.',
  },
  {
    id: 'governor',
    name: '5-Gate Risk Governor',
    badge: 'FAIL-CLOSED',
    desc: 'The five checks that must pass before live trading, and the emergency kill switch.',
  },
];

export const TerminalGallery: React.FC = () => {
  const [activeTab, setActiveTab] = useState<string>('tactical');

  return (
    <section className="relative py-24 px-4 md:px-8 max-w-7xl mx-auto border-t border-[#38383C]/40 bg-[#050505]">
      {/* Background illumination */}
      <div className="absolute inset-0 pointer-events-none overflow-hidden">
        <div className="absolute top-1/3 left-1/2 -translate-x-1/2 w-[800px] h-[350px] bg-white/[0.02] blur-[120px] rounded-full" />
      </div>

      <div className="relative z-10">
        {/* Section Heading */}
        <div className="flex flex-col items-center text-center max-w-3xl mx-auto mb-12">
          <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full border border-[#4D4D51] bg-[#151515] text-[11px] font-mono tracking-wider uppercase text-[#D8D8DC] mb-4">
            <BarChart2 className="w-3.5 h-3.5 text-[#F4F4F5]" />
            <span>Inside the terminal</span>
          </div>

          <h2 className="text-3xl sm:text-5xl font-semibold tracking-tight text-metallic">
            A walk through the screens.
          </h2>

          <p className="mt-4 text-sm sm:text-base text-[#A2A2A8] leading-relaxed">
            What you see after you install ZILLERS, drawn with example data.
          </p>

          {/* Interactive Navigation Tabs */}
          <div className="mt-8 flex flex-wrap items-center justify-center gap-2 p-1.5 rounded-2xl bg-[#090909] border border-[#38383C] max-w-fit">
            {TABS.map((tab) => (
              <button
                key={tab.id}
                type="button"
                onClick={() => setActiveTab(tab.id)}
                aria-pressed={activeTab === tab.id}
                className={`px-4 py-2 rounded-xl text-xs font-mono transition-all flex items-center gap-2 ${
                  activeTab === tab.id
                    ? 'bg-[#222224] text-[#F4F4F5] font-semibold border border-[#4D4D51] shadow-lg'
                    : 'text-[#A2A2A8] hover:text-[#F4F4F5] hover:bg-[#151515]'
                }`}
              >
                <span>{tab.name}</span>
                <span
                  className={`text-[9px] px-1.5 py-0.5 rounded ${
                    activeTab === tab.id
                      ? 'bg-[#151515] text-[#D8D8DC]'
                      : 'bg-[#151515] text-[#A2A2A8]/70'
                  }`}
                >
                  {tab.badge}
                </span>
              </button>
            ))}
          </div>
        </div>

        {/* Realistic Terminal Window Container */}
        <div className="relative rounded-3xl border border-[#4D4D51] bg-[#090909] shadow-[0_20px_70px_rgba(0,0,0,0.95)] overflow-hidden">
          {/* Mac/Linux Style Institutional Window Header */}
          <div className="flex flex-wrap items-center justify-between px-5 py-3.5 border-b border-[#38383C] bg-[#151515]">
            <div className="flex items-center gap-3">
              <div className="flex items-center gap-1.5">
                <div className="w-3 h-3 rounded-full bg-[#38383C] border border-[#4D4D51]" />
                <div className="w-3 h-3 rounded-full bg-[#38383C] border border-[#4D4D51]" />
                <div className="w-3 h-3 rounded-full bg-[#38383C] border border-[#4D4D51]" />
              </div>
              <div className="h-4 w-[1px] bg-[#38383C] mx-1" />
              <img
                src={zillersEmblem}
                alt="ZILLERS"
                className="w-5 h-5 object-contain rounded"
              />
              <span className="font-mono text-xs font-bold tracking-widest text-white uppercase">
                ZILLERS
              </span>
              <span className="hidden sm:inline-block px-2 py-0.5 rounded bg-[#222224] border border-[#38383C] text-[10px] font-mono text-[#D8D8DC]">
                EXAMPLE DATA
              </span>
            </div>

            <div className="flex items-center gap-4 text-xs font-mono text-[#A2A2A8]">
              <div className="flex items-center gap-1.5">
                <span className="w-2 h-2 rounded-full bg-emerald-400 animate-pulse" />
                <span className="text-[#F4F4F5]">PAPER MODE</span>
              </div>
              <span className="hidden md:inline text-[#A2A2A8]">RULE CHECK: 0.089 ms</span>
              <a
                href="/setup"
                className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full bg-[#F4F4F5] text-[#050505] text-[11px] font-semibold tracking-wider hover:bg-white transition-all shadow"
              >
                <span>Run it yourself</span>
                <ExternalLink className="w-3 h-3" />
              </a>
            </div>
          </div>

          {/* Window Viewport Area */}
          <div className="p-4 sm:p-6 bg-[#090909] min-h-[500px]">
            <AnimatePresence mode="wait">
              {/* TAB 1: TACTICAL WORKSPACE */}
              {activeTab === 'tactical' && (
                <motion.div
                  key="tactical"
                  initial={{ opacity: 0, y: 10 }}
                  animate={{ opacity: 1, y: 0 }}
                  exit={{ opacity: 0, y: -10 }}
                  transition={{ duration: 0.3 }}
                  className="space-y-4"
                >
                  {/* Top Metric Strip */}
                  <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
                    <div className="p-3.5 rounded-xl border border-[#38383C] bg-[#151515]">
                      <div className="text-[10px] font-mono text-[#A2A2A8] flex justify-between">
                        <span>PORTFOLIO NAV</span>
                        <span className="text-emerald-400">EXAMPLE</span>
                      </div>
                      <div className="mt-1 font-mono text-xl font-bold text-white">$10,000.00</div>
                      <div className="mt-1 text-[9px] font-mono text-[#A2A2A8]">PAPER RESEARCH ACCOUNT</div>
                    </div>

                    <div className="p-3.5 rounded-xl border border-[#38383C] bg-[#151515]">
                      <div className="text-[10px] font-mono text-[#A2A2A8] flex justify-between">
                        <span>OPEN POSITIONS / MTM</span>
                        <span className="text-[#D8D8DC]">SPOT L1</span>
                      </div>
                      <div className="mt-1 font-mono text-xl font-bold text-white">0 <span className="text-xs text-emerald-400 font-normal">$0.00</span></div>
                      <div className="mt-1 text-[9px] font-mono text-[#A2A2A8]">FIFO LOTS ACTIVE</div>
                    </div>

                    <div className="p-3.5 rounded-xl border border-[#38383C] bg-[#151515]">
                      <div className="text-[10px] font-mono text-[#A2A2A8] flex justify-between">
                        <span>RISK LIMITS</span>
                        <span className="text-[#D8D8DC]">SPOT ONLY</span>
                      </div>
                      <div className="mt-1 font-mono text-xl font-bold text-white">5% <span className="text-xs text-[#A2A2A8]">/ 3%</span></div>
                      <div className="mt-1 text-[9px] font-mono text-[#A2A2A8]">LARGEST POSITION / DAILY LOSS HALT</div>
                    </div>

                    <div className="p-3.5 rounded-xl border border-[#38383C] bg-[#151515]">
                      <div className="text-[10px] font-mono text-[#A2A2A8] flex justify-between">
                        <span>LATEST MODEL SIGNAL</span>
                        <span className="text-[#D8D8DC]">BTCUSDT</span>
                      </div>
                      <div className="mt-1 font-mono text-xl font-bold text-[#D8D8DC] flex items-center gap-1">
                        <Minus className="w-5 h-5" />
                        <span>STAND ASIDE</span>
                      </div>
                      <div className="mt-1 text-[9px] font-mono text-[#A2A2A8]">NO TRADE · EXAMPLE</div>
                    </div>
                  </div>

                  {/* Main Grid: Chart + Orderbook + Laya Signal */}
                  <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
                    {/* Candlestick Chart Window (7 cols) */}
                    <div className="lg:col-span-7 rounded-2xl border border-[#38383C] bg-[#151515] p-4 flex flex-col justify-between">
                      <div className="flex items-center justify-between pb-3 border-b border-[#222224] text-xs font-mono">
                        <div className="flex items-center gap-2">
                          <Activity className="w-4 h-4 text-[#D8D8DC]" />
                          <span className="font-bold text-white">PRICE ACTION & MARKET CONTEXT</span>
                        </div>
                        <div className="flex items-center gap-1.5 bg-[#090909] px-2.5 py-1 rounded-lg border border-[#38383C]">
                          <span className="text-white font-bold">ETHUSDT</span>
                          <span className="text-[#A2A2A8]">· 5m candles</span>
                        </div>
                      </div>

                      {/* Simulated High-Precision Candlestick Visualizer */}
                      <div className="h-64 lg:h-[23rem] my-3 [--candle:1] lg:[--candle:1.6] relative bg-[#090909] rounded-xl border border-[#222224] p-3 flex flex-col justify-between overflow-hidden">
                        {/* Background Grid Lines */}
                        <div className="absolute inset-0 bg-[linear-gradient(to_right,#222224_1px,transparent_1px),linear-gradient(to_bottom,#222224_1px,transparent_1px)] bg-[size:40px_30px] opacity-40" />

                        {/* Price Axis Overlay */}
                        <div className="relative z-10 flex justify-between text-[10px] font-mono text-[#A2A2A8]">
                          <span>HIGH: 2,284.50 USDT</span>
                          <span>VWAP: 2,268.20 USDT</span>
                          <span>LOW: 2,242.10 USDT</span>
                        </div>

                        {/* Simulated Candle Bars */}
                        <div className="relative z-10 flex items-end justify-between gap-1.5 h-44 lg:h-[18rem] px-2">
                          {[
                            { h: 48, up: true, wickTop: 6, wickBot: 8 },
                            { h: 62, up: true, wickTop: 4, wickBot: 12 },
                            { h: 35, up: false, wickTop: 10, wickBot: 5 },
                            { h: 78, up: true, wickTop: 8, wickBot: 15 },
                            { h: 90, up: true, wickTop: 12, wickBot: 6 },
                            { h: 45, up: false, wickTop: 15, wickBot: 10 },
                            { h: 70, up: false, wickTop: 8, wickBot: 12 },
                            { h: 85, up: true, wickTop: 5, wickBot: 8 },
                            { h: 110, up: true, wickTop: 14, wickBot: 18 },
                            { h: 95, up: false, wickTop: 10, wickBot: 8 },
                            { h: 60, up: false, wickTop: 6, wickBot: 14 },
                            { h: 80, up: true, wickTop: 12, wickBot: 6 },
                            { h: 105, up: true, wickTop: 10, wickBot: 10 },
                            { h: 72, up: false, wickTop: 15, wickBot: 5 },
                            { h: 92, up: false, wickTop: 8, wickBot: 12 },
                            { h: 125, up: true, wickTop: 15, wickBot: 20 },
                          ].map((c, i) => (
                            <div key={i} className="flex-1 flex flex-col items-center justify-end h-full">
                              {/* Top Wick */}
                              <div
                                className={`w-[1px] ${c.up ? 'bg-emerald-400' : 'bg-rose-400'}`}
                                style={{ height: `calc(${c.wickTop}px * var(--candle))` }}
                              />
                              {/* Candle Body */}
                              <div
                                className={`w-full rounded-sm ${
                                  c.up ? 'bg-emerald-500/80 border border-emerald-400' : 'bg-rose-500/80 border border-rose-400'
                                }`}
                                style={{ height: `calc(${c.h}px * var(--candle))` }}
                              />
                              {/* Bottom Wick */}
                              <div
                                className={`w-[1px] ${c.up ? 'bg-emerald-400' : 'bg-rose-400'}`}
                                style={{ height: `calc(${c.wickBot}px * var(--candle))` }}
                              />
                            </div>
                          ))}
                        </div>

                        {/* SMC / FVG Imbalance Box Annotation */}
                        <div className="absolute top-16 right-16 px-2.5 py-1 rounded bg-white/10 border border-[#4D4D51] backdrop-blur-md text-[9px] font-mono text-white flex items-center gap-1.5 z-20">
                          <span className="w-1.5 h-1.5 rounded-full bg-emerald-400" />
                          <span>BULLISH FVG IMBALANCE: 2,263.40</span>
                        </div>

                        <div className="relative z-10 flex justify-between text-[9px] font-mono text-[#A2A2A8] pt-2 border-t border-[#222224]">
                          <span>18:00 UTC</span>
                          <span>18:30 UTC</span>
                          <span>19:00 UTC</span>
                          <span>19:30 UTC</span>
                          <span>20:00 UTC</span>
                        </div>
                      </div>
                    </div>

                    {/* Right Column: depth and Laya review (5 cols) */}
                    <div className="lg:col-span-5 space-y-4">
                      {/* Order book */}
                      <div className="rounded-2xl border border-[#38383C] bg-[#151515] p-4 font-mono">
                        <div className="flex justify-between items-center pb-2 mb-3 border-b border-[#222224] text-xs">
                          <span className="font-bold text-white">MARKET DEPTH (ORDER BOOK)</span>
                          <span className="text-[10px] text-emerald-400">EXAMPLE</span>
                        </div>

                        {/* Asks (Sell Orders) */}
                        <div className="space-y-1 text-[11px]">
                          {[
                            { price: '2264.18', size: '3.40', depth: 25 },
                            { price: '2263.93', size: '6.25', depth: 45 },
                            { price: '2263.68', size: '11.10', depth: 75 },
                            { price: '2263.43', size: '18.42', depth: 95 },
                          ].map((a, i) => (
                            <div key={i} className="flex justify-between items-center relative py-0.5 px-2 rounded">
                              <div
                                className="absolute right-0 top-0 bottom-0 bg-rose-500/15 rounded"
                                style={{ width: `${a.depth}%` }}
                              />
                              <span className="text-rose-400 z-10">{a.price}</span>
                              <span className="text-[#A2A2A8] z-10">{a.size} ETH</span>
                            </div>
                          ))}
                        </div>

                        {/* Midpoint Spread */}
                        <div className="my-2 py-1 px-3 rounded-lg bg-[#090909] border border-[#222224] flex justify-between items-center text-[10px]">
                          <span className="text-[#A2A2A8]">SPREAD: 0.01 USDT (0.000%)</span>
                          <span className="text-white font-bold">MID: 2263.43 USDT</span>
                        </div>

                        {/* Bids (Buy Orders) */}
                        <div className="space-y-1 text-[11px]">
                          {[
                            { price: '2263.42', size: '14.82', depth: 90 },
                            { price: '2263.17', size: '8.40', depth: 60 },
                            { price: '2262.92', size: '5.15', depth: 40 },
                            { price: '2262.67', size: '2.90', depth: 20 },
                          ].map((b, i) => (
                            <div key={i} className="flex justify-between items-center relative py-0.5 px-2 rounded">
                              <div
                                className="absolute left-0 top-0 bottom-0 bg-emerald-500/15 rounded"
                                style={{ width: `${b.depth}%` }}
                              />
                              <span className="text-emerald-400 z-10">{b.price}</span>
                              <span className="text-[#A2A2A8] z-10">{b.size} ETH</span>
                            </div>
                          ))}
                        </div>
                      </div>

                      {/* Laya AI Deliberative Recommendation Box */}
                      <div className="rounded-2xl border border-[#38383C] bg-[#151515] p-4 font-mono">
                        <div className="flex justify-between items-center pb-2 mb-2 border-b border-[#222224] text-xs">
                          <span className="font-bold text-white flex items-center gap-1.5">
                            <Bot className="w-3.5 h-3.5 text-[#D8D8DC]" />
                            LAYA DELIBERATIVE SIGNAL
                          </span>
                          <span className="text-[10px] text-[#A2A2A8]">LOCAL WEIGHTS</span>
                        </div>

                        <div className="flex items-center gap-3 my-2">
                          <div className="w-10 h-10 rounded-xl bg-white/[0.06] border border-[#4D4D51] flex items-center justify-center text-[#D8D8DC]">
                            <Minus className="w-5 h-5" />
                          </div>
                          <div>
                            <div className="text-xs font-bold text-white">VERDICT: STAND ASIDE</div>
                            <div className="text-[10px] text-[#A2A2A8]">ETHUSDT · long entry rejected</div>
                          </div>
                        </div>

                        <p className="text-[11px] text-[#A2A2A8] leading-snug mt-2 pt-2 border-t border-[#222224]">
                          Thesis: Negative Cumulative Volume Delta (CVD) divergence against 2,284 resistance with liquidity pools swept below 2,242.
                        </p>
                      </div>
                    </div>
                  </div>
                </motion.div>
              )}

              {/* TAB 2: ALPHA STRATEGY FLEET */}
              {activeTab === 'strategy' && (
                <motion.div
                  key="strategy"
                  initial={{ opacity: 0, y: 10 }}
                  animate={{ opacity: 1, y: 0 }}
                  exit={{ opacity: 0, y: -10 }}
                  transition={{ duration: 0.3 }}
                  className="space-y-4"
                >
                  <div className="p-4 rounded-2xl border border-[#38383C] bg-[#151515]">
                    <h3 className="text-base font-semibold text-white tracking-tight mb-2">
                      Autonomous Strategy Engines · Execution Fleet
                    </h3>
                    <p className="text-xs text-[#A2A2A8] leading-relaxed mb-4">
                      Each strategy trades its own share of the paper account, with the same risk checks,
                      order limits and protective stops.
                    </p>

                    <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                      {[
                        { name: 'Smart Money Concepts (SMC)', desc: 'Finds order blocks and liquidity sweeps on closed candles' },
                        { name: 'Fair Value Gap (FVG) Momentum', desc: 'Looks for three-candle gaps and waits for price to return' },
                        { name: 'VWAP Mean Reversion (Z-Score)', desc: 'Measures how far price has stretched from its volume-weighted average' },
                        { name: 'Volatility Breakout', desc: 'Enters when price leaves a quiet range with rising volatility' },
                      ].map((strat, i) => (
                        <div key={i} className="p-4 rounded-xl border border-[#38383C] bg-[#090909] font-mono space-y-2">
                          <div className="flex justify-between items-center">
                            <span className="text-sm font-bold text-white">{strat.name}</span>
                            <span className="px-2 py-0.5 rounded text-[10px] bg-emerald-400/10 text-emerald-400 border border-emerald-400/30">
                              PAPER
                            </span>
                          </div>
                          <p className="text-[11px] text-[#A2A2A8]">{strat.desc}</p>
                        </div>
                      ))}
                    </div>
                  </div>
                </motion.div>
              )}

              {/* TAB 3: MARKET DEPTH */}
              {activeTab === 'orderbook' && (
                <motion.div
                  key="orderbook"
                  initial={{ opacity: 0, y: 10 }}
                  animate={{ opacity: 1, y: 0 }}
                  exit={{ opacity: 0, y: -10 }}
                  transition={{ duration: 0.3 }}
                  className="space-y-4"
                >
                  <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
                    <div className="md:col-span-2 p-4 rounded-2xl border border-[#38383C] bg-[#151515]">
                      <h4 className="text-sm font-semibold text-white mb-2">Aggregated Multi-Exchange Liquidity Depth</h4>
                      <p className="text-xs text-[#A2A2A8] mb-4">
                        Public spot feeds from Binance, Coinbase and Kraken, side by side. Example prices.
                      </p>
                      <div className="h-64 rounded-xl bg-[#090909] border border-[#222224] p-4 flex flex-col justify-between font-mono text-xs">
                        <div className="flex justify-between text-[#A2A2A8] pb-2 border-b border-[#222224]">
                          <span>EXCHANGE</span>
                          <span>BEST BID</span>
                          <span>BEST ASK</span>
                          <span>SPREAD</span>
                          <span>WEIGHT</span>
                        </div>
                        <div className="space-y-3 py-2">
                          <div className="flex justify-between items-center">
                            <span className="text-white font-bold">BINANCE</span>
                            <span className="text-emerald-400">2263.42</span>
                            <span className="text-rose-400">2263.43</span>
                            <span className="text-[#A2A2A8]">0.01 (0.00%)</span>
                            <span className="text-white">52%</span>
                          </div>
                          <div className="flex justify-between items-center">
                            <span className="text-white font-bold">COINBASE</span>
                            <span className="text-emerald-400">2263.40</span>
                            <span className="text-rose-400">2263.44</span>
                            <span className="text-[#A2A2A8]">0.04 (0.00%)</span>
                            <span className="text-white">31%</span>
                          </div>
                          <div className="flex justify-between items-center">
                            <span className="text-white font-bold">KRAKEN</span>
                            <span className="text-emerald-400">2263.38</span>
                            <span className="text-rose-400">2263.45</span>
                            <span className="text-[#A2A2A8]">0.07 (0.00%)</span>
                            <span className="text-white">17%</span>
                          </div>
                        </div>
                        <div className="pt-2 border-t border-[#222224] flex justify-between text-[11px] text-[#A2A2A8]">
                          <span>MIDPOINT: <b className="text-white">2263.425 USDT</b></span>
                        </div>
                      </div>
                    </div>

                    <div className="p-4 rounded-2xl border border-[#38383C] bg-[#151515] flex flex-col justify-between">
                      <div>
                        <h4 className="text-sm font-semibold text-white mb-2">How long a decision takes</h4>
                        <div className="space-y-3 font-mono text-xs mt-4">
                          <div className="p-2.5 rounded-lg bg-[#090909] border border-[#222224]">
                            <span className="text-[#A2A2A8] text-[10px]">RULE CHECK, MEDIAN</span>
                            <div className="text-white font-bold">0.089 ms</div>
                          </div>
                          <div className="p-2.5 rounded-lg bg-[#090909] border border-[#222224]">
                            <span className="text-[#A2A2A8] text-[10px]">RULE CHECK, 99TH PERCENTILE</span>
                            <div className="text-white font-bold">0.304 ms</div>
                          </div>
                          <div className="p-2.5 rounded-lg bg-[#090909] border border-[#222224]">
                            <span className="text-[#A2A2A8] text-[10px]">AI REVIEW, TIME LIMIT</span>
                            <div className="text-white font-bold">200 ms, then it stands aside</div>
                          </div>
                          <div className="p-2.5 rounded-lg bg-[#090909] border border-[#222224]">
                            <span className="text-[#A2A2A8] text-[10px]">NETWORK TO THE EXCHANGE</span>
                            <div className="text-emerald-400 font-bold">Depends on your connection</div>
                          </div>
                        </div>
                      </div>
                      <div className="text-[10px] font-mono text-[#A2A2A8] mt-4">
                        Rule timings are from the project README. The rule check makes no network calls.
                      </div>
                    </div>
                  </div>
                </motion.div>
              )}

              {/* TAB 4: LAYA AI */}
              {activeTab === 'laya' && (
                <motion.div
                  key="laya"
                  initial={{ opacity: 0, y: 10 }}
                  animate={{ opacity: 1, y: 0 }}
                  exit={{ opacity: 0, y: -10 }}
                  transition={{ duration: 0.3 }}
                  className="space-y-4"
                >
                  <div className="p-4 sm:p-6 rounded-2xl border border-[#38383C] bg-[#151515]">
                    <div className="flex justify-between items-center pb-3 mb-4 border-b border-[#222224]">
                      <div>
                        <h4 className="text-sm font-semibold text-white">Laya Multi-Agent Deliberation Chamber</h4>
                        <p className="text-xs text-[#A2A2A8]">Example of a local AI review of a proposed long entry</p>
                      </div>
                      <span className="px-2.5 py-1 rounded bg-[#222224] border border-[#4D4D51] text-[10px] font-mono text-white">
                        MODEL: LOCAL, VIA OLLAMA
                      </span>
                    </div>

                    <div className="space-y-3 font-mono text-xs">
                      <div className="p-3 rounded-xl bg-[#090909] border border-[#222224] space-y-1">
                        <div className="flex justify-between text-[11px]">
                          <span className="text-cyan-400 font-bold">AGENT 01 // TECHNICAL ANALYST</span>
                          <span className="text-[#A2A2A8]">WEIGHT: 0.35</span>
                        </div>
                        <p className="text-[#D8D8DC]">
                          "Identified 4H Bearish Order Block at 2,284.00. Rejected there on a 3-candle sweep. A long here buys into resistance."
                        </p>
                      </div>

                      <div className="p-3 rounded-xl bg-[#090909] border border-[#222224] space-y-1">
                        <div className="flex justify-between text-[11px]">
                          <span className="text-emerald-400 font-bold">AGENT 02 // LIQUIDITY & SPREAD AUDITOR</span>
                          <span className="text-[#A2A2A8]">WEIGHT: 0.35</span>
                        </div>
                        <p className="text-[#D8D8DC]">
                          "The spread is tight at 0.01 USDT, so cost is not the problem. Depth below 2,262 is thin."
                        </p>
                      </div>

                      <div className="p-3 rounded-xl bg-[#090909] border border-[#222224] space-y-1">
                        <div className="flex justify-between text-[11px]">
                          <span className="text-amber-400 font-bold">AGENT 03 // MACRO REGIME VALIDATOR</span>
                          <span className="text-[#A2A2A8]">WEIGHT: 0.30</span>
                        </div>
                        <p className="text-[#D8D8DC]">
                          "BTC is falling and ETH is following it. That argues against a new long."
                        </p>
                      </div>

                      <div className="p-3.5 rounded-xl bg-white/[0.04] border border-[#4D4D51] flex justify-between items-center">
                        <div>
                          <span className="text-[10px] text-[#A2A2A8] uppercase">VERDICT</span>
                          <div className="text-sm font-bold text-white">LONG REJECTED · STAND ASIDE</div>
                        </div>
                        <span className="px-3 py-1 rounded-full bg-white/[0.06] text-[#D8D8DC] border border-[#4D4D51] text-xs font-bold">
                          NO ORDER
                        </span>
                      </div>
                    </div>
                  </div>
                </motion.div>
              )}

              {/* TAB 5: RISK GOVERNOR */}
              {activeTab === 'governor' && (
                <motion.div
                  key="governor"
                  initial={{ opacity: 0, y: 10 }}
                  animate={{ opacity: 1, y: 0 }}
                  exit={{ opacity: 0, y: -10 }}
                  transition={{ duration: 0.3 }}
                  className="space-y-4"
                >
                  <div className="p-4 sm:p-6 rounded-2xl border border-[#38383C] bg-[#151515]">
                    <div className="flex justify-between items-center pb-3 mb-4 border-b border-[#222224]">
                      <div>
                        <h4 className="text-sm font-semibold text-white">5-Gate Quantitative Risk Governor</h4>
                        <p className="text-xs text-[#A2A2A8]">All five must pass before live trading can be switched on</p>
                      </div>
                      <span className="px-2.5 py-1 rounded bg-rose-500/20 border border-rose-500/40 text-[10px] font-mono text-rose-300">
                        PAPER UNTIL ALL PASS
                      </span>
                    </div>

                    <div className="space-y-2.5 font-mono text-xs">
                      {GATES.map((g, i) => (
                        <div key={i} className="p-3 rounded-xl bg-[#090909] border border-[#222224] flex items-center justify-between gap-4">
                          <div className="flex items-center gap-3">
                            <div className="w-6 h-6 rounded-full bg-emerald-400/20 text-emerald-400 flex items-center justify-center text-[10px] shrink-0">
                              {i + 1}
                            </div>
                            <div>
                              <div className="text-xs font-bold text-white flex items-center gap-2">
                                <span>GATE {i + 1}: {g.name}</span>
                              </div>
                              <p className="text-[11px] text-[#A2A2A8]">{g.rule}</p>
                            </div>
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>
                </motion.div>
              )}
            </AnimatePresence>
          </div>
        </div>
      </div>
    </section>
  );
};
