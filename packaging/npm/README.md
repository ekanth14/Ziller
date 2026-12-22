# ZILLERS

A crypto research and paper-trading terminal that runs on your own computer. This package holds the full app and a `zillers` command that sets it up and starts it. Screenshots and details: [github.com/ekanth14/Ziller](https://github.com/ekanth14/Ziller).

> ZILLERS is experimental software for education and personal research, not financial advice. It trades on paper or on the Binance testnet only.

You need Node.js 20 or newer, Python 3.11 or 3.12, and [Ollama](https://ollama.com) with `ollama pull qwen3:8b` for the AI debate.

```bash
npm install -g https://github.com/ekanth14/Ziller/releases/download/v1.0.0/ekanth14-ziller-1.0.0.tgz
zillers setup
```

Fill in `ADMIN_EMAIL` and `ADMIN_INITIAL_PASSWORD` in the `.env` file it names, then run `zillers` and open <http://localhost:8900>.

ZILLERS lives in a `zillers` folder in your home folder. Choose another with `--dir` or `ZILLERS_HOME`. An update replaces the program files, including `config/`. It keeps `.env`, `work/` and your records in `data/`.

Installing by name (`@ekanth14/ziller`) from GitHub Packages also works, but GitHub asks for a [personal access token](https://docs.github.com/packages/working-with-a-github-packages-registry/working-with-the-npm-registry) even for public npm packages.

MIT licence.
