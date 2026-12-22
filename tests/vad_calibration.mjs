import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
const source = await readFile(new URL('../frontend/js/vad_calibration.js', import.meta.url), 'utf8');
const {createCalibration} = await import('data:text/javascript,' + encodeURIComponent(source));
const threshold = createCalibration();
for (let i = 0; i < 100; i++) threshold(i * 20, i % 3 ? 0.03 : 0.3, true);
assert.equal(threshold(2200, 0.4, true), 0.03 * 1.8);
assert.equal(createCalibration()(0, 0.4, false), 0.015);
