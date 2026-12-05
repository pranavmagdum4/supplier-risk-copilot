import { DecimalPipe } from '@angular/common';
import { ChangeDetectionStrategy, Component, inject, input } from '@angular/core';
import { Brief } from '../api';
import { RunStore } from '../run-store';
import { BandChip } from '../shared/badges';

@Component({
  selector: 'app-brief-panel',
  imports: [DecimalPipe, BandChip],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <section class="card brief">
      <header class="card-head">
        <h2>Executive brief</h2>
        @if (brief().narrative_model; as m) {
          <span class="hint">narrative: {{ m }} · numbers: engine</span>
        } @else {
          <span class="hint">narrative unavailable · engine drivers shown</span>
        }
      </header>
      @if (brief().headline) {
        <p class="headline">{{ brief().headline }}</p>
      }
      <h3>Top 3 risks</h3>
      @for (r of brief().top_risks; track r.supplier_id) {
        <article class="risk" (click)="store.openSupplier(r.supplier_id)" (keydown.enter)="store.openSupplier(r.supplier_id)" tabindex="0">
          <div class="risk-head">
            <span class="risk-rank">{{ r.rank }}</span>
            <div class="risk-title">
              <div class="name">{{ r.supplier_name }}</div>
              <div class="sub">{{ r.item_category }} · {{ r.origin_country }} → {{ r.destination_site }}</div>
            </div>
            <span class="risk-score">{{ r.overall_score | number: '1.1-1' }}</span>
            <app-band-chip [band]="r.band" />
          </div>
          <dl>
            <dt>Why it matters</dt>
            <dd>{{ r.why_it_matters }}</dd>
            <dt>Mitigation</dt>
            <dd>{{ r.mitigation }}</dd>
            <dt>Owner</dt>
            <dd>{{ r.owner_role }}</dd>
          </dl>
        </article>
      } @empty {
        <p class="sub">No supplier has enough data to score.</p>
      }
      <h3>Data gaps</h3>
      <ul class="gaps">
        @for (g of brief().data_gaps; track g) {
          <li>{{ g }}</li>
        } @empty {
          <li>None.</li>
        }
      </ul>
    </section>
  `,
  styles: `
    .headline { margin: 0 0 12px; }
    .risk { border: 1px solid var(--app-border); border-radius: 6px; padding: 10px 12px; margin-bottom: 10px; cursor: pointer; }
    .risk:hover { background: var(--app-row-hover); }
    .risk-head { display: flex; align-items: center; gap: 10px; }
    .risk-rank { font-weight: 600; color: var(--app-text-muted); width: 14px; }
    .risk-title { flex: 1; min-width: 0; }
    .name { font-weight: 500; }
    .risk-score { font-weight: 600; font-variant-numeric: tabular-nums; }
    dl { margin: 8px 0 0; font-size: 13px; }
    dt { font-weight: 500; color: var(--app-text-muted); margin-top: 6px; font-size: 12px; }
    dd { margin: 2px 0 0; }
    .gaps { margin: 0; padding-left: 18px; font-size: 13px; }
    .gaps li { margin-bottom: 6px; }
  `,
})
export class BriefPanel {
  protected readonly store = inject(RunStore);
  readonly brief = input.required<Brief>();
}
