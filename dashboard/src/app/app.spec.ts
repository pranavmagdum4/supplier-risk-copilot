import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { AreaView, RankingRow, RunDetail, RunSummary } from './api';
import { App } from './app';
import { bandLabel, coverageTooltip, sortRanking } from './ranking';

function area(name: string, state: AreaView['coverage_state'], known: number): AreaView {
  return {
    area: name,
    status: state === 'scored' ? 'OK' : 'INSUFFICIENT_DATA',
    score: state === 'scored' ? 40 : null,
    known_signals: known,
    total_signals: 3,
    coverage_state: state,
    signals: [{ signal_id: 'G1', name: 'G1', state: known ? 'known' : 'missing', score: null, reason: null }],
  };
}

function row(rank: number, overall: number | null, name: string): RankingRow {
  return {
    rank,
    supplier_id: `SUP-${rank}`,
    supplier_name: name,
    item_category: 'GPU servers',
    origin_country: 'Taiwan',
    origin_port: 'Keelung',
    destination_site: 'DC-IA-01',
    destination_country: 'United States',
    overall_score: overall,
    band: overall === null ? null : overall >= 60 ? 'High' : 'Low',
    coverage: 0.5,
    known_signals: rank,
    needs_review: true,
    unscored: overall === null,
    areas: [area('Schedule', 'scored', 3), area('Geopolitical', 'insufficient', 1)],
    top_driver: null,
  };
}

describe('sortRanking', () => {
  const rows = [row(1, null, 'Unscored Co'), row(2, 70, 'Bravo'), row(3, 20, 'Alpha')];

  it('keeps unscored suppliers pinned on top in every sort', () => {
    for (const dir of ['asc', 'desc', ''] as const) {
      expect(sortRanking(rows, 'overall', dir)[0].supplier_name).toBe('Unscored Co');
    }
  });

  it('sorts scored suppliers by the chosen column', () => {
    expect(sortRanking(rows, 'overall', 'asc').map((r) => r.overall_score)).toEqual([null, 20, 70]);
    expect(sortRanking(rows, 'supplier', 'asc').map((r) => r.supplier_name)).toEqual([
      'Unscored Co',
      'Alpha',
      'Bravo',
    ]);
  });
});

describe('labels', () => {
  it('shows INSUFFICIENT_DATA as Unknown risk', () => {
    expect(bandLabel(null)).toBe('Unknown risk');
    expect(bandLabel('Critical')).toBe('Critical');
  });

  it('explains coverage cells', () => {
    expect(coverageTooltip(area('Geopolitical', 'insufficient', 1))).toBe(
      'Geopolitical: insufficient data, not scored (1/3 known: G1 known)',
    );
  });
});

describe('App', () => {
  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [App],
      providers: [provideHttpClient(), provideHttpClientTesting()],
    }).compileComponents();
  });

  it('loads the default run and renders header, ranking and brief', async () => {
    const fixture = TestBed.createComponent(App);
    const http = TestBed.inject(HttpTestingController);
    fixture.detectChanges();

    const summary: RunSummary = {
      run_id: 'sample_x',
      as_of: '2026-11-30',
      created_at: null,
      supplier_count: 2,
      average_coverage: 0.5,
      is_sample: true,
      is_default: true,
      failed_scopes: 0,
      rejected_records: 0,
    };
    http.expectOne('/api/runs').flush([summary]);
    const detail: RunDetail = {
      ...summary,
      models: {},
      stats: {},
      errors: [],
      warnings: [],
      areas: ['Schedule', 'Geopolitical'],
      ranking: [row(1, null, 'Unscored Co'), row(2, 70, 'Bravo')],
      brief: { headline: 'Two suppliers.', narrative_model: 'gemini-x', top_risks: [], data_gaps: ['Gap A'], markdown: null },
    };
    http.expectOne('/api/runs/sample_x').flush(detail);
    await fixture.whenStable();

    const text = (fixture.nativeElement as HTMLElement).textContent ?? '';
    expect(text).toContain('Supplier Risk Copilot');
    expect(text).toContain('Scores: deterministic engine · Narrative: Gemini');
    expect(text).toContain('2026-11-30');
    expect(text).toContain('Needs data');
    expect(text).toContain('Unknown risk');
    expect(text).toContain('Gap A');
    http.verify();
  });
});
