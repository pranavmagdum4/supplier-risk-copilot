import { HttpClient } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';

/** Shapes returned by the FastAPI app (src/supplier_risk/interfaces/http/app.py). Every number comes from the deterministic engine. */

export type Band = 'Low' | 'Medium' | 'High' | 'Critical';
export type CoverageState = 'scored' | 'insufficient' | 'empty';
export type SignalState = 'known' | 'stale' | 'missing' | 'rejected';

export interface RunSummary {
  run_id: string;
  as_of: string;
  created_at: string | null;
  supplier_count: number;
  average_coverage: number;
  is_sample: boolean;
  is_default: boolean;
  failed_scopes: number;
  rejected_records: number;
}

export interface SignalView {
  signal_id: string;
  name: string;
  state: SignalState;
  score: number | null;
  reason: string | null;
}

export interface AreaView {
  area: string;
  status: 'OK' | 'INSUFFICIENT_DATA';
  score: number | null;
  known_signals: number;
  total_signals: number;
  coverage_state: CoverageState;
  signals: SignalView[];
}

export interface DriverView {
  signal_id: string;
  signal_name: string;
  area: string;
  score: number;
  area_scored: boolean;
  quote: string | null;
  source: string | null;
  source_kind: 'csv' | 'web';
  source_label: string;
  source_url: string | null;
  source_title: string | null;
  source_tier: number | null;
  source_verified: boolean;
  evidence_date: string | null;
  effective_date: string | null;
  date_basis: 'published' | 'event' | null;
  value_basis: 'exact' | 'range_max' | null;
  rationale: string | null;
  level_warning: string | null;
}

export interface RankingRow {
  rank: number;
  supplier_id: string;
  supplier_name: string;
  item_category: string | null;
  origin_country: string | null;
  origin_port: string | null;
  destination_site: string | null;
  destination_country: string | null;
  overall_score: number | null;
  band: Band | null;
  coverage: number;
  known_signals: number;
  needs_review: boolean;
  unscored: boolean;
  areas: AreaView[];
  top_driver: DriverView | null;
}

export interface TopRisk {
  rank: number;
  supplier_id: string;
  supplier_name: string;
  item_category: string | null;
  origin_country: string | null;
  destination_site: string | null;
  overall_score: number;
  band: Band;
  known_signals: number;
  needs_review: boolean;
  why_it_matters: string;
  mitigation: string;
  owner_role: string;
  drivers: DriverView[];
}

export interface Brief {
  headline: string | null;
  narrative_model: string | null;
  top_risks: TopRisk[];
  data_gaps: string[];
  markdown: string | null;
}

export interface RunDetail extends RunSummary {
  models: Record<string, string>;
  stats: Record<string, number>;
  errors: string[];
  warnings: string[];
  areas: string[];
  ranking: RankingRow[];
  evidence: EvidenceRecord[];
  brief: Brief;
}

export interface EvidenceRecord {
  supplier_id: string;
  record_id: string | null;
  signal_id: string;
  value: number | boolean | null;
  level: string | null;
  quote: string | null;
  source: string;
  evidence_date: string | null;
  effective_date: string | null;
  source_title: string | null;
  source_domain: string | null;
  source_verified: boolean;
  source_tier: number | null;
  date_basis: 'published' | 'event' | null;
  value_basis: 'exact' | 'range_max' | null;
  rationale: string | null;
  level_warning: string | null;
  status: 'ok' | 'rejected';
  rejection_reason: string | null;
  scope: string | null;
}

export interface SignalDetail {
  signal_id: string;
  name: string;
  area: string;
  area_scored: boolean;
  state: SignalState;
  score: number | null;
  reason: string | null;
  stale_after_days: number | null;
  records: EvidenceRecord[];
}

export interface SupplierDetail {
  run_id: string;
  as_of: string;
  row: RankingRow;
  drivers: DriverView[];
  signals: SignalDetail[];
  issues: SignalDetail[];
  evidence: EvidenceRecord[];
  in_top_risks: boolean;
}

@Injectable({ providedIn: 'root' })
export class ApiService {
  private readonly http = inject(HttpClient);

  runs(): Observable<RunSummary[]> {
    return this.http.get<RunSummary[]>('/api/runs');
  }

  run(runId: string): Observable<RunDetail> {
    return this.http.get<RunDetail>(`/api/runs/${encodeURIComponent(runId)}`);
  }

  supplier(runId: string, supplierId: string): Observable<SupplierDetail> {
    return this.http.get<SupplierDetail>(
      `/api/runs/${encodeURIComponent(runId)}/suppliers/${encodeURIComponent(supplierId)}`,
    );
  }
}
