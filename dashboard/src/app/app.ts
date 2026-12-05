import { ChangeDetectionStrategy, Component, OnInit, computed, inject } from '@angular/core';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatSelectModule } from '@angular/material/select';
import { MatSidenavModule } from '@angular/material/sidenav';
import { MatToolbarModule } from '@angular/material/toolbar';
import { MatTooltipModule } from '@angular/material/tooltip';
import { BriefPanel } from './brief-panel/brief-panel';
import { RankingTable } from './ranking-table/ranking-table';
import { RunHistory } from './run-history/run-history';
import { RunStore } from './run-store';
import { SupplierDetailPanel } from './supplier-detail/supplier-detail';

@Component({
  selector: 'app-root',
  imports: [
    MatToolbarModule,
    MatSelectModule,
    MatFormFieldModule,
    MatSidenavModule,
    MatProgressBarModule,
    MatTooltipModule,
    RankingTable,
    BriefPanel,
    RunHistory,
    SupplierDetailPanel,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './app.html',
  styleUrl: './app.scss',
})
export class App implements OnInit {
  protected readonly store = inject(RunStore);
  protected readonly detailOpen = computed(() => this.store.selectedSupplierId() !== null);

  ngOnInit(): void {
    this.store.loadRuns();
  }

  protected onDrawerClosed(): void {
    this.store.closeSupplier();
  }
}
