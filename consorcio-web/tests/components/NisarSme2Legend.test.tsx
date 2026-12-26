import { MantineProvider } from '@mantine/core';
import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { isNisarSme2Sensor, NisarSme2Legend } from '../../src/components/map2d/NisarSme2Legend';

describe('NisarSme2Legend', () => {
  it('labels the experimental provisional product in Spanish', () => {
    render(
      <MantineProvider env="test">
        <NisarSme2Legend />
      </MantineProvider>
    );

    expect(screen.getByTestId('nisar-sme2-legend')).toBeInTheDocument();
    expect(screen.getAllByText(/Provisional \/ Experimental/).length).toBeGreaterThan(0);
    expect(screen.getByText(/200 m/)).toBeInTheDocument();
    expect(screen.getByText(/Seco 0.0/)).toBeInTheDocument();
    expect(screen.getByText(/Húmedo 0.5/)).toBeInTheDocument();
  });

  it('recognises the NISAR SME2 sensor label', () => {
    expect(isNisarSme2Sensor('NISAR SME2')).toBe(true);
    expect(isNisarSme2Sensor('Sentinel-1')).toBe(false);
  });
});
