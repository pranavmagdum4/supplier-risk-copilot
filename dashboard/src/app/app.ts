import { ChangeDetectionStrategy, Component, OnInit, computed, inject } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatDialog } from '@angular/material/dialog';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatSelectModule } from '@angular/material/select';
import { MatSidenavModule } from '@angular/material/sidenav';
import { MatTooltipModule } from '@angular/material/tooltip';
import { DataGaps } from './data-gaps/data-gaps';
import { KpiStrip } from './kpi-strip/kpi-strip';
import { RankingTable } from './ranking-table/ranking-table';
import { RunHistory } from './run-history/run-history';
import { RunStore } from './run-store';
import { ScoresInfo } from './scores-info/scores-info';
import { SupplierDetailPanel } from './supplier-detail/supplier-detail';
import { TopRisks } from './top-risks/top-risks';

@Component({
  selector: 'app-root',
  imports: [
    MatButtonModule,
    MatSelectModule,
    MatFormFieldModule,
    MatSidenavModule,
    MatProgressBarModule,
    MatTooltipModule,
    KpiStrip,
    TopRisks,
    RankingTable,
    DataGaps,
    RunHistory,
    SupplierDetailPanel,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './app.html',
  styleUrl: './app.scss',
})
export class App implements OnInit {
  protected readonly store = inject(RunStore);
  private readonly dialog = inject(MatDialog);
  protected readonly detailOpen = computed(() => this.store.selectedSupplierId() !== null);

  ngOnInit(): void {
    this.store.loadRuns();
  }

  protected showScoresInfo(): void {
    this.dialog.open(ScoresInfo, { autoFocus: 'dialog' });
  }

  protected onDrawerClosed(): void {
    this.store.closeSupplier();
  }
}
