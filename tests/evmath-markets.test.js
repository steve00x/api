import { test } from 'node:test';
import assert from 'node:assert/strict';

import { TaxModel, devigTwoWay, expectedValue, minAcceptableOdds } from '../scanner/evmath.js';
import { formatLine, lineVariants, parseAhMarkets, sideLine, splitLine } from '../scanner/markets.js';

const close = (a, b, eps = 1e-9) => assert.ok(Math.abs(a - b) < eps, `${a} != ${b}`);

test('devig sums to one and removes the margin', () => {
  let [p1, p2] = devigTwoWay(1.95, 1.95);
  close(p1, 0.5);
  close(p1 + p2, 1);
  [p1, p2] = devigTwoWay(1.8, 2.1);
  close(p1 + p2, 1);
  assert.ok(p1 > p2);
});

test('tax effective odds', () => {
  close(new TaxModel({ whtRate: 0.2 }).effectiveOdds(2), 1.8);
  close(new TaxModel({ whtRate: 0.2, exciseRate: 0.125 }).effectiveOdds(2), 1.8 / 1.125);
});

test('EV and minimum acceptable odds round trip', () => {
  const tax = new TaxModel({ whtRate: 0.2 });
  close(expectedValue(2.1, 0.5), 0.05);
  const o = minAcceptableOdds(0.5, 0.01, tax);
  assert.ok(expectedValue(o, 0.5, tax) >= 0.01 - 1e-12);
  assert.ok(expectedValue(o - 0.01, 0.5, tax) < 0.01);
  assert.ok(o > 2.2); // with 20% WHT a fair 2.0 needs much higher soft odds
});

test('parseAhMarkets keeps only soccer spreads, home first', () => {
  const two = (a, b, na = '1', nb = '2') => [{ outcomeId: a, outcomeName: na }, { outcomeId: b, outcomeName: nb }];
  const ah = parseAhMarkets([
    { marketId: 101, sportId: 10, marketType: '1x2', period: 'fulltime', handicap: 0, playerProp: false,
      outcomes: [{ outcomeId: 101, outcomeName: '1' }, { outcomeId: 102, outcomeName: 'X' }, { outcomeId: 103, outcomeName: '2' }] },
    { marketId: 1068, sportId: 10, marketType: 'spreads', period: 'fulltime', handicap: -0.25, playerProp: false, outcomes: two(1068, 1069) },
    { marketId: 2000, sportId: 10, marketType: 'spreads', period: 'p1', handicap: 0.5, playerProp: false, outcomes: two(2001, 2000, '2', '1') },
    { marketId: 3000, sportId: 11, marketType: 'spreads', period: 'fulltime', handicap: 1.5, playerProp: false, outcomes: two(3000, 3001) },
  ]);
  assert.deepEqual(ah.map((m) => m.marketId), [1068, 2000]);
  assert.equal(ah[1].homeOutcomeId, 2000);
  assert.equal(ah[1].awayOutcomeId, 2001);
  assert.equal(sideLine(ah[0], 'away'), 0.25);
});

test('line formatting and quarter-line splits', () => {
  assert.equal(formatLine(-0.25), '-0.25');
  assert.equal(formatLine(0.5), '+0.5');
  assert.equal(formatLine(1), '+1');
  assert.equal(formatLine(0), '0');
  assert.deepEqual(splitLine(-0.25), [0, -0.5]);
  assert.deepEqual(splitLine(0.75), [0.5, 1]);
  assert.equal(splitLine(-0.5), null);
  const v = lineVariants(-0.25);
  assert.ok(v.includes('0, -0.5') && v.includes('-0.25'));
  assert.ok(!v.includes('0, 0.5'), 'must not match the other side');
});
