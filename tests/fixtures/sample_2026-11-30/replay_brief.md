# Executive brief: data-center hardware delivery risk (as of 2026-11-30)

_Run `sample_2026-11-30`. Scores, bands, drivers and data gaps come from the deterministic engine; narrative drafted by `gemini-3-flash-preview`._

The portfolio tracks 8 suppliers with concentrated delivery and sourcing risks impacting the Iowa data center deployment.

## Top 3 risks

### 1. SUP-001 Formosa Lattice Compute: 65.3 High (coverage 7/11, needs review)
GPU servers · Taiwan → DC-IA-01

**Drivers**
- **S2** Float days (required_on_site - current_eta): **95** — “required_on_site 2027-01-04 vs current_eta 2027-01-09: float -5 days” — CSV, as of 2026-11-30
- **S1** Slip days (current_eta - promised_date): **90** — “current_eta 2027-01-09 vs promised_date 2026-12-05: slip 35 days” — CSV, as of 2026-11-30
- **L3** Qualified alternate supplier exists: **80** _(area not scored yet)_ — “alternate_supplier_qualified = no” — CSV, as of 2026-11-30

**Why it matters:** The delay in GPU server delivery threatens the primary compute go-live and represents a significant portion of the Iowa site hardware value. A lack of alternate sourcing options further compounds the vulnerability of this critical path item.

**Mitigation:** Utilize expedited air freight to recover the 5-day shortfall between the current arrival estimate and the required-on-site date. **Owner:** Logistics lead

### 2. SUP-008 Chao Phraya Storage: 51.7 Medium (coverage 4/11, needs review)
HDDs · Thailand → DC-IA-01

**Drivers**
- **S1** Slip days (current_eta - promised_date): **60** — “current_eta 2027-01-14 vs promised_date 2027-01-05: slip 9 days” — CSV, as of 2026-11-30
- **S2** Float days (required_on_site - current_eta): **60** — “required_on_site 2027-01-26 vs current_eta 2027-01-14: float 12 days” — CSV, as of 2026-11-30
- **S3** On-time delivery rate, last 12 months (%): **35** — “otd_rate_12m 86.0%” — CSV, as of 2026-11-30

**Why it matters:** HDD delivery slips reduce the installation buffer for the storage clusters, risking a cascading delay across the network integration phase. The supplier's inconsistent historical delivery performance adds uncertainty to the final staging schedule.

**Mitigation:** Shift the installation crew schedule to prioritize non-storage racks to accommodate the 9-day slip relative to the original promise. **Owner:** Data-center program manager

### 3. SUP-006 Pearl River Netcore: 48.3 Medium (coverage 6/11, needs review)
network switches · China → DC-IA-01

**Drivers**
- **L3** Qualified alternate supplier exists: **80** — “alternate_supplier_qualified = no” — CSV, as of 2026-11-30
- **S3** On-time delivery rate, last 12 months (%): **65** — “otd_rate_12m 84.0%” — CSV, as of 2026-11-30
- **T2** Announced or pending tariff change: **40** _(area not scored yet)_ — “the USTR has proposed new, additional Section 301 actions regarding structural excess capacity, which may affect future duty rates” — [wiley.law](https://vertexaisearch.cloud.google.com/grounding-api-redirect/AUZIYQGWq9ADyO8LWwu4V1IwMk28FdSRMNSj9_Ym9sFoGenFwa6p6edlLnRFm-l_xM6ZcGQt8uij37gbXn6Nvd2ZwRcAsT42MREkNYBJHmjLi8KsFfBopZehOF7_Z1Drl41q-ve-34qofQ9OIlerqMSSFHdDKR_cTBNO2Cy9kLAnaO6TDQFeffryUypLMx5gD2sEfpU3qWvk1mYgsnolsEItl0t345r4MpwCuiD-mkZaG9vcO2Vms_y_Dsoms015fPsGkS3NujEXT7KoJihBUrMewohHYfwapDZCzkMtSVSOtNHRsR25qw==) ✓ grounded, tier 3, published 2026-11-25
  _The USTR has proposed additional Section 301 tariff actions for goods including HS 8517.62 from China, which are currently under review._

**Why it matters:** The absence of a qualified backup for network switches creates a single-point-of-failure risk for the Iowa networking backbone. There is also an unquantified known risk regarding potential duty rate changes that may affect future order costs.

**Mitigation:** Launch an emergency validation project to qualify an alternate switch vendor to resolve the current lack of a secondary supply source. **Owner:** Category manager

## Ranking

| # | Supplier | Overall | Band | Coverage | needs_review | Top driver |
|---|----------|--------:|------|---------:|:------------:|------------|
| 1 | SUP-003 Klang Meridian Power | — | INSUFFICIENT_DATA | 3/11 (27%) | yes | G3=40 (kuehne-nagel.com) · area not scored yet |
| 2 | SUP-001 Formosa Lattice Compute | 65.3 | High | 7/11 (64%) | yes | S2=95 (CSV) |
| 3 | SUP-008 Chao Phraya Storage | 51.7 | Medium | 4/11 (36%) | yes | S1=60 (CSV) |
| 4 | SUP-006 Pearl River Netcore | 48.3 | Medium | 6/11 (55%) | yes | L3=80 (CSV) |
| 5 | SUP-005 Sierra Bajio Systems | 44.3 | Medium | 6/11 (55%) | yes | S3=65 (CSV) |
| 6 | SUP-002 Keelung Brightwave Photonics | 30.0 | Medium | 7/11 (64%) | yes | G1=40 (csis.org) |
| 7 | SUP-007 Hanbit Coolflow | 22.5 | Low | 6/11 (55%) | yes | G1=40 (apexafricastrategy.com) |
| 8 | SUP-004 Lotus Delta Optics | 8.3 | Low | 5/11 (45%) | yes | L1=40 (kuehne-nagel.com) |

## Data gaps

- **SUP-003 Klang Meridian Power**: no area has enough data to score; treat as unknown risk, not low risk.
- **Schedule** not scored for 1 supplier(s): SUP-003 (S1 missing, S2 missing, S3 missing)
- **Geopolitical** not scored for 5 supplier(s): SUP-003 (G1 missing, G2 rejected); SUP-008 (G1 missing, G2 rejected, G3 missing); SUP-006 (G1 missing, G2 stale, G3 missing); SUP-005 (G2 stale, G3 missing); SUP-004 (G1 missing, G2 stale, G3 missing)
- **Tariff** not scored for 8 supplier(s): SUP-003 (T1 missing); SUP-001 (T1 rejected); SUP-008 (T1 missing, T2 missing); SUP-006 (T1 stale); SUP-005 (T1 stale, T2 missing); SUP-002 (T1 missing, T2 missing); SUP-007 (T1 missing, T2 missing); SUP-004 (T1 stale, T2 missing)
- **Logistics** not scored for 4 supplier(s): SUP-003 (L1 stale, L2 missing); SUP-001 (L1 missing, L2 stale); SUP-008 (L1 missing, L2 missing); SUP-007 (L1 stale, L2 missing)
