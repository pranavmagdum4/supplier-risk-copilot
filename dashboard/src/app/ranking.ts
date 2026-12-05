import { AreaView, Band, DriverView, EvidenceRecord, RankingRow } from './api';

/** Pure helpers for the ranking table and badges. Kept free of Angular so they are easy to test. */

export type SortKey = 'rank' | 'supplier' | 'item' | 'route' | 'overall' | 'band' | 'coverage' | 'driver';
export type SortDir = 'asc' | 'desc' | '';

const BAND_ORDER: Record<Band, number> = { Low: 0, Medium: 1, High: 2, Critical: 3 };

function sortValue(row: RankingRow, key: SortKey): string | number {
  switch (key) {
    case 'rank':
      return row.rank;
    case 'supplier':
      return row.supplier_name.toLowerCase();
    case 'item':
      return (row.item_category ?? '').toLowerCase();
    case 'route':
      return `${row.origin_country ?? ''} ${row.destination_site ?? ''}`.toLowerCase();
    case 'overall':
      return row.overall_score ?? -1;
    case 'band':
      return row.band ? BAND_ORDER[row.band] : -1;
    case 'coverage':
      return row.known_signals;
    case 'driver':
      return row.top_driver?.score ?? -1;
  }
}

/**
 * Sort the ranking, but always pin unscored suppliers ("Needs data") to the top:
 * missing data is never low risk, so it must not sink to the bottom of any sort.
 */
export function sortRanking(rows: RankingRow[], key: SortKey, dir: SortDir): RankingRow[] {
  const pinned = rows.filter((r) => r.unscored);
  const scored = rows.filter((r) => !r.unscored);
  if (!dir) {
    return [...pinned, ...scored];
  }
  const sign = dir === 'asc' ? 1 : -1;
  const sorted = [...scored].sort((a, b) => {
    const va = sortValue(a, key);
    const vb = sortValue(b, key);
    if (va === vb) {
      return a.rank - b.rank;
    }
    return (va < vb ? -1 : 1) * sign;
  });
  return [...pinned, ...sorted];
}

export const AREA_SHORT: Record<string, string> = {
  Schedule: 'Schedule',
  Geopolitical: 'Geo',
  Tariff: 'Tariff',
  Logistics: 'Logistics',
};

export function coverageTooltip(area: AreaView): string {
  const state =
    area.coverage_state === 'scored'
      ? `scored ${area.score?.toFixed(1)}`
      : area.coverage_state === 'insufficient'
        ? 'insufficient data, not scored'
        : 'no data';
  const signals = area.signals.map((s) => `${s.signal_id} ${s.state}`).join(', ');
  return `${area.area}: ${state} (${area.known_signals}/${area.total_signals} known: ${signals})`;
}

export function bandClass(band: Band | null): string {
  return band ? `band-${band.toLowerCase()}` : 'band-unknown';
}

export function bandLabel(band: Band | null): string {
  return band ?? 'Unknown risk';
}

export const TIER_LABEL: Record<number, string> = { 1: 'Tier 1 · official', 2: 'Tier 2 · press', 3: 'Tier 3 · other' };

// --- Executive view helpers ---------------------------------------------------------------------

export const BANDS: (Band | 'Unknown')[] = ['Critical', 'High', 'Medium', 'Low', 'Unknown'];

export interface Kpis {
  bandCounts: Record<Band | 'Unknown', number>;
  averageCoverage: number;
  knownRisksUnscored: number;
  needsReview: number;
  verified: number;
  records: number;
  rejected: number;
}

/** A known signal sits in an area that isn't scored yet: a real risk the overall score can't see. */
export function hasUnscoredKnownRisk(row: RankingRow): boolean {
  return row.areas.some((a) => a.status !== 'OK' && a.signals.some((s) => s.state === 'known'));
}

export function computeKpis(rows: RankingRow[], evidence: EvidenceRecord[]): Kpis {
  const bandCounts: Kpis['bandCounts'] = { Critical: 0, High: 0, Medium: 0, Low: 0, Unknown: 0 };
  rows.forEach((r) => bandCounts[r.band ?? 'Unknown']++);
  // Search evidence is stored once per supplier sharing a key; count each key-level record once.
  const records = new Map<string, EvidenceRecord>();
  evidence
    .filter((e) => !e.source.startsWith('csv:'))
    .forEach((e) => records.set(e.record_id ?? `${e.scope}|${e.signal_id}|${e.quote}`, e));
  const all = [...records.values()];
  return {
    bandCounts,
    averageCoverage: rows.length ? rows.reduce((s, r) => s + r.coverage, 0) / rows.length : 0,
    knownRisksUnscored: rows.filter(hasUnscoredKnownRisk).length,
    needsReview: rows.filter((r) => r.needs_review).length,
    verified: all.filter((e) => e.source_verified).length,
    records: all.length,
    rejected: all.filter((e) => e.status === 'rejected').length,
  };
}

const LEVEL_BY_SCORE: Record<number, string> = { 10: 'low', 40: 'medium', 70: 'high', 90: 'severe' };

const LEVEL_LABELS: Record<string, Record<string, string>> = {
  G1: { low: 'Politically stable', medium: 'Political tension', high: 'Political unrest', severe: 'Political crisis' },
  G2: { low: 'No export controls', medium: 'Export-control exposure', high: 'Export licensing required', severe: 'Export ban or sanctions' },
  G3: { low: 'Route clear', medium: 'Chokepoint tension', high: 'Route disruption', severe: 'Route closed' },
  T2: { low: 'No tariff change', medium: 'Tariff change proposed', high: 'Tariff increase adopted', severe: 'Tariff increase imminent' },
  L1: { low: 'Port operating normally', medium: 'Port congestion', high: 'Severe port congestion', severe: 'Port closed' },
  L2: { low: 'Lane operating normally', medium: 'Lane disruption', high: 'Major lane disruption', severe: 'Lane suspended' },
};

function signedDays(n: number): string {
  return `${n > 0 ? '+' : n < 0 ? '−' : ''}${Math.abs(n)} days`;
}

/** Plain-language driver label, e.g. "Float −5 days", "No alternate supplier", "Political tension". */
export function driverLabel(d: DriverView, value?: number | boolean | null): string {
  const q = d.quote ?? '';
  switch (d.signal_id) {
    case 'S1': {
      const m = q.match(/slip (-?\d+) days/);
      return m ? `Slip ${signedDays(Number(m[1]))}` : 'Schedule slip';
    }
    case 'S2': {
      const m = q.match(/float (-?\d+) days/);
      return m ? `Float ${signedDays(Number(m[1]))}` : 'Float shortfall';
    }
    case 'S3': {
      const m = q.match(/([\d.]+)%/);
      return m ? `On-time rate ${Number(m[1]).toFixed(0)}%` : 'Low on-time rate';
    }
    case 'L3':
      return d.score > 0 ? 'No alternate supplier' : 'Alternate supplier qualified';
    case 'T1':
      return typeof value === 'number' ? `Tariff ${value}%` : 'Tariff rate';
  }
  const level = LEVEL_BY_SCORE[d.score] ?? 'medium';
  return LEVEL_LABELS[d.signal_id]?.[level] ?? d.signal_name;
}

export function sourceChip(d: DriverView): string {
  return d.source_kind === 'csv' ? 'CSV' : `T${d.source_tier ?? 3} · ${d.source_label}`;
}

export function driverTooltip(d: DriverView, label: string): string {
  const where = d.source_kind === 'csv' ? 'supplier CSV' : `${d.source_label}, tier ${d.source_tier ?? 3}`;
  const when = d.evidence_date ? `, ${d.date_basis === 'event' ? 'event' : 'published'} ${d.evidence_date}` : '';
  const unscored = d.area_scored ? '' : ' (area not scored yet)';
  return `${label}${unscored} · ${d.signal_id} score ${d.score}. “${d.quote ?? ''}” Source: ${where}${when}.`;
}

/** Evidence value for a driver (e.g. the T1 rate), matched on supplier, signal, source and quote. */
export function driverValue(d: DriverView, supplierId: string, evidence: EvidenceRecord[]): number | boolean | null {
  const e = evidence.find(
    (x) => x.supplier_id === supplierId && x.signal_id === d.signal_id && x.source === d.source && x.quote === d.quote,
  );
  return e?.value ?? null;
}

export const BAND_COLOR: Record<Band | 'Unknown', string> = {
  Critical: '#b91c1c',
  High: '#ea580c',
  Medium: '#ca8a04',
  Low: '#15803d',
  Unknown: '#6b7280',
};

// --- Data gaps table -----------------------------------------------------------------------------

export interface GapSupplier {
  supplier_id: string;
  tip: string;
}

export interface GapRow {
  area: string;
  count: number;
  total: number;
  suppliers: GapSupplier[];
}

/** One row per area: which suppliers it isn't scored for, and why (their missing / stale / rejected signals). */
export function dataGapRows(rows: RankingRow[], areas: string[]): GapRow[] {
  return areas
    .map((area) => {
      const suppliers = rows
        .map((r) => ({ r, a: r.areas.find((x) => x.area === area) }))
        .filter(({ a }) => a && a.status !== 'OK')
        .map(({ r, a }) => ({
          supplier_id: r.supplier_id,
          tip:
            `${r.supplier_id} ${r.supplier_name}: ` +
            a!.signals
              .filter((s) => s.state !== 'known')
              .map((s) => `${s.signal_id} ${s.state}`)
              .join(', '),
        }));
      return { area, count: suppliers.length, total: rows.length, suppliers };
    })
    .filter((g) => g.count > 0);
}

/** Display-only: upper-case the first letter ("optical transceivers" -> "Optical transceivers"). */
export function capitalizeFirst(value: string | null | undefined): string {
  return value ? value.charAt(0).toUpperCase() + value.slice(1) : '';
}
