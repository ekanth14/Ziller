/** The five checks in the terminal's live-trading governor (cryptoscope/execution/governor.py), in its order. */
export const GATES = [
  { name: 'Live switch', rule: 'LIVE_TRADING is turned on in the settings file' },
  { name: 'Exchange keys', rule: 'Your own API keys are set, with withdrawals disabled' },
  { name: 'Track record', rule: '28+ days and 100+ trades on paper, in profit, drawdown 15% or less, DSR 0.95 or more' },
  { name: 'Admin sign-in', rule: 'The admin password was entered again in the last 5 minutes' },
  { name: 'Typed confirmation', rule: 'The operator types ENABLE LIVE TRADING' },
];
