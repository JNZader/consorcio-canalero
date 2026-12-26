import { Badge, Group, Stack, Text } from '@mantine/core';
import { NISAR_SME2_LEGEND } from '../../config/rasterLegend';

interface NisarSme2LegendProps {
  readonly compact?: boolean;
}

export function isNisarSme2Sensor(sensor: string | null | undefined): boolean {
  return sensor === 'NISAR SME2';
}

export function NisarSme2Legend({ compact = false }: NisarSme2LegendProps) {
  const gradient = NISAR_SME2_LEGEND.colorStops
    .map((stop, index) => {
      const pct = (index / (NISAR_SME2_LEGEND.colorStops.length - 1)) * 100;
      return `${stop} ${pct}%`;
    })
    .join(', ');

  return (
    <Stack gap={4} data-testid="nisar-sme2-legend">
      <Group gap={6} wrap="wrap">
        <Text size="xs" fw={600}>
          {NISAR_SME2_LEGEND.label}
        </Text>
        <Badge size="xs" color="alerta" variant="light">
          Provisional / Experimental
        </Badge>
      </Group>
      <div
        aria-hidden
        style={{
          height: compact ? 8 : 10,
          borderRadius: 4,
          background: `linear-gradient(to right, ${gradient})`,
        }}
      />
      <Group justify="space-between">
        <Text size="xs" c="dimmed">
          Seco {NISAR_SME2_LEGEND.min.toFixed(1)} {NISAR_SME2_LEGEND.unit}
        </Text>
        <Text size="xs" c="dimmed">
          Húmedo {NISAR_SME2_LEGEND.max.toFixed(1)} {NISAR_SME2_LEGEND.unit}
        </Text>
      </Group>
      {!compact && (
        <Text size="xs" c="dimmed">
          200 m · NASA SME2 L3 V1 · revisita ~2 adquisiciones cada 12 días
        </Text>
      )}
    </Stack>
  );
}
