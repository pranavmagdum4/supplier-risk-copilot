import { DecimalPipe } from '@angular/common';
import { ChangeDetectionStrategy, Component, computed, inject } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatTooltipModule } from '@angular/material/tooltip';
import { EvidenceRecord, SignalDetail } from '../api';
import { RunStore } from '../run-store';
import { BandChip, CoverageStrip, TierBadge } from '../shared/badges';
import { CapitalizePipe } from '../shared/capitalize.pipe';

@Component({
  selector: 'app-supplier-detail',
  imports: [MatButtonModule, MatProgressBarModule, MatTooltipModule, DecimalPipe, BandChip, CoverageStrip, TierBadge, CapitalizePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './supplier-detail.html',
  styleUrl: './supplier-detail.scss',
})
export class SupplierDetailPanel {
  protected readonly store = inject(RunStore);
  protected readonly detail = this.store.supplier;

  /** Rejected first, then stale, then missing: the order a reviewer should look at them. */
  protected readonly issues = computed(() => {
    const order = { rejected: 0, stale: 1, missing: 2, known: 3 };
    return [...(this.detail()?.issues ?? [])].sort((a, b) => order[a.state] - order[b.state]);
  });

  protected readonly warnings = computed(() =>
    (this.detail()?.evidence ?? []).filter((e) => e.level_warning && e.status === 'ok'),
  );

  protected latest(s: SignalDetail): EvidenceRecord | null {
    return s.records.length ? s.records[s.records.length - 1] : null;
  }

  protected isCsv(source: string | null): boolean {
    return (source ?? '').startsWith('csv:');
  }

  protected close(): void {
    this.store.closeSupplier();
  }
}
