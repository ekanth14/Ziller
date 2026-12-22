import assert from 'node:assert/strict';
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { afterEach, beforeEach, test } from 'node:test';
import { envReady, installedVersion, prepareHome } from '../lib/home.mjs';

let root, app, home;
beforeEach(() => {
  root = mkdtempSync(join(tmpdir(), "zillers it's a test "));
  app = join(root, 'app');
  home = join(root, 'home');
  mkdirSync(join(app, 'core'), { recursive: true });
  writeFileSync(join(app, 'core', 'a.py'), 'old');
  writeFileSync(join(app, '.env.example'), 'ADMIN_EMAIL=\nADMIN_INITIAL_PASSWORD=\n');
});
afterEach(() => rmSync(root, { recursive: true, force: true }));

test('an update replaces the program and keeps settings and records', () => {
  assert.equal(prepareHome(app, home, '1.0.0'), true);
  writeFileSync(join(home, '.env'), 'ADMIN_EMAIL=me@example.com\n');
  writeFileSync(join(home, 'work', 'runtime', 'governor.db'), 'halted');
  writeFileSync(join(home, 'data', 'orders.db'), 'orders');
  writeFileSync(join(app, 'core', 'a.py'), 'new');
  assert.equal(prepareHome(app, home, '1.0.0'), false);
  assert.equal(prepareHome(app, home, '1.1.0'), true);
  assert.equal(readFileSync(join(home, 'core', 'a.py'), 'utf8'), 'new');
  assert.equal(readFileSync(join(home, 'work', 'runtime', 'governor.db'), 'utf8'), 'halted');
  assert.equal(readFileSync(join(home, 'data', 'orders.db'), 'utf8'), 'orders');
  assert.equal(envReady(home), true);
  assert.equal(installedVersion(home), '1.1.0');
});

test('a folder with other files or a git checkout is refused untouched', () => {
  mkdirSync(home);
  writeFileSync(join(home, 'thesis.docx'), 'mine');
  assert.throws(() => prepareHome(app, home, '1.0.0'), /other files/);
  assert.equal(existsSync(join(home, 'core')), false);
  mkdirSync(join(home, '.git'));
  assert.throws(() => prepareHome(app, home, '1.0.0'), /git checkout/);
});

test('an interrupted copy is repeated', () => {
  mkdirSync(home);
  writeFileSync(join(home, '.zillers-package.json'), JSON.stringify({ version: null }));
  assert.equal(prepareHome(app, home, '1.0.0'), true);
  assert.equal(readFileSync(join(home, 'core', 'a.py'), 'utf8'), 'old');
});

test('a new .env asks for the admin account', () => {
  prepareHome(app, home, '1.0.0');
  assert.equal(envReady(home), false);
  assert.equal(existsSync(join(home, '.env')), true);
});
