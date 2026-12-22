import { readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { defineConfig, type Plugin } from 'vite';
import react from '@vitejs/plugin-react';
import { PAGES, SITE } from './src/lib/pages';

const escapeHtml = (text: string) => text.replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;');

/** Writes setup.html and collaborate.html beside index.html, each with its own title, description and canonical address. */
function pagePerRoute(): Plugin {
  return {
    name: 'page-per-route',
    apply: 'build',
    writeBundle(options) {
      const outDir = options.dir ?? 'dist';
      const home = readFileSync(join(outDir, 'index.html'), 'utf8');
      const swap = (html: string, from: string, to: string) => {
        if (!html.includes(from)) throw new Error(`index.html no longer contains: ${from}`);
        return html.split(from).join(to);
      };
      for (const route of ['setup', 'collaborate'] as const) {
        const page = PAGES[route];
        let html = swap(home, escapeHtml(PAGES.home.title), escapeHtml(page.title));
        html = swap(html, escapeHtml(PAGES.home.description), escapeHtml(page.description));
        html = swap(html, `rel="canonical" href="${SITE}/"`, `rel="canonical" href="${SITE}${page.path}"`);
        html = swap(html, `property="og:url" content="${SITE}/"`, `property="og:url" content="${SITE}${page.path}"`);
        // The FAQ is only on the home page, so its structured data is too.
        html = html.replace(/(<script type="application\/ld\+json">)([\s\S]*?)(<\/script>)/, (_, open, json, close) => {
          const data = JSON.parse(json);
          data['@graph'] = data['@graph'].filter((node: { '@type': string }) => node['@type'] !== 'FAQPage');
          return open + JSON.stringify(data) + close;
        });
        writeFileSync(join(outDir, `${route}.html`), html);
      }
    },
  };
}

export default defineConfig({
  plugins: [react(), pagePerRoute()],
  base: '/',
  build: {
    outDir: 'dist',
    sourcemap: false,
    emptyOutDir: true,
  },
  server: {
    port: 3000,
  },
});
