// Settings loaded from the .env file at the repository root.
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import dotenv from 'dotenv';
import { TaxModel } from './evmath.js';

const here = dirname(fileURLToPath(import.meta.url));
export const ROOT = join(here, '..');
export const DATA_DIR = process.env.SCANNER_DATA_DIR || join(here, 'data');

dotenv.config({ path: join(ROOT, '.env'), quiet: true });

const num = (name, dflt) => {
  const raw = (process.env[name] ?? '').trim();
  if (!raw) return dflt;
  const n = Number(raw);
  if (Number.isNaN(n)) throw new Error(`${name} must be a number, got "${raw}"`);
  return n;
};
const bool = (name, dflt) => {
  const raw = (process.env[name] ?? '').trim().toLowerCase();
  return raw ? ['1', 'true', 'yes', 'y', 'on'].includes(raw) : dflt;
};
const intList = (name) => (process.env[name] ?? '').split(',').map((x) => x.trim()).filter(Boolean).map(Number);

export function loadSettings() {
  const s = {
    apiKey: (process.env.ODDSPAPI_API_KEY ?? '').trim(),
    sharpBookmaker: (process.env.SHARP_BOOKMAKER || 'pinnacle+30').trim(),
    softBookmaker: (process.env.SOFT_BOOKMAKER || 'betika').trim(),
    tournamentIds: intList('TOURNAMENT_IDS'),
    minEvPercent: num('MIN_EV_PERCENT', 3),
    minExecEvPercent: num('MIN_EXEC_EV_PERCENT', 1),
    stakeAmount: num('STAKE_AMOUNT', 50),
    executorUrl: (process.env.EXECUTOR_URL || 'http://127.0.0.1:8787').trim(),
    // Kenya: withholding tax on net winnings, excise duty on the stake.
    whtEnabled: bool('WHT_ENABLED', true),
    whtRate: num('WHT_RATE', 0.2),
    exciseRate: num('EXCISE_RATE', 0),
  };
  s.tax = new TaxModel({ whtRate: s.whtEnabled ? s.whtRate : 0, exciseRate: s.exciseRate });
  return s;
}

export function requireKey(s) {
  if (!s.apiKey) {
    console.error('ODDSPAPI_API_KEY is not set. Copy .env.example to .env and put your key there.');
    process.exit(1);
  }
  return s.apiKey;
}
