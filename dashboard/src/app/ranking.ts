import { AreaView, Band, RankingRow } from './api';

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
