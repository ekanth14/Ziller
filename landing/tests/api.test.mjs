// Runs the real API handlers against a local stand-in for Vercel Blob. Nothing leaves this machine.
import { test, before, after, beforeEach } from 'node:test';
import assert from 'node:assert/strict';
import http from 'node:http';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { build } from 'esbuild';

const root = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const PASSCODE = 'fictional-operator-fixture';
let storage, outDir, collaborate, auth, desk, files = new Map(), pageSize = 1000, storageDown = false, visitor = 0;

async function load(name) {
  const outfile = path.join(outDir, `${name}.mjs`);
  await build({ entryPoints: [path.join(root, 'api', `${name}.ts`)], bundle: true, platform: 'node', format: 'esm', outfile,
    banner: { js: "import { createRequire as fixtureRequire } from 'node:module'; const require = fixtureRequire(import.meta.url);" }, logLevel: 'error' });
  return (await import(pathToFileURL(outfile))).default;
}

before(async () => {
  // PUT /?pathname= saves, GET /?prefix= lists in pages, GET /<pathname> reads: the three calls the library makes.
  storage = http.createServer((request, response) => {
    const url = new URL(request.url, `http://${request.headers.host}`), chunks = [];
    const answer = (code, value) => { response.writeHead(code, { 'content-type': 'application/json' }); response.end(typeof value === 'string' ? value : JSON.stringify(value)); };
    const describe = pathname => ({ url: `${url.origin}/${pathname}`, downloadUrl: `${url.origin}/${pathname}?download=1`, pathname, size: 1, uploadedAt: new Date(0).toISOString(), etag: 'fixture' });
    request.on('data', chunk => chunks.push(chunk));
    request.on('end', () => {
      if (storageDown) return answer(500, { error: { code: 'internal_server_error', message: 'down' } });
      if (request.headers.authorization !== `Bearer ${process.env.BLOB_READ_WRITE_TOKEN}`) return answer(403, { error: { code: 'forbidden' } });
      if (request.method === 'PUT') {
        const pathname = url.searchParams.get('pathname');
        files.set(pathname, { body: Buffer.concat(chunks).toString(), access: request.headers['x-vercel-blob-access'] });
        return answer(200, { ...describe(pathname), contentType: 'application/json', contentDisposition: 'inline' });
      }
      if (url.pathname === '/') {
        const names = [...files.keys()].filter(name => name.startsWith(url.searchParams.get('prefix') ?? '')), from = Number(url.searchParams.get('cursor') ?? 0);
        const hasMore = from + pageSize < names.length;
        return answer(200, { blobs: names.slice(from, from + pageSize).map(describe), hasMore, cursor: hasMore ? String(from + pageSize) : undefined });
      }
      const file = files.get(url.pathname.slice(1));
      return file ? answer(200, file.body) : answer(404, {});
    });
  });
  await new Promise(resolve => storage.listen(0, '127.0.0.1', resolve));
  Object.assign(process.env, { VERCEL_BLOB_API_URL: `http://127.0.0.1:${storage.address().port}`, VERCEL_BLOB_RETRIES: '0', BLOB_READ_WRITE_TOKEN: 'vercel_blob_rw_fixture_notasecret', COLLAB_DESK_PASSCODE: PASSCODE, VERCEL: '1' });
  outDir = fs.mkdtempSync(path.join(os.tmpdir(), 'zillers-api-'));
  [collaborate, auth, desk] = await Promise.all(['collaborate', 'auth', 'collaborations'].map(load));
});
after(() => { storage.close(); fs.rmSync(outDir, { recursive: true, force: true }); });
beforeEach(() => { files = new Map(); pageSize = 1000; storageDown = false; });
const saved = () => [...files.values()].map(file => JSON.parse(file.body));

// Each call is a new visitor unless `ip` says otherwise. The socket is always the same proxy, as it is on Vercel.
function call(handler, { method = 'POST', body, headers = {}, ip = `203.0.113.${++visitor}` } = {}) {
  return new Promise((resolve, reject) => {
    const sent = {};
    const response = {
      code: 200,
      setHeader(name, value) { sent[name.toLowerCase()] = value; },
      status(code) { this.code = code; return this; },
      json(value) { resolve({ code: this.code, body: value, headers: sent }); },
      send(value) { resolve({ code: this.code, body: String(value), headers: sent }); },
      end() { resolve({ code: this.code, headers: sent }); },
    };
    const request = { method, headers: { host: 'site.invalid', 'x-real-ip': ip, ...headers }, socket: { remoteAddress: '127.0.0.1' } };
    if (typeof body === 'function') Object.defineProperty(request, 'body', { get: body }); else request.body = body;
    Promise.resolve(handler(request, response)).catch(reject);
  });
}
const phone = (change = {}) => ({ name: 'A Tester', email: 'A@Example.invalid', github: 'tester', track: 'Quantitative Strategy Research', message: 'A real proposal message.', ...change });

test('the phone form, which has no LinkedIn field, is saved', async () => {
  const result = await call(collaborate, { body: phone() });
  assert.equal(result.code, 200);
  assert.match(result.body.collab_id, /^COL-[0-9A-F]{8}$/);
  assert.equal(files.size, 1);
  assert.equal(saved()[0].id, result.body.collab_id);
  assert.equal(saved()[0].github, 'https://github.com/tester');
  assert.equal(saved()[0].email, 'a@example.invalid');
  assert.equal([...files.values()][0].access, 'private', 'proposals hold personal details');
  assert.equal(result.body.record, undefined, 'the stored row, with the visitor address, is not sent back');
});

test('a rejected proposal says which field to correct and is not saved', async () => {
  for (const [change, field] of [[{ message: '' }, 'message'], [{ github: 'https://wrong.invalid/me' }, 'github'], [{ email: 'nope' }, 'email'],
    [{ website: 'http://plain.invalid' }, 'website'], [{ linkedin: 'https://wrong.invalid/me' }, 'linkedin'], [{ track: '' }, 'track']]) {
    const result = await call(collaborate, { body: phone(change) });
    assert.equal(result.code, 400);
    assert.equal(result.body.field, field);
    assert.ok(result.body.error.length > 10);
  }
  assert.equal(files.size, 0);
});

test('visitors behind the hosting proxy each have their own quota', async () => {
  for (let i = 0; i < 8; i++) assert.equal((await call(collaborate, { body: phone({ message: `Proposal number ${i}.` }) })).code, 200);
  const codes = [];
  for (let i = 0; i < 6; i++) codes.push((await call(collaborate, { ip: '198.51.100.7', body: phone({ message: `One visitor, proposal ${i}.` }) })).code);
  assert.deepEqual(codes, [200, 200, 200, 200, 200, 429]);
});

test('a proposal that could not be stored reports failure and can be sent again', async () => {
  const ip = '198.51.100.8';
  storageDown = true;
  const failed = await call(collaborate, { ip, body: phone() });
  assert.equal(failed.code, 503);
  assert.match(failed.body.error, /could not be saved/);
  storageDown = false;
  assert.equal((await call(collaborate, { ip, body: phone() })).code, 200);
  assert.equal((await call(collaborate, { ip, body: phone() })).code, 429, 'an exact repeat is still refused');
  assert.equal(files.size, 1);
});

test('malformed cookies and bodies are refused, not crashed on', async () => {
  const headers = { cookie: 'zillers_collab_auth=%E0%A4%A' };
  assert.equal((await call(collaborate, { method: 'GET', headers })).code, 401);
  const locked = await call(desk, { method: 'GET', headers });
  assert.equal(locked.code, 200);
  assert.match(locked.body, /Restricted Access/);
  assert.equal((await call(collaborate, { body: () => { throw new Error('Invalid JSON'); } })).code, 400);
});

test('the operator can sign in, read the desk and sign out; guesses are limited', async () => {
  files.set('proposals/older.json', { body: JSON.stringify({ id: 'COL-00000001', name: '=cmd', email: 'a@example.invalid', github: 'older-handle', track: 'T', message: 'Older row', timestamp: '2026-11-05T00:00:00Z' }) });
  const ip = '198.51.100.9';
  const login = await call(auth, { ip, body: { passcode: PASSCODE } });
  assert.equal(login.code, 200);
  assert.match(login.headers['set-cookie'], /HttpOnly; SameSite=Lax; Secure$/);
  const page = await call(desk, { method: 'GET', headers: { cookie: login.headers['set-cookie'].split(';')[0] } });
  assert.equal(page.headers['cache-control'], 'no-store');
  assert.match(page.headers['x-robots-tag'], /noindex/);
  assert.match(page.body, /COL-00000001/);
  const script = page.body.match(/<script>([\s\S]*)<\/script>/)[1];
  assert.doesNotThrow(() => new Function(script), 'the desk script must parse');
  const { profileHref, csvCell } = new Function(`${script.match(/function profileHref[\s\S]*?\n    }/)[0]}
    return { profileHref, csvCell: v => ${script.match(/row\.map\(v => (.*)\)\.join/)[1]} };`)();
  assert.equal(profileHref('older-handle', 'https://github.com/'), 'https://github.com/older-handle');
  assert.equal(profileHref('https://github.com/me', 'https://github.com/'), 'https://github.com/me');
  assert.equal(profileHref('javascript:alert(1)', 'https://github.com/').startsWith('https://github.com/'), true);
  assert.equal(csvCell('=HYPERLINK("x")'), '"\'=HYPERLINK(""x"")"');
  assert.equal(csvCell('plain'), '"plain"');

  const guesses = [];
  for (let i = 0; i < 5; i++) guesses.push((await call(auth, { ip, body: { passcode: 'wrong' } })).code);
  assert.deepEqual(guesses, [401, 401, 401, 401, 429]);
  assert.equal((await call(auth, { ip, body: { action: 'logout' } })).code, 200);
});

test('the desk lists every page of proposals, newest first, and reports an outage', async () => {
  pageSize = 3;
  for (let i = 1; i <= 25; i++) files.set(`proposals/${i}.json`, { body: JSON.stringify({ id: `COL-${i}`, timestamp: `2026-12-${String(i).padStart(2, '0')}T00:00:00.000Z` }) });
  files.set('other/private.json', { body: '{"id":"not-a-proposal"}' });
  const request = { method: 'GET', headers: { 'x-desk-passcode': PASSCODE } };
  const result = await call(collaborate, request);
  assert.equal(result.body.total, 25);
  assert.equal(result.body.proposals[0].id, 'COL-25');
  assert.equal(result.body.proposals[24].id, 'COL-1');
  storageDown = true;
  assert.equal((await call(collaborate, request)).code, 503);
});

test('without storage connected, the form says the proposal was not saved', async () => {
  const token = process.env.BLOB_READ_WRITE_TOKEN;
  delete process.env.BLOB_READ_WRITE_TOKEN;
  try { assert.equal((await call(collaborate, { body: phone({ message: 'Sent before storage exists.' }) })).code, 503); }
  finally { process.env.BLOB_READ_WRITE_TOKEN = token; }
});
