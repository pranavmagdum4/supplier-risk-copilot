import { ChangeDetectionStrategy, Component, computed, inject, input } from '@angular/core';
import { MatTooltipModule } from '@angular/material/tooltip';
import { RankingRow } from '../api';
import { dataGapRows } from '../ranking';
import { RunStore } from '../run-store';

@Component({
  selector: 'app-data-gaps',
  imports: [MatTooltipModule],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <section class="card compact">
      <header class="card-head">
        <h2>Data gaps</h2>
        <span class="hint">missing data is never treated as low risk</span>
      </header>
      @if (gaps().length) {
        <table class="gaps">
          <thead>
            <tr><th>Area</th><th class="num">Suppliers not scored</th><th>Suppliers</th></tr>
          </thead>
          <tbody>
            @for (g of gaps(); track g.area) {
              <tr>
                <td class="area">{{ g.area }}</td>
                <td class="num">{{ g.count }}<span class="of"> / {{ g.total }}</span></td>
                <td>
                  <div class="chips">
                    @for (s of g.suppliers; track s.supplier_id) {
                      <button type="button" class="sup-chip" [matTooltip]="s.tip" (click)="store.openSupplier(s.supplier_id)">
                        {{ s.supplier_id }}
                      </button>
                    }
                  </div>
                </td>
              </tr>
            }
          </tbody>
        </table>
        @if (tariffNoneScored()) {
          <p class="note">
            Tariff: no supplier scored. Tariff pages rarely state publish dates; official tariff data is on the v2
            roadmap.
          </p>
        }
      } @else {
        <p class="note">Every area is scored for every supplier.</p>
      }
    </section>
  `,
  styles: `
    .gaps { width: 100%; border-collapse: collapse; font-size: 13px; }
    th { text-align: left; font-size: 12px; font-weight: 600; color: var(--app-text-muted); padding: 0 8px 6px; border-bottom: 1px solid var(--app-border); white-space: nowrap; }
    td { padding: 6px 8px; border-bottom: 1px solid var(--app-border); vertical-align: middle; }
    th:first-child, td:first-child { padding-left: 16px; }
    th:last-child, td:last-child { padding-right: 16px; }
    .area { font-weight: 600; white-space: nowrap; }
    .num { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; width: 1%; }
    .of { color: var(--app-text-muted); }
    .chips { display: flex; flex-wrap: wrap; gap: 4px; }
    .sup-chip { font: inherit; font-size: 11px; font-weight: 500; line-height: 18px; padding: 0 5px; border-radius: 4px; border: 1px solid var(--app-border); background: var(--app-surface-muted); color: var(--app-text); cursor: pointer; }
    .sup-chip:hover { border-color: #9ca3af; }
    .note { margin: 8px 16px 0; font-size: 12px; line-height: 16px; color: var(--app-text-muted); }
  `,
})
export class DataGaps {
  protected readonly store = inject(RunStore);
  readonly rows = input.required<RankingRow[]>();
  readonly areas = input.required<string[]>();
  protected readonly gaps = computed(() => dataGapRows(this.rows(), this.areas()));
  protected readonly tariffNoneScored = computed(() => {
    const t = this.gaps().find((g) => g.area === 'Tariff');
    return !!t && t.count === t.total;
  });
}
