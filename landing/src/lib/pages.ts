export type Route = 'home' | 'setup' | 'collaborate';

export const SITE = 'https://zillers.zienorganisation.online';

/** One entry per address. The build writes an HTML file for each, so search engines and link previews see the right page. */
export const PAGES: Record<Route, { path: string; title: string; description: string }> = {
  home: {
    path: '/',
    title: 'ZILLERS — Precision Engineered Quantitative Crypto Execution',
    description:
      'ZILLERS is a free, open-source crypto research terminal by Ekanth B S under Zien Organisation: rule-based signals, paper trading by default, Deflated Sharpe Ratio checks and local AI review.',
  },
  setup: {
    path: '/setup',
    title: 'Install ZILLERS — Setup Guide for Windows, macOS and Linux',
    description:
      'Run the ZILLERS crypto research terminal on your own computer: clone the repository, install the Python packages, set the admin login and start it on port 8900.',
  },
  collaborate: {
    path: '/collaborate',
    title: 'Collaborate with ZILLERS — Send a Research Proposal',
    description:
      'Propose quantitative research, risk engineering, local AI or interface work for ZILLERS, the open-source crypto research terminal under Zien Organisation.',
  },
};

export const routeFor = (pathname: string): Route =>
  pathname.startsWith('/setup') ? 'setup' : pathname.startsWith('/collaborate') ? 'collaborate' : 'home';
