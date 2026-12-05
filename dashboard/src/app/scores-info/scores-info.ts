import { ChangeDetectionStrategy, Component } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatDialogModule } from '@angular/material/dialog';

@Component({
  selector: 'app-scores-info',
  imports: [MatDialogModule, MatButtonModule],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <h2 mat-dialog-title>How scores work</h2>
    <mat-dialog-content>
      <p>
        Scores are computed by a deterministic engine from cited evidence. Gemini gathers evidence and drafts the
        narrative; it never sets scores.
      </p>
    </mat-dialog-content>
    <mat-dialog-actions align="end">
      <button mat-button mat-dialog-close>Close</button>
    </mat-dialog-actions>
  `,
  styles: `p { margin: 0; font-size: 14px; line-height: 20px; max-width: 420px; }`,
})
export class ScoresInfo {}
