import { DecimalPipe, NgTemplateOutlet } from '@angular/common';
import { ChangeDetectionStrategy, Component, computed, inject, input, signal } from '@angular/core';
import { MatSortModule, Sort } from '@angular/material/sort';
import { MatTooltipModule } from '@angular/material/tooltip';
import { EvidenceRecord, RankingRow } from '../api';
import {
  BAND_COLOR,
  SortDir,
  SortKey,
  driverLabel,
  driverTooltip,
  driverValue,
  sortRanking,
  sourceChip,
} from '../ranking';
import { RunStore } from '../run-store';
import { BandChip, CoverageSquares } from '../shared/badges';
import { CapitalizePipe } from '../shared/capitalize.pipe';

interface ViewRow {
  row: RankingRow;
  laneTip: string;
  barWidth: number;
  barColor: string;
  driver: { label: string; chip: string; tip: string; csv: boolean; unscored: boolean } | null;
}

@Component({
  selector: 'app-ranking-table',
  imports: [MatSortModule, MatTooltipModule, DecimalPipe, NgTemplateOutlet, BandChip, CoverageSquares, CapitalizePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './ranking-table.html',
  styleUrl: './ranking-table.scss',
})
export class RankingTable {
  protected readonly store = inject(RunStore);
  readonly rows = input.required<RankingRow[]>();
  readonly evidence = input.required<EvidenceRecord[]>();

  private readonly sort = signal<{ key: SortKey; dir: SortDir }>({ key: 'rank', dir: '' });

  private readonly view = computed<ViewRow[]>(() => {
    const evidence = this.evidence();
    return sortRanking(this.rows(), this.sort().key, this.sort().dir).map((row) => {
      const d = row.top_driver;
      const label = d ? driverLabel(d, driverValue(d, row.supplier_id, evidence)) : '';
      return {
        row,
        laneTip: `Origin port: ${row.origin_port} · ${row.origin_country} → ${row.destination_site} (${row.destination_country})`,
        barWidth: row.overall_score ?? 0,
        barColor: BAND_COLOR[row.band ?? 'Unknown'],
        driver: d
          ? {
              label,
              chip: sourceChip(d),
              tip: driverTooltip(d, label),
              csv: d.source_kind === 'csv',
              unscored: !d.area_scored,
            }
          : null,
      };
    });
  });
  protected readonly unscored = computed(() => this.view().filter((v) => v.row.unscored));
  protected readonly scored = computed(() => this.view().filter((v) => !v.row.unscored));

  protected onSort(s: Sort): void {
    this.sort.set({ key: s.active as SortKey, dir: s.direction });
  }

  protected open(row: RankingRow): void {
    this.store.openSupplier(row.supplier_id);
  }
}
