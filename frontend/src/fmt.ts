export const DASH = '—'
const isNum = (v: unknown): v is number => typeof v === 'number' && Number.isFinite(v)

export function money(v: unknown, d = 2): string {
  if (!isNum(v)) return DASH
  return v.toLocaleString('en-US', { style: 'currency', currency: 'USD', minimumFractionDigits: d, maximumFractionDigits: d })
}
export function pct(v: unknown, d = 2): string {
  if (!isNum(v)) return DASH
  return (v * 100).toFixed(d) + '%'
}
export function num(v: unknown, d = 2): string {
  if (!isNum(v)) return DASH
  return v.toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d })
}
export function int(v: unknown): string {
  if (!isNum(v)) return DASH
  return Math.round(v).toLocaleString('en-US')
}
export function price(v: unknown): string {
  if (!isNum(v)) return DASH
  const d = Math.abs(v) >= 1000 ? 2 : Math.abs(v) >= 1 ? 3 : 5
  return v.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: d })
}
export function sig(v: unknown, d = 4): string {
  if (!isNum(v)) return DASH
  return Number(v.toPrecision(d)).toString()
}
export function str(v: unknown): string {
  if (v === null || v === undefined || v === '') return DASH
  return String(v)
}
export function bool(v: unknown): string {
  return v === true ? 'yes' : v === false ? 'no' : DASH
}
export function age(sec: unknown): string {
  if (!isNum(sec)) return DASH
  if (sec < 90) return `${sec.toFixed(0)}s`
  if (sec < 5400) return `${(sec / 60).toFixed(1)}m`
  if (sec < 172800) return `${(sec / 3600).toFixed(1)}h`
  return `${(sec / 86400).toFixed(1)}d`
}
/** API timestamps are naive UTC ISO strings. */
export function parseTs(s: unknown): number | null {
  if (typeof s !== 'string' || !s) return null
  const t = Date.parse(/[zZ]|[+-]\d\d:?\d\d$/.test(s) ? s : s + 'Z')
  return Number.isFinite(t) ? t : null
}
export function ageOfTs(s: unknown): number | null {
  const t = parseTs(s)
  return t === null ? null : Math.max(0, (Date.now() - t) / 1000)
}
export function dt(s: unknown): string {
  const t = parseTs(s)
  if (t === null) return DASH
  return new Date(t).toISOString().replace('T', ' ').slice(0, 19)
}
export function d10(s: unknown): string {
  return typeof s === 'string' && s ? s.slice(0, 10) : DASH
}

const PCT_KEYS = /(return|drawdown|win_rate|utilization|pct_|frac|monthly|rate$|prob|p_loss|p_dd|p_survival|ret_p|concentration)/i
/** Format a metric value by key name heuristics. */
export function auto(key: string, v: unknown): string {
  if (v === null || v === undefined) return DASH
  if (typeof v === 'boolean') return bool(v)
  if (typeof v === 'string') return v === '' ? DASH : v
  if (!isNum(v)) return typeof v === 'object' ? JSON.stringify(v) : String(v)
  if (/^(n_|months|T$|n$|embargo|min_qty|margin|invalid)/i.test(key) || /(trades|count|folds|paths)$/i.test(key)) return int(v)
  if (/(net_profit|equity|pnl|gross_profit|costs|fees|funding_total|financing|avg_winner|avg_loser|expectancy$|profit_total)/i.test(key)) return money(v)
  if (PCT_KEYS.test(key) && !/(sharpe|sr_|dsr)/i.test(key)) return pct(v)
  return sig(v, 4)
}
export const cls = (...a: (string | false | null | undefined)[]) => a.filter(Boolean).join(' ')
export function signCls(v: unknown): string {
  return isNum(v) ? (v > 0 ? 'pos' : v < 0 ? 'neg' : '') : ''
}
