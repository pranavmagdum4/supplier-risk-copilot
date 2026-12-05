import { ChangeDetectionStrategy, Component, input } from '@angular/core';

@Component({
  selector: 'app-data-gaps',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <section class="card compact">
      <header class="card-head">
        <h2>Data gaps</h2>
        <span class="hint">missing data is never treated as low risk</span>
      </header>
      <ul>
        @for (g of gaps(); track g) {
          <li>{{ g }}</li>
        } @empty {
          <li>None.</li>
        }
      </ul>
    </section>
  `,
  styles: `
    ul { margin: 0; padding: 4px 16px 0 32px; font-size: 13px; line-height: 18px; }
    li { margin-bottom: 8px; }
    li:last-child { margin-bottom: 0; }
  `,
})
export class DataGaps {
  readonly gaps = input.required<string[]>();
}
