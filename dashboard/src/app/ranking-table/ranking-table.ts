import { DecimalPipe } from '@angular/common';
import { ChangeDetectionStrategy, Component, computed, inject, input, signal } from '@angular/core';
import { MatSortModule, Sort } from '@angular/material/sort';
import { MatTableModule } from '@angular/material/table';
import { MatTooltipModule } from '@angular/material/tooltip';
import { RankingRow } from '../api';
import { SortDir, SortKey, sortRanking } from '../ranking';
import { RunStore } from '../run-store';
import { BandChip, CoverageStrip, TierBadge } from '../shared/badges';

@Component({
  selector: 'app-ranking-table',
  imports: [MatTableModule, MatSortModule, MatTooltipModule, DecimalPipe, BandChip, CoverageStrip, TierBadge],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './ranking-table.html',
  styleUrl: './ranking-table.scss',
})
export class RankingTable {
  protected readonly store = inject(RunStore);
  readonly rows = input.required<RankingRow[]>();

  protected readonly columns = ['rank', 'supplier', 'item', 'route', 'overall', 'band', 'coverage', 'driver'];
  private readonly sort = signal<{ key: SortKey; dir: SortDir }>({ key: 'rank', dir: '' });
  protected readonly sorted = computed(() => sortRanking(this.rows(), this.sort().key, this.sort().dir));

  protected onSort(s: Sort): void {
    this.sort.set({ key: s.active as SortKey, dir: s.direction });
  }

  protected open(row: RankingRow): void {
    this.store.openSupplier(row.supplier_id);
  }
}
