import test from 'node:test';
import assert from 'node:assert/strict';
import { score } from './score.mts';
test('score addiert den Bonus', () => {
  assert.equal(score(3, 4, 2), 14);
});
