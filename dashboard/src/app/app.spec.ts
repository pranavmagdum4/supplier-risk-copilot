import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { AreaView, DriverView, RankingRow, RunDetail, RunSummary } from './api';
import { App } from './app';
import { bandLabel, capitalizeFirst, computeKpis, coverageTooltip, dataGapRows, driverLabel, sortRanking } from './ranking';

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

function driver(signal_id: string, score: number, quote: string): DriverView {
  return {
    signal_id, signal_name: signal_id, area: 'Schedule', score, area_scored: true, quote, source: 'csv:x',
    source_kind: 'csv', source_label: 'CSV', source_url: null, source_title: null, source_tier: null,
    source_verified: false, evidence_date: null, effective_date: null, date_basis: null, value_basis: null,
    rationale: null, level_warning: null,
  };
}

describe('driverLabel', () => {
  it('turns drivers into plain language', () => {
    expect(driverLabel(driver('S2', 95, 'required_on_site 2027-01-04 vs current_eta 2027-01-09: float -5 days'))).toBe('Float −5 days');
    expect(driverLabel(driver('S1', 60, 'current_eta x vs promised_date y: slip 9 days'))).toBe('Slip +9 days');
    expect(driverLabel(driver('S3', 65, 'otd_rate_12m 84.0%'))).toBe('On-time rate 84%');
    expect(driverLabel(driver('L3', 80, 'alternate_supplier_qualified = no'))).toBe('No alternate supplier');
    expect(driverLabel(driver('G1', 40, 'q'))).toBe('Political tension');
    expect(driverLabel(driver('T1', 75, 'q'), 25)).toBe('Tariff 25%');
  });
});

describe('computeKpis', () => {
  it('counts bands, coverage and unscored-area risks', () => {
    const rows = [row(1, null, 'U'), row(2, 70, 'B'), row(3, 20, 'A')];
    const k = computeKpis(rows, []);
    expect(k.bandCounts).toEqual({ Critical: 0, High: 1, Medium: 0, Low: 1, Unknown: 1 });
    expect(k.averageCoverage).toBeCloseTo(0.5);
    expect(k.knownRisksUnscored).toBe(3); // each fixture row has a known signal in an insufficient area
  });
});

describe('data gaps and display helpers', () => {
  it('groups unscored areas with supplier chips and reasons', () => {
    const gaps = dataGapRows([row(1, null, 'U'), row(2, 70, 'B')], ['Schedule', 'Geopolitical', 'Tariff']);
    expect(gaps.map((g) => [g.area, g.count, g.total])).toEqual([['Geopolitical', 2, 2]]);
    expect(gaps[0].suppliers.map((s) => s.supplier_id)).toEqual(['SUP-1', 'SUP-2']);
    expect(gaps[0].suppliers[0].tip).toBe('SUP-1 U: '); // the fixture's only signal is known
  });

  it('capitalizes the first letter for display only', () => {
    expect(capitalizeFirst('optical transceivers')).toBe('Optical transceivers');
    expect(capitalizeFirst('HDDs')).toBe('HDDs');
    expect(capitalizeFirst(null)).toBe('');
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
      evidence: [],
      brief: { headline: 'Two suppliers.', narrative_model: 'gemini-x', top_risks: [], data_gaps: ['Gap A'], markdown: null },
    };
    http.expectOne('/api/runs/sample_x').flush(detail);
    await fixture.whenStable();

    const text = (fixture.nativeElement as HTMLElement).textContent ?? '';
    expect(text).toContain('Supplier Risk Copilot');
    expect(text).toContain('How scores work');
    expect(text).toContain('Suppliers by band');
    expect(text).toContain('Top 3 risks');
    expect(text).toContain('2026-11-30');
    expect(text).toContain('Needs data');
    expect(text).toContain('Unknown risk');
    expect(text).toContain('Data gaps');
    expect(text).toContain('Suppliers not scored'); // data gaps table, built from the ranking rows
    expect(text).toContain('Geopolitical');
    http.verify();
  });
});
