import { DatePipe, PercentPipe } from '@angular/common';
import { ChangeDetectionStrategy, Component, inject } from '@angular/core';
import { RunStore } from '../run-store';

@Component({
  selector: 'app-run-history',
  imports: [DatePipe, PercentPipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <section class="card compact">
      <header class="card-head">
        <h2>Run history</h2>
        <span class="hint">{{ store.runs().length }} saved</span>
      </header>
      <table class="runs">
        <thead>
          <tr><th>Run</th><th>As of</th><th>Created (UTC)</th><th class="num">Suppliers</th><th class="num">Coverage</th><th class="num">Rejected</th></tr>
        </thead>
        <tbody>
          @for (r of store.runs(); track r.run_id) {
            <tr
              tabindex="0"
              (click)="store.selectRun(r.run_id)"
              (keydown.enter)="store.selectRun(r.run_id)"
              [class.selected]="store.selectedRunId() === r.run_id"
            >
              <td class="mono">
                {{ r.run_id }}
                @if (r.is_sample) { <span class="tag">sample</span> }
              </td>
              <td>{{ r.as_of }}</td>
              <td>{{ r.created_at ? (r.created_at | date: 'yyyy-MM-dd HH:mm' : 'UTC') : '—' }}</td>
              <td class="num">{{ r.supplier_count }}</td>
              <td class="num">{{ r.average_coverage | percent: '1.0-0' }}</td>
              <td class="num">{{ r.rejected_records }}</td>
            </tr>
          }
        </tbody>
      </table>
    </section>
  `,
  styles: `
    .runs { width: 100%; border-collapse: collapse; font-size: 13px; }
    th { text-align: left; font-size: 12px; font-weight: 600; color: var(--app-text-muted); padding: 0 8px 6px; border-bottom: 1px solid var(--app-border); }
    td { padding: 6px 8px; border-bottom: 1px solid var(--app-border); white-space: nowrap; }
    th:first-child, td:first-child { padding-left: 16px; }
    th:last-child, td:last-child { padding-right: 16px; }
    tbody tr { cursor: pointer; }
    tbody tr:hover { background: var(--app-row-hover); }
    tbody tr.selected { background: var(--app-row-selected); }
    tbody tr:last-child td { border-bottom: none; }
    .mono { font-family: var(--app-mono); font-size: 12px; }
    .tag { font-family: inherit; font-size: 11px; margin-left: 4px; padding: 0 6px; border-radius: 4px; background: var(--app-surface-muted); border: 1px solid var(--app-border); color: var(--app-text-muted); }
  `,
})
export class RunHistory {
  protected readonly store = inject(RunStore);
}
