// The ZILLERS folder: where the packaged app is copied to and runs from. It lives outside node_modules, because npm
// replaces that folder on every update and the trading records must survive.
import { chmodSync, copyFileSync, cpSync, existsSync, mkdirSync, readFileSync, readdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';

const MARKER = '.zillers-package.json';

export function installedVersion(home) {
  const marker = join(home, MARKER);
  return existsSync(marker) ? JSON.parse(readFileSync(marker, 'utf8')).version : undefined;
}

/** Copy the app into `home` if it is missing or another version. Returns true if files were copied.
 *  .env, work/ and everything the app wrote to data/ are never part of the package, so they stay as they are. */
export function prepareHome(appDir, home, version) {
  if (existsSync(join(home, '.git'))) {
    throw new Error(`${home} is a git checkout. Choose another folder with --dir.`);
  }
  const current = installedVersion(home);
  if (current === version) return false;
  if (current === undefined && existsSync(home) && readdirSync(home).length > 0) {
    throw new Error(`${home} already holds other files. Choose an empty folder with --dir.`);
  }
  mkdirSync(home, { recursive: true });
  // Marked as unfinished first: an interrupted copy is then repeated instead of refused as "other files".
  writeFileSync(join(home, MARKER), JSON.stringify({ version: null }));
  cpSync(appDir, home, { recursive: true, force: true });
  mkdirSync(join(home, 'work', 'runtime'), { recursive: true });
  mkdirSync(join(home, 'data'), { recursive: true });
  writeFileSync(join(home, MARKER), JSON.stringify({ version }));
  return true;
}

/** Create .env from the example if there is none. Returns true once ADMIN_EMAIL is filled in. */
export function envReady(home) {
  const env = join(home, '.env');
  if (!existsSync(env)) {
    copyFileSync(join(home, '.env.example'), env);
    chmodSync(env, 0o600);
  }
  return /^ADMIN_EMAIL=[ \t]*\S/m.test(readFileSync(env, 'utf8'));
}
