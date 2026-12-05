import { HttpErrorResponse } from '@angular/common/http';
import { Injectable, computed, inject, signal } from '@angular/core';
import { ApiService, RunDetail, RunSummary, SupplierDetail } from './api';

/** App state as signals: the run list, the selected run, and the open supplier. */
@Injectable({ providedIn: 'root' })
export class RunStore {
  private readonly api = inject(ApiService);

  readonly runs = signal<RunSummary[]>([]);
  readonly selectedRunId = signal<string | null>(null);
  readonly run = signal<RunDetail | null>(null);
  readonly loading = signal(false);
  readonly error = signal<string | null>(null);

  readonly selectedSupplierId = signal<string | null>(null);
  readonly supplier = signal<SupplierDetail | null>(null);
  readonly supplierLoading = signal(false);

  readonly selectedSummary = computed(() => this.runs().find((r) => r.run_id === this.selectedRunId()) ?? null);

  loadRuns(): void {
    this.api.runs().subscribe({
      next: (runs) => {
        this.runs.set(runs);
        const initial = runs.find((r) => r.is_default) ?? runs[0];
        if (initial && !this.selectedRunId()) {
          this.selectRun(initial.run_id);
        }
      },
      error: (e) => this.error.set(this.describe(e)),
    });
  }

  selectRun(runId: string): void {
    this.selectedRunId.set(runId);
    this.closeSupplier();
    this.loading.set(true);
    this.error.set(null);
    this.api.run(runId).subscribe({
      next: (run) => {
        if (this.selectedRunId() === runId) {
          this.run.set(run);
        }
        this.loading.set(false);
      },
      error: (e) => {
        this.error.set(this.describe(e));
        this.loading.set(false);
      },
    });
  }

  openSupplier(supplierId: string): void {
    const runId = this.selectedRunId();
    if (!runId) {
      return;
    }
    this.selectedSupplierId.set(supplierId);
    this.supplier.set(null);
    this.supplierLoading.set(true);
    this.api.supplier(runId, supplierId).subscribe({
      next: (detail) => {
        if (this.selectedSupplierId() === supplierId) {
          this.supplier.set(detail);
        }
        this.supplierLoading.set(false);
      },
      error: (e) => {
        this.error.set(this.describe(e));
        this.supplierLoading.set(false);
      },
    });
  }

  closeSupplier(): void {
    this.selectedSupplierId.set(null);
    this.supplier.set(null);
  }

  private describe(e: unknown): string {
    if (e instanceof HttpErrorResponse) {
      return e.status === 0
        ? 'Cannot reach the API at /api. Start it with: uvicorn supplier_risk.interfaces.http.app:app --port 8000'
        : `API error ${e.status}: ${e.error?.detail ?? e.statusText}`;
    }
    return String(e);
  }
}
