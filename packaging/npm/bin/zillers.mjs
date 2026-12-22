#!/usr/bin/env node
import { createHash } from 'node:crypto';
import { spawn, spawnSync } from 'node:child_process';
import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import { homedir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { parseArgs } from 'node:util';
import { envReady, prepareHome } from '../lib/home.mjs';

const PACKAGE = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const { version } = JSON.parse(readFileSync(join(PACKAGE, 'package.json'), 'utf8'));
const WINDOWS = process.platform === 'win32';

const HELP = `ZILLERS ${version}

  zillers            set up on first use, then start the dashboard
  zillers setup      only set up or update

  --dir <folder>     where ZILLERS lives (default: ZILLERS_HOME, or a "zillers" folder in your home folder)
  --port <number>    dashboard port (default: 8900)

Needs Python 3.11 or 3.12. Your settings (.env) and trading records (work, data) are kept when you update.`;

function run(command, args, options = {}) {
  const result = spawnSync(command, args, { stdio: 'inherit', ...options });
  if (result.status !== 0) throw new Error(`"${command} ${args.join(' ')}" failed.`);
}

function findPython() {
  const check = 'import sys; sys.exit(sys.version_info[:2] not in ((3, 11), (3, 12)))';
  const candidates = [
    ...(process.env.ZILLERS_PYTHON ? [[process.env.ZILLERS_PYTHON]] : []),
    ...(WINDOWS ? [['py', '-3.12'], ['py', '-3.11']] : [['python3.12'], ['python3.11'], ['python3']]),
    ['python'],
  ];
  const found = candidates.find(([command, ...args]) =>
    spawnSync(command, [...args, '-c', check], { stdio: 'ignore' }).status === 0);
  if (!found) throw new Error('Python 3.11 or 3.12 was not found. Get it from https://www.python.org/downloads/');
  return found;
}

/** Create the Python environment and install the requirements, again only when the requirements change. */
function installRequirements(home) {
  const python = join(home, '.venv', ...(WINDOWS ? ['Scripts', 'python.exe'] : ['bin', 'python']));
  const requirements = join(home, 'requirements.txt');
  const stamp = join(home, '.venv', 'zillers-requirements.sha256');
  const wanted = createHash('sha256').update(readFileSync(requirements)).digest('hex');
  if (existsSync(python) && existsSync(stamp) && readFileSync(stamp, 'utf8') === wanted) return python;
  if (!existsSync(python)) {
    const [command, ...args] = findPython();
    run(command, [...args, '-m', 'venv', join(home, '.venv')]);
  }
  console.log('Installing the Python packages (a few minutes the first time)...');
  run(python, ['-m', 'pip', 'install', '--disable-pip-version-check', '-q', '-r', requirements]);
  writeFileSync(stamp, wanted);
  return python;
}

function start(python, home, port) {
  console.log(`Starting ZILLERS on http://localhost:${port} (Ctrl+C stops it)`);
  const child = spawn(python, ['-m', 'cryptoscope.dashboard', '--port', port], { cwd: home, stdio: 'inherit' });
  process.on('SIGINT', () => {});  // the terminal sends Ctrl+C to the dashboard too; wait for it to close
  process.on('SIGTERM', () => child.kill('SIGTERM'));
  child.on('error', (error) => { console.error(error.message); process.exitCode = 1; });
  child.on('exit', (code) => { process.exitCode = code ?? 0; });
}

try {
  const { values, positionals } = parseArgs({
    allowPositionals: true,
    options: {
      dir: { type: 'string' },
      port: { type: 'string', default: '8900' },
      help: { type: 'boolean', short: 'h' },
      version: { type: 'boolean', short: 'v' },
    },
  });
  const [command = 'start'] = positionals;
  if (values.version) {
    console.log(version);
  } else if (values.help) {
    console.log(HELP);
  } else if (positionals.length > 1 || !['start', 'setup'].includes(command)) {
    throw new Error(`Unknown command: ${positionals.join(' ')}\n\n${HELP}`);
  } else {
    const home = resolve(values.dir ?? process.env.ZILLERS_HOME ?? join(homedir(), 'zillers'));
    if (prepareHome(join(PACKAGE, 'app'), home, version)) console.log(`ZILLERS ${version} is in ${home}`);
    const python = installRequirements(home);
    if (!envReady(home)) {
      console.log(`\nFill in ADMIN_EMAIL and ADMIN_INITIAL_PASSWORD (12 characters or more) in\n  ${join(home, '.env')}\nthen run: zillers`);
      if (command === 'start') process.exitCode = 1;
    } else if (command === 'start') {
      start(python, home, values.port);
    } else {
      console.log('ZILLERS is ready. Start it with: zillers');
    }
  }
} catch (error) {
  console.error(error.message);
  process.exitCode = 1;
}
