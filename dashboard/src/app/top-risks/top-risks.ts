import { DecimalPipe } from '@angular/common';
import { ChangeDetectionStrategy, Component, inject, input, signal } from '@angular/core';
import { Brief } from '../api';
import { RunStore } from '../run-store';
import { BandChip } from '../shared/badges';

@Component({
  selector: 'app-top-risks',
  imports: [DecimalPipe, BandChip],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <section aria-label="Top 3 risks">
      <h2 class="section-title">Top 3 risks</h2>
      <div class="risks">
        @for (r of brief().top_risks; track r.supplier_id) {
          <article class="risk" [class.expanded]="expanded().has(r.supplier_id)">
            <header class="risk-head">
              <span class="rank">{{ r.rank }}</span>
              <button class="name link" type="button" (click)="store.openSupplier(r.supplier_id)">{{ r.supplier_name }}</button>
              <span class="score">{{ r.overall_score | number: '1.1-1' }}</span>
              <app-band-chip [band]="r.band" />
            </header>
            <p class="clamp"><span class="label">Why it matters</span> {{ r.why_it_matters }}</p>
            <p class="clamp"><span class="label">Mitigation</span> {{ r.mitigation }}</p>
            <footer class="risk-foot">
              <span class="owner"><span class="label">Owner</span> {{ r.owner_role }}</span>
              <button class="link more" type="button" (click)="toggle(r.supplier_id)">
                {{ expanded().has(r.supplier_id) ? 'Show less' : 'Show more' }}
              </button>
            </footer>
          </article>
        } @empty {
          <p class="empty">No supplier has enough data to score.</p>
        }
      </div>
      <p class="note">
        Narrative: {{ brief().narrative_model ?? 'unavailable (engine drivers shown)' }} · Scores and drivers: engine.
      </p>
    </section>
  `,
  styles: `
    .risks { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 16px; }
    .risk { background: var(--app-surface); border: 1px solid var(--app-border); border-radius: 8px; padding: 12px 16px; display: flex; flex-direction: column; gap: 6px; min-width: 0; }
    .risk-head { display: flex; align-items: center; gap: 8px; min-width: 0; }
    .rank { width: 20px; height: 20px; border-radius: 50%; background: var(--app-surface-muted); border: 1px solid var(--app-border); font-size: 12px; font-weight: 600; display: inline-flex; align-items: center; justify-content: center; flex: none; }
    .name { font-weight: 600; font-size: 14px; flex: 1; min-width: 0; text-align: left; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
    .score { font-weight: 600; font-variant-numeric: tabular-nums; }
    .label { font-size: 11px; font-weight: 600; text-transform: uppercase; letter-spacing: 0.4px; color: var(--app-text-muted); margin-right: 4px; }
    p { margin: 0; font-size: 13px; line-height: 18px; }
    .clamp { display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
    .expanded .clamp { -webkit-line-clamp: unset; display: block; }
    .risk-foot { display: flex; justify-content: space-between; align-items: baseline; gap: 8px; margin-top: auto; font-size: 13px; }
    .owner { min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
    .more { font-size: 12px; flex: none; }
    .note { margin: 6px 0 0; font-size: 12px; color: var(--app-text-muted); }
    .empty { color: var(--app-text-muted); }
  `,
})
export class TopRisks {
  protected readonly store = inject(RunStore);
  readonly brief = input.required<Brief>();
  protected readonly expanded = signal(new Set<string>());

  protected toggle(id: string): void {
    const next = new Set(this.expanded());
    if (next.has(id)) {
      next.delete(id);
    } else {
      next.add(id);
    }
    this.expanded.set(next);
  }
}
