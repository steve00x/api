// Small OddsPapi v4 client with per-endpoint rate limiting and retries.
// Docs: https://oddspapi.io/docs (v4). The key goes in the `apiKey` query parameter.

export const BASE_URL = 'https://api.oddspapi.io/v4';

// Minimum seconds between two calls to the same endpoint, per API key
// (oddspapi.io/docs/errors#rate-limits). Different endpoints don't affect each
// other. A call refused with 429 still uses quota.
const ENDPOINT_INTERVALS = { '/odds': 0.25, '/fixture': 0.25, '/historical-odds': 3.0 };
const DEFAULT_INTERVAL = 0.5;

export class OddsPapiError extends Error {
  constructor(status, body, path, code = null) {
    super(`OddsPapi ${path} -> HTTP ${status} ${code ?? ''}: ${String(body).slice(0, 300)}`);
    this.status = status;
    this.body = body;
    this.path = path;
    this.code = code;
  }
}

/** REQUEST_LIMIT_EXCEEDED: the plan's quota is used up. Retrying does not help. */
export class QuotaExceeded extends OddsPapiError {}

const realSleep = (s) => new Promise((r) => setTimeout(r, s * 1000));

function errorInfo(text) {
  try {
    const body = JSON.parse(text);
    const err = body?.error ?? body; // docs show nested and top-level shapes
    if (!err || typeof err !== 'object') return [null, null];
    const retry = typeof err.retryMs === 'number' ? err.retryMs / 1000 : null;
    return [err.code ?? null, retry];
  } catch {
    return [null, null];
  }
}

export class OddsPapiClient {
  constructor(apiKey, { baseUrl = BASE_URL, timeoutMs = 20000, maxRetries = 5, fetchImpl = globalThis.fetch,
    sleep = realSleep, intervals = {}, log = console } = {}) {
    if (!apiKey) throw new Error('ODDSPAPI_API_KEY is empty');
    this.apiKey = apiKey;
    this.baseUrl = baseUrl;
    this.timeoutMs = timeoutMs;
    this.maxRetries = maxRetries;
    this.fetch = fetchImpl;
    this.sleep = sleep;
    this.intervals = { ...ENDPOINT_INTERVALS, ...intervals };
    this.lastCall = new Map();
    this.log = log;
  }

  async #throttle(path) {
    const interval = this.intervals[path] ?? DEFAULT_INTERVAL;
    const last = this.lastCall.get(path);
    if (last !== undefined) {
      const wait = interval - (performance.now() - last) / 1000;
      if (wait > 0) await this.sleep(wait);
    }
    this.lastCall.set(path, performance.now());
  }

  url(path, params) {
    const u = new URL(this.baseUrl + path);
    for (const [k, v] of Object.entries(params)) {
      if (v !== undefined && v !== null) u.searchParams.set(k, String(v)); // encodes + as %2B
    }
    u.searchParams.set('apiKey', this.apiKey);
    return u;
  }

  async get(path, params = {}) {
    const url = this.url(path, params);
    let backoff = 1;
    let status = 0;
    let text = '';
    let code = null;
    for (let attempt = 1; attempt <= this.maxRetries; attempt++) {
      await this.#throttle(path);
      let resp;
      try {
        resp = await this.fetch(url, { signal: AbortSignal.timeout(this.timeoutMs) });
      } catch (err) {
        this.log.warn?.(`Network error on ${path} (attempt ${attempt}): ${err.message}`);
        if (attempt === this.maxRetries) throw err;
        await this.sleep(backoff);
        backoff = Math.min(backoff * 2, 30);
        continue;
      }
      status = resp.status;
      text = await resp.text();
      if (status === 200) return JSON.parse(text);
      let retry;
      [code, retry] = errorInfo(text);
      if (status === 429 && code === 'REQUEST_LIMIT_EXCEEDED') throw new QuotaExceeded(status, text, path, code);
      if (status === 429 || status >= 500) {
        const wait = retry ?? backoff;
        this.log.warn?.(`${path} -> HTTP ${status} ${code ?? ''}, retrying in ${wait.toFixed(2)}s`);
        if (attempt === this.maxRetries) break;
        await this.sleep(wait);
        backoff = Math.min(backoff * 2, 30);
        continue;
      }
      // Other 4xx (bad key, restricted bookmaker, bad params): not retryable.
      throw new OddsPapiError(status, text, path, code);
    }
    throw new OddsPapiError(status, text, path, code);
  }

  // -- endpoints -----------------------------------------------------------
  account() { return this.get('/account'); } // free, works even when the quota is used up
  sports(language = 'en') { return this.get('/sports', { language }); }
  markets(language = 'en') { return this.get('/markets', { language }); }
  bookmakers() { return this.get('/bookmakers'); }
  tournaments(sportId, language = 'en') { return this.get('/tournaments', { sportId, language }); }
  participants(sportId, language = 'en') { return this.get('/participants', { sportId, language }); }
  fixtures(params) { return this.get('/fixtures', params); }

  odds(fixtureId, bookmakers) {
    const books = Array.isArray(bookmakers) ? bookmakers.join(',') : bookmakers;
    return this.get('/odds', { fixtureId, bookmakers: books });
  }

  /** Odds for every upcoming fixture of 1-5 tournaments, for exactly ONE bookmaker. */
  oddsByTournaments(tournamentIds, bookmaker, params = {}) {
    const ids = Array.isArray(tournamentIds) ? tournamentIds : String(tournamentIds).split(',');
    if (ids.length < 1 || ids.length > 5) throw new Error('odds-by-tournaments takes 1 to 5 tournament IDs per call');
    return this.get('/odds-by-tournaments', { tournamentIds: ids.join(','), bookmaker, ...params });
  }

  /** Full price history of a fixture for up to 3 bookmakers. Never uses quota. */
  historicalOdds(fixtureId, bookmakers) {
    const books = Array.isArray(bookmakers) ? bookmakers.join(',') : bookmakers;
    return this.get('/historical-odds', { fixtureId, bookmakers: books });
  }
}
