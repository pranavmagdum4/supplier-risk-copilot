import { PercentPipe } from '@angular/common';
import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { MatTooltipModule } from '@angular/material/tooltip';
import { EvidenceRecord, RankingRow } from '../api';
import { BANDS, computeKpis } from '../ranking';

@Component({
  selector: 'app-kpi-strip',
  imports: [PercentPipe, MatTooltipModule],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="kpis">
      <section class="kpi">
        <div class="kpi-label">Suppliers by band</div>
        <div class="band-counts">
          @for (b of bands; track b) {
            <span
              class="count-chip"
              [class]="'count-chip band-' + b.toLowerCase()"
              [class.zero]="k().bandCounts[b] === 0"
              ><strong>{{ k().bandCounts[b] }}</strong> {{ b }}</span
            >
          }
        </div>
      </section>
      <section class="kpi">
        <div class="kpi-label">Average coverage</div>
        <div class="kpi-value">{{ k().averageCoverage | percent: '1.0-0' }}</div>
        <div class="kpi-sub">of 11 signals · {{ k().needsReview }} of {{ rows().length }} need review</div>
      </section>
      <section class="kpi" matTooltip="A known signal (e.g. no alternate supplier) sits in an area without enough data to score, so the overall score can't include it yet.">
        <div class="kpi-label">Known risks in unscored areas</div>
        <div class="kpi-value">{{ k().knownRisksUnscored }}<span class="kpi-of"> of {{ rows().length }} suppliers</span></div>
        <div class="kpi-sub">open the supplier to see which signal</div>
      </section>
      <section
        class="kpi"
        matTooltip="Source-linked = the URL came from Google Search grounding results. Rejected = failed an evidence rule (see the supplier drawer)."
      >
        <div class="kpi-label">Search evidence records</div>
        <div class="kpi-value">{{ k().records }}<span class="kpi-of"> records</span></div>
        <div class="kpi-sub">{{ linkedPct() }}% source-linked · {{ k().rejected }} rejected by rules</div>
      </section>
    </div>
  `,
  styles: `
    .kpis { display: grid; grid-template-columns: 1.35fr 1fr 1fr 1fr; gap: 16px; }
    .kpi { background: var(--app-surface); border: 1px solid var(--app-border); border-radius: 8px; padding: 8px 16px 10px; min-width: 0; }
    .kpi-label { font-size: 12px; font-weight: 600; color: var(--app-text-muted); margin-bottom: 4px; }
    .kpi-value { font-size: 24px; font-weight: 600; line-height: 28px; font-variant-numeric: tabular-nums; }
    .kpi-of { font-size: 13px; font-weight: 400; color: var(--app-text-muted); }
    .kpi-sub { font-size: 12px; color: var(--app-text-muted); margin-top: 2px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
    .band-counts { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 6px; }
    .count-chip { font-size: 12px; padding: 4px 8px; border-radius: 6px; white-space: nowrap; }
    .count-chip strong { font-size: 14px; margin-right: 2px; }
    .count-chip.zero { background: var(--app-surface-muted); color: var(--app-text-muted); }
  `,
})
export class KpiStrip {
  readonly rows = input.required<RankingRow[]>();
  readonly evidence = input.required<EvidenceRecord[]>();
  protected readonly bands = BANDS;
  protected readonly k = computed(() => computeKpis(this.rows(), this.evidence()));
  protected readonly linkedPct = computed(() => {
    const { verified, records } = this.k();
    return records ? Math.round((100 * verified) / records) : 0;
  });
}
