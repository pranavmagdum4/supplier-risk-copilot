import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { MatTooltipModule } from '@angular/material/tooltip';
import { AreaView, Band } from '../api';
import { AREA_SHORT, TIER_LABEL, bandClass, bandLabel, coverageTooltip } from '../ranking';

/** Risk band pill. INSUFFICIENT_DATA (no band) renders as grey "Unknown risk". */
@Component({
  selector: 'app-band-chip',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `<span class="chip" [class]="cls()">{{ label() }}</span>`,
})
export class BandChip {
  readonly band = input<Band | null>(null);
  protected readonly cls = computed(() => `chip ${bandClass(this.band())}`);
  protected readonly label = computed(() => bandLabel(this.band()));
}

/** Four cells, one per area: scored / insufficient / empty, with a tooltip listing the signals. */
@Component({
  selector: 'app-coverage-strip',
  imports: [MatTooltipModule],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <span class="coverage-strip" [attr.aria-label]="ariaLabel()">
      @for (a of areas(); track a.area) {
        <span class="cov-cell" [class]="'cov-cell cov-' + a.coverage_state" [matTooltip]="tip(a)">
          {{ short(a.area) }}
        </span>
      }
    </span>
  `,
})
export class CoverageStrip {
  readonly areas = input.required<AreaView[]>();
  protected readonly ariaLabel = computed(() =>
    this.areas()
      .map((a) => `${a.area} ${a.coverage_state}`)
      .join(', '),
  );
  protected tip(a: AreaView): string {
    return coverageTooltip(a);
  }
  protected short(area: string): string {
    return AREA_SHORT[area] ?? area;
  }
}

/** Source tier badge: 1 official, 2 established press, 3 other; CSV for the supplier file. */
@Component({
  selector: 'app-tier-badge',
  imports: [MatTooltipModule],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (csv()) {
      <span class="tier tier-csv" matTooltip="From data/suppliers.csv">CSV</span>
    } @else {
      <span class="tier" [class]="'tier tier-' + (tier() ?? 3)" [matTooltip]="label()">T{{ tier() ?? 3 }}</span>
    }
  `,
})
export class TierBadge {
  readonly tier = input<number | null>(null);
  readonly csv = input(false);
  protected readonly label = computed(() => TIER_LABEL[this.tier() ?? 3]);
}

/** Compact coverage for the ranking table: four squares (S G T L), an amber dot if review is needed, "7/11". */
@Component({
  selector: 'app-coverage-squares',
  imports: [MatTooltipModule],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <span class="cov-squares" [attr.aria-label]="ariaLabel()">
      @for (a of areas(); track a.area) {
        <span class="sq" [class]="'sq sq-' + a.coverage_state" [matTooltip]="tip(a)"></span>
      }
      <span class="review-dot" [class.on]="needsReview()" [matTooltip]="needsReview() ? 'Needs review: at least one area lacks enough data' : ''"></span>
      <span class="cov-count">{{ known() }}/11</span>
    </span>
  `,
})
export class CoverageSquares {
  readonly areas = input.required<AreaView[]>();
  readonly known = input.required<number>();
  readonly needsReview = input(false);
  protected readonly ariaLabel = computed(
    () =>
      this.areas()
        .map((a) => `${a.area} ${a.coverage_state}`)
        .join(', ') + `; ${this.known()} of 11 signals known${this.needsReview() ? '; needs review' : ''}`,
  );
  protected tip(a: AreaView): string {
    return coverageTooltip(a);
  }
}
