/**
 * «Expediente para una auditoría» del coordinador SST (entrega 7, 7C): pedir uno con sus fechas y sus
 * zonas, y los que ya pidió, con su descarga. Nadie escribe identificadores: al salir y volver están.
 *
 * Los videos solo se ofrecen si alguna zona elegida los tiene. La integridad va en una línea, con la
 * hora de la última comprobación, y nunca dice que todo está bien si no se sabe (`periods.ts`).
 */
import { useEffect, useRef, useState, type ReactNode } from 'react';
import { Link, useSearchParams } from 'react-router';

import { DateInput } from '@/components/DateFields/DateFields';
import { NoticeStack } from '@/components/NoticeStack/NoticeStack';
import { conjunction, fill } from '@/pages/scr13/metrics/format';
import { retiredName, withoutRetired } from '@/pages/shared/realZones';
import { ScreenState } from '@/pages/shared/ScreenState';
import { useRealZones } from '@/pages/shared/useRealZones';
import {
  conflictState,
  downloadHref,
  exportFailure,
  exportNotice,
  exportsClock,
  exportsPort,
  validRequest,
  type ExportRequest,
  type OwnExport,
  type Plant,
  type VolumeDownloads,
} from '@/ports/scr14Exports';
import { policyFor, screenKey, useScreenMutation, useScreenQuery } from '@/state/query';
import { useFormDraft, useUiSession } from '@/state/session';
import { text } from '@/texts';

import {
  dayAt,
  integrityOf,
  momentName,
  periodName,
  periodOf,
  shownState,
  sizeName,
  zoneOf,
  type Range,
} from './periods';
import { useWhilePreparing } from './useWhilePreparing';
import styles from './dossier.module.css';

const PAGE = 20;
const DAY = 86_400_000;
/** Las zonas de una solicitud, como mucho. */
const MAX_ZONES = 20;
const RANGES: readonly Range[] = ['month', 'quarter', 'custom'];

interface Session {
  readonly scope: string;
  readonly concession: string | null;
}

function Chips({ legend, children }: { readonly legend: string; readonly children: ReactNode }) {
  return (
    <fieldset>
      <legend>{legend}</legend>
      <div className={styles.chips}>{children}</div>
    </fieldset>
  );
}

function Chip({
  pressed,
  onPress,
  children,
}: {
  readonly pressed: boolean;
  readonly onPress: () => void;
  readonly children: ReactNode;
}) {
  return (
    <button type="button" aria-pressed={pressed} onClick={onPress}>
      {children}
    </button>
  );
}

/** La integridad en una línea. Si no se puede saber, lo dice: el silencio parecería un «bien». */
function IntegrityLine({
  plants,
  session,
}: {
  readonly plants: readonly Plant[];
  readonly session: Session;
}) {
  const results = useScreenQuery({
    key: screenKey({ screen: 'scr14', operation: 'GET /integrity/results', ...session }),
    policy: policyFor('GET /integrity/results'),
    // Se pide al abrir esta pantalla, una vez: quien va a entregar un expediente necesita saberlo.
    enabled: true,
    read: ({ signal }) => exportsPort.integrity.read({}, signal),
  });
  const now = exportsClock().now();
  const timeZone = zoneOf(plants[0]);
  // El sitio de la frase más larga, desde el principio: si la línea creciera al llegar, movería el
  // formulario de debajo y en una tableta se perdería la pulsación (Safari no ancla la página).
  const reserve = [
    `${text('scr14_dossier.integrity.old')} ${fill('scr14_dossier.integrity.last', { moment: momentName(new Date(now - 2 * DAY).toISOString(), timeZone, dayAt(now, timeZone)) })}`,
    text('scr14_dossier.integrity.unknown'),
  ].reduce((longest, each) => (each.length > longest.length ? each : longest));
  const line = { className: styles.integrity, 'data-part': 'integrity', 'data-reserve': reserve };
  if (results.error === null && results.data === undefined)
    return (
      <p {...line} role="status">
        <span className={styles.muted}>{text('scr14_dossier.integrity.checking')}</span>
      </p>
    );
  const found =
    results.error !== null || results.data === undefined
      ? ({ kind: 'unknown' } as const)
      : integrityOf(results.data.results, plants, now);
  const checkedAt = 'at' in found ? found.at : null;
  return (
    <p {...line} data-integrity={found.kind} role={found.kind === 'broken' ? 'alert' : 'status'}>
      <span>
        <b>{text(`scr14_dossier.integrity.${found.kind}`)}</b>{' '}
        {checkedAt !== null &&
          fill(
            found.kind === 'old'
              ? 'scr14_dossier.integrity.last'
              : 'scr14_dossier.integrity.checked',
            { moment: momentName(checkedAt, timeZone, dayAt(now, timeZone)) },
          )}
      </span>
    </p>
  );
}

function Prepare({
  plants: every,
  retired,
  clipZones,
  onAsked,
}: {
  /** Todas, también las retiradas. */
  readonly plants: readonly Plant[];
  readonly retired: ReadonlySet<string>;
  readonly clipZones: ReadonlySet<string>;
  readonly onAsked: () => void;
}) {
  // Borrador en memoria (NFR-APP-38): si la sesión vence a la mitad, vuelve tal cual al entrar.
  const [draft, dispatch] = useFormDraft('SCR-14', 'dossier');
  const keep = (field: string, value: string | boolean | readonly string[]) => {
    dispatch({ type: 'set_value', field, value });
  };
  const written = (field: string) => {
    const value = draft.values[field];
    return typeof value === 'string' ? value : '';
  };
  // Las retiradas solo entran si se piden: «Todas las zonas» son las reales.
  const withRetired = draft.values.with_retired === true;
  const plants = withRetired ? every : withoutRetired(every, retired);
  const plantId = written('plant_id');
  // Por omisión, una planta con alguna zona a la vista: no una con todas retiradas.
  const plant =
    plants.find((item) => item.plant_id === plantId) ??
    plants.find((item) => item.zones.length > 0) ??
    plants[0];
  const retiredHere = (every.find((item) => item.plant_id === plant?.plant_id)?.zones ?? []).filter(
    (zone) => retired.has(zone.zone_id),
  );
  const range = RANGES.find((item) => item === draft.values.range) ?? 'month';
  const custom = { from: written('from'), to: written('to') };
  /** Ninguna elegida: todas. */
  const kept = draft.values.zone_ids;
  const chosen: readonly string[] = Array.isArray(kept)
    ? (plant?.zones ?? []).map((zone) => zone.zone_id).filter((id) => kept.includes(id))
    : [];
  const clips = draft.values.clips === true;
  const [problem, setProblem] = useState<'dates' | 'zones' | null>(null);
  const [asked, setAsked] = useState(false);
  const request = useScreenMutation({
    write: (body: ExportRequest) => exportsPort.request.write({ body }),
    invalidates: { screen: 'scr14', resources: ['exports'] },
  });
  const all = plant?.zones ?? [];
  const zones = chosen.length === 0 ? all.map((zone) => zone.zone_id) : chosen;
  const withClips = zones.some((zone) => clipZones.has(zone));
  const notice = exportNotice(request.error);
  const changed = () => {
    setProblem(null);
    setAsked(false);
    request.reset();
  };
  const submit = () => {
    changed();
    if (zones.length === 0 || zones.length > MAX_ZONES) {
      setProblem('zones');
      return;
    }
    const period = periodOf(range, custom, exportsClock().now(), zoneOf(plant));
    const body = {
      plant_id: plant?.plant_id ?? '',
      zone_ids: [...zones],
      period: period ?? { from: '', to: '' },
      package_form: withClips && clips ? ('with_clips' as const) : ('without_clips' as const),
    };
    if (period === null || !validRequest(body)) {
      setProblem('dates');
      return;
    }
    void request
      .run(body)
      .then(() => {
        setAsked(true);
        onAsked();
      })
      .catch(() => undefined);
  };
  return (
    <form
      className={styles.card}
      aria-label={text('scr14_dossier.new')}
      noValidate
      onSubmit={(event) => {
        event.preventDefault();
        submit();
      }}
    >
      <h2>{text('scr14_dossier.new')}</h2>
      {plants.length > 1 && (
        <Chips legend={text('scr14_dossier.which_plant')}>
          {plants.map((item) => (
            <Chip
              key={item.plant_id}
              pressed={item === plant}
              onPress={() => {
                keep('plant_id', item.plant_id);
                keep('zone_ids', []);
                changed();
              }}
            >
              {item.name}
            </Chip>
          ))}
        </Chips>
      )}
      <Chips legend={text('scr14_dossier.which_dates')}>
        {RANGES.map((item) => (
          <Chip
            key={item}
            pressed={item === range}
            onPress={() => {
              keep('range', item);
              changed();
            }}
          >
            {text(`scr14_dossier.range.${item}`)}
          </Chip>
        ))}
      </Chips>
      {range === 'custom' && (
        <div className={styles.dates}>
          {(['from', 'to'] as const).map((end) => (
            <label key={end}>
              {text(`scr14_dossier.date_${end}`)}
              <DateInput
                name={end}
                value={custom[end]}
                onChange={(value) => {
                  keep(end, value);
                  changed();
                }}
              />
            </label>
          ))}
        </div>
      )}
      {problem === 'dates' && <p role="alert">{text('scr14_dossier.bad_dates')}</p>}
      <Chips legend={text('scr14_dossier.which_zones')}>
        <Chip
          pressed={chosen.length === 0}
          onPress={() => {
            keep('zone_ids', []);
            changed();
          }}
        >
          {text('scr14_dossier.all_zones')}
        </Chip>
        {all.map((zone) => (
          <Chip
            key={zone.zone_id}
            pressed={chosen.includes(zone.zone_id)}
            onPress={() => {
              keep(
                'zone_ids',
                chosen.includes(zone.zone_id)
                  ? chosen.filter((id) => id !== zone.zone_id)
                  : [...chosen, zone.zone_id],
              );
              changed();
            }}
          >
            {retired.has(zone.zone_id) ? retiredName(zone.name) : zone.name}
          </Chip>
        ))}
      </Chips>
      {retiredHere.length > 0 && (
        <label className={styles.clips} data-part="with_retired">
          <input
            type="checkbox"
            checked={withRetired}
            onChange={(event) => {
              keep('with_retired', event.target.checked);
              changed();
            }}
          />
          {fill('scr14_dossier.with_retired', { count: retiredHere.length })}
        </label>
      )}
      {problem === 'zones' && <p role="alert">{text('scr14_dossier.bad_zones')}</p>}
      {withClips && (
        <label className={styles.clips}>
          <input
            type="checkbox"
            checked={clips}
            onChange={(event) => {
              keep('clips', event.target.checked);
              changed();
            }}
          />
          {text('scr14_dossier.clips')}
        </label>
      )}
      <p className={styles.muted}>
        {text('scr14_dossier.includes')} {text('scr14_dossier.photos_stay')}
      </p>
      <NoticeStack
        notices={notice === null ? [] : [notice]}
        clock={exportsClock()}
        onDismiss={() => {
          request.reset();
        }}
        onRetry={submit}
      />
      {request.error !== null && notice === null && (
        <ScreenState state={exportFailure(request.error)} />
      )}
      <div className={styles.actions}>
        <button type="submit" className={styles.main} disabled={request.status === 'pending'}>
          {text('scr14_dossier.prepare')}
        </button>
        <span className={styles.muted} role="status">
          {text(asked ? 'scr14_dossier.asked' : 'scr14_dossier.will_tell')}
        </span>
      </div>
    </form>
  );
}

/** Los enlaces duran 15 minutos: se piden al pulsar y no se guardan. */
function Download({ item, name }: { readonly item: OwnExport; readonly name: string }) {
  const [found, setFound] = useState<VolumeDownloads | null>(null);
  const clock = exportsClock();
  const download = useScreenMutation({
    write: async (id: string) => {
      setFound(null);
      setFound(await exportsPort.volumes.read({ path: { export_id: id } }));
    },
    // Si ya no se puede bajar, la lista dice en qué quedó.
    invalidates: { screen: 'scr14', resources: ['exports'] },
  });
  const volumes = found?.volumes.filter(({ expires_at: at }) => clock.now() < Date.parse(at)) ?? [];
  return (
    <div className={styles.download}>
      <button
        type="button"
        aria-label={fill('scr14_dossier.download_named', { name })}
        disabled={download.status === 'pending'}
        onClick={() => {
          void download.run(item.export_id).catch(() => undefined);
        }}
      >
        {text('scr14_dossier.download')}
      </button>
      {download.error !== null && (
        <p role="alert">
          {text(
            conflictState(download.error) === null
              ? 'scr14_dossier.download_failed'
              : 'scr14_dossier.download_gone',
          )}
        </p>
      )}
      {volumes.length > 0 && (
        <ul aria-label={fill('scr14_dossier.files_named', { name })}>
          {volumes.map((volume) => (
            <li key={volume.volume}>
              <a href={downloadHref(volume.url)} target="_blank" rel="noopener noreferrer">
                {volumes.length === 1
                  ? text('scr14_dossier.file')
                  : fill('scr14_dossier.file_of', {
                      part: volume.volume,
                      count: volumes.length,
                    })}{' '}
                ({sizeName(volume.size_bytes)})
              </a>
            </li>
          ))}
          <li className={styles.muted}>{text('scr14_dossier.link_lifetime')}</li>
        </ul>
      )}
    </div>
  );
}

function Prepared({
  item,
  plants,
  retired,
  opened,
  unchecked,
}: {
  readonly item: OwnExport;
  /** Todas, también las retiradas: nombra lo que se pidió. */
  readonly plants: readonly Plant[];
  readonly retired: ReadonlySet<string>;
  /** Es la del aviso por el que se entró. */
  readonly opened: boolean;
  /** La última comprobación de cómo va falló. */
  readonly unchecked: boolean;
}) {
  const now = exportsClock().now();
  const plant = plants.find(({ plant_id: id }) => id === item.plant_id);
  const timeZone = zoneOf(plant);
  const today = dayAt(now, timeZone);
  const state = shownState(item, now);
  const name = periodName(item.period, timeZone, today);
  const zones = plant?.zones ?? [];
  // «Todas las zonas» son todas las reales; si además llevaba retiradas, se dice.
  const real = zones.filter(({ zone_id: id }) => !retired.has(id));
  const asked = ({ zone_id: id }: { readonly zone_id: string }) => item.zone_ids.includes(id);
  const where =
    real.length > 1 && real.every(asked)
      ? text(
          zones.some((zone) => retired.has(zone.zone_id) && asked(zone))
            ? 'scr14_dossier.all_zones_with_retired'
            : 'scr14_dossier.all_zones',
        )
      : conjunction(zones.filter(asked).map((zone) => zone.name));
  const done = state === 'ready' || state === 'expired' ? item.completed_at : null;
  const when = fill(done === null ? 'scr14_dossier.requested' : 'scr14_dossier.prepared', {
    moment: momentName(done ?? item.requested_at, timeZone, today),
  });
  const row = useRef<HTMLLIElement>(null);
  useEffect(() => {
    if (opened) row.current?.focus();
  }, [opened]);
  return (
    <li ref={row} tabIndex={-1} data-export={item.export_id} data-state={state}>
      <div>
        <b>{name}</b>
        <p className={styles.muted}>
          {[...(plants.length > 1 && plant !== undefined ? [plant.name] : []), where, when]
            .filter((part) => part !== '')
            .join(' · ')}
        </p>
        {(state === 'late' || state === 'failed' || state === 'expired') && (
          <p>{text(`scr14_dossier.hint.${state}`)}</p>
        )}
        {state === 'working' && unchecked && (
          <p role="status" data-part="unchecked">
            {text('scr14_dossier.unchecked')}
          </p>
        )}
      </div>
      {state === 'ready' ? (
        <Download item={item} name={name} />
      ) : (
        <span className={styles.tag}>
          {state === 'working' && item.progress_percent > 0
            ? fill('scr14_dossier.progress', { percent: item.progress_percent })
            : text(`scr14_dossier.state.${state}`)}
        </span>
      )}
    </li>
  );
}

/** Los que acaban de quedar listos, dichos a quien no ve la pantalla. */
function useJustReady(items: readonly OwnExport[] | undefined): readonly string[] {
  const before = useRef<ReadonlySet<string> | null>(null);
  const [ready, setReady] = useState<readonly string[]>([]);
  useEffect(() => {
    if (items === undefined) return;
    const working = new Set(
      items.filter((item) => !TERMINAL.has(item.export_state)).map((item) => item.export_id),
    );
    const was = before.current;
    before.current = working;
    if (was === null) return;
    const now = items.filter((item) => was.has(item.export_id) && item.export_state === 'ready');
    if (now.length > 0) setReady(now.map((item) => item.export_id));
  }, [items]);
  return ready;
}

const TERMINAL: ReadonlySet<string> = new Set(['ready', 'failed', 'expired']);

const EXPORT_ID = /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;

export function Dossier(): ReactNode {
  const { principal } = useUiSession();
  const session: Session = {
    scope: principal?.organization.organization_id ?? '',
    concession: principal?.concession_id ?? null,
  };
  const [search] = useSearchParams();
  // El aviso «ya está listo» trae el suyo en la dirección (A-141).
  const [opened] = useState(() => {
    const id = search.get('export_id') ?? '';
    return EXPORT_ID.test(id) ? id.toLowerCase() : null;
  });
  const [pages, setPages] = useState(1);
  // Hasta saber cuáles están retiradas no se ofrece nada: «Todas las zonas» son las reales.
  const hierarchy = useRealZones(
    useScreenQuery({
      key: screenKey({ screen: 'scr14', operation: 'GET /hierarchy', ...session }),
      policy: policyFor('GET /hierarchy'),
      read: ({ signal }) => exportsPort.hierarchy.read({}, signal),
    }),
  );
  const { retired } = hierarchy;
  const own = useScreenQuery({
    key: screenKey({
      screen: 'scr14',
      operation: 'GET /accreditation/exports',
      ...session,
      params: { pages },
    }),
    policy: policyFor('GET /accreditation/exports'),
    read: async ({ signal }) => {
      const items: OwnExport[] = [];
      let last = await exportsPort.own.read({ query: { limit: PAGE } }, signal);
      items.push(...last.items);
      // Las pedidas, y las que hagan falta para llegar a la del aviso.
      const wanted = (page: number) =>
        page < pages || (opened !== null && !items.some(({ export_id: id }) => id === opened));
      for (let page = 1; last.next_cursor !== null && wanted(page); page++) {
        last = await exportsPort.own.read(
          {
            query: {
              limit: PAGE,
              after_requested_at: last.next_cursor.requested_at,
              after_export_id: last.next_cursor.export_id,
            },
          },
          signal,
        );
        items.push(...last.items);
      }
      return { items, more: last.next_cursor !== null, clipZones: last.clip_zone_ids };
    },
  });
  // Con las retiradas: lo que ya se pidió de ellas se sigue nombrando y descargando.
  const plants = hierarchy.full?.plants ?? [];
  const now = exportsClock().now();
  useWhilePreparing(
    own.data?.items.some((item) => shownState(item, now) === 'working') ?? false,
    own.refresh,
    own.error !== null,
  );
  const justReady = useJustReady(own.data?.items);
  const nameOf = (id: string) => {
    const item = own.data?.items.find(({ export_id: each }) => each === id);
    if (item === undefined) return '';
    const plant = plants.find(({ plant_id: each }) => each === item.plant_id);
    return periodName(item.period, zoneOf(plant), dayAt(now, zoneOf(plant)));
  };
  const verifies = principal?.effective_permissions.includes('integrity.verify') ?? false;
  return (
    <main className={styles.page}>
      <header>
        <Link to="/reports">‹ {text('coordinator.menu.reports')}</Link>
        <h1 tabIndex={-1}>{text('scr14_dossier.title')}</h1>
        <p className={styles.lead}>{text('scr14_dossier.lead')}</p>
      </header>
      {hierarchy.data === undefined ? (
        hierarchy.error === null ? (
          <ScreenState state="loading" />
        ) : (
          <ScreenState
            state="error"
            onRetry={() => {
              void hierarchy.refresh();
            }}
          />
        )
      ) : (
        <>
          {verifies && <IntegrityLine plants={plants} session={session} />}
          <Prepare
            plants={plants}
            retired={retired}
            clipZones={new Set(own.data?.clipZones ?? [])}
            onAsked={() => {
              setPages(1);
            }}
          />
          <section className={styles.card} aria-label={text('scr14_dossier.done')}>
            <h2>{text('scr14_dossier.done')}</h2>
            <p className={styles.said} role="status" data-part="just_ready">
              {justReady.length === 0
                ? ''
                : fill('scr14_dossier.just_ready', { name: conjunction(justReady.map(nameOf)) })}
            </p>
            {own.data === undefined ? (
              <ScreenState state={own.error === null ? 'loading' : exportFailure(own.error)} />
            ) : own.data.items.length === 0 ? (
              <p className={styles.muted}>{text('scr14_dossier.none')}</p>
            ) : (
              <>
                {own.error !== null && <p role="alert">{text('scr14_dossier.stale')}</p>}
                <ul className={styles.list}>
                  {own.data.items.map((item) => (
                    <Prepared
                      key={item.export_id}
                      item={item}
                      plants={plants}
                      retired={retired}
                      opened={item.export_id === opened}
                      unchecked={own.error !== null}
                    />
                  ))}
                </ul>
                {own.data.more && (
                  <button
                    type="button"
                    disabled={own.isFetching}
                    onClick={() => {
                      setPages(pages + 1);
                    }}
                  >
                    {text('scr14_dossier.more')}
                  </button>
                )}
              </>
            )}
          </section>
          {verifies && (
            <details>
              <summary>{text('scr14_dossier.technical')}</summary>
              <p className={styles.muted}>{text('scr14_dossier.technical_hint')}</p>
              <Link to="/integrity">{text('scr14_dossier.technical_open')}</Link>
            </details>
          )}
        </>
      )}
    </main>
  );
}
