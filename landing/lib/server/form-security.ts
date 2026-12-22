import { createHmac, randomBytes, timingSafeEqual, createHash } from 'node:crypto';

export function jsonForScript(value: unknown): string {
  return (JSON.stringify(value) ?? 'null').replace(/[<>&\u2028\u2029]/g,
    character => `\\u${character.charCodeAt(0).toString(16).padStart(4, '0')}`);
}

export function issueOperatorCookie(passcode: string, now = Date.now()): string {
  if (!passcode) throw new Error('Operator authentication is not configured');
  const payload = `${Math.floor(now / 1000)}.${randomBytes(16).toString('hex')}`;
  return `${payload}.${createHmac('sha256', passcode).update(payload).digest('hex')}`;
}

export function verifyOperatorCookie(value: string | undefined, passcode: string, now = Date.now()): boolean {
  if (!value || !passcode) return false;
  const parts = value.split('.');
  if (parts.length !== 3 || !/^\d+$/.test(parts[0]) || !/^[a-f0-9]{32}$/.test(parts[1]) || !/^[a-f0-9]{64}$/.test(parts[2])) return false;
  const age = now / 1000 - Number(parts[0]);
  if (age < 0 || age > 604800) return false;
  const expected = createHmac('sha256', passcode).update(`${parts[0]}.${parts[1]}`).digest();
  return timingSafeEqual(Uint8Array.from(Buffer.from(parts[2], 'hex')), Uint8Array.from(expected));
}

export function matchesOperatorPasscode(value: unknown, passcode: string): boolean {
  if (!passcode || typeof value !== 'string') return false;
  const a = Buffer.from(value.trim()), b = Buffer.from(passcode);
  return a.length === b.length && timingSafeEqual(Uint8Array.from(a), Uint8Array.from(b));
}

export function sameOrigin(origin: unknown, host: unknown): boolean {
  if (!origin) return true;
  try { return typeof origin === 'string' && new URL(origin).host === host; } catch { return false; }
}

const recent: Array<{ at: number; client: string }> = [];
const duplicates = new Map<string, number>();
export function allowSubmission(data: unknown, client: string, now = Date.now(), deduplicate = true): boolean {
  while (recent.length && now - recent[0].at >= 60000) recent.shift();
  for (const [key, at] of duplicates) if (now - at >= 900000) duplicates.delete(key);
  const digest = createHash('sha256').update(JSON.stringify(data)).digest('hex');
  const key = `${client}:${digest}`;
  if (recent.length >= 100 || recent.filter(r => r.client === client).length >= 5 || (deduplicate && (duplicates.has(key) || duplicates.size >= 10000))) return false;
  recent.push({ at: now, client }); if (deduplicate) duplicates.set(key, now); return true;
}

/** Lets the same proposal be sent again after it could not be stored. */
export function forgetSubmission(data: unknown, client: string): void {
  duplicates.delete(`${client}:${createHash('sha256').update(JSON.stringify(data)).digest('hex')}`);
}

/** One cookie value, or undefined. A malformed cookie counts as absent: it must not crash the request. */
export function readCookie(header: string | undefined, name: string): string | undefined {
  for (const part of (header ?? '').split(';')) {
    const at = part.indexOf('=');
    if (at < 0 || part.slice(0, at).trim() !== name) continue;
    try { return decodeURIComponent(part.slice(at + 1).trim()); } catch { return undefined; }
  }
  return undefined;
}

/**
 * The visitor's address, for rate limits. Behind Vercel the socket belongs to the proxy, so every visitor would share
 * one quota; Vercel sets x-real-ip itself and overwrites any value the visitor sends. Elsewhere the header is not trusted.
 */
export function clientAddress(
  headers: Record<string, string | string[] | undefined>, socketAddress: string | undefined,
  behindVercel = process.env.VERCEL === '1',
): string {
  const real = headers['x-real-ip'];
  return (behindVercel && typeof real === 'string' && real.trim()) || socketAddress || 'unknown';
}

/** A problem the sender can correct. The message is safe to show and names the field. */
export class ProposalError extends Error {
  field: string;
  constructor(field: string, message: string) { super(message); this.field = field; }
}

export function validateProposal(input: unknown): Record<string, string> {
  if (!input || typeof input !== 'object' || Array.isArray(input)) throw new ProposalError('form', 'The proposal could not be read.');
  const limits: Record<string, number> = { name: 120, email: 254, github: 300, linkedin: 300, website: 512, track: 120, message: 4000, fax: 0 };
  const data: Record<string, string> = {};
  for (const [key, value] of Object.entries(input)) {
    if (!Object.prototype.hasOwnProperty.call(limits, key) || typeof value !== 'string') throw new ProposalError('form', 'The proposal has an unexpected field.');
    if (value.length > limits[key]) throw new ProposalError(key, `Please keep this under ${limits[key]} characters.`);
    if (/[\u0000-\u0008\u000b\u000c\u000e-\u001f]/.test(value)) throw new ProposalError(key, 'Please remove the unusual characters.');
    if (key !== 'fax') data[key] = value.trim();
  }
  for (const key of Object.keys(limits)) if (key !== 'fax' && !data[key]) data[key] = '';
  if (!data.name) throw new ProposalError('name', 'Please enter your name.');
  if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(data.email)) throw new ProposalError('email', 'Please enter a valid email address.');
  if (data.message.length < 10) throw new ProposalError('message', 'Please describe your proposal in at least 10 characters.');
  if (!data.github) throw new ProposalError('github', 'Please enter your GitHub username or profile link.');
  data.github = profileUrl(data.github, 'github', 'github.com', 'https://github.com/');
  if (data.linkedin) data.linkedin = profileUrl(data.linkedin, 'linkedin', 'linkedin.com', 'https://www.linkedin.com/in/');
  if (data.website) {
    const url = parseUrl(data.website);
    if (!url || url.protocol !== 'https:' || url.username || url.password) throw new ProposalError('website', 'Please enter a website that starts with https://.');
  }
  data.email = data.email.toLowerCase(); return data;
}

function parseUrl(value: string): URL | null { try { return new URL(value); } catch { return null; } }

/** Accepts a handle, "github.com/me" or a full link, and returns one https link to that site. */
function profileUrl(value: string, field: string, host: string, base: string): string {
  if (/^@?[A-Za-z0-9][A-Za-z0-9_-]{0,79}$/.test(value)) return base + value.replace(/^@/, '');
  const problem = new ProposalError(field, `Please enter a username or a ${host} link.`);
  const url = parseUrl(/^https?:\/\//i.test(value) ? value.replace(/^http:/i, 'https:') : `https://${value}`);
  // Subdomains are real profile hosts here (www.github.com, in.linkedin.com).
  if (!url || (url.hostname !== host && !url.hostname.endsWith(`.${host}`)) || url.username || url.password || url.port || url.pathname === '/') throw problem;
  return url.origin + url.pathname.replace(/\/+$/, '');
}
