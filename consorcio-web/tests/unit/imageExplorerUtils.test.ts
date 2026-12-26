import { describe, expect, it, vi } from 'vitest';

import {
  buildVisualizationOptions,
  createSelectedImageFromResult,
  explorerDaysBuffer,
  explorerSceneVisualization,
  isOpticalSensor,
  l7GapfillHelp,
  l7GapfillNeighborCount,
} from '../../src/components/admin/images/imageExplorerUtils';

describe('imageExplorerUtils', () => {
  it('defaults optical explorer scenes to falso_color instead of stored rgb', () => {
    expect(explorerSceneVisualization('sentinel2', 'rgb')).toBe('falso_color');
    expect(explorerSceneVisualization('landsat8', null)).toBe('falso_color');
    expect(explorerSceneVisualization('sentinel2', 'mndwi')).toBe('mndwi');
    expect(explorerSceneVisualization('sentinel1', 'rgb')).toBe('rgb');
    expect(explorerSceneVisualization('sentinel1', null)).toBe('vv_flood');
    expect(explorerSceneVisualization('nisar', 'rgb')).toBe('soil_moisture');
  });

  it('treats NISAR as non-optical and widens the default lookback', () => {
    expect(isOpticalSensor('nisar')).toBe(false);
    expect(isOpticalSensor('sentinel1')).toBe(false);
    expect(isOpticalSensor('sentinel2')).toBe(true);
    expect(explorerDaysBuffer('nisar')).toBe('12');
    expect(explorerDaysBuffer('sentinel2')).toBe('1');
    expect(explorerDaysBuffer('landsat7', 'composite')).toBe('20');
  });

  it('builds visualization options per sensor', () => {
    expect(buildVisualizationOptions('sentinel2', [{ id: 'rgb', description: 'RGB' }])).toEqual([
      { value: 'rgb', label: 'RGB' },
    ]);
    expect(buildVisualizationOptions('sentinel1', [])).toEqual([
      { value: 'vv', label: 'Radar SAR (VV)' },
      { value: 'vv_flood', label: 'Deteccion de agua (SAR)' },
    ]);
    expect(buildVisualizationOptions('nisar', [])).toEqual([
      { value: 'soil_moisture', label: 'Humedad del suelo (Provisional / Experimental)' },
    ]);
  });

  it('creates selected image payload from result', () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date('2026-04-09T18:00:00Z'));
    const result = createSelectedImageFromResult({
      tile_url: 'https://tiles.example.com/{z}/{x}/{y}.png',
      target_date: '2026-03-01',
      dates_available: ['2026-03-01'],
      images_count: 2,
      visualization: 'rgb',
      visualization_description: 'RGB',
      sensor: 'Sentinel-2',
      collection: 'COPERNICUS/S2',
    });
    expect(result?.target_date).toBe('2026-03-01');
    expect(result?.selected_at).toBe('2026-04-09T18:00:00.000Z');
    vi.useRealTimers();
  });

  it('ADM-01: L7 fill copy follows payload image count, capped at 5 neighbors', () => {
    expect(l7GapfillNeighborCount(null)).toBe(5);
    expect(l7GapfillNeighborCount({ images_count: 4 } as never)).toBe(3);
    expect(l7GapfillNeighborCount({ images_count: 12 } as never)).toBe(5);
    expect(l7GapfillHelp({ images_count: 6 } as never)).toMatch(/hasta 5 fechas vecinas/);
    expect(l7GapfillHelp(null)).not.toMatch(/hasta 3 fechas/);
  });
});
