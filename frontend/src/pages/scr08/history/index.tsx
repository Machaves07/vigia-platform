/**
 * SCR-08, grupo `history`: «Histórico de lo cerrado» (TASK-586; O-11; BR-APP-53, 57; UI-14 y
 * UI-20). Lo que el equipo ya cerró o descartó, aparte de la bandeja, que sigue siendo la cola de
 * lo pendiente.
 *
 * Una `KeysetTable` sobre `GET /loop/closed-findings` (desde la proyección, sin auditoría de
 * consulta): 50 filas por página con el cursor opaco del servidor, filtros de BR-LAZ-02 aplicados
 * en bloque con el botón (zona, familia, tier, estado y periodo, nunca por tecla) y «Actualizar»
 * a demanda. Cada fila abre la ficha de vida (`/findings/:finding_state_id/timeline`), que es la
 * lectura auditada. Las horas van en la zona horaria de la planta y, en zona unipersonal,
 * redondeadas a su ventana tal como las da el servidor (BR-LAZ-06).
 */
import { useCallback, useMemo, useState } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router';
import { areaChoices, zonesOfArea } from '@/components/AreaFilter/AreaFilter';
import { KeysetTable, type KeysetFilterField } from '@/components/KeysetTable/KeysetTable';
import type { KeysetFilters, KeysetRequest } from '@/components/KeysetTable/keyset';
import type { Origin } from '@/pages/shared/observationOrigin';
import { ScreenState } from '@/pages/shared/ScreenState';
import { TrialMark } from '@/pages/shared/Trial';
import { reasonList } from '@/ports/scr08Detail';
import type { Plant } from '@/ports/scr08Findings';
import {
  HISTORY_STATES,
  historyClock,
  readClosedPage,
  type ClosedFinding,
  type ClosedFindingsPage,
  type HistoryFilters,
} from '@/ports/scr08History';
import { text } from '@/texts';
import { label } from '@/texts/labels';
import { FAMILIES, TIERS, findingLabel } from '../inbox/FindingsView';
import { dayEnd, dayStart, filterTimeZone, FindingTime, useFindingsContext } from '../shared';
import styles from '../inbox/inbox.module.css';

const PARTITION_NOTICES: readonly string[] = ['projection_rebuilding', 'projection_diverged'];

/** La categoría de la clasificación vigente con la etiqueta de la lista de su resultado. */
function reasonText(finding: ClosedFinding): string {
  if (finding.reason_category === null || finding.classification_outcome === null)
    return text('scr08.history.no_reason');
  const list = reasonList(finding.classification_outcome);
  return list === null ? text('scr08.inbox.unknown') : label(list, finding.reason_category);
}

function yesNo(value: boolean): string {
  return text(value ? 'scr08.history.yes' : 'scr08.history.no');
}

/**
 * Los filtros aplicados en la forma del servidor; `null` si una fecha no es válida. Los días se
 * cuentan en la hora de la planta de la zona elegida (S3-11).
 */
function historyFilters(
  applied: KeysetFilters,
  plants: readonly Plant[],
  choices: readonly Plant[],
): HistoryFilters | null {
  const zone = applied.zone ?? '';
  // Área (TASK-622): sus zonas reales actuales, como en la bandeja, salvo que se haya elegido una.
  const area = applied.area ?? '';
  const areaZones = zone === '' && area !== '' ? zonesOfArea(choices, area) : [];
  const timeZone = filterTimeZone(plants, zone === '' ? null : zone);
  const family = FAMILIES.find((value) => value === applied.family);
  const tier = TIERS.find((value) => value === applied.tier);
  const state = HISTORY_STATES.find((value) => value === applied.state);
  const from = applied.from ?? '';
  const to = applied.to ?? '';
  const start = from === '' ? null : dayStart(from, timeZone);
  const end = to === '' ? null : dayEnd(to, timeZone);
  if ((from !== '' && start === null) || (to !== '' && end === null)) return null;
  return {
    ...(zone === '' ? {} : { zone_id: [zone] }),
    ...(areaZones.length === 0 ? {} : { zone_id: [...areaZones] }),
    ...(family === undefined ? {} : { family }),
    ...(tier === undefined ? {} : { tier }),
    ...(state === undefined ? {} : { lifecycle_state: [state] }),
    ...(start === null ? {} : { from: start.toISOString() }),
    ...(end === null ? {} : { to: end.toISOString() }),
  };
}

function HistoryTable({
  plants,
  choices,
}: {
  readonly plants: readonly Plant[];
  /** Las que ofrece el filtro: sin las retiradas. */
  readonly choices: readonly Plant[];
}) {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const [initialFilters] = useState(() => {
    const area = searchParams.get('area');
    return area === null || area === '' ? {} : { area };
  });
  const [partitions, setPartitions] = useState<ClosedFindingsPage['partitions']>([]);
  const [invalidPeriod, setInvalidPeriod] = useState(false);
  const [emptyArea, setEmptyArea] = useState(false);
  const fetchPage = useCallback(
    async (request: KeysetRequest, signal: AbortSignal) => {
      // Un área sin zonas actuales (también la de un ?area= viejo) no trae todo: lista vacía con su
      // aviso y ninguna petición, como la bandeja.
      const zone = request.filters.zone ?? '';
      const area = request.filters.area ?? '';
      const noZones = zone === '' && area !== '' && zonesOfArea(choices, area).length === 0;
      setEmptyArea(noZones);
      if (noZones) return { items: [], nextCursor: null };
      const filters = historyFilters(request.filters, plants, choices);
      setInvalidPeriod(filters === null);
      if (filters === null) return { items: [], nextCursor: null };
      const page = await readClosedPage(
        filters,
        request.cursor?.cursor ?? null,
        request.pageSize,
        signal,
      );
      if (request.cursor === null) setPartitions(page.partitions);
      return {
        items: page.items,
        nextCursor: page.next_cursor === null ? null : { cursor: page.next_cursor },
      };
    },
    [plants, choices],
  );
  const zones = useMemo(() => plants.flatMap((plant) => plant.zones), [plants]);
  const offered = useMemo(() => choices.flatMap((plant) => plant.zones), [choices]);
  const filterFields = useMemo<readonly KeysetFilterField[]>(
    () => [
      {
        name: 'zone',
        label: text('scr08.history.zone'),
        kind: 'select',
        options: offered.map((zone) => ({ value: zone.zone_id, label: zone.name })),
      },
      ...(areaChoices(choices).length === 0
        ? []
        : [
            {
              name: 'area',
              label: text('area_filter.label'),
              kind: 'select',
              options: areaChoices(choices).map((choice) => ({
                value: choice.areaId,
                label: choice.label,
              })),
            } satisfies KeysetFilterField,
          ]),
      ...(['family', 'tier', 'state'] as const).map((kind): KeysetFilterField => ({
        name: kind,
        label: text(`scr08.history.${kind}`),
        kind: 'select',
        options: (kind === 'family' ? FAMILIES : kind === 'tier' ? TIERS : HISTORY_STATES).map(
          (value) => ({ value, label: findingLabel(kind, value) }),
        ),
      })),
      { name: 'from', label: text('scr08.history.from'), kind: 'date' },
      { name: 'to', label: text('scr08.history.to'), kind: 'date' },
    ],
    [offered, choices],
  );
  const view = searchParams.toString();
  // A esta lista se vuelve desde la observación que se abra de ella (A-141).
  const origin = useMemo<Origin>(() => ({ from: 'closed', view }), [view]);
  const columns = useMemo(() => {
    const zoneName = (id: string) =>
      zones.find((zone) => zone.zone_id === id)?.name ?? text('scr08.inbox.unknown');
    const timeZone = (finding: ClosedFinding) =>
      plants.find((plant) => plant.plant_id === finding.plant_id)?.timezone ?? 'UTC';
    return [
      {
        id: 'zone',
        header: text('scr08.history.zone'),
        cell: (finding: ClosedFinding) => (
          <Link
            to={`/findings/${finding.finding_state_id}/timeline`}
            state={{ origin }}
            data-part="timeline_link"
            tabIndex={-1}
          >
            {zoneName(finding.zone_id)}
          </Link>
        ),
      },
      {
        id: 'family',
        header: text('scr08.history.family'),
        cell: (finding: ClosedFinding) => findingLabel('family', finding.family),
      },
      {
        id: 'tier',
        header: text('scr08.history.tier'),
        cell: (finding: ClosedFinding) => findingLabel('tier', finding.tier),
      },
      {
        id: 'state',
        header: text('scr08.history.state'),
        cell: (finding: ClosedFinding) => (
          <span data-part="state" data-value={finding.lifecycle_state}>
            {findingLabel('state', finding.lifecycle_state)}
            {finding.trial && (
              <>
                {' '}
                <TrialMark />
              </>
            )}
          </span>
        ),
      },
      {
        id: 'occurred',
        header: text('scr08.history.occurred'),
        cell: (finding: ClosedFinding) => (
          <>
            <FindingTime instant={finding.occurred_at} timeZone={timeZone(finding)} />
            {finding.time_aggregated && (
              <p data-part="aggregated">{text('scr08.history.aggregated')}</p>
            )}
          </>
        ),
      },
      {
        id: 'reason',
        header: text('scr08.history.reason'),
        cell: (finding: ClosedFinding) => reasonText(finding),
      },
      {
        id: 'action',
        header: text('scr08.history.action'),
        cell: (finding: ClosedFinding) => yesNo(finding.has_action),
      },
      {
        id: 'root_cause',
        header: text('scr08.history.root_cause'),
        cell: (finding: ClosedFinding) => yesNo(finding.has_signed_root_cause),
      },
    ];
  }, [plants, zones, origin]);
  return (
    <>
      {partitions.length > 0 && (
        <section
          aria-label={text('scr08.history.partition_notices')}
          className={styles.notices}
          data-part="partition_notices"
        >
          <h2>{text('scr08.history.partition_notices')}</h2>
          <ul>
            {partitions.map((partition) => (
              <li key={partition.plant_id}>
                {plants.find((plant) => plant.plant_id === partition.plant_id)?.name ??
                  partition.plant_id}
                {': '}
                {text(
                  PARTITION_NOTICES.includes(partition.notice)
                    ? `scr08.inbox.notice.${partition.notice}`
                    : 'scr08.inbox.unknown',
                )}
              </li>
            ))}
          </ul>
        </section>
      )}
      {invalidPeriod && <p role="alert">{text('scr08.history.invalid_period')}</p>}
      {emptyArea && <ScreenState state="empty" message={text('area_filter.empty_area')} />}
      <KeysetTable<ClosedFinding>
        caption={text('scr08.history.caption')}
        clock={historyClock()}
        fetchPage={fetchPage}
        rowKey={(finding) => finding.finding_state_id}
        columns={columns}
        filterFields={filterFields}
        initialFilters={initialFilters}
        onFiltersApplied={(applied) => {
          // La URL conserva el área elegida (TASK-622).
          setSearchParams(
            (previous) => {
              const next = new URLSearchParams(previous);
              const area = applied.area ?? '';
              if (area === '') next.delete('area');
              else next.set('area', area);
              return next;
            },
            { replace: true },
          );
        }}
        emptyText={text('scr08.history.empty')}
        onRowActivate={(finding) => {
          void navigate(`/findings/${finding.finding_state_id}/timeline`, { state: { origin } });
        }}
        cardsOnTablet
      />
    </>
  );
}

export default function Page() {
  const context = useFindingsContext();
  return (
    <main>
      <nav aria-label={text('scr08.history.navigation')}>
        <Link to="/findings">{text('scr08.history.inbox')}</Link>
      </nav>
      <header className={styles.header}>
        <h1>{text('scr08.history.title')}</h1>
      </header>
      <p>{text('scr08.history.intro')}</p>
      {/* Sin jerarquía, la lista igual se sirve: las zonas salen como «desconocida». */}
      {context.hierarchy.data === undefined && context.hierarchy.error === null ? (
        <ScreenState state="loading" />
      ) : (
        <HistoryTable plants={context.plants} choices={context.choices} />
      )}
    </main>
  );
}
