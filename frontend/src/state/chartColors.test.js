import { describe, expect, it } from 'vitest';

import { fitColours, hue, MUTED, pointColors, RAMPS, seriesColors, ZERO } from './chartColors';

// The same cases as backend/tests/test_chart_colors.py: the screen and the files agree.
const rows = [
  { month: '2018-01-01', sales: 10 },
  { month: '2018-02-01', sales: 40 },
  { month: '2018-03-01', sales: 25 },
  { month: '2018-04-01', sales: -5 },
  { month: '2018-05-01', sales: null },
];
const bar = (colors) => ({ type: 'bar', x: 'month', y: ['sales'], colors });

describe('chart colours', () => {
  it('shades by value on one hue, light to dark', () => {
    const ramp = RAMPS.blue;
    expect(pointColors(bar({ mode: 'by_value', hues: ['blue'] }), rows)).toEqual([ramp[2], ramp[6], ramp[4], ramp[0], MUTED]);
    const lowDark = pointColors(bar({ mode: 'by_value', hues: ['blue'], order: 'low_dark' }), rows);
    expect([lowDark[1], lowDark[3]]).toEqual([ramp[0], ramp[6]]);
  });

  it('highlights named periods or the top and bottom', () => {
    expect(pointColors(bar({ mode: 'highlight', hues: ['orange'], highlight: ['2018-03'] }), rows)).toEqual([
      MUTED, MUTED, hue('orange'), MUTED, MUTED,
    ]);
    expect(pointColors(bar({ mode: 'highlight', top: 2 }), rows)).toEqual([MUTED, hue('green'), hue('green'), MUTED, MUTED]);
    expect(pointColors(bar({ mode: 'highlight', bottom: 1 }), rows)[3]).toBe(hue('green'));
  });

  it('colours positive and negative values', () => {
    expect(pointColors(bar({ mode: 'diverging' }), [...rows, { month: '2018-06-01', sales: 0 }])).toEqual([
      hue('blue'), hue('blue'), hue('blue'), hue('red'), MUTED, ZERO,
    ]);
  });

  it('gives series their hues or the default palette, and lines no bar colours', () => {
    expect(seriesColors(bar({ mode: 'series', hues: ['purple'] }), ['#000'])).toEqual([hue('purple')]);
    expect(seriesColors(bar(null), ['#000'])).toEqual(['#000']);
    expect(pointColors({ ...bar({ mode: 'by_value' }), type: 'line' }, rows)).toBeNull();
  });

  it('drops colours an editor change no longer fits', () => {
    const shaded = bar({ mode: 'by_value', hues: ['blue'] });
    expect(fitColours({ ...shaded, type: 'line' }, shaded).colors).toBeNull();
    expect(fitColours({ ...shaded, y: ['sales', 'orders'] }, shaded).colors).toBeNull();
    expect(fitColours({ ...shaded, type: 'hbar' }, shaded).colors).toEqual(shaded.colors);
    const named = bar({ mode: 'highlight', highlight: ['2018-03'] });
    expect(fitColours({ ...named, x: 'state' }, named).colors).toBeNull();
    const two = { ...bar({ mode: 'series', hues: ['red', 'blue'] }), y: ['sales', 'orders'] };
    expect(fitColours({ ...two, y: ['sales'] }, two).colors).toEqual({ mode: 'series', hues: ['red'] });
  });
});
