"""Avellaneda-Stoikov market making (Avellaneda & Stoikov 2008), the quoting model of KalshiMarketMaker
(github.com/rodlaf/KalshiMarketMaker), adapted to a continuous crypto order book. Independent implementation.

Everything is in basis points of the mid price, so one parameter set fits BTC at 90,000 and DOGE at 0.06:
    sigma  volatility of the mid, bps per sqrt(second)
    kappa  order-arrival decay: a quote `d` bps from the mid is hit at rate A * exp(-kappa * d)
    gamma  risk aversion (per bps): how hard inventory pushes the quotes
    tau    horizon in seconds over which inventory risk is priced
    q      inventory in units of the quote size (positive = long)

    reservation offset  r = -q * gamma * sigma^2 * tau                      (bps from the mid)
    total spread        d = gamma * sigma^2 * tau + (2 / gamma) * ln(1 + gamma / kappa)
    bid = mid * (1 + (r - d/2) / 1e4),  ask = mid * (1 + (r + d/2) / 1e4)

Plain `math` only: the HftBacktest worker compiles these with numba, the app imports them directly. The
dynamic market selection idea from KalshiMarketMaker becomes `market_score`: quote only where the spread the
model would earn beats the maker fee.
"""
import math


def reservation_offset_bps(q, gamma, sigma, tau):
    return -q * gamma * sigma * sigma * tau


def spread_bps(gamma, sigma, tau, kappa):
    return gamma * sigma * sigma * tau + (2.0 / gamma) * math.log(1.0 + gamma / kappa)


def quotes(mid, q, gamma, sigma, tau, kappa):
    """(bid, ask) prices around `mid` for inventory `q`."""
    r = reservation_offset_bps(q, gamma, sigma, tau)
    half = spread_bps(gamma, sigma, tau, kappa) / 2.0
    return mid * (1.0 + (r - half) / 1e4), mid * (1.0 + (r + half) / 1e4)


def fit_kappa(depths_bps, seconds, grid_step=0.5, grid_max=20.0):
    """Fit lambda(d) = A * exp(-kappa d) to trade arrival depths (bps beyond the mid at which trades printed),
    by least squares on log(count of arrivals at depth >= d) over a grid of d. Returns (A per second, kappa)."""
    xs, ys = [], []
    d = 0.0
    while d <= grid_max:
        n = sum(1 for x in depths_bps if x >= d)
        if n > 0:
            xs.append(d)
            ys.append(math.log(n / seconds))
        d += grid_step
    if len(xs) < 3:
        return None, None
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx if sxx else 0.0
    return math.exp(my - slope * mx), max(-slope, 1e-6)


def market_score(spread_bps_now, sigma, kappa, gamma, tau, maker_fee_bps):
    """Expected edge per round trip in bps: what the model would quote (at least the live spread) minus two maker
    fees. Positive = worth quoting; the Kalshi bot's market selection keeps markets with the best positive edge."""
    model = spread_bps(gamma, sigma, tau, kappa)
    return max(model, spread_bps_now) - 2.0 * maker_fee_bps
