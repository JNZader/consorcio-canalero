import { Center, Paper, SegmentedControl, Stack, Text, Tooltip } from '@mantine/core';
import { memo, type ReactNode, useMemo } from 'react';
import { mapOnImageryStyle } from '../../lib/mapColorTokens';
import { IconGitCompare, IconLayers, IconPhoto } from '../ui/icons';
import { isNisarSme2Sensor, NisarSme2Legend } from './NisarSme2Legend';

export const MAP_VIEW_MODE = {
  BASE: 'base',
  SINGLE: 'single',
  COMPARISON: 'comparison',
} as const;

export type ViewMode = (typeof MAP_VIEW_MODE)[keyof typeof MAP_VIEW_MODE];

interface ViewModePanelProps {
  readonly viewMode: ViewMode;
  readonly onViewModeChange: (mode: ViewMode) => void;
  readonly hasSingleImage: boolean;
  readonly hasComparison: boolean;
  readonly singleImageInfo?: { sensor: string; date: string } | null;
  readonly comparisonInfo?: { leftDate: string; rightDate: string } | null;
  /** Skip the floating Paper when the section already sits inside the panel. */
  readonly plain?: boolean;
}

export const ViewModePanel = memo(function ViewModePanel({
  viewMode,
  onViewModeChange,
  hasSingleImage,
  hasComparison,
  singleImageInfo,
  comparisonInfo,
  plain = false,
}: ViewModePanelProps) {
  const options = useMemo(() => {
    const items: Array<{ value: string; label: ReactNode }> = [
      {
        value: MAP_VIEW_MODE.BASE,
        label: (
          <Tooltip label="Solo mapa base" position="bottom" withArrow>
            <Center style={{ gap: 6 }}>
              <IconLayers size={14} />
              <Text size="xs">Base</Text>
            </Center>
          </Tooltip>
        ),
      },
    ];

    if (hasSingleImage) {
      items.push({
        value: MAP_VIEW_MODE.SINGLE,
        label: (
          <Tooltip
            label={
              singleImageInfo
                ? `${singleImageInfo.sensor} - ${singleImageInfo.date}`
                : 'Imagen satelital'
            }
            position="bottom"
            withArrow
          >
            <Center style={{ gap: 6 }}>
              <IconPhoto size={14} />
              <Text size="xs">Imagen</Text>
            </Center>
          </Tooltip>
        ),
      });
    }

    if (hasComparison) {
      items.push({
        value: MAP_VIEW_MODE.COMPARISON,
        label: (
          <Tooltip
            label={
              comparisonInfo
                ? `Comparar: ${comparisonInfo.leftDate} vs ${comparisonInfo.rightDate}`
                : 'Comparacion'
            }
            position="bottom"
            withArrow
          >
            <Center style={{ gap: 6 }}>
              <IconGitCompare size={14} />
              <Text size="xs">Comparar</Text>
            </Center>
          </Tooltip>
        ),
      });
    }

    return items;
  }, [comparisonInfo, hasComparison, hasSingleImage, singleImageInfo]);

  if (!hasSingleImage && !hasComparison) return null;

  const body = (
    <Stack gap={4}>
      <Text size="xs" fw={600} c="dimmed">
        Vista satelital
      </Text>
      <SegmentedControl
        size="xs"
        fullWidth
        aria-label="Vista satelital"
        value={viewMode}
        onChange={(value) => onViewModeChange(value as ViewMode)}
        data={options}
      />
      {isNisarSme2Sensor(singleImageInfo?.sensor) && viewMode === MAP_VIEW_MODE.SINGLE && (
        <NisarSme2Legend compact />
      )}
    </Stack>
  );

  if (plain) return body;

  return (
    <Paper
      shadow="md"
      p="xs"
      radius="md"
      style={mapOnImageryStyle}
    >
      {body}
    </Paper>
  );
});
