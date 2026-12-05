import { DatePipe, PercentPipe } from '@angular/common';
import { ChangeDetectionStrategy, Component, inject } from '@angular/core';
import { MatTableModule } from '@angular/material/table';
import { RunStore } from '../run-store';

@Component({
  selector: 'app-run-history',
  imports: [MatTableModule, DatePipe, PercentPipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <section class="card">
      <header class="card-head">
        <h2>Run history</h2>
        <span class="hint">{{ store.runs().length }} saved run(s) · click to open</span>
      </header>
      <table mat-table [dataSource]="store.runs()" class="history">
        <ng-container matColumnDef="run">
          <th mat-header-cell *matHeaderCellDef>Run</th>
          <td mat-cell *matCellDef="let r">
            <span class="mono">{{ r.run_id }}</span>
            @if (r.is_sample) { <span class="chip chip-neutral">sample</span> }
            @if (r.is_default) { <span class="chip chip-neutral">default</span> }
          </td>
        </ng-container>
        <ng-container matColumnDef="as_of">
          <th mat-header-cell *matHeaderCellDef>As of</th>
          <td mat-cell *matCellDef="let r">{{ r.as_of }}</td>
        </ng-container>
        <ng-container matColumnDef="created">
          <th mat-header-cell *matHeaderCellDef>Created</th>
          <td mat-cell *matCellDef="let r">{{ r.created_at ? (r.created_at | date: 'yyyy-MM-dd HH:mm') : '—' }}</td>
        </ng-container>
        <ng-container matColumnDef="suppliers">
          <th mat-header-cell *matHeaderCellDef class="num">Suppliers</th>
          <td mat-cell *matCellDef="let r" class="num">{{ r.supplier_count }}</td>
        </ng-container>
        <ng-container matColumnDef="coverage">
          <th mat-header-cell *matHeaderCellDef class="num">Avg coverage</th>
          <td mat-cell *matCellDef="let r" class="num">{{ r.average_coverage | percent: '1.0-0' }}</td>
        </ng-container>
        <ng-container matColumnDef="quality">
          <th mat-header-cell *matHeaderCellDef>Failed keys · rejected records</th>
          <td mat-cell *matCellDef="let r">{{ r.failed_scopes }} · {{ r.rejected_records }}</td>
        </ng-container>
        <tr mat-header-row *matHeaderRowDef="columns"></tr>
        <tr
          mat-row
          *matRowDef="let r; columns: columns"
          (click)="store.selectRun(r.run_id)"
          (keydown.enter)="store.selectRun(r.run_id)"
          tabindex="0"
          [class.selected]="store.selectedRunId() === r.run_id"
        ></tr>
      </table>
    </section>
  `,
  styles: `
    .history { width: 100%; }
    tr.mat-mdc-row { cursor: pointer; }
    tr.mat-mdc-row:hover { background: var(--app-row-hover); }
    tr.mat-mdc-row.selected { background: var(--app-row-selected); }
    .mono { font-family: var(--app-mono); margin-right: 6px; }
  `,
})
export class RunHistory {
  protected readonly store = inject(RunStore);
  protected readonly columns = ['run', 'as_of', 'created', 'suppliers', 'coverage', 'quality'];
}
