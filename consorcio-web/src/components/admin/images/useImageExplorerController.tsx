import { useMediaQuery } from '@mantine/hooks';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useImageComparison } from '../../../hooks/useImageComparison';
import { useSelectedImage } from '../../../hooks/useSelectedImage';
import { apiFetch, GEE_TIMEOUT } from '../../../lib/api';
import { mediaMinWidth } from '../../../lib/breakpoints';
import { logger } from '../../../lib/logger';
import { showError, showSuccess } from '../../../lib/notifications';
import type {
  HistoricFloodEvent,
  ImageryPair,
  ImageryShortlistRow,
} from './ImageExplorerExtremeEvents';
import {
  buildVisualizationOptions,
  createSelectedImageFromResult,
  explorerDaysBuffer,
  explorerSceneVisualization,
  type ImageResultLike,
  type ImageSceneLike,
  type ImageSensor,
  isImageSensor,
  isOpticalSensor,
} from './imageExplorerUtils';
import { useImageExplorerMap } from './useImageExplorerMap';

interface Visualization {
  id: string;
  description: string;
}

interface AvailableDatesResponse {
  dates: string[];
}

interface ScenesResponse {
  scenes: ImageSceneLike[];
}

function isVisualization(value: unknown): value is Visualization {
  return (
    !!value &&
    typeof value === 'object' &&
    typeof (value as { id?: unknown }).id === 'string' &&
    typeof (value as { description?: unknown }).description === 'string'
  );
}

function isHistoricFlood(value: unknown): value is HistoricFloodEvent {
  return (
    !!value &&
    typeof value === 'object' &&
    typeof (value as { id?: unknown }).id === 'string' &&
    typeof (value as { name?: unknown }).name === 'string' &&
    typeof (value as { date?: unknown }).date === 'string'
  );
}

function isShortlistRow(value: unknown): value is ImageryShortlistRow {
  if (!value || typeof value !== 'object') return false;
  const row = value as Record<string, unknown>;
  return (
    typeof row.rank === 'number' &&
    typeof row.sensor === 'string' &&
    typeof row.scene_id === 'string' &&
    typeof row.scene_date === 'string' &&
    typeof row.visualization === 'string'
  );
}

function parseShortlistMap(payload: unknown): Record<string, ImageryShortlistRow[]> {
  if (!payload || typeof payload !== 'object') return {};
  const raw = (payload as { shortlists?: unknown }).shortlists;
  if (!raw || typeof raw !== 'object') return {};
  const mapped: Record<string, ImageryShortlistRow[]> = {};
  for (const [eventId, rows] of Object.entries(raw as Record<string, unknown>)) {
    mapped[eventId] = Array.isArray(rows) ? rows.filter(isShortlistRow) : [];
  }
  return mapped;
}

function parsePairs(payload: unknown): Record<string, ImageryPair> {
  if (!payload || typeof payload !== 'object') return {};
  const raw = (payload as { pairs?: unknown }).pairs;
  if (!raw || typeof raw !== 'object') return {};
  const mapped: Record<string, ImageryPair> = {};
  for (const [eventId, value] of Object.entries(raw as Record<string, unknown>)) {
    if (!value || typeof value !== 'object') continue;
    const bucket = value as { pre?: unknown; post?: unknown };
    mapped[eventId] = {
      pre: isShortlistRow(bucket.pre) ? bucket.pre : null,
      post: isShortlistRow(bucket.post) ? bucket.post : null,
    };
  }
  return mapped;
}

function normalizeUniqueDates(values: unknown): string[] {
  if (!Array.isArray(values)) return [];
  return [...new Set(values.filter((value): value is string => typeof value === 'string'))].sort();
}

function parseIsoYearMonthIndex(dateStr: string): { year: number; monthIndex: number } | null {
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(dateStr.trim());
  if (match) {
    const year = Number(match[1]);
    const month = Number(match[2]);
    if (Number.isFinite(year) && Number.isFinite(month) && month >= 1 && month <= 12) {
      return { year, monthIndex: month - 1 };
    }
  }
  const parsed = new Date(dateStr);
  if (Number.isNaN(parsed.getTime())) return null;
  return { year: parsed.getFullYear(), monthIndex: parsed.getMonth() };
}

function isImageScene(value: unknown): value is ImageSceneLike {
  return (
    !!value &&
    typeof value === 'object' &&
    typeof (value as { id?: unknown }).id === 'string' &&
    typeof (value as { label?: unknown }).label === 'string' &&
    typeof (value as { tile_url?: unknown }).tile_url === 'string'
  );
}

const API_BASE = '/geo/gee/images';

async function fetchShortlistResult(
  row: ImageryShortlistRow,
  maxCloud: string,
  signal: AbortSignal
): Promise<ImageResultLike | null> {
  if (!isImageSensor(row.sensor)) return null;
  const nextSensor = row.sensor;
  const nextVis = explorerSceneVisualization(nextSensor, row.visualization);
  const isL7 = nextSensor === 'landsat7';
  const params = new URLSearchParams({
    target_date: row.scene_date,
    days_buffer: explorerDaysBuffer(nextSensor, isL7 ? 'composite' : 'scene'),
    visualization: nextVis,
    mode: isL7 ? 'composite' : 'scene',
  });
  if (isOpticalSensor(nextSensor)) params.append('max_cloud', maxCloud);
  return apiFetch<ImageResultLike>(`${API_BASE}/${nextSensor}?${params}`, {
    signal,
    timeout: GEE_TIMEOUT,
  });
}

export function useImageExplorerController() {
  // Escritorio desde `sm` (48em). El literal `max-width: 768px` no estaba en
  // la escala de Mantine y a 768px exacto no coincidía con el shell de admin.
  const isDesktop = useMediaQuery(mediaMinWidth('sm'), true, {
    getInitialValueInEffect: false,
  });
  const isMobile = !isDesktop;
  const now = new Date();

  const [loading, setLoading] = useState(false);
  const [loadingDates, setLoadingDates] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<ImageResultLike | null>(null);
  const [calendarYear, setCalendarYear] = useState(now.getFullYear());
  const [calendarMonth, setCalendarMonth] = useState(now.getMonth());
  const [availableDates, setAvailableDates] = useState<string[]>([]);
  const [selectedDay, setSelectedDay] = useState<string | null>(null);
  // Panel admin/images: el operador necesita ver MÁS imágenes disponibles
  // (incluyendo días parcialmente nubosos) para tener más fechas elegibles.
  // El default global de `config.analysis.default_max_cloud` (20) es para
  // análisis automatizados — acá lo ignoramos a propósito.
  const [maxCloud, setMaxCloud] = useState<string>('80');
  const [visualization, setVisualization] = useState<string>('falso_color');
  const [sensor, setSensor] = useState<ImageSensor>('sentinel2');
  const [compositionMode, setCompositionMode] = useState<'scene' | 'composite'>('scene');
  const [scenes, setScenes] = useState<ImageSceneLike[]>([]);
  const [selectedSceneId, setSelectedSceneId] = useState<string | null>(null);
  const [visualizations, setVisualizations] = useState<Visualization[]>([]);
  const [historicFloods, setHistoricFloods] = useState<HistoricFloodEvent[]>([]);
  const [shortlists, setShortlists] = useState<Record<string, ImageryShortlistRow[]>>({});
  const [pairs, setPairs] = useState<Record<string, ImageryPair>>({});

  const { selectedImage, setSelectedImage, clearSelectedImage } = useSelectedImage();
  const {
    comparison,
    setLeftImage,
    setRightImage,
    clearComparison,
    isReady: comparisonReady,
  } = useImageComparison();
  const { mapRef, updateTileLayer, updateWaterMask, fitZona } = useImageExplorerMap();

  // GEE requests take seconds: without these guards a stale response can
  // overwrite a newer one, and the generic day-fetch effect would clobber the
  // result loaded by loadHistoricFlood (auditoría 2026-07-09, hallazgos 1 y 4).
  const imageRequestRef = useRef<AbortController | null>(null);
  // Holds the day whose generic fetch must be skipped (set by loadHistoricFlood).
  // Stores the day string — not a boolean — so a re-click on the same flood
  // (where setSelectedDay is an Object.is no-op and the effect never runs)
  // cannot leave a dangling flag that would swallow a later day selection.
  const suppressDayFetchRef = useRef<string | null>(null);
  const activeHistoricFloodRef = useRef<{ id: string; date: string } | null>(null);

  const availableDatesSet = useMemo(() => new Set(availableDates), [availableDates]);
  const visOptions = buildVisualizationOptions(sensor, visualizations);
  // `!!result` primero: sin resultado ambos lados son `undefined` y la
  // comparación daba `true` ("ya seleccionada") con el explorador vacío.
  // Hoy no se nota porque el consumidor lo renderiza bajo `{result && …}`,
  // pero deja una trampa para el próximo que lo use fuera de ese guard.
  const isCurrentImageSelected = !!result && selectedImage?.tile_url === result.tile_url;

  const fetchImageForDate = useCallback(
    async (dateStr: string) => {
      imageRequestRef.current?.abort();
      const controller = new AbortController();
      imageRequestRef.current = controller;
      setLoading(true);
      setError(null);
      try {
        const endpoint = sensor;
        const isLandsat7Composite = sensor === 'landsat7' && compositionMode === 'composite';
        const params = new URLSearchParams({
          target_date: dateStr,
          days_buffer: explorerDaysBuffer(sensor, isLandsat7Composite ? 'composite' : 'scene'),
          visualization,
          mode: isLandsat7Composite ? 'composite' : 'scene',
        });
        if (isOpticalSensor(sensor)) params.append('max_cloud', maxCloud);
        const data = await apiFetch<ImageResultLike>(`${API_BASE}/${endpoint}?${params}`, {
          signal: controller.signal,
          timeout: GEE_TIMEOUT,
        });
        if (controller.signal.aborted) return;
        setResult(data);
        setSelectedSceneId(null);
        updateTileLayer(data.tile_url);
      } catch (err) {
        if (controller.signal.aborted) return;
        setError(err instanceof Error ? err.message : 'Error desconocido');
      } finally {
        if (imageRequestRef.current === controller) setLoading(false);
      }
    },
    [compositionMode, maxCloud, sensor, updateTileLayer, visualization]
  );

  const loadHistoricFlood = useCallback(
    async (floodId: string, customVis?: string) => {
      imageRequestRef.current?.abort();
      const controller = new AbortController();
      imageRequestRef.current = controller;
      setLoading(true);
      setError(null);
      const vis = customVis ?? visualization;
      try {
        const data = await apiFetch<ImageResultLike>(
          `${API_BASE}/historic-floods/${floodId}?visualization=${vis}`,
          { signal: controller.signal, timeout: GEE_TIMEOUT }
        );
        if (controller.signal.aborted) return;
        setResult(data);
        updateTileLayer(data.tile_url);
        if (data.flood_info) {
          activeHistoricFloodRef.current = { id: floodId, date: data.flood_info.date };
          const parsedFlood = parseIsoYearMonthIndex(data.flood_info.date);
          if (parsedFlood) {
            setCalendarYear(parsedFlood.year);
            setCalendarMonth(parsedFlood.monthIndex);
          }
          // Sync the calendar with the flood date WITHOUT letting the generic
          // day-fetch effect replace the historic result we just rendered.
          suppressDayFetchRef.current = data.flood_info.date;
          setSelectedDay(data.flood_info.date);
        }
      } catch (err) {
        if (controller.signal.aborted) return;
        setError(err instanceof Error ? err.message : 'Error desconocido');
      } finally {
        if (imageRequestRef.current === controller) setLoading(false);
      }
    },
    [updateTileLayer, visualization]
  );

  const loadShortlistScene = useCallback(
    async (row: ImageryShortlistRow) => {
      if (!isImageSensor(row.sensor)) return;
      activeHistoricFloodRef.current = null;
      const nextSensor = row.sensor;
      const nextVis = explorerSceneVisualization(nextSensor, row.visualization);
      const isL7 = nextSensor === 'landsat7';
      // Suppress day-fetch effect and set selected day SYNCHRONOUSLY before await apiFetch,
      // preventing any re-renders from triggering fetchImageForDate and aborting this request.
      suppressDayFetchRef.current = row.scene_date;
      setSelectedDay(row.scene_date);
      setSensor(nextSensor);
      setVisualization(nextVis);
      setCompositionMode(isL7 ? 'composite' : 'scene');
      imageRequestRef.current?.abort();
      const controller = new AbortController();
      imageRequestRef.current = controller;
      setLoading(true);
      setError(null);
      try {
        const data = await fetchShortlistResult(row, maxCloud, controller.signal);
        if (controller.signal.aborted || !data) return;
        setResult(data);
        setSelectedSceneId(null);
        updateTileLayer(data.tile_url);
        const [year, month] = row.scene_date.split('-').map(Number);
        if (year && month) {
          setCalendarYear(year);
          setCalendarMonth(month - 1);
        }
      } catch (err) {
        if (controller.signal.aborted) return;
        setError(err instanceof Error ? err.message : 'Error desconocido');
      } finally {
        if (imageRequestRef.current === controller) setLoading(false);
      }
    },
    [maxCloud, updateTileLayer]
  );

  /** Load event pre/post shortlist rows into the comparison tray (Antes/Después). */
  const publishPairFromShortlist = useCallback(
    async (pair: ImageryPair) => {
      if (!pair.pre || !pair.post) return;
      activeHistoricFloodRef.current = null;
      imageRequestRef.current?.abort();
      const controller = new AbortController();
      imageRequestRef.current = controller;
      setLoading(true);
      setError(null);
      try {
        const [preData, postData] = await Promise.all([
          fetchShortlistResult(pair.pre, maxCloud, controller.signal),
          fetchShortlistResult(pair.post, maxCloud, controller.signal),
        ]);
        if (controller.signal.aborted) return;
        const left = createSelectedImageFromResult(preData);
        const right = createSelectedImageFromResult(postData);
        if (!left || !right) {
          const msg = 'No se pudo armar el par Antes/Después desde el evento.';
          setError(msg);
          showError('Par incompleto', msg);
          return;
        }
        setLeftImage(left);
        setRightImage(right);
        // Preview the Después scene so the operator sees what was published.
        if (isImageSensor(pair.post.sensor)) {
          const nextVis = explorerSceneVisualization(pair.post.sensor, pair.post.visualization);
          suppressDayFetchRef.current = pair.post.scene_date;
          setSelectedDay(pair.post.scene_date);
          setSensor(pair.post.sensor);
          setVisualization(nextVis);
          setCompositionMode(pair.post.sensor === 'landsat7' ? 'composite' : 'scene');
        }
        if (postData) {
          setResult(postData);
          setSelectedSceneId(null);
          updateTileLayer(postData.tile_url);
        }
        const [year, month] = pair.post.scene_date.split('-').map(Number);
        if (year && month) {
          setCalendarYear(year);
          setCalendarMonth(month - 1);
        }
        showSuccess('Par listo', 'Antes/Después cargados. Usá Abrir en mapa en la bandeja.');
      } catch (err) {
        if (controller.signal.aborted) return;
        const msg = err instanceof Error ? err.message : 'Error desconocido';
        setError(msg);
        showError('Par incompleto', msg);
      } finally {
        if (imageRequestRef.current === controller) setLoading(false);
      }
    },
    [maxCloud, setLeftImage, setRightImage, updateTileLayer]
  );

  const handleSelectImage = useCallback(() => {
    const imageData = createSelectedImageFromResult(result);
    if (imageData) setSelectedImage(imageData);
  }, [result, setSelectedImage]);

  const handleSetLeftImage = useCallback(() => {
    const imageData = createSelectedImageFromResult(result);
    if (imageData) setLeftImage(imageData);
  }, [result, setLeftImage]);

  const handleSetRightImage = useCallback(() => {
    const imageData = createSelectedImageFromResult(result);
    if (imageData) setRightImage(imageData);
  }, [result, setRightImage]);

  const handleSelectDay = useCallback((dateStr: string) => {
    activeHistoricFloodRef.current = null;
    // An explicit calendar click must always fetch, even if a historic-flood
    // suppression for this same day is still pending.
    suppressDayFetchRef.current = null;
    setSelectedDay(dateStr);
    setSelectedSceneId(null);
  }, []);

  const handleSelectScene = useCallback(
    (scene: ImageSceneLike) => {
      setResult(scene);
      setSelectedSceneId(scene.id);
      updateTileLayer(scene.tile_url);
    },
    [updateTileLayer]
  );

  // Compute both fields from current state and set each purely. Nesting
  // setCalendarYear inside a setCalendarMonth updater made the year jump by 2
  // on Dec↔Jan crossings: StrictMode double-invokes updaters, firing the
  // nested year setter twice.
  const handlePrevMonth = useCallback(() => {
    activeHistoricFloodRef.current = null;
    if (calendarMonth === 0) {
      setCalendarMonth(11);
      setCalendarYear(calendarYear - 1);
    } else {
      setCalendarMonth(calendarMonth - 1);
    }
    setSelectedDay(null);
  }, [calendarMonth, calendarYear]);

  const handleNextMonth = useCallback(() => {
    activeHistoricFloodRef.current = null;
    const today = new Date();
    const nextMonth = calendarMonth === 11 ? 0 : calendarMonth + 1;
    const nextYear = calendarMonth === 11 ? calendarYear + 1 : calendarYear;
    if (
      nextYear > today.getFullYear() ||
      (nextYear === today.getFullYear() && nextMonth > today.getMonth())
    )
      return;
    setCalendarMonth(nextMonth);
    setCalendarYear(nextYear);
    setSelectedDay(null);
  }, [calendarMonth, calendarYear]);

  const handleMonthYearChange = useCallback((year: number, month: number) => {
    activeHistoricFloodRef.current = null;
    setCalendarYear(year);
    setCalendarMonth(month);
    setSelectedDay(null);
    setResult(null);
    setScenes([]);
    setSelectedSceneId(null);
  }, []);

  const handleSetVisualization = useCallback(
    (nextVis: string) => {
      setVisualization(nextVis);
      if (activeHistoricFloodRef.current && selectedDay === activeHistoricFloodRef.current.date) {
        suppressDayFetchRef.current = selectedDay;
        void loadHistoricFlood(activeHistoricFloodRef.current.id, nextVis);
      }
    },
    [loadHistoricFlood, selectedDay]
  );

  useEffect(() => {
    const controller = new AbortController();
    apiFetch<unknown>(`${API_BASE}/visualizations`, { signal: controller.signal })
      .then((data) => {
        const items = Array.isArray(data) ? data.filter(isVisualization) : [];
        setVisualizations(items);
      })
      .catch((err) => {
        if (controller.signal.aborted) return;
        logger.error('Error fetching visualizations:', err);
        setVisualizations([]);
      });
    apiFetch<unknown>(`${API_BASE}/historic-floods`, { signal: controller.signal })
      .then((data) => {
        const floods =
          data && typeof data === 'object' && Array.isArray((data as { floods?: unknown[] }).floods)
            ? (data as { floods: unknown[] }).floods.filter(isHistoricFlood)
            : [];
        setHistoricFloods(floods);
        return apiFetch<unknown>(`${API_BASE}/imagery-shortlists`, {
          signal: controller.signal,
        })
          .then((payload) => {
            if (controller.signal.aborted) return;
            setShortlists(parseShortlistMap(payload));
            setPairs(parsePairs(payload));
          })
          .catch((err) => {
            if (controller.signal.aborted) return;
            logger.error('Error fetching imagery shortlists:', err);
            setShortlists({});
            setPairs({});
          });
      })
      .catch((err) => {
        if (controller.signal.aborted) return;
        logger.error('Error fetching historic floods:', err);
        setHistoricFloods([]);
        setShortlists({});
        setPairs({});
      });
    return () => controller.abort();
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    setLoadingDates(true);
    setAvailableDates([]);
    setScenes([]);
    setSelectedSceneId(null);
    const params = new URLSearchParams({
      year: String(calendarYear),
      month: String(calendarMonth + 1),
      sensor,
    });
    if (isOpticalSensor(sensor)) params.append('max_cloud', maxCloud);
    apiFetch<AvailableDatesResponse>(`${API_BASE}/available-dates?${params}`, {
      signal: controller.signal,
      timeout: GEE_TIMEOUT,
    })
      .then((data) => {
        if (controller.signal.aborted) return;
        setAvailableDates(normalizeUniqueDates(data.dates));
      })
      .catch((err) => {
        if (controller.signal.aborted) return;
        logger.error('Error fetching available dates:', err);
        setAvailableDates([]);
        setError(
          err instanceof Error ? err.message : 'No se pudieron cargar las fechas disponibles'
        );
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoadingDates(false);
      });
    return () => controller.abort();
  }, [calendarMonth, calendarYear, sensor, maxCloud]);

  useEffect(() => {
    if (selectedDay) {
      if (suppressDayFetchRef.current === selectedDay) {
        suppressDayFetchRef.current = null;
        return;
      }
      if (activeHistoricFloodRef.current && activeHistoricFloodRef.current.date === selectedDay) {
        return;
      }
      activeHistoricFloodRef.current = null;
      fetchImageForDate(selectedDay);
    } else {
      activeHistoricFloodRef.current = null;
      setScenes([]);
      setSelectedSceneId(null);
    }
  }, [fetchImageForDate, selectedDay]);

  useEffect(() => {
    if (!selectedDay || !sensor.startsWith('landsat')) {
      setScenes([]);
      return;
    }
    const controller = new AbortController();
    const params = new URLSearchParams({
      target_date: selectedDay,
      days_buffer: '1',
      visualization,
      max_cloud: maxCloud,
    });
    apiFetch<ScenesResponse>(`${API_BASE}/scenes/${sensor}?${params}`, {
      signal: controller.signal,
      timeout: GEE_TIMEOUT,
    })
      .then((data) => {
        const safeScenes = Array.isArray(data.scenes) ? data.scenes.filter(isImageScene) : [];
        setScenes(safeScenes);
      })
      .catch((err) => {
        if (controller.signal.aborted) return;
        logger.error('Error fetching scenes:', err);
        setScenes([]);
      });
    return () => controller.abort();
  }, [maxCloud, selectedDay, sensor, visualization]);

  return {
    isMobile,
    mapRef,
    fitZona,
    loading,
    loadingDates,
    error,
    result,
    calendarYear,
    calendarMonth,
    availableDatesSet,
    selectedDay,
    maxCloud,
    visualization,
    sensor,
    compositionMode,
    scenes,
    selectedSceneId,
    historicFloods,
    shortlists,
    pairs,
    selectedImage,
    comparison,
    comparisonReady,
    visOptions,
    isCurrentImageSelected,
    setSensor,
    setVisualization: handleSetVisualization,
    setMaxCloud,
    setCompositionMode,
    setSelectedDay,
    setResult,
    clearSelectedImage,
    clearComparison,
    handleSelectDay,
    handleSelectScene,
    handlePrevMonth,
    handleNextMonth,
    handleMonthYearChange,
    handleSelectImage,
    handleSetLeftImage,
    handleSetRightImage,
    setLeftImage,
    setRightImage,
    loadHistoricFlood,
    loadShortlistScene,
    publishPairFromShortlist,
    updateWaterMask,
  };
}
