import test from 'node:test';
import assert from 'node:assert/strict';
import { scale } from './scale.mts';
test('scale multipliziert', () => {
  assert.equal(scale(3, 4), 12);
});
