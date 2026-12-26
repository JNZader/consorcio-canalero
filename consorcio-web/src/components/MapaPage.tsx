import {
  Badge,
  Box,
  Button,
  Container,
  Group,
  Paper,
  Skeleton,
  Stack,
  Text,
  Title,
} from '@mantine/core';
import { lazy, Suspense, useEffect, useState } from 'react';
import { useGeoLayers } from '../hooks/useGeoLayers';
import { useMultiHazardGate } from '../hooks/useMultiHazardGate';
import { useSelectedImageListener } from '../hooks/useSelectedImage';
import { withBasePath } from '../lib/basePath';
import { useReportAnchorStore } from '../stores/reportAnchorStore';
import { useCanAccess } from '../stores/authStore';
import mapStyles from '../styles/components/map/classNames';
import { MapaContenido } from './MapaInteractivo';
import { MapViewPanes, notifyMapPaneShown, shouldArmThreeD } from './map2d/MapViewPanes';
import { MapPageViewProvider } from './map2d/mapPageViewContext';
import { isNisarSme2Sensor, NisarSme2Legend } from './map2d/NisarSme2Legend';
import { resolveTerrainAvailability, terrainAvailabilityHint } from './map2d/terrainAvailability';
import { IconAlertTriangle, IconPhoto, IconSatellite } from './ui/icons';

// Lazy-load TerrainViewer3D (MapLibre terrain, not deck.gl).
const TerrainViewer3D = lazy(() => import('./terrain/TerrainViewer3D'));

type MapViewMode = '2d' | '3d';

export function readInitialMapViewMode(
  search = typeof window === 'undefined' ? '' : window.location.search
): MapViewMode {
  return new URLSearchParams(search).get('view') === '3d' ? '3d' : '2d';
}

const THREE_D_FALLBACK = (
  <Box
    p="xl"
    style={{
      minHeight: 500,
      display: 'flex',
      alignItems: 'center',
      justifyContent: 'center',
    }}
  >
    <Stack align="center" gap="md">
      <Skeleton circle height={48} width={48} />
      <Text size="sm" c="dimmed">
        Cargando visualizador 3D...
      </Text>
    </Stack>
  </Box>
);

export interface MapaPageProps {
  readonly initialView?: MapViewMode;
}

/**
 * MapaContent - Contenido interno de la pagina de mapa.
 * Exportado para uso dentro de contextos que ya tienen MantineProvider.
 */
export function MapaContent({ initialView }: MapaPageProps = {}) {
  // Verificar permisos - solo miembros de la comision (admin/operador) ven las acciones internas
  const isCommissionMember = useCanAccess(['admin', 'operador']);
  const multiHazardEnabled = useMultiHazardGate();

  // Get selected satellite image
  const selectedImage = useSelectedImageListener();

  // DEM layers — find the dem_raw layer for 3D terrain
  const {
    layers: demLayers,
    loading: demLoading,
    error: demError,
    reload: reloadDem,
  } = useGeoLayers();
  const demRawLayer = demLayers.find((l) => l.tipo === 'dem_raw');
  const terrainStatus = resolveTerrainAvailability({
    loading: demLoading,
    error: demError,
    hasDemRaw: !!demRawLayer,
  });
  const terrainHint = terrainAvailabilityHint(terrainStatus);
  const reportAnchor = useReportAnchorStore((state) => state.anchor);

  // 2D/3D view toggle — UX-17 keeps 2D mounted after first 3D open.
  const [mapViewMode, setMapViewMode] = useState<MapViewMode>(
    () => initialView ?? readInitialMapViewMode()
  );
  const [threeDArmed, setThreeDArmed] = useState(
    () => (initialView ?? readInitialMapViewMode()) === '3d'
  );
  useEffect(() => {
    if (initialView) {
      setMapViewMode(initialView);
    }
  }, [initialView]);
  useEffect(() => {
    setThreeDArmed((prev) => shouldArmThreeD(prev, mapViewMode));
    if (mapViewMode === '2d') notifyMapPaneShown();
  }, [mapViewMode]);

  return (
    <MapPageViewProvider
      value={{
        mode: mapViewMode,
        setMode: setMapViewMode,
        terrainReady: terrainStatus === 'ready',
        terrainHint: terrainStatus === 'ready' ? null : terrainHint,
        terrainStatus,
        onRetryTerrain: () => void reloadDem(),
      }}
    >
      <Box
        style={{
          background: 'light-dark(var(--mantine-color-gray-0), var(--mantine-color-dark-8))',
        }}
        mih="100vh"
      >
        <Container
          fluid
          px={{ base: 'xs', md: 'md' }}
          py="xs"
          className={mapStyles.mapPageContainer}
        >
          {/* One compact row. 2D/3D, capa base and the satellite view live in the
            layers panel so this bar no longer spends a second row on them. */}
          <Paper shadow="sm" p="xs" mb="xs" radius="md" className={mapStyles.mapPageHeader}>
            <Group justify="space-between" wrap="wrap" gap="xs">
              <Group gap="xs" wrap="wrap">
                <Title order={1} fz="h5">
                  Mapa Interactivo
                </Title>
                <Text size="sm" c="dimmed">
                  Explorá las cuencas, caminos e infraestructura del consorcio
                </Text>
                {multiHazardEnabled && (
                  <Badge size="sm" color="institucional" variant="light">
                    Visor de riesgos disponible
                  </Badge>
                )}
                {selectedImage ? (
                  <Group gap={6} wrap="nowrap">
                    <IconSatellite size={16} color="var(--mantine-color-blue-6)" />
                    <Text size="xs" fw={500}>
                      Imagen satelital activa
                    </Text>
                    <Badge size="sm" color="institucional" variant="light">
                      {selectedImage.sensor}
                    </Badge>
                    <Text size="xs" c="dimmed">
                      {selectedImage.target_date} - {selectedImage.visualization_description}
                    </Text>
                    {isNisarSme2Sensor(selectedImage.sensor) && (
                      <Badge size="sm" color="alerta" variant="light">
                        Provisional / Experimental
                      </Badge>
                    )}
                  </Group>
                ) : (
                  <Group gap={6} wrap="nowrap">
                    <IconPhoto size={16} color="var(--cc-color-text-muted)" />
                    <Text size="sm" c="dimmed">
                      No hay imagen satelital seleccionada
                    </Text>
                  </Group>
                )}
                {isCommissionMember && (
                  <Button
                    component="a"
                    href={withBasePath('/admin/images')}
                    variant="light"
                    size="xs"
                    leftSection={<IconPhoto size={14} />}
                  >
                    {selectedImage ? 'Cambiar imagen' : 'Explorar imágenes'}
                  </Button>
                )}
              </Group>
              <Button
                component="a"
                href={withBasePath(
                  reportAnchor
                    ? `/participacion?ubicacion=elegida&lat=${reportAnchor.lat}&lng=${reportAnchor.lng}`
                    : '/participacion'
                )}
                size="sm"
                leftSection={<IconAlertTriangle size={16} />}
              >
                Reportar Incidente
              </Button>
            </Group>
          </Paper>

          {selectedImage && isNisarSme2Sensor(selectedImage.sensor) && (
            <Paper shadow="sm" p="xs" mb="xs" radius="md">
              <NisarSme2Legend />
            </Paper>
          )}

          {/* Mapa 2D o Terreno 3D */}
          <Paper
            shadow="sm"
            radius="md"
            className={mapStyles.mapPageCanvas}
            style={{ overflow: 'hidden' }}
            mb="sm"
          >
            {/*
            `.canvasHeightBudget` publishes the SAME `--map-canvas-height`
            as `.mapCanvasWrapper`. UX-17 hides rather than unmounts 2D.
          */}
            <MapViewPanes
              className={mapStyles.canvasHeightBudget}
              mode={mapViewMode}
              threeDArmed={threeDArmed}
              twoD={<MapaContenido />}
              threeD={
                demLoading && !demRawLayer ? (
                  THREE_D_FALLBACK
                ) : (
                  <Suspense fallback={THREE_D_FALLBACK}>
                    <TerrainViewer3D demLayerId={demRawLayer?.id} height="var(--map-canvas-height)" />
                  </Suspense>
                )
              }
            />
          </Paper>
        </Container>
      </Box>
    </MapPageViewProvider>
  );
}

/**
 * MapaPage - Page component (MantineProvider is provided by main.tsx).
 */
export default function MapaPage({ initialView }: MapaPageProps = {}) {
  return <MapaContent initialView={initialView} />;
}
